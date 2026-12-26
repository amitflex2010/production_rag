"""Conversation queries. A conversation is readable only by its owner."""

from uuid import UUID

from sqlalchemy import Connection, RowMapping, text


def get_owned_conversation(
    connection: Connection, conversation_id: UUID, subject: str
) -> RowMapping | None:
    """subject must come from the verified token."""
    query = text(
        "SELECT c.id, c.created_at FROM conversations c "
        "JOIN users u ON u.tenant_id = c.tenant_id AND u.id = c.user_id "
        "WHERE c.id = :id AND u.subject = :subject"
    )
    parameters = {"id": conversation_id, "subject": subject}
    return connection.execute(query, parameters).mappings().one_or_none()
