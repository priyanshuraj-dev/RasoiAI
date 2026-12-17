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


ALLOWED_STATUS_TRANSITIONS: dict[JobStatus, set[JobStatus]] = {
    JobStatus.UPLOADED: {JobStatus.QUEUED, JobStatus.PROCESSING, JobStatus.FAILED},
    JobStatus.QUEUED: {JobStatus.PROCESSING, JobStatus.FAILED},
    JobStatus.PROCESSING: {JobStatus.COMPLETED, JobStatus.FAILED},
    JobStatus.COMPLETED: set(),
    JobStatus.FAILED: set(),
}

STAGE_FOR_STATUS: dict[JobStatus, str] = {
    JobStatus.UPLOADED: "upload",
    JobStatus.QUEUED: "queue",
    JobStatus.PROCESSING: "processing",
    JobStatus.COMPLETED: "completed",
    JobStatus.FAILED: "failed",
}


def get_video_extension(filename: str) -> str:
    """Return the lowercase file extension including leading dot, or empty string."""
    dot_index = filename.rfind(".")
    if dot_index <= 0:
        return ""
    return filename[dot_index:].lower()


class CreateJobRequest(BaseModel):
    """Request payload to register an uploaded video as a DynamoDB processing job."""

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


class JobResponse(BaseModel):
    """Persistent video processing job representation."""

    job_id: str
    filename: str
    s3_object_key: str
    status: JobStatus
    current_stage: str
    created_at: str
    updated_at: str
    transcript: dict[str, Any] | None = None
    recipe: dict[str, Any] | None = None
    error_message: str | None = None
