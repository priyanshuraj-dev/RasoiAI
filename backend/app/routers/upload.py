from fastapi import APIRouter, Depends, HTTPException, status

from app.core.auth import AuthenticatedUser, get_current_user
from app.schemas.upload import PresignedUrlRequest, PresignedUrlResponse
from app.services.s3_service import (
    S3ConfigurationError,
    S3PresignError,
    S3Service,
    get_s3_service,
)

router = APIRouter(prefix="/upload", tags=["upload"])


@router.post("/presigned-url", response_model=PresignedUrlResponse)
def create_presigned_upload_url(
    payload: PresignedUrlRequest,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    s3_service: S3Service = Depends(get_s3_service),
) -> PresignedUrlResponse:
    """Validate video metadata and issue a short-lived S3 presigned PUT URL."""
    try:
        presigned = s3_service.create_presigned_put_url(
            filename=payload.filename,
            content_type=payload.content_type,
        )
    except S3ConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except S3PresignError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return PresignedUrlResponse(
        upload_url=presigned.upload_url,
        object_key=presigned.object_key,
        required_headers=presigned.required_headers,
        expires_in=presigned.expires_in,
    )
