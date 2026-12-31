"""The usage_log table. insert runs in one tenant's transaction; the reports read every tenant's
rows and are for the role that bypasses row-level security only."""

from collections.abc import Sequence
from dataclasses import asdict
from datetime import date
from uuid import UUID

from sqlalchemy import Connection, RowMapping, text

from app.repositories.metering import Call


def insert(connection: Connection, tenant_id: UUID, calls: Sequence[Call]) -> None:
    connection.execute(
        text(
            "INSERT INTO usage_log (tenant_id, kind, model, latency_ms, tokens_in, tokens_out, "
            "tokens_cached, tokens_cache_write, failed) VALUES (:tenant_id, :kind, :model, "
            ":latency_ms, :tokens_in, :tokens_out, :tokens_cached, :tokens_cache_write, :failed)"
        ),
        [{"tenant_id": tenant_id, **asdict(call)} for call in calls],
    )


def days(connection: Connection, since: date) -> Sequence[RowMapping]:
    """Per tenant and UTC day: questions, their waits, and failed model calls."""
    query = text(
        "SELECT u.tenant_id, t.name, (u.at AT TIME ZONE 'UTC')::date AS day, "
        "count(*) FILTER (WHERE kind = 'question') AS questions, "
        "count(*) FILTER (WHERE kind = 'question' AND failed) AS failed, "
        "count(*) FILTER (WHERE kind <> 'question' AND failed) AS failed_calls, "
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) "
        "FILTER (WHERE kind = 'question') AS median_ms, "
        "percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) "
        "FILTER (WHERE kind = 'question') AS p95_ms, "
        "max(latency_ms) FILTER (WHERE kind = 'question') AS slowest_ms "
        "FROM usage_log u JOIN tenants t ON t.id = u.tenant_id "
        "WHERE u.at >= (CAST(:since AS timestamp) AT TIME ZONE 'UTC') "
        "GROUP BY u.tenant_id, t.name, day ORDER BY day, t.name"
    )
    return connection.execute(query, {"since": since}).mappings().all()


def tokens(connection: Connection, since: date) -> Sequence[RowMapping]:
    """Per tenant, day and model, which is what a price applies to."""
    query = text(
        "SELECT tenant_id, (at AT TIME ZONE 'UTC')::date AS day, model, "
        "coalesce(sum(tokens_in), 0) AS tokens_in, "
        "coalesce(sum(tokens_out), 0) AS tokens_out, "
        "coalesce(sum(tokens_cached), 0) AS tokens_cached, "
        "coalesce(sum(tokens_cache_write), 0) AS tokens_cache_write "
        "FROM usage_log WHERE model IS NOT NULL "
        "AND at >= (CAST(:since AS timestamp) AT TIME ZONE 'UTC') "
        "GROUP BY tenant_id, day, model"
    )
    return connection.execute(query, {"since": since}).mappings().all()
