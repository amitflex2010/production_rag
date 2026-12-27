"""Acceptance for story 2.2: upload returns at once; a failed job retries 3 times, then shows
the reason."""

import io
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO, Any
from uuid import UUID

import pytest
import redis
from alembic import command
from alembic.config import Config
from dramatiq.middleware import TimeLimitExceeded
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text

from app.api.auth import get_verifier
from app.api.documents import get_queue, get_storage
from app.main import app
from app.repositories.database import database_url, get_engine
from app.repositories.queue import DramatiqQueue
from app.repositories.storage import LocalStorage
from app.services.auth import TokenVerifier
from app.services.processing import MAX_ATTEMPTS, ProcessingFailed, process, requeue_pending
from tests.openai_fake import FakeEmbedder, FakeOpenAI, fake_openai
from tests.seed import World, seed_documents
from tests.tokens import AUDIENCE, ISSUER, OTHER_TENANT, TENANT, StaticKeys, token

QUEUE_URL = os.environ["QUEUE_URL"]
BACKEND = Path(__file__).resolve().parents[1]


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
    yield engine
    engine.dispose()
    get_engine().dispose()
    get_engine.cache_clear()


@pytest.fixture
def world(admin_db: Engine) -> World:
    return seed_documents(admin_db, UUID(TENANT), UUID(OTHER_TENANT))


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "files")


@pytest.fixture
def queue() -> RecordingQueue:
    return RecordingQueue()


@pytest.fixture
def client(storage: LocalStorage, queue: RecordingQueue) -> Iterator[TestClient]:
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_queue] = lambda: queue
    yield TestClient(app)
    app.dependency_overrides.clear()


def auth(tenant: str = TENANT) -> dict[str, str]:
    claims: dict[str, Any] = {"tenant_id": tenant, "departments": ["IT"], "roles": ["admin"]}
    return {"Authorization": f"Bearer {token(**claims)}"}


def upload(client: TestClient) -> Any:
    response = client.post("/admin/documents", files={"file": ("a.txt", b"text")}, headers=auth())
    assert response.status_code == 201, response.text
    return response.json()


def version(engine: Engine) -> Any:
    with engine.connect() as connection:
        query = text("SELECT * FROM document_versions")
        return connection.execute(query).mappings().one()


def change(engine: Engine, assignment: str) -> None:
    with engine.begin() as connection:
        connection.execute(text(f"UPDATE document_versions SET {assignment}"))


def listed(client: TestClient, document: str, tenant: str = TENANT) -> Any:
    response = client.get("/admin/documents", headers=auth(tenant))
    return next((d for d in response.json() if d["id"] == document), None)


def run(storage: LocalStorage, job: tuple[UUID, UUID]) -> None:
    process(get_engine(), storage, FakeEmbedder(), *job, stale_seconds=600)


def test_upload_queues_a_job_and_does_not_process(
    client: TestClient, world: World, admin_db: Engine, queue: RecordingQueue
) -> None:
    body = upload(client)

    row = version(admin_db)
    assert (body["status"], row["status"], row["attempts"]) == ("queued", "queued", 0)
    assert queue.jobs == [(UUID(TENANT), row["id"])]


def test_upload_still_succeeds_quickly_when_redis_is_down(
    client: TestClient, world: World, admin_db: Engine
) -> None:
    app.dependency_overrides[get_queue] = lambda: DramatiqQueue("redis://127.0.0.1:1/0")
    started = time.monotonic()

    upload(client)

    assert time.monotonic() - started < 10
    assert version(admin_db)["status"] == "queued"


def test_a_processed_file_is_ready_and_current(
    client: TestClient,
    world: World,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
) -> None:
    document = upload(client)["id"]

    run(storage, queue.jobs[0])

    assert (version(admin_db)["status"], version(admin_db)["error"]) == ("ready", None)
    shown = listed(client, document)
    assert (shown["status"], shown["error"]) == ("ready", None)
    with admin_db.connect() as connection:
        current = connection.execute(
            text("SELECT current_version_id FROM documents WHERE id = :id"), {"id": document}
        ).scalar_one()
    assert current == version(admin_db)["id"]


def test_a_job_that_keeps_failing_ends_failed_with_a_safe_reason(
    client: TestClient,
    world: World,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
) -> None:
    document = upload(client)["id"]
    storage.delete(version(admin_db)["storage_key"])

    for _ in range(MAX_ATTEMPTS - 1):
        with pytest.raises(ProcessingFailed):
            run(storage, queue.jobs[0])
        assert version(admin_db)["status"] == "queued"
    run(storage, queue.jobs[0])  # the last attempt asks for no retry

    assert MAX_ATTEMPTS == 4
    assert listed(client, document)["status"] == "failed"
    assert listed(client, document)["error"] == "The stored file is missing"
    assert listed(client, document, OTHER_TENANT) is None


def test_an_unexpected_error_is_not_shown_to_anyone(
    client: TestClient,
    world: World,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
) -> None:
    class Broken(LocalStorage):
        def size(self, key: str) -> int:
            raise OSError("secret detail /data/documents")

    upload(client)
    change(admin_db, f"attempts = {MAX_ATTEMPTS - 1}")

    process(get_engine(), Broken(Path("unused")), FakeEmbedder(), *queue.jobs[0], stale_seconds=600)

    assert version(admin_db)["error"] == "Processing failed"


def test_a_timeout_counts_as_a_failed_attempt(
    client: TestClient,
    world: World,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
) -> None:
    class Slow(LocalStorage):
        def size(self, key: str) -> int:
            raise TimeLimitExceeded

    upload(client)
    slow = Slow(Path("unused"))

    for _ in range(MAX_ATTEMPTS - 1):
        with pytest.raises(ProcessingFailed):
            process(get_engine(), slow, FakeEmbedder(), *queue.jobs[0], stale_seconds=600)
        row = version(admin_db)
        assert (row["status"], row["error"]) == ("queued", "Processing took too long")
    process(get_engine(), slow, FakeEmbedder(), *queue.jobs[0], stale_seconds=600)

    assert version(admin_db)["status"] == "failed"


def test_a_damaged_file_is_not_marked_ready(
    client: TestClient,
    world: World,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
) -> None:
    upload(client)
    storage.save(version(admin_db)["storage_key"], io.BytesIO(b"other length"))

    with pytest.raises(ProcessingFailed):
        run(storage, queue.jobs[0])

    assert version(admin_db)["error"] == "The stored file is damaged"


def test_a_later_success_clears_the_error(
    client: TestClient,
    world: World,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
) -> None:
    upload(client)
    key = version(admin_db)["storage_key"]
    storage.delete(key)
    with pytest.raises(ProcessingFailed):
        run(storage, queue.jobs[0])

    content: IO[bytes] = io.BytesIO(b"text")
    storage.save(key, content)
    run(storage, queue.jobs[0])

    assert (version(admin_db)["status"], version(admin_db)["error"]) == ("ready", None)


def test_running_a_finished_job_again_changes_nothing(
    client: TestClient,
    world: World,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
) -> None:
    upload(client)
    run(storage, queue.jobs[0])
    before = dict(version(admin_db))

    run(storage, queue.jobs[0])

    assert dict(version(admin_db)) == before


def test_a_job_already_running_elsewhere_is_left_alone(
    client: TestClient,
    world: World,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
) -> None:
    upload(client)
    change(admin_db, "status = 'processing', attempts = 1, updated_at = now()")

    run(storage, queue.jobs[0])

    assert (version(admin_db)["status"], version(admin_db)["attempts"]) == ("processing", 1)


def test_a_job_that_keeps_killing_the_worker_ends_failed(
    client: TestClient,
    world: World,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
) -> None:
    upload(client)
    change(
        admin_db,
        f"status = 'processing', attempts = {MAX_ATTEMPTS}, updated_at = now() - interval '1 hour'",
    )

    run(storage, queue.jobs[0])

    row = version(admin_db)
    assert (row["status"], row["error"]) == ("failed", "Processing stopped unexpectedly")


def test_a_job_naming_the_wrong_tenant_changes_nothing(
    client: TestClient,
    world: World,
    admin_db: Engine,
    storage: LocalStorage,
    queue: RecordingQueue,
) -> None:
    upload(client)
    _, version_id = queue.jobs[0]

    run(storage, (UUID(OTHER_TENANT), version_id))

    assert (version(admin_db)["status"], version(admin_db)["attempts"]) == ("queued", 0)


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("status = 'queued', updated_at = now() - interval '2 minutes'", 1),
        ("status = 'queued', updated_at = now()", 0),
        ("status = 'processing', updated_at = now() - interval '11 minutes'", 1),
        ("status = 'processing', updated_at = now() - interval '2 minutes'", 0),
        ("status = 'ready', updated_at = now() - interval '1 day'", 0),
        ("status = 'failed', updated_at = now() - interval '1 day'", 0),
    ],
)
def test_only_waiting_or_stalled_versions_are_queued_again(
    client: TestClient, world: World, admin_db: Engine, state: str, expected: int
) -> None:
    upload(client)
    change(admin_db, state)
    again = RecordingQueue()

    found = requeue_pending(get_engine(), again, queued_seconds=60, stale_seconds=600)

    assert (found, len(again.jobs)) == (expected, expected)


def test_the_cross_tenant_lookup_returns_ids_only(admin_db: Engine) -> None:
    with get_engine().connect() as connection:
        result = connection.execute(
            text("SELECT * FROM pending_versions(interval '0', interval '0')")
        )
        assert list(result.keys()) == ["tenant_id", "version_id"]


def test_only_the_application_role_may_call_the_lookup(admin_db: Engine) -> None:
    query = text(
        "SELECT coalesce(r.rolname, 'PUBLIC') FROM pg_proc p "
        "CROSS JOIN LATERAL aclexplode(p.proacl) a LEFT JOIN pg_roles r ON r.oid = a.grantee "
        "WHERE p.proname = 'pending_versions'"
    )
    with admin_db.connect() as connection:
        allowed = set(connection.execute(query).scalars())

    assert allowed == {"helpdesk_admin", "app_rw"}


def wait_for(condition: Callable[[], bool], process_: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + 30
    while not condition():
        assert process_.poll() is None, "the worker stopped"
        assert time.monotonic() < deadline, "the worker did not finish in time"
        time.sleep(0.2)


@pytest.fixture
def openai_server() -> Iterator[FakeOpenAI]:
    with fake_openai() as server:
        yield server


@pytest.fixture
def start_worker(
    tmp_path: Path, openai_server: FakeOpenAI
) -> Iterator[Callable[[], subprocess.Popen[bytes]]]:
    redis.Redis.from_url(QUEUE_URL).flushall()
    started: list[subprocess.Popen[bytes]] = []

    def start() -> subprocess.Popen[bytes]:
        environment = os.environ | {
            "STORAGE_PATH": str(tmp_path / "files"),
            "EMBEDDING_API_KEY": "test-key-not-real",
            "EMBEDDING_BASE_URL": openai_server.url,
            "WORKER_RETRY_MIN_MS": "50",
            "WORKER_RETRY_MAX_MS": "200",
            "WORKER_QUEUED_SECONDS": "3",
            "WORKER_SWEEP_SECONDS": "1",
        }
        command_line = ["dramatiq", "app.worker", "--processes", "1", "--threads", "2"]
        started.append(subprocess.Popen(command_line, cwd=BACKEND, env=environment))
        return started[-1]

    yield start
    for running in started:
        running.terminate()
        running.wait(timeout=20)


def test_a_real_worker_processes_an_upload(
    client: TestClient,
    world: World,
    admin_db: Engine,
    start_worker: Callable[[], subprocess.Popen[bytes]],
) -> None:
    app.dependency_overrides[get_queue] = lambda: DramatiqQueue(QUEUE_URL)
    worker = start_worker()

    upload(client)

    wait_for(lambda: version(admin_db)["status"] == "ready", worker)


def test_a_real_worker_tries_four_times_and_then_stops(
    client: TestClient,
    world: World,
    admin_db: Engine,
    storage: LocalStorage,
    start_worker: Callable[[], subprocess.Popen[bytes]],
) -> None:
    app.dependency_overrides[get_queue] = lambda: DramatiqQueue(QUEUE_URL)
    redis.Redis.from_url(QUEUE_URL).flushall()
    upload(client)
    storage.delete(version(admin_db)["storage_key"])
    worker = start_worker()

    wait_for(lambda: version(admin_db)["status"] == "failed", worker)
    time.sleep(2)

    assert version(admin_db)["attempts"] == MAX_ATTEMPTS


def test_a_real_worker_finds_a_file_that_has_no_job(
    client: TestClient,
    world: World,
    admin_db: Engine,
    start_worker: Callable[[], subprocess.Popen[bytes]],
) -> None:
    upload(client)  # the recording queue: nothing reaches Redis
    worker = start_worker()

    wait_for(lambda: version(admin_db)["status"] == "ready", worker)


def test_a_real_worker_waits_for_openai_and_then_finishes(
    client: TestClient,
    world: World,
    admin_db: Engine,
    openai_server: FakeOpenAI,
    start_worker: Callable[[], subprocess.Popen[bytes]],
) -> None:
    openai_server.status = 401
    upload(client)
    worker = start_worker()
    wait_for(lambda: version(admin_db)["error"] is not None, worker)
    assert version(admin_db)["status"] in ("queued", "processing")

    openai_server.status = 200

    wait_for(lambda: version(admin_db)["status"] == "ready", worker)


def test_the_queue_knows_how_many_jobs_still_wait() -> None:
    redis.Redis.from_url(QUEUE_URL).flushall()
    queue = DramatiqQueue(QUEUE_URL)
    assert queue.waiting() == 0

    queue.enqueue(UUID(TENANT), UUID(OTHER_TENANT))

    assert queue.waiting() == 1
    redis.Redis.from_url(QUEUE_URL).flushall()
