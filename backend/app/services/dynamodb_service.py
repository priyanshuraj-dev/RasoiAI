import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import Settings, settings
from app.schemas.jobs import (
    ALLOWED_STATUS_TRANSITIONS,
    STAGE_FOR_STATUS,
    JobStatus,
)

logger = logging.getLogger(__name__)


class DynamoDBConfigurationError(Exception):
    """Raised when required AWS DynamoDB configuration is missing."""


class DynamoDBServiceError(Exception):
    """Raised when a DynamoDB API call fails unexpectedly."""


class JobNotFoundError(Exception):
    """Raised when a requested job does not exist in DynamoDB."""


class JobConflictError(Exception):
    """Raised when a conditional DynamoDB write fails due to conflict."""


class InvalidStatusTransitionError(Exception):
    """Raised when attempting an unsupported job status transition."""


def utc_now_iso() -> str:
    """Return the current UTC timestamp formatted as ISO-8601 with Z suffix."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class DynamoDBService:
    """Reusable Amazon DynamoDB helper for video processing job persistence."""

    def __init__(
        self,
        app_settings: Settings | None = None,
        table: Any | None = None,
    ) -> None:
        self._settings = app_settings or settings
        self._table = table

    def _validate_configuration(self) -> None:
        required_values = (
            self._settings.aws_access_key_id.strip(),
            self._settings.aws_secret_access_key.strip(),
            self._settings.aws_region.strip(),
            self._settings.dynamodb_table_name.strip(),
        )
        if not all(required_values):
            raise DynamoDBConfigurationError(
                "Job service is unavailable because DynamoDB storage is not fully configured."
            )

    def _get_table(self) -> Any:
        if self._table is not None:
            return self._table

        self._validate_configuration()
        resource = boto3.resource(
            "dynamodb",
            aws_access_key_id=self._settings.aws_access_key_id.strip(),
            aws_secret_access_key=self._settings.aws_secret_access_key.strip(),
            region_name=self._settings.aws_region.strip(),
        )
        return resource.Table(self._settings.dynamodb_table_name.strip())

    def create_job(
        self,
        *,
        filename: str,
        s3_object_key: str,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist a new processing job with conditional write protection."""
        self._validate_configuration()
        now = utc_now_iso()
        resolved_job_id = job_id or str(uuid.uuid4())

        item: dict[str, Any] = {
            "job_id": resolved_job_id,
            "filename": filename,
            "s3_object_key": s3_object_key,
            "status": JobStatus.UPLOADED.value,
            "current_stage": STAGE_FOR_STATUS[JobStatus.UPLOADED],
            "created_at": now,
            "updated_at": now,
        }

        try:
            table = self._get_table()
            table.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(job_id)",
            )
        except DynamoDBConfigurationError:
            raise
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code", "")
            if error_code == "ConditionalCheckFailedException":
                raise JobConflictError(
                    "A processing job with this ID already exists. Please retry."
                ) from exc
            logger.warning("DynamoDB create_job failed (%s).", error_code or type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to create the processing job right now. Please try again."
            ) from exc
        except BotoCoreError as exc:
            logger.warning("DynamoDB create_job connection error (%s).", type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to create the processing job right now. Please try again."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected DynamoDB create_job error (%s).", type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to create the processing job right now. Please try again."
            ) from exc

        return item

    def get_job(self, job_id: str) -> dict[str, Any]:
        """Retrieve a single job by its partition key (no table Scan)."""
        self._validate_configuration()

        try:
            table = self._get_table()
            response = table.get_item(Key={"job_id": job_id})
        except DynamoDBConfigurationError:
            raise
        except (BotoCoreError, ClientError) as exc:
            logger.warning("DynamoDB get_job failed (%s).", type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to retrieve the processing job right now. Please try again."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected DynamoDB get_job error (%s).", type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to retrieve the processing job right now. Please try again."
            ) from exc

        item = response.get("Item")
        if not item:
            raise JobNotFoundError("Processing job was not found.")
        return item

    def update_job_status(self, job_id: str, new_status: JobStatus) -> dict[str, Any]:
        """Validate status transition and atomically update job status and updated_at."""
        current_item = self.get_job(job_id)
        current_status = JobStatus(current_item["status"])

        if new_status not in ALLOWED_STATUS_TRANSITIONS[current_status]:
            raise InvalidStatusTransitionError(
                f"Cannot transition job status from '{current_status.value}' to '{new_status.value}'."
            )

        updated_at = utc_now_iso()
        next_stage = STAGE_FOR_STATUS[new_status]

        try:
            table = self._get_table()
            response = table.update_item(
                Key={"job_id": job_id},
                UpdateExpression=(
                    "SET #status = :new_status, updated_at = :updated_at, current_stage = :current_stage"
                ),
                ConditionExpression="attribute_exists(job_id) AND #status = :expected_status",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":new_status": new_status.value,
                    ":updated_at": updated_at,
                    ":current_stage": next_stage,
                    ":expected_status": current_status.value,
                },
                ReturnValues="ALL_NEW",
            )
        except DynamoDBConfigurationError:
            raise
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code", "")
            if error_code == "ConditionalCheckFailedException":
                raise JobConflictError(
                    "Job status was modified concurrently. Please refresh and try again."
                ) from exc
            logger.warning("DynamoDB update_job_status failed (%s).", error_code or type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to update the processing job status right now. Please try again."
            ) from exc
        except BotoCoreError as exc:
            logger.warning("DynamoDB update_job_status connection error (%s).", type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to update the processing job status right now. Please try again."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected DynamoDB update_job_status error (%s).", type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to update the processing job status right now. Please try again."
            ) from exc

        return response.get("Attributes") or {
            **current_item,
            "status": new_status.value,
            "current_stage": next_stage,
            "updated_at": updated_at,
        }


def get_dynamodb_service() -> DynamoDBService:
    """FastAPI dependency returning a DynamoDBService bound to application settings."""
    return DynamoDBService(app_settings=settings)
