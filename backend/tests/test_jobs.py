import re
from unittest.mock import MagicMock, patch

from botocore.exceptions import BotoCoreError, ClientError
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import Settings
from app.main import app
from app.services.dynamodb_service import DynamoDBService, get_dynamodb_service
from app.services.s3_service import S3Service, get_s3_service

UUID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
VALID_UPLOAD_KEY = "uploads/123e4567-e89b-12d3-a456-426614174000/gajar-halwa.mp4"


def make_test_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "aws_access_key_id": "test-access-key",
        "aws_secret_access_key": "test-secret-key",
        "aws_region": "ap-south-1",
        "s3_bucket_name": "andaaz-se-test-bucket",
        "dynamodb_table_name": "andaaz-se-jobs",
        "max_video_upload_size_mb": 500,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[arg-type]


def build_clients(
    *,
    s3_client: MagicMock | None = None,
    dynamo_table: MagicMock | None = None,
    **setting_overrides: object,
) -> tuple[TestClient, MagicMock, MagicMock]:
    mock_s3 = s3_client or MagicMock()
    if s3_client is None:
        mock_s3.head_object.return_value = {
            "ContentLength": 1024 * 1024,
            "ContentType": "video/mp4",
        }

    mock_table = dynamo_table or MagicMock()
    test_settings = make_test_settings(**setting_overrides)

    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        sub="test-user-sub",
        client_id="4dtkpvf7ltrs48clneqhq0kljq",
    )
    app.dependency_overrides[get_s3_service] = lambda: S3Service(
        app_settings=test_settings,
        client=mock_s3,
    )
    app.dependency_overrides[get_dynamodb_service] = lambda: DynamoDBService(
        app_settings=test_settings,
        table=mock_table,
    )
    return TestClient(app), mock_s3, mock_table


def teardown_function() -> None:
    app.dependency_overrides.clear()


def test_create_job_verifies_s3_object_and_saves_in_dynamodb() -> None:
    client, mock_s3, mock_table = build_clients()

    response = client.post(
        "/api/jobs",
        json={
            "filename": "gajar-halwa.mp4",
            "s3_object_key": VALID_UPLOAD_KEY,
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()

    assert UUID_PATTERN.match(data["job_id"])
    assert data["filename"] == "gajar-halwa.mp4"
    assert data["s3_object_key"] == VALID_UPLOAD_KEY
    assert data["status"] == "uploaded"
    assert data["current_stage"] == "upload"
    assert data["created_at"].endswith("Z")
    assert data["updated_at"] == data["created_at"]

    mock_s3.head_object.assert_called_once_with(
        Bucket="andaaz-se-test-bucket",
        Key=VALID_UPLOAD_KEY,
    )
    mock_table.put_item.assert_called_once()
    put_kwargs = mock_table.put_item.call_args.kwargs
    assert put_kwargs["ConditionExpression"] == "attribute_not_exists(job_id)"
    assert put_kwargs["Item"]["job_id"] == data["job_id"]
    assert put_kwargs["Item"]["user_id"] == "test-user-sub"
    assert put_kwargs["Item"]["status"] == "uploaded"


def test_create_job_rejects_missing_s3_object() -> None:
    mock_s3 = MagicMock()
    mock_s3.head_object.side_effect = ClientError(
        error_response={"Error": {"Code": "404", "Message": "Not Found"}},
        operation_name="HeadObject",
    )
    client, _, mock_table = build_clients(s3_client=mock_s3)

    response = client.post(
        "/api/jobs",
        json={
            "filename": "gajar-halwa.mp4",
            "s3_object_key": VALID_UPLOAD_KEY,
        },
    )
    assert response.status_code == 404
    mock_table.put_item.assert_not_called()


def test_create_job_rejects_inaccessible_or_empty_s3_object() -> None:
    mock_s3 = MagicMock()
    mock_s3.head_object.side_effect = ClientError(
        error_response={"Error": {"Code": "AccessDenied", "Message": "Secret IAM info"}},
        operation_name="HeadObject",
    )
    client, _, mock_table = build_clients(s3_client=mock_s3)

    response = client.post(
        "/api/jobs",
        json={
            "filename": "gajar-halwa.mp4",
            "s3_object_key": VALID_UPLOAD_KEY,
        },
    )
    assert response.status_code == 400
    assert "Secret IAM info" not in response.json()["detail"]
    mock_table.put_item.assert_not_called()

    app.dependency_overrides.clear()

    empty_s3 = MagicMock()
    empty_s3.head_object.return_value = {"ContentLength": 0}
    client2, _, mock_table2 = build_clients(s3_client=empty_s3)
    response2 = client2.post(
        "/api/jobs",
        json={
            "filename": "gajar-halwa.mp4",
            "s3_object_key": VALID_UPLOAD_KEY,
        },
    )
    assert response2.status_code == 400
    mock_table2.put_item.assert_not_called()


def test_create_job_rejects_invalid_object_keys_and_filenames() -> None:
    client, mock_s3, mock_table = build_clients()

    invalid_payloads = [
        {"filename": "   ", "s3_object_key": VALID_UPLOAD_KEY},
        {"filename": "notes.txt", "s3_object_key": VALID_UPLOAD_KEY},
        {"filename": "halwa.mp4", "s3_object_key": "other-prefix/123/halwa.mp4"},
        {"filename": "halwa.mp4", "s3_object_key": "uploads/not-a-uuid/halwa.mp4"},
        {"filename": "halwa.mp4", "s3_object_key": "uploads/123e4567-e89b-12d3-a456-426614174000/../halwa.mp4"},
        {"filename": "halwa.mp4", "s3_object_key": "uploads/123e4567-e89b-12d3-a456-426614174000/halwa.webm"},
        {"filename": "halwa.mp4", "s3_object_key": "uploads/123e4567-e89b-12d3-a456-426614174000/nested/halwa.mp4"},
    ]

    for payload in invalid_payloads:
        response = client.post("/api/jobs", json=payload)
        assert response.status_code == 422, f"Expected 422 for {payload}, got {response.status_code}"

    mock_s3.head_object.assert_not_called()
    mock_table.put_item.assert_not_called()


def test_create_job_handles_conditional_write_conflict() -> None:
    mock_table = MagicMock()
    mock_table.put_item.side_effect = ClientError(
        error_response={"Error": {"Code": "ConditionalCheckFailedException"}},
        operation_name="PutItem",
    )
    client, _, _ = build_clients(dynamo_table=mock_table)

    response = client.post(
        "/api/jobs",
        json={
            "filename": "gajar-halwa.mp4",
            "s3_object_key": VALID_UPLOAD_KEY,
        },
    )
    assert response.status_code == 409


def test_get_job_returns_item_without_scan_and_404_when_missing() -> None:
    job_id = "999e4567-e89b-12d3-a456-426614174111"
    stored_item = {
        "job_id": job_id,
        "user_id": "test-user-sub",
        "filename": "gajar-halwa.mp4",
        "s3_object_key": VALID_UPLOAD_KEY,
        "status": "uploaded",
        "current_stage": "upload",
        "created_at": "2026-12-17T13:00:00Z",
        "updated_at": "2026-12-17T13:00:00Z",
    }

    mock_table = MagicMock()
    mock_table.get_item.return_value = {"Item": stored_item}
    client, _, _ = build_clients(dynamo_table=mock_table)

    response = client.get(f"/api/jobs/{job_id}")
    assert response.status_code == 200
    assert response.json()["job_id"] == job_id
    assert response.json()["status"] == "uploaded"

    mock_table.get_item.assert_called_once_with(Key={"job_id": job_id})
    mock_table.scan.assert_not_called()

    mock_table.get_item.return_value = {}
    missing_response = client.get(f"/api/jobs/{job_id}")
    assert missing_response.status_code == 404


def test_update_job_status_valid_and_invalid_transitions() -> None:
    job_id = "999e4567-e89b-12d3-a456-426614174222"
    base_item = {
        "job_id": job_id,
        "user_id": "test-user-sub",
        "filename": "gajar-halwa.mp4",
        "s3_object_key": VALID_UPLOAD_KEY,
        "status": "uploaded",
        "current_stage": "upload",
        "created_at": "2026-12-17T13:00:00Z",
        "updated_at": "2026-12-17T13:00:00Z",
    }

    mock_table = MagicMock()
    mock_table.get_item.return_value = {"Item": base_item}
    mock_table.update_item.return_value = {
        "Attributes": {
            **base_item,
            "status": "queued",
            "current_stage": "queue",
            "updated_at": "2026-12-17T13:05:00Z",
        }
    }
    client, _, _ = build_clients(dynamo_table=mock_table)

    # Valid transition: uploaded -> queued
    ok_resp = client.patch(f"/api/jobs/{job_id}/status", json={"status": "queued"})
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "queued"
    assert ok_resp.json()["current_stage"] == "queue"
    assert ok_resp.json()["updated_at"] == "2026-12-17T13:05:00Z"

    update_kwargs = mock_table.update_item.call_args.kwargs
    assert (
        update_kwargs["ConditionExpression"]
        == "attribute_exists(job_id) AND #status = :expected_status AND user_id = :expected_user_id"
    )
    assert update_kwargs["ExpressionAttributeValues"][":expected_status"] == "uploaded"
    assert update_kwargs["ExpressionAttributeValues"][":expected_user_id"] == "test-user-sub"

    # Invalid transition: uploaded -> completed directly
    mock_table.update_item.reset_mock()
    bad_transition = client.patch(f"/api/jobs/{job_id}/status", json={"status": "completed"})
    assert bad_transition.status_code == 409
    mock_table.update_item.assert_not_called()

    # Terminal status cannot transition further
    mock_table.get_item.return_value = {
        "Item": {**base_item, "status": "completed", "current_stage": "completed"}
    }
    terminal_resp = client.patch(f"/api/jobs/{job_id}/status", json={"status": "processing"})
    assert terminal_resp.status_code == 409
    mock_table.update_item.assert_not_called()

    # Arbitrary fields are forbidden
    arbitrary_field_resp = client.patch(
        f"/api/jobs/{job_id}/status",
        json={"status": "queued", "s3_object_key": "uploads/other/hack.mp4"},
    )
    assert arbitrary_field_resp.status_code == 422


def test_dynamodb_errors_and_missing_config_do_not_expose_secrets() -> None:
    # Missing config -> 503
    client_missing, _, _ = build_clients(
        aws_access_key_id="",
        aws_secret_access_key="",
        dynamodb_table_name="",
    )
    resp_missing = client_missing.get("/api/jobs/999e4567-e89b-12d3-a456-426614174333")
    assert resp_missing.status_code == 503
    assert "AWS_ACCESS_KEY_ID" not in resp_missing.json()["detail"]

    app.dependency_overrides.clear()

    # BotoCoreError on get_item -> 502 without internal error leak
    mock_table = MagicMock()
    mock_table.get_item.side_effect = BotoCoreError()
    client_err, _, _ = build_clients(dynamo_table=mock_table)
    resp_err = client_err.get("/api/jobs/999e4567-e89b-12d3-a456-426614174333")
    assert resp_err.status_code == 502
    assert "BotoCoreError" not in resp_err.json()["detail"]


def test_dynamodb_service_initializes_boto3_resource_with_configured_table() -> None:
    with patch("app.services.dynamodb_service.boto3.resource") as mock_resource:
        mock_dynamo = MagicMock()
        mock_table = MagicMock()
        mock_dynamo.Table.return_value = mock_table
        mock_resource.return_value = mock_dynamo

        service = DynamoDBService(
            app_settings=make_test_settings(
                aws_access_key_id="AKIA_FAKE",
                aws_secret_access_key="SECRET_FAKE",
                aws_region="ap-south-1",
                dynamodb_table_name="andaaz-se-jobs",
            )
        )
        created = service.create_job(
            filename="halwa.mp4",
            s3_object_key=VALID_UPLOAD_KEY,
        )

        assert created["status"] == "uploaded"
        assert created["current_stage"] == "upload"
        mock_resource.assert_called_once_with(
            "dynamodb",
            aws_access_key_id="AKIA_FAKE",
            aws_secret_access_key="SECRET_FAKE",
            region_name="ap-south-1",
        )
        mock_dynamo.Table.assert_called_once_with("andaaz-se-jobs")
        mock_table.put_item.assert_called_once()
