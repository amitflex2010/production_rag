"""Questions the assistant could not answer, as an administrator sees them: the text and the time,
never who asked or the rest of the conversation."""

from uuid import UUID

from sqlalchemy import Connection, RowMapping, text


def list_open(connection: Connection, limit: int) -> list[RowMapping]:
    """Newest first, in the tenant of the transaction. id is the answer's."""
    query = text(
        "SELECT a.id, coalesce(a.searched_as, q.content) AS question, a.created_at AS asked_at "
        "FROM messages a JOIN messages q ON q.tenant_id = a.tenant_id "
        "AND q.conversation_id = a.conversation_id AND q.id = a.question_id "
        "WHERE a.role = 'assistant' AND a.answered IS FALSE AND a.resolved_at IS NULL "
        "ORDER BY a.created_at DESC, a.id DESC LIMIT :limit"
    )
    return list(connection.execute(query, {"limit": limit}).mappings())


def resolve(connection: Connection, message_id: UUID) -> bool:
    """False if there was nothing open to resolve."""
    query = text(
        "UPDATE messages SET resolved_at = now() WHERE id = :id AND role = 'assistant' "
        "AND answered IS FALSE AND resolved_at IS NULL RETURNING id"
    )
    return connection.execute(query, {"id": message_id}).first() is not None


def exists(connection: Connection, message_id: UUID) -> bool:
    query = text(
        "SELECT 1 FROM messages WHERE id = :id AND role = 'assistant' AND answered IS FALSE"
    )
    return connection.execute(query, {"id": message_id}).first() is not None
