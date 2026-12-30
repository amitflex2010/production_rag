"""Conversation queries. A conversation is readable only by its owner."""

import json
from uuid import UUID, uuid4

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


def add_user(connection: Connection, tenant_id: UUID, subject: str) -> UUID:
    """The user's row, created on their first saved question. subject must come from the token."""
    query = text(
        "INSERT INTO users (tenant_id, id, subject) VALUES (:tenant_id, :id, :subject) "
        # Updating nothing, so that the existing row is returned.
        "ON CONFLICT (tenant_id, subject) DO UPDATE SET subject = excluded.subject RETURNING id"
    )
    parameters = {"tenant_id": tenant_id, "id": uuid4(), "subject": subject}
    user_id: UUID = connection.execute(query, parameters).scalar_one()
    return user_id


def add_conversation(connection: Connection, tenant_id: UUID, user_id: UUID) -> UUID:
    conversation_id = uuid4()
    query = text(
        "INSERT INTO conversations (tenant_id, id, user_id) VALUES (:tenant_id, :id, :user_id)"
    )
    connection.execute(query, {"tenant_id": tenant_id, "id": conversation_id, "user_id": user_id})
    return conversation_id


def add_turn(
    connection: Connection,
    tenant_id: UUID,
    conversation_id: UUID,
    question: str,
    answer: str,
    answered: bool,
    sources: list[dict[str, str]],
    searched_as: str | None = None,
) -> UUID:
    """The answer's id."""
    answer_id = uuid4()
    keys = {"tenant_id": tenant_id, "conversation_id": conversation_id, "question_id": uuid4()}
    connection.execute(
        text(
            "INSERT INTO messages (tenant_id, id, conversation_id, role, content) "
            "VALUES (:tenant_id, :question_id, :conversation_id, 'user', :content)"
        ),
        {**keys, "content": question},
    )
    connection.execute(
        text(
            "INSERT INTO messages (tenant_id, id, conversation_id, role, content, sources, "
            "answered, question_id, searched_as) VALUES (:tenant_id, :id, :conversation_id, "
            "'assistant', :content, CAST(:sources AS jsonb), :answered, :question_id, "
            ":searched_as)"
        ),
        {
            **keys,
            "id": answer_id,
            "content": answer,
            "sources": json.dumps(sources),
            "answered": answered,
            "searched_as": searched_as,
        },
    )
    return answer_id


def list_turns(
    connection: Connection, conversation_id: UUID, last: int | None = None
) -> list[RowMapping]:
    """Oldest first; last limits it to the newest ones. The caller checks the owner."""
    # A question and its answer share a timestamp, so they are joined, not ordered into pairs.
    query = text(
        "SELECT a.id, q.content AS question, a.content AS answer, a.answered, a.sources, "
        "f.rating FROM messages a JOIN messages q ON q.tenant_id = a.tenant_id "
        "AND q.conversation_id = a.conversation_id AND q.id = a.question_id "
        "LEFT JOIN feedback f ON f.tenant_id = a.tenant_id AND f.message_id = a.id "
        "WHERE a.conversation_id = :id ORDER BY a.created_at DESC, a.id DESC LIMIT :last"
    )
    rows = connection.execute(query, {"id": conversation_id, "last": last}).mappings()
    return list(rows)[::-1]


def list_owned(connection: Connection, subject: str, limit: int) -> list[RowMapping]:
    """Newest first, each with its first question as a title."""
    query = text(
        "SELECT c.id, c.created_at, (SELECT m.content FROM messages m "
        "WHERE m.tenant_id = c.tenant_id AND m.conversation_id = c.id AND m.role = 'user' "
        "ORDER BY m.created_at, m.id LIMIT 1) AS title "
        "FROM conversations c JOIN users u ON u.tenant_id = c.tenant_id AND u.id = c.user_id "
        "WHERE u.subject = :subject ORDER BY c.created_at DESC, c.id LIMIT :limit"
    )
    return list(connection.execute(query, {"subject": subject, "limit": limit}).mappings())
