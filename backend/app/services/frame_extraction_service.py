import logging
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.core.config import Settings, settings
from app.schemas.frames import ExtractedFrameEntry, FramesManifest
from app.schemas.jobs import get_video_extension
from app.services.dynamodb_service import DynamoDBService, get_dynamodb_service
from app.services.preprocessing_service import (
    InvalidVideoError,
    MediaProcessingError,
    SubprocessRunner,
    _run_media_command,
    extract_video_metadata,
)
from app.services.s3_service import S3Service, get_s3_service

logger = logging.getLogger(__name__)

_FFMPEG_FRAME_TIMEOUT_SECONDS = 60
_MAX_FRAME_WIDTH = 640
_DEFAULT_JPEG_QUALITY = 3
_SOF_MARKERS = {
    0xC0,
    0xC1,
    0xC2,
    0xC3,
    0xC5,
    0xC6,
    0xC7,
    0xC9,
    0xCA,
    0xCB,
    0xCD,
    0xCE,
    0xCF,
}


class InvalidTimeRangeError(ValueError):
    """Raised when frame extraction start, end, or sampling interval is invalid."""


class MissingVideoFileError(FileNotFoundError):
    """Raised when the local video file does not exist or is empty."""


def validate_time_range(
    *,
    start_seconds: float,
    end_seconds: float,
    interval_seconds: float,
    source_duration: float | None = None,
) -> float:
    """Validate extraction window and return effective end timestamp."""
    if start_seconds < 0:
        raise InvalidTimeRangeError("start_seconds must be greater than or equal to 0.")
    if interval_seconds <= 0:
        raise InvalidTimeRangeError("sampling_interval_seconds must be greater than 0.")
    if end_seconds <= start_seconds:
        raise InvalidTimeRangeError("end_seconds must be greater than start_seconds.")

    if source_duration is not None:
        if source_duration <= 0:
            raise InvalidTimeRangeError("source_video_duration must be greater than 0.")
        effective_end = min(float(end_seconds), float(source_duration))
        if effective_end <= start_seconds:
            raise InvalidTimeRangeError(
                f"start_seconds ({start_seconds}) must be less than video duration ({source_duration})."
            )
        return round(effective_end, 3)

    return round(float(end_seconds), 3)


def generate_sampling_timestamps(
    *,
    start_seconds: float,
    end_seconds: float,
    interval_seconds: float,
    source_duration: float | None = None,
) -> list[float]:
    """Generate deterministic frame timestamps within [start_seconds, effective_end]."""
    effective_end = validate_time_range(
        start_seconds=start_seconds,
        end_seconds=end_seconds,
        interval_seconds=interval_seconds,
        source_duration=source_duration,
    )

    timestamps: list[float] = []
    step_index = 0
    while True:
        ts = round(start_seconds + step_index * interval_seconds, 3)
        if ts > effective_end + 1e-6:
            break
        # Avoid seeking right at EOF where containers often return zero video frames.
        if source_duration is not None and ts >= source_duration - 0.05 and step_index > 0:
            break
        timestamps.append(ts)
        step_index += 1

    if not timestamps:
        raise InvalidTimeRangeError("No sampling timestamps could be generated for the given range.")
    return timestamps


def format_frame_filename(timestamp_seconds: float) -> tuple[str, str]:
    """Return (frame_id, local_filename) formatted by timestamp (e.g., frame_000003.jpg)."""
    rounded_int = int(round(timestamp_seconds))
    if abs(timestamp_seconds - rounded_int) < 1e-6:
        frame_id = f"frame_{rounded_int:06d}"
    else:
        whole = int(timestamp_seconds)
        millis = int(round((timestamp_seconds - whole) * 1000))
        frame_id = f"frame_{whole:06d}_{millis:03d}"
    return frame_id, f"{frame_id}.jpg"


def read_jpeg_dimensions(jpeg_path: Path) -> tuple[int, int]:
    """Parse width and height from a JPEG file's SOF marker using stdlib struct."""
    data = jpeg_path.read_bytes()
    if len(data) < 4 or data[0:2] != b"\xFF\xD8":
        raise MediaProcessingError(f"Generated file is not a valid JPEG: {jpeg_path.name}")

    idx = 2
    length = len(data)
    while idx < length - 1:
        if data[idx] != 0xFF:
            idx += 1
            continue
        while idx < length and data[idx] == 0xFF:
            idx += 1
        if idx >= length:
            break

        marker = data[idx]
        idx += 1

        if marker in {0xD8, 0xD9, 0x00} or (0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xDA:  # Start of Scan (entropy data follows)
            break

        if idx + 2 > length:
            break
        seg_len = struct.unpack(">H", data[idx : idx + 2])[0]
        if seg_len < 2 or idx + seg_len > length:
            break

        if marker in _SOF_MARKERS and seg_len >= 7:
            height, width = struct.unpack(">HH", data[idx + 3 : idx + 7])
            if width > 0 and height > 0:
                return int(width), int(height)

        idx += seg_len

    raise MediaProcessingError(f"Could not read JPEG dimensions from {jpeg_path.name}")


def extract_single_frame_jpeg(
    *,
    video_path: Path,
    timestamp_seconds: float,
    output_path: Path,
    max_width: int = _MAX_FRAME_WIDTH,
    jpeg_quality: int = _DEFAULT_JPEG_QUALITY,
    runner: SubprocessRunner = subprocess.run,
) -> tuple[int, int, int]:
    """Seek to timestamp_seconds and extract a single resized JPEG frame via FFmpeg."""
    if not video_path.exists() or video_path.stat().st_size <= 0:
        raise MissingVideoFileError("Source video file is missing or empty.")

    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{timestamp_seconds:.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-vf",
        f"scale='min({max_width},iw)':-2",
        "-q:v",
        str(jpeg_quality),
        str(output_path),
    ]
    result = _run_media_command(
        cmd,
        tool_name="FFmpeg",
        timeout_seconds=_FFMPEG_FRAME_TIMEOUT_SECONDS,
        runner=runner,
    )
    if result.returncode != 0:
        logger.warning("FFmpeg frame extraction exited with code %s.", result.returncode)
        raise MediaProcessingError(
            f"FFmpeg failed to extract frame at {timestamp_seconds}s."
        )

    if not output_path.exists() or output_path.stat().st_size <= 0:
        raise MediaProcessingError(
            f"FFmpeg produced an empty frame output at {timestamp_seconds}s."
        )

    width, height = read_jpeg_dimensions(output_path)
    return width, height, output_path.stat().st_size


class FrameExtractionService:
    """Extracts resized JPEG keyframes from S3 videos and uploads them with a manifest."""

    def __init__(
        self,
        *,
        s3_service: S3Service | None = None,
        dynamodb_service: DynamoDBService | None = None,
        app_settings: Settings | None = None,
        subprocess_runner: SubprocessRunner = subprocess.run,
    ) -> None:
        self._settings = app_settings or settings
        self._s3_service = s3_service or S3Service(app_settings=self._settings)
        self._dynamodb_service = dynamodb_service or DynamoDBService(app_settings=self._settings)
        self._runner = subprocess_runner

    def resolve_source_s3_key(self, job_id: str, source_s3_key: str | None = None) -> str:
        """Return explicit source_s3_key or look up s3_object_key from DynamoDB."""
        if source_s3_key and source_s3_key.strip():
            return source_s3_key.strip()
        job = self._dynamodb_service.get_job(job_id, consistent_read=True)
        resolved = str(job.get("s3_object_key", "")).strip()
        if not resolved:
            raise InvalidVideoError(f"Job {job_id} has no s3_object_key.")
        return resolved

    def extract_frames_from_local_video(
        self,
        *,
        job_id: str,
        source_s3_key: str,
        video_path: Path,
        frames_output_dir: Path,
        start_seconds: float = 0.0,
        end_seconds: float = 90.0,
        interval_seconds: float = 3.0,
    ) -> tuple[FramesManifest, list[Path]]:
        """Extract resized frames locally from video_path and build a validated FramesManifest."""
        if not video_path.exists() or video_path.stat().st_size <= 0:
            raise MissingVideoFileError("Local video file is missing or empty.")

        validate_time_range(
            start_seconds=start_seconds,
            end_seconds=end_seconds,
            interval_seconds=interval_seconds,
        )

        metadata = extract_video_metadata(video_path, runner=self._runner)
        duration = metadata.get("duration")
        if not isinstance(duration, (int, float)) or duration <= 0:
            raise InvalidVideoError("Could not determine source video duration.")

        effective_end = validate_time_range(
            start_seconds=start_seconds,
            end_seconds=end_seconds,
            interval_seconds=interval_seconds,
            source_duration=float(duration),
        )
        timestamps = generate_sampling_timestamps(
            start_seconds=start_seconds,
            end_seconds=end_seconds,
            interval_seconds=interval_seconds,
            source_duration=float(duration),
        )

        frames_output_dir.mkdir(parents=True, exist_ok=True)
        frame_entries: list[ExtractedFrameEntry] = []
        frame_paths: list[Path] = []

        for ts in timestamps:
            frame_id, local_filename = format_frame_filename(ts)
            frame_path = frames_output_dir / local_filename
            width, height, file_size_bytes = extract_single_frame_jpeg(
                video_path=video_path,
                timestamp_seconds=ts,
                output_path=frame_path,
                runner=self._runner,
            )
            s3_key = f"processed/{job_id}/frames/{local_filename}"
            frame_entries.append(
                ExtractedFrameEntry(
                    frame_id=frame_id,
                    timestamp_seconds=ts,
                    local_filename=local_filename,
                    s3_key=s3_key,
                    width=width,
                    height=height,
                    file_size_bytes=file_size_bytes,
                )
            )
            frame_paths.append(frame_path)

        manifest = FramesManifest(
            job_id=job_id,
            source_s3_key=source_s3_key,
            source_video_duration=float(duration),
            extraction_start_seconds=round(float(start_seconds), 3),
            extraction_end_seconds=effective_end,
            sampling_interval_seconds=round(float(interval_seconds), 3),
            total_frames_extracted=len(frame_entries),
            frames=frame_entries,
        )
        return manifest, frame_paths

    def extract_and_upload_frames(
        self,
        *,
        job_id: str,
        source_s3_key: str | None = None,
        start_seconds: float = 0.0,
        end_seconds: float = 90.0,
        interval_seconds: float = 3.0,
    ) -> dict[str, Any]:
        """Download S3 video temporarily, extract frames + manifest, upload to S3, and clean up."""
        validate_time_range(
            start_seconds=start_seconds,
            end_seconds=end_seconds,
            interval_seconds=interval_seconds,
        )

        resolved_key = self.resolve_source_s3_key(job_id, source_s3_key)
        extension = get_video_extension(resolved_key) or ".mp4"
        manifest_s3_key = f"processed/{job_id}/frames/frames_manifest.json"

        with tempfile.TemporaryDirectory(prefix="andaaz_se_frames_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            local_video_path = tmp_path / f"source{extension}"
            frames_dir = tmp_path / "frames"

            self._s3_service.download_file(resolved_key, local_video_path)
            manifest, frame_paths = self.extract_frames_from_local_video(
                job_id=job_id,
                source_s3_key=resolved_key,
                video_path=local_video_path,
                frames_output_dir=frames_dir,
                start_seconds=start_seconds,
                end_seconds=end_seconds,
                interval_seconds=interval_seconds,
            )

            for entry, frame_path in zip(manifest.frames, frame_paths, strict=True):
                self._s3_service.upload_file(
                    frame_path,
                    entry.s3_key,
                    content_type="image/jpeg",
                )

            self._s3_service.upload_json(manifest.model_dump(), manifest_s3_key)

        return {
            "manifest": manifest,
            "manifest_s3_key": manifest_s3_key,
            "frames_prefix": f"processed/{job_id}/frames/",
            "total_frames_size_bytes": sum(f.file_size_bytes for f in manifest.frames),
        }


def get_frame_extraction_service() -> FrameExtractionService:
    """Return a FrameExtractionService bound to configured S3 and DynamoDB services."""
    return FrameExtractionService(
        s3_service=get_s3_service(),
        dynamodb_service=get_dynamodb_service(),
        app_settings=settings,
    )
