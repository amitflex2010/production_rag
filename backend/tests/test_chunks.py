"""Story 2.3 through the worker's steps: what is stored, and what fails without retries."""

import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text

from app.repositories.database import database_url, get_engine
from app.repositories.embedder import EmbeddingUnavailable
from app.repositories.storage import LocalStorage
from app.services.processing import ProcessingFailed, process
from tests.files import pdf
from tests.openai_fake import FakeEmbedder
from tests.seed import seed_documents
from tests.tokens import OTHER_TENANT, TENANT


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
    content_type: str = "text/plain",
    status: str = "queued",
) -> UUID:
    version_id = uuid4()
    key = f"{TENANT}/{version_id}"
    storage.save(key, io.BytesIO(content))
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO document_versions (tenant_id, id, document_id, storage_key, "
                "status, content_type, size_bytes) SELECT :t, :v, id, :key, :status, :type, "
                ":size FROM documents WHERE tenant_id = :t AND title = 'hr'"
            ),
            {
                "t": TENANT,
                "v": version_id,
                "key": key,
                "status": status,
                "type": content_type,
                "size": len(content),
            },
        )
    return version_id


def rows(engine: Engine, query: str) -> list[Any]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(query))]


def run(storage: LocalStorage, version_id: UUID, tenant: str = TENANT) -> None:
    process(get_engine(), storage, FakeEmbedder(), UUID(tenant), version_id, stale_seconds=600)


def test_chunks_are_stored_with_heading_and_page(admin_db: Engine, storage: LocalStorage) -> None:
    data = pdf([("Leave", 14, False), ("You get 25 days.", 10, False)])
    version_id = add_version(admin_db, storage, data, "application/pdf")

    run(storage, version_id)

    query = "SELECT position, heading, page, content FROM chunks"
    assert rows(admin_db, query) == [(0, "Leave", 1, "You get 25 days.")]
    assert rows(admin_db, "SELECT status, error FROM document_versions") == [("ready", None)]
    assert rows(
        admin_db, "SELECT count(*) FROM documents WHERE current_version_id IS NOT NULL"
    ) == [(1,)]


def test_running_again_leaves_one_set_of_chunks(admin_db: Engine, storage: LocalStorage) -> None:
    version_id = add_version(admin_db, storage, b"## A\nOne.\n## B\nTwo.")
    run(storage, version_id)
    with admin_db.begin() as connection:
        connection.execute(text("UPDATE document_versions SET status = 'queued', attempts = 0"))

    run(storage, version_id)

    assert rows(admin_db, "SELECT count(*) FROM chunks") == [(2,)]


@pytest.mark.parametrize(
    ("content", "content_type", "reason"),
    [
        (b" \n ", "text/plain", "No text found (scanned PDFs are not supported)"),
        (b"%PDF-1.7\nrubbish", "application/pdf", "The file could not be read"),
    ],
)
def test_a_file_that_can_never_be_read_fails_at_once(
    admin_db: Engine, storage: LocalStorage, content: bytes, content_type: str, reason: str
) -> None:
    version_id = add_version(admin_db, storage, content, content_type)

    run(storage, version_id)  # does not ask for a retry

    query = "SELECT status, error, attempts FROM document_versions"
    assert rows(admin_db, query) == [("failed", reason, 1)]
    assert rows(admin_db, "SELECT count(*) FROM chunks") == [(0,)]


def test_a_job_naming_the_wrong_tenant_writes_no_chunks(
    admin_db: Engine, storage: LocalStorage
) -> None:
    version_id = add_version(admin_db, storage, b"text")

    run(storage, version_id, OTHER_TENANT)

    assert rows(admin_db, "SELECT count(*) FROM chunks") == [(0,)]


def test_an_attempt_that_was_taken_over_writes_nothing(
    admin_db: Engine, storage: LocalStorage
) -> None:
    class TakenOver(LocalStorage):
        def read(self, key: str) -> bytes:
            content = super().read(key)
            with admin_db.begin() as connection:
                connection.execute(text("UPDATE document_versions SET attempts = attempts + 1"))
            return content

    version_id = add_version(admin_db, storage, b"text")

    run(TakenOver(storage.root), version_id)

    assert rows(admin_db, "SELECT count(*) FROM chunks") == [(0,)]
    assert rows(admin_db, "SELECT status FROM document_versions") == [("processing",)]


def test_a_storage_error_is_still_retried(admin_db: Engine, storage: LocalStorage) -> None:
    version_id = add_version(admin_db, storage, b"text")
    storage.delete(f"{TENANT}/{version_id}")

    with pytest.raises(ProcessingFailed):
        run(storage, version_id)


def test_the_migration_queues_ready_files_again_and_can_be_undone(
    config: Config, storage: LocalStorage
) -> None:
    command.upgrade(config, "0004")
    engine = create_engine(database_url())
    seed_documents(engine, UUID(TENANT), UUID(OTHER_TENANT))
    version_id = add_version(engine, storage, b"text", status="ready")
    with engine.begin() as connection:
        connection.execute(text("UPDATE document_versions SET attempts = 3"))

    command.upgrade(config, "head")

    query = "SELECT status, attempts FROM document_versions"
    assert rows(engine, query) == [("queued", 0)]
    try:
        waiting = FakeEmbedder()
        waiting.failure, waiting.fail_from = EmbeddingUnavailable("waiting"), 1
        process(get_engine(), storage, waiting, UUID(TENANT), version_id, stale_seconds=600)
        assert rows(engine, "SELECT count(*) FROM chunks") == [(1,)]
        command.downgrade(config, "0004")  # removes the chunks that have no embedding
        assert rows(engine, "SELECT count(*) FROM chunks") == [(0,)]
    finally:
        engine.dispose()
        get_engine().dispose()
        get_engine.cache_clear()
