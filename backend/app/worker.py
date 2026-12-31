"""The background worker. Run with: dramatiq app.worker

Connects as app_rw, like the API. Each job's tenant limits what it can see.
"""

import logging
import threading
import time
from typing import Any
from uuid import UUID

import dramatiq

from app.repositories.database import get_engine, without_values
from app.repositories.embedder import OpenAIEmbedder
from app.repositories.mailer import SmtpMailer
from app.repositories.queue import (
    ACTOR_NAME,
    EMAIL_QUEUE_NAME,
    QUEUE_NAME,
    TICKET_ACTOR_NAME,
    DramatiqQueue,
    make_broker,
)
from app.repositories.storage import LocalStorage
from app.services.escalation import requeue_unsent, send_ticket
from app.services.processing import MAX_ATTEMPTS, process, requeue_pending
from app.settings import (
    EmbeddingSettings,
    MailSettings,
    QueueSettings,
    StorageSettings,
    WorkerSettings,
)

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
mail = MailSettings()
mailer = SmtpMailer(mail.host, mail.port, mail.sender, timeout_seconds=mail.timeout_seconds)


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
        try:
            unsent = requeue_unsent(get_engine(), queue, older_than_seconds=settings.queued_seconds)
            if unsent:
                logger.info("Queued %d unsent tickets again", unsent)
        except Exception as error:
            logger.warning("Looking for unsent tickets failed (%s)", type(error).__name__)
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
    # The queue logs the traceback of whatever escapes a job.
    with without_values():
        process(
            get_engine(),
            storage,
            embedder,
            UUID(tenant_id),
            UUID(version_id),
            stale_seconds=settings.stale_seconds,
        )


@dramatiq.actor(
    actor_name=TICKET_ACTOR_NAME,
    queue_name=EMAIL_QUEUE_NAME,
    max_retries=MAX_ATTEMPTS - 1,
    min_backoff=settings.retry_min_ms,
    max_backoff=settings.retry_max_ms,
    time_limit=60_000,
)
def email_ticket(tenant_id: str, ticket_id: str) -> None:
    with without_values():
        send_ticket(get_engine(), mailer, UUID(tenant_id), UUID(ticket_id))
