from functools import lru_cache
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.repositories.jwks import JwksKeySource, http_fetch
from app.services.auth import InvalidToken, KeysUnavailable, Principal, TokenVerifier
from app.settings import AuthSettings

bearer = HTTPBearer(auto_error=False)


@lru_cache
def get_verifier() -> TokenVerifier:
    settings = AuthSettings()
    fetch = http_fetch(str(settings.jwks_url), settings.jwks_timeout_seconds)
    return TokenVerifier(settings.issuer, settings.audience, JwksKeySource(fetch))


def unauthenticated() -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, "Not authenticated", {"WWW-Authenticate": "Bearer"}
    )


def current_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    verifier: Annotated[TokenVerifier, Depends(get_verifier)],
) -> Principal:
    if credentials is None:
        raise unauthenticated()
    try:
        return verifier.verify(credentials.credentials)
    except InvalidToken:
        raise unauthenticated() from None
    except KeysUnavailable:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Sign-in is temporarily unavailable"
        ) from None


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def require_admin(principal: CurrentPrincipal) -> None:
    if "admin" not in principal.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator role required")
