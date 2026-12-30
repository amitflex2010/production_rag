"""Acceptance for story 3.3: every answer cites retrieved passages; unsupported questions get
"I don't know". The model here is a stand-in that replies whatever a case needs."""

import json
import logging
from collections.abc import Iterator, Sequence
from typing import Any
from unittest.mock import ANY
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.api.auth import get_verifier
from app.api.questions import get_answer_model, get_limiter, get_question_embedder
from app.main import app
from app.repositories.answerer import AnswerUnavailable, ModelReply, Source
from app.repositories.embedder import EmbeddingRejected, EmbeddingUnavailable
from app.services.auth import TokenVerifier
from app.services.questions import PASSAGES, REFUSAL
from app.services.search import MAX_QUESTION
from tests.test_search import Questions, add, admin_db  # noqa: F401
from tests.tokens import AUDIENCE, ISSUER, OTHER_TENANT, StaticKeys, token


class Unlimited:
    def seconds_to_wait(self, tenant_id: UUID, subject: str) -> int:
        return 0


class Model:
    def __init__(self) -> None:
        self.asked: list[tuple[str, list[Source]]] = []
        self.reply = ModelReply(answered=True, answer="25 days.", citations=[1])
        self.failure: Exception | None = None

    def answer(self, question: str, passages: Sequence[Source]) -> ModelReply:
        self.asked.append((question, list(passages)))
        if self.failure:
            raise self.failure
        return self.reply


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


def ask(client: TestClient, question: str = "alpha?", **claims: Any) -> Any:
    headers = {"Authorization": f"Bearer {token(**claims)}"}
    return client.post("/questions", json={"question": question}, headers=headers)


REFUSED = {"answered": False, "answer": REFUSAL, "sources": []}


def test_an_answer_comes_with_the_passages_it_cites(
    client: TestClient,
    model: Model,
    admin_db: Engine,  # noqa: F811
) -> None:
    leave = add(admin_db, "Leave", "alpha 25 days", heading="Entitlement", angle=0.0)
    add(admin_db, "Parking", "something else", heading="Spaces", angle=1.0)

    response = ask(client)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "answered": True,
        "answer": "25 days.",
        "sources": [
            {
                "document_id": str(leave),
                "title": "Leave",
                "heading": "Entitlement",
                "page": None,
            }
        ],
    }
    assert model.asked[0][0] == "alpha?"
    assert [p.title for p in model.asked[0][1]] == ["Leave", "Parking"]


def test_a_passage_cited_twice_is_listed_once(
    client: TestClient,
    model: Model,
    admin_db: Engine,  # noqa: F811
) -> None:
    add(admin_db, "Leave")
    model.reply = ModelReply(answered=True, answer="Yes.", citations=[1, 1])

    assert len(ask(client).json()["sources"]) == 1


@pytest.mark.parametrize(
    "reply",
    [
        ModelReply(answered=False, answer="Probably 30 days.", citations=[1]),
        ModelReply(answered=True, answer="30 days.", citations=[]),
        ModelReply(answered=True, answer="30 days.", citations=[2]),
        ModelReply(answered=True, answer="30 days.", citations=[0]),
        ModelReply(answered=True, answer="30 days.", citations=[1, 99]),
        ModelReply(answered=True, answer="  ", citations=[1]),
    ],
    ids=["not answered", "no citation", "one too high", "zero", "one invented", "blank"],
)
def test_an_unsupported_reply_becomes_i_dont_know(
    client: TestClient,
    model: Model,
    admin_db: Engine,  # noqa: F811
    reply: ModelReply,
) -> None:
    add(admin_db, "Leave")
    model.reply = reply

    assert ask(client).json() == REFUSED


def test_with_nothing_to_go_on_the_model_is_not_called(client: TestClient, model: Model) -> None:
    assert ask(client).json() == REFUSED
    assert model.asked == []


@pytest.mark.parametrize(
    "claims", [{"departments": []}, {"tenant_id": OTHER_TENANT}], ids=["no department", "tenant"]
)
def test_only_the_askers_own_passages_reach_the_model(
    client: TestClient,
    model: Model,
    admin_db: Engine,  # noqa: F811
    claims: dict[str, Any],
) -> None:
    add(admin_db, "Leave")

    assert ask(client, **claims).json() == REFUSED
    assert model.asked == []


def test_another_departments_passages_never_reach_the_model(
    client: TestClient,
    model: Model,
    admin_db: Engine,  # noqa: F811
) -> None:
    add(admin_db, "Leave", department="HR")
    add(admin_db, "Servers", department="IT")

    ask(client)

    assert [p.title for p in model.asked[0][1]] == ["Leave"]


def test_the_model_gets_at_most_the_best_passages(
    client: TestClient,
    model: Model,
    admin_db: Engine,  # noqa: F811
) -> None:
    for number in range(PASSAGES + 3):
        add(admin_db, f"Document {number:02}", angle=number / 100)

    ask(client)

    assert len(model.asked[0][1]) == PASSAGES == 12


def test_sign_in_is_required(client: TestClient, model: Model) -> None:
    response = client.post("/questions", json={"question": "alpha?"})

    assert response.status_code == 401
    assert model.asked == []


@pytest.mark.parametrize("question", ["", "   ", "a" * (MAX_QUESTION + 1)])
def test_an_empty_or_overlong_question_is_rejected(
    client: TestClient, model: Model, embedder: Questions, question: str
) -> None:
    assert ask(client, question).status_code == 422
    assert model.asked == [] and embedder.asked == []


@pytest.mark.parametrize(
    "failure", [AnswerUnavailable("no"), EmbeddingUnavailable("no"), EmbeddingRejected("no")]
)
def test_an_outage_is_an_error_not_i_dont_know(
    client: TestClient,
    model: Model,
    embedder: Questions,
    admin_db: Engine,  # noqa: F811
    failure: Exception,
) -> None:
    add(admin_db, "Leave")
    if isinstance(failure, AnswerUnavailable):
        model.failure = failure
    else:
        embedder.failure = failure

    response = ask(client)

    assert response.status_code == 503
    assert response.json() == {"detail": "Answers are temporarily unavailable"}


def test_neither_question_nor_answer_is_logged(
    client: TestClient,
    model: Model,
    admin_db: Engine,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    add(admin_db, "Leave")
    model.reply = ModelReply(answered=True, answer="secretanswer", citations=[1])
    with caplog.at_level(logging.DEBUG):
        ask(client, "secretquestion alpha")
        model.failure = AnswerUnavailable("The answer service could not be reached")
        ask(client, "secretquestion alpha")

    assert "secretquestion" not in caplog.text and "secretanswer" not in caplog.text
    assert "could not be reached" in caplog.text


def stream(client: TestClient, question: str = "alpha?", **claims: Any) -> Any:
    headers = {"Authorization": f"Bearer {token(**claims)}"}
    return client.post("/questions/stream", json={"question": question}, headers=headers)


def lines(response: Any) -> list[dict[str, Any]]:
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines()]


def test_the_checked_answer_is_streamed_in_pieces_then_its_sources(
    client: TestClient,
    model: Model,
    admin_db: Engine,  # noqa: F811
) -> None:
    add(admin_db, "Leave", heading="Entitlement")
    model.reply = ModelReply(answered=True, answer="You get  25 days.\nEach year.", citations=[1])

    response = stream(client)
    first, *pieces, done = lines(response)

    assert first["type"] == "conversation"
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert len(pieces) > 1 and {p["type"] for p in pieces} == {"text"}
    assert "".join(p["text"] for p in pieces) == "You get  25 days.\nEach year."
    assert done["type"] == "done" and done["answered"] is True
    assert [s["title"] for s in done["sources"]] == ["Leave"]


def test_an_unsupported_reply_never_reaches_the_stream(
    client: TestClient,
    model: Model,
    admin_db: Engine,  # noqa: F811
) -> None:
    add(admin_db, "Leave")
    model.reply = ModelReply(answered=True, answer="Invented text.", citations=[7])

    _, *pieces, done = lines(stream(client))

    assert "".join(p["text"] for p in pieces) == REFUSAL
    assert done == {"type": "done", "answered": False, "sources": [], "message_id": ANY}


def test_a_streamed_question_fails_before_anything_is_sent(
    client: TestClient,
    model: Model,
    admin_db: Engine,  # noqa: F811
) -> None:
    add(admin_db, "Leave")
    model.failure = AnswerUnavailable("no")

    assert stream(client).status_code == 503
    assert stream(client, "").status_code == 422
    assert client.post("/questions/stream", json={"question": "alpha?"}).status_code == 401
