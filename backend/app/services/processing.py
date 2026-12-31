"""Processes uploaded versions. Safe to run more than once for the same version.

The stored file is checked, parsed and cut into chunks, and each chunk is embedded. A problem
with the embedding service leaves the file waiting; it never fails it. A version of a deleted
document, or one that has been replaced, is removed instead of processed.
"""

import logging
from datetime import timedelta
from uuid import UUID

from dramatiq.middleware import TimeLimitExceeded
from sqlalchemy import Engine

from app.repositories import versions as repository
from app.repositories.embedder import Embedder, EmbeddingRejected, EmbeddingUnavailable
from app.repositories.queue import JobQueue
from app.repositories.storage import FileStorage
from app.repositories.tenant import tenant_transaction
from app.services.chunking import Chunk, chunk
from app.services.embeddings import batches, embedding_text
from app.services.parsing import Unreadable
from app.services.sandbox import ParsingFailed, read_sections
from app.services.usage import metered

# The first attempt and 3 retries.
MAX_ATTEMPTS = 4

logger = logging.getLogger(__name__)

# Files that another attempt cannot fix.
UNREADABLE_REASONS = {
    "no_text": "No text found (scanned PDFs are not supported)",
    "encrypted": "The file is password-protected",
    "unreadable": "The file could not be read",
    "too_large": "The file is too large or complex to read",
}


class ProcessingFailed(Exception):
    """Ask for a retry. The message is one of our own, safe to show and to log."""


def _run_steps(
    storage: FileStorage, tenant_id: UUID, key: str, size: int | None, content_type: str
) -> list[Chunk]:
    if not key.startswith(f"{tenant_id}/"):
        raise ProcessingFailed("The stored file is missing")
    try:
        found = storage.size(key)
    except FileNotFoundError:
        raise ProcessingFailed("The stored file is missing") from None
    if size is not None and found != size:
        raise ProcessingFailed("The stored file is damaged")
    try:
        return chunk(read_sections(content_type, storage.read(key)))
    except ParsingFailed as error:
        raise ProcessingFailed(str(error)) from None


def _embed(
    engine: Engine, embedder: Embedder, tenant_id: UUID, version_id: UUID, attempt: int
) -> bool:
    """Saves each batch as it arrives, so a retry continues where this stopped.

    Returns False if a later attempt has taken over.
    """
    with tenant_transaction(engine, tenant_id) as connection:
        rows = repository.unembedded(connection, version_id)
    hashes = iter([row["content_hash"] for row in rows])
    for batch in batches([embedding_text(row["heading"], row["content"]) for row in rows]):
        try:
            with metered(engine, tenant_id):
                vectors = embedder.embed(batch)
        except TimeLimitExceeded:
            # A slow service is not the file's fault, and the finished batches are saved.
            raise EmbeddingUnavailable("Waiting for OpenAI: it took too long") from None
        with tenant_transaction(engine, tenant_id) as connection:
            if not repository.renew(connection, version_id, attempt):
                return False
            repository.set_embeddings(
                connection, version_id, embedder.model, [(next(hashes), v) for v in vectors]
            )
    return True


def _remove(
    engine: Engine, storage: FileStorage, tenant_id: UUID, version_id: UUID, key: str
) -> None:
    """The file first: if it cannot be deleted, the row stays and the sweep tries again."""
    try:
        if key.startswith(f"{tenant_id}/"):
            storage.delete(key)
    except OSError as error:
        logger.warning("Version %s not removed (%s)", version_id, type(error).__name__)
        return
    with tenant_transaction(engine, tenant_id) as connection:
        repository.delete_version(connection, version_id)
    logger.info("Removed version %s", version_id)


def process(
    engine: Engine,
    storage: FileStorage,
    embedder: Embedder,
    tenant_id: UUID,
    version_id: UUID,
    *,
    stale_seconds: int,
) -> None:
    """tenant_id comes from the job; row-level security then limits every statement to it."""
    with tenant_transaction(engine, tenant_id) as connection:
        unwanted = repository.removable_file(connection, version_id)
    if unwanted is not None:
        _remove(engine, storage, tenant_id, version_id, unwanted)
        return

    with tenant_transaction(engine, tenant_id) as connection:
        version = repository.lock(connection, version_id, timedelta(seconds=stale_seconds))
        if version is None:
            return
        if version["attempts"] >= MAX_ATTEMPTS:
            # Every attempt started and none reported back: the file stops the worker.
            repository.give_up(connection, version_id, "Processing stopped unexpectedly")
            return
        repository.start(connection, version_id)
    attempt = version["attempts"] + 1

    try:
        chunks = _run_steps(
            storage,
            tenant_id,
            version["storage_key"],
            version["size_bytes"],
            version["content_type"],
        )
        with tenant_transaction(engine, tenant_id) as connection:
            if not repository.renew(connection, version_id, attempt):
                return
            repository.replace_chunks(connection, tenant_id, version_id, chunks, embedder.model)
        if not _embed(engine, embedder, tenant_id, version_id, attempt):
            return
    except EmbeddingUnavailable as error:
        with tenant_transaction(engine, tenant_id) as connection:
            repository.postpone(connection, version_id, attempt, str(error))
        logger.warning("Version %s: %s", version_id, error)
        return
    except Unreadable as error:
        with tenant_transaction(engine, tenant_id) as connection:
            reason = UNREADABLE_REASONS.get(error.code, "The file could not be read")
            repository.finish(connection, version_id, attempt, "failed", reason)
        logger.warning("Version %s cannot be read (%s)", version_id, error.code)
        return
    # The time limit is raised as a BaseException, so it has to be named.
    except (Exception, TimeLimitExceeded) as error:
        # Only our own messages are stored; anything else could carry paths or content.
        if isinstance(error, TimeLimitExceeded):
            reason = "Processing took too long"
        else:
            ours = isinstance(error, ProcessingFailed | EmbeddingRejected)
            reason = str(error) if ours else "Processing failed"
        last = attempt >= MAX_ATTEMPTS
        with tenant_transaction(engine, tenant_id) as connection:
            status = "failed" if last else "queued"
            repository.finish(connection, version_id, attempt, status, reason)
        logger.warning(
            "Version %s: attempt %d failed (%s)", version_id, attempt, type(error).__name__
        )
        if not last:
            raise ProcessingFailed(reason) from None
        return

    # One transaction: ready and current appear together, and only for the current attempt.
    with tenant_transaction(engine, tenant_id) as connection:
        repository.lock_document(connection, version_id)
        if repository.finish(connection, version_id, attempt, "ready", None):
            repository.make_current(connection, version_id)


def requeue_pending(
    engine: Engine, queue: JobQueue, *, queued_seconds: int, stale_seconds: int
) -> int:
    """Queues waiting, stalled and removable versions: PostgreSQL, not Redis, holds the truth.

    Nothing is added while jobs still wait, so that each version is not queued over and over.
    """
    if queue.waiting():
        return 0
    with engine.begin() as connection:
        jobs = repository.pending(
            connection, timedelta(seconds=queued_seconds), timedelta(seconds=stale_seconds)
        )
    for tenant_id, version_id in jobs:
        queue.enqueue(tenant_id, version_id)
    return len(jobs)
