"""Acceptance for story 1.4: HR cannot see IT documents; non-admins get 403 on admin actions."""

from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from app.api.auth import get_verifier
from app.main import app
from app.repositories.conversations import get_owned_conversation
from app.repositories.database import database_url, get_engine
from app.repositories.tenant import tenant_transaction
from app.services.auth import TokenVerifier
from tests.seed import World, seed_documents
from tests.tokens import AUDIENCE, ISSUER, OTHER_TENANT, TENANT, StaticKeys, token


@pytest.fixture
def admin_db(config: Config) -> Iterator[Engine]:
    command.upgrade(config, "head")
    engine = create_engine(database_url())
    yield engine
    engine.dispose()
    get_engine().dispose()
    get_engine.cache_clear()


@pytest.fixture
def world(admin_db: Engine) -> World:
    return seed_documents(admin_db, UUID(TENANT), UUID(OTHER_TENANT))


@pytest.fixture
def client() -> Iterator[TestClient]:
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    yield TestClient(app)
    app.dependency_overrides.clear()


def auth(**claims: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(**claims)}"}


HR = {"departments": ["HR"], "roles": ["employee"]}
IT = {"departments": ["IT"], "roles": ["employee"]}
IT_ADMIN = {"departments": ["IT"], "roles": ["employee", "admin"]}


def titles(response: Any) -> set[str]:
    assert response.status_code == 200, response.text
    return {document["title"] for document in response.json()}


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        (HR, {"hr", "shared"}),
        (IT, {"it", "shared"}),
        ({"departments": ["HR", "IT"]}, {"hr", "it", "shared"}),
        ({"departments": []}, set()),
        ({"departments": ["Finance"]}, set()),
        (IT_ADMIN, {"it", "shared"}),
    ],
)
def test_users_list_only_their_departments_documents(
    client: TestClient, world: World, claims: dict[str, Any], expected: set[str]
) -> None:
    assert titles(client.get("/documents", headers=auth(**claims))) == expected


def test_a_user_can_open_a_document_of_their_department(client: TestClient, world: World) -> None:
    response = client.get(f"/documents/{world.documents['hr']}", headers=auth(**HR))

    assert response.json() == {"id": str(world.documents["hr"]), "title": "hr"}


@pytest.mark.parametrize("name", ["it", "no department", "deleted", "other tenant"])
def test_a_hidden_document_looks_like_a_missing_one(
    client: TestClient, world: World, name: str
) -> None:
    hidden = client.get(f"/documents/{world.documents[name]}", headers=auth(**HR))
    missing = client.get(f"/documents/{uuid4()}", headers=auth(**HR))

    assert (hidden.status_code, hidden.json()) == (404, missing.json())


def test_an_admin_sees_every_document_of_their_own_tenant(client: TestClient, world: World) -> None:
    response = client.get("/admin/documents", headers=auth(**IT_ADMIN))

    assert titles(response) == {"hr", "it", "shared", "no department"}
    by_title = {document["title"]: document["departments"] for document in response.json()}
    assert by_title["shared"] == ["HR", "IT"]
    assert by_title["no department"] == []


def set_departments(client: TestClient, document: UUID, codes: list[str], **claims: Any) -> Any:
    return client.put(
        f"/admin/documents/{document}/departments",
        json={"departments": codes},
        headers=auth(**claims),
    )


def test_an_admin_assigns_departments_and_visibility_follows(
    client: TestClient, world: World
) -> None:
    response = set_departments(client, world.documents["it"], ["HR"], **IT_ADMIN)

    assert response.status_code == 204
    assert titles(client.get("/documents", headers=auth(**HR))) == {"hr", "it", "shared"}
    assert titles(client.get("/documents", headers=auth(**IT))) == {"shared"}


@pytest.mark.parametrize("name", ["other tenant", "deleted"])
def test_an_admin_cannot_change_a_document_they_cannot_manage(
    client: TestClient, world: World, name: str
) -> None:
    assert set_departments(client, world.documents[name], [], **IT_ADMIN).status_code == 404


def test_an_unknown_department_changes_nothing(client: TestClient, world: World) -> None:
    response = set_departments(client, world.documents["hr"], ["IT", "Nope"], **IT_ADMIN)

    assert response.status_code == 422
    assert "hr" in titles(client.get("/documents", headers=auth(**HR)))
    assert "hr" not in titles(client.get("/documents", headers=auth(**IT)))


def test_non_admins_get_403_on_every_admin_endpoint(client: TestClient, world: World) -> None:
    paths = app.openapi()["paths"]
    admin_operations = [
        (method, path.replace("{document_id}", str(world.documents["hr"])))
        for path, operations in paths.items()
        if path.startswith("/admin")
        for method in operations
    ]

    assert len(admin_operations) >= 2
    for method, path in admin_operations:
        response = client.request(method, path, headers=auth(**HR), json={"departments": []})
        assert response.status_code == 403, (method, path)
    assert "hr" in titles(client.get("/documents", headers=auth(**HR)))


def test_the_tenant_in_the_token_limits_the_data(client: TestClient, world: World) -> None:
    other = auth(tenant_id=OTHER_TENANT, **HR)

    assert titles(client.get("/documents", headers=other)) == {"other tenant"}


def test_the_api_connects_as_the_role_bound_by_row_level_security(admin_db: Engine) -> None:
    with get_engine().connect() as connection:
        assert connection.execute(text("SELECT current_user")).scalar_one() == "app_rw"


def test_only_its_owner_can_fetch_a_conversation(admin_db: Engine, world: World) -> None:
    owner, colleague, conversation = uuid4(), uuid4(), uuid4()
    with admin_db.begin() as connection:
        for user, subject in ((owner, "owner"), (colleague, "colleague")):
            connection.execute(
                text(
                    "INSERT INTO users (tenant_id, id, subject, email) "
                    "VALUES (:t, :id, :subject, 'user@example.invalid')"
                ),
                {"t": TENANT, "id": user, "subject": subject},
            )
        connection.execute(
            text("INSERT INTO conversations (tenant_id, id, user_id) VALUES (:t, :id, :user)"),
            {"t": TENANT, "id": conversation, "user": owner},
        )

    with tenant_transaction(get_engine(), UUID(TENANT)) as connection:
        assert get_owned_conversation(connection, conversation, "owner") is not None
        assert get_owned_conversation(connection, conversation, "colleague") is None
    with tenant_transaction(get_engine(), UUID(OTHER_TENANT)) as connection:
        assert get_owned_conversation(connection, conversation, "owner") is None


def test_database_errors_do_not_carry_parameter_values(admin_db: Engine) -> None:
    # Error text reaches the log; values such as emails and questions must not.
    with pytest.raises(DBAPIError) as caught, get_engine().connect() as connection:
        connection.execute(text("SELECT CAST(:value AS uuid)"), {"value": "private-marker"})

    assert "private-marker" not in str(caught.value).split("[SQL:")[1]
