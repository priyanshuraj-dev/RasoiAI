from pydantic import BaseModel, ConfigDict, Field


class ExtractedFrameEntry(BaseModel):
    """Metadata for a single extracted video frame."""

    model_config = ConfigDict(extra="forbid")

    frame_id: str = Field(..., min_length=1)
    timestamp_seconds: float = Field(..., ge=0)
    local_filename: str = Field(..., min_length=1)
    s3_key: str = Field(..., min_length=1)
    width: int = Field(..., gt=0)
    height: int = Field(..., gt=0)
    file_size_bytes: int = Field(..., gt=0)


class FramesManifest(BaseModel):
    """Manifest describing extracted frames uploaded for a video job."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(..., min_length=1)
    source_s3_key: str = Field(..., min_length=1)
    source_video_duration: float = Field(..., gt=0)
    extraction_start_seconds: float = Field(..., ge=0)
    extraction_end_seconds: float = Field(..., gt=0)
    sampling_interval_seconds: float = Field(..., gt=0)
    total_frames_extracted: int = Field(..., ge=0)
    frames: list[ExtractedFrameEntry]
