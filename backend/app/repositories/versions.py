"""Processing state of document versions.

Run inside tenant_transaction, except pending, which looks across tenants and returns ids only.
Row-level security keeps every statement, including the search for reusable vectors, in one tenant.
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


def renew(connection: Connection, version_id: UUID, attempt: int) -> bool:
    """True if this attempt still owns the version. Locks the row until the transaction ends."""
    result = connection.execute(
        text(
            "UPDATE document_versions SET updated_at = now() "
            "WHERE id = :id AND status = 'processing' AND attempts = :attempt"
        ),
        {"id": version_id, "attempt": attempt},
    )
    return result.rowcount == 1


def postpone(connection: Connection, version_id: UUID, attempt: int, reason: str) -> None:
    """Back to waiting, without counting the attempt."""
    connection.execute(
        text(
            "UPDATE document_versions SET status = 'queued', attempts = attempts - 1, "
            "error = :error, updated_at = now() "
            "WHERE id = :id AND status = 'processing' AND attempts = :attempt"
        ),
        {"id": version_id, "attempt": attempt, "error": reason},
    )


def replace_chunks(
    connection: Connection,
    tenant_id: UUID,
    version_id: UUID,
    chunks: Sequence[StoredChunk],
    model: str,
) -> None:
    """Writes the chunks, taking over vectors this tenant already has for identical ones."""
    query = text(
        "SELECT DISTINCT ON (content_hash) content_hash, embedding::text AS embedding "
        "FROM chunks WHERE tenant_id = :tenant AND content_hash = ANY(:hashes) "
        "AND embedding_model = :model"
    )
    parameters = {
        "tenant": tenant_id,
        "hashes": [chunk.content_hash for chunk in chunks],
        "model": model,
    }
    known = {row.content_hash: row.embedding for row in connection.execute(query, parameters)}
    connection.execute(text("DELETE FROM chunks WHERE version_id = :id"), {"id": version_id})
    connection.execute(
        text(
            "INSERT INTO chunks (tenant_id, id, version_id, position, heading, page, content, "
            "content_hash, embedding, embedding_model) VALUES (:tenant, :id, :version, "
            ":position, :heading, :page, :content, :hash, CAST(:embedding AS vector), :model)"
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
                "embedding": known.get(chunk.content_hash),
                "model": model if chunk.content_hash in known else None,
            }
            for chunk in chunks
        ],
    )


def unembedded(connection: Connection, version_id: UUID) -> list[RowMapping]:
    """Chunks without a vector, one for each distinct hash, in reading order."""
    query = text(
        "SELECT content_hash, heading, content FROM chunks "
        "WHERE version_id = :id AND embedding IS NULL ORDER BY position"
    )
    rows = connection.execute(query, {"id": version_id}).mappings()
    return list({row["content_hash"]: row for row in rows}.values())


def set_embeddings(
    connection: Connection, version_id: UUID, model: str, vectors: Sequence[tuple[str, list[float]]]
) -> None:
    connection.execute(
        text(
            "UPDATE chunks SET embedding = CAST(:embedding AS vector), embedding_model = :model "
            "WHERE version_id = :id AND content_hash = :hash"
        ),
        [
            {"id": version_id, "model": model, "hash": digest, "embedding": str(vector)}
            for digest, vector in vectors
        ],
    )


def make_current(connection: Connection, version_id: UUID) -> None:
    connection.execute(
        text(
            "UPDATE documents d SET current_version_id = v.id FROM document_versions v "
            "WHERE v.id = :id AND d.tenant_id = v.tenant_id AND d.id = v.document_id"
        ),
        {"id": version_id},
    )
