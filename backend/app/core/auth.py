"""Amazon Cognito JWT authentication and FastAPI dependencies."""

from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient
from jwt.exceptions import (
    ExpiredSignatureError,
    InvalidAlgorithmError,
    InvalidIssuerError,
    InvalidSignatureError,
    InvalidTokenError,
    PyJWKClientConnectionError,
    PyJWKClientError,
)

from app.core.config import Settings, settings

logger = logging.getLogger(__name__)

_bearer_scheme = HTTPBearer(auto_error=False)
_ALLOWED_ALGORITHMS = ["RS256"]


class CognitoAuthConfigurationError(Exception):
    """Raised when required Amazon Cognito configuration is missing."""


class CognitoAuthError(Exception):
    """Raised when an incoming bearer token is missing, malformed, or invalid."""


@dataclass(frozen=True)
class AuthenticatedUser:
    """Verified Cognito caller identity extracted strictly from a validated access token."""

    sub: str
    client_id: str
    token_use: str = "access"
    username: str | None = None
    scope: str | None = None


@lru_cache(maxsize=8)
def _get_cached_jwk_client(jwks_url: str, cache_ttl_seconds: int) -> PyJWKClient:
    """Return a cached PyJWKClient so Cognito JWKS keys are reused across requests."""
    return PyJWKClient(
        jwks_url,
        cache_keys=True,
        max_cached_keys=16,
        cache_jwk_set=True,
        lifespan=cache_ttl_seconds,
        timeout=5,
    )


class CognitoJwtVerifier:
    """Verifies Amazon Cognito JWT access tokens against the User Pool JWKS endpoint."""

    def __init__(
        self,
        app_settings: Settings | None = None,
        jwk_client: Any | None = None,
    ) -> None:
        self._settings = app_settings or settings
        self._jwk_client = jwk_client

    def _validate_configuration(self) -> tuple[str, str, str]:
        region = self._settings.cognito_region.strip()
        user_pool_id = self._settings.cognito_user_pool_id.strip()
        app_client_id = self._settings.cognito_app_client_id.strip()
        issuer = self._settings.cognito_issuer
        jwks_url = self._settings.cognito_jwks_url

        if not (region and user_pool_id and app_client_id and issuer and jwks_url):
            raise CognitoAuthConfigurationError(
                "Authentication service is unavailable because Cognito is not fully configured."
            )
        return issuer, jwks_url, app_client_id

    def _get_jwk_client(self, jwks_url: str) -> Any:
        if self._jwk_client is not None:
            return self._jwk_client
        ttl = max(60, int(self._settings.cognito_jwks_cache_ttl_seconds))
        return _get_cached_jwk_client(jwks_url, ttl)

    def verify_access_token(self, token: str) -> AuthenticatedUser:
        """Validate a Cognito access token and return the authenticated caller identity."""
        cleaned_token = token.strip()
        if not cleaned_token or cleaned_token.count(".") != 2:
            raise CognitoAuthError("Invalid authentication credentials.")

        expected_issuer, jwks_url, expected_client_id = self._validate_configuration()

        try:
            jwk_client = self._get_jwk_client(jwks_url)
            signing_key = jwk_client.get_signing_key_from_jwt(cleaned_token)
        except CognitoAuthConfigurationError:
            raise
        except PyJWKClientConnectionError as exc:
            logger.warning("Cognito JWKS endpoint unreachable (%s).", type(exc).__name__)
            raise CognitoAuthError("Unable to verify authentication token.") from exc
        except PyJWKClientError as exc:
            logger.warning("Cognito signing key lookup failed (%s).", type(exc).__name__)
            raise CognitoAuthError("Invalid authentication credentials.") from exc
        except Exception as exc:
            logger.warning("Unexpected JWKS key lookup error (%s).", type(exc).__name__)
            raise CognitoAuthError("Invalid authentication credentials.") from exc

        try:
            payload = jwt.decode(
                cleaned_token,
                signing_key.key,
                algorithms=_ALLOWED_ALGORITHMS,
                issuer=expected_issuer,
                options={
                    "require": ["exp", "iss", "sub", "token_use"],
                    "verify_aud": False,
                },
            )
        except ExpiredSignatureError as exc:
            raise CognitoAuthError("Authentication token has expired.") from exc
        except InvalidIssuerError as exc:
            raise CognitoAuthError("Invalid token issuer.") from exc
        except (InvalidSignatureError, InvalidAlgorithmError) as exc:
            raise CognitoAuthError("Invalid authentication signature.") from exc
        except InvalidTokenError as exc:
            raise CognitoAuthError("Invalid authentication credentials.") from exc

        token_use = payload.get("token_use")
        if token_use != "access":
            raise CognitoAuthError("Invalid token use; access token required.")

        client_id = payload.get("client_id")
        if not isinstance(client_id, str) or not client_id:
            raise CognitoAuthError("Missing client_id claim.")
        if not hmac.compare_digest(client_id, expected_client_id):
            raise CognitoAuthError("Token was not issued for this application client.")

        sub = payload.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            raise CognitoAuthError("Token missing subject identifier.")

        username = payload.get("username")
        scope = payload.get("scope")
        return AuthenticatedUser(
            sub=sub.strip(),
            client_id=client_id,
            token_use="access",
            username=username.strip() if isinstance(username, str) and username.strip() else None,
            scope=scope.strip() if isinstance(scope, str) and scope.strip() else None,
        )


@lru_cache(maxsize=4)
def _get_default_verifier(
    cognito_region: str,
    cognito_user_pool_id: str,
    cognito_app_client_id: str,
    jwks_ttl: int,
) -> CognitoJwtVerifier:
    """Cache the default verifier instance alongside its cached PyJWKClient."""
    return CognitoJwtVerifier(app_settings=settings)


def get_jwt_verifier() -> CognitoJwtVerifier:
    """FastAPI dependency returning the configured CognitoJwtVerifier."""
    return _get_default_verifier(
        settings.cognito_region,
        settings.cognito_user_pool_id,
        settings.cognito_app_client_id,
        settings.cognito_jwks_cache_ttl_seconds,
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    verifier: CognitoJwtVerifier = Depends(get_jwt_verifier),
) -> AuthenticatedUser:
    """FastAPI dependency enforcing Bearer Cognito access token authentication."""
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials.strip()
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were missing or malformed.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        return verifier.verify_access_token(credentials.credentials)
    except CognitoAuthConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except CognitoAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
