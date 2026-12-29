"""Acceptance for story 4.2: an admin sees only their tenant's unanswered questions and can mark
them resolved. The text is shown without who asked or the rest of the conversation."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.unanswered import admin_router
from app.repositories import audit
from app.repositories.answerer import ModelReply
from app.services import unanswered
from tests.test_conversations import (  # noqa: F401
    Model,
    ask,
    client,
    embedder,
    headers,
    leave,
    model,
    turns,
)
from tests.test_search import admin_db  # noqa: F401
from tests.tokens import OTHER_TENANT, TENANT

ADMIN = {"sub": "admin-1", "departments": ["IT"], "roles": ["employee", "admin"]}
REFUSED = ModelReply(answered=False, answer="", citations=[])


def admin(**claims: Any) -> dict[str, str]:
    return headers(**{**ADMIN, **claims})


def shown(client: TestClient, **claims: Any) -> list[dict[str, Any]]:  # noqa: F811
    response = client.get("/admin/questions", headers=admin(**claims))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    result: list[dict[str, Any]] = response.json()
    return result


def resolve(client: TestClient, question: str, **claims: Any) -> int:  # noqa: F811
    path = f"/admin/questions/{question}/resolve"
    return client.post(path, headers=admin(**claims)).status_code


def entries(engine: Engine) -> list[tuple[str, str, str, str]]:
    query = text("SELECT tenant_id, actor, action, target FROM audit_log ORDER BY id")
    with engine.connect() as connection:
        return [(str(r[0]), r[1], r[2], r[3]) for r in connection.execute(query)]


def test_only_unanswered_questions_are_shown_newest_first_and_without_names(
    client: TestClient,  # noqa: F811
    model: Model,  # noqa: F811
    leave: UUID,  # noqa: F811
) -> None:
    ask(client, "alpha answered?")
    model.reply = REFUSED
    ask(client, "alpha first?")
    ask(client, "alpha second?", sub="colleague")

    listed = shown(client)

    assert [q["question"] for q in listed] == ["alpha second?", "alpha first?"]
    assert all(set(q) == {"id", "question", "asked_at"} for q in listed)
    assert all(datetime.fromisoformat(q["asked_at"]).tzinfo for q in listed)


def test_a_follow_up_is_shown_as_the_full_question_it_was_answered_as(
    client: TestClient,  # noqa: F811
    model: Model,  # noqa: F811
    leave: UUID,  # noqa: F811
) -> None:
    conversation = ask(client, "alpha how much leave?")
    model.reply = REFUSED
    model.standalone = "alpha how much leave do part-time staff get?"
    ask(client, "and part-time?", conversation)

    assert [q["question"] for q in shown(client)] == [model.standalone]
    assert turns(client, conversation)[1]["question"] == "and part-time?"


def test_another_tenants_administrator_neither_sees_nor_resolves_them(
    client: TestClient,  # noqa: F811
    model: Model,  # noqa: F811
    leave: UUID,  # noqa: F811
    admin_db: Engine,  # noqa: F811
) -> None:
    model.reply = REFUSED
    ask(client, "alpha?")
    question = shown(client)[0]["id"]

    assert shown(client, tenant_id=OTHER_TENANT) == []
    assert resolve(client, question, tenant_id=OTHER_TENANT) == 404
    assert [q["id"] for q in shown(client)] == [question]
    assert entries(admin_db) == []


def test_an_employee_or_a_signed_out_caller_is_refused(
    client: TestClient,  # noqa: F811
    model: Model,  # noqa: F811
    leave: UUID,  # noqa: F811
    admin_db: Engine,  # noqa: F811
) -> None:
    model.reply = REFUSED
    ask(client, "alpha?")
    question = shown(client)[0]["id"]
    path = f"/admin/questions/{question}/resolve"

    assert client.get("/admin/questions", headers=headers()).status_code == 403
    assert client.post(path, headers=headers()).status_code == 403
    assert client.get("/admin/questions").status_code == 401
    assert client.post(path).status_code == 401
    assert len(shown(client)) == 1
    assert entries(admin_db) == []


def test_a_resolved_question_leaves_the_list_and_is_recorded_once(
    client: TestClient,  # noqa: F811
    model: Model,  # noqa: F811
    leave: UUID,  # noqa: F811
    admin_db: Engine,  # noqa: F811
) -> None:
    model.reply = REFUSED
    conversation = ask(client, "alpha?")
    question = shown(client)[0]["id"]

    assert resolve(client, question) == 204
    assert resolve(client, question, sub="admin-2") == 204

    assert shown(client) == []
    assert entries(admin_db) == [(TENANT, "admin-1", "question.resolve", question)]
    # The owner's chat is as it was.
    assert [t["question"] for t in turns(client, conversation)] == ["alpha?"]


def test_only_an_unanswered_question_can_be_resolved(
    client: TestClient,  # noqa: F811
    model: Model,  # noqa: F811
    leave: UUID,  # noqa: F811
    admin_db: Engine,  # noqa: F811
) -> None:
    ask(client, "alpha?")
    with admin_db.connect() as connection:
        ids = connection.execute(text("SELECT id FROM messages")).scalars().all()

    for message in [*ids, uuid4()]:
        assert resolve(client, str(message)) == 404
    assert entries(admin_db) == []


def test_a_resolution_that_cannot_be_recorded_does_not_happen(
    client: TestClient,  # noqa: F811
    model: Model,  # noqa: F811
    leave: UUID,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model.reply = REFUSED
    ask(client, "alpha?")
    question = shown(client)[0]["id"]

    def fail(*arguments: object) -> None:
        raise RuntimeError("no audit log")

    monkeypatch.setattr(audit, "record", fail)
    with pytest.raises(RuntimeError, match="no audit log"):
        resolve(client, question)

    assert [q["id"] for q in shown(client)] == [question]


def test_the_list_is_capped(
    client: TestClient,  # noqa: F811
    model: Model,  # noqa: F811
    leave: UUID,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model.reply = REFUSED
    for number in range(3):
        ask(client, f"alpha {number}?")
    monkeypatch.setattr(unanswered, "LISTED", 2)

    assert [q["question"] for q in shown(client)] == ["alpha 2?", "alpha 1?"]


def test_the_only_changing_route_is_the_one_that_is_recorded() -> None:
    changing = {
        (method, route.path)
        for route in admin_router.routes
        if isinstance(route, APIRoute)
        for method in (route.methods or set()) - {"GET", "HEAD", "OPTIONS"}
    }

    assert changing == {("POST", "/admin/questions/{question_id}/resolve")}
