"""Acceptance for story 1.1: migrations run up and down; tenant tables carry tenant_id."""

import subprocess
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import IntegrityError

from app.repositories.database import database_url

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"

TABLES = {
    "tenants",
    "users",
    "departments",
    "documents",
    "document_departments",
    "document_versions",
    "chunks",
    "conversations",
    "messages",
    "feedback",
    "tickets",
    "audit_log",
}


def table_names(connection: Connection) -> set[str]:
    rows = connection.execute(
        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    ).scalars()
    return set(rows) - {"alembic_version"}


@pytest.fixture
def config() -> Iterator[Config]:
    alembic_config = Config(str(ALEMBIC_INI))
    command.downgrade(alembic_config, "base")
    yield alembic_config
    command.downgrade(alembic_config, "base")


@pytest.fixture
def connection(config: Config) -> Iterator[Connection]:
    command.upgrade(config, "head")
    engine = create_engine(database_url())
    with engine.connect() as open_connection:
        yield open_connection
    engine.dispose()


def test_migrations_run_up_down_and_up_again(config: Config) -> None:
    engine = create_engine(database_url())
    for direction, target, expected in (
        (command.upgrade, "head", TABLES),
        (command.downgrade, "base", set()),
        (command.upgrade, "head", TABLES),
    ):
        direction(config, target)
        with engine.connect() as connection:
            assert table_names(connection) == expected
    engine.dispose()


def test_migrations_run_from_the_command_line(config: Config, tmp_path: Path) -> None:
    # The way Compose runs them: no pytest path settings, and any working directory.
    result = subprocess.run(
        ["alembic", "-c", str(ALEMBIC_INI), "upgrade", "head"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr


def test_every_table_except_tenants_requires_tenant_id(connection: Connection) -> None:
    with_tenant_id = set(
        connection.execute(
            text(
                "SELECT table_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND column_name = 'tenant_id' "
                "AND is_nullable = 'NO'"
            )
        ).scalars()
    )

    assert table_names(connection) - with_tenant_id == {"tenants"}


def new_tenant(connection: Connection) -> UUID:
    tenant = uuid4()
    connection.execute(
        text("INSERT INTO tenants (id, name) VALUES (:id, 'Sample tenant')"), {"id": tenant}
    )
    return tenant


def new_conversation(connection: Connection, tenant: UUID) -> UUID:
    user, conversation = uuid4(), uuid4()
    connection.execute(
        text(
            "INSERT INTO users (tenant_id, id, subject, email) "
            "VALUES (:t, :id, :subject, 'user@example.invalid')"
        ),
        {"t": tenant, "id": user, "subject": str(user)},
    )
    connection.execute(
        text("INSERT INTO conversations (tenant_id, id, user_id) VALUES (:t, :id, :user)"),
        {"t": tenant, "id": conversation, "user": user},
    )
    return conversation


def new_message(
    connection: Connection,
    tenant: UUID,
    conversation: UUID,
    role: str,
    question: UUID | None = None,
) -> UUID:
    message = uuid4()
    connection.execute(
        text(
            "INSERT INTO messages (tenant_id, id, conversation_id, role, content, question_id) "
            "VALUES (:t, :id, :c, :role, 'sample', :question)"
        ),
        {"t": tenant, "id": message, "c": conversation, "role": role, "question": question},
    )
    return message


def test_a_document_version_cannot_link_to_another_tenants_document(
    connection: Connection,
) -> None:
    tenant_a, tenant_b = new_tenant(connection), new_tenant(connection)
    document = uuid4()
    connection.execute(
        text("INSERT INTO documents (tenant_id, id, title) VALUES (:t, :id, 'Sample')"),
        {"t": tenant_a, "id": document},
    )

    with pytest.raises(IntegrityError, match="foreign key"):
        connection.execute(
            text(
                "INSERT INTO document_versions (tenant_id, id, document_id, storage_key, status) "
                "VALUES (:t, :id, :document, 'key', 'queued')"
            ),
            {"t": tenant_b, "id": uuid4(), "document": document},
        )


def test_an_answer_links_to_a_question_in_its_own_conversation(connection: Connection) -> None:
    tenant = new_tenant(connection)
    conversation = new_conversation(connection, tenant)
    question = new_message(connection, tenant, conversation, "user")

    new_message(connection, tenant, conversation, "assistant", question)


@pytest.mark.parametrize("same_tenant", [True, False])
def test_an_answer_cannot_link_to_a_question_elsewhere(
    connection: Connection, same_tenant: bool
) -> None:
    tenant = new_tenant(connection)
    question = new_message(connection, tenant, new_conversation(connection, tenant), "user")
    other_tenant = tenant if same_tenant else new_tenant(connection)
    other_conversation = new_conversation(connection, other_tenant)

    with pytest.raises(IntegrityError, match="foreign key"):
        new_message(connection, other_tenant, other_conversation, "assistant", question)
