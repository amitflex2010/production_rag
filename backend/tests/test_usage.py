"""Story 5.1: latency, tokens and cost are visible per tenant."""

import json
import logging
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text

from app.api.auth import get_verifier
from app.api.questions import get_answer_model, get_limiter, get_question_embedder
from app.main import app
from app.repositories import metering
from app.repositories.answerer import AnswerUnavailable, OpenAIAnswerer
from app.repositories.embedder import EmbeddingUnavailable, OpenAIEmbedder
from app.services.auth import TokenVerifier
from app.services.usage import report
from app.settings import Price
from app.usage_report import table
from tests.openai_fake import FakeOpenAI, fake_openai
from tests.test_questions import Unlimited
from tests.test_search import add, admin_db  # noqa: F401
from tests.tokens import AUDIENCE, ISSUER, OTHER_TENANT, TENANT, StaticKeys, token

PRICES = {
    "gpt-6-luna": Price(
        input=Decimal("0.10"),
        cached_input=Decimal("0.01"),
        cache_write=Decimal("0.125"),
        output=Decimal("0.50"),
    ),
    "text-embedding-3-small": Price(
        input=Decimal("0.02"),
        cached_input=Decimal("0.02"),
        cache_write=Decimal("0.02"),
        output=Decimal("0"),
    ),
}
ANSWER = json.dumps({"answered": True, "answer": "25 days.", "citations": [1]})


def answerer(url: str, key: str | None = "test-key-not-real") -> OpenAIAnswerer:
    return OpenAIAnswerer(
        SecretStr(key) if key else None,
        model="gpt-6-luna",
        base_url=url,
        reasoning_effort="low",
        max_output_tokens=2000,
        timeout_seconds=5,
        retries=0,
    )


def embedder(url: str) -> OpenAIEmbedder:
    return OpenAIEmbedder(
        SecretStr("test-key-not-real"), model="text-embedding-3-small", base_url=url, retries=0
    )


@pytest.fixture
def openai_server() -> Iterator[FakeOpenAI]:
    with fake_openai() as server:
        server.output = ANSWER
        yield server


@pytest.fixture
def client(admin_db: Engine, openai_server: FakeOpenAI) -> Iterator[TestClient]:  # noqa: F811
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    app.dependency_overrides[get_question_embedder] = lambda: embedder(openai_server.url)
    app.dependency_overrides[get_answer_model] = lambda: answerer(openai_server.url)
    app.dependency_overrides[get_limiter] = Unlimited
    yield TestClient(app)
    app.dependency_overrides.clear()


def post(client: TestClient, path: str, body: dict[str, object], tenant: str = TENANT) -> int:
    headers = {"Authorization": f"Bearer {token(tenant_id=tenant)}"}
    return int(client.post(path, json=body, headers=headers).status_code)


def recorded(engine: Engine, tenant: str = TENANT) -> list[tuple[object, ...]]:
    query = text(
        "SELECT kind, model, tokens_in, tokens_out, tokens_cached, tokens_cache_write, failed "
        "FROM usage_log "
        "WHERE tenant_id = :t ORDER BY id"
    )
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(query, {"t": tenant})]


def searchable(engine: Engine) -> None:
    # The fake's vector for the first text is all ones; the stored passage matches by its words.
    add(engine, "Leave", "alpha words", model="text-embedding-3-small")


def test_a_question_records_each_call_and_the_whole_wait(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
) -> None:
    searchable(admin_db)

    assert post(client, "/questions", {"question": "alpha?"}) == 200

    assert recorded(admin_db) == [
        ("search", "text-embedding-3-small", 1, None, None, None, False),
        ("answer", "gpt-6-luna", 120, 30, 20, 10, False),
        ("question", None, None, None, None, None, False),
    ]
    assert recorded(admin_db, OTHER_TENANT) == []
    with admin_db.connect() as connection:
        waits: dict[str, int] = dict(
            connection.execute(text("SELECT kind, latency_ms FROM usage_log")).all()
        )
    assert waits["question"] >= max(waits["search"], waits["answer"]) >= 0


def test_a_follow_up_in_a_chat_also_records_the_rewrite(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
    openai_server: FakeOpenAI,
) -> None:
    searchable(admin_db)
    headers = {"Authorization": f"Bearer {token()}"}
    first = client.post("/questions/stream", json={"question": "alpha?"}, headers=headers)
    conversation = json.loads(first.text.splitlines()[0])["id"]
    openai_server.output = json.dumps({"question": "alpha words?"})

    client.post(
        "/questions/stream",
        json={"question": "and?", "conversation_id": conversation},
        headers=headers,
    )

    kinds = [row[0] for row in recorded(admin_db)]
    assert kinds[:3] == ["search", "answer", "question"]
    assert kinds[3] == "rewrite" and kinds[-1] == "question"


def test_a_cut_off_answer_keeps_its_tokens_and_counts_as_failed(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
    openai_server: FakeOpenAI,
) -> None:
    searchable(admin_db)
    openai_server.response_status = "incomplete"

    assert post(client, "/questions", {"question": "alpha?"}) == 503

    assert recorded(admin_db)[1:] == [
        ("answer", "gpt-6-luna", 120, 30, 20, 10, True),
        ("question", None, None, None, None, None, True),
    ]


def test_a_rejected_question_is_not_counted(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
) -> None:
    assert post(client, "/questions", {"question": "x" * 5000}) == 422

    assert recorded(admin_db) == []


def test_a_usage_record_that_cannot_be_saved_does_not_lose_the_answer(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    searchable(admin_db)
    with admin_db.begin() as connection:
        connection.execute(text("REVOKE INSERT ON usage_log FROM app_rw"))

    with caplog.at_level(logging.WARNING):
        status = post(client, "/questions", {"question": "alpha secret-marker?"})

    assert status == 200
    assert "Usage could not be recorded" in caplog.text
    assert "secret-marker" not in caplog.text


def test_no_call_is_recorded_when_none_was_made() -> None:
    with metering.collecting() as calls, pytest.raises(AnswerUnavailable):
        answerer("http://127.0.0.1:9/v1", key=None).answer("alpha?", [])

    assert calls == []


def test_a_call_that_fails_is_recorded_without_tokens(openai_server: FakeOpenAI) -> None:
    openai_server.status = 500

    with metering.collecting() as calls, pytest.raises(EmbeddingUnavailable):
        embedder(openai_server.url).embed(["alpha"])

    (call,) = calls
    assert (call.kind, call.failed, call.tokens_in) == ("embedding", True, None)


def insert(
    engine: Engine, tenant: str, kind: str, model: str | None, ms: int, **more: object
) -> None:
    row = (
        {"tokens_in": None, "tokens_out": None, "tokens_cached": None}
        | {
            "tokens_cache_write": None,
            "failed": False,
        }
        | more
    )
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO usage_log (tenant_id, kind, model, latency_ms, tokens_in, "
                "tokens_out, tokens_cached, tokens_cache_write, failed, at) "
                "VALUES (:tenant, :kind, :model, :ms, :tokens_in, :tokens_out, :tokens_cached, "
                ":tokens_cache_write, :failed, '2026-12-30T23:30:00Z')"
            ),
            {"tenant": tenant, "kind": kind, "model": model, "ms": ms, **row},
        )


def test_the_report_gives_each_tenant_its_own_latency_tokens_and_cost(
    admin_db: Engine,  # noqa: F811
) -> None:
    for ms in (1000, 2000, 9000):
        insert(admin_db, TENANT, "question", None, ms, failed=ms == 9000)
    insert(
        admin_db,
        TENANT,
        "answer",
        "gpt-6-luna",
        900,
        tokens_in=1_000_000,
        tokens_out=200_000,
        tokens_cached=400_000,
        tokens_cache_write=100_000,
    )
    insert(admin_db, TENANT, "embedding", "text-embedding-3-small", 100, tokens_in=500_000)
    insert(admin_db, OTHER_TENANT, "answer", "unpriced-model", 100, tokens_in=10, tokens_out=1)

    with admin_db.connect() as connection:
        rows = {row.tenant_id: row for row in report(connection, date(2026, 12, 1), PRICES)}

    mine = rows[UUID(TENANT)]
    assert (mine.day, mine.questions, mine.failed) == (date(2026, 12, 30), 3, 1)
    assert (mine.median_ms, mine.p95_ms, mine.slowest_ms) == (2000, 8300, 9000)
    assert (mine.tokens_in, mine.tokens_out) == (1_500_000, 200_000)
    # Of 1M input: 500k at 0.10, 400k cached at 0.01 and 100k cache writes at 0.125. Then 200k
    # output at 0.50 and 500k embedded at 0.02, all per million.
    assert mine.cost == Decimal("0.1765")
    other = rows[UUID(OTHER_TENANT)]
    assert (other.questions, other.median_ms, other.cost) == (0, None, None)
    printed = table(list(rows.values()))
    assert "$0.1765" in printed and "no price" in printed


def test_the_report_leaves_out_days_before_the_start(admin_db: Engine) -> None:  # noqa: F811
    insert(admin_db, TENANT, "question", None, 5)

    with admin_db.connect() as connection:
        assert report(connection, date(2026, 12, 31), PRICES) == []


def test_the_configured_prices_cover_the_configured_models() -> None:
    from app.settings import AnswerSettings, EmbeddingSettings, UsageSettings

    prices = UsageSettings().prices

    assert AnswerSettings().model in prices and EmbeddingSettings().model in prices


def test_the_report_runs_as_a_command(admin_db: Engine, tmp_path: Path) -> None:  # noqa: F811
    import subprocess

    with admin_db.begin() as connection:
        connection.execute(
            text("INSERT INTO usage_log (tenant_id, kind, latency_ms) VALUES (:t, 'question', 5)"),
            {"t": TENANT},
        )

    result = subprocess.run(
        ["python", "-m", "app.usage_report", "7"],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert "Sample" in result.stdout
