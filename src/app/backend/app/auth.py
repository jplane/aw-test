import logging
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import (
    InvalidTokenError,
    PyJWKClientError,
    PyJWKError,
    PyJWKSetError,
)

from .config import Settings

logger = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Identity:
    tenant_id: UUID
    object_id: UUID


LOCAL_IDENTITY = Identity(
    tenant_id=UUID("00000000-0000-0000-0000-000000000001"),
    object_id=UUID("00000000-0000-0000-0000-000000000002"),
)


def unauthorized() -> HTTPException:
    return HTTPException(
        401, "A valid API access token is required", {"WWW-Authenticate": "Bearer"}
    )


class TokenVerifier:
    def __init__(self, settings: Settings):
        if settings.entra_tenant_id is None or settings.entra_api_client_id is None:
            raise ValueError("Entra tenant and API client IDs are required.")
        self.tenant_id = settings.entra_tenant_id
        self.audience = str(settings.entra_api_client_id)
        self.scope = settings.entra_scope
        authority = f"https://login.microsoftonline.com/{self.tenant_id}"
        self.issuer = f"{authority}/v2.0"
        self.jwks = jwt.PyJWKClient(f"{authority}/discovery/v2.0/keys", timeout=5)
        self.lock = Lock()
        self.next_refresh = 0.0

    def signing_key(self, kid: str) -> jwt.PyJWK:
        with self.lock:
            keys = self.jwks.get_signing_keys()
            key = next((key for key in keys if key.key_id == kid), None)
            if key is None and monotonic() >= self.next_refresh:
                # Bound network refreshes for unknown key IDs while allowing key rotation.
                self.next_refresh = monotonic() + 30
                keys = self.jwks.get_signing_keys(refresh=True)
                key = next((key for key in keys if key.key_id == kid), None)
        if key is None:
            raise InvalidTokenError("Unknown signing key")
        return key

    def verify(self, token: str) -> Identity:
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
                raise InvalidTokenError("Invalid signing header")
            claims = jwt.decode(
                token,
                self.signing_key(kid).key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.audience,
                options={
                    "require": ["exp", "iss", "aud", "tid", "oid", "ver"],
                    "strict_aud": True,
                },
            )
            if claims["tid"] != str(self.tenant_id) or claims["ver"] != "2.0":
                raise InvalidTokenError("Unexpected token tenant or version")
            oid = claims["oid"]
            if not isinstance(oid, str):
                raise InvalidTokenError("Invalid object identity")
            identity = Identity(self.tenant_id, UUID(oid))
        except (InvalidTokenError, ValueError) as exc:
            raise unauthorized() from exc
        except (PyJWKClientError, PyJWKError, PyJWKSetError) as exc:
            logger.warning("Unable to load Entra signing keys", exc_info=True)
            raise HTTPException(503, "Identity provider keys unavailable") from exc

        scopes = claims.get("scp")
        if not isinstance(scopes, str) or self.scope not in scopes.split():
            raise HTTPException(
                403,
                "The required delegated permission is missing",
                {"WWW-Authenticate": 'Bearer error="insufficient_scope"'},
            )
        return identity


def current_identity(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Identity:
    if request.app.state.auth_mode == "local":
        if "authorization" in request.headers:
            raise HTTPException(409, "Local mode does not accept authorization.")
        return LOCAL_IDENTITY
    if credentials is None:
        raise unauthorized()
    verifier: TokenVerifier = request.app.state.verifier
    return verifier.verify(credentials.credentials)


CurrentIdentity = Annotated[Identity, Depends(current_identity)]
