import logging
import uuid
from dataclasses import dataclass

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import Settings, settings
from app.schemas.upload import ALLOWED_VIDEO_CONTENT_TYPES, sanitize_video_filename

logger = logging.getLogger(__name__)


class S3ConfigurationError(Exception):
    """Raised when required AWS S3 settings are missing or invalid."""


class S3PresignError(Exception):
    """Raised when generating a presigned S3 URL fails."""


class S3ObjectNotFoundError(Exception):
    """Raised when a referenced S3 object does not exist in the bucket."""


class S3ObjectAccessError(Exception):
    """Raised when a referenced S3 object cannot be verified or accessed."""


@dataclass(frozen=True)
class PresignedUploadPayload:
    """Structured result returned by S3 presigned PUT URL generation."""

    upload_url: str
    object_key: str
    required_headers: dict[str, str]
    expires_in: int


@dataclass(frozen=True)
class S3ObjectMetadata:
    """Metadata retrieved from S3 HeadObject verification."""

    object_key: str
    content_length: int
    content_type: str | None = None


def build_video_object_key(raw_filename: str, content_type: str) -> str:
    """Generate a non-predictable UUID-prefixed S3 key with a sanitized filename."""
    canonical_extension = ALLOWED_VIDEO_CONTENT_TYPES[content_type]
    safe_filename = sanitize_video_filename(raw_filename, canonical_extension)
    return f"uploads/{uuid.uuid4()}/{safe_filename}"


class S3Service:
    """Reusable Amazon S3 helper for generating short-lived presigned upload URLs."""

    def __init__(
        self,
        app_settings: Settings | None = None,
        client: BaseClient | None = None,
    ) -> None:
        self._settings = app_settings or settings
        self._client = client

    def _validate_configuration(self) -> None:
        required_values = (
            self._settings.aws_access_key_id.strip(),
            self._settings.aws_secret_access_key.strip(),
            self._settings.aws_region.strip(),
            self._settings.s3_bucket_name.strip(),
        )
        if not all(required_values):
            raise S3ConfigurationError(
                "Upload service is unavailable because AWS S3 storage is not fully configured."
            )

        if self._settings.s3_presigned_url_expiry_seconds <= 0:
            raise S3ConfigurationError(
                "Upload service configuration has an invalid presigned URL expiry."
            )

    def _get_client(self) -> BaseClient:
        if self._client is not None:
            return self._client

        self._validate_configuration()
        region = self._settings.aws_region.strip()
        return boto3.client(
            "s3",
            aws_access_key_id=self._settings.aws_access_key_id.strip(),
            aws_secret_access_key=self._settings.aws_secret_access_key.strip(),
            region_name=region,
            endpoint_url=f"https://s3.{region}.amazonaws.com",
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "virtual"},
            ),
        )

    def create_presigned_put_url(
        self,
        *,
        filename: str,
        content_type: str,
    ) -> PresignedUploadPayload:
        """Generate a private S3 PUT presigned URL without public-read ACLs."""
        self._validate_configuration()
        object_key = build_video_object_key(filename, content_type)
        expires_in = self._settings.s3_presigned_url_expiry_seconds

        try:
            client = self._get_client()
            upload_url: str = client.generate_presigned_url(
                ClientMethod="put_object",
                Params={
                    "Bucket": self._settings.s3_bucket_name.strip(),
                    "Key": object_key,
                    "ContentType": content_type,
                },
                ExpiresIn=expires_in,
                HttpMethod="PUT",
            )
        except S3ConfigurationError:
            raise
        except (BotoCoreError, ClientError) as exc:
            logger.warning("Failed to sign S3 presigned PUT URL (%s).", type(exc).__name__)
            raise S3PresignError(
                "Unable to generate a video upload URL right now. Please try again."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected S3 presign failure (%s).", type(exc).__name__)
            raise S3PresignError(
                "Unable to generate a video upload URL right now. Please try again."
            ) from exc

        return PresignedUploadPayload(
            upload_url=upload_url,
            object_key=object_key,
            required_headers={"Content-Type": content_type},
            expires_in=expires_in,
        )

    def verify_object_exists(self, object_key: str) -> S3ObjectMetadata:
        """Verify via S3 HeadObject that the uploaded video exists and is non-empty."""
        self._validate_configuration()

        try:
            client = self._get_client()
            head = client.head_object(
                Bucket=self._settings.s3_bucket_name.strip(),
                Key=object_key,
            )
        except S3ConfigurationError:
            raise
        except ClientError as exc:
            error_info = exc.response.get("Error", {}) if hasattr(exc, "response") else {}
            error_code = str(error_info.get("Code", ""))
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")

            if error_code in {"404", "NoSuchKey", "NotFound"} or status_code == 404:
                raise S3ObjectNotFoundError(
                    "Uploaded video was not found in S3 storage. Please upload the video first."
                ) from exc

            if error_code in {"403", "AccessDenied", "Forbidden"} or status_code == 403:
                logger.warning("S3 HeadObject denied (%s).", error_code or "403")
                raise S3ObjectAccessError(
                    "Unable to access the uploaded video in S3 storage."
                ) from exc

            logger.warning("S3 HeadObject failed (%s).", type(exc).__name__)
            raise S3ObjectAccessError(
                "Unable to verify the uploaded video in S3 storage right now."
            ) from exc
        except BotoCoreError as exc:
            logger.warning("S3 HeadObject connection failure (%s).", type(exc).__name__)
            raise S3ObjectAccessError(
                "Unable to verify the uploaded video in S3 storage right now."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected S3 HeadObject failure (%s).", type(exc).__name__)
            raise S3ObjectAccessError(
                "Unable to verify the uploaded video in S3 storage right now."
            ) from exc

        content_length = int(head.get("ContentLength", 0))
        if content_length <= 0:
            raise S3ObjectAccessError("Uploaded S3 video object is empty.")

        if content_length > self._settings.max_video_upload_size_bytes:
            raise S3ObjectAccessError(
                f"Uploaded S3 video object exceeds the {self._settings.max_video_upload_size_mb} MB limit."
            )

        return S3ObjectMetadata(
            object_key=object_key,
            content_length=content_length,
            content_type=head.get("ContentType"),
        )


def get_s3_service() -> S3Service:
    """FastAPI dependency returning an S3Service bound to application settings."""
    return S3Service(app_settings=settings)
