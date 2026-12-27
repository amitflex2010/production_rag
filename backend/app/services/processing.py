"""Processes uploaded versions. Safe to run more than once for the same version.

The stored file is checked, parsed and cut into chunks. Embeddings (2.4) follow in _run_steps.
"""

import logging
from datetime import timedelta
from uuid import UUID

from dramatiq.middleware import TimeLimitExceeded
from sqlalchemy import Engine

from app.repositories import versions as repository
from app.repositories.queue import JobQueue
from app.repositories.storage import FileStorage
from app.repositories.tenant import tenant_transaction
from app.services.chunking import Chunk, chunk
from app.services.parsing import Unreadable
from app.services.sandbox import ParsingFailed, read_sections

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


def process(
    engine: Engine, storage: FileStorage, tenant_id: UUID, version_id: UUID, *, stale_seconds: int
) -> None:
    """tenant_id comes from the job; row-level security then limits every statement to it."""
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
            reason = str(error) if isinstance(error, ProcessingFailed) else "Processing failed"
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

    # One transaction: ready and its chunks appear together, and only for the current attempt.
    with tenant_transaction(engine, tenant_id) as connection:
        if repository.finish(connection, version_id, attempt, "ready", None):
            repository.replace_chunks(connection, tenant_id, version_id, chunks)


def requeue_pending(
    engine: Engine, queue: JobQueue, *, queued_seconds: int, stale_seconds: int
) -> int:
    """Queues waiting and stalled versions again: PostgreSQL, not Redis, holds the truth."""
    with engine.begin() as connection:
        jobs = repository.pending(
            connection, timedelta(seconds=queued_seconds), timedelta(seconds=stale_seconds)
        )
    for tenant_id, version_id in jobs:
        queue.enqueue(tenant_id, version_id)
    return len(jobs)
