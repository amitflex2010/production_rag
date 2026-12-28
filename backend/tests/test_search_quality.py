"""Acceptance for stories 3.1 and 3.2: the expected source is in the top 20 for 90% of
answerable questions and in the top 5 for 85%. Real vectors,
recorded once by app.record_vectors, so no key is needed here."""

import io
from collections.abc import Iterator, Sequence
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine

from app.record_vectors import sample_texts
from app.repositories.database import database_url, get_engine
from app.repositories.setup import ensure_tenant
from app.repositories.storage import LocalStorage
from app.services.auth import Principal
from app.services.documents import DocumentService
from app.services.processing import process
from app.services.recorded_vectors import digest, load
from app.services.search import SearchService
from app.services.search_eval import Report, evaluate
from app.settings import EmbeddingSettings
from tests.samples import SAMPLES, documents
from tests.samples import load as load_sample

RECORDED = Path(__file__).resolve().parent / "fixtures" / "sample_vectors.bin"
HOW_TO = "Record the vectors again: make record-vectors (needs an OpenAI key in .env)."


class Recorded:
    def __init__(self) -> None:
        self.model, self.vectors = load(RECORDED)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.vectors[digest(t)] for t in texts]


class Jobs:
    def __init__(self) -> None:
        self.jobs: list[tuple[UUID, UUID]] = []

    def enqueue(self, tenant_id: UUID, version_id: UUID) -> None:
        self.jobs.append((tenant_id, version_id))

    def waiting(self) -> int:
        return 0


def test_the_recording_covers_the_current_samples() -> None:
    recorded = Recorded()

    missing = [t for t in sample_texts(SAMPLES) if digest(t) not in recorded.vectors]

    assert not missing, f"{len(missing)} texts have no vector. {HOW_TO}"
    assert recorded.model == EmbeddingSettings().model, f"Recorded with another model. {HOW_TO}"


@pytest.fixture(scope="module")
def report(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Report]:
    config = Config(str(SAMPLES.parent / "alembic.ini"))
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    setup = load_sample("tenants.json")
    ids = {tenant["folder"]: UUID(tenant["id"]) for tenant in setup["tenants"]}
    admin = create_engine(database_url())
    with admin.begin() as connection:
        for tenant in setup["tenants"]:
            ensure_tenant(connection, ids[tenant["folder"]], tenant["name"], tenant["departments"])
    admin.dispose()
    # The same way in as real uploads.
    storage = LocalStorage(tmp_path_factory.mktemp("files"))
    queue, embedder = Jobs(), Recorded()
    service = DocumentService(get_engine())
    for document in documents().values():
        content = (SAMPLES / document.path).read_bytes()
        uploader = Principal(
            subject="s", tenant_id=ids[document.tenant], departments=[], roles=["admin"]
        )
        service.upload(
            uploader,
            storage,
            queue,
            file_name=Path(document.path).name,
            content=io.BytesIO(content),
            size=len(content),
            title=document.title,
            codes=[document.department],
        )
    for job in queue.jobs:
        process(get_engine(), storage, embedder, *job, stale_seconds=600)
    search = SearchService(get_engine(), embedder)
    titles = {path: document.title for path, document in documents().items()}
    yield evaluate(load_sample("questions.json")["questions"], setup, titles, search.halves)
    get_engine().dispose()
    get_engine.cache_clear()
    command.downgrade(config, "base")


def test_the_expected_source_is_in_the_top_20_for_90_percent(report: Report) -> None:
    print(report.summary())  # shown with pytest -s

    assert report.answerable == 36
    assert report.hits["combined"][20] >= 33, report.summary()


def test_the_expected_source_is_in_the_top_5_for_85_percent(report: Report) -> None:
    assert report.hits["combined"][5] >= 31, report.summary()


def test_no_question_brings_back_what_its_asker_may_not_see(report: Report) -> None:
    assert report.checked_for_leaks == 9
    assert report.leaks == []
