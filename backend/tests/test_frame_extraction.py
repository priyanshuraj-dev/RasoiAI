import json
import struct
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.frames import FramesManifest
from app.services.dynamodb_service import DynamoDBService
from app.services.frame_extraction_service import (
    FrameExtractionService,
    InvalidTimeRangeError,
    MissingVideoFileError,
    format_frame_filename,
    generate_sampling_timestamps,
    read_jpeg_dimensions,
)
from app.services.s3_service import S3ObjectNotFoundError, S3Service

JOB_ID = "c8f8835e-3333-493b-91e1-fa51f8c28723"
SOURCE_S3_KEY = (
    "uploads/7ac88403-9803-4de8-b80d-a68ef3d780c4/"
    "vidssave_com_Paneer_Lababdar_Recipe_without_Onion_and_Garlic_480P.mp4"
)


def make_minimal_jpeg(width: int, height: int) -> bytes:
    """Create a minimal valid JPEG header containing a SOF0 frame dimension marker."""
    # SOI + SOF0 (marker FF C0, length=11, precision=8, height, width, 1 component) + EOI
    sof0_payload = struct.pack(">BHHBBBB", 8, height, width, 1, 1, 0x11, 0)
    sof0 = b"\xFF\xC0" + struct.pack(">H", len(sof0_payload) + 2) + sof0_payload
    return b"\xFF\xD8" + sof0 + b"\xFF\xD9"


def make_test_settings() -> Settings:
    return Settings(
        _env_file=None,
        aws_access_key_id="test-key",
        aws_secret_access_key="test-secret",
        aws_region="ap-south-1",
        s3_bucket_name="andaaz-se-test-bucket",
        dynamodb_table_name="andaaz-se-jobs",
    )


def test_generate_sampling_timestamps_and_clamping() -> None:
    ts = generate_sampling_timestamps(
        start_seconds=0.0,
        end_seconds=90.0,
        interval_seconds=3.0,
        source_duration=366.8,
    )
    assert ts[0] == 0.0
    assert ts[1] == 3.0
    assert ts[2] == 6.0
    assert ts[-1] == 90.0
    assert len(ts) == 31

    short_ts = generate_sampling_timestamps(
        start_seconds=0.0,
        end_seconds=90.0,
        interval_seconds=3.0,
        source_duration=7.2,
    )
    assert short_ts == [0.0, 3.0, 6.0]


def test_format_frame_filename() -> None:
    assert format_frame_filename(0.0) == ("frame_000000", "frame_000000.jpg")
    assert format_frame_filename(3.0) == ("frame_000003", "frame_000003.jpg")
    assert format_frame_filename(6.0) == ("frame_000006", "frame_000006.jpg")
    assert format_frame_filename(90.0) == ("frame_000090", "frame_000090.jpg")
    assert format_frame_filename(1.5) == ("frame_000001_500", "frame_000001_500.jpg")


def test_invalid_time_ranges_raise_error() -> None:
    invalid_cases = [
        (-1.0, 10.0, 3.0, 100.0),
        (10.0, 10.0, 3.0, 100.0),
        (20.0, 10.0, 3.0, 100.0),
        (0.0, 10.0, 0.0, 100.0),
        (0.0, 10.0, -2.0, 100.0),
        (50.0, 90.0, 3.0, 40.0),
    ]
    for start, end, interval, dur in invalid_cases:
        try:
            generate_sampling_timestamps(
                start_seconds=start,
                end_seconds=end,
                interval_seconds=interval,
                source_duration=dur,
            )
            raise AssertionError(f"Expected InvalidTimeRangeError for {(start, end, interval, dur)}")
        except InvalidTimeRangeError:
            pass


def test_read_jpeg_dimensions_and_manifest_validation(tmp_path: Path) -> None:
    jpg = tmp_path / "frame_000000.jpg"
    jpg.write_bytes(make_minimal_jpeg(640, 360))
    assert read_jpeg_dimensions(jpg) == (640, 360)

    manifest = FramesManifest(
        job_id=JOB_ID,
        source_s3_key=SOURCE_S3_KEY,
        source_video_duration=366.8,
        extraction_start_seconds=0.0,
        extraction_end_seconds=90.0,
        sampling_interval_seconds=3.0,
        total_frames_extracted=1,
        frames=[
            {
                "frame_id": "frame_000000",
                "timestamp_seconds": 0.0,
                "local_filename": "frame_000000.jpg",
                "s3_key": f"processed/{JOB_ID}/frames/frame_000000.jpg",
                "width": 640,
                "height": 360,
                "file_size_bytes": jpg.stat().st_size,
            }
        ],
    )
    assert manifest.total_frames_extracted == 1

    try:
        FramesManifest.model_validate(
            {
                **manifest.model_dump(),
                "frames": [
                    {
                        **manifest.frames[0].model_dump(),
                        "width": 0,  # invalid <= 0
                    }
                ],
            }
        )
        raise AssertionError("Expected ValidationError for width=0")
    except ValidationError:
        pass


def test_missing_local_video_and_missing_s3_video_errors(tmp_path: Path) -> None:
    test_settings = make_test_settings()
    mock_s3 = MagicMock()
    service = FrameExtractionService(
        s3_service=S3Service(app_settings=test_settings, client=mock_s3),
        dynamodb_service=DynamoDBService(app_settings=test_settings, table=MagicMock()),
        app_settings=test_settings,
    )

    try:
        service.extract_frames_from_local_video(
            job_id=JOB_ID,
            source_s3_key=SOURCE_S3_KEY,
            video_path=tmp_path / "does_not_exist.mp4",
            frames_output_dir=tmp_path / "frames",
        )
        raise AssertionError("Expected MissingVideoFileError")
    except MissingVideoFileError:
        pass

    mock_s3.download_file.side_effect = ClientError(
        {"Error": {"Code": "404", "Message": "Not Found"}},
        "GetObject",
    )
    try:
        service.extract_and_upload_frames(
            job_id=JOB_ID,
            source_s3_key=SOURCE_S3_KEY,
            start_seconds=0.0,
            end_seconds=6.0,
            interval_seconds=3.0,
        )
        raise AssertionError("Expected S3ObjectNotFoundError")
    except S3ObjectNotFoundError:
        pass


def test_extract_and_upload_frames_uploads_private_s3_artifacts_and_cleans_temp_dir() -> None:
    test_settings = make_test_settings()
    mock_s3 = MagicMock()
    mock_s3.download_file.side_effect = lambda **kw: Path(kw["Filename"]).write_bytes(b"fake-mp4")

    def fake_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ffprobe":
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout=json.dumps(
                    {
                        "streams": [
                            {
                                "codec_type": "video",
                                "codec_name": "h264",
                                "width": 854,
                                "height": 480,
                                "avg_frame_rate": "30/1",
                                "duration": "366.8",
                            }
                        ],
                        "format": {"duration": "366.8"},
                    }
                ),
                stderr="",
            )
        assert cmd[0] == "ffmpeg"
        assert "scale='min(640,iw)':-2" in cmd
        Path(cmd[-1]).write_bytes(make_minimal_jpeg(640, 360))
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    created_temp_dirs: list[Path] = []
    real_temp_dir = tempfile.TemporaryDirectory

    def tracking_temp_dir(*args: object, **kwargs: object):
        ctx = real_temp_dir(*args, **kwargs)  # type: ignore[arg-type]
        created_temp_dirs.append(Path(ctx.name))
        return ctx

    service = FrameExtractionService(
        s3_service=S3Service(app_settings=test_settings, client=mock_s3),
        dynamodb_service=DynamoDBService(app_settings=test_settings, table=MagicMock()),
        app_settings=test_settings,
        subprocess_runner=fake_runner,
    )

    with patch(
        "app.services.frame_extraction_service.tempfile.TemporaryDirectory",
        side_effect=tracking_temp_dir,
    ):
        result = service.extract_and_upload_frames(
            job_id=JOB_ID,
            source_s3_key=SOURCE_S3_KEY,
            start_seconds=0.0,
            end_seconds=6.0,
            interval_seconds=3.0,
        )

    manifest = result["manifest"]
    assert manifest.total_frames_extracted == 3
    assert [f.local_filename for f in manifest.frames] == [
        "frame_000000.jpg",
        "frame_000003.jpg",
        "frame_000006.jpg",
    ]
    assert mock_s3.upload_file.call_count == 3
    for call in mock_s3.upload_file.call_args_list:
        assert call.kwargs["ExtraArgs"] == {"ContentType": "image/jpeg"}
        assert call.kwargs["Key"].startswith(f"processed/{JOB_ID}/frames/")

    mock_s3.put_object.assert_called_once()
    manifest_put = mock_s3.put_object.call_args.kwargs
    assert manifest_put["Key"] == f"processed/{JOB_ID}/frames/frames_manifest.json"
    assert manifest_put["ContentType"] == "application/json"

    assert len(created_temp_dirs) == 1
    assert not created_temp_dirs[0].exists()
