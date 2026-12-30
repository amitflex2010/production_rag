"""Acceptance for story 3.4b: follow-up questions work, and a conversation is readable only by its
owner. The model here is a stand-in that replies whatever a case needs."""

import json
import logging
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from unittest.mock import ANY
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.auth import get_verifier
from app.api.questions import get_answer_model, get_limiter, get_question_embedder
from app.main import app
from app.repositories.answerer import AnswerUnavailable, ModelReply, Source, Turn
from app.services.auth import TokenVerifier
from app.services.conversations import HIDDEN, TURNS
from app.services.search import MAX_QUESTION
from tests.test_questions import Unlimited
from tests.test_search import Questions, add, admin_db  # noqa: F401
from tests.tokens import AUDIENCE, ISSUER, OTHER_TENANT, StaticKeys, token


class Model:
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.rewrites: list[tuple[str, list[Turn]]] = []
        self.reply = ModelReply(answered=True, answer="25 days.", citations=[1])
        self.standalone = "alpha standalone?"
        self.failure: Exception | None = None
        self.rewrite_failure: Exception | None = None

    def answer(self, question: str, passages: Sequence[Source]) -> ModelReply:
        self.asked.append(question)
        if self.failure:
            raise self.failure
        return self.reply

    def rewrite(self, question: str, turns: Sequence[Turn]) -> str:
        self.rewrites.append((question, list(turns)))
        if self.rewrite_failure:
            raise self.rewrite_failure
        return self.standalone


@pytest.fixture
def model() -> Model:
    return Model()


@pytest.fixture
def embedder() -> Questions:
    return Questions()


@pytest.fixture
def client(admin_db: Engine, model: Model, embedder: Questions) -> Iterator[TestClient]:  # noqa: F811
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    app.dependency_overrides[get_question_embedder] = lambda: embedder
    app.dependency_overrides[get_answer_model] = lambda: model
    app.dependency_overrides[get_limiter] = Unlimited
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def leave(admin_db: Engine) -> UUID:  # noqa: F811
    return add(admin_db, "Leave", "alpha 25 days", heading="Entitlement")


def headers(**claims: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(**claims)}"}


def send(client: TestClient, question: str, conversation: str | None = None, **claims: Any) -> Any:
    body = {"question": question, "conversation_id": conversation}
    return client.post("/questions/stream", json=body, headers=headers(**claims))


def ask(
    client: TestClient, question: str = "alpha?", conversation: str | None = None, **claims: Any
) -> str:
    """Asks and returns the id of the conversation the question was saved in."""
    response = send(client, question, conversation, **claims)
    assert response.status_code == 200, response.text
    first = json.loads(response.text.splitlines()[0])
    assert first["type"] == "conversation"
    return str(first["id"])


def listed(client: TestClient, **claims: Any) -> list[dict[str, Any]]:
    response = client.get("/conversations", headers=headers(**claims))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    result: list[dict[str, Any]] = response.json()
    return result


def read(client: TestClient, conversation: str, **claims: Any) -> Any:
    return client.get(f"/conversations/{conversation}", headers=headers(**claims))


def turns(client: TestClient, conversation: str, **claims: Any) -> list[dict[str, Any]]:
    response = read(client, conversation, **claims)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    result: list[dict[str, Any]] = response.json()["turns"]
    return result


def count(admin: Engine, table: str) -> int:
    with admin.connect() as connection:
        return int(connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())


def test_a_question_and_its_answer_are_saved(client: TestClient, model: Model, leave: UUID) -> None:
    conversation = ask(client, "alpha  how much?")

    assert [c["id"] for c in listed(client)] == [conversation]
    assert listed(client)[0]["title"] == "alpha how much?"
    assert turns(client, conversation) == [
        {
            "id": ANY,
            "rating": None,
            "question": "alpha how much?",
            "answer": "25 days.",
            "answered": True,
            "hidden": False,
            "sources": [{"document_id": str(leave), "title": "Leave"}],
        }
    ]
    assert model.rewrites == []


def test_a_follow_up_is_rewritten_and_the_original_wording_is_kept(
    client: TestClient, model: Model, embedder: Questions, leave: UUID
) -> None:
    conversation = ask(client, "alpha how much leave?")

    assert ask(client, "and for sickness?", conversation) == conversation

    [(question, history)] = model.rewrites
    assert question == "and for sickness?"
    assert history == [Turn("alpha how much leave?", "25 days.")]
    assert model.asked[-1] == embedder.asked[-1] == "alpha standalone?"
    assert [t["question"] for t in turns(client, conversation)] == [
        "alpha how much leave?",
        "and for sickness?",
    ]
    assert len(listed(client)) == 1


def test_only_the_last_exchanges_are_used_to_rewrite(
    client: TestClient, model: Model, leave: UUID
) -> None:
    conversation = ask(client, "alpha 0")
    for number in range(1, TURNS + 2):
        ask(client, f"alpha {number}", conversation)

    assert [t.question for t in model.rewrites[-1][1]] == ["alpha 1", "alpha 2", "alpha 3"]


@pytest.mark.parametrize("rewritten", ["", "  ", "a" * (MAX_QUESTION + 1)])
def test_an_unusable_rewrite_falls_back_to_the_question_as_typed(
    client: TestClient, model: Model, leave: UUID, rewritten: str
) -> None:
    conversation = ask(client)
    model.standalone = rewritten

    ask(client, "alpha again?", conversation)

    assert model.asked[-1] == "alpha again?"


def test_a_refusal_is_saved_too(client: TestClient, model: Model, leave: UUID) -> None:
    model.reply = ModelReply(answered=False, answer="", citations=[])

    [turn] = turns(client, ask(client))

    assert (turn["answered"], turn["answer"], turn["sources"]) == (False, "I don't know", [])


def test_the_plain_endpoint_saves_nothing(
    client: TestClient,
    leave: UUID,
    admin_db: Engine,  # noqa: F811
) -> None:
    response = client.post("/questions", json={"question": "alpha?"}, headers=headers())

    assert response.status_code == 200
    assert count(admin_db, "conversations") == count(admin_db, "messages") == 0


@pytest.mark.parametrize("stage", ["failure", "rewrite_failure"])
def test_a_failed_question_saves_nothing(
    client: TestClient,
    model: Model,
    leave: UUID,
    admin_db: Engine,  # noqa: F811
    stage: str,
) -> None:
    conversation = ask(client)
    setattr(model, stage, AnswerUnavailable("no"))

    assert send(client, "alpha again?", conversation).status_code == 503
    assert count(admin_db, "messages") == 2


def test_a_failed_first_question_leaves_no_conversation(
    client: TestClient,
    model: Model,
    leave: UUID,
    admin_db: Engine,  # noqa: F811
) -> None:
    model.failure = AnswerUnavailable("no")

    assert send(client, "alpha?").status_code == 503
    assert count(admin_db, "conversations") == 0


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": "colleague"},
        {"sub": "colleague", "roles": ["admin"]},
        {"tenant_id": OTHER_TENANT},
    ],
    ids=["colleague", "admin", "other tenant"],
)
def test_only_the_owner_can_read_or_continue_a_conversation(
    client: TestClient,
    model: Model,
    leave: UUID,
    admin_db: Engine,  # noqa: F811
    claims: dict[str, Any],
) -> None:
    conversation = ask(client)
    asked = len(model.asked)

    assert read(client, conversation, **claims).status_code == 404
    assert send(client, "alpha?", conversation, **claims).status_code == 404
    assert listed(client, **claims) == []
    assert len(model.asked) == asked and model.rewrites == []
    assert count(admin_db, "messages") == 2


def test_an_unknown_conversation_is_not_found_and_sign_in_is_required(
    client: TestClient, model: Model
) -> None:
    assert read(client, str(uuid4())).status_code == 404
    assert send(client, "alpha?", str(uuid4())).status_code == 404
    assert client.get("/conversations").status_code == 401
    assert client.get(f"/conversations/{uuid4()}").status_code == 401
    assert model.asked == []


def test_an_overlong_follow_up_is_rejected_before_any_model_call(
    client: TestClient, model: Model, leave: UUID
) -> None:
    conversation = ask(client)

    assert send(client, "a" * (MAX_QUESTION + 1), conversation).status_code == 422
    assert model.rewrites == []


@pytest.mark.parametrize("change", ["department removed", "document deleted"])
def test_an_answer_its_owner_may_no_longer_see_is_hidden(
    client: TestClient,
    model: Model,
    leave: UUID,
    admin_db: Engine,  # noqa: F811
    change: str,
) -> None:
    conversation = ask(client, "alpha how much?")
    claims: dict[str, Any] = {}
    if change == "department removed":
        claims = {"departments": ["IT"]}
    else:
        with admin_db.begin() as connection:
            connection.execute(text("UPDATE documents SET deleted_at = now()"))

    [turn] = turns(client, conversation, **claims)
    ask(client, "and more?", conversation, **claims)

    assert turn == {
        "id": ANY,
        "rating": None,
        "question": "alpha how much?",
        "answer": HIDDEN,
        "answered": True,
        "hidden": True,
        "sources": [],
    }
    # The hidden text is not given to the rewriting model either.
    assert model.rewrites[-1][1] == [Turn("alpha how much?", None)]


def test_turns_sent_at_the_same_time_keep_each_answer_with_its_question(
    client: TestClient, leave: UUID
) -> None:
    conversation = ask(client, "alpha first")

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda q: ask(client, q, conversation), ["alpha one", "alpha two"]))

    saved = turns(client, conversation)
    assert saved[0]["question"] == "alpha first"
    assert sorted(t["question"] for t in saved[1:]) == ["alpha one", "alpha two"]
    assert {t["answer"] for t in saved} == {"25 days."}


def test_conversations_are_listed_newest_first(client: TestClient, leave: UUID) -> None:
    older, newer = ask(client, "alpha older"), ask(client, "alpha newer")
    ask(client, "alpha more", older)

    assert [(c["id"], c["title"]) for c in listed(client)] == [
        (newer, "alpha newer"),
        (older, "alpha older"),
    ]


def test_saved_questions_and_answers_are_not_logged(
    client: TestClient, model: Model, leave: UUID, caplog: pytest.LogCaptureFixture
) -> None:
    model.reply = ModelReply(answered=True, answer="secretanswer", citations=[1])
    with caplog.at_level(logging.DEBUG):
        conversation = ask(client, "alpha secretquestion")
        ask(client, "secretfollowup", conversation)
        turns(client, conversation)
        listed(client)

    assert "secret" not in caplog.text
