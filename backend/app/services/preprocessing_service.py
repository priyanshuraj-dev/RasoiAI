import json
import logging
import subprocess
import tempfile
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import Settings, settings
from app.schemas.jobs import get_video_extension
from app.services.dynamodb_service import (
    DynamoDBConfigurationError,
    DynamoDBService,
    DynamoDBServiceError,
    JobConflictError,
    get_dynamodb_service,
)
from app.services.s3_service import (
    S3ConfigurationError,
    S3ObjectAccessError,
    S3ObjectNotFoundError,
    S3Service,
    S3UploadError,
    get_s3_service,
)

logger = logging.getLogger(__name__)

_WAV_HEADER_BYTES = 44
_FFPROBE_TIMEOUT_SECONDS = 60
_FFMPEG_TIMEOUT_SECONDS = 600

SubprocessRunner = Callable[..., subprocess.CompletedProcess[str]]


class InvalidVideoError(Exception):
    """Raised when FFprobe cannot read a valid video stream from the file."""


class NoAudioStreamError(Exception):
    """Raised when the uploaded cooking video contains no audio stream."""


class MediaProcessingError(Exception):
    """Raised when FFprobe/FFmpeg execution or output validation fails."""


def _parse_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed < 0:
        return None
    return round(parsed, 3)


def _parse_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_frame_rate(raw_rate: Any) -> float | None:
    if not isinstance(raw_rate, str):
        return None
    cleaned = raw_rate.strip()
    if not cleaned:
        return None

    if "/" in cleaned:
        num_str, den_str = cleaned.split("/", 1)
        try:
            num = float(num_str)
            den = float(den_str)
        except ValueError:
            return None
        if den <= 0 or num <= 0:
            return None
        return round(num / den, 3)

    return _parse_float(cleaned)


def _run_media_command(
    cmd: list[str],
    *,
    tool_name: str,
    timeout_seconds: int,
    runner: SubprocessRunner,
) -> subprocess.CompletedProcess[str]:
    try:
        return runner(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_seconds,
        )
    except FileNotFoundError as exc:
        raise MediaProcessingError(
            f"{tool_name} is not installed or unavailable on this server."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaProcessingError(
            f"{tool_name} timed out while processing the video."
        ) from exc


def extract_video_metadata(
    video_path: Path,
    *,
    runner: SubprocessRunner = subprocess.run,
) -> dict[str, Any]:
    """Run FFprobe on a local video file and extract structured stream metadata."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(video_path),
    ]
    result = _run_media_command(
        cmd,
        tool_name="FFprobe",
        timeout_seconds=_FFPROBE_TIMEOUT_SECONDS,
        runner=runner,
    )
    if result.returncode != 0:
        logger.warning("FFprobe exited with code %s.", result.returncode)
        raise InvalidVideoError(
            "Invalid or corrupted video file: unable to inspect media streams."
        )

    try:
        probe_data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise InvalidVideoError(
            "Invalid or corrupted video file: unreadable FFprobe metadata."
        ) from exc

    streams = probe_data.get("streams")
    if not isinstance(streams, list):
        raise InvalidVideoError("Invalid or corrupted video file: missing stream list.")

    video_stream = next(
        (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"),
        None,
    )
    if video_stream is None:
        raise InvalidVideoError(
            "Invalid or corrupted video file: no video stream was found."
        )

    audio_stream = next(
        (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"),
        None,
    )
    format_info = probe_data.get("format") if isinstance(probe_data.get("format"), dict) else {}

    duration = _parse_float(video_stream.get("duration"))
    if duration is None:
        duration = _parse_float(format_info.get("duration"))

    frame_rate = _parse_frame_rate(video_stream.get("avg_frame_rate"))
    if frame_rate is None:
        frame_rate = _parse_frame_rate(video_stream.get("r_frame_rate"))

    has_audio = audio_stream is not None
    audio_codec = (
        str(audio_stream.get("codec_name"))
        if has_audio and audio_stream.get("codec_name")
        else None
    )

    return {
        "duration": duration,
        "width": _parse_int(video_stream.get("width")),
        "height": _parse_int(video_stream.get("height")),
        "frame_rate": frame_rate,
        "video_codec": (
            str(video_stream.get("codec_name"))
            if video_stream.get("codec_name")
            else None
        ),
        "audio_codec": audio_codec,
        "has_audio": has_audio,
    }


def extract_mono_16k_wav(
    video_path: Path,
    audio_output_path: Path,
    *,
    runner: SubprocessRunner = subprocess.run,
) -> None:
    """Extract mono 16 kHz PCM s16le WAV audio from a local video using FFmpeg."""
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_path),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        "16000",
        "-ac",
        "1",
        str(audio_output_path),
    ]
    result = _run_media_command(
        cmd,
        tool_name="FFmpeg",
        timeout_seconds=_FFMPEG_TIMEOUT_SECONDS,
        runner=runner,
    )
    if result.returncode != 0:
        logger.warning("FFmpeg exited with code %s.", result.returncode)
        raise MediaProcessingError("FFmpeg failed to extract audio from the video.")

    if not audio_output_path.exists() or audio_output_path.stat().st_size <= _WAV_HEADER_BYTES:
        raise MediaProcessingError(
            "Extracted audio artifact is missing or contains no audio samples."
        )


class PreprocessingService:
    """Orchestrates temporary video download, FFprobe/FFmpeg extraction, S3 upload, and DynamoDB updates."""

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

    def _safe_mark_failed(self, job_id: str, error_message: str) -> None:
        try:
            self._dynamodb_service.fail_preprocessing(
                job_id=job_id,
                error_message=error_message,
            )
        except Exception as exc:
            logger.warning("Unable to mark job failed in DynamoDB (%s).", type(exc).__name__)

    def preprocess_job(
        self,
        job_id: str,
        *,
        locked_job: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Download source video, extract metadata + 16kHz mono WAV, upload artifacts, and update job."""
        active_job = (
            locked_job
            if locked_job is not None
            else self._dynamodb_service.begin_preprocessing(job_id)
        )
        source_s3_key = str(active_job["s3_object_key"])

        extension = get_video_extension(source_s3_key) or ".mp4"
        audio_s3_key = f"processed/{job_id}/audio.wav"
        metadata_s3_key = f"processed/{job_id}/metadata.json"

        try:
            with tempfile.TemporaryDirectory(prefix="andaaz_se_preprocess_") as tmp_dir:
                tmp_path = Path(tmp_dir)
                local_video_path = tmp_path / f"source{extension}"
                local_audio_path = tmp_path / "audio.wav"

                self._s3_service.download_file(source_s3_key, local_video_path)
                if not local_video_path.exists() or local_video_path.stat().st_size <= 0:
                    raise InvalidVideoError(
                        "Downloaded source video is empty or unreadable."
                    )

                video_metadata = extract_video_metadata(
                    local_video_path,
                    runner=self._runner,
                )
                if not video_metadata["has_audio"]:
                    raise NoAudioStreamError(
                        "Video does not contain an audio stream for recipe transcription."
                    )

                extract_mono_16k_wav(
                    local_video_path,
                    local_audio_path,
                    runner=self._runner,
                )

                metadata_artifact = {
                    "job_id": job_id,
                    "source_s3_key": source_s3_key,
                    "audio_s3_key": audio_s3_key,
                    "video_metadata": video_metadata,
                    "audio_format": {
                        "container": "wav",
                        "codec": "pcm_s16le",
                        "sample_rate_hz": 16000,
                        "channels": 1,
                    },
                    "extracted_at": datetime.now(timezone.utc)
                    .isoformat()
                    .replace("+00:00", "Z"),
                }

                self._s3_service.upload_file(
                    local_audio_path,
                    audio_s3_key,
                    content_type="audio/wav",
                )
                self._s3_service.upload_json(metadata_artifact, metadata_s3_key)
        except (
            S3ConfigurationError,
            S3ObjectNotFoundError,
            S3ObjectAccessError,
            S3UploadError,
            InvalidVideoError,
            NoAudioStreamError,
            MediaProcessingError,
        ) as exc:
            self._safe_mark_failed(job_id, str(exc))
            raise
        except Exception as exc:
            logger.warning("Unexpected preprocessing error (%s).", type(exc).__name__)
            safe_error = "Unexpected failure during video preprocessing."
            self._safe_mark_failed(job_id, safe_error)
            raise MediaProcessingError(safe_error) from exc

        try:
            return self._dynamodb_service.complete_preprocessing(
                job_id=job_id,
                audio_s3_key=audio_s3_key,
                metadata_s3_key=metadata_s3_key,
                video_metadata=video_metadata,
            )
        except (DynamoDBConfigurationError, JobConflictError):
            raise
        except DynamoDBServiceError as exc:
            self._safe_mark_failed(job_id, str(exc))
            raise


def get_preprocessing_service() -> PreprocessingService:
    """FastAPI dependency returning a PreprocessingService bound to configured services."""
    return PreprocessingService(
        s3_service=get_s3_service(),
        dynamodb_service=get_dynamodb_service(),
        app_settings=settings,
    )
