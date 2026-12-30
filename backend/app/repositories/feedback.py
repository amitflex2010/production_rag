"""Ratings of answers. message_id is the answer's."""

from uuid import UUID

from sqlalchemy import Connection, RowMapping, text


def owned_answer(connection: Connection, message_id: UUID, subject: str) -> RowMapping | None:
    """The answer's sources, if it is in one of this person's own conversations. subject must
    come from the verified token."""
    query = text(
        "SELECT m.sources FROM messages m "
        "JOIN conversations c ON c.tenant_id = m.tenant_id AND c.id = m.conversation_id "
        "JOIN users u ON u.tenant_id = c.tenant_id AND u.id = c.user_id "
        "WHERE m.id = :id AND m.role = 'assistant' AND u.subject = :subject"
    )
    parameters = {"id": message_id, "subject": subject}
    return connection.execute(query, parameters).mappings().one_or_none()


def save(
    connection: Connection, tenant_id: UUID, message_id: UUID, rating: int, comment: str | None
) -> None:
    """A later rating replaces the earlier one."""
    query = text(
        "INSERT INTO feedback (tenant_id, message_id, rating, comment) "
        "VALUES (:tenant_id, :message_id, :rating, :comment) "
        "ON CONFLICT (tenant_id, message_id) DO UPDATE "
        "SET rating = excluded.rating, comment = excluded.comment, rated_at = now()"
    )
    parameters = {
        "tenant_id": tenant_id,
        "message_id": message_id,
        "rating": rating,
        "comment": comment,
    }
    connection.execute(query, parameters)


def list_rated(connection: Connection, include_good: bool, limit: int) -> list[RowMapping]:
    """Newest first, in the tenant of the transaction. Who asked is not selected."""
    query = text(
        "SELECT a.id, coalesce(a.searched_as, q.content) AS question, a.content AS answer, "
        "a.sources, f.rating, f.comment, f.rated_at "
        "FROM feedback f "
        "JOIN messages a ON a.tenant_id = f.tenant_id AND a.id = f.message_id "
        "JOIN messages q ON q.tenant_id = a.tenant_id "
        "AND q.conversation_id = a.conversation_id AND q.id = a.question_id "
        "WHERE f.rating < 0 OR :include_good "
        "ORDER BY f.rated_at DESC, a.id DESC LIMIT :limit"
    )
    parameters = {"include_good": include_good, "limit": limit}
    return list(connection.execute(query, parameters).mappings())
