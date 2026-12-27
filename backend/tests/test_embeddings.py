"""Acceptance for story 2.4: 1,536-dimension vectors stored; unchanged chunks are not embedded
again."""

import io
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from dramatiq.middleware import TimeLimitExceeded
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text

from app.repositories.database import database_url, get_engine
from app.repositories.embedder import (
    DIMENSIONS,
    Embedder,
    EmbeddingRejected,
    EmbeddingUnavailable,
    OpenAIEmbedder,
)
from app.repositories.storage import LocalStorage
from app.services.chunking import MAX_BYTES, chunk
from app.services.embeddings import MAX_BATCH, batches
from app.services.parsing import Section
from app.services.processing import MAX_ATTEMPTS, ProcessingFailed, process, requeue_pending
from tests.openai_fake import FakeEmbedder, fake_openai
from tests.seed import seed_documents
from tests.tokens import OTHER_TENANT, TENANT

TWO_SECTIONS = b"## A\nOne.\n## B\nTwo."
WAITING = "Waiting for OpenAI: it could not be reached"


@pytest.fixture
def admin_db(config: Config) -> Iterator[Engine]:
    command.upgrade(config, "head")
    engine = create_engine(database_url())
    seed_documents(engine, UUID(TENANT), UUID(OTHER_TENANT))
    yield engine
    engine.dispose()
    get_engine().dispose()
    get_engine.cache_clear()


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path)


def add_version(
    engine: Engine,
    storage: LocalStorage,
    content: bytes,
    tenant: str = TENANT,
    title: str = "hr",
) -> UUID:
    version_id = uuid4()
    key = f"{tenant}/{version_id}"
    storage.save(key, io.BytesIO(content))
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO document_versions (tenant_id, id, document_id, storage_key, "
                "status, content_type, size_bytes) SELECT :t, :v, id, :key, 'queued', "
                "'text/plain', :size FROM documents WHERE tenant_id = :t AND title = :title"
            ),
            {
                "t": tenant,
                "v": version_id,
                "key": key,
                "size": len(content),
                "title": title,
            },
        )
    return version_id


def run(storage: LocalStorage, version_id: UUID, embedder: Embedder, tenant: str = TENANT) -> None:
    process(get_engine(), storage, embedder, UUID(tenant), version_id, stale_seconds=600)


def rows(engine: Engine, query: str, **parameters: Any) -> list[Any]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(query), parameters)]


def state(engine: Engine, version_id: UUID) -> Any:
    query = "SELECT status, error, attempts FROM document_versions WHERE id = :id"
    return rows(engine, query, id=version_id)[0]


def stored(engine: Engine, version_id: UUID) -> Any:
    query = (
        "SELECT vector_dims(embedding), embedding_model FROM chunks WHERE version_id = :id "
        "ORDER BY position"
    )
    return rows(engine, query, id=version_id)


def current(engine: Engine) -> list[Any]:
    query = "SELECT current_version_id FROM documents WHERE current_version_id IS NOT NULL"
    return [row[0] for row in rows(engine, query)]


def test_vectors_are_stored_and_the_version_becomes_current(
    admin_db: Engine, storage: LocalStorage
) -> None:
    version_id = add_version(admin_db, storage, TWO_SECTIONS)
    embedder = FakeEmbedder()

    run(storage, version_id, embedder)

    assert stored(admin_db, version_id) == [(DIMENSIONS, "test-model")] * 2
    assert embedder.calls == [["A\nOne.", "B\nTwo."]]  # the heading goes with the text
    assert state(admin_db, version_id) == ("ready", None, 1)
    assert current(admin_db) == [version_id]


def test_unchanged_chunks_are_not_embedded_again(admin_db: Engine, storage: LocalStorage) -> None:
    first = add_version(admin_db, storage, TWO_SECTIONS)
    run(storage, first, FakeEmbedder())
    second = add_version(admin_db, storage, b"## A\nOne.\n## B\nChanged.", title="it")
    embedder = FakeEmbedder()

    run(storage, second, embedder)

    assert embedder.calls == [["B\nChanged."]]
    assert stored(admin_db, second) == [(DIMENSIONS, "test-model")] * 2


def test_processing_the_same_version_again_sends_nothing(
    admin_db: Engine, storage: LocalStorage
) -> None:
    version_id = add_version(admin_db, storage, TWO_SECTIONS)
    run(storage, version_id, FakeEmbedder())
    with admin_db.begin() as connection:
        connection.execute(text("UPDATE document_versions SET status = 'queued', attempts = 0"))
    embedder = FakeEmbedder()

    run(storage, version_id, embedder)

    assert embedder.calls == []
    assert stored(admin_db, version_id) == [(DIMENSIONS, "test-model")] * 2


def test_identical_text_is_sent_once_within_a_file(admin_db: Engine, storage: LocalStorage) -> None:
    version_id = add_version(admin_db, storage, b"## A\nSame.\n## A\nSame.")
    embedder = FakeEmbedder()

    run(storage, version_id, embedder)

    assert embedder.calls == [["A\nSame."]]
    assert len(stored(admin_db, version_id)) == 2
    assert state(admin_db, version_id)[0] == "ready"


def test_another_tenants_embedding_is_never_reused(admin_db: Engine, storage: LocalStorage) -> None:
    run(storage, add_version(admin_db, storage, TWO_SECTIONS), FakeEmbedder())
    other = add_version(admin_db, storage, TWO_SECTIONS, OTHER_TENANT, "other tenant")
    embedder = FakeEmbedder()

    run(storage, other, embedder, OTHER_TENANT)

    assert embedder.calls == [["A\nOne.", "B\nTwo."]]


def test_a_different_model_embeds_again(admin_db: Engine, storage: LocalStorage) -> None:
    run(storage, add_version(admin_db, storage, TWO_SECTIONS), FakeEmbedder("old-model"))
    second = add_version(admin_db, storage, TWO_SECTIONS, title="it")
    embedder = FakeEmbedder("new-model")

    run(storage, second, embedder)

    assert len(embedder.calls) == 1
    assert stored(admin_db, second) == [(DIMENSIONS, "new-model")] * 2


def sections(count: int) -> bytes:
    return "".join(f"## S{n}\nText {n}.\n" for n in range(count)).encode()


def test_a_failure_midway_keeps_the_finished_batches(
    admin_db: Engine, storage: LocalStorage
) -> None:
    version_id = add_version(admin_db, storage, sections(MAX_BATCH + 1))
    failing = FakeEmbedder()
    failing.failure, failing.fail_from = EmbeddingUnavailable(WAITING), 2

    run(storage, version_id, failing)

    query = "SELECT count(embedding), count(*) FROM chunks"
    assert rows(admin_db, query) == [(MAX_BATCH, MAX_BATCH + 1)]
    assert state(admin_db, version_id) == ("queued", WAITING, 0)
    assert current(admin_db) == []

    working = FakeEmbedder()
    run(storage, version_id, working)

    assert working.calls == [[f"S{MAX_BATCH}\nText {MAX_BATCH}."]]
    assert state(admin_db, version_id) == ("ready", None, 1)


def test_an_unavailable_service_never_fails_a_file(admin_db: Engine, storage: LocalStorage) -> None:
    version_id = add_version(admin_db, storage, b"text")
    failing = FakeEmbedder()
    failing.failure, failing.fail_from = EmbeddingUnavailable(WAITING), 1

    for _ in range(MAX_ATTEMPTS + 2):
        run(storage, version_id, failing)  # does not ask for a retry

    assert state(admin_db, version_id) == ("queued", WAITING, 0)


def test_refused_text_counts_as_a_failed_attempt(admin_db: Engine, storage: LocalStorage) -> None:
    version_id = add_version(admin_db, storage, b"text")
    failing = FakeEmbedder()
    failing.failure, failing.fail_from = EmbeddingRejected("Refused"), 1

    for _ in range(MAX_ATTEMPTS - 1):
        with pytest.raises(ProcessingFailed):
            run(storage, version_id, failing)
    run(storage, version_id, failing)

    assert state(admin_db, version_id) == ("failed", "Refused", MAX_ATTEMPTS)


def test_an_attempt_taken_over_while_embedding_saves_no_vectors(
    admin_db: Engine, storage: LocalStorage
) -> None:
    class TakenOver(FakeEmbedder):
        def embed(self, texts: Any) -> list[list[float]]:
            with admin_db.begin() as connection:
                connection.execute(text("UPDATE document_versions SET attempts = attempts + 1"))
            return super().embed(texts)

    version_id = add_version(admin_db, storage, b"text")

    run(storage, version_id, TakenOver())

    assert rows(admin_db, "SELECT count(embedding) FROM chunks") == [(0,)]
    assert state(admin_db, version_id)[0] == "processing"
    assert current(admin_db) == []


def test_neither_the_key_nor_the_text_reaches_logs_or_errors(
    admin_db: Engine, storage: LocalStorage, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="app")
    caplog.set_level(logging.INFO)
    version_id = add_version(admin_db, storage, b"zebra payroll")
    with fake_openai() as server:
        server.status = 401
        embedder = OpenAIEmbedder(
            SecretStr("test-key-not-real"), model="m", base_url=server.url, retries=0
        )
        run(storage, version_id, embedder)

    seen = caplog.text + str(state(admin_db, version_id))
    assert "Waiting for OpenAI" in seen
    assert "zebra" not in seen and "test-key-not-real" not in seen


def test_no_new_jobs_are_added_while_jobs_still_wait(
    admin_db: Engine, storage: LocalStorage
) -> None:
    class Busy:
        def enqueue(self, tenant_id: UUID, version_id: UUID) -> None:
            raise AssertionError("queued a duplicate")

        def waiting(self) -> int:
            return 1

    add_version(admin_db, storage, b"text")

    assert requeue_pending(get_engine(), Busy(), queued_seconds=0, stale_seconds=600) == 0


def test_batches_are_limited_by_count_and_size() -> None:
    assert [len(b) for b in batches(["a"] * (MAX_BATCH + 1))] == [MAX_BATCH, 1]
    large = ["é" * 4000] * 40  # 8,000 bytes each
    split = list(batches(large))
    assert sum(len(b) for b in split) == 40
    assert all(sum(len(t.encode()) for t in b) <= 250_000 for b in split)


def test_what_is_sent_for_a_chunk_stays_under_the_input_limit() -> None:
    word = "漢" * 20  # 60 bytes
    section = Section("標" * 1000, [(None, " ".join([word] * 1000))])

    chunks = chunk([section])

    assert all(len(c.content.encode()) <= MAX_BYTES for c in chunks)
    assert all(len(f"{c.heading}\n{c.content}".encode()) <= 8000 for c in chunks)
    assert chunks[-1].content.endswith(word)
    assert sum(len(c.content) for c in chunks) >= 1000 * 20  # nothing is cut off


def test_the_migration_queues_files_without_vectors_again(
    config: Config, storage: LocalStorage
) -> None:
    command.upgrade(config, "0005")
    engine = create_engine(database_url())
    seed_documents(engine, UUID(TENANT), UUID(OTHER_TENANT))
    waiting = add_version(engine, storage, b"text")
    done = add_version(engine, storage, b"text", title="it")
    with engine.begin() as connection:
        connection.execute(text("UPDATE document_versions SET status = 'ready', attempts = 3"))
        for version_id, vector in ((waiting, None), (done, str([0.1] * DIMENSIONS))):
            connection.execute(
                text(
                    "INSERT INTO chunks (tenant_id, id, version_id, position, content, "
                    "content_hash, embedding, embedding_model) VALUES (:t, :id, :v, 0, 'c', "
                    "'h', CAST(:e AS vector), CASE WHEN :e IS NOT NULL THEN 'm' END)"
                ),
                {"t": TENANT, "id": uuid4(), "v": version_id, "e": vector},
            )

    command.upgrade(config, "head")

    try:
        assert state(engine, waiting)[::2] == ("queued", 0)
        assert state(engine, done)[::2] == ("ready", 3)
    finally:
        engine.dispose()


def test_running_out_of_time_while_embedding_never_fails_a_file(
    admin_db: Engine, storage: LocalStorage
) -> None:
    version_id = add_version(admin_db, storage, b"text")
    slow = FakeEmbedder()
    slow.failure, slow.fail_from = TimeLimitExceeded(), 1

    for _ in range(MAX_ATTEMPTS + 2):
        run(storage, version_id, slow)

    reason = "Waiting for OpenAI: it took too long"
    assert state(admin_db, version_id) == ("queued", reason, 0)


def test_widely_spaced_words_do_not_multiply_into_near_copies() -> None:
    words = [f"w{n}" for n in range(1000)]
    text_ = (" " * 200).join(words)

    chunks = chunk([Section(None, [(None, text_)])])

    assert sum(len(c.content) for c in chunks) <= 2.5 * len(text_)
    assert {word for c in chunks for word in c.content.split()} == set(words)
