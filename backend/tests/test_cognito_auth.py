"""Tests for Amazon Cognito JWT verification and user-specific job ownership."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.core.auth import CognitoJwtVerifier, get_jwt_verifier
from app.core.config import Settings
from app.main import app
from app.services.dynamodb_service import DynamoDBService, get_dynamodb_service
from app.services.pipeline_service import PipelineService, get_pipeline_service
from app.services.s3_service import S3Service, get_s3_service

COGNITO_REGION = "ap-south-1"
COGNITO_POOL_ID = "ap-south-1_TestPool1"
COGNITO_CLIENT_ID = "testclientid123456"
COGNITO_ISSUER = f"https://cognito-idp.{COGNITO_REGION}.amazonaws.com/{COGNITO_POOL_ID}"

USER_A_SUB = "aaaaaaaa-1111-4111-8111-111111111111"
USER_B_SUB = "bbbbbbbb-2222-4222-8222-222222222222"
JOB_ID = "11111111-2222-4333-8444-555555555555"
UPLOAD_KEY = "uploads/123e4567-e89b-12d3-a456-426614174000/paneer.mp4"
RECIPE_KEY = f"processed/{JOB_ID}/final_recipe.json"


def _generate_rsa_keypair() -> tuple[Any, Any]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private_key, private_key.public_key()


VALID_PRIVATE_KEY, VALID_PUBLIC_KEY = _generate_rsa_keypair()
ROGUE_PRIVATE_KEY, _ = _generate_rsa_keypair()
KEY_ID = "test-cognito-kid-1"


class FakeJwkClient:
    """In-memory JWKS client double returning our generated RSA public key."""

    def __init__(self, public_key: Any = VALID_PUBLIC_KEY) -> None:
        self.public_key = public_key
        self.lookup_count = 0

    def get_signing_key_from_jwt(self, token: str) -> SimpleNamespace:
        self.lookup_count += 1
        header = jwt.get_unverified_header(token)
        if header.get("kid") != KEY_ID:
            raise jwt.PyJWKClientError("Unable to find a signing key that matches.")
        return SimpleNamespace(key=self.public_key)


class InMemoryDynamoTable:
    """Minimal DynamoDB table double enforcing ConditionExpression on job ownership."""

    def __init__(self, initial_items: dict[str, dict[str, Any]] | None = None) -> None:
        self.items: dict[str, dict[str, Any]] = dict(initial_items or {})
        self.update_calls = 0

    def put_item(self, *, Item: dict[str, Any], ConditionExpression: str) -> None:
        job_id = Item["job_id"]
        if "attribute_not_exists(job_id)" in ConditionExpression and job_id in self.items:
            from botocore.exceptions import ClientError

            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException"}},
                "PutItem",
            )
        self.items[job_id] = dict(Item)

    def get_item(self, *, Key: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        item = self.items.get(Key["job_id"])
        return {"Item": dict(item)} if item is not None else {}

    def update_item(
        self,
        *,
        Key: dict[str, Any],
        UpdateExpression: str,
        ConditionExpression: str,
        ExpressionAttributeValues: dict[str, Any],
        **_kwargs: Any,
    ) -> dict[str, Any]:
        self.update_calls += 1
        job_id = Key["job_id"]
        item = self.items.get(job_id)
        if item is None:
            from botocore.exceptions import ClientError

            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException"}},
                "UpdateItem",
            )
        if ":expected_status" in ExpressionAttributeValues and item.get("status") != ExpressionAttributeValues[":expected_status"]:
            from botocore.exceptions import ClientError

            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException"}},
                "UpdateItem",
            )
        if "user_id = :expected_user_id" in ConditionExpression and item.get("user_id") != ExpressionAttributeValues[":expected_user_id"]:
            from botocore.exceptions import ClientError

            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException"}},
                "UpdateItem",
            )

        updated = dict(item)
        if ":new_status" in ExpressionAttributeValues:
            updated["status"] = ExpressionAttributeValues[":new_status"]
        if ":current_stage" in ExpressionAttributeValues:
            updated["current_stage"] = ExpressionAttributeValues[":current_stage"]
        if ":updated_at" in ExpressionAttributeValues:
            updated["updated_at"] = ExpressionAttributeValues[":updated_at"]
        self.items[job_id] = updated
        return {"Attributes": dict(updated)}


def _make_settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[arg-type]
        aws_access_key_id="test-access-key",
        aws_secret_access_key="test-secret-key",
        aws_region="ap-south-1",
        s3_bucket_name="andaaz-se-test-bucket",
        dynamodb_table_name="andaaz-se-jobs",
        cognito_region=COGNITO_REGION,
        cognito_user_pool_id=COGNITO_POOL_ID,
        cognito_app_client_id=COGNITO_CLIENT_ID,
    )


def _mint_jwt(
    *,
    sub: str = USER_A_SUB,
    issuer: str = COGNITO_ISSUER,
    client_id: str = COGNITO_CLIENT_ID,
    token_use: str = "access",
    expires_offset_seconds: int = 3600,
    private_key: Any = VALID_PRIVATE_KEY,
    kid: str = KEY_ID,
) -> str:
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": sub,
        "iss": issuer,
        "token_use": token_use,
        "client_id": client_id,
        "iat": now,
        "exp": now + expires_offset_seconds,
        "scope": "openid email profile",
    }
    if token_use == "id":
        payload["aud"] = client_id
    return jwt.encode(
        payload,
        private_key,
        algorithm="RS256",
        headers={"kid": kid},
    )


def _sample_recipe_payload() -> dict[str, Any]:
    return {
        "job_id": JOB_ID,
        "recipe_title": "Paneer Lababdar",
        "description": "Rich tomato-cashew gravy with paneer cubes.",
        "preparation_time": None,
        "cooking_time": None,
        "servings": None,
        "ingredients": [],
        "intermediate_mixtures": [],
        "numbered_instructions": [],
        "visual_checkpoints": [],
        "substitutions": [],
        "missing_information": [],
        "uncertainty_notes": [],
        "verification_status": "partially_verified",
        "source_coverage_note": "Full extracted audio and sampled frames analyzed.",
        "model_used": "gemini-3-flash-preview",
    }


def _configure_test_app(
    table: InMemoryDynamoTable | None = None,
    s3_client: MagicMock | None = None,
    pipeline_service: MagicMock | None = None,
) -> tuple[TestClient, InMemoryDynamoTable, MagicMock, MagicMock]:
    test_settings = _make_settings()
    fake_table = table or InMemoryDynamoTable()

    mock_s3 = s3_client or MagicMock()
    if s3_client is None:
        mock_s3.generate_presigned_url.return_value = (
            "https://andaaz-se-test-bucket.s3.ap-south-1.amazonaws.com/presigned"
        )
        mock_s3.head_object.return_value = {
            "ContentLength": 1024 * 1024,
            "ContentType": "video/mp4",
        }
        mock_body = MagicMock()
        mock_body.read.return_value = json.dumps(_sample_recipe_payload()).encode("utf-8")
        mock_s3.get_object.return_value = {"Body": mock_body}

    mock_pipeline = pipeline_service or MagicMock(spec=PipelineService)

    verifier = CognitoJwtVerifier(
        app_settings=test_settings,
        jwk_client=FakeJwkClient(),
    )
    app.dependency_overrides[get_jwt_verifier] = lambda: verifier
    app.dependency_overrides[get_dynamodb_service] = lambda: DynamoDBService(
        app_settings=test_settings,
        table=fake_table,
    )
    app.dependency_overrides[get_s3_service] = lambda: S3Service(
        app_settings=test_settings,
        client=mock_s3,
    )
    app.dependency_overrides[get_pipeline_service] = lambda: mock_pipeline
    return TestClient(app), fake_table, mock_s3, mock_pipeline


def teardown_function() -> None:
    app.dependency_overrides.clear()


def test_cognito_verifier_accepts_valid_token_and_caches_jwks_client() -> None:
    test_settings = _make_settings()
    verifier = CognitoJwtVerifier(app_settings=test_settings, jwk_client=FakeJwkClient())
    token = _mint_jwt(sub=USER_A_SUB)

    caller = verifier.verify_access_token(token)
    assert caller.sub == USER_A_SUB
    assert caller.client_id == COGNITO_CLIENT_ID
    assert caller.token_use == "access"

    with patch("app.core.auth.PyJWKClient") as mock_pyjwk_cls:
        real_verifier = CognitoJwtVerifier(app_settings=test_settings)
        mock_instance = MagicMock()
        mock_instance.get_signing_key_from_jwt.return_value = SimpleNamespace(key=VALID_PUBLIC_KEY)
        mock_pyjwk_cls.return_value = mock_instance

        real_verifier.verify_access_token(token)
        real_verifier.verify_access_token(token)
        mock_pyjwk_cls.assert_called_once()


def test_missing_authorization_header_rejected_with_401_while_health_stays_public() -> None:
    client, _, _, _ = _configure_test_app()

    assert client.get("/api/health").status_code == 200

    assert (
        client.post(
            "/api/upload/presigned-url",
            json={"filename": "halwa.mp4", "content_type": "video/mp4", "file_size": 1024},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/jobs",
            json={"filename": "halwa.mp4", "s3_object_key": UPLOAD_KEY},
        ).status_code
        == 401
    )
    assert client.get(f"/api/jobs/{JOB_ID}").status_code == 401
    assert client.patch(f"/api/jobs/{JOB_ID}/status", json={"status": "queued"}).status_code == 401
    assert client.post(f"/api/jobs/{JOB_ID}/process").status_code == 401
    assert client.get(f"/api/jobs/{JOB_ID}/recipe").status_code == 401
    assert client.post(f"/api/jobs/{JOB_ID}/preprocess").status_code == 401


def test_jwt_validation_rejects_invalid_signature_expired_issuer_token_use_and_client_id() -> None:
    client, _, _, _ = _configure_test_app()

    invalid_tokens = [
        # 3. Invalid JWT signature
        _mint_jwt(private_key=ROGUE_PRIVATE_KEY),
        # 4. Expired token
        _mint_jwt(expires_offset_seconds=-120),
        # 5. Wrong issuer
        _mint_jwt(issuer="https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_WrongPool"),
        # 6. Wrong token_use (ID token instead of access token)
        _mint_jwt(token_use="id"),
        # 7. Wrong app client ID
        _mint_jwt(client_id="wrongclientid999"),
        # Malformed / unknown kid
        _mint_jwt(kid="unknown-kid"),
        "not-even-a-jwt",
    ]

    for bad_token in invalid_tokens:
        resp = client.get(
            f"/api/jobs/{JOB_ID}",
            headers={"Authorization": f"Bearer {bad_token}"},
        )
        assert resp.status_code == 401


def test_user_a_creates_and_accesses_own_job_while_user_id_spoofing_is_rejected() -> None:
    client, table, mock_s3, mock_pipeline = _configure_test_app()
    user_a_headers = {"Authorization": f"Bearer {_mint_jwt(sub=USER_A_SUB)}"}

    # Client cannot supply user_id in payload to claim/override ownership
    spoof_resp = client.post(
        "/api/jobs",
        headers=user_a_headers,
        json={
            "filename": "paneer.mp4",
            "s3_object_key": UPLOAD_KEY,
            "user_id": USER_B_SUB,
        },
    )
    assert spoof_resp.status_code == 422

    # 8. User A creates a job
    create_resp = client.post(
        "/api/jobs",
        headers=user_a_headers,
        json={"filename": "paneer.mp4", "s3_object_key": UPLOAD_KEY},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    job_id = created["job_id"]
    assert created["user_id"] == USER_A_SUB
    assert table.items[job_id]["user_id"] == USER_A_SUB

    # 9. User A accesses their own job
    get_resp = client.get(f"/api/jobs/{job_id}", headers=user_a_headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["user_id"] == USER_A_SUB

    # User A transitions and triggers processing
    process_resp = client.post(f"/api/jobs/{job_id}/process", headers=user_a_headers)
    assert process_resp.status_code == 202
    assert process_resp.json()["status"] == "processing"
    mock_pipeline.run_job.assert_called_once()

    # Simulate completion and fetch own recipe
    table.items[job_id]["status"] = "completed"
    table.items[job_id]["current_stage"] = "completed"
    table.items[job_id]["recipe_s3_key"] = RECIPE_KEY
    recipe_resp = client.get(f"/api/jobs/{job_id}/recipe", headers=user_a_headers)
    assert recipe_resp.status_code == 200
    assert recipe_resp.json()["recipe_title"] == "Paneer Lababdar"
    mock_s3.get_object.assert_called_once_with(
        Bucket="andaaz-se-test-bucket",
        Key=RECIPE_KEY,
    )


def test_user_b_cannot_access_process_or_read_recipe_for_user_a_job() -> None:
    table = InMemoryDynamoTable(
        {
            JOB_ID: {
                "job_id": JOB_ID,
                "user_id": USER_A_SUB,
                "filename": "paneer.mp4",
                "s3_object_key": UPLOAD_KEY,
                "status": "uploaded",
                "current_stage": "upload",
                "created_at": "2026-12-18T10:00:00Z",
                "updated_at": "2026-12-18T10:00:00Z",
            }
        }
    )
    client, _, mock_s3, mock_pipeline = _configure_test_app(table=table)
    user_b_headers = {"Authorization": f"Bearer {_mint_jwt(sub=USER_B_SUB)}"}

    # 10. User B attempting to access User A's job -> 404 (no ownership disclosure)
    assert client.get(f"/api/jobs/{JOB_ID}", headers=user_b_headers).status_code == 404
    assert (
        client.patch(
            f"/api/jobs/{JOB_ID}/status",
            headers=user_b_headers,
            json={"status": "queued"},
        ).status_code
        == 404
    )

    # 11. User B attempting to process User A's job -> 404 without starting pipeline
    assert client.post(f"/api/jobs/{JOB_ID}/process", headers=user_b_headers).status_code == 404
    mock_pipeline.run_job.assert_not_called()
    assert table.update_calls == 0

    # 12. User B attempting to retrieve User A's completed recipe -> 404 without touching S3
    table.items[JOB_ID]["status"] = "completed"
    table.items[JOB_ID]["recipe_s3_key"] = RECIPE_KEY
    assert client.get(f"/api/jobs/{JOB_ID}/recipe", headers=user_b_headers).status_code == 404
    mock_s3.get_object.assert_not_called()


def test_legacy_job_without_user_id_is_denied_safely_with_404() -> None:
    legacy_table = InMemoryDynamoTable(
        {
            JOB_ID: {
                "job_id": JOB_ID,
                "filename": "legacy.mp4",
                "s3_object_key": UPLOAD_KEY,
                "status": "completed",
                "current_stage": "completed",
                "recipe_s3_key": RECIPE_KEY,
                "created_at": "2026-12-17T10:00:00Z",
                "updated_at": "2026-12-17T10:05:00Z",
            }
        }
    )
    client, _, mock_s3, mock_pipeline = _configure_test_app(table=legacy_table)
    user_a_headers = {"Authorization": f"Bearer {_mint_jwt(sub=USER_A_SUB)}"}

    # 13. Old job without user_id -> 404 across all user-facing job endpoints
    assert client.get(f"/api/jobs/{JOB_ID}", headers=user_a_headers).status_code == 404
    assert (
        client.patch(
            f"/api/jobs/{JOB_ID}/status",
            headers=user_a_headers,
            json={"status": "failed"},
        ).status_code
        == 404
    )
    assert client.post(f"/api/jobs/{JOB_ID}/process", headers=user_a_headers).status_code == 404
    assert client.get(f"/api/jobs/{JOB_ID}/recipe", headers=user_a_headers).status_code == 404
    assert legacy_table.update_calls == 0
    mock_pipeline.run_job.assert_not_called()
    mock_s3.get_object.assert_not_called()


def test_presigned_upload_url_requires_auth_and_never_sends_cognito_tokens_to_s3() -> None:
    client, _, mock_s3, _ = _configure_test_app()
    payload = {"filename": "halwa.mp4", "content_type": "video/mp4", "file_size": 1024}

    # 14. Missing auth -> 401
    unauth = client.post("/api/upload/presigned-url", json=payload)
    assert unauth.status_code == 401
    mock_s3.generate_presigned_url.assert_not_called()

    # Valid Cognito access token -> 200 and no Cognito token sent in S3 params
    token = _mint_jwt(sub=USER_A_SUB)
    authed = client.post(
        "/api/upload/presigned-url",
        headers={"Authorization": f"Bearer {token}"},
        json=payload,
    )
    assert authed.status_code == 200
    body = authed.json()
    assert body["object_key"].startswith("uploads/")
    assert body["required_headers"] == {"Content-Type": "video/mp4"}

    s3_kwargs = mock_s3.generate_presigned_url.call_args.kwargs
    assert "Authorization" not in s3_kwargs["Params"]
    assert token not in str(s3_kwargs)
