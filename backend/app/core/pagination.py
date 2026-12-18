"""Tamper-resistant, user-bound opaque pagination cursor utilities."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from typing import Any

from app.core.config import Settings

_FALLBACK_PROCESS_SECRET = secrets.token_hex(32)


class InvalidPaginationCursorError(ValueError):
    """Raised when a pagination cursor is malformed, tampered with, or bound to another user."""


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode((encoded + padding).encode("ascii"))


def derive_cursor_hmac_key(app_settings: Settings) -> bytes:
    """Derive a stable server-side HMAC key for signing pagination cursors."""
    explicit_secret = app_settings.pagination_cursor_secret.strip()
    if explicit_secret:
        return hashlib.sha256(f"cursor-v1:{explicit_secret}".encode("utf-8")).digest()

    material_parts = [
        app_settings.cognito_user_pool_id.strip(),
        app_settings.cognito_app_client_id.strip(),
        app_settings.dynamodb_table_name.strip(),
        app_settings.aws_secret_access_key.strip(),
    ]
    if any(material_parts):
        combined = "|".join(material_parts)
        return hashlib.sha256(f"andaaz-cursor-v1:{combined}".encode("utf-8")).digest()

    return hashlib.sha256(
        f"andaaz-cursor-ephemeral:{_FALLBACK_PROCESS_SECRET}".encode("utf-8")
    ).digest()


def encode_pagination_cursor(
    *,
    last_evaluated_key: dict[str, Any],
    user_id: str,
    secret_key: bytes,
) -> str:
    """Encode and HMAC-sign a DynamoDB LastEvaluatedKey bound to the caller's user_id."""
    cleaned_user_id = user_id.strip()
    if not cleaned_user_id:
        raise ValueError("user_id must not be empty when encoding a pagination cursor.")

    sanitized_key = {
        k: str(last_evaluated_key[k])
        for k in ("job_id", "user_id", "created_at")
        if k in last_evaluated_key and last_evaluated_key[k] is not None
    }
    if set(sanitized_key.keys()) != {"job_id", "user_id", "created_at"}:
        raise ValueError("LastEvaluatedKey must include job_id, user_id, and created_at.")
    if sanitized_key["user_id"] != cleaned_user_id:
        raise ValueError("LastEvaluatedKey user_id must match the authenticated user.")

    payload = {
        "v": 1,
        "sub": cleaned_user_id,
        "key": sanitized_key,
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_token = _b64url_encode(payload_bytes)
    signature = hmac.new(secret_key, payload_token.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_token}.{_b64url_encode(signature)}"


def decode_pagination_cursor(
    cursor: str,
    *,
    expected_user_id: str,
    secret_key: bytes,
) -> dict[str, str]:
    """Validate signature and user binding of a pagination cursor, returning ExclusiveStartKey."""
    cleaned_cursor = cursor.strip()
    if not cleaned_cursor or "." not in cleaned_cursor:
        raise InvalidPaginationCursorError("Invalid pagination cursor.")

    parts = cleaned_cursor.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise InvalidPaginationCursorError("Invalid pagination cursor.")

    payload_token, provided_sig_token = parts
    expected_sig = hmac.new(secret_key, payload_token.encode("ascii"), hashlib.sha256).digest()
    try:
        provided_sig = _b64url_decode(provided_sig_token)
    except Exception as exc:
        raise InvalidPaginationCursorError("Invalid pagination cursor.") from exc

    if not hmac.compare_digest(provided_sig, expected_sig):
        raise InvalidPaginationCursorError("Invalid pagination cursor.")

    try:
        payload = json.loads(_b64url_decode(payload_token).decode("utf-8"))
    except Exception as exc:
        raise InvalidPaginationCursorError("Invalid pagination cursor.") from exc

    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise InvalidPaginationCursorError("Invalid pagination cursor.")

    cursor_sub = payload.get("sub")
    if not isinstance(cursor_sub, str) or not hmac.compare_digest(
        cursor_sub, expected_user_id.strip()
    ):
        raise InvalidPaginationCursorError("Pagination cursor does not belong to the current user.")

    key = payload.get("key")
    if not isinstance(key, dict):
        raise InvalidPaginationCursorError("Invalid pagination cursor.")

    validated_key: dict[str, str] = {}
    for field_name in ("job_id", "user_id", "created_at"):
        val = key.get(field_name)
        if not isinstance(val, str) or not val.strip():
            raise InvalidPaginationCursorError("Invalid pagination cursor.")
        validated_key[field_name] = val

    if not hmac.compare_digest(validated_key["user_id"], expected_user_id.strip()):
        raise InvalidPaginationCursorError("Pagination cursor does not belong to the current user.")

    return validated_key
