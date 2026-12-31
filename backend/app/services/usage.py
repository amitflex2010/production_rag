"""Records what each tenant's work cost, and reports it."""

import logging
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from app.repositories import metering
from app.repositories import usage as repository
from app.repositories.tenant import tenant_transaction
from app.settings import Price

logger = logging.getLogger(__name__)


@contextmanager
def metered(
    engine: Engine, tenant_id: UUID, *, question: bool = False, not_counted: tuple[type, ...] = ()
) -> Iterator[None]:
    """Saves the model calls made inside, also when the work fails.

    With question, one more row holds the whole wait, unless the question was not accepted
    (not_counted) or failed before any model was asked.
    """
    started = time.monotonic()
    failed = rejected = False
    with metering.collecting() as calls:
        try:
            yield
        except BaseException as error:
            failed, rejected = True, isinstance(error, not_counted)
            raise
        finally:
            rows = list(calls)
            if question:
                # An embedding made for a question is its search.
                rows = [replace(c, kind="search") if c.kind == "embedding" else c for c in rows]
                if not rejected and (rows or not failed):
                    wait = metering.elapsed_ms(started)
                    rows.append(metering.Call("question", None, wait, failed=failed))
            _save(engine, tenant_id, rows)


def _save(engine: Engine, tenant_id: UUID, calls: list[metering.Call]) -> None:
    if not calls:
        return
    try:
        with tenant_transaction(engine, tenant_id) as connection:
            repository.insert(connection, tenant_id, calls)
    except SQLAlchemyError as error:
        # A missing record must not cost the user their answer.
        logger.warning("Usage could not be recorded (%s)", type(error).__name__)


@dataclass(frozen=True)
class Day:
    tenant_id: UUID
    tenant: str
    day: date
    questions: int
    failed: int
    failed_calls: int
    median_ms: int | None
    p95_ms: int | None
    slowest_ms: int | None
    tokens_in: int
    tokens_out: int
    # None: a model that was used has no price.
    cost: Decimal | None


def report(connection: Connection, since: date, prices: Mapping[str, Price]) -> list[Day]:
    used: dict[tuple[UUID, date], tuple[int, int, Decimal | None]] = {}
    for row in repository.tokens(connection, since):
        key = (row["tenant_id"], row["day"])
        tokens_in, tokens_out, cost = used.get(key, (0, 0, Decimal(0)))
        price = prices.get(row["model"])
        if price is None or cost is None:
            cost = None
        else:
            cost += (
                (row["tokens_in"] - row["tokens_cached"] - row["tokens_cache_write"]) * price.input
                + row["tokens_cached"] * price.cached_input
                + row["tokens_cache_write"] * price.cache_write
                + row["tokens_out"] * price.output
            ) / 1_000_000
        used[key] = (tokens_in + row["tokens_in"], tokens_out + row["tokens_out"], cost)

    result = []
    for row in repository.days(connection, since):
        tokens_in, tokens_out, cost = used.get((row["tenant_id"], row["day"]), (0, 0, Decimal(0)))
        result.append(
            Day(
                row["tenant_id"],
                row["name"],
                row["day"],
                row["questions"],
                row["failed"],
                row["failed_calls"],
                _whole(row["median_ms"]),
                _whole(row["p95_ms"]),
                row["slowest_ms"],
                tokens_in,
                tokens_out,
                cost,
            )
        )
    return result


def _whole(value: float | None) -> int | None:
    return None if value is None else round(value)
