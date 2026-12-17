from fastapi import APIRouter, Depends, HTTPException, status

from app.schemas.jobs import CreateJobRequest, JobResponse, JobStatusUpdateRequest
from app.services.dynamodb_service import (
    DynamoDBConfigurationError,
    DynamoDBService,
    DynamoDBServiceError,
    InvalidStatusTransitionError,
    JobConflictError,
    JobNotFoundError,
    get_dynamodb_service,
)
from app.services.s3_service import (
    S3ConfigurationError,
    S3ObjectAccessError,
    S3ObjectNotFoundError,
    S3Service,
    get_s3_service,
)

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.post("", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
def create_processing_job(
    payload: CreateJobRequest,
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
    dynamodb_service: DynamoDBService = Depends(get_dynamodb_service),
) -> JobResponse:
    """Retrieve a single processing job by its job_id partition key."""
    cleaned_job_id = job_id.strip()
    if not cleaned_job_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="job_id must not be empty.",
        )

    try:
        item = dynamodb_service.get_job(cleaned_job_id)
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
    dynamodb_service: DynamoDBService = Depends(get_dynamodb_service),
) -> JobResponse:
    """Update only the status (and derived current_stage/updated_at) of an existing job."""
    cleaned_job_id = job_id.strip()
    if not cleaned_job_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="job_id must not be empty.",
        )

    try:
        updated = dynamodb_service.update_job_status(cleaned_job_id, payload.status)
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
