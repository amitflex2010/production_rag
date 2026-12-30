"""Acceptance for story 4.4: a ticket holds question and user, and the email reaches a local test
inbox. The address and question are shown before anything is sent, and the answer never is."""

import os
from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.escalation import get_ticket_queue
from app.main import app
from app.repositories.database import get_engine
from app.repositories.mailer import Email, MailUnavailable, SmtpMailer
from app.services.escalation import requeue_unsent, send_ticket
from tests.test_conversations import (  # noqa: F401
    Model,
    client,
    embedder,
    headers,
    leave,
    model,
)
from tests.test_feedback import answered
from tests.test_search import admin_db  # noqa: F401
from tests.tokens import OTHER_TENANT, TENANT

ME: dict[str, Any] = {"email": "asker@tenant-a.example", "email_verified": True}
SUPPORT = "support@tenant-a.example"
OTHER_SUPPORT = "support@tenant-b.example"


class Queue:
    def __init__(self) -> None:
        self.jobs: list[tuple[UUID, UUID]] = []
        self.down = False
        self.busy = 0

    def enqueue_ticket(self, tenant_id: UUID, ticket_id: UUID) -> None:
        if self.down:
            raise ConnectionError("no queue")
        self.jobs.append((tenant_id, ticket_id))

    def waiting_tickets(self) -> int:
        return self.busy


class Inbox:
    def __init__(self) -> None:
        self.sent: list[Email] = []
        self.down = False

    def send(self, message: Email) -> None:
        if self.down:
            raise MailUnavailable("SMTPConnectError")
        self.sent.append(message)


@pytest.fixture
def queue(client: TestClient) -> Queue:  # noqa: F811
    queue = Queue()
    app.dependency_overrides[get_ticket_queue] = lambda: queue
    return queue


@pytest.fixture(autouse=True)
def addresses(admin_db: Engine, leave: UUID) -> Iterator[None]:  # noqa: F811
    with admin_db.begin() as connection:
        for tenant, address in ((TENANT, SUPPORT), (OTHER_TENANT, OTHER_SUPPORT)):
            connection.execute(
                text("UPDATE tenants SET support_email = :a WHERE id = :t"),
                {"a": address, "t": tenant},
            )
    yield


def preview(client: TestClient, answer: str, **claims: Any) -> Any:  # noqa: F811
    path = f"/answers/{answer}/escalation"
    return client.get(path, headers=headers(**{**ME, **claims}))


def escalate(client: TestClient, answer: str, **claims: Any) -> int:  # noqa: F811
    path = f"/answers/{answer}/escalation"
    return client.post(path, headers=headers(**{**ME, **claims})).status_code


def tickets(engine: Engine) -> list[tuple[Any, ...]]:
    query = text(
        "SELECT t.message_id, u.subject, u.email, q.content, t.status, "
        "t.emailed_at IS NOT NULL "
        "FROM tickets t JOIN messages a ON a.tenant_id = t.tenant_id AND a.id = t.message_id "
        "JOIN messages q ON q.tenant_id = a.tenant_id AND q.id = a.question_id "
        "JOIN conversations c ON c.tenant_id = a.tenant_id AND c.id = a.conversation_id "
        "JOIN users u ON u.tenant_id = c.tenant_id AND u.id = c.user_id ORDER BY t.created_at"
    )
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(query)]


def test_what_will_be_sent_is_shown_first(
    client: TestClient,  # noqa: F811
    model: Model,  # noqa: F811
    queue: Queue,
    admin_db: Engine,  # noqa: F811
) -> None:
    conversation = answered(client, **ME)[0]
    model.standalone = "alpha for part-time staff?"
    answer = answered(client, "and part-time?", conversation, **ME)[1]

    response = preview(client, answer)

    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "question": "alpha for part-time staff?",
        "email": ME["email"],
        "recipient": SUPPORT,
        "raised": False,
    }
    assert tickets(admin_db) == [] and queue.jobs == []


def test_a_ticket_holds_the_question_and_the_user_and_is_raised_once(
    client: TestClient,  # noqa: F811
    queue: Queue,
    admin_db: Engine,  # noqa: F811
) -> None:
    answer = answered(client, "alpha?", **ME)[1]

    assert escalate(client, answer) == 204
    assert escalate(client, answer) == 204

    assert tickets(admin_db) == [(UUID(answer), "user-1", ME["email"], "alpha?", "open", False)]
    assert len(queue.jobs) == 1 and str(queue.jobs[0][0]) == TENANT
    assert preview(client, answer).json()["raised"] is True


def test_a_ticket_is_kept_when_the_queue_is_down(
    client: TestClient,  # noqa: F811
    queue: Queue,
    admin_db: Engine,  # noqa: F811
) -> None:
    queue.down = True

    assert escalate(client, answered(client, **ME)[1]) == 204
    assert len(tickets(admin_db)) == 1


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": "colleague"},
        {"sub": "colleague", "roles": ["employee", "admin"]},
        {"tenant_id": OTHER_TENANT},
        {"departments": ["IT"]},
    ],
    ids=["colleague", "admin", "other tenant", "answer now hidden"],
)
def test_only_the_person_who_asked_can_escalate_an_answer_they_may_see(
    client: TestClient,  # noqa: F811
    queue: Queue,
    admin_db: Engine,  # noqa: F811
    claims: dict[str, Any],
) -> None:
    answer = answered(client, **ME)[1]

    assert preview(client, answer, **claims).status_code == 404
    assert escalate(client, answer, **claims) == 404
    assert tickets(admin_db) == [] and queue.jobs == []


def test_sign_in_is_required_and_the_answer_must_exist(
    client: TestClient,  # noqa: F811
    queue: Queue,
) -> None:
    answer = answered(client, **ME)[1]

    assert client.get(f"/answers/{answer}/escalation").status_code == 401
    assert client.post(f"/answers/{answer}/escalation").status_code == 401
    assert escalate(client, str(uuid4())) == 404


@pytest.mark.parametrize(
    "claims",
    [
        {"email": None},
        {"email_verified": False},
        {"email": "a@b.example\r\nBcc: x@y.example"},
        {"email": "not an address"},
    ],
    ids=["none", "unverified", "header injection", "malformed"],
)
def test_without_a_usable_verified_address_nothing_is_raised(
    client: TestClient,  # noqa: F811
    queue: Queue,
    admin_db: Engine,  # noqa: F811
    claims: dict[str, Any],
) -> None:
    answer = answered(client, **ME)[1]

    assert preview(client, answer, **claims).status_code == 409
    assert escalate(client, answer, **claims) == 409
    assert tickets(admin_db) == []


def test_without_a_support_address_nothing_is_raised(
    client: TestClient,  # noqa: F811
    queue: Queue,
    admin_db: Engine,  # noqa: F811
) -> None:
    answer = answered(client, **ME)[1]
    with admin_db.begin() as connection:
        connection.execute(text("UPDATE tenants SET support_email = NULL"))

    assert preview(client, answer).status_code == 409
    assert escalate(client, answer) == 409
    assert tickets(admin_db) == []


def test_the_email_goes_to_the_tenants_own_address_once_and_leaves_out_the_answer(
    client: TestClient,  # noqa: F811
    queue: Queue,
    admin_db: Engine,  # noqa: F811
) -> None:
    escalate(client, answered(client, "alpha how long?", **ME)[1])
    tenant, ticket = queue.jobs[0]
    inbox = Inbox()

    send_ticket(get_engine(), inbox, tenant, ticket)
    send_ticket(get_engine(), inbox, tenant, ticket)

    [message] = inbox.sent
    assert (message.to, message.reply_to) == (SUPPORT, ME["email"])
    assert "alpha how long?" in message.body and ME["email"] in message.body
    assert str(ticket) in message.body
    assert "25 days" not in message.body
    assert tickets(admin_db)[0][-1] is True


def test_a_job_naming_the_wrong_tenant_sends_nothing(
    client: TestClient,  # noqa: F811
    queue: Queue,
) -> None:
    escalate(client, answered(client, **ME)[1])
    inbox = Inbox()

    send_ticket(get_engine(), inbox, UUID(OTHER_TENANT), queue.jobs[0][1])

    assert inbox.sent == []


def test_a_failed_send_is_left_to_be_tried_again(
    client: TestClient,  # noqa: F811
    queue: Queue,
    admin_db: Engine,  # noqa: F811
) -> None:
    escalate(client, answered(client, **ME)[1])
    tenant, ticket = queue.jobs[0]
    inbox = Inbox()
    inbox.down = True

    with pytest.raises(MailUnavailable):
        send_ticket(get_engine(), inbox, tenant, ticket)

    assert tickets(admin_db)[0][-1] is False
    queue.jobs.clear()
    queue.busy = 1
    assert requeue_unsent(get_engine(), queue, older_than_seconds=0) == 0
    queue.busy = 0
    assert requeue_unsent(get_engine(), queue, older_than_seconds=3600) == 0
    assert requeue_unsent(get_engine(), queue, older_than_seconds=0) == 1
    assert queue.jobs == [(tenant, ticket)]


def test_the_cross_tenant_lookup_returns_ids_only_and_only_to_the_application(
    admin_db: Engine,  # noqa: F811
) -> None:
    with get_engine().connect() as connection:
        result = connection.execute(text("SELECT * FROM unsent_tickets(interval '0')"))
        assert list(result.keys()) == ["tenant_id", "ticket_id"]
    query = text(
        "SELECT coalesce(r.rolname, 'PUBLIC') FROM pg_proc p "
        "CROSS JOIN LATERAL aclexplode(p.proacl) a LEFT JOIN pg_roles r ON r.oid = a.grantee "
        "WHERE p.proname = 'unsent_tickets'"
    )
    with admin_db.connect() as connection:
        assert set(connection.execute(query).scalars()) == {"helpdesk_admin", "app_rw"}


def test_the_application_cannot_change_a_support_address(admin_db: Engine) -> None:  # noqa: F811
    with pytest.raises(Exception, match="permission denied"), get_engine().begin() as connection:
        connection.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": TENANT})
        connection.execute(text("UPDATE tenants SET support_email = 'x@y.example'"))


def test_the_email_reaches_the_local_test_inbox(
    client: TestClient,  # noqa: F811
    queue: Queue,
) -> None:
    server = os.environ["TEST_MAIL_HOST"]
    inbox = f"http://{server}:8025/api/v1"
    httpx2.delete(f"{inbox}/messages", timeout=10).raise_for_status()
    escalate(client, answered(client, "alpha in the inbox?", **ME)[1])

    mailer = SmtpMailer(server, 1025, "helpdesk@helpdesk.example", timeout_seconds=10)
    send_ticket(get_engine(), mailer, *queue.jobs[0])

    [message] = httpx2.get(f"{inbox}/messages", timeout=10).json()["messages"]
    assert [to["Address"] for to in message["To"]] == [SUPPORT]
    assert [to["Address"] for to in message["ReplyTo"]] == [ME["email"]]
    body = httpx2.get(f"{inbox}/message/{message['ID']}", timeout=10).json()["Text"]
    assert "alpha in the inbox?" in body


def test_an_unreachable_mail_server_is_reported_without_addresses() -> None:
    mailer = SmtpMailer("127.0.0.1", 1, "helpdesk@helpdesk.example", timeout_seconds=1)
    message = Email(to=SUPPORT, reply_to=ME["email"], subject="s", body="b")

    with pytest.raises(MailUnavailable) as failed:
        mailer.send(message)

    assert "@" not in str(failed.value) and failed.value.__suppress_context__
