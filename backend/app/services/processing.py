"""Processes uploaded versions. Safe to run more than once for the same version.

Story 2.2 only checks the stored file; parsing (2.3) and embeddings (2.4) go in _run_steps.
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

# The first attempt and 3 retries.
MAX_ATTEMPTS = 4

logger = logging.getLogger(__name__)


class ProcessingFailed(Exception):
    """Ask for a retry. The message is one of our own, safe to show and to log."""


def _run_steps(storage: FileStorage, tenant_id: UUID, key: str, size: int | None) -> None:
    if not key.startswith(f"{tenant_id}/"):
        raise ProcessingFailed("The stored file is missing")
    try:
        found = storage.size(key)
    except FileNotFoundError:
        raise ProcessingFailed("The stored file is missing") from None
    if size is not None and found != size:
        raise ProcessingFailed("The stored file is damaged")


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
        _run_steps(storage, tenant_id, version["storage_key"], version["size_bytes"])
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

    with tenant_transaction(engine, tenant_id) as connection:
        repository.finish(connection, version_id, attempt, "ready", None)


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
