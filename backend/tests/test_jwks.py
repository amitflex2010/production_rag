import json
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from app.repositories.jwks import JwksKeySource
from app.services.auth import KeysUnavailable


def key_set(*kids: str) -> dict[str, Any]:
    public = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    jwk = json.loads(RSAAlgorithm.to_jwk(public))
    return {"keys": [{**jwk, "kid": kid, "use": "sig", "alg": "RS256"} for kid in kids]}


class Server:
    def __init__(self, *kids: str) -> None:
        self.document = key_set(*kids)
        self.calls = 0
        self.failures = 0

    def fetch(self) -> dict[str, Any]:
        self.calls += 1
        if self.failures:
            self.failures -= 1
            raise OSError("unreachable")
        return self.document


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_keys_are_fetched_once_and_cached() -> None:
    server = Server("a")
    keys = JwksKeySource(server.fetch, clock=Clock())

    assert keys.get("a") is not None
    assert keys.get("a") is not None
    assert server.calls == 1


def test_unknown_key_ids_cannot_force_a_fetch_each_time() -> None:
    server, clock = Server("a"), Clock()
    keys = JwksKeySource(server.fetch, clock=clock)
    keys.get("a")

    for _ in range(20):
        assert keys.get("made-up") is None

    assert server.calls == 1


def test_a_rotated_key_is_picked_up_after_the_refresh_interval() -> None:
    server, clock = Server("a"), Clock()
    keys = JwksKeySource(server.fetch, clock=clock)
    keys.get("a")
    server.document = key_set("b")
    clock.now += 11

    assert keys.get("b") is not None


def test_a_removed_key_stops_working_when_the_cache_expires() -> None:
    server, clock = Server("a"), Clock()
    keys = JwksKeySource(server.fetch, clock=clock)
    keys.get("a")
    server.document = key_set("b")
    clock.now += 301

    assert keys.get("a") is None


def test_a_failed_fetch_is_retried_once() -> None:
    server = Server("a")
    server.failures = 1

    assert JwksKeySource(server.fetch, clock=Clock()).get("a") is not None
    assert server.calls == 2


def test_no_keys_at_all_is_an_error() -> None:
    server = Server("a")
    server.failures = 99

    with pytest.raises(KeysUnavailable):
        JwksKeySource(server.fetch, clock=Clock()).get("a")
    assert server.calls == 2
