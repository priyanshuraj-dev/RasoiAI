"""Tests for user-scoped recipe history (GSI pagination) and safe S3/DynamoDB deletion."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import jwt
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.core.auth import CognitoJwtVerifier, get_jwt_verifier
from app.core.config import Settings
from app.main import app
from app.services.dynamodb_service import DynamoDBService, get_dynamodb_service
from app.services.s3_service import S3Service, get_s3_service

COGNITO_REGION = "ap-south-1"
COGNITO_POOL_ID = "ap-south-1_TestPool1"
COGNITO_CLIENT_ID = "testclientid123456"
COGNITO_ISSUER = f"https://cognito-idp.{COGNITO_REGION}.amazonaws.com/{COGNITO_POOL_ID}"

USER_A_SUB = "aaaaaaaa-1111-4111-8111-111111111111"
USER_B_SUB = "bbbbbbbb-2222-4222-8222-222222222222"

_priv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_pub_key = _priv_key.public_key()
_KID = "test-kid-recipes"


class _FakeJwkClient:
    def get_signing_key_from_jwt(self, token: str) -> SimpleNamespace:
        header = jwt.get_unverified_header(token)
        if header.get("kid") != _KID:
            raise jwt.PyJWKClientError("Unknown key")
        return SimpleNamespace(key=_pub_key)


class InMemoryRecipeDynamoTable:
    """In-memory DynamoDB double supporting user_id-created_at-index Query + FilterExpression."""

    def __init__(self, items: list[dict[str, Any]] | None = None) -> None:
        self.items: dict[str, dict[str, Any]] = {
            item["job_id"]: dict(item) for item in (items or [])
        }
        self.query_calls: list[dict[str, Any]] = []
        self.update_calls: list[dict[str, Any]] = []

    def get_item(self, *, Key: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        item = self.items.get(Key["job_id"])
        return {"Item": dict(item)} if item is not None else {}

    def query(self, **kwargs: Any) -> dict[str, Any]:
        self.query_calls.append(dict(kwargs))
        assert kwargs["IndexName"] == "user_id-created_at-index"
        assert kwargs["KeyConditionExpression"] == "user_id = :user_id"

        target_uid = kwargs["ExpressionAttributeValues"][":user_id"]
        scan_forward = kwargs.get("ScanIndexForward", True)
        batch_limit = kwargs.get("Limit", 20)
        start_key = kwargs.get("ExclusiveStartKey")

        # Sparse GSI excludes items missing user_id or created_at
        indexed = [
            dict(it)
            for it in self.items.values()
            if it.get("user_id") == target_uid and it.get("created_at")
        ]
        indexed.sort(
            key=lambda it: (str(it["created_at"]), str(it["job_id"])),
            reverse=not scan_forward,
        )

        start_idx = 0
        if start_key:
            for idx, it in enumerate(indexed):
                if (
                    it["job_id"] == start_key["job_id"]
                    and it["created_at"] == start_key["created_at"]
                    and it["user_id"] == start_key["user_id"]
                ):
                    start_idx = idx + 1
                    break

        window = indexed[start_idx : start_idx + batch_limit]
        scanned_count = len(window)

        has_more = (start_idx + len(window)) < len(indexed)
        last_evaluated_key: dict[str, str] | None = None
        if has_more and window:
            tail = window[-1]
            last_evaluated_key = {
                "job_id": str(tail["job_id"]),
                "user_id": str(tail["user_id"]),
                "created_at": str(tail["created_at"]),
            }

        # Apply DynamoDB FilterExpression AFTER Limit slicing!
        completed_val = kwargs["ExpressionAttributeValues"][":completed"]
        filtered = [
            it
            for it in window
            if it.get("status") == completed_val
            and bool(it.get("recipe_s3_key"))
            and "deleted_at" not in it
        ]

        out: dict[str, Any] = {
            "Items": filtered,
            "Count": len(filtered),
            "ScannedCount": scanned_count,
        }
        if last_evaluated_key is not None:
            out["LastEvaluatedKey"] = last_evaluated_key
        return out

    def update_item(self, **kwargs: Any) -> dict[str, Any]:
        self.update_calls.append(dict(kwargs))
        job_id = kwargs["Key"]["job_id"]
        item = self.items.get(job_id)
        cond = kwargs["ConditionExpression"]
        vals = kwargs["ExpressionAttributeValues"]

        if item is None:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

        if "user_id = :expected_user_id" in cond and item.get("user_id") != vals[":expected_user_id"]:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

        if "#status = :completed" in cond and item.get("status") != vals[":completed"]:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

        if "#status = :deleted" in cond and item.get("status") != vals[":deleted"]:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

        if "attribute_not_exists(deleted_at)" in cond and "deleted_at" in item:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

        if "s3_cleanup_status <> :cleanup_completed" in cond and item.get("s3_cleanup_status") == vals[":cleanup_completed"]:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

        updated = dict(item)
        if ":deleted" in vals and "#status = :deleted" not in cond:
            updated["status"] = vals[":deleted"]
        if ":deleted_stage" in vals:
            updated["current_stage"] = vals[":deleted_stage"]
        if ":deleted_at" in vals:
            updated["deleted_at"] = vals[":deleted_at"]
        if ":pending" in vals:
            updated["s3_cleanup_status"] = vals[":pending"]
        if ":completed" in vals and "#status = :deleted" in cond:
            updated["s3_cleanup_status"] = vals[":completed"]
        if ":cleaned_at" in vals:
            updated["s3_cleaned_at"] = vals[":cleaned_at"]
        if ":updated_at" in vals:
            updated["updated_at"] = vals[":updated_at"]

        self.items[job_id] = updated
        return {"Attributes": dict(updated)}


class FakeRecipeS3Client:
    """In-memory S3 double supporting list_objects_v2, delete_objects, and failure injection."""

    def __init__(self, keys: list[str] | None = None) -> None:
        self.keys: set[str] = set(keys or [])
        self.delete_calls: list[list[str]] = []
        self.fail_next_delete_with_errors: bool = False
        self.fail_next_delete_with_client_error: bool = False

    def list_objects_v2(self, *, Bucket: str, Prefix: str, **_kwargs: Any) -> dict[str, Any]:
        matched = sorted(k for k in self.keys if k.startswith(Prefix))
        return {
            "Contents": [{"Key": k} for k in matched],
            "IsTruncated": False,
        }

    def delete_objects(self, *, Bucket: str, Delete: dict[str, Any]) -> dict[str, Any]:
        requested = [entry["Key"] for entry in Delete["Objects"]]
        self.delete_calls.append(requested)

        if self.fail_next_delete_with_client_error:
            self.fail_next_delete_with_client_error = False
            raise ClientError({"Error": {"Code": "InternalError"}}, "DeleteObjects")

        if self.fail_next_delete_with_errors:
            self.fail_next_delete_with_errors = False
            # Simulate partial delete: first key remains orphaned and reports Error
            if len(requested) > 1:
                for k in requested[1:]:
                    self.keys.discard(k)
            return {
                "Errors": [{"Key": requested[0], "Code": "InternalError", "Message": "Retry"}]
            }

        for k in requested:
            self.keys.discard(k)
        return {"Deleted": [{"Key": k} for k in requested]}


def _make_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "aws_access_key_id": "test-access-key",
        "aws_secret_access_key": "test-secret-key",
        "aws_region": "ap-south-1",
        "s3_bucket_name": "andaaz-se-test-bucket",
        "dynamodb_table_name": "andaaz-se-jobs",
        "dynamodb_user_id_index_name": "user_id-created_at-index",
        "pagination_cursor_secret": "test-hmac-cursor-secret-32-bytes!!",
        "recipes_page_max_evaluated_items": 100,
        "cognito_region": COGNITO_REGION,
        "cognito_user_pool_id": COGNITO_POOL_ID,
        "cognito_app_client_id": COGNITO_CLIENT_ID,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[arg-type]


def _mint_token(sub: str) -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "sub": sub,
            "iss": COGNITO_ISSUER,
            "token_use": "access",
            "client_id": COGNITO_CLIENT_ID,
            "iat": now,
            "exp": now + 3600,
        },
        _priv_key,
        algorithm="RS256",
        headers={"kid": _KID},
    )


def _setup_client(
    items: list[dict[str, Any]],
    s3_keys: list[str] | None = None,
    **setting_overrides: object,
) -> tuple[TestClient, InMemoryRecipeDynamoTable, FakeRecipeS3Client]:
    cfg = _make_settings(**setting_overrides)
    table = InMemoryRecipeDynamoTable(items)
    s3_client = FakeRecipeS3Client(s3_keys)

    app.dependency_overrides[get_jwt_verifier] = lambda: CognitoJwtVerifier(
        app_settings=cfg,
        jwk_client=_FakeJwkClient(),
    )
    app.dependency_overrides[get_dynamodb_service] = lambda: DynamoDBService(
        app_settings=cfg,
        table=table,
    )
    app.dependency_overrides[get_s3_service] = lambda: S3Service(
        app_settings=cfg,
        client=s3_client,
    )
    return TestClient(app), table, s3_client


def teardown_function() -> None:
    app.dependency_overrides.clear()


def _completed_job(job_id: str, user_id: str | None, created_at: str, title: str) -> dict[str, Any]:
    item: dict[str, Any] = {
        "job_id": job_id,
        "filename": f"{job_id}.mp4",
        "s3_object_key": f"uploads/u-{job_id}/{job_id}.mp4",
        "status": "completed",
        "current_stage": "completed",
        "recipe_s3_key": f"processed/{job_id}/final_recipe.json",
        "audio_s3_key": f"processed/{job_id}/audio.wav",
        "metadata_s3_key": f"processed/{job_id}/metadata.json",
        "artifacts": {
            "frames_manifest": f"processed/{job_id}/frames/frames_manifest.json",
            "final_recipe": f"processed/{job_id}/final_recipe.json",
        },
        "recipe": {
            "recipe_title": title,
            "verification_status": "partially_verified",
            "ingredient_count": 6,
            "intermediate_mixture_count": 1,
            "step_count": 4,
            "recipe_s3_key": f"processed/{job_id}/final_recipe.json",
        },
        "created_at": created_at,
        "completed_at": created_at,
        "updated_at": created_at,
    }
    if user_id is not None:
        item["user_id"] = user_id
    return item


def test_recipes_endpoints_require_auth_and_isolate_users_and_legacy_jobs() -> None:
    items = [
        _completed_job("job-a1", USER_A_SUB, "2026-12-18T10:00:00Z", "Paneer Lababdar"),
        _completed_job("job-a2", USER_A_SUB, "2026-12-18T12:00:00Z", "Gajar Ka Halwa"),
        _completed_job("job-b1", USER_B_SUB, "2026-12-18T13:00:00Z", "User B Biryani"),
        _completed_job("job-legacy", None, "2026-12-17T08:00:00Z", "Legacy Recipe"),
        {
            "job_id": "job-a-failed",
            "user_id": USER_A_SUB,
            "filename": "failed.mp4",
            "s3_object_key": "uploads/1/failed.mp4",
            "status": "failed",
            "current_stage": "transcription",
            "created_at": "2026-12-18T14:00:00Z",
            "updated_at": "2026-12-18T14:00:00Z",
        },
        {
            **_completed_job("job-a-deleted", USER_A_SUB, "2026-12-18T15:00:00Z", "Deleted Dish"),
            "status": "deleted",
            "deleted_at": "2026-12-18T15:10:00Z",
            "s3_cleanup_status": "completed",
        },
    ]
    client, _, _ = _setup_client(items)

    # Unauthenticated -> 401
    assert client.get("/api/recipes").status_code == 401
    assert client.delete("/api/recipes/job-a1").status_code == 401

    # User A sees only User A's active completed recipes, newest first (even if ?user_id spoofed)
    headers_a = {"Authorization": f"Bearer {_mint_token(USER_A_SUB)}"}
    resp_a = client.get(f"/api/recipes?user_id={USER_B_SUB}", headers=headers_a)
    assert resp_a.status_code == 200
    body_a = resp_a.json()
    assert [it["job_id"] for it in body_a["items"]] == ["job-a2", "job-a1"]
    assert body_a["items"][0]["recipe_title"] == "Gajar Ka Halwa"
    assert body_a["next_cursor"] is None

    # User B cannot delete User A's job or legacy job -> 404
    headers_b = {"Authorization": f"Bearer {_mint_token(USER_B_SUB)}"}
    assert client.delete("/api/recipes/job-a1", headers=headers_b).status_code == 404
    assert client.delete("/api/recipes/job-legacy", headers=headers_b).status_code == 404


def test_pagination_handles_limit_before_filter_sparse_pages_and_bounds_evaluation() -> None:
    # Mix 6 non-completed/deleted jobs with 3 completed jobs newest-first
    items: list[dict[str, Any]] = [
        {
            "job_id": f"job-fail-{i}",
            "user_id": USER_A_SUB,
            "filename": f"fail_{i}.mp4",
            "s3_object_key": f"uploads/u/{i}.mp4",
            "status": "failed" if i % 2 == 0 else "processing",
            "current_stage": "transcription",
            "created_at": f"2026-12-18T10:{20 - i:02d}:00Z",
            "updated_at": f"2026-12-18T10:{20 - i:02d}:00Z",
        }
        for i in range(6)
    ]
    items.extend(
        [
            _completed_job("comp-newest", USER_A_SUB, "2026-12-18T10:25:00Z", "Newest Curry"),
            _completed_job("comp-middle", USER_A_SUB, "2026-12-18T10:17:30Z", "Middle Dal"),
            _completed_job("comp-oldest", USER_A_SUB, "2026-12-18T10:05:00Z", "Oldest Halwa"),
        ]
    )

    client, _, _ = _setup_client(items, recipes_page_max_evaluated_items=20)
    headers = {"Authorization": f"Bearer {_mint_token(USER_A_SUB)}"}

    # Page 1: limit=2 scans across failed jobs between comp-newest and comp-middle cleanly
    p1 = client.get("/api/recipes?limit=2", headers=headers)
    assert p1.status_code == 200
    d1 = p1.json()
    assert [it["job_id"] for it in d1["items"]] == ["comp-newest", "comp-middle"]
    assert d1["next_cursor"] is not None

    # Page 2 returns comp-oldest and reaches end (next_cursor=None)
    p2 = client.get(f"/api/recipes?limit=2&cursor={d1['next_cursor']}", headers=headers)
    assert p2.status_code == 200
    d2 = p2.json()
    assert [it["job_id"] for it in d2["items"]] == ["comp-oldest"]
    assert d2["next_cursor"] is None

    # Bounded evaluation budget caps evaluated_count per request
    client_bounded, _, _ = _setup_client(items, recipes_page_max_evaluated_items=3)
    bounded = client_bounded.get("/api/recipes?limit=3", headers=headers)
    assert bounded.status_code == 200
    b_data = bounded.json()
    assert b_data["evaluated_count"] <= 3
    assert b_data["next_cursor"] is not None


def test_tampered_and_cross_user_pagination_cursors_rejected_with_400() -> None:
    items = [
        _completed_job("job-a1", USER_A_SUB, "2026-12-18T10:00:00Z", "Dish 1"),
        _completed_job("job-a2", USER_A_SUB, "2026-12-18T11:00:00Z", "Dish 2"),
    ]
    client, _, _ = _setup_client(items)
    headers_a = {"Authorization": f"Bearer {_mint_token(USER_A_SUB)}"}
    headers_b = {"Authorization": f"Bearer {_mint_token(USER_B_SUB)}"}

    p1 = client.get("/api/recipes?limit=1", headers=headers_a)
    assert p1.status_code == 200
    cursor_a = p1.json()["next_cursor"]
    assert cursor_a

    # Tampered signature or malformed cursor -> 400
    tampered = cursor_a[:-2] + ("AA" if not cursor_a.endswith("AA") else "BB")
    assert client.get(f"/api/recipes?cursor={tampered}", headers=headers_a).status_code == 400
    assert client.get("/api/recipes?cursor=eyJqb2JfaWQiOiIxIn0=", headers=headers_a).status_code == 400

    # User B replaying User A's cursor -> 400
    assert client.get(f"/api/recipes?cursor={cursor_a}", headers=headers_b).status_code == 400


def test_deletion_rejects_active_jobs_and_makes_s3_cleanup_retryable_and_idempotent() -> None:
    comp = _completed_job("job-comp", USER_A_SUB, "2026-12-18T12:00:00Z", "Masala Chai")
    proc = {
        "job_id": "job-proc",
        "user_id": USER_A_SUB,
        "filename": "proc.mp4",
        "s3_object_key": "uploads/u/proc.mp4",
        "status": "processing",
        "current_stage": "visual_analysis",
        "created_at": "2026-12-18T13:00:00Z",
        "updated_at": "2026-12-18T13:01:00Z",
    }
    s3_keys = [
        "uploads/u-job-comp/job-comp.mp4",
        "processed/job-comp/audio.wav",
        "processed/job-comp/metadata.json",
        "processed/job-comp/frames/frames_manifest.json",
        "processed/job-comp/frames/frame_000000.jpg",
        "processed/job-comp/final_recipe.json",
        "uploads/u/proc.mp4",
    ]
    client, table, s3_client = _setup_client([comp, proc], s3_keys=s3_keys)
    headers_a = {"Authorization": f"Bearer {_mint_token(USER_A_SUB)}"}

    # Processing (and non-completed) jobs cannot be deleted -> 409
    assert client.delete("/api/recipes/job-proc", headers=headers_a).status_code == 409
    assert "uploads/u/proc.mp4" in s3_client.keys

    # Attempt 1: simulate partial S3 deletion failure -> 502, item marked deleted + pending cleanup
    s3_client.fail_next_delete_with_errors = True
    fail_resp = client.delete("/api/recipes/job-comp", headers=headers_a)
    assert fail_resp.status_code == 502
    assert table.items["job-comp"]["status"] == "deleted"
    assert table.items["job-comp"]["s3_cleanup_status"] == "pending"
    assert len(s3_client.keys) >= 2  # orphaned key + processing video remain

    # Deleted item is already excluded from history and single-job reads -> 404
    assert client.get("/api/recipes", headers=headers_a).json()["items"] == []
    assert client.get("/api/jobs/job-comp", headers=headers_a).status_code == 404
    assert client.get("/api/jobs/job-comp/recipe", headers=headers_a).status_code == 404

    # Attempt 2: retry deletion -> cleans remaining S3 artifacts idempotently and marks completed
    ok_resp = client.delete("/api/recipes/job-comp", headers=headers_a)
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["status"] == "deleted"
    assert body["s3_cleanup_status"] == "completed"
    assert table.items["job-comp"]["s3_cleanup_status"] == "completed"
    assert all(not k.startswith("processed/job-comp/") for k in s3_client.keys)
    assert "uploads/u-job-comp/job-comp.mp4" not in s3_client.keys
    assert "uploads/u/proc.mp4" in s3_client.keys

    # Attempt 3: deleting an already fully deleted job -> 404
    assert client.delete("/api/recipes/job-comp", headers=headers_a).status_code == 404
