"""Processing state of document versions.

Run inside tenant_transaction, except pending, which looks across tenants and returns ids only.
"""

from collections.abc import Sequence
from datetime import timedelta
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import Connection, RowMapping, text


class StoredChunk(Protocol):
    @property
    def position(self) -> int: ...
    @property
    def heading(self) -> str | None: ...
    @property
    def page(self) -> int | None: ...
    @property
    def content(self) -> str: ...
    @property
    def content_hash(self) -> str: ...


def lock(connection: Connection, version_id: UUID, stale: timedelta) -> RowMapping | None:
    """The version if it is waiting, or stuck in processing; None otherwise."""
    query = text(
        "SELECT storage_key, content_type, size_bytes, attempts FROM document_versions "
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
) -> bool:
    """Does nothing, and returns False, if a later attempt has taken over."""
    result = connection.execute(
        text(
            "UPDATE document_versions SET status = :status, error = :error, updated_at = now() "
            "WHERE id = :id AND status = 'processing' AND attempts = :attempt"
        ),
        {"id": version_id, "attempt": attempt, "status": status, "error": error},
    )
    return result.rowcount == 1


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


def replace_chunks(
    connection: Connection, tenant_id: UUID, version_id: UUID, chunks: Sequence[StoredChunk]
) -> None:
    connection.execute(text("DELETE FROM chunks WHERE version_id = :id"), {"id": version_id})
    connection.execute(
        text(
            "INSERT INTO chunks (tenant_id, id, version_id, position, heading, page, content, "
            "content_hash) VALUES (:tenant, :id, :version, :position, :heading, :page, "
            ":content, :hash)"
        ),
        [
            {
                "tenant": tenant_id,
                "id": uuid4(),
                "version": version_id,
                "position": chunk.position,
                "heading": chunk.heading,
                "page": chunk.page,
                "content": chunk.content,
                "hash": chunk.content_hash,
            }
            for chunk in chunks
        ],
    )
