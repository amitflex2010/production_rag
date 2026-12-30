"""Signs in to a real Keycloak, loaded with the committed realm, and calls the API."""

import base64
import hashlib
import html
import os
import re
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx2
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.api.auth import get_verifier
from app.api.documents import get_queue, get_storage
from app.main import app
from app.repositories.database import database_url, get_engine
from app.repositories.queue import DramatiqQueue
from app.repositories.setup import ensure_tenant
from app.repositories.storage import LocalStorage
from app.upload_samples import upload_samples
from tests.samples import SAMPLES, load
from tests.seed import seed_documents

REALM_URL = os.environ["AUTH_ISSUER"]
PASSWORD = os.environ["SAMPLE_USER_PASSWORD"]
TENANT_A = "11111111-1111-4111-8111-111111111111"
TENANT_B = "22222222-2222-4222-8222-222222222222"


def tokens(username: str) -> dict[str, Any]:
    response = httpx2.post(
        f"{REALM_URL}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "helpdesk-dev-cli",
            "username": username,
            "password": PASSWORD,
            "scope": "openid",
        },
        timeout=10,
    )
    assert response.status_code == 200, response.json().get("error_description")
    body: dict[str, Any] = response.json()
    return body


@pytest.fixture
def client() -> Iterator[TestClient]:
    get_verifier.cache_clear()
    yield TestClient(app)


def me(client: TestClient, bearer: str) -> Any:
    return client.get("/me", headers={"Authorization": f"Bearer {bearer}"})


@pytest.mark.parametrize(
    ("username", "tenant", "departments", "roles"),
    [
        ("hr.user@tenant-a.example", TENANT_A, ["HR"], ["employee"]),
        ("it.admin@tenant-a.example", TENANT_A, ["IT"], ["admin", "employee"]),
        ("hr.user@tenant-b.example", TENANT_B, ["HR"], ["employee"]),
    ],
)
def test_a_signed_in_user_gets_their_own_tenant_and_departments(
    client: TestClient, username: str, tenant: str, departments: list[str], roles: list[str]
) -> None:
    response = me(client, tokens(username)["access_token"])

    assert response.status_code == 200
    body = response.json()
    assert (body["tenant_id"], body["departments"], sorted(body["roles"])) == (
        tenant,
        departments,
        roles,
    )


def test_a_signed_in_user_has_a_verified_email_for_escalation(client: TestClient) -> None:
    token = tokens("hr.user@tenant-a.example")["access_token"]

    principal = get_verifier().verify(token)

    assert principal.email == "hr.user@tenant-a.example"


def test_a_sample_user_keeps_the_same_subject_across_restarts(client: TestClient) -> None:
    # Fixed in the realm file, so rows stored by subject still match after a fresh import.
    response = me(client, tokens("hr.user@tenant-a.example")["access_token"])

    assert response.json()["subject"] == "aaaaaaaa-0000-4000-8000-000000000001"


def test_access_tokens_last_five_minutes(client: TestClient) -> None:
    assert tokens("hr.user@tenant-a.example")["expires_in"] == 300


@pytest.mark.parametrize("kind", ["id_token", "refresh_token"])
def test_other_keycloak_tokens_are_not_accepted(client: TestClient, kind: str) -> None:
    assert me(client, tokens("hr.user@tenant-a.example")[kind]).status_code == 401


def test_a_user_cannot_change_their_own_tenant_or_department(client: TestClient) -> None:
    username = "hr.user@tenant-a.example"
    headers = {
        "Authorization": f"Bearer {tokens(username)['access_token']}",
        "Accept": "application/json",
    }
    account = httpx2.get(f"{REALM_URL}/account", headers=headers, timeout=10)
    assert account.status_code == 200, "the self-service account API must be reachable"
    profile = {key: value for key, value in account.json().items() if key != "userProfileMetadata"}
    profile["attributes"] = {
        **profile.get("attributes", {}),
        "tenant_id": [TENANT_B],
        "departments": ["IT"],
    }

    httpx2.post(f"{REALM_URL}/account", headers=headers, json=profile, timeout=10)

    body = me(client, tokens(username)["access_token"]).json()
    assert (body["tenant_id"], body["departments"]) == (TENANT_A, ["HR"])


@pytest.fixture
def documents(config: Config) -> Iterator[None]:
    command.upgrade(config, "head")
    engine = create_engine(database_url())
    seed_documents(engine, UUID(TENANT_A), UUID(TENANT_B))
    engine.dispose()
    yield
    get_engine().dispose()
    get_engine.cache_clear()


@pytest.mark.parametrize(
    ("username", "expected"),
    [
        ("hr.user@tenant-a.example", {"hr", "shared"}),
        ("it.admin@tenant-a.example", {"it", "shared"}),
        ("hr.user@tenant-b.example", {"other tenant"}),
    ],
)
def test_signing_in_reaches_only_that_users_documents(
    client: TestClient, documents: None, username: str, expected: set[str]
) -> None:
    response = client.get(
        "/documents", headers={"Authorization": f"Bearer {tokens(username)['access_token']}"}
    )

    assert {document["title"] for document in response.json()} == expected


@pytest.mark.parametrize("user", load("tenants.json")["users"], ids=lambda u: u["username"])
def test_every_sample_asker_signs_in_as_the_samples_describe(
    client: TestClient, user: dict[str, Any]
) -> None:
    tenants = {t["folder"]: t["id"] for t in load("tenants.json")["tenants"]}

    body = me(client, tokens(user["username"])["access_token"]).json()

    assert (body["tenant_id"], body["departments"]) == (
        tenants[user["tenant"]],
        user["departments"],
    )


def test_sample_policies_upload_once_through_the_api(
    client: TestClient, config: Config, tmp_path: Path
) -> None:
    command.upgrade(config, "head")
    seed_tenants()
    app.dependency_overrides[get_storage] = lambda: LocalStorage(tmp_path)
    app.dependency_overrides[get_queue] = lambda: DramatiqQueue(os.environ["QUEUE_URL"])

    def send(method: str, path: str, bearer: str, body: bytes, content_type: str) -> Any:
        headers = {"Authorization": f"Bearer {bearer}", "Content-Type": content_type}
        response = client.request(method, path, content=body, headers=headers)
        assert response.status_code in (200, 201), response.text
        return response.json()

    def bearer(username: str) -> str:
        return str(tokens(username)["access_token"])

    try:
        assert upload_samples(SAMPLES, bearer, send) == 24
        assert upload_samples(SAMPLES, bearer, send) == 0
        headers = {"Authorization": f"Bearer {bearer('hr.user@tenant-b.example')}"}
        titles = {d["title"] for d in client.get("/documents", headers=headers).json()}
    finally:
        app.dependency_overrides.clear()
        get_engine().dispose()
        get_engine.cache_clear()

    assert len(titles) == 6
    assert all(title.endswith("Quillstone Labs") for title in titles)


def seed_tenants() -> None:
    engine = create_engine(database_url())
    with engine.begin() as connection:
        for tenant in load("tenants.json")["tenants"]:
            ensure_tenant(connection, UUID(tenant["id"]), tenant["name"], tenant["departments"])
    engine.dispose()


# Story 3.4a: the client the browser app signs in with.
WEB_APP = "http://127.0.0.1:3000/"


def authorization(redirect: str = WEB_APP, challenge: str | None = None) -> httpx2.Response:
    parameters = {
        "client_id": "helpdesk-web",
        "response_type": "code",
        "scope": "openid profile",
        "redirect_uri": redirect,
    }
    if challenge:
        parameters |= {"code_challenge": challenge, "code_challenge_method": "S256"}
    return httpx2.get(f"{REALM_URL}/protocol/openid-connect/auth", params=parameters, timeout=10)


def test_the_browser_app_signs_in_with_a_code_and_pkce(client: TestClient) -> None:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    page = authorization(challenge=base64.urlsafe_b64encode(digest).decode().rstrip("="))
    assert page.status_code == 200
    action = re.search(r'id="kc-form-login"[^>]*?action="([^"]+)"', page.text)
    assert action, "the sign-in page has no form"
    # Keycloak marks its cookies Secure, and the test network is plain HTTP.
    cookies = "; ".join(f"{name}={value}" for name, value in page.cookies.items())

    signed_in = httpx2.post(
        html.unescape(action.group(1)),
        data={"username": "hr.user@tenant-a.example", "password": PASSWORD},
        headers={"Cookie": cookies},
        timeout=10,
    )
    assert signed_in.status_code == 302 and signed_in.headers["location"].startswith(WEB_APP)
    code = parse_qs(urlsplit(signed_in.headers["location"]).query)["code"][0]
    exchanged = httpx2.post(
        f"{REALM_URL}/protocol/openid-connect/token",
        data={
            "grant_type": "authorization_code",
            "client_id": "helpdesk-web",
            "code": code,
            "redirect_uri": WEB_APP,
            "code_verifier": verifier,
        },
        timeout=10,
    )

    assert exchanged.status_code == 200, exchanged.text
    body = me(client, exchanged.json()["access_token"]).json()
    assert (body["tenant_id"], body["departments"]) == (TENANT_A, ["HR"])


def test_the_browser_client_refuses_sign_in_without_pkce() -> None:
    response = authorization()

    assert response.status_code == 302
    assert "error=invalid_request" in response.headers["location"]


def test_the_browser_client_redirects_only_to_the_app() -> None:
    response = authorization(redirect="http://attacker.example.invalid/", challenge="a" * 43)

    assert response.status_code == 400


def test_the_browser_client_takes_no_passwords_directly() -> None:
    response = httpx2.post(
        f"{REALM_URL}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "helpdesk-web",
            "username": "hr.user@tenant-a.example",
            "password": PASSWORD,
        },
        timeout=10,
    )

    assert response.status_code == 400
    assert response.json()["error"] == "unauthorized_client"
