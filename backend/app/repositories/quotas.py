"""Tenants' limits and how much of them is used.

The first three run in one tenant's transaction. overview and set_limits read and change every
tenant, and are for the role that bypasses row-level security only.
"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, RowMapping, text


def limits(connection: Connection, tenant_id: UUID) -> RowMapping | None:
    query = text(
        "SELECT monthly_question_limit, daily_upload_limit FROM tenants WHERE id = :tenant"
    )
    return connection.execute(query, {"tenant": tenant_id}).mappings().first()


def questions_since(connection: Connection, since: datetime) -> int:
    query = text("SELECT count(*) FROM usage_log WHERE kind = 'question' AND at >= :since")
    return int(connection.execute(query, {"since": since}).scalar_one())


def uploads_since(connection: Connection, since: datetime) -> int:
    """From the audit log, which keeps the record when a document is deleted."""
    query = text(
        "SELECT count(*) FROM audit_log "
        "WHERE action IN ('document.upload', 'document.replace') AND at >= :since"
    )
    return int(connection.execute(query, {"since": since}).scalar_one())


def overview(connection: Connection, month: datetime, day: datetime) -> Sequence[RowMapping]:
    query = text(
        "SELECT t.id, t.name, t.monthly_question_limit, t.daily_upload_limit, "
        "(SELECT count(*) FROM usage_log u WHERE u.tenant_id = t.id "
        "AND u.kind = 'question' AND u.at >= :month) AS questions, "
        "(SELECT count(*) FROM audit_log a WHERE a.tenant_id = t.id "
        "AND a.action IN ('document.upload', 'document.replace') AND a.at >= :day) AS uploads "
        "FROM tenants t ORDER BY t.name, t.id"
    )
    return connection.execute(query, {"month": month, "day": day}).mappings().all()


def set_limits(connection: Connection, tenant_id: UUID, changes: dict[str, int | None]) -> None:
    """changes holds only the limits to change. None goes back to the default."""
    query = text(
        "UPDATE tenants SET "
        "monthly_question_limit = CASE WHEN :set_questions THEN CAST(:questions AS int) "
        "ELSE monthly_question_limit END, "
        "daily_upload_limit = CASE WHEN :set_uploads THEN CAST(:uploads AS int) "
        "ELSE daily_upload_limit END "
        "WHERE id = :tenant"
    )
    connection.execute(
        query,
        {
            "tenant": tenant_id,
            "set_questions": "questions" in changes,
            "questions": changes.get("questions"),
            "set_uploads": "uploads" in changes,
            "uploads": changes.get("uploads"),
        },
    )
