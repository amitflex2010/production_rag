"""Signs in to a real Keycloak, loaded with the committed realm, and calls the API."""

import base64
import hashlib
import html
import json
import os
import re
import secrets
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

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
from app.repositories.directory import KeycloakDirectory
from app.repositories.queue import DramatiqQueue
from app.repositories.setup import ensure_tenant
from app.repositories.storage import LocalStorage
from app.services.tenant_setup import DirectoryUnavailable, Person
from app.settings import KeycloakSettings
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


# Story 4.5: a new organisation, made by the command and signed in to as its users would.
def new_tenant(spec: dict[str, Any]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["python", "-m", "app.new_tenant"],
        input=json.dumps(spec),
        cwd=SAMPLES.parent,
        capture_output=True,
        text=True,
        timeout=120,
    )


def organisation() -> dict[str, Any]:
    # Unique each time: Keycloak keeps its users while the test database is emptied.
    mark = uuid4().hex[:8]
    return {
        "name": f"Fernhollow {mark}",
        "departments": ["HR", "IT"],
        "support_email": f"support@{mark}.example",
        "users": [{"email": f"admin@{mark}.example", "departments": ["IT"], "admin": True}],
    }


def form_action(page: str, form: str) -> str:
    action = re.search(rf'id="{form}"[^>]*?action="([^"]+)"', page)
    assert action, f"the page has no {form}"
    return html.unescape(action.group(1))


def first_sign_in(username: str, temporary: str, chosen: str) -> str:
    """Signs in through the web app's pages, choosing a password as asked. Returns a token."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    page = authorization(challenge=base64.urlsafe_b64encode(digest).decode().rstrip("="))
    jar = dict(page.cookies.items())

    def submit(url: str, data: dict[str, str]) -> httpx2.Response:
        # Keycloak marks its cookies Secure, and the test network is plain HTTP.
        cookies = "; ".join(f"{name}={value}" for name, value in jar.items())
        response = httpx2.post(url, data=data, headers={"Cookie": cookies}, timeout=10)
        jar.update(response.cookies.items())
        return response

    reply = submit(
        form_action(page.text, "kc-form-login"), {"username": username, "password": temporary}
    )
    if reply.status_code == 302 and not reply.headers["location"].startswith(WEB_APP):
        cookies = "; ".join(f"{name}={value}" for name, value in jar.items())
        reply = httpx2.get(reply.headers["location"], headers={"Cookie": cookies}, timeout=10)
        jar.update(reply.cookies.items())
    reply = submit(
        form_action(reply.text, "kc-passwd-update-form"),
        {"password-new": chosen, "password-confirm": chosen},
    )
    assert reply.status_code == 302 and reply.headers["location"].startswith(WEB_APP), reply.text
    exchanged = httpx2.post(
        f"{REALM_URL}/protocol/openid-connect/token",
        data={
            "grant_type": "authorization_code",
            "client_id": "helpdesk-web",
            "code": parse_qs(urlsplit(reply.headers["location"]).query)["code"][0],
            "redirect_uri": WEB_APP,
            "code_verifier": verifier,
        },
        timeout=10,
    )
    return str(exchanged.json()["access_token"])


def test_one_command_makes_a_tenant_whose_admin_can_sign_in_and_sees_only_its_own(
    client: TestClient, documents: None
) -> None:
    spec = organisation()
    email = spec["users"][0]["email"]

    result = new_tenant(spec)

    assert result.returncode == 0, result.stderr
    shown = re.search(rf"{email}  temporary password: (\S+)", result.stdout)
    assert shown, result.stdout
    refused = httpx2.post(
        f"{REALM_URL}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "helpdesk-dev-cli",
            "username": email,
            "password": shown.group(1),
        },
        timeout=10,
    )
    assert refused.status_code != 200, "a temporary password must be changed first"

    token = first_sign_in(email, shown.group(1), secrets.token_urlsafe(16))

    body = me(client, token).json()
    assert (body["departments"], sorted(body["roles"])) == (["IT"], ["admin", "employee"])
    assert body["tenant_id"] not in (TENANT_A, TENANT_B)
    assert get_verifier().verify(token).email == email
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/documents", headers=headers).json() == []
    assert client.get("/admin/documents", headers=headers).json() == []

    again = new_tenant(spec)
    assert again.returncode == 0, again.stderr
    assert "temporary password" not in again.stdout
    assert f"{email} already exists; left as it is." in again.stdout

    # An account a stopped run left without a password is finished by the next one.
    half = Person(email=f"half@{email.split('@')[1]}", departments=["HR"])
    KeycloakDirectory(KeycloakSettings()).create(half, body["tenant_id"])
    spec["users"].append(half.model_dump(include={"email", "departments"}))
    finished = new_tenant(spec)
    assert f"{half.email}  temporary password: " in finished.stdout, finished.stderr


def test_the_command_refuses_an_address_from_another_organisation(
    client: TestClient, documents: None
) -> None:
    spec = organisation()
    spec["users"].append({"email": "hr.user@tenant-a.example", "departments": ["HR"]})

    result = new_tenant(spec)

    assert result.returncode == 1
    assert "hr.user@tenant-a.example already belongs to another account" in result.stderr
    assert "temporary password" not in result.stdout
    headers = {"Authorization": f"Bearer {tokens('hr.user@tenant-a.example')['access_token']}"}
    assert client.get("/me", headers=headers).json()["tenant_id"] == TENANT_A


def test_the_directory_signs_in_again_when_its_admin_token_has_expired() -> None:
    directory = KeycloakDirectory(KeycloakSettings())
    directory._token = "expired"

    (found,) = directory.find("hr.user@tenant-a.example")

    assert (found.tenant_id, found.departments, found.has_password) == (TENANT_A, ["HR"], True)


def test_a_short_password_is_refused(client: TestClient) -> None:
    directory = KeycloakDirectory(KeycloakSettings())
    email = f"{uuid4().hex}@sample.example"
    person = Person(email=email, departments=["HR"], first_name="A", last_name="B")
    user = directory.create(person, TENANT_A)

    with pytest.raises(DirectoryUnavailable, match="400"):
        directory.set_temporary_password(user, "elevenchars")

    directory.set_temporary_password(user, "twelve-chars")
