import json
import subprocess
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

from botocore.exceptions import BotoCoreError, ClientError
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import Settings
from app.main import app
from app.services.dynamodb_service import (
    DynamoDBService,
    get_dynamodb_service,
)
from app.services.preprocessing_service import (
    InvalidVideoError,
    MediaProcessingError,
    NoAudioStreamError,
    PreprocessingService,
    extract_mono_16k_wav,
    extract_video_metadata,
    get_preprocessing_service,
)
from app.services.s3_service import S3Service, get_s3_service

JOB_ID = "683c8169-a4b1-4d47-b43a-b3a7d0856ffb"
SOURCE_S3_KEY = "uploads/26bdf6df-5e6a-43c3-bddd-6884bc87d14a/video_20260823_101731.mp4"


def make_test_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "app_env": "development",
        "aws_access_key_id": "test-access-key",
        "aws_secret_access_key": "test-secret-key",
        "aws_region": "ap-south-1",
        "s3_bucket_name": "andaaz-se-test-bucket",
        "dynamodb_table_name": "andaaz-se-jobs",
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[arg-type]


def make_base_job(status: str = "uploaded") -> dict[str, object]:
    return {
        "job_id": JOB_ID,
        "user_id": "test-user-sub",
        "filename": "video_20260823_101731.mp4",
        "s3_object_key": SOURCE_S3_KEY,
        "status": status,
        "current_stage": "upload",
        "created_at": "2026-12-17T13:49:45Z",
        "updated_at": "2026-12-17T13:49:45Z",
    }


def make_ffprobe_stdout(*, has_audio: bool = True, has_video: bool = True) -> str:
    streams = []
    if has_video:
        streams.append(
            {
                "codec_type": "video",
                "codec_name": "h264",
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "30000/1001",
                "duration": "42.5",
            }
        )
    if has_audio:
        streams.append(
            {
                "codec_type": "audio",
                "codec_name": "aac",
            }
        )
    return json.dumps({"streams": streams, "format": {"duration": "42.5"}})


def teardown_function() -> None:
    app.dependency_overrides.clear()


def test_extract_video_metadata_parses_streams_and_fractional_fps(tmp_path: Path) -> None:
    video_file = tmp_path / "sample.mp4"
    video_file.write_bytes(b"fake-video-bytes")

    def fake_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        assert cmd[0] == "ffprobe"
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=make_ffprobe_stdout(has_audio=True, has_video=True),
            stderr="",
        )

    metadata = extract_video_metadata(video_file, runner=fake_runner)
    assert metadata == {
        "duration": 42.5,
        "width": 1920,
        "height": 1080,
        "frame_rate": 29.97,
        "video_codec": "h264",
        "audio_codec": "aac",
        "has_audio": True,
    }


def test_extract_mono_16k_wav_runs_expected_ffmpeg_flags(tmp_path: Path) -> None:
    video_file = tmp_path / "sample.mp4"
    audio_file = tmp_path / "audio.wav"
    video_file.write_bytes(b"fake-video")

    def fake_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        assert cmd[0] == "ffmpeg"
        assert "-vn" in cmd
        assert "-acodec" in cmd and cmd[cmd.index("-acodec") + 1] == "pcm_s16le"
        assert "-ar" in cmd and cmd[cmd.index("-ar") + 1] == "16000"
        assert "-ac" in cmd and cmd[cmd.index("-ac") + 1] == "1"
        Path(cmd[-1]).write_bytes(b"RIFF" + b"\x00" * 128)
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    extract_mono_16k_wav(video_file, audio_file, runner=fake_runner)
    assert audio_file.exists()
    assert audio_file.stat().st_size > 44


def test_preprocess_job_succeeds_uploads_artifacts_and_cleans_temp_dir() -> None:
    test_settings = make_test_settings()
    mock_s3 = MagicMock()
    mock_table = MagicMock()

    base_job = make_base_job("uploaded")
    processing_job = {**base_job, "status": "processing", "current_stage": "preprocessing"}
    completed_job = {
        **processing_job,
        "audio_s3_key": f"processed/{JOB_ID}/audio.wav",
        "metadata_s3_key": f"processed/{JOB_ID}/metadata.json",
        "video_metadata": {
            "duration": Decimal("42.5"),
            "width": 1920,
            "height": 1080,
            "frame_rate": Decimal("29.97"),
            "video_codec": "h264",
            "audio_codec": "aac",
            "has_audio": True,
        },
        "updated_at": "2026-12-17T14:00:00Z",
    }

    mock_table.get_item.return_value = {"Item": base_job}
    mock_table.update_item.side_effect = [
        {"Attributes": processing_job},
        {"Attributes": completed_job},
    ]

    def fake_download(Bucket: str, Key: str, Filename: str) -> None:  # noqa: N803
        assert Bucket == "andaaz-se-test-bucket"
        assert Key == SOURCE_S3_KEY
        Path(Filename).write_bytes(b"fake-mp4-data")

    mock_s3.download_file.side_effect = fake_download

    created_temp_dirs: list[Path] = []
    real_temp_dir = tempfile.TemporaryDirectory

    def tracking_temp_dir(*args: object, **kwargs: object):
        ctx = real_temp_dir(*args, **kwargs)  # type: ignore[arg-type]
        created_temp_dirs.append(Path(ctx.name))
        return ctx

    def fake_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ffprobe":
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout=make_ffprobe_stdout(has_audio=True),
                stderr="",
            )
        Path(cmd[-1]).write_bytes(b"RIFF" + b"\x01" * 256)
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    s3_service = S3Service(app_settings=test_settings, client=mock_s3)
    ddb_service = DynamoDBService(app_settings=test_settings, table=mock_table)
    service = PreprocessingService(
        s3_service=s3_service,
        dynamodb_service=ddb_service,
        app_settings=test_settings,
        subprocess_runner=fake_runner,
    )

    with patch("app.services.preprocessing_service.tempfile.TemporaryDirectory", side_effect=tracking_temp_dir):
        result = service.preprocess_job(JOB_ID)

    assert result["current_stage"] == "preprocessing"
    assert result["audio_s3_key"] == f"processed/{JOB_ID}/audio.wav"
    assert result["metadata_s3_key"] == f"processed/{JOB_ID}/metadata.json"

    mock_s3.upload_file.assert_called_once()
    upload_kwargs = mock_s3.upload_file.call_args.kwargs
    assert upload_kwargs["Bucket"] == "andaaz-se-test-bucket"
    assert upload_kwargs["Key"] == f"processed/{JOB_ID}/audio.wav"
    assert upload_kwargs["ExtraArgs"] == {"ContentType": "audio/wav"}

    mock_s3.put_object.assert_called_once()
    put_kwargs = mock_s3.put_object.call_args.kwargs
    assert put_kwargs["Key"] == f"processed/{JOB_ID}/metadata.json"
    assert put_kwargs["ContentType"] == "application/json"
    uploaded_meta = json.loads(put_kwargs["Body"].decode("utf-8"))
    assert uploaded_meta["job_id"] == JOB_ID
    assert uploaded_meta["audio_format"]["sample_rate_hz"] == 16000
    assert uploaded_meta["audio_format"]["channels"] == 1

    # Verify DynamoDB conditional update converted floats to Decimal
    second_update = mock_table.update_item.call_args_list[1].kwargs
    assert second_update["ConditionExpression"] == "attribute_exists(job_id) AND #status = :expected_status"
    assert isinstance(second_update["ExpressionAttributeValues"][":video_metadata"]["duration"], Decimal)

    # Verify temp directory was completely cleaned up
    assert len(created_temp_dirs) == 1
    assert not created_temp_dirs[0].exists()


def test_preprocess_job_marks_failed_when_video_has_no_audio_stream() -> None:
    test_settings = make_test_settings()
    mock_s3 = MagicMock()
    mock_table = MagicMock()
    mock_table.get_item.return_value = {"Item": make_base_job("uploaded")}
    mock_table.update_item.return_value = {"Attributes": {**make_base_job("processing")}}

    mock_s3.download_file.side_effect = lambda **kw: Path(kw["Filename"]).write_bytes(b"video-only")

    called_commands: list[str] = []

    def fake_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        called_commands.append(cmd[0])
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=make_ffprobe_stdout(has_audio=False, has_video=True),
            stderr="",
        )

    service = PreprocessingService(
        s3_service=S3Service(app_settings=test_settings, client=mock_s3),
        dynamodb_service=DynamoDBService(app_settings=test_settings, table=mock_table),
        app_settings=test_settings,
        subprocess_runner=fake_runner,
    )

    try:
        service.preprocess_job(JOB_ID)
        raise AssertionError("Expected NoAudioStreamError")
    except NoAudioStreamError:
        pass

    assert called_commands == ["ffprobe"]
    mock_s3.upload_file.assert_not_called()
    mock_s3.put_object.assert_not_called()
    fail_update = mock_table.update_item.call_args_list[1].kwargs
    assert fail_update["ExpressionAttributeValues"][":new_status"] == "failed"
    assert "audio stream" in fail_update["ExpressionAttributeValues"][":error_message"].lower()


def test_preprocess_job_handles_s3_download_and_upload_failures_and_cleans_temp_dir() -> None:
    test_settings = make_test_settings()

    # 1. S3 download failure
    mock_s3_dl = MagicMock()
    mock_s3_dl.download_file.side_effect = ClientError(
        {"Error": {"Code": "404", "Message": "Not Found"}},
        "GetObject",
    )
    mock_table_dl = MagicMock()
    mock_table_dl.get_item.return_value = {"Item": make_base_job("uploaded")}
    mock_table_dl.update_item.return_value = {"Attributes": make_base_job("processing")}

    created_temp_dirs: list[Path] = []
    real_temp_dir = tempfile.TemporaryDirectory

    def tracking_temp_dir(*args: object, **kwargs: object):
        ctx = real_temp_dir(*args, **kwargs)  # type: ignore[arg-type]
        created_temp_dirs.append(Path(ctx.name))
        return ctx

    service_dl = PreprocessingService(
        s3_service=S3Service(app_settings=test_settings, client=mock_s3_dl),
        dynamodb_service=DynamoDBService(app_settings=test_settings, table=mock_table_dl),
        app_settings=test_settings,
    )

    with patch("app.services.preprocessing_service.tempfile.TemporaryDirectory", side_effect=tracking_temp_dir):
        try:
            service_dl.preprocess_job(JOB_ID)
            raise AssertionError("Expected S3 object error")
        except Exception as exc:
            assert "not found" in str(exc).lower()

    assert len(created_temp_dirs) == 1
    assert not created_temp_dirs[0].exists()
    assert mock_table_dl.update_item.call_args_list[1].kwargs["ExpressionAttributeValues"][":new_status"] == "failed"

    # 2. S3 upload failure
    mock_s3_up = MagicMock()
    mock_s3_up.download_file.side_effect = lambda **kw: Path(kw["Filename"]).write_bytes(b"video")
    mock_s3_up.upload_file.side_effect = BotoCoreError()
    mock_table_up = MagicMock()
    mock_table_up.get_item.return_value = {"Item": make_base_job("uploaded")}
    mock_table_up.update_item.return_value = {"Attributes": make_base_job("processing")}

    def ok_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "ffprobe":
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=make_ffprobe_stdout(), stderr="")
        Path(cmd[-1]).write_bytes(b"RIFF" + b"\x01" * 100)
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    service_up = PreprocessingService(
        s3_service=S3Service(app_settings=test_settings, client=mock_s3_up),
        dynamodb_service=DynamoDBService(app_settings=test_settings, table=mock_table_up),
        app_settings=test_settings,
        subprocess_runner=ok_runner,
    )
    try:
        service_up.preprocess_job(JOB_ID)
        raise AssertionError("Expected S3UploadError")
    except Exception as exc:
        assert "upload" in str(exc).lower()
    assert mock_table_up.update_item.call_args_list[1].kwargs["ExpressionAttributeValues"][":new_status"] == "failed"


def test_preprocess_handles_corrupted_video_and_ffmpeg_failures(tmp_path: Path) -> None:
    video_file = tmp_path / "corrupt.mp4"
    video_file.write_bytes(b"corrupt")

    # FFprobe failure -> InvalidVideoError
    try:
        extract_video_metadata(
            video_file,
            runner=lambda cmd, **_: subprocess.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="moov atom not found"),
        )
        raise AssertionError("Expected InvalidVideoError")
    except InvalidVideoError:
        pass

    # FFmpeg non-zero exit -> MediaProcessingError
    try:
        extract_mono_16k_wav(
            video_file,
            tmp_path / "audio.wav",
            runner=lambda cmd, **_: subprocess.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="decode error"),
        )
        raise AssertionError("Expected MediaProcessingError")
    except MediaProcessingError:
        pass

    # FFmpeg produces empty 44-byte header only -> MediaProcessingError
    def empty_wav_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        Path(cmd[-1]).write_bytes(b"\x00" * 44)
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    try:
        extract_mono_16k_wav(video_file, tmp_path / "empty.wav", runner=empty_wav_runner)
        raise AssertionError("Expected MediaProcessingError for empty WAV")
    except MediaProcessingError:
        pass

    # Missing executable -> MediaProcessingError
    def missing_binary(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("ffmpeg missing")

    try:
        extract_mono_16k_wav(video_file, tmp_path / "missing.wav", runner=missing_binary)
        raise AssertionError("Expected MediaProcessingError when binary missing")
    except MediaProcessingError:
        pass


def test_preprocess_endpoint_handles_dynamodb_failures_and_prod_guard() -> None:
    test_settings = make_test_settings()
    mock_table = MagicMock()
    mock_table.get_item.return_value = {"Item": make_base_job("uploaded")}
    mock_table.update_item.side_effect = ClientError(
        {"Error": {"Code": "ConditionalCheckFailedException"}},
        "UpdateItem",
    )

    mock_s3 = MagicMock()
    service = PreprocessingService(
        s3_service=S3Service(app_settings=test_settings, client=mock_s3),
        dynamodb_service=DynamoDBService(app_settings=test_settings, table=mock_table),
        app_settings=test_settings,
    )
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        sub="test-user-sub",
        client_id="4dtkpvf7ltrs48clneqhq0kljq",
    )
    app.dependency_overrides[get_preprocessing_service] = lambda: service
    app.dependency_overrides[get_s3_service] = lambda: S3Service(app_settings=test_settings, client=mock_s3)
    app.dependency_overrides[get_dynamodb_service] = lambda: DynamoDBService(app_settings=test_settings, table=mock_table)

    client = TestClient(app)
    with patch("app.routers.jobs.settings", make_test_settings(app_env="development")):
        conflict_resp = client.post(f"/api/jobs/{JOB_ID}/preprocess")
    assert conflict_resp.status_code == 409

    with patch("app.routers.jobs.settings", make_test_settings(app_env="production")):
        prod_resp = client.post(f"/api/jobs/{JOB_ID}/preprocess")
    assert prod_resp.status_code == 403
