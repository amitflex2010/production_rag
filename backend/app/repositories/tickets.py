"""Tickets for answers a person was asked about. message_id is the answer's.

Run inside tenant_transaction, except unsent, which looks across tenants and returns ids only.
"""

from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import Connection, RowMapping, text


def owned_answer(connection: Connection, message_id: UUID, subject: str) -> RowMapping | None:
    """The question and the answer's sources, if it is in one of this person's own
    conversations. subject must come from the verified token."""
    query = text(
        "SELECT coalesce(a.searched_as, q.content) AS question, a.sources FROM messages a "
        "JOIN messages q ON q.tenant_id = a.tenant_id "
        "AND q.conversation_id = a.conversation_id AND q.id = a.question_id "
        "JOIN conversations c ON c.tenant_id = a.tenant_id AND c.id = a.conversation_id "
        "JOIN users u ON u.tenant_id = c.tenant_id AND u.id = c.user_id "
        "WHERE a.id = :id AND a.role = 'assistant' AND u.subject = :subject"
    )
    parameters = {"id": message_id, "subject": subject}
    return connection.execute(query, parameters).mappings().one_or_none()


def support_address(connection: Connection, tenant_id: UUID) -> str | None:
    query = text("SELECT support_email FROM tenants WHERE id = :id")
    address: str | None = connection.execute(query, {"id": tenant_id}).scalar_one_or_none()
    return address


def raised(connection: Connection, message_id: UUID) -> bool:
    query = text("SELECT 1 FROM tickets WHERE message_id = :id")
    return connection.execute(query, {"id": message_id}).first() is not None


def add(connection: Connection, tenant_id: UUID, message_id: UUID) -> UUID | None:
    """The new ticket's id, or None if this answer already has one."""
    query = text(
        "INSERT INTO tickets (tenant_id, id, message_id) VALUES (:tenant_id, :id, :message_id) "
        "ON CONFLICT (tenant_id, message_id) DO NOTHING RETURNING id"
    )
    parameters = {"tenant_id": tenant_id, "id": uuid4(), "message_id": message_id}
    ticket_id: UUID | None = connection.execute(query, parameters).scalar_one_or_none()
    return ticket_id


def save_email(connection: Connection, subject: str, email: str) -> None:
    query = text("UPDATE users SET email = :email WHERE subject = :subject")
    connection.execute(query, {"subject": subject, "email": email})


def lock_unsent(connection: Connection, ticket_id: UUID) -> RowMapping | None:
    """What to send, unless it was sent or another worker is sending it."""
    query = text(
        "SELECT coalesce(a.searched_as, q.content) AS question, u.email FROM tickets t "
        "JOIN messages a ON a.tenant_id = t.tenant_id AND a.id = t.message_id "
        "JOIN messages q ON q.tenant_id = a.tenant_id "
        "AND q.conversation_id = a.conversation_id AND q.id = a.question_id "
        "JOIN conversations c ON c.tenant_id = a.tenant_id AND c.id = a.conversation_id "
        "JOIN users u ON u.tenant_id = c.tenant_id AND u.id = c.user_id "
        "WHERE t.id = :id AND t.emailed_at IS NULL FOR UPDATE OF t SKIP LOCKED"
    )
    return connection.execute(query, {"id": ticket_id}).mappings().one_or_none()


def mark_sent(connection: Connection, ticket_id: UUID) -> None:
    query = text("UPDATE tickets SET emailed_at = now() WHERE id = :id")
    connection.execute(query, {"id": ticket_id})


def unsent(connection: Connection, older_than: timedelta) -> list[tuple[UUID, UUID]]:
    query = text("SELECT tenant_id, ticket_id FROM unsent_tickets(:older_than)")
    rows = connection.execute(query, {"older_than": older_than})
    return [(row.tenant_id, row.ticket_id) for row in rows]
