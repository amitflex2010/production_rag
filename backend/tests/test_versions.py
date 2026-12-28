"""Acceptance for story 2.5: a new version replaces the old in one step; deleted documents are
never returned."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text

from app.api.auth import get_verifier
from app.api.documents import get_queue, get_storage
from app.main import app
from app.repositories import versions as repository
from app.repositories.database import database_url, get_engine
from app.repositories.embedder import EmbeddingUnavailable
from app.repositories.storage import LocalStorage
from app.services.auth import TokenVerifier
from app.services.processing import ProcessingFailed, process, requeue_pending
from tests.openai_fake import FakeEmbedder
from tests.seed import seed_documents
from tests.tokens import AUDIENCE, ISSUER, OTHER_TENANT, TENANT, StaticKeys, token

FIRST = b"## A\nOne.\n## B\nTwo."
SECOND = b"## A\nOne.\n## B\nChanged."


class RecordingQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[UUID, UUID]] = []

    def enqueue(self, tenant_id: UUID, version_id: UUID) -> None:
        self.jobs.append((tenant_id, version_id))

    def waiting(self) -> int:
        return 0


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
    return LocalStorage(tmp_path / "files")


@pytest.fixture
def queue() -> RecordingQueue:
    return RecordingQueue()


@pytest.fixture
def client(admin_db: Engine, storage: LocalStorage, queue: RecordingQueue) -> Iterator[TestClient]:
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_queue] = lambda: queue
    yield TestClient(app)
    app.dependency_overrides.clear()


def auth(tenant: str = TENANT, roles: tuple[str, ...] = ("admin",)) -> dict[str, str]:
    claims: dict[str, Any] = {"tenant_id": tenant, "departments": ["IT"], "roles": list(roles)}
    return {"Authorization": f"Bearer {token(**claims)}"}


def upload(client: TestClient, content: bytes = FIRST) -> str:
    response = client.post(
        "/admin/documents",
        files={"file": ("a.txt", content)},
        data={"departments": "IT"},
        headers=auth(),
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def new_version(
    client: TestClient,
    document: str,
    content: bytes = SECOND,
    headers: dict[str, str] | None = None,
    data: dict[str, str] | None = None,
) -> Any:
    return client.post(
        f"/admin/documents/{document}/versions",
        files={"file": ("b.txt", content)},
        data=data,
        headers=headers or auth(),
    )


def run(
    storage: LocalStorage, job: tuple[UUID, UUID], embedder: FakeEmbedder | None = None
) -> None:
    process(get_engine(), storage, embedder or FakeEmbedder(), *job, stale_seconds=600)


def ready_document(client: TestClient, storage: LocalStorage, queue: RecordingQueue) -> str:
    document = upload(client)
    run(storage, queue.jobs[-1])
    return document


def rows(engine: Engine, query: str, **parameters: Any) -> list[Any]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(query), parameters)]


def current(engine: Engine, document: str) -> Any:
    query = "SELECT current_version_id FROM documents WHERE id = :id"
    return rows(engine, query, id=document)[0][0]


def versions(engine: Engine) -> list[UUID]:
    return [r[0] for r in rows(engine, "SELECT id FROM document_versions ORDER BY created_at")]


def files(storage: LocalStorage) -> int:
    return sum(path.is_file() for path in storage.root.rglob("*"))


def listed(client: TestClient, document: str) -> Any:
    response = client.get("/admin/documents", headers=auth())
    return next((d for d in response.json() if d["id"] == document), None)


def sweep(storage: LocalStorage, embedder: FakeEmbedder | None = None) -> None:
    again = RecordingQueue()
    requeue_pending(get_engine(), again, queued_seconds=60, stale_seconds=600)
    for job in again.jobs:
        run(storage, job, embedder)


def test_the_old_version_stays_in_use_until_the_new_one_is_ready(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    document = ready_document(client, storage, queue)
    first = current(admin_db, document)

    response = new_version(client, document)

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["status"], body["in_use"], body["departments"]) == ("queued", True, ["IT"])
    assert current(admin_db, document) == first
    embedder = FakeEmbedder()
    run(storage, queue.jobs[-1], embedder)
    assert current(admin_db, document) == queue.jobs[-1][1]
    assert embedder.calls == [["B\nChanged."]]  # only what changed
    assert listed(client, document)["title"] == "a"


def test_a_new_version_that_fails_or_waits_leaves_the_old_one(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    document = ready_document(client, storage, queue)
    first = current(admin_db, document)
    new_version(client, document)
    waiting = FakeEmbedder()
    waiting.failure, waiting.fail_from = EmbeddingUnavailable("waiting"), 1

    run(storage, queue.jobs[-1], waiting)
    assert current(admin_db, document) == first

    new_version(client, document, b" ")
    run(storage, queue.jobs[-1])

    shown = listed(client, document)
    assert (shown["status"], shown["in_use"]) == ("failed", True)
    assert current(admin_db, document) == first


def test_an_error_during_the_switch_changes_nothing(
    client: TestClient,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = ready_document(client, storage, queue)
    first = current(admin_db, document)
    new_version(client, document)

    def broken(*_: object) -> None:
        raise RuntimeError("database gone")

    monkeypatch.setattr(repository, "make_current", broken)
    with pytest.raises(RuntimeError):
        run(storage, queue.jobs[-1])

    assert current(admin_db, document) == first
    query = "SELECT status FROM document_versions WHERE id = :id"
    assert rows(admin_db, query, id=queue.jobs[-1][1]) == [("processing",)]


def test_an_older_version_finishing_late_does_not_replace_a_newer_one(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    document = upload(client)
    older = queue.jobs[-1]
    new_version(client, document)
    newer = queue.jobs[-1]

    class NewerFinishesFirst(FakeEmbedder):
        def embed(self, texts: Any) -> list[list[float]]:
            run(storage, newer)
            return super().embed(texts)

    run(storage, older, NewerFinishesFirst())

    assert current(admin_db, document) == newer[1]


def test_a_replaced_version_is_removed_and_a_waiting_older_one_is_never_sent(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    document = upload(client)
    older = queue.jobs[-1]
    new_version(client, document)
    run(storage, queue.jobs[-1])
    embedder = FakeEmbedder()

    run(storage, older, embedder)

    assert embedder.calls == []
    assert versions(admin_db) == [queue.jobs[-1][1]]
    assert files(storage) == 1
    query = "SELECT count(*) FROM chunks WHERE version_id = :id"
    assert rows(admin_db, query, id=older[1]) == [(0,)]


def test_the_sweep_removes_a_replaced_version(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    document = ready_document(client, storage, queue)
    new_version(client, document)
    run(storage, queue.jobs[-1])
    assert len(versions(admin_db)) == 2

    sweep(storage)

    assert versions(admin_db) == [current(admin_db, document)]
    assert files(storage) == 1


def test_a_newer_version_that_has_not_finished_is_not_removed(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    document = ready_document(client, storage, queue)
    new_version(client, document, b" ")
    run(storage, queue.jobs[-1])  # fails

    sweep(storage)

    assert len(versions(admin_db)) == 2
    assert files(storage) == 2


def test_a_deleted_document_is_gone_at_once(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    document = ready_document(client, storage, queue)

    assert client.delete(f"/admin/documents/{document}", headers=auth()).status_code == 204

    assert listed(client, document) is None
    reader = auth(roles=())
    assert document not in [d["id"] for d in client.get("/documents", headers=reader).json()]
    assert client.get(f"/documents/{document}", headers=reader).status_code == 404
    assert current(admin_db, document) is None
    path = f"/admin/documents/{document}"
    departments = client.put(f"{path}/departments", json={"departments": ["HR"]}, headers=auth())
    assert departments.status_code == 404
    assert new_version(client, document).status_code == 404
    assert client.delete(path, headers=auth()).status_code == 404
    assert files(storage) == 1  # the refused upload left nothing behind


def test_the_sweep_removes_a_deleted_documents_files_and_text(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    kept = ready_document(client, storage, queue)
    document = ready_document(client, storage, queue)
    client.delete(f"/admin/documents/{document}", headers=auth())

    sweep(storage)

    assert versions(admin_db) == [current(admin_db, kept)]
    assert files(storage) == 1
    assert rows(admin_db, "SELECT count(*) FROM chunks") == [(2,)]
    query = "SELECT title FROM documents WHERE id = :id AND deleted_at IS NOT NULL"
    assert rows(admin_db, query, id=document) == [("a",)]  # id and title remain
    query = "SELECT count(*) FROM document_departments WHERE document_id = :id"
    assert rows(admin_db, query, id=document) == [(0,)]


def test_a_file_that_cannot_be_removed_is_tried_again(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    class Stuck(LocalStorage):
        def delete(self, key: str) -> None:
            raise OSError("busy")

    document = ready_document(client, storage, queue)
    client.delete(f"/admin/documents/{document}", headers=auth())

    run(Stuck(storage.root), queue.jobs[-1])
    assert len(versions(admin_db)) == 1

    sweep(storage)

    assert versions(admin_db) == []
    assert files(storage) == 0


def test_a_document_deleted_while_embedding_sends_no_further_batch(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    content = "".join(f"## S{n}\nText {n}.\n" for n in range(70)).encode()
    document = upload(client, content)

    class DeletedMeanwhile(FakeEmbedder):
        def embed(self, texts: Any) -> list[list[float]]:
            client.delete(f"/admin/documents/{document}", headers=auth())
            return super().embed(texts)

    embedder = DeletedMeanwhile()
    run(storage, queue.jobs[-1], embedder)

    assert len(embedder.calls) == 1
    assert current(admin_db, document) is None


@pytest.mark.parametrize(
    ("claims", "expected"),
    [({"tenant": OTHER_TENANT}, 404), ({"roles": ()}, 403), (None, 401)],
)
def test_only_the_tenants_own_admin_may_replace_or_delete(
    client: TestClient,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
    claims: dict[str, Any] | None,
    expected: int,
) -> None:
    document = ready_document(client, storage, queue)
    headers = {} if claims is None else auth(**claims)

    replaced = client.post(
        f"/admin/documents/{document}/versions",
        files={"file": ("b.txt", SECOND)},
        headers=headers,
    )
    deleted = client.delete(f"/admin/documents/{document}", headers=headers)

    assert (replaced.status_code, deleted.status_code) == (expected, expected)
    assert listed(client, document)["in_use"] is True
    assert (len(versions(admin_db)), files(storage)) == (1, 1)


def test_a_new_version_takes_a_file_only(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    document = upload(client)

    assert new_version(client, document, data={"title": "x"}).status_code == 422
    assert new_version(client, document, data={"departments": "HR"}).status_code == 422
    assert new_version(client, document, b"").status_code == 422
    assert (len(versions(admin_db)), files(storage)) == (1, 1)


def test_a_missing_file_for_a_new_version_is_retried(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    document = ready_document(client, storage, queue)
    first = current(admin_db, document)
    new_version(client, document)
    key = f"{TENANT}/{document}/{queue.jobs[-1][1]}"
    storage.delete(key)

    with pytest.raises(ProcessingFailed):
        run(storage, queue.jobs[-1])

    assert current(admin_db, document) == first


def test_a_newer_version_finishing_just_before_the_switch_is_kept(
    client: TestClient,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = upload(client)
    older = queue.jobs[-1]
    new_version(client, document)
    newer = queue.jobs[-1]
    lock_document = repository.lock_document

    def newer_first(connection: Any, version_id: UUID) -> None:
        monkeypatch.setattr(repository, "lock_document", lock_document)
        run(storage, newer)
        lock_document(connection, version_id)

    monkeypatch.setattr(repository, "lock_document", newer_first)
    run(storage, older)

    assert current(admin_db, document) == newer[1]


def test_a_job_naming_the_wrong_tenant_removes_nothing(
    client: TestClient, admin_db: Engine, storage: LocalStorage, queue: RecordingQueue
) -> None:
    document = ready_document(client, storage, queue)
    client.delete(f"/admin/documents/{document}", headers=auth())
    _, version_id = queue.jobs[-1]

    run(storage, (UUID(OTHER_TENANT), version_id))

    assert (versions(admin_db), files(storage)) == ([version_id], 1)
