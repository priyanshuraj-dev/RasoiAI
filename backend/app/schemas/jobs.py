import re
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.upload import ALLOWED_VIDEO_CONTENT_TYPES, extract_basename

ALLOWED_VIDEO_EXTENSIONS = set(ALLOWED_VIDEO_CONTENT_TYPES.values())

_UPLOAD_KEY_PATTERN = re.compile(
    r"^uploads/"
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})/"
    r"([A-Za-z0-9][A-Za-z0-9_-]*\.(mp4|mov|webm))$"
)


class JobStatus(str, Enum):
    """Supported lifecycle statuses for a video processing job."""

    UPLOADED = "uploaded"
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    DELETED = "deleted"


ALLOWED_STATUS_TRANSITIONS: dict[JobStatus, set[JobStatus]] = {
    JobStatus.UPLOADED: {JobStatus.QUEUED, JobStatus.PROCESSING, JobStatus.FAILED},
    JobStatus.QUEUED: {JobStatus.PROCESSING, JobStatus.FAILED},
    JobStatus.PROCESSING: {JobStatus.COMPLETED, JobStatus.FAILED},
    JobStatus.COMPLETED: set(),
    JobStatus.FAILED: set(),
    JobStatus.DELETED: set(),
}

STAGE_FOR_STATUS: dict[JobStatus, str] = {
    JobStatus.UPLOADED: "upload",
    JobStatus.QUEUED: "queue",
    JobStatus.PROCESSING: "processing",
    JobStatus.COMPLETED: "completed",
    JobStatus.FAILED: "failed",
    JobStatus.DELETED: "deleted",
}


def get_video_extension(filename: str) -> str:
    """Return the lowercase file extension including leading dot, or empty string."""
    dot_index = filename.rfind(".")
    if dot_index <= 0:
        return ""
    return filename[dot_index:].lower()


class CreateJobRequest(BaseModel):
    """Request payload to register an uploaded video as a DynamoDB processing job."""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(..., min_length=1, max_length=255)
    s3_object_key: str = Field(..., min_length=1, max_length=512)

    @field_validator("filename")
    @classmethod
    def validate_filename(cls, value: str) -> str:
        basename = extract_basename(value)
        if not basename:
            raise ValueError("Filename must not be empty.")
        if get_video_extension(basename) not in ALLOWED_VIDEO_EXTENSIONS:
            raise ValueError("Filename must have a valid video extension (.mp4, .mov, or .webm).")
        return basename

    @field_validator("s3_object_key")
    @classmethod
    def validate_s3_object_key(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or ".." in cleaned or "\\" in cleaned:
            raise ValueError("s3_object_key is invalid.")

        match = _UPLOAD_KEY_PATTERN.match(cleaned)
        if not match:
            raise ValueError(
                "s3_object_key must match uploads/{uuid}/{sanitized_video_filename}."
            )
        return cleaned

    @model_validator(mode="after")
    def validate_filename_matches_object_key_extension(self) -> "CreateJobRequest":
        filename_ext = get_video_extension(self.filename)
        key_ext = get_video_extension(self.s3_object_key)
        if filename_ext != key_ext:
            raise ValueError("filename extension must match s3_object_key extension.")
        return self


class JobStatusUpdateRequest(BaseModel):
    """Strict payload allowing only job status updates."""

    model_config = ConfigDict(extra="forbid")

    status: JobStatus


class ProcessJobRequest(BaseModel):
    """Optional configuration payload when starting end-to-end pipeline processing."""

    model_config = ConfigDict(extra="forbid")

    recipe_title: str | None = Field(default=None, max_length=200)

    @field_validator("recipe_title")
    @classmethod
    def normalize_recipe_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class VideoMetadata(BaseModel):
    """Technical metadata extracted from the source cooking video via FFprobe."""

    duration: float | None = None
    width: int | None = None
    height: int | None = None
    frame_rate: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    has_audio: bool


class JobResponse(BaseModel):
    """Persistent video processing job representation."""

    job_id: str
    user_id: str | None = None
    filename: str
    s3_object_key: str
    status: JobStatus
    current_stage: str
    created_at: str
    updated_at: str
    audio_s3_key: str | None = None
    metadata_s3_key: str | None = None
    recipe_s3_key: str | None = None
    artifacts: dict[str, str] | None = None
    video_metadata: VideoMetadata | None = None
    transcript: dict[str, Any] | None = None
    recipe: dict[str, Any] | None = None
    error_message: str | None = None
    completed_at: str | None = None
    failed_at: str | None = None
    deleted_at: str | None = None
    s3_cleanup_status: str | None = None


class RecipeHistoryItem(BaseModel):
    """Compact user-owned recipe entry returned by GET /api/recipes."""

    job_id: str
    recipe_title: str
    filename: str
    verification_status: str | None = None
    ingredient_count: int | None = None
    intermediate_mixture_count: int | None = None
    step_count: int | None = None
    recipe_s3_key: str
    created_at: str
    completed_at: str | None = None
    updated_at: str


class RecipeHistoryResponse(BaseModel):
    """Paginated list of completed recipes belonging to the authenticated user."""

    items: list[RecipeHistoryItem]
    next_cursor: str | None = None
    total_returned: int
    evaluated_count: int


class RecipeDeleteResponse(BaseModel):
    """Confirmation returned after deleting a completed recipe and cleaning up S3 artifacts."""

    job_id: str
    status: str
    deleted_at: str
    s3_cleanup_status: str
    deleted_s3_objects: int
