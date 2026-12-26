"""Acceptance for story 1.3: bad tokens get 401; tenant and department come from the token."""

import time
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.api.auth import get_verifier
from app.main import app
from app.services.auth import KeysUnavailable, TokenVerifier

ISSUER = "https://issuer.example.invalid/realms/helpdesk"
AUDIENCE = "helpdesk-api"
TENANT = "11111111-1111-4111-8111-111111111111"
OTHER_TENANT = "22222222-2222-4222-8222-222222222222"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ATTACKER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class StaticKeys:
    def get(self, kid: str) -> Any:
        return KEY.public_key() if kid == "test-key" else None


class NoKeys:
    def get(self, kid: str) -> Any:
        raise KeysUnavailable


def claims(**changes: Any) -> dict[str, Any]:
    now = int(time.time())
    values: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "user-1",
        "iat": now,
        "exp": now + 300,
        "tenant_id": TENANT,
        "departments": ["HR"],
        "roles": ["employee", "offline_access"],
    }
    values.update(changes)
    return {name: value for name, value in values.items() if value is not None}


def token(key: Any = KEY, algorithm: str = "RS256", kid: str = "test-key", **changes: Any) -> str:
    return jwt.encode(claims(**changes), key, algorithm=algorithm, headers={"kid": kid})


@pytest.fixture
def client() -> Iterator[TestClient]:
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    yield TestClient(app)
    app.dependency_overrides.clear()


def get_me(client: TestClient, bearer: str, **kwargs: Any) -> Any:
    return client.get("/me", headers={"Authorization": f"Bearer {bearer}"}, **kwargs)


def test_identity_tenant_and_departments_come_from_the_token(client: TestClient) -> None:
    response = get_me(client, token())

    assert response.status_code == 200
    assert response.json() == {
        "subject": "user-1",
        "tenant_id": TENANT,
        "departments": ["HR"],
        "roles": ["employee"],
    }


def test_tenant_and_department_in_the_request_are_ignored(client: TestClient) -> None:
    response = client.get(
        f"/me?tenant_id={OTHER_TENANT}&departments=IT",
        headers={
            "Authorization": f"Bearer {token()}",
            "X-Tenant-ID": OTHER_TENANT,
            "X-Department": "IT",
        },
    )

    assert response.json()["tenant_id"] == TENANT
    assert response.json()["departments"] == ["HR"]


def test_a_token_without_departments_or_roles_grants_none(client: TestClient) -> None:
    response = get_me(client, token(departments=None, roles=None))

    assert response.json()["departments"] == []
    assert response.json()["roles"] == []


BAD_TOKENS: dict[str, Callable[[], str]] = {
    "expired": lambda: token(exp=int(time.time()) - 60),
    "signed with another key": lambda: token(key=ATTACKER_KEY),
    "unknown key id": lambda: token(kid="other"),
    "wrong issuer": lambda: token(iss="https://evil.example.invalid"),
    "wrong audience": lambda: token(aud="account"),
    "unsigned": lambda: token(key=None, algorithm="none"),
    "symmetric algorithm": lambda: token(key="k" * 64, algorithm="HS256"),
    "no expiry": lambda: token(exp=None),
    "no subject": lambda: token(sub=None),
    "no tenant": lambda: token(tenant_id=None),
    "tenant not a uuid": lambda: token(tenant_id="acme"),
    "tenant is a list": lambda: token(tenant_id=[TENANT, OTHER_TENANT]),
    "departments not a list": lambda: token(departments="HR"),
    "not a token": lambda: "not-a-token",
}


@pytest.mark.parametrize("name", BAD_TOKENS)
def test_a_bad_token_gets_401(client: TestClient, name: str) -> None:
    response = get_me(client, BAD_TOKENS[name]())

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json() == {"detail": "Not authenticated"}


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Basic dXNlcjpwYXNz"}])
def test_a_missing_token_gets_401(client: TestClient, headers: dict[str, str]) -> None:
    assert client.get("/me", headers=headers).status_code == 401


def test_unavailable_signing_keys_are_a_503_not_a_pass(client: TestClient) -> None:
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, NoKeys())

    assert get_me(client, token()).status_code == 503


def test_every_route_but_health_requires_a_token(client: TestClient) -> None:
    paths = set(app.openapi()["paths"])

    assert "/me" in paths
    for path in paths - {"/health"}:
        for method in app.openapi()["paths"][path]:
            assert client.request(method, path).status_code == 401, (method, path)


def test_tenant_id_is_a_uuid() -> None:
    principal = TokenVerifier(ISSUER, AUDIENCE, StaticKeys()).verify(token())

    assert principal.tenant_id == UUID(TENANT)
