"""The background worker. Run with: dramatiq app.worker

Connects as app_rw, like the API. Each job's tenant limits what it can see.
"""

import logging
import threading
import time
from typing import Any
from uuid import UUID

import dramatiq

from app.repositories.database import get_engine
from app.repositories.embedder import OpenAIEmbedder
from app.repositories.queue import ACTOR_NAME, QUEUE_NAME, DramatiqQueue, make_broker
from app.repositories.storage import LocalStorage
from app.services.processing import MAX_ATTEMPTS, process, requeue_pending
from app.settings import EmbeddingSettings, QueueSettings, StorageSettings, WorkerSettings

logger = logging.getLogger(__name__)
settings = WorkerSettings()
queue_url = QueueSettings().url
storage = LocalStorage(StorageSettings().path)
embedding = EmbeddingSettings()
embedder = OpenAIEmbedder(
    embedding.api_key,
    model=embedding.model,
    base_url=str(embedding.base_url),
    timeout_seconds=embedding.timeout_seconds,
    retries=embedding.retries,
)


def _sweep() -> None:
    queue = DramatiqQueue(queue_url)
    while True:
        try:
            found = requeue_pending(
                get_engine(),
                queue,
                queued_seconds=settings.queued_seconds,
                stale_seconds=settings.stale_seconds,
            )
            if found:
                logger.info("Queued %d waiting versions again", found)
        except Exception as error:  # keep sweeping; the database or Redis may be restarting
            logger.warning("Looking for waiting versions failed (%s)", type(error).__name__)
        time.sleep(settings.sweep_seconds)


class Sweeper(dramatiq.Middleware):
    def after_worker_boot(self, broker: dramatiq.Broker, worker: Any) -> None:
        threading.Thread(target=_sweep, daemon=True).start()


broker = make_broker(queue_url)
broker.add_middleware(Sweeper())
dramatiq.set_broker(broker)


@dramatiq.actor(
    actor_name=ACTOR_NAME,
    queue_name=QUEUE_NAME,
    max_retries=MAX_ATTEMPTS - 1,
    min_backoff=settings.retry_min_ms,
    max_backoff=settings.retry_max_ms,
    # Shorter than the stale time, so a job is never taken over while it still runs.
    time_limit=settings.stale_seconds * 500,
)
def process_version(tenant_id: str, version_id: str) -> None:
    process(
        get_engine(),
        storage,
        embedder,
        UUID(tenant_id),
        UUID(version_id),
        stale_seconds=settings.stale_seconds,
    )
