"""Turns a bearer token into the caller's identity. Tenant and departments come from here only."""

from typing import Any, Protocol
from uuid import UUID

import jwt
from pydantic import BaseModel, Field, ValidationError

KNOWN_ROLES = frozenset({"admin", "employee"})
CLOCK_SKEW_SECONDS = 10


class InvalidToken(Exception):
    pass


class KeysUnavailable(Exception):
    """The provider's signing keys cannot be fetched, so no token can be checked."""


class KeySource(Protocol):
    def get(self, kid: str) -> Any:
        """The public key with this id, or None."""
        ...


class Principal(BaseModel):
    subject: str
    tenant_id: UUID
    departments: list[str]
    roles: list[str]
    # Only an address the identity provider has verified. Left out of anything that is returned.
    email: str | None = Field(default=None, exclude=True)


class TokenVerifier:
    def __init__(self, issuer: str, audience: str, keys: KeySource) -> None:
        self._issuer = issuer
        self._audience = audience
        self._keys = keys

    def verify(self, token: str) -> Principal:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            key = self._keys.get(kid) if isinstance(kid, str) else None
            if key is None:
                raise InvalidToken
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self._issuer,
                audience=self._audience,
                leeway=CLOCK_SKEW_SECONDS,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
            principal = Principal(
                subject=claims["sub"],
                tenant_id=claims.get("tenant_id"),
                departments=claims.get("departments", []),
                roles=claims.get("roles", []),
                email=claims.get("email") if claims.get("email_verified") is True else None,
            )
        except (jwt.PyJWTError, ValidationError) as error:
            raise InvalidToken from error
        principal.roles = [role for role in principal.roles if role in KNOWN_ROLES]
        return principal
