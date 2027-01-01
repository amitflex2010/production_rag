"""Story 5.4: no route that takes an id gives one tenant anything of another's.

Every such route the application has must be listed here, so a new one cannot be added untested.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.auth import get_verifier
from app.api.documents import get_queue, get_storage
from app.api.questions import get_answer_model, get_limiter, get_question_embedder
from app.main import app
from app.repositories.answerer import ModelReply
from app.repositories.storage import LocalStorage
from app.services.auth import TokenVerifier
from tests.test_conversations import Model
from tests.test_questions import Unlimited
from tests.test_search import Questions, add, admin_db  # noqa: F401
from tests.test_uploads import PDF, NoQueue
from tests.tokens import AUDIENCE, ISSUER, OTHER_TENANT, TENANT, StaticKeys, token

PDF_FILE = {"file": ("leave.pdf", PDF)}
# (method, path) -> which of the other tenant's ids to put in it, and what to send so that the
# request is valid and reaches the lookup.
ROUTES: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {
    ("get", "/documents/{document_id}"): ("document", {}),
    ("get", "/documents/{document_id}/text"): ("document", {}),
    ("put", "/admin/documents/{document_id}/departments"): (
        "document",
        {"json": {"departments": ["IT"]}},
    ),
    ("post", "/admin/documents/{document_id}/versions"): ("document", {"files": PDF_FILE}),
    ("delete", "/admin/documents/{document_id}"): ("document", {}),
    ("get", "/conversations/{conversation_id}"): ("conversation", {}),
    ("put", "/answers/{answer_id}/feedback"): ("answer", {"json": {"rating": -1}}),
    ("get", "/answers/{answer_id}/escalation"): ("answer", {}),
    ("post", "/answers/{answer_id}/escalation"): ("answer", {}),
    ("post", "/admin/questions/{question_id}/resolve"): ("unanswered", {}),
}


def routes_with_ids() -> set[tuple[str, str]]:
    paths = app.openapi()["paths"]
    return {(method, path) for path, methods in paths.items() for method in methods if "{" in path}


def test_every_route_with_an_id_is_listed() -> None:
    assert routes_with_ids() == set(ROUTES)


def headers(tenant: str) -> dict[str, str]:
    # An administrator of both departments, so that only the tenant stands in the way.
    claims = token(
        tenant_id=tenant,
        sub=f"admin-of-{tenant}",
        departments=["HR", "IT"],
        roles=["employee", "admin"],
        email="admin@sample.example",
        email_verified=True,
    )
    return {"Authorization": f"Bearer {claims}"}


@pytest.fixture
def client(admin_db: Engine, tmp_path: Path) -> Iterator[TestClient]:  # noqa: F811
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    app.dependency_overrides[get_question_embedder] = Questions
    app.dependency_overrides[get_answer_model] = Model
    app.dependency_overrides[get_limiter] = Unlimited
    app.dependency_overrides[get_storage] = lambda: LocalStorage(tmp_path / "files")
    app.dependency_overrides[get_queue] = NoQueue
    with admin_db.begin() as connection:
        connection.execute(text("UPDATE tenants SET support_email = 'help@sample.example'"))
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def theirs(client: TestClient, admin_db: Engine) -> dict[str, str]:  # noqa: F811
    """Ids of things that belong to the other tenant."""
    document = add(admin_db, "Leave", "alpha 25 days", tenant=OTHER_TENANT)

    def ask() -> None:
        body = {"question": "alpha?"}
        reply = client.post("/questions/stream", json=body, headers=headers(OTHER_TENANT))
        assert reply.status_code == 200

    ask()
    refusing = Model()
    refusing.reply = ModelReply(answered=False, answer="", citations=[])
    app.dependency_overrides[get_answer_model] = lambda: refusing
    ask()
    app.dependency_overrides[get_answer_model] = Model
    with admin_db.connect() as connection:

        def one(query: str) -> str:
            return str(connection.execute(text(query), {"t": OTHER_TENANT}).scalar_one())

        answered = (
            "SELECT {} FROM messages WHERE tenant_id = :t AND role = 'assistant' "
            "AND content <> 'I don''t know'"
        )
        ids = {
            "document": str(document),
            "answer": one(answered.format("id")),
            "conversation": one(answered.format("conversation_id")),
        }
    listed = client.get("/admin/questions", headers=headers(OTHER_TENANT)).json()
    ids["unanswered"] = str(listed[0]["id"])
    return ids


def call(client: TestClient, route: tuple[str, str], identifier: str, tenant: str) -> int:
    method, path = route
    url = path.split("{")[0] + identifier + path.split("}")[1]
    reply = client.request(method, url, headers=headers(tenant), **ROUTES[route][1])
    return int(reply.status_code)


def test_another_tenants_id_is_not_found_and_its_owners_is(
    client: TestClient, theirs: dict[str, str]
) -> None:
    refused = {route: call(client, route, theirs[ROUTES[route][0]], TENANT) for route in ROUTES}

    assert refused == {route: 404 for route in ROUTES}
    # The ids are real: their owner gets past the lookup. Deleting comes last.
    for route in sorted(ROUTES, key=lambda r: r[0] == "delete"):
        status = call(client, route, theirs[ROUTES[route][0]], OTHER_TENANT)
        assert status < 300, (route, status)


def test_another_tenants_conversation_cannot_be_continued(
    client: TestClient, theirs: dict[str, str]
) -> None:
    body = {"question": "alpha?", "conversation_id": theirs["conversation"]}

    reply = client.post("/questions/stream", json=body, headers=headers(TENANT))

    assert reply.status_code == 404
