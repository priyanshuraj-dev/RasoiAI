import hmac
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import Settings, settings
from app.core.pagination import (
    InvalidPaginationCursorError,
    decode_pagination_cursor,
    derive_cursor_hmac_key,
    encode_pagination_cursor,
)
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


def to_dynamodb_compatible(value: Any) -> Any:
    """Convert Python floats recursively to Decimal for DynamoDB compatibility."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: to_dynamodb_compatible(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_dynamodb_compatible(item) for item in value]
    return value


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
        user_id: str | None = None,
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
        if user_id is not None:
            cleaned_user_id = user_id.strip()
            if not cleaned_user_id:
                raise ValueError("user_id must not be empty when provided.")
            item["user_id"] = cleaned_user_id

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

    @staticmethod
    def _is_deleted_item(item: dict[str, Any]) -> bool:
        return (
            item.get("status") == JobStatus.DELETED.value
            or bool(item.get("deleted_at"))
        )

    @staticmethod
    def _ensure_job_owner(
        item: dict[str, Any],
        expected_user_id: str,
        *,
        allow_deleted: bool = False,
    ) -> None:
        """Verify job ownership without disclosing existence of unowned, legacy, or deleted jobs."""
        stored_user_id = item.get("user_id")
        if (
            not isinstance(stored_user_id, str)
            or not stored_user_id.strip()
            or not hmac.compare_digest(stored_user_id.strip(), expected_user_id.strip())
        ):
            raise JobNotFoundError("Processing job was not found.")
        if not allow_deleted and DynamoDBService._is_deleted_item(item):
            raise JobNotFoundError("Processing job was not found.")

    def get_job(
        self,
        job_id: str,
        *,
        consistent_read: bool = False,
        expected_user_id: str | None = None,
        allow_deleted: bool = False,
    ) -> dict[str, Any]:
        """Retrieve a single job by its partition key (no table Scan)."""
        self._validate_configuration()

        try:
            table = self._get_table()
            get_kwargs: dict[str, Any] = {"Key": {"job_id": job_id}}
            if consistent_read:
                get_kwargs["ConsistentRead"] = True
            response = table.get_item(**get_kwargs)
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
        if expected_user_id is not None:
            self._ensure_job_owner(item, expected_user_id, allow_deleted=allow_deleted)
        elif not allow_deleted and self._is_deleted_item(item):
            raise JobNotFoundError("Processing job was not found.")
        return item

    def _execute_conditional_update(
        self,
        *,
        job_id: str,
        update_expression: str,
        condition_expression: str,
        expression_values: dict[str, Any],
        expression_names: dict[str, str] | None = None,
        fallback_attributes: dict[str, Any],
        operation_label: str,
    ) -> dict[str, Any]:
        """Run a conditional DynamoDB UpdateItem and return updated attributes."""
        self._validate_configuration()
        update_kwargs: dict[str, Any] = {
            "Key": {"job_id": job_id},
            "UpdateExpression": update_expression,
            "ConditionExpression": condition_expression,
            "ExpressionAttributeValues": expression_values,
            "ReturnValues": "ALL_NEW",
        }
        if expression_names:
            update_kwargs["ExpressionAttributeNames"] = expression_names

        try:
            table = self._get_table()
            response = table.update_item(**update_kwargs)
        except DynamoDBConfigurationError:
            raise
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code", "")
            if error_code == "ConditionalCheckFailedException":
                raise JobConflictError(
                    "Job status was modified concurrently. Please refresh and try again."
                ) from exc
            logger.warning("DynamoDB %s failed (%s).", operation_label, error_code or type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to update the processing job right now. Please try again."
            ) from exc
        except BotoCoreError as exc:
            logger.warning("DynamoDB %s connection error (%s).", operation_label, type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to update the processing job right now. Please try again."
            ) from exc
        except Exception as exc:
            logger.warning("Unexpected DynamoDB %s error (%s).", operation_label, type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to update the processing job right now. Please try again."
            ) from exc

        return response.get("Attributes") or fallback_attributes

    def update_job_status(
        self,
        job_id: str,
        new_status: JobStatus,
        *,
        expected_user_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate status transition and atomically update job status and updated_at."""
        current_item = self.get_job(job_id, expected_user_id=expected_user_id)
        current_status = JobStatus(current_item["status"])

        if new_status not in ALLOWED_STATUS_TRANSITIONS[current_status]:
            raise InvalidStatusTransitionError(
                f"Cannot transition job status from '{current_status.value}' to '{new_status.value}'."
            )

        updated_at = utc_now_iso()
        next_stage = STAGE_FOR_STATUS[new_status]
        condition_expr = "attribute_exists(job_id) AND #status = :expected_status"
        expression_values: dict[str, Any] = {
            ":new_status": new_status.value,
            ":updated_at": updated_at,
            ":current_stage": next_stage,
            ":expected_status": current_status.value,
        }
        if expected_user_id is not None:
            condition_expr += " AND user_id = :expected_user_id"
            expression_values[":expected_user_id"] = expected_user_id.strip()

        return self._execute_conditional_update(
            job_id=job_id,
            update_expression=(
                "SET #status = :new_status, updated_at = :updated_at, current_stage = :current_stage"
            ),
            condition_expression=condition_expr,
            expression_names={"#status": "status"},
            expression_values=expression_values,
            fallback_attributes={
                **current_item,
                "status": new_status.value,
                "current_stage": next_stage,
                "updated_at": updated_at,
            },
            operation_label="update_job_status",
        )

    def begin_preprocessing(
        self,
        job_id: str,
        *,
        expected_user_id: str | None = None,
    ) -> dict[str, Any]:
        """Lock an uploaded or queued job into processing at the preprocessing stage."""
        current_item = self.get_job(
            job_id,
            consistent_read=True,
            expected_user_id=expected_user_id,
        )
        current_status = JobStatus(current_item["status"])

        if current_status not in {JobStatus.UPLOADED, JobStatus.QUEUED}:
            raise InvalidStatusTransitionError(
                f"Job cannot start preprocessing from status '{current_status.value}'."
            )

        updated_at = utc_now_iso()
        condition_expr = "attribute_exists(job_id) AND #status = :expected_status"
        expression_values: dict[str, Any] = {
            ":new_status": JobStatus.PROCESSING.value,
            ":current_stage": "preprocessing",
            ":updated_at": updated_at,
            ":expected_status": current_status.value,
        }
        if expected_user_id is not None:
            condition_expr += " AND user_id = :expected_user_id"
            expression_values[":expected_user_id"] = expected_user_id.strip()

        return self._execute_conditional_update(
            job_id=job_id,
            update_expression=(
                "SET #status = :new_status, current_stage = :current_stage, updated_at = :updated_at"
            ),
            condition_expression=condition_expr,
            expression_names={"#status": "status"},
            expression_values=expression_values,
            fallback_attributes={
                **current_item,
                "status": JobStatus.PROCESSING.value,
                "current_stage": "preprocessing",
                "updated_at": updated_at,
            },
            operation_label="begin_preprocessing",
        )

    def complete_preprocessing(
        self,
        *,
        job_id: str,
        audio_s3_key: str,
        metadata_s3_key: str,
        video_metadata: dict[str, Any],
    ) -> dict[str, Any]:
        """Save extracted preprocessing artifact keys and video metadata conditionally."""
        updated_at = utc_now_iso()
        dynamo_metadata = to_dynamodb_compatible(video_metadata)

        return self._execute_conditional_update(
            job_id=job_id,
            update_expression=(
                "SET current_stage = :current_stage, "
                "audio_s3_key = :audio_s3_key, "
                "metadata_s3_key = :metadata_s3_key, "
                "video_metadata = :video_metadata, "
                "updated_at = :updated_at"
            ),
            condition_expression="attribute_exists(job_id) AND #status = :expected_status",
            expression_names={"#status": "status"},
            expression_values={
                ":current_stage": "preprocessing",
                ":audio_s3_key": audio_s3_key,
                ":metadata_s3_key": metadata_s3_key,
                ":video_metadata": dynamo_metadata,
                ":updated_at": updated_at,
                ":expected_status": JobStatus.PROCESSING.value,
            },
            fallback_attributes={
                "job_id": job_id,
                "status": JobStatus.PROCESSING.value,
                "current_stage": "preprocessing",
                "audio_s3_key": audio_s3_key,
                "metadata_s3_key": metadata_s3_key,
                "video_metadata": dynamo_metadata,
                "updated_at": updated_at,
            },
            operation_label="complete_preprocessing",
        )

    def fail_preprocessing(self, *, job_id: str, error_message: str) -> dict[str, Any]:
        """Mark a processing job as failed at the preprocessing stage."""
        return self.fail_pipeline(
            job_id=job_id,
            stage="preprocessing",
            error_message=error_message,
        )

    def update_pipeline_stage(
        self,
        *,
        job_id: str,
        stage: str,
        extra_attributes: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Conditionally advance current_stage and timestamps while status is processing."""
        updated_at = utc_now_iso()
        set_clauses = [
            "current_stage = :current_stage",
            "updated_at = :updated_at",
        ]
        expression_values: dict[str, Any] = {
            ":current_stage": stage,
            ":updated_at": updated_at,
            ":expected_status": JobStatus.PROCESSING.value,
        }
        expression_names: dict[str, str] = {"#status": "status"}
        fallback_extra: dict[str, Any] = {}

        if extra_attributes:
            for idx, (attr_name, attr_value) in enumerate(extra_attributes.items()):
                placeholder_name = f"#attr_{idx}"
                placeholder_val = f":attr_{idx}"
                expression_names[placeholder_name] = attr_name
                expression_values[placeholder_val] = to_dynamodb_compatible(attr_value)
                set_clauses.append(f"{placeholder_name} = {placeholder_val}")
                fallback_extra[attr_name] = to_dynamodb_compatible(attr_value)

        return self._execute_conditional_update(
            job_id=job_id,
            update_expression="SET " + ", ".join(set_clauses),
            condition_expression="attribute_exists(job_id) AND #status = :expected_status",
            expression_names=expression_names,
            expression_values=expression_values,
            fallback_attributes={
                "job_id": job_id,
                "status": JobStatus.PROCESSING.value,
                "current_stage": stage,
                "updated_at": updated_at,
                **fallback_extra,
            },
            operation_label="update_pipeline_stage",
        )

    def complete_pipeline(
        self,
        *,
        job_id: str,
        recipe_s3_key: str,
        artifacts: dict[str, str],
        recipe_summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically transition a processing job to completed with S3 artifact pointers."""
        now = utc_now_iso()
        set_clauses = [
            "#status = :new_status",
            "current_stage = :current_stage",
            "recipe_s3_key = :recipe_s3_key",
            "artifacts = :artifacts",
            "completed_at = :completed_at",
            "updated_at = :updated_at",
        ]
        expression_values: dict[str, Any] = {
            ":new_status": JobStatus.COMPLETED.value,
            ":current_stage": STAGE_FOR_STATUS[JobStatus.COMPLETED],
            ":recipe_s3_key": recipe_s3_key,
            ":artifacts": dict(artifacts),
            ":completed_at": now,
            ":updated_at": now,
            ":expected_status": JobStatus.PROCESSING.value,
        }
        fallback_recipe: dict[str, Any] = {}
        if recipe_summary is not None:
            set_clauses.append("recipe = :recipe")
            dynamo_summary = to_dynamodb_compatible(recipe_summary)
            expression_values[":recipe"] = dynamo_summary
            fallback_recipe["recipe"] = dynamo_summary

        return self._execute_conditional_update(
            job_id=job_id,
            update_expression="SET " + ", ".join(set_clauses) + " REMOVE error_message",
            condition_expression="attribute_exists(job_id) AND #status = :expected_status",
            expression_names={"#status": "status"},
            expression_values=expression_values,
            fallback_attributes={
                "job_id": job_id,
                "status": JobStatus.COMPLETED.value,
                "current_stage": STAGE_FOR_STATUS[JobStatus.COMPLETED],
                "recipe_s3_key": recipe_s3_key,
                "artifacts": dict(artifacts),
                "completed_at": now,
                "updated_at": now,
                **fallback_recipe,
            },
            operation_label="complete_pipeline",
        )

    def fail_pipeline(
        self,
        *,
        job_id: str,
        stage: str,
        error_message: str,
    ) -> dict[str, Any]:
        """Mark a processing job as failed at a specific pipeline stage with safe error details."""
        now = utc_now_iso()
        return self._execute_conditional_update(
            job_id=job_id,
            update_expression=(
                "SET #status = :new_status, "
                "current_stage = :current_stage, "
                "error_message = :error_message, "
                "failed_at = :failed_at, "
                "updated_at = :updated_at"
            ),
            condition_expression="attribute_exists(job_id) AND #status = :expected_status",
            expression_names={"#status": "status"},
            expression_values={
                ":new_status": JobStatus.FAILED.value,
                ":current_stage": stage,
                ":error_message": error_message,
                ":failed_at": now,
                ":updated_at": now,
                ":expected_status": JobStatus.PROCESSING.value,
            },
            fallback_attributes={
                "job_id": job_id,
                "status": JobStatus.FAILED.value,
                "current_stage": stage,
                "error_message": error_message,
                "failed_at": now,
                "updated_at": now,
            },
            operation_label="fail_pipeline",
        )

    def list_user_completed_recipes(
        self,
        *,
        user_id: str,
        limit: int = 12,
        cursor: str | None = None,
        max_evaluated_items: int | None = None,
    ) -> tuple[list[dict[str, Any]], str | None, int]:
        """Query the user_id-created_at-index GSI newest-first with bounded evaluation and signed cursors."""
        self._validate_configuration()
        cleaned_user_id = user_id.strip()
        if not cleaned_user_id:
            raise ValueError("user_id must not be empty.")

        page_limit = max(1, min(int(limit), 50))
        evaluation_budget = max(
            page_limit,
            int(
                max_evaluated_items
                if max_evaluated_items is not None
                else self._settings.recipes_page_max_evaluated_items
            ),
        )
        index_name = self._settings.dynamodb_user_id_index_name.strip()
        if not index_name:
            raise DynamoDBConfigurationError(
                "Recipe history service is unavailable because the DynamoDB GSI is not configured."
            )

        hmac_key = derive_cursor_hmac_key(self._settings)
        exclusive_start_key: dict[str, str] | None = None
        if cursor is not None and cursor.strip():
            exclusive_start_key = decode_pagination_cursor(
                cursor,
                expected_user_id=cleaned_user_id,
                secret_key=hmac_key,
            )

        collected: list[dict[str, Any]] = []
        evaluated_count = 0
        last_evaluated_key: dict[str, Any] | None = None

        try:
            table = self._get_table()
            while len(collected) < page_limit and evaluated_count < evaluation_budget:
                remaining_needed = page_limit - len(collected)
                remaining_budget = evaluation_budget - evaluated_count
                batch_limit = max(1, min(remaining_needed, remaining_budget))

                query_kwargs: dict[str, Any] = {
                    "IndexName": index_name,
                    "KeyConditionExpression": "user_id = :user_id",
                    "FilterExpression": (
                        "#status = :completed AND attribute_exists(recipe_s3_key) "
                        "AND attribute_not_exists(deleted_at)"
                    ),
                    "ExpressionAttributeNames": {"#status": "status"},
                    "ExpressionAttributeValues": {
                        ":user_id": cleaned_user_id,
                        ":completed": JobStatus.COMPLETED.value,
                    },
                    "ScanIndexForward": False,
                    "Limit": batch_limit,
                }
                if exclusive_start_key is not None:
                    query_kwargs["ExclusiveStartKey"] = exclusive_start_key

                response = table.query(**query_kwargs)
                batch_items = response.get("Items") or []
                scanned_in_batch = response.get("ScannedCount")
                if isinstance(scanned_in_batch, int) and scanned_in_batch >= 0:
                    evaluated_count += scanned_in_batch
                else:
                    evaluated_count += max(len(batch_items), 1)

                for item in batch_items:
                    if self._is_deleted_item(item):
                        continue
                    stored_uid = item.get("user_id")
                    if not isinstance(stored_uid, str) or not hmac.compare_digest(
                        stored_uid.strip(), cleaned_user_id
                    ):
                        continue
                    if item.get("status") != JobStatus.COMPLETED.value:
                        continue
                    if not str(item.get("recipe_s3_key") or "").strip():
                        continue
                    collected.append(item)
                    if len(collected) >= page_limit:
                        break

                raw_last_key = response.get("LastEvaluatedKey")
                last_evaluated_key = raw_last_key if isinstance(raw_last_key, dict) else None
                if last_evaluated_key is None:
                    break
                exclusive_start_key = {
                    k: str(v) for k, v in last_evaluated_key.items()
                }
        except (DynamoDBConfigurationError, InvalidPaginationCursorError):
            raise
        except (BotoCoreError, ClientError) as exc:
            logger.warning("DynamoDB list_user_completed_recipes failed (%s).", type(exc).__name__)
            raise DynamoDBServiceError(
                "Unable to load your saved recipes right now. Please try again."
            ) from exc
        except Exception as exc:
            logger.warning(
                "Unexpected DynamoDB list_user_completed_recipes error (%s).",
                type(exc).__name__,
            )
            raise DynamoDBServiceError(
                "Unable to load your saved recipes right now. Please try again."
            ) from exc

        next_cursor: str | None = None
        if last_evaluated_key is not None:
            next_cursor = encode_pagination_cursor(
                last_evaluated_key=last_evaluated_key,
                user_id=cleaned_user_id,
                secret_key=hmac_key,
            )

        return collected, next_cursor, evaluated_count

    def begin_recipe_deletion(
        self,
        job_id: str,
        *,
        expected_user_id: str,
    ) -> dict[str, Any]:
        """Conditionally mark a completed job as deleted prior to idempotent S3 cleanup."""
        current_item = self.get_job(
            job_id,
            consistent_read=True,
            expected_user_id=expected_user_id,
            allow_deleted=True,
        )
        current_status = JobStatus(current_item["status"])
        cleanup_status = str(current_item.get("s3_cleanup_status") or "").strip().lower()

        if current_status == JobStatus.DELETED:
            if cleanup_status == "completed":
                raise JobNotFoundError("Processing job was not found.")
            # Retry path: item is already marked deleted with pending S3 cleanup.
            now = utc_now_iso()
            return self._execute_conditional_update(
                job_id=job_id,
                update_expression=(
                    "SET s3_cleanup_status = :pending, updated_at = :updated_at"
                ),
                condition_expression=(
                    "attribute_exists(job_id) AND user_id = :expected_user_id "
                    "AND #status = :deleted AND s3_cleanup_status <> :cleanup_completed"
                ),
                expression_names={"#status": "status"},
                expression_values={
                    ":pending": "pending",
                    ":updated_at": now,
                    ":expected_user_id": expected_user_id.strip(),
                    ":deleted": JobStatus.DELETED.value,
                    ":cleanup_completed": "completed",
                },
                fallback_attributes={
                    **current_item,
                    "s3_cleanup_status": "pending",
                    "updated_at": now,
                },
                operation_label="retry_recipe_deletion",
            )

        if current_status != JobStatus.COMPLETED:
            raise InvalidStatusTransitionError(
                f"Cannot delete recipe while job is in '{current_status.value}' status. Only completed recipes can be deleted."
            )

        now = utc_now_iso()
        return self._execute_conditional_update(
            job_id=job_id,
            update_expression=(
                "SET #status = :deleted, "
                "current_stage = :deleted_stage, "
                "deleted_at = :deleted_at, "
                "s3_cleanup_status = :pending, "
                "updated_at = :updated_at"
            ),
            condition_expression=(
                "attribute_exists(job_id) AND user_id = :expected_user_id "
                "AND #status = :completed AND attribute_not_exists(deleted_at)"
            ),
            expression_names={"#status": "status"},
            expression_values={
                ":deleted": JobStatus.DELETED.value,
                ":deleted_stage": STAGE_FOR_STATUS[JobStatus.DELETED],
                ":deleted_at": now,
                ":pending": "pending",
                ":updated_at": now,
                ":expected_user_id": expected_user_id.strip(),
                ":completed": JobStatus.COMPLETED.value,
            },
            fallback_attributes={
                **current_item,
                "status": JobStatus.DELETED.value,
                "current_stage": STAGE_FOR_STATUS[JobStatus.DELETED],
                "deleted_at": now,
                "s3_cleanup_status": "pending",
                "updated_at": now,
            },
            operation_label="begin_recipe_deletion",
        )

    def complete_recipe_deletion(
        self,
        job_id: str,
        *,
        expected_user_id: str,
    ) -> dict[str, Any]:
        """Record that S3 artifact cleanup finished for a deleted recipe job."""
        now = utc_now_iso()
        return self._execute_conditional_update(
            job_id=job_id,
            update_expression=(
                "SET s3_cleanup_status = :completed, "
                "s3_cleaned_at = :cleaned_at, "
                "updated_at = :updated_at"
            ),
            condition_expression=(
                "attribute_exists(job_id) AND user_id = :expected_user_id "
                "AND #status = :deleted"
            ),
            expression_names={"#status": "status"},
            expression_values={
                ":completed": "completed",
                ":cleaned_at": now,
                ":updated_at": now,
                ":expected_user_id": expected_user_id.strip(),
                ":deleted": JobStatus.DELETED.value,
            },
            fallback_attributes={
                "job_id": job_id,
                "status": JobStatus.DELETED.value,
                "s3_cleanup_status": "completed",
                "s3_cleaned_at": now,
                "updated_at": now,
            },
            operation_label="complete_recipe_deletion",
        )


def get_dynamodb_service() -> DynamoDBService:
    """FastAPI dependency returning a DynamoDBService bound to application settings."""
    return DynamoDBService(app_settings=settings)
