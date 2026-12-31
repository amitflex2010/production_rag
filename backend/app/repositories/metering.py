"""Collects what each model call cost, for whoever is collecting. Holds numbers only, never text.

The model clients are shared by all tenants, so they note their calls here and the caller, who
knows the tenant, saves them.
"""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any


@dataclass
class Call:
    kind: str
    model: str | None
    latency_ms: int = 0
    # None: the service did not say.
    tokens_in: int | None = None
    tokens_out: int | None = None
    # The part of tokens_in that is billed at the cached rate.
    tokens_cached: int | None = None
    # The part of tokens_in that is billed at the cache-write rate.
    tokens_cache_write: int | None = None
    failed: bool = False

    def took_tokens(self, usage: Any) -> None:
        """From an OpenAI reply, whose two APIs name these differently."""
        self.tokens_in = _count(usage, "input_tokens", "prompt_tokens")
        self.tokens_out = _count(usage, "output_tokens")
        details = getattr(usage, "input_tokens_details", None)
        self.tokens_cached = _count(details, "cached_tokens")
        self.tokens_cache_write = _count(details, "cache_write_tokens")


def _count(source: Any, *names: str) -> int | None:
    for name in names:
        value = getattr(source, name, None)
        if isinstance(value, int):
            return value
    return None


_calls: ContextVar[list[Call] | None] = ContextVar("model_calls", default=None)


@contextmanager
def collecting() -> Iterator[list[Call]]:
    calls: list[Call] = []
    before = _calls.set(calls)
    try:
        yield calls
    finally:
        _calls.reset(before)


@contextmanager
def measured(kind: str, model: str) -> Iterator[Call]:
    """Around one request to a model. It is noted whether or not it succeeds."""
    call = Call(kind, model)
    started = time.monotonic()
    try:
        yield call
    except BaseException:
        call.failed = True
        raise
    finally:
        call.latency_ms = elapsed_ms(started)
        calls = _calls.get()
        if calls is not None:
            calls.append(call)


def elapsed_ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)
