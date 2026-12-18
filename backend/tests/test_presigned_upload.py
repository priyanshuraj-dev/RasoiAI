import re
from unittest.mock import MagicMock, patch
from urllib.parse import urlparse

from botocore.exceptions import BotoCoreError, ClientError
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import Settings
from app.main import app
from app.services.s3_service import S3Service, get_s3_service

UUID_KEY_PATTERN = re.compile(
    r"^uploads/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/[A-Za-z0-9_.-]+$"
)

MAX_BYTES = 500 * 1024 * 1024


def make_test_settings(**overrides: object) -> Settings:
    """Create isolated Settings without reading local backend/.env secrets."""
    defaults: dict[str, object] = {
        "aws_access_key_id": "test-access-key",
        "aws_secret_access_key": "test-secret-key",
        "aws_region": "ap-south-1",
        "s3_bucket_name": "andaaz-se-test-bucket",
        "s3_presigned_url_expiry_seconds": 300,
        "max_video_upload_size_mb": 500,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[arg-type]


def build_client_with_mock_s3(
    mock_client: MagicMock | None = None,
    **setting_overrides: object,
) -> tuple[TestClient, MagicMock]:
    """Return a TestClient with get_s3_service overridden by a mocked boto3 client."""
    s3_client = mock_client or MagicMock()
    if mock_client is None:
        s3_client.generate_presigned_url.return_value = (
            "https://andaaz-se-test-bucket.s3.ap-south-1.amazonaws.com/presigned"
        )

    service = S3Service(
        app_settings=make_test_settings(**setting_overrides),
        client=s3_client,
    )
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        sub="test-user-sub",
        client_id="4dtkpvf7ltrs48clneqhq0kljq",
    )
    app.dependency_overrides[get_s3_service] = lambda: service
    return TestClient(app), s3_client


def teardown_function() -> None:
    app.dependency_overrides.clear()


def test_health_endpoint_remains_ok() -> None:
    client = TestClient(app)
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "message": "Andaaz Se backend is running",
    }


def test_presigned_url_generation_for_valid_formats() -> None:
    cases = [
        ("gajar_halwa.mp4", "video/mp4", 12 * 1024 * 1024, ".mp4"),
        ("tadka_dal.MOV", "video/quicktime", 25 * 1024 * 1024, ".mov"),
        ("masala_chai.webm", "video/webm", MAX_BYTES, ".webm"),
    ]

    for filename, content_type, file_size, expected_ext in cases:
        client, mock_s3 = build_client_with_mock_s3()
        response = client.post(
            "/api/upload/presigned-url",
            json={
                "filename": filename,
                "content_type": content_type,
                "file_size": file_size,
            },
        )
        assert response.status_code == 200, response.text
        data = response.json()

        assert data["upload_url"] == "https://andaaz-se-test-bucket.s3.ap-south-1.amazonaws.com/presigned"
        assert data["required_headers"] == {"Content-Type": content_type}
        assert data["expires_in"] == 300
        assert UUID_KEY_PATTERN.match(data["object_key"])
        assert data["object_key"].endswith(expected_ext)

        mock_s3.generate_presigned_url.assert_called_once()
        call_kwargs = mock_s3.generate_presigned_url.call_args.kwargs
        assert call_kwargs["ClientMethod"] == "put_object"
        assert call_kwargs["ExpiresIn"] == 300
        assert call_kwargs["HttpMethod"] == "PUT"
        assert call_kwargs["Params"] == {
            "Bucket": "andaaz-se-test-bucket",
            "Key": data["object_key"],
            "ContentType": content_type,
        }
        assert "ACL" not in call_kwargs["Params"]
        app.dependency_overrides.clear()


def test_filename_is_sanitized_against_path_traversal_and_special_chars() -> None:
    client, _ = build_client_with_mock_s3()
    response = client.post(
        "/api/upload/presigned-url",
        json={
            "filename": "../../etc/Nani's Winter Halwa (2026)!.mp4",
            "content_type": "video/mp4",
            "file_size": 1024,
        },
    )
    assert response.status_code == 200
    object_key = response.json()["object_key"]

    assert object_key.startswith("uploads/")
    assert ".." not in object_key
    assert "/etc/" not in object_key
    assert object_key.endswith(".mp4")
    assert UUID_KEY_PATTERN.match(object_key)


def test_non_ascii_filename_falls_back_to_safe_stem() -> None:
    client, _ = build_client_with_mock_s3()
    response = client.post(
        "/api/upload/presigned-url",
        json={
            "filename": "🍲🎉.webm",
            "content_type": "video/webm",
            "file_size": 2048,
        },
    )
    assert response.status_code == 200
    object_key = response.json()["object_key"]
    assert object_key.endswith("/video.webm")


def test_rejects_invalid_requests() -> None:
    client, mock_s3 = build_client_with_mock_s3()

    invalid_payloads = [
        {"filename": "   ", "content_type": "video/mp4", "file_size": 1024},
        {"filename": "clip.avi", "content_type": "video/x-msvideo", "file_size": 1024},
        {"filename": "photo.png", "content_type": "image/png", "file_size": 1024},
        {"filename": "clip.mov", "content_type": "video/mp4", "file_size": 1024},
        {"filename": "notes.txt", "content_type": "video/mp4", "file_size": 1024},
        {"filename": "empty.mp4", "content_type": "video/mp4", "file_size": 0},
        {"filename": "negative.mp4", "content_type": "video/mp4", "file_size": -5},
        {"filename": "boolsize.mp4", "content_type": "video/mp4", "file_size": True},
        {"filename": "huge.mp4", "content_type": "video/mp4", "file_size": MAX_BYTES + 1},
    ]

    for payload in invalid_payloads:
        response = client.post("/api/upload/presigned-url", json=payload)
        assert response.status_code == 422, f"Expected 422 for {payload}, got {response.status_code}"

    mock_s3.generate_presigned_url.assert_not_called()


def test_missing_aws_configuration_returns_503_without_leaking_secrets() -> None:
    client, _ = build_client_with_mock_s3(
        aws_access_key_id="",
        aws_secret_access_key="",
        s3_bucket_name="",
    )
    response = client.post(
        "/api/upload/presigned-url",
        json={
            "filename": "dal.mp4",
            "content_type": "video/mp4",
            "file_size": 1024,
        },
    )
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert "AWS_ACCESS_KEY_ID" not in detail
    assert "AWS_SECRET_ACCESS_KEY" not in detail


def test_boto_client_error_returns_502_without_internal_details() -> None:
    failing_mock = MagicMock()
    failing_mock.generate_presigned_url.side_effect = ClientError(
        error_response={
            "Error": {
                "Code": "AccessDenied",
                "Message": "Secret internal IAM detail for key AKIAEXAMPLE",
            }
        },
        operation_name="PutObject",
    )
    client, _ = build_client_with_mock_s3(mock_client=failing_mock)
    response = client.post(
        "/api/upload/presigned-url",
        json={
            "filename": "dal.mp4",
            "content_type": "video/mp4",
            "file_size": 1024,
        },
    )
    assert response.status_code == 502
    detail = response.json()["detail"]
    assert "AKIAEXAMPLE" not in detail
    assert "AccessDenied" not in detail


def test_botocore_error_returns_502() -> None:
    failing_mock = MagicMock()
    failing_mock.generate_presigned_url.side_effect = BotoCoreError()
    client, _ = build_client_with_mock_s3(mock_client=failing_mock)
    response = client.post(
        "/api/upload/presigned-url",
        json={
            "filename": "dal.mp4",
            "content_type": "video/mp4",
            "file_size": 1024,
        },
    )
    assert response.status_code == 502


def test_s3_service_initializes_boto3_client_with_s3v4_and_region() -> None:
    with patch("app.services.s3_service.boto3.client") as mock_boto_client:
        mock_instance = MagicMock()
        mock_instance.generate_presigned_url.return_value = "https://signed.example/put"
        mock_boto_client.return_value = mock_instance

        service = S3Service(
            app_settings=make_test_settings(
                aws_access_key_id="AKIA_FAKE",
                aws_secret_access_key="SECRET_FAKE",
                aws_region="ap-south-1",
                s3_bucket_name="andaaz-se-videos-unique-id-620566329836-ap-south-1-an",
            )
        )
        result = service.create_presigned_put_url(
            filename="halwa.mp4",
            content_type="video/mp4",
        )

        assert result.upload_url == "https://signed.example/put"
        assert result.expires_in == 300
        assert result.required_headers == {"Content-Type": "video/mp4"}

        mock_boto_client.assert_called_once()
        boto_kwargs = mock_boto_client.call_args.kwargs
        assert boto_kwargs["aws_access_key_id"] == "AKIA_FAKE"
        assert boto_kwargs["aws_secret_access_key"] == "SECRET_FAKE"
        assert boto_kwargs["region_name"] == "ap-south-1"
        assert boto_kwargs["endpoint_url"] == "https://s3.ap-south-1.amazonaws.com"
        assert boto_kwargs["config"].signature_version == "s3v4"
        assert boto_kwargs["config"].s3 == {"addressing_style": "virtual"}


def test_generated_presigned_url_uses_regional_virtual_hostname() -> None:
    bucket = "andaaz-se-videos-unique-id-620566329836-ap-south-1-an"
    service = S3Service(
        app_settings=make_test_settings(
            aws_access_key_id="AKIA_TEST_ONLY",
            aws_secret_access_key="SECRET_TEST_ONLY",
            aws_region="ap-south-1",
            s3_bucket_name=bucket,
        )
    )

    result = service.create_presigned_put_url(
        filename="halwa.mp4",
        content_type="video/mp4",
    )

    parsed = urlparse(result.upload_url)
    assert parsed.scheme == "https"
    assert parsed.hostname == f"{bucket}.s3.ap-south-1.amazonaws.com"
    assert "ap-south-1%2Fs3%2Faws4_request" in parsed.query
    assert "x-amz-acl" not in result.upload_url.lower()
