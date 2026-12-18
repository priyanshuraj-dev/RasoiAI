import logging

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, status

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import settings
from app.schemas.jobs import (
    CreateJobRequest,
    JobResponse,
    JobStatusUpdateRequest,
    ProcessJobRequest,
)
from app.schemas.structured_recipe import StructuredRecipeOutput
from app.services.dynamodb_service import (
    DynamoDBConfigurationError,
    DynamoDBService,
    DynamoDBServiceError,
    InvalidStatusTransitionError,
    JobConflictError,
    JobNotFoundError,
    get_dynamodb_service,
)
from app.services.pipeline_service import (
    PipelineService,
    _format_safe_error,
    get_pipeline_service,
)
from app.services.preprocessing_service import (
    InvalidVideoError,
    MediaProcessingError,
    NoAudioStreamError,
    PreprocessingService,
    get_preprocessing_service,
)
from app.services.s3_service import (
    S3ConfigurationError,
    S3ObjectAccessError,
    S3ObjectNotFoundError,
    S3Service,
    S3UploadError,
    get_s3_service,
)

router = APIRouter(prefix="/jobs", tags=["jobs"])
logger = logging.getLogger(__name__)


def _run_pipeline_background(
    *,
    pipeline_service: PipelineService,
    dynamodb_service: DynamoDBService,
    job_id: str,
    recipe_title: str | None,
    locked_job: dict[str, object],
) -> None:
    """Execute the end-to-end pipeline in background, guaranteeing failed status on unhandled errors."""
    try:
        pipeline_service.run_job(
            job_id,
            recipe_title=recipe_title,
            locked_job=locked_job,
        )
    except Exception as exc:
        logger.warning("Background pipeline execution failed for job %s (%s).", job_id, type(exc).__name__)
        try:
            current = dynamodb_service.get_job(job_id, consistent_read=True)
            if current.get("status") == "processing":
                stage = str(current.get("current_stage") or "processing")
                dynamodb_service.fail_pipeline(
                    job_id=job_id,
                    stage=stage,
                    error_message=_format_safe_error(stage, exc),
                )
        except Exception as cleanup_exc:
            logger.warning(
                "Unable to finalize failed state for job %s (%s).",
                job_id,
                type(cleanup_exc).__name__,
            )


@router.post("", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
def create_processing_job(
    payload: CreateJobRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    s3_service: S3Service = Depends(get_s3_service),
    dynamodb_service: DynamoDBService = Depends(get_dynamodb_service),
) -> JobResponse:
    """Verify the video exists in S3 and create a persistent DynamoDB job."""
    try:
        s3_service.verify_object_exists(payload.s3_object_key)
    except S3ConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except S3ObjectNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except S3ObjectAccessError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    try:
        created = dynamodb_service.create_job(
            filename=payload.filename,
            s3_object_key=payload.s3_object_key,
            user_id=current_user.sub,
        )
    except DynamoDBConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except JobConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except DynamoDBServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return JobResponse(**created)


@router.get("/{job_id}", response_model=JobResponse)
def get_processing_job(
    job_id: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
    dynamodb_service: DynamoDBService = Depends(get_dynamodb_service),
) -> JobResponse:
    """Retrieve a single processing job owned by the authenticated user."""
    cleaned_job_id = job_id.strip()
    if not cleaned_job_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="job_id must not be empty.",
        )

    try:
        item = dynamodb_service.get_job(
            cleaned_job_id,
            expected_user_id=current_user.sub,
        )
    except DynamoDBConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DynamoDBServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return JobResponse(**item)


@router.patch("/{job_id}/status", response_model=JobResponse)
def update_processing_job_status(
    job_id: str,
    payload: JobStatusUpdateRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    dynamodb_service: DynamoDBService = Depends(get_dynamodb_service),
) -> JobResponse:
    """Update only the status (and derived current_stage/updated_at) of an owned job."""
    cleaned_job_id = job_id.strip()
    if not cleaned_job_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="job_id must not be empty.",
        )

    try:
        updated = dynamodb_service.update_job_status(
            cleaned_job_id,
            payload.status,
            expected_user_id=current_user.sub,
        )
    except DynamoDBConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (InvalidStatusTransitionError, JobConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except DynamoDBServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return JobResponse(**updated)


@router.post("/{job_id}/preprocess", response_model=JobResponse)
def preprocess_processing_job(
    job_id: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
    dynamodb_service: DynamoDBService = Depends(get_dynamodb_service),
    preprocessing_service: PreprocessingService = Depends(get_preprocessing_service),
) -> JobResponse:
    """Development-only endpoint to trigger local video metadata and audio preprocessing."""
    if settings.app_env.strip().lower() not in {"development", "dev", "local", "test"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Local preprocessing endpoint is only enabled in development environments.",
        )

    cleaned_job_id = job_id.strip()
    if not cleaned_job_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="job_id must not be empty.",
        )

    try:
        dynamodb_service.get_job(
            cleaned_job_id,
            consistent_read=True,
            expected_user_id=current_user.sub,
        )
        updated = preprocessing_service.preprocess_job(cleaned_job_id)
    except (S3ConfigurationError, DynamoDBConfigurationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except (JobNotFoundError, S3ObjectNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (InvalidStatusTransitionError, JobConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except (InvalidVideoError, NoAudioStreamError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except (S3ObjectAccessError, S3UploadError, DynamoDBServiceError, MediaProcessingError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return JobResponse(**updated)


@router.post("/{job_id}/process", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
def start_job_processing(
    job_id: str,
    background_tasks: BackgroundTasks,
    payload: ProcessJobRequest | None = Body(default=None),
    current_user: AuthenticatedUser = Depends(get_current_user),
    dynamodb_service: DynamoDBService = Depends(get_dynamodb_service),
    pipeline_service: PipelineService = Depends(get_pipeline_service),
) -> JobResponse:
    """Lock an owned uploaded/queued job atomically and launch the end-to-end recipe pipeline."""
    cleaned_job_id = job_id.strip()
    if not cleaned_job_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="job_id must not be empty.",
        )

    try:
        locked_job = dynamodb_service.begin_preprocessing(
            cleaned_job_id,
            expected_user_id=current_user.sub,
        )
    except DynamoDBConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (InvalidStatusTransitionError, JobConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except DynamoDBServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    recipe_title = payload.recipe_title if payload is not None else None
    background_tasks.add_task(
        _run_pipeline_background,
        pipeline_service=pipeline_service,
        dynamodb_service=dynamodb_service,
        job_id=cleaned_job_id,
        recipe_title=recipe_title,
        locked_job=locked_job,
    )
    return JobResponse(**locked_job)


@router.get("/{job_id}/recipe", response_model=StructuredRecipeOutput)
def get_job_recipe(
    job_id: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
    dynamodb_service: DynamoDBService = Depends(get_dynamodb_service),
    s3_service: S3Service = Depends(get_s3_service),
) -> StructuredRecipeOutput:
    """Retrieve and validate the generated structured recipe JSON from private S3 for a completed owned job."""
    cleaned_job_id = job_id.strip()
    if not cleaned_job_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="job_id must not be empty.",
        )

    try:
        job = dynamodb_service.get_job(
            cleaned_job_id,
            expected_user_id=current_user.sub,
        )
    except DynamoDBConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DynamoDBServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    job_status = str(job.get("status", ""))
    recipe_s3_key = str(job.get("recipe_s3_key") or "").strip()
    if job_status != "completed" or not recipe_s3_key:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Structured recipe is not available yet (current status: '{job_status}').",
        )

    try:
        raw_recipe = s3_service.read_json(recipe_s3_key)
        return StructuredRecipeOutput.model_validate(raw_recipe)
    except S3ConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except S3ObjectNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except S3ObjectAccessError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.warning("Stored recipe JSON failed schema validation (%s).", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Stored recipe artifact is malformed or incomplete.",
        ) from exc
