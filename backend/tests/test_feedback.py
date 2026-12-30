"""Acceptance for story 4.3: users rate answers, and an admin can filter poor ratings. An admin
sees a rated question without who asked, and its answer only if their departments allow every
document it cites."""

import json
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.repositories.answerer import ModelReply
from app.services import feedback
from tests.test_conversations import (  # noqa: F401
    Model,
    client,
    embedder,
    headers,
    leave,
    model,
    send,
    turns,
)
from tests.test_search import admin_db  # noqa: F401
from tests.tokens import OTHER_TENANT

ADMIN = {"sub": "admin-1", "departments": ["HR"], "roles": ["employee", "admin"]}


def answered(
    client: TestClient,  # noqa: F811
    question: str = "alpha?",
    conversation: str | None = None,
    **claims: Any,
) -> tuple[str, str]:
    """The conversation and the answer's id, as the stream gives them."""
    response = send(client, question, conversation, **claims)
    assert response.status_code == 200, response.text
    lines = [json.loads(line) for line in response.text.splitlines()]
    return lines[0]["id"], lines[-1]["message_id"]


def rate(
    client: TestClient,  # noqa: F811
    answer: str,
    rating: int,
    comment: str | None = None,
    **claims: Any,
) -> int:
    body = {"rating": rating, "comment": comment}
    path = f"/answers/{answer}/feedback"
    return client.put(path, json=body, headers=headers(**claims)).status_code


def ratings(client: TestClient, query: str = "", **claims: Any) -> list[dict[str, Any]]:  # noqa: F811
    response = client.get(f"/admin/ratings{query}", headers=headers(**{**ADMIN, **claims}))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    result: list[dict[str, Any]] = response.json()
    return result


def stored(engine: Engine) -> list[tuple[int, str | None]]:
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT rating, comment FROM feedback")).all()
    return [(row.rating, row.comment) for row in rows]


def test_an_answer_can_be_rated_and_the_rating_changed(
    client: TestClient,  # noqa: F811
    leave: UUID,  # noqa: F811
    admin_db: Engine,  # noqa: F811
) -> None:
    conversation, answer = answered(client)
    saved = turns(client, conversation)[0]
    assert (saved["id"], saved["rating"]) == (answer, None)

    assert rate(client, answer, -1, "  It is  out of date ") == 204
    assert stored(admin_db) == [(-1, "It is out of date")]
    assert turns(client, conversation)[0]["rating"] == -1

    assert rate(client, answer, 1, "ignored for a helpful answer") == 204
    assert stored(admin_db) == [(1, None)]
    assert turns(client, conversation)[0]["rating"] == 1


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": "colleague"},
        {"sub": "colleague", "roles": ["employee", "admin"]},
        {"tenant_id": OTHER_TENANT},
    ],
    ids=["colleague", "admin", "other tenant"],
)
def test_only_the_person_who_asked_can_rate(
    client: TestClient,  # noqa: F811
    leave: UUID,  # noqa: F811
    admin_db: Engine,  # noqa: F811
    claims: dict[str, Any],
) -> None:
    answer = answered(client)[1]

    assert rate(client, answer, -1, **claims) == 404
    assert stored(admin_db) == []


def test_only_an_answer_that_exists_can_be_rated_and_sign_in_is_required(
    client: TestClient,  # noqa: F811
    leave: UUID,  # noqa: F811
    admin_db: Engine,  # noqa: F811
) -> None:
    answer = answered(client)[1]
    with admin_db.connect() as connection:
        query = text("SELECT id FROM messages WHERE role = 'user'")
        question = connection.execute(query).scalar_one()

    assert rate(client, str(question), 1) == 404
    assert rate(client, str(uuid4()), 1) == 404
    assert client.put(f"/answers/{answer}/feedback", json={"rating": 1}).status_code == 401
    assert stored(admin_db) == []


@pytest.mark.parametrize("body", [{"rating": 0}, {"rating": 2}, {}, {"comment": "no rating"}])
def test_a_rating_is_helpful_or_not(
    client: TestClient,  # noqa: F811
    leave: UUID,  # noqa: F811
    body: dict[str, Any],
) -> None:
    path = f"/answers/{answered(client)[1]}/feedback"

    assert client.put(path, json=body, headers=headers()).status_code == 422


def test_a_comment_is_limited(client: TestClient, leave: UUID) -> None:  # noqa: F811
    answer = answered(client)[1]

    assert rate(client, answer, -1, "a" * 501) == 422
    assert rate(client, answer, -1, "a" * 500) == 204


def test_a_hidden_answer_cannot_be_rated(
    client: TestClient,  # noqa: F811
    leave: UUID,  # noqa: F811
    admin_db: Engine,  # noqa: F811
) -> None:
    answer = answered(client)[1]

    assert rate(client, answer, -1, departments=["IT"]) == 404
    assert stored(admin_db) == []


def test_poor_ratings_are_shown_alone_until_all_are_asked_for(
    client: TestClient,  # noqa: F811
    leave: UUID,  # noqa: F811
) -> None:
    good = answered(client, "alpha good?")[1]
    bad = answered(client, "alpha bad?", sub="colleague")[1]
    answered(client, "alpha unrated?")
    assert rate(client, bad, -1, "Wrong", sub="colleague") == 204
    assert rate(client, good, 1) == 204

    poor = ratings(client)

    assert [r["id"] for r in poor] == [bad]
    assert set(poor[0]) == {
        "id",
        "question",
        "answer",
        "documents",
        "rating",
        "comment",
        "rated_at",
    }
    assert (poor[0]["question"], poor[0]["answer"]) == ("alpha bad?", "25 days.")
    assert (poor[0]["documents"], poor[0]["comment"]) == (["Leave"], "Wrong")
    assert [r["id"] for r in ratings(client, "?include_good=true")] == [good, bad]


def test_the_answer_is_withheld_from_an_admin_outside_its_departments(
    client: TestClient,  # noqa: F811
    leave: UUID,  # noqa: F811
) -> None:
    rate(client, answered(client)[1], -1)

    withheld = ratings(client, departments=["IT"])[0]

    assert withheld["answer"] is None
    assert (withheld["question"], withheld["documents"]) == ("alpha?", ["Leave"])


def test_the_answer_is_withheld_once_a_cited_document_is_deleted(
    client: TestClient,  # noqa: F811
    leave: UUID,  # noqa: F811
    admin_db: Engine,  # noqa: F811
) -> None:
    rate(client, answered(client)[1], -1)
    with admin_db.begin() as connection:
        connection.execute(
            text("UPDATE documents SET deleted_at = now(), current_version_id = NULL")
        )

    assert ratings(client)[0]["answer"] is None


def test_a_refusal_cites_nothing_so_its_text_is_shown(
    client: TestClient,  # noqa: F811
    model: Model,  # noqa: F811
    leave: UUID,  # noqa: F811
) -> None:
    model.reply = ModelReply(answered=False, answer="", citations=[])
    rate(client, answered(client)[1], -1)

    shown = ratings(client, departments=["IT"])[0]

    assert (shown["answer"], shown["documents"]) == ("I don't know", [])


def test_a_follow_up_is_shown_as_the_full_question_it_was_answered_as(
    client: TestClient,  # noqa: F811
    model: Model,  # noqa: F811
    leave: UUID,  # noqa: F811
) -> None:
    conversation = answered(client)[0]
    model.standalone = "alpha for part-time staff?"
    rate(client, answered(client, "and part-time?", conversation)[1], -1)

    assert ratings(client)[0]["question"] == model.standalone


def test_ratings_are_for_the_tenants_own_administrators(
    client: TestClient,  # noqa: F811
    leave: UUID,  # noqa: F811
) -> None:
    rate(client, answered(client)[1], -1)

    assert ratings(client, tenant_id=OTHER_TENANT) == []
    assert client.get("/admin/ratings", headers=headers()).status_code == 403
    assert client.get("/admin/ratings").status_code == 401


def test_the_list_is_capped(
    client: TestClient,  # noqa: F811
    leave: UUID,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for number in range(3):
        rate(client, answered(client, f"alpha {number}?")[1], -1)
    monkeypatch.setattr(feedback, "LISTED", 2)

    assert [r["question"] for r in ratings(client)] == ["alpha 2?", "alpha 1?"]
