"""Authenticated user recipe history and deletion API endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.pagination import InvalidPaginationCursorError
from app.schemas.jobs import (
    RecipeDeleteResponse,
    RecipeHistoryItem,
    RecipeHistoryResponse,
)
from app.services.dynamodb_service import (
    DynamoDBConfigurationError,
    DynamoDBService,
    DynamoDBServiceError,
    InvalidStatusTransitionError,
    JobConflictError,
    JobNotFoundError,
    get_dynamodb_service,
)
from app.services.pipeline_service import _derive_recipe_title
from app.services.s3_service import (
    S3ConfigurationError,
    S3DeleteError,
    S3Service,
    get_s3_service,
)

router = APIRouter(prefix="/recipes", tags=["recipes"])


def _to_optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _item_to_recipe_history_entry(item: dict[str, Any]) -> RecipeHistoryItem:
    recipe_summary = item.get("recipe")
    summary_dict = recipe_summary if isinstance(recipe_summary, dict) else {}

    filename = str(item.get("filename") or "recipe.mp4")
    raw_title = summary_dict.get("recipe_title")
    recipe_title = (
        str(raw_title).strip()
        if isinstance(raw_title, str) and raw_title.strip()
        else _derive_recipe_title(filename)
    )

    verification = summary_dict.get("verification_status")
    return RecipeHistoryItem(
        job_id=str(item["job_id"]),
        recipe_title=recipe_title,
        filename=filename,
        verification_status=str(verification) if isinstance(verification, str) and verification else None,
        ingredient_count=_to_optional_int(summary_dict.get("ingredient_count")),
        intermediate_mixture_count=_to_optional_int(summary_dict.get("intermediate_mixture_count")),
        step_count=_to_optional_int(summary_dict.get("step_count")),
        recipe_s3_key=str(item["recipe_s3_key"]),
        created_at=str(item["created_at"]),
        completed_at=str(item["completed_at"]) if item.get("completed_at") else None,
        updated_at=str(item["updated_at"]),
    )


def _collect_job_owned_s3_keys(job: dict[str, Any], s3_service: S3Service) -> list[str]:
    """Collect every S3 object key belonging to the job, including original video and processed artifacts."""
    job_id = str(job["job_id"])
    keys: list[str] = []

    for single_field in ("s3_object_key", "recipe_s3_key", "audio_s3_key", "metadata_s3_key"):
        val = job.get(single_field)
        if isinstance(val, str) and val.strip():
            keys.append(val.strip())

    artifacts = job.get("artifacts")
    if isinstance(artifacts, dict):
        for artifact_key in artifacts.values():
            if isinstance(artifact_key, str) and artifact_key.strip():
                keys.append(artifact_key.strip())

    processed_keys = s3_service.list_object_keys_with_prefix(f"processed/{job_id}/")
    keys.extend(processed_keys)
    return list(dict.fromkeys(keys))


@router.get("", response_model=RecipeHistoryResponse)
def list_my_recipes(
    limit: int = Query(default=12, ge=1, le=50),
    cursor: str | None = Query(default=None, max_length=2048),
    current_user: AuthenticatedUser = Depends(get_current_user),
    dynamodb_service: DynamoDBService = Depends(get_dynamodb_service),
) -> RecipeHistoryResponse:
    """List completed recipes owned by the authenticated user using the user_id-created_at-index GSI."""
    try:
        items, next_cursor, evaluated_count = dynamodb_service.list_user_completed_recipes(
            user_id=current_user.sub,
            limit=limit,
            cursor=cursor,
        )
    except InvalidPaginationCursorError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except DynamoDBConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except DynamoDBServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    mapped = [_item_to_recipe_history_entry(item) for item in items]
    return RecipeHistoryResponse(
        items=mapped,
        next_cursor=next_cursor,
        total_returned=len(mapped),
        evaluated_count=evaluated_count,
    )


@router.delete("/{job_id}", response_model=RecipeDeleteResponse)
def delete_my_recipe(
    job_id: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
    dynamodb_service: DynamoDBService = Depends(get_dynamodb_service),
    s3_service: S3Service = Depends(get_s3_service),
) -> RecipeDeleteResponse:
    """Conditionally mark a completed owned recipe deleted and perform retryable S3 artifact cleanup."""
    cleaned_job_id = job_id.strip()
    if not cleaned_job_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="job_id must not be empty.",
        )

    try:
        marked_job = dynamodb_service.begin_recipe_deletion(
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

    try:
        keys_to_delete = _collect_job_owned_s3_keys(marked_job, s3_service)
        deleted_s3_count = s3_service.delete_objects(keys_to_delete)
    except S3ConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except S3DeleteError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    try:
        completed_cleanup = dynamodb_service.complete_recipe_deletion(
            cleaned_job_id,
            expected_user_id=current_user.sub,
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

    deleted_at = str(marked_job.get("deleted_at") or completed_cleanup.get("updated_at") or "")
    return RecipeDeleteResponse(
        job_id=cleaned_job_id,
        status="deleted",
        deleted_at=deleted_at,
        s3_cleanup_status="completed",
        deleted_s3_objects=deleted_s3_count,
    )
