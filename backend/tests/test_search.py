"""Acceptance for story 3.1: only permitted chunks are returned. Vectors here are made up, so
each case decides what is close to the question."""

import logging
import traceback
from collections.abc import Iterator, Sequence
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text

from app.repositories import search as repository
from app.repositories.database import APP_ROLE, database_url, get_engine
from app.repositories.embedder import DIMENSIONS, EmbeddingUnavailable
from app.repositories.setup import ensure_tenant
from app.repositories.tenant import tenant_transaction
from app.services.auth import Principal
from app.services.search import (
    MAX_QUESTION,
    TOP,
    InvalidQuestion,
    Passage,
    SearchFailed,
    SearchService,
)
from tests.tokens import OTHER_TENANT, TENANT

MODEL = "test-model"


def vector(angle: float = 0.0) -> list[float]:
    """Larger angles are further from the question's vector."""
    return [1.0, angle] + [0.0] * (DIMENSIONS - 2)


class Questions:
    model = MODEL

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.failure: Exception | None = None

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.asked.extend(texts)
        if self.failure:
            raise self.failure
        return [vector() for _ in texts]


@pytest.fixture
def admin_db(config: Config) -> Iterator[Engine]:
    command.upgrade(config, "head")
    engine = create_engine(database_url())
    with engine.begin() as connection:
        for tenant in (TENANT, OTHER_TENANT):
            ensure_tenant(connection, UUID(tenant), "Sample", ["HR", "IT"])
    yield engine
    engine.dispose()
    get_engine().dispose()
    get_engine.cache_clear()


def add(
    engine: Engine,
    title: str,
    content: str = "alpha words",
    *,
    heading: str = "Section",
    tenant: str = TENANT,
    department: str | None = "HR",
    angle: float = 0.0,
    current: bool = True,
    deleted: bool = False,
    status: str = "ready",
    model: str = MODEL,
) -> UUID:
    ids = {"t": tenant, "d": uuid4(), "v": uuid4()}
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO documents (tenant_id, id, title, deleted_at) "
                "VALUES (:t, :d, :title, CASE WHEN :deleted THEN now() END)"
            ),
            {**ids, "title": title, "deleted": deleted},
        )
        if department:
            connection.execute(
                text(
                    "INSERT INTO document_departments SELECT :t, :d, id FROM departments "
                    "WHERE tenant_id = :t AND code = :code"
                ),
                {**ids, "code": department},
            )
        connection.execute(
            text(
                "INSERT INTO document_versions (tenant_id, id, document_id, storage_key, "
                "status) VALUES (:t, :v, :d, 'key', :status)"
            ),
            {**ids, "status": status},
        )
        connection.execute(
            text(
                "INSERT INTO chunks (tenant_id, id, version_id, position, heading, content, "
                "content_hash, embedding, embedding_model) VALUES (:t, :id, :v, 0, :heading, "
                ":content, 'h', CAST(:vector AS vector), :model)"
            ),
            {
                **ids,
                "id": uuid4(),
                "heading": heading,
                "content": content,
                "vector": str(vector(angle)),
                "model": model,
            },
        )
        if current:
            connection.execute(
                text("UPDATE documents SET current_version_id = :v WHERE id = :d"), ids
            )
    return UUID(str(ids["d"]))


def person(*departments: str, tenant: str = TENANT) -> Principal:
    return Principal(
        subject="s", tenant_id=UUID(tenant), departments=list(departments), roles=["admin"]
    )


def titles(passages: list[Passage]) -> list[str]:
    return [p.title for p in passages]


def halves(question: str = "alpha", who: Principal | None = None) -> tuple[list[str], list[str]]:
    service = SearchService(get_engine(), Questions())
    by_meaning, by_words = service.halves(who or person("HR"), question)
    return titles(by_meaning), titles(by_words)


@pytest.mark.parametrize(
    "hidden",
    [
        {"tenant": OTHER_TENANT},
        {"department": "IT"},
        {"department": None},
        {"deleted": True},
        {"current": False},  # replaced
        {"current": False, "status": "queued"},
        {"current": False, "status": "failed"},
        {"model": "another-model"},
    ],
)
def test_neither_search_returns_what_the_asker_may_not_see(
    admin_db: Engine, hidden: dict[str, object]
) -> None:
    add(admin_db, "mine", angle=0.5)
    add(admin_db, "hidden", angle=0.0, **hidden)  # type: ignore[arg-type]

    assert halves() == (["mine"], ["mine"])


def test_a_user_with_no_department_gets_nothing_and_nothing_is_sent(admin_db: Engine) -> None:
    add(admin_db, "mine")
    embedder = Questions()

    assert SearchService(get_engine(), embedder).search(person(), "alpha") == []
    assert embedder.asked == []


def test_a_passage_carries_what_an_answer_needs(admin_db: Engine) -> None:
    document = add(admin_db, "Leave", "You get 25 days.", heading="Entitlement")

    (passage,) = SearchService(get_engine(), Questions()).search(person("HR"), "days")

    assert (passage.document_id, passage.title, passage.heading, passage.page) == (
        document,
        "Leave",
        "Entitlement",
        None,
    )
    assert passage.content == "You get 25 days."


def test_any_word_of_a_question_can_match(admin_db: Engine) -> None:
    add(admin_db, "holiday", "Unused holiday moves to next year.")

    assert halves("How much holiday may a zebra carry?")[1] == ["holiday"]


def test_headings_are_searched_by_keyword(admin_db: Engine) -> None:
    add(admin_db, "travel", "Ask your manager.", heading="Relocation allowance")

    assert halves("relocation")[1] == ["travel"]


def test_a_question_of_stop_words_still_searches_by_meaning(admin_db: Engine) -> None:
    add(admin_db, "mine")

    assert halves("what is it?") == (["mine"], [])


def test_a_passage_found_both_ways_ranks_first(admin_db: Engine) -> None:
    add(admin_db, "close only", "nothing shared", angle=0.0)
    add(admin_db, "both", "alpha", angle=0.1)

    assert titles(SearchService(get_engine(), Questions()).search(person("HR"), "alpha")) == [
        "both",
        "close only",
    ]


def test_at_most_the_top_passages_are_returned(admin_db: Engine) -> None:
    for number in range(TOP + 5):
        add(admin_db, f"d{number:02}", angle=number / 100)

    found = titles(SearchService(get_engine(), Questions()).search(person("HR"), "alpha"))

    assert len(found) == TOP
    assert found[0] == "d00"


@pytest.mark.parametrize("question", ["", "  \n ", "\x00"])
def test_an_empty_question_finds_nothing_and_is_not_sent(admin_db: Engine, question: str) -> None:
    embedder = Questions()

    assert SearchService(get_engine(), embedder).search(person("HR"), question) == []
    assert embedder.asked == []


def test_a_question_is_cleaned_and_limited(admin_db: Engine) -> None:
    embedder = Questions()
    service = SearchService(get_engine(), embedder)

    service.search(person("HR"), " al\x00pha\x07 ")
    with pytest.raises(InvalidQuestion):
        service.search(person("HR"), "a" * (MAX_QUESTION + 1))

    assert embedder.asked == ["alpha"]


def test_an_unavailable_service_is_an_error_and_not_a_weaker_result(admin_db: Engine) -> None:
    add(admin_db, "mine")
    embedder = Questions()
    embedder.failure = EmbeddingUnavailable("Waiting for OpenAI: it could not be reached")

    with pytest.raises(EmbeddingUnavailable):
        SearchService(get_engine(), embedder).search(person("HR"), "alpha")


def test_the_question_never_reaches_logs_or_errors(
    admin_db: Engine, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    secret = " ".join(["zebra", "payroll"])  # not spelled out in any line a traceback shows
    SearchService(get_engine(), Questions()).search(person("HR"), secret)

    def broken(connection: object, *_: object) -> None:
        connection.execute(text("SELECT CAST(:q AS int)"), {"q": secret})  # type: ignore[attr-defined]

    monkeypatch.setattr(repository, "matching", broken)
    # PostgreSQL quotes the value in this error, so it must not be passed on.
    with pytest.raises(SearchFailed) as raised:
        SearchService(get_engine(), Questions()).search(person("HR"), secret)

    assert "zebra" not in caplog.text + "".join(traceback.format_exception(raised.value))


def test_the_vector_index_still_finds_the_askers_passages_among_many_others(
    admin_db: Engine,
) -> None:
    """A filtered index scan can give up before it reaches the asker's rows (ADR 0002)."""
    for number in range(5):
        add(admin_db, f"mine {number}", angle=1.0 + number / 10)
    other = add(admin_db, "other", tenant=OTHER_TENANT)
    with admin_db.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO chunks (tenant_id, id, version_id, position, content, "
                "content_hash, embedding, embedding_model) "
                "SELECT c.tenant_id, gen_random_uuid(), c.version_id, n, 'x', 'h', "
                "('[1,' || (n / 100000.0) || repeat(',0', 1534) || ']')::vector, :model "
                "FROM chunks c JOIN documents d ON d.tenant_id = c.tenant_id "
                "AND d.current_version_id = c.version_id, generate_series(1, 3000) n "
                "WHERE d.id = :other"
            ),
            {"other": other, "model": MODEL},
        )
    with admin_db.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("ANALYZE chunks"))
    forced = create_engine(
        database_url(user=APP_ROLE),
        connect_args={
            "options": "-c enable_seqscan=off -c enable_sort=off -c enable_bitmapscan=off"
        },
    )
    try:
        query = repository.vector_query(["HR"], vector(), MODEL)
        with tenant_transaction(forced, UUID(TENANT)) as connection:
            compiled = query.compile(connection, compile_kwargs={"literal_binds": True})
            plan = "\n".join(connection.exec_driver_sql(f"EXPLAIN {compiled}").scalars())
        by_meaning, _ = SearchService(forced, Questions()).halves(person("HR"), "alpha")
    finally:
        forced.dispose()

    assert "chunks_embedding" in plan  # the index is really what is being tested
    assert titles(by_meaning) == [f"mine {number}" for number in range(5)]
