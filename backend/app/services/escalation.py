"""Asking a person about an answer: a ticket, then an email to the tenant's support address.

Only the person who asked can do it, and not for an answer now hidden from them. The email holds
their verified address and the question, never the answer. The ticket is saved first; the worker
sends the email and tries again until it goes.
"""

import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import Connection, Engine

from app.repositories import documents
from app.repositories import tickets as repository
from app.repositories.mailer import Email, Mailer
from app.repositories.queue import TicketQueue
from app.repositories.tenant import tenant_transaction
from app.services.auth import Principal
from app.services.feedback import AnswerNotFound

# One plain address: nothing that could add a header or a second recipient.
_ADDRESS = re.compile(r"[^@\s<>,;\"\x00-\x1f]+@[^@\s<>,;\"\x00-\x1f]+\.[^@\s<>,;\"\x00-\x1f]+")

logger = logging.getLogger(__name__)


class NotAvailable(Exception):
    """No support address for the tenant, or no usable address for the person."""


@dataclass(frozen=True)
class Preview:
    question: str
    email: str
    recipient: str
    raised: bool


class EscalationService:
    def __init__(self, engine: Engine, queue: TicketQueue) -> None:
        self._engine = engine
        self._queue = queue

    def preview(self, principal: Principal, answer_id: UUID) -> Preview:
        with tenant_transaction(self._engine, principal.tenant_id) as connection:
            return _preview(connection, principal, answer_id)

    def raise_ticket(self, principal: Principal, answer_id: UUID) -> None:
        """One ticket per answer: asking again changes nothing."""
        with tenant_transaction(self._engine, principal.tenant_id) as connection:
            preview = _preview(connection, principal, answer_id)
            ticket_id = repository.add(connection, principal.tenant_id, answer_id)
            if ticket_id:
                repository.save_email(connection, principal.subject, preview.email)
        if not ticket_id:
            return
        try:
            self._queue.enqueue_ticket(principal.tenant_id, ticket_id)
        except Exception as error:
            # The ticket is saved, and the worker's sweep will find it.
            logger.warning("A ticket could not be queued (%s)", type(error).__name__)


def _preview(connection: Connection, principal: Principal, answer_id: UUID) -> Preview:
    answer = repository.owned_answer(connection, answer_id, principal.subject)
    if answer is None:
        raise AnswerNotFound
    cited = [UUID(s["document_id"]) for s in answer["sources"]]
    if not set(cited) <= documents.visible_ids(connection, cited, principal.departments):
        raise AnswerNotFound
    recipient = repository.support_address(connection, principal.tenant_id)
    email = principal.email
    if not recipient or not email or len(email) > 254 or not _ADDRESS.fullmatch(email):
        raise NotAvailable
    return Preview(answer["question"], email, recipient, repository.raised(connection, answer_id))


def send_ticket(engine: Engine, mailer: Mailer, tenant_id: UUID, ticket_id: UUID) -> None:
    """Sends the ticket's email unless it has gone. The row stays locked while sending, so two
    workers do not both send it."""
    with tenant_transaction(engine, tenant_id) as connection:
        ticket = repository.lock_unsent(connection, ticket_id)
        recipient = repository.support_address(connection, tenant_id)
        if not ticket or not recipient:
            return
        mailer.send(
            Email(
                to=recipient,
                reply_to=ticket["email"],
                subject=f"Helpdesk ticket {str(ticket_id)[:8]}",
                body=(
                    "A colleague asked for help from a person.\n\n"
                    f"From: {ticket['email']}\n"
                    f"Ticket: {ticket_id}\n\n"
                    f"Question:\n{ticket['question']}\n"
                ),
            )
        )
        repository.mark_sent(connection, ticket_id)


def requeue_unsent(engine: Engine, queue: TicketQueue, *, older_than_seconds: int) -> int:
    """Queues tickets whose email has not gone. Nothing is added while such jobs still wait."""
    if queue.waiting_tickets():
        return 0
    with engine.begin() as connection:
        jobs = repository.unsent(connection, timedelta(seconds=older_than_seconds))
    for tenant_id, ticket_id in jobs:
        queue.enqueue_ticket(tenant_id, ticket_id)
    return len(jobs)
