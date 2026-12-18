"""Mocked integration tests for triggering job processing and retrieving final recipes."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import Settings
from app.main import app
from app.services.dynamodb_service import (
    DynamoDBService,
    JobNotFoundError,
    get_dynamodb_service,
)
from app.services.pipeline_service import PipelineService, get_pipeline_service
from app.services.s3_service import S3Service, get_s3_service

JOB_ID = "11111111-2222-4333-8444-555555555555"
UPLOAD_KEY = "uploads/123e4567-e89b-12d3-a456-426614174000/masala-chai.mp4"
RECIPE_S3_KEY = f"processed/{JOB_ID}/final_recipe.json"


def _make_settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[arg-type]
        aws_access_key_id="test-access-key",
        aws_secret_access_key="test-secret-key",
        aws_region="ap-south-1",
        s3_bucket_name="andaaz-se-test-bucket",
        dynamodb_table_name="andaaz-se-jobs",
    )


def _sample_recipe_payload(job_id: str = JOB_ID) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "recipe_title": "Adrak Masala Chai",
        "description": "A warm spiced Indian tea brewed with crushed ginger and whole spices.",
        "preparation_time": None,
        "cooking_time": "10 minutes",
        "servings": "2 cups",
        "ingredients": [
            {
                "ingredient_id": "ing_1",
                "name": "Fresh Ginger",
                "original_names": ["अदरक", "Ginger"],
                "forms": [
                    {
                        "form": "crushed",
                        "role": "base infusion",
                        "quantity": 1,
                        "unit": "inch",
                        "quantity_status": "approximate",
                        "quantity_provenance": "Spoken audio segment seg_0",
                        "evidence_refs": [],
                    }
                ],
                "quantity": 1,
                "unit": "inch",
                "quantity_status": "approximate",
                "quantity_provenance": "Spoken audio segment seg_0",
                "evidence_status": "corroborated",
                "confidence": "high",
                "needs_verification": False,
                "uncertainty_note": None,
                "evidence_refs": [],
            }
        ],
        "intermediate_mixtures": [],
        "numbered_instructions": [
            {
                "step_number": 1,
                "instruction": "Boil water with crushed ginger for a fragrant base.",
                "stage": "cooking",
                "timestamp_start": 4.0,
                "timestamp_end": 18.0,
                "timestamp_precision": "segment_level",
                "timestamp_note": "Segment-level audio timestamp range",
                "ingredients_used": ["Fresh Ginger"],
                "intermediate_mixtures_used": [],
                "consolidated_event_ids": ["evt_1"],
                "evidence_status": "corroborated",
                "confidence": "high",
                "needs_verification": False,
                "evidence_refs": [],
            }
        ],
        "visual_checkpoints": [
            {
                "checkpoint_id": "cp_1",
                "step_number": 1,
                "description": "Rolling simmer visible in the saucepan.",
                "timestamp": 15.0,
                "timestamp_note": "Sampled frame checkpoint",
                "needs_visual_verification": False,
                "evidence_refs": [],
            }
        ],
        "substitutions": [],
        "missing_information": ["Exact tea leaves weight was not stated."],
        "uncertainty_notes": [],
        "verification_status": "partially_verified",
        "source_coverage_note": "Full extracted audio and sampled frames analyzed.",
        "model_used": "gemini-3-flash-preview",
    }


def teardown_function() -> None:
    app.dependency_overrides.clear()


def test_start_job_processing_locks_job_and_triggers_pipeline_in_background() -> None:
    mock_table = MagicMock()
    uploaded_item = {
        "job_id": JOB_ID,
        "user_id": "test-user-sub",
        "filename": "masala-chai.mp4",
        "s3_object_key": UPLOAD_KEY,
        "status": "uploaded",
        "current_stage": "upload",
        "created_at": "2026-12-18T00:00:00+00:00",
        "updated_at": "2026-12-18T00:00:00+00:00",
    }
    locked_item = {
        **uploaded_item,
        "status": "processing",
        "current_stage": "preprocessing",
        "updated_at": "2026-12-18T00:01:00+00:00",
    }
    mock_table.get_item.return_value = {"Item": uploaded_item}
    mock_table.update_item.return_value = {"Attributes": locked_item}
    mock_pipeline = MagicMock(spec=PipelineService)

    test_settings = _make_settings()
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        sub="test-user-sub",
        client_id="4dtkpvf7ltrs48clneqhq0kljq",
    )
    app.dependency_overrides[get_dynamodb_service] = lambda: DynamoDBService(
        app_settings=test_settings,
        table=mock_table,
    )
    app.dependency_overrides[get_pipeline_service] = lambda: mock_pipeline

    client = TestClient(app)
    response = client.post(
        f"/api/jobs/{JOB_ID}/process",
        json={"recipe_title": "Adrak Masala Chai"},
    )

    assert response.status_code == 202
    body = response.json()
    assert body["job_id"] == JOB_ID
    assert body["status"] == "processing"
    assert body["current_stage"] == "preprocessing"
    mock_pipeline.run_job.assert_called_once_with(
        JOB_ID,
        recipe_title="Adrak Masala Chai",
        locked_job=locked_item,
    )


def test_start_job_processing_rejects_duplicate_or_missing_jobs() -> None:
    mock_table = MagicMock()
    mock_table.update_item.side_effect = ClientError(
        {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Condition failed"}},
        "UpdateItem",
    )
    mock_table.get_item.return_value = {
        "Item": {
            "job_id": JOB_ID,
            "user_id": "test-user-sub",
            "filename": "masala-chai.mp4",
            "s3_object_key": UPLOAD_KEY,
            "status": "processing",
            "current_stage": "visual_analysis",
            "created_at": "2026-12-18T00:00:00+00:00",
            "updated_at": "2026-12-18T00:02:00+00:00",
        }
    }
    mock_pipeline = MagicMock(spec=PipelineService)

    test_settings = _make_settings()
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        sub="test-user-sub",
        client_id="4dtkpvf7ltrs48clneqhq0kljq",
    )
    app.dependency_overrides[get_dynamodb_service] = lambda: DynamoDBService(
        app_settings=test_settings,
        table=mock_table,
    )
    app.dependency_overrides[get_pipeline_service] = lambda: mock_pipeline

    client = TestClient(app)
    conflict_resp = client.post(f"/api/jobs/{JOB_ID}/process")
    assert conflict_resp.status_code == 409
    mock_pipeline.run_job.assert_not_called()

    # Nonexistent job -> 404
    mock_table.get_item.return_value = {}
    not_found_resp = client.post(f"/api/jobs/{JOB_ID}/process")
    assert not_found_resp.status_code == 404
    mock_pipeline.run_job.assert_not_called()


def test_background_pipeline_crash_marks_processing_job_as_failed() -> None:
    mock_table = MagicMock()
    uploaded_item = {
        "job_id": JOB_ID,
        "user_id": "test-user-sub",
        "filename": "masala-chai.mp4",
        "s3_object_key": UPLOAD_KEY,
        "status": "uploaded",
        "current_stage": "upload",
        "created_at": "2026-12-18T00:00:00+00:00",
        "updated_at": "2026-12-18T00:00:00+00:00",
    }
    locked_item = {
        **uploaded_item,
        "status": "processing",
        "current_stage": "preprocessing",
        "updated_at": "2026-12-18T00:01:00+00:00",
    }
    mock_table.update_item.side_effect = [
        {"Attributes": locked_item},
        {
            "Attributes": {
                **locked_item,
                "status": "failed",
                "current_stage": "failed",
                "error_message": "Unexpected error during pipeline execution.",
            }
        },
    ]
    mock_table.get_item.side_effect = [{"Item": uploaded_item}, {"Item": locked_item}]

    mock_pipeline = MagicMock(spec=PipelineService)
    mock_pipeline.run_job.side_effect = RuntimeError("unhandled pipeline crash")

    test_settings = _make_settings()
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        sub="test-user-sub",
        client_id="4dtkpvf7ltrs48clneqhq0kljq",
    )
    app.dependency_overrides[get_dynamodb_service] = lambda: DynamoDBService(
        app_settings=test_settings,
        table=mock_table,
    )
    app.dependency_overrides[get_pipeline_service] = lambda: mock_pipeline

    client = TestClient(app)
    response = client.post(f"/api/jobs/{JOB_ID}/process")

    assert response.status_code == 202
    assert mock_table.update_item.call_count == 2
    fail_expr_values = mock_table.update_item.call_args_list[1].kwargs["ExpressionAttributeValues"]
    assert fail_expr_values[":new_status"] == "failed"
    assert "RuntimeError" in fail_expr_values[":error_message"]


def test_get_job_recipe_returns_validated_recipe_and_guards_incomplete_jobs() -> None:
    mock_table = MagicMock()
    mock_s3 = MagicMock()
    test_settings = _make_settings()
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        sub="test-user-sub",
        client_id="4dtkpvf7ltrs48clneqhq0kljq",
    )
    app.dependency_overrides[get_dynamodb_service] = lambda: DynamoDBService(
        app_settings=test_settings,
        table=mock_table,
    )
    app.dependency_overrides[get_s3_service] = lambda: S3Service(
        app_settings=test_settings,
        client=mock_s3,
    )
    client = TestClient(app)

    # Not completed -> 409 Conflict
    mock_table.get_item.return_value = {
        "Item": {
            "job_id": JOB_ID,
            "user_id": "test-user-sub",
            "filename": "masala-chai.mp4",
            "s3_object_key": UPLOAD_KEY,
            "status": "processing",
            "current_stage": "visual_analysis",
            "created_at": "2026-12-18T00:00:00+00:00",
            "updated_at": "2026-12-18T00:02:00+00:00",
        }
    }
    pending_resp = client.get(f"/api/jobs/{JOB_ID}/recipe")
    assert pending_resp.status_code == 409
    mock_s3.get_object.assert_not_called()

    # Completed -> reads from private S3 and returns validated recipe JSON
    mock_table.get_item.return_value = {
        "Item": {
            "job_id": JOB_ID,
            "user_id": "test-user-sub",
            "filename": "masala-chai.mp4",
            "s3_object_key": UPLOAD_KEY,
            "status": "completed",
            "current_stage": "completed",
            "recipe_s3_key": RECIPE_S3_KEY,
            "created_at": "2026-12-18T00:00:00+00:00",
            "updated_at": "2026-12-18T00:05:00+00:00",
        }
    }
    recipe_bytes = json.dumps(_sample_recipe_payload()).encode("utf-8")
    mock_body = MagicMock()
    mock_body.read.return_value = recipe_bytes
    mock_s3.get_object.return_value = {"Body": mock_body}

    ok_resp = client.get(f"/api/jobs/{JOB_ID}/recipe")
    assert ok_resp.status_code == 200
    recipe_json = ok_resp.json()
    assert recipe_json["recipe_title"] == "Adrak Masala Chai"
    assert recipe_json["ingredients"][0]["quantity_status"] == "approximate"
    assert recipe_json["numbered_instructions"][0]["step_number"] == 1
    mock_s3.get_object.assert_called_once_with(
        Bucket="andaaz-se-test-bucket",
        Key=RECIPE_S3_KEY,
    )

    # Malformed stored JSON -> 502 without leaking internals
    bad_body = MagicMock()
    bad_body.read.return_value = b'{"invalid": true}'
    mock_s3.get_object.return_value = {"Body": bad_body}
    bad_resp = client.get(f"/api/jobs/{JOB_ID}/recipe")
    assert bad_resp.status_code == 502
    assert "ValidationError" not in bad_resp.json()["detail"]

    # Missing S3 object -> 404
    mock_s3.get_object.side_effect = ClientError(
        {"Error": {"Code": "NoSuchKey", "Message": "Not found"}},
        "GetObject",
    )
    missing_s3_resp = client.get(f"/api/jobs/{JOB_ID}/recipe")
    assert missing_s3_resp.status_code == 404

    # Missing DynamoDB job -> 404
    mock_table.get_item.return_value = {}
    assert client.get(f"/api/jobs/{JOB_ID}/recipe").status_code == 404
