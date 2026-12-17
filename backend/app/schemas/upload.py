import re
from pathlib import PurePosixPath, PureWindowsPath

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.config import settings

ALLOWED_VIDEO_CONTENT_TYPES: dict[str, str] = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
}

_SAFE_STEM_CHARS = re.compile(r"[^a-zA-Z0-9_-]+")
_COLLAPSE_UNDERSCORES = re.compile(r"_+")
_MAX_STEM_LENGTH = 80


def extract_basename(raw_filename: str) -> str:
    """Return the final filename segment regardless of Windows or POSIX path separators."""
    posix_name = PurePosixPath(raw_filename).name
    return PureWindowsPath(posix_name).name.strip()


def sanitize_video_filename(raw_filename: str, canonical_extension: str) -> str:
    """Build a safe S3-friendly filename using a sanitized stem and canonical extension."""
    basename = extract_basename(raw_filename)
    dot_index = basename.rfind(".")
    raw_stem = basename[:dot_index] if dot_index > 0 else basename

    cleaned = _SAFE_STEM_CHARS.sub("_", raw_stem)
    cleaned = _COLLAPSE_UNDERSCORES.sub("_", cleaned).strip("._-")
    if not cleaned:
        cleaned = "video"

    return f"{cleaned[:_MAX_STEM_LENGTH]}{canonical_extension}"


class PresignedUrlRequest(BaseModel):
    """Payload to request a short-lived S3 PUT presigned URL for a cooking video."""

    filename: str = Field(..., min_length=1, max_length=255)
    content_type: str = Field(..., min_length=1, max_length=100)
    file_size: int

    @field_validator("filename")
    @classmethod
    def validate_filename(cls, value: str) -> str:
        basename = extract_basename(value)
        if not basename:
            raise ValueError("Filename must not be empty.")
        return basename

    @field_validator("content_type")
    @classmethod
    def validate_content_type(cls, value: str) -> str:
        normalized = value.split(";")[0].strip().lower()
        if normalized not in ALLOWED_VIDEO_CONTENT_TYPES:
            raise ValueError(
                "Unsupported content_type. Only MP4 (video/mp4), MOV (video/quicktime), and WebM (video/webm) are allowed."
            )
        return normalized

    @field_validator("file_size", mode="before")
    @classmethod
    def reject_boolean_file_size(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("file_size must be a valid integer number of bytes.")
        return value

    @field_validator("file_size")
    @classmethod
    def validate_file_size(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("file_size must be greater than 0 bytes.")
        if value > settings.max_video_upload_size_bytes:
            raise ValueError(
                f"file_size exceeds the maximum allowed limit of {settings.max_video_upload_size_mb} MB."
            )
        return value

    @model_validator(mode="after")
    def validate_extension_matches_content_type(self) -> "PresignedUrlRequest":
        expected_extension = ALLOWED_VIDEO_CONTENT_TYPES[self.content_type]
        dot_index = self.filename.rfind(".")
        actual_extension = self.filename[dot_index:].lower() if dot_index > 0 else ""

        if actual_extension != expected_extension:
            raise ValueError(
                f"Filename extension must match content_type ({expected_extension} expected for {self.content_type})."
            )
        return self


class PresignedUrlResponse(BaseModel):
    """Response containing the S3 presigned PUT URL and required upload metadata."""

    upload_url: str
    object_key: str
    required_headers: dict[str, str]
    expires_in: int
