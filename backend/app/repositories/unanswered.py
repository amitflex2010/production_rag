"""Questions the assistant could not answer, as an administrator sees them: the text and the time,
never who asked or the rest of the conversation."""

from uuid import UUID

from sqlalchemy import Connection, RowMapping, text

UNANSWERED = "a.role = 'assistant' AND a.answered IS FALSE"


def list_open(connection: Connection, limit: int) -> list[RowMapping]:
    """Newest first, in the tenant of the transaction. id is the answer's."""
    query = text(
        "SELECT a.id, coalesce(a.searched_as, q.content) AS question, a.created_at AS asked_at "
        "FROM messages a JOIN messages q ON q.tenant_id = a.tenant_id "
        "AND q.conversation_id = a.conversation_id AND q.id = a.question_id "
        f"WHERE {UNANSWERED} AND a.resolved_at IS NULL "
        "ORDER BY a.created_at DESC, a.id DESC LIMIT :limit"
    )
    return list(connection.execute(query, {"limit": limit}).mappings())


def resolve(connection: Connection, message_id: UUID) -> bool:
    """False if there was nothing open to resolve."""
    query = text(
        f"UPDATE messages a SET resolved_at = now() "
        f"WHERE a.id = :id AND {UNANSWERED} AND a.resolved_at IS NULL RETURNING a.id"
    )
    return connection.execute(query, {"id": message_id}).first() is not None


def exists(connection: Connection, message_id: UUID) -> bool:
    query = text(f"SELECT 1 FROM messages a WHERE a.id = :id AND {UNANSWERED}")
    return connection.execute(query, {"id": message_id}).first() is not None
