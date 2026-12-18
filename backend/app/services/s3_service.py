import json
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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


class S3UploadError(Exception):
    """Raised when uploading a processed artifact to S3 fails."""


class S3DeleteError(Exception):
    """Raised when deleting S3 objects fails or returns partial errors."""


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

    def download_file(self, object_key: str, destination_path: Path) -> None:
        """Download an S3 object to a temporary local path without exposing credentials."""
        self._validate_configuration()

        try:
            client = self._get_client()
            client.download_file(
                Bucket=self._settings.s3_bucket_name.strip(),
                Key=object_key,
                Filename=str(destination_path),
            )
        except S3ConfigurationError:
            raise
        except ClientError as exc:
            error_info = exc.response.get("Error", {}) if hasattr(exc, "response") else {}
            error_code = str(error_info.get("Code", ""))
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")

            if error_code in {"404", "NoSuchKey", "NotFound"} or status_code == 404:
                raise S3ObjectNotFoundError(
                    "Source video was not found in S3 storage."
                ) from exc

            logger.warning("S3 download_file failed (%s).", error_code or type(exc).__name__)
            raise S3ObjectAccessError(
                "Unable to download the source video from S3 storage."
            ) from exc
        except BotoCoreError as exc:
            logger.warning("S3 download_file connection failure (%s).", type(exc).__name__)
            raise S3ObjectAccessError(
                "Unable to download the source video from S3 storage."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected S3 download_file failure (%s).", type(exc).__name__)
            raise S3ObjectAccessError(
                "Unable to download the source video from S3 storage."
            ) from exc

    def read_json(self, object_key: str) -> dict[str, Any]:
        """Download and parse a private JSON artifact from S3 without exposing credentials."""
        self._validate_configuration()

        try:
            client = self._get_client()
            response = client.get_object(
                Bucket=self._settings.s3_bucket_name.strip(),
                Key=object_key,
            )
            body = response["Body"].read()
            parsed = json.loads(body.decode("utf-8"))
        except S3ConfigurationError:
            raise
        except ClientError as exc:
            error_info = exc.response.get("Error", {}) if hasattr(exc, "response") else {}
            error_code = str(error_info.get("Code", ""))
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if error_code in {"404", "NoSuchKey", "NotFound"} or status_code == 404:
                raise S3ObjectNotFoundError(
                    "Requested artifact was not found in S3 storage."
                ) from exc
            logger.warning("S3 get_object failed (%s).", error_code or type(exc).__name__)
            raise S3ObjectAccessError(
                "Unable to read the requested artifact from S3 storage."
            ) from exc
        except (BotoCoreError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.warning("S3 read_json failure (%s).", type(exc).__name__)
            raise S3ObjectAccessError(
                "Unable to parse the requested JSON artifact from S3 storage."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected S3 read_json failure (%s).", type(exc).__name__)
            raise S3ObjectAccessError(
                "Unable to read the requested artifact from S3 storage."
            ) from exc

        if not isinstance(parsed, dict):
            raise S3ObjectAccessError("Requested JSON artifact must be a JSON object.")
        return parsed

    def upload_file(self, source_path: Path, object_key: str, content_type: str) -> None:
        """Upload a local artifact privately to S3 without public-read ACLs."""
        self._validate_configuration()

        try:
            client = self._get_client()
            client.upload_file(
                Filename=str(source_path),
                Bucket=self._settings.s3_bucket_name.strip(),
                Key=object_key,
                ExtraArgs={"ContentType": content_type},
            )
        except S3ConfigurationError:
            raise
        except (BotoCoreError, ClientError) as exc:
            logger.warning("S3 upload_file failed (%s).", type(exc).__name__)
            raise S3UploadError(
                "Unable to upload processed artifact to S3 storage."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected S3 upload_file failure (%s).", type(exc).__name__)
            raise S3UploadError(
                "Unable to upload processed artifact to S3 storage."
            ) from exc

    def upload_json(self, payload: dict[str, Any], object_key: str) -> None:
        """Serialize and upload a JSON artifact privately to S3."""
        self._validate_configuration()
        body = json.dumps(payload, indent=2).encode("utf-8")

        try:
            client = self._get_client()
            client.put_object(
                Bucket=self._settings.s3_bucket_name.strip(),
                Key=object_key,
                Body=body,
                ContentType="application/json",
            )
        except S3ConfigurationError:
            raise
        except (BotoCoreError, ClientError) as exc:
            logger.warning("S3 upload_json failed (%s).", type(exc).__name__)
            raise S3UploadError(
                "Unable to upload processed metadata to S3 storage."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected S3 upload_json failure (%s).", type(exc).__name__)
            raise S3UploadError(
                "Unable to upload processed metadata to S3 storage."
            ) from exc

    def list_object_keys_with_prefix(self, prefix: str) -> list[str]:
        """List all S3 object keys under a validated prefix without exposing credentials."""
        self._validate_configuration()
        cleaned_prefix = prefix.strip()
        if not cleaned_prefix or not cleaned_prefix.startswith("processed/"):
            raise ValueError("S3 listing prefix must be within 'processed/'.")

        bucket = self._settings.s3_bucket_name.strip()
        keys: list[str] = []
        continuation_token: str | None = None

        try:
            client = self._get_client()
            while True:
                list_kwargs: dict[str, Any] = {
                    "Bucket": bucket,
                    "Prefix": cleaned_prefix,
                }
                if continuation_token:
                    list_kwargs["ContinuationToken"] = continuation_token
                response = client.list_objects_v2(**list_kwargs)
                for obj in response.get("Contents", []) or []:
                    key = obj.get("Key")
                    if isinstance(key, str) and key.strip():
                        keys.append(key.strip())
                if not response.get("IsTruncated"):
                    break
                continuation_token = response.get("NextContinuationToken")
                if not continuation_token:
                    break
        except S3ConfigurationError:
            raise
        except (BotoCoreError, ClientError) as exc:
            logger.warning("S3 list_objects_v2 failed (%s).", type(exc).__name__)
            raise S3DeleteError(
                "Unable to enumerate stored recipe artifacts for deletion."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected S3 list_objects_v2 failure (%s).", type(exc).__name__)
            raise S3DeleteError(
                "Unable to enumerate stored recipe artifacts for deletion."
            ) from exc

        return keys

    def delete_objects(self, object_keys: list[str]) -> int:
        """Delete S3 object keys idempotently in batches; raise S3DeleteError on any failure."""
        self._validate_configuration()
        unique_keys = list(
            dict.fromkeys(
                key.strip()
                for key in object_keys
                if isinstance(key, str) and key.strip()
            )
        )
        if not unique_keys:
            return 0

        bucket = self._settings.s3_bucket_name.strip()
        deleted_count = 0

        try:
            client = self._get_client()
            for start in range(0, len(unique_keys), 1000):
                batch = unique_keys[start : start + 1000]
                response = client.delete_objects(
                    Bucket=bucket,
                    Delete={
                        "Objects": [{"Key": key} for key in batch],
                        "Quiet": True,
                    },
                )
                errors = response.get("Errors") or []
                if errors:
                    logger.warning("S3 delete_objects returned %s error(s).", len(errors))
                    raise S3DeleteError(
                        "Unable to delete all stored recipe files right now. Please retry deletion."
                    )
                deleted_count += len(batch)
        except (S3ConfigurationError, S3DeleteError):
            raise
        except (BotoCoreError, ClientError) as exc:
            logger.warning("S3 delete_objects failed (%s).", type(exc).__name__)
            raise S3DeleteError(
                "Unable to delete stored recipe files right now. Please retry deletion."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected S3 delete_objects failure (%s).", type(exc).__name__)
            raise S3DeleteError(
                "Unable to delete stored recipe files right now. Please retry deletion."
            ) from exc

        return deleted_count


def get_s3_service() -> S3Service:
    """FastAPI dependency returning an S3Service bound to application settings."""
    return S3Service(app_settings=settings)
