"""The identity provider's public signing keys, cached."""

import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.request import urlopen

import jwt

from app.services.auth import KeysUnavailable

logger = logging.getLogger(__name__)
ATTEMPTS = 2


def http_fetch(url: str, timeout_seconds: float) -> Callable[[], dict[str, Any]]:
    def fetch() -> dict[str, Any]:
        with urlopen(url, timeout=timeout_seconds) as response:
            document: dict[str, Any] = json.load(response)
        return document

    return fetch


class JwksKeySource:
    def __init__(
        self,
        fetch: Callable[[], dict[str, Any]],
        ttl_seconds: float = 300,
        min_refresh_seconds: float = 10,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch
        self._ttl = ttl_seconds
        self._min_refresh = min_refresh_seconds
        self._clock = clock
        self._keys: dict[str, Any] = {}
        self._fetched_at: float | None = None
        self._attempted_at: float | None = None
        self._lock = threading.Lock()

    def get(self, kid: str) -> Any:
        with self._lock:
            now = self._clock()
            fresh = self._fetched_at is not None and now - self._fetched_at < self._ttl
            # The interval stops made-up key ids from causing a request each.
            may_fetch = self._attempted_at is None or now - self._attempted_at >= self._min_refresh
            if may_fetch and (not fresh or kid not in self._keys):
                fresh = self._refresh(now) or fresh
            if not fresh:
                raise KeysUnavailable
            return self._keys.get(kid)

    def _refresh(self, now: float) -> bool:
        self._attempted_at = now
        for _ in range(ATTEMPTS):
            try:
                key_set = jwt.PyJWKSet.from_dict(self._fetch())
            except (OSError, ValueError, jwt.PyJWTError) as error:
                logger.warning("Could not fetch signing keys: %s", type(error).__name__)
                continue
            self._keys = {key.key_id: key for key in key_set.keys if key.key_id}
            self._fetched_at = now
            return True
        return False
