"""Counts each user's questions in Redis, so that a limit holds however many API processes run."""

import math
from collections.abc import Sequence
from typing import Protocol
from uuid import UUID

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

_TIMEOUT_SECONDS = 2

# One step for Redis, so a count can never be left without an expiry, and a refused request does
# not use up a longer window. Returns the milliseconds to wait, or 0 after counting the request.
_TAKE = """
local wait = 0
for i, key in ipairs(KEYS) do
  if tonumber(redis.call('GET', key) or '0') >= tonumber(ARGV[2 * i - 1]) then
    wait = math.max(wait, redis.call('PTTL', key))
  end
end
if wait > 0 then
  return wait
end
for i, key in ipairs(KEYS) do
  if redis.call('INCR', key) == 1 then
    redis.call('EXPIRE', key, ARGV[2 * i])
  end
end
return 0
"""


class LimiterUnavailable(Exception):
    pass


class RateLimiter(Protocol):
    def seconds_to_wait(self, tenant_id: UUID, subject: str) -> int:
        """0 if this request is within the limits, and has then been counted."""
        ...


class RedisLimiter:
    def __init__(self, url: str, limits: Sequence[tuple[int, int]]) -> None:
        """limits are (requests, window in seconds)."""
        client = redis.Redis.from_url(
            url,
            socket_connect_timeout=_TIMEOUT_SECONDS,
            socket_timeout=_TIMEOUT_SECONDS,
            retry=Retry(NoBackoff(), 1),
        )
        self._take = client.register_script(_TAKE)
        self._limits = list(limits)

    def seconds_to_wait(self, tenant_id: UUID, subject: str) -> int:
        keys = [f"rate:{tenant_id}:{window}:{subject}" for _, window in self._limits]
        arguments = [value for limit in self._limits for value in limit]
        try:
            milliseconds = int(self._take(keys=keys, args=arguments))
        except redis.RedisError as error:
            raise LimiterUnavailable(type(error).__name__) from None
        return math.ceil(milliseconds / 1000)
