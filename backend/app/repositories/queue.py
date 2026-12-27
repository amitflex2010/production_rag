"""The job queue. A job names a tenant and a document version, nothing else."""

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
_TIMEOUT_SECONDS = 2
# Dramatiq ships no annotation for this constructor.
_redis_broker: Callable[..., RedisBroker] = RedisBroker


class JobQueue(Protocol):
    def enqueue(self, tenant_id: UUID, version_id: UUID) -> None: ...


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

    def enqueue(self, tenant_id: UUID, version_id: UUID) -> None:
        self._broker.enqueue(
            dramatiq.Message(
                queue_name=QUEUE_NAME,
                actor_name=ACTOR_NAME,
                args=(str(tenant_id), str(version_id)),
                kwargs={},
                options={},
            )
        )
