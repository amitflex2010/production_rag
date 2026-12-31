"""Acceptance for story 1.2: a tenant cannot read or write another's rows; no context fails."""

from collections.abc import Iterator
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from app.repositories.database import database_url
from app.repositories.tenant import tenant_transaction
from tests.conftest import run_bootstrap

TABLES = [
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
    "usage_log",
]
READ_ONLY_FOR_APP = {"tenants"}
APPEND_ONLY_FOR_APP = {"audit_log", "usage_log"}
NO_CONTEXT = "app.tenant_id|invalid input syntax for type uuid"


def tenant_column(table: str) -> str:
    return "id" if table == "tenants" else "tenant_id"


def seed(connection: Connection) -> UUID:
    """One row in every table for a new tenant."""
    ids = {
        name: uuid4()
        for name in ("t", "user", "dept", "doc", "version", "chunk", "conv", "msg", "ticket")
    }
    vector = "[" + ",".join(["0.1"] * 1536) + "]"
    for statement in (
        "INSERT INTO tenants (id, name) VALUES (:t, 'Sample')",
        "INSERT INTO users (tenant_id, id, subject, email) "
        "VALUES (:t, :user, 'subject', 'user@example.invalid')",
        "INSERT INTO departments (tenant_id, id, code) VALUES (:t, :dept, 'HR')",
        "INSERT INTO documents (tenant_id, id, title) VALUES (:t, :doc, 'Sample')",
        "INSERT INTO document_departments VALUES (:t, :doc, :dept)",
        "INSERT INTO document_versions (tenant_id, id, document_id, storage_key, status) "
        "VALUES (:t, :version, :doc, 'key', 'ready')",
        "INSERT INTO chunks (tenant_id, id, version_id, position, content, content_hash, "
        "embedding, embedding_model) "
        "VALUES (:t, :chunk, :version, 0, 'sample', 'hash', :vector, 'model')",
        "INSERT INTO conversations (tenant_id, id, user_id) VALUES (:t, :conv, :user)",
        "INSERT INTO messages (tenant_id, id, conversation_id, role, content) "
        "VALUES (:t, :msg, :conv, 'user', 'sample')",
        "INSERT INTO feedback (tenant_id, message_id, rating) VALUES (:t, :msg, 1)",
        "INSERT INTO tickets (tenant_id, id, message_id) VALUES (:t, :ticket, :msg)",
        "INSERT INTO audit_log (tenant_id, actor, action) VALUES (:t, 'actor', 'action')",
        "INSERT INTO usage_log (tenant_id, kind, latency_ms) VALUES (:t, 'question', 1)",
    ):
        connection.execute(text(statement), {**ids, "vector": vector})
    return ids["t"]


@dataclass
class World:
    admin: Engine
    app: Engine
    a: UUID
    b: UUID

    def count(self, table: str, tenant: UUID) -> int:
        """Rows really stored, seen by the role that bypasses row-level security."""
        with self.admin.connect() as connection:
            return int(
                connection.execute(
                    text(f"SELECT count(*) FROM {table} WHERE {tenant_column(table)} = :t"),
                    {"t": tenant},
                ).scalar_one()
            )


@pytest.fixture
def world(config: Config) -> Iterator[World]:
    command.upgrade(config, "head")
    admin = create_engine(database_url())
    # One pooled connection, so every transaction reuses it.
    app = create_engine(database_url(user="app_rw"), pool_size=1, max_overflow=0)
    with admin.begin() as connection:
        a, b = seed(connection), seed(connection)
    yield World(admin, app, a, b)
    app.dispose()
    admin.dispose()


@pytest.mark.parametrize("table", TABLES)
def test_a_tenant_reads_only_its_own_rows(world: World, table: str) -> None:
    with tenant_transaction(world.app, world.a) as connection:
        seen = set(
            connection.execute(text(f"SELECT {tenant_column(table)} FROM {table}")).scalars()
        )

    assert seen == {world.a}


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("operation", ["update", "delete"])
def test_a_tenant_cannot_change_another_tenants_rows(
    world: World, table: str, operation: str
) -> None:
    column = tenant_column(table)
    statement = (
        f"UPDATE {table} SET {column} = {column} WHERE {column} = :b"
        if operation == "update"
        else f"DELETE FROM {table} WHERE {column} = :b"
    )
    denied = table in READ_ONLY_FOR_APP | APPEND_ONLY_FOR_APP

    if denied:
        with pytest.raises(DBAPIError, match="permission denied"):
            with tenant_transaction(world.app, world.a) as connection:
                connection.execute(text(statement), {"b": world.b})
    else:
        with tenant_transaction(world.app, world.a) as connection:
            assert connection.execute(text(statement), {"b": world.b}).rowcount == 0
    assert world.count(table, world.b) == 1


@pytest.mark.parametrize("table", TABLES)
def test_a_tenant_cannot_insert_rows_for_another_tenant(world: World, table: str) -> None:
    with world.admin.connect() as connection:
        row = dict(
            connection.execute(
                text(f"SELECT * FROM {table} WHERE {tenant_column(table)} = :b"), {"b": world.b}
            )
            .mappings()
            .one()
        )
    row.pop("search", None)
    if table in APPEND_ONLY_FOR_APP:
        row.pop("id")
    columns = ", ".join(row)
    values = ", ".join(f":{name}" for name in row)
    expected = "permission denied" if table in READ_ONLY_FOR_APP else "row-level security"

    with pytest.raises(DBAPIError, match=expected):
        with tenant_transaction(world.app, world.a) as connection:
            connection.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({values})"), row)


def test_a_tenant_cannot_move_its_own_row_to_another_tenant(world: World) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        with tenant_transaction(world.app, world.a) as connection:
            connection.execute(text("UPDATE departments SET tenant_id = :b"), {"b": world.b})


@pytest.mark.parametrize("table", TABLES)
def test_a_query_without_tenant_context_fails(world: World, table: str) -> None:
    with pytest.raises(DBAPIError, match=NO_CONTEXT):
        with world.app.connect() as connection:
            connection.execute(text(f"SELECT * FROM {table}")).all()


def test_tenant_context_does_not_outlive_its_transaction(world: World) -> None:
    with tenant_transaction(world.app, world.a) as connection:
        connection.execute(text("SELECT * FROM users")).all()

    with pytest.raises(DBAPIError, match=NO_CONTEXT):
        with world.app.connect() as connection:
            connection.execute(text("SELECT * FROM users")).all()


def test_every_table_has_forced_row_level_security_and_a_policy(world: World) -> None:
    with world.admin.connect() as connection:
        unprotected = connection.execute(
            text(
                "SELECT c.relname FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') "
                "AND c.relname <> 'alembic_version' AND NOT ("
                "c.relrowsecurity AND c.relforcerowsecurity AND EXISTS ("
                "SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid "
                "AND pg_get_expr(p.polqual, p.polrelid) LIKE '%app.tenant_id%'))"
            )
        ).scalars()

        assert list(unprotected) == []


def test_roles_have_only_the_powers_they_need(world: World) -> None:
    with world.admin.connect() as connection:
        roles = {
            row.rolname: (row.rolsuper, row.rolbypassrls, row.rolcreaterole, row.rolcreatedb)
            for row in connection.execute(
                text("SELECT * FROM pg_roles WHERE rolname IN ('app_rw', 'helpdesk_admin')")
            )
        }
        owned_by_app = connection.execute(
            text("SELECT count(*) FROM pg_tables WHERE tableowner = 'app_rw'")
        ).scalar_one()
        app_is_admin = connection.execute(
            text("SELECT pg_has_role('app_rw', 'helpdesk_admin', 'MEMBER')")
        ).scalar_one()

    assert roles == {
        "app_rw": (False, False, False, False),
        "helpdesk_admin": (False, True, False, False),
    }
    assert owned_by_app == 0
    assert not app_is_admin


def test_the_app_role_cannot_touch_migration_bookkeeping(world: World) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        with tenant_transaction(world.app, world.a) as connection:
            connection.execute(text("SELECT * FROM alembic_version"))


def test_bootstrap_takes_over_a_database_migrated_by_the_superuser(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The state a database is in after story 1.1."""
    with monkeypatch.context() as patch:
        patch.setenv("DB_USER", "postgres")
        command.upgrade(config, "0001")

    run_bootstrap()
    run_bootstrap()
    command.upgrade(config, "head")

    engine = create_engine(database_url())
    with engine.connect() as connection:
        owners = set(
            connection.execute(
                text("SELECT tableowner FROM pg_tables WHERE schemaname = 'public'")
            ).scalars()
        )
    engine.dispose()
    assert owners == {"helpdesk_admin"}
