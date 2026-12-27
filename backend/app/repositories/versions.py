"""Processing state of document versions.

Run inside tenant_transaction, except pending, which looks across tenants and returns ids only.
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import Connection, RowMapping, text


def lock(connection: Connection, version_id: UUID, stale: timedelta) -> RowMapping | None:
    """The version if it is waiting, or stuck in processing; None otherwise."""
    query = text(
        "SELECT storage_key, size_bytes, attempts FROM document_versions "
        "WHERE id = :id AND (status = 'queued' "
        "OR (status = 'processing' AND updated_at <= now() - :stale)) FOR UPDATE"
    )
    parameters = {"id": version_id, "stale": stale}
    return connection.execute(query, parameters).mappings().one_or_none()


def start(connection: Connection, version_id: UUID) -> None:
    connection.execute(
        text(
            "UPDATE document_versions SET status = 'processing', attempts = attempts + 1, "
            "updated_at = now() WHERE id = :id"
        ),
        {"id": version_id},
    )


def finish(
    connection: Connection, version_id: UUID, attempt: int, status: str, error: str | None
) -> None:
    """Does nothing if a later attempt has taken over."""
    connection.execute(
        text(
            "UPDATE document_versions SET status = :status, error = :error, updated_at = now() "
            "WHERE id = :id AND status = 'processing' AND attempts = :attempt"
        ),
        {"id": version_id, "attempt": attempt, "status": status, "error": error},
    )


def pending(connection: Connection, queued: timedelta, stale: timedelta) -> list[tuple[UUID, UUID]]:
    query = text("SELECT tenant_id, version_id FROM pending_versions(:queued, :stale)")
    rows = connection.execute(query, {"queued": queued, "stale": stale})
    return [(row.tenant_id, row.version_id) for row in rows]


def give_up(connection: Connection, version_id: UUID, error: str) -> None:
    connection.execute(
        text(
            "UPDATE document_versions SET status = 'failed', error = :error, updated_at = now() "
            "WHERE id = :id"
        ),
        {"id": version_id, "error": error},
    )
