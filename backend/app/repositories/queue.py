"""The job queue. A job names a tenant and a document version or ticket, nothing else."""

from collections.abc import Callable
from typing import Protocol
from uuid import UUID

import dramatiq
import redis
from dramatiq.brokers.redis import RedisBroker
from redis.backoff import NoBackoff
from redis.retry import Retry

QUEUE_NAME = "ingestion"
ACTOR_NAME = "process_version"
EMAIL_QUEUE_NAME = "email"
TICKET_ACTOR_NAME = "send_ticket"
_TIMEOUT_SECONDS = 2
# Dramatiq ships no annotation for this constructor.
_redis_broker: Callable[..., RedisBroker] = RedisBroker


class JobQueue(Protocol):
    def enqueue(self, tenant_id: UUID, version_id: UUID) -> None: ...

    def waiting(self) -> int:
        """Jobs not yet picked up by a worker."""
        ...


class TicketQueue(Protocol):
    """Apart from the other, so that email does not wait behind long document jobs."""

    def enqueue_ticket(self, tenant_id: UUID, ticket_id: UUID) -> None: ...

    def waiting_tickets(self) -> int: ...


def make_broker(url: str) -> RedisBroker:
    client = redis.Redis.from_url(url, socket_connect_timeout=_TIMEOUT_SECONDS)
    return _redis_broker(client=client)


class DramatiqQueue:
    def __init__(self, url: str) -> None:
        # Short timeouts and one retry: an upload must not hang when Redis is down.
        client = redis.Redis.from_url(
            url,
            socket_connect_timeout=_TIMEOUT_SECONDS,
            socket_timeout=_TIMEOUT_SECONDS,
            retry=Retry(NoBackoff(), 1),
        )
        self._broker = _redis_broker(client=client)
        self._client = client

    def waiting(self) -> int:
        return self._length(QUEUE_NAME)

    def waiting_tickets(self) -> int:
        return self._length(EMAIL_QUEUE_NAME)

    def enqueue(self, tenant_id: UUID, version_id: UUID) -> None:
        self._send(QUEUE_NAME, ACTOR_NAME, tenant_id, version_id)

    def enqueue_ticket(self, tenant_id: UUID, ticket_id: UUID) -> None:
        self._send(EMAIL_QUEUE_NAME, TICKET_ACTOR_NAME, tenant_id, ticket_id)

    def _length(self, queue_name: str) -> int:
        # Dramatiq keeps the ids of waiting messages in this list.
        return self._client.llen(f"{self._broker.namespace}:{queue_name}")

    def _send(self, queue_name: str, actor_name: str, tenant_id: UUID, target: UUID) -> None:
        self._broker.enqueue(
            dramatiq.Message(
                queue_name=queue_name,
                actor_name=actor_name,
                args=(str(tenant_id), str(target)),
                kwargs={},
                options={},
            )
        )
