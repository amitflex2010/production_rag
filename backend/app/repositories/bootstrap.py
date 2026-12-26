"""Creates the database roles and extension. Run as the Postgres superuser, before migrations.

Safe to repeat. Migrations then run as ADMIN_ROLE; the API and workers connect as APP_ROLE.
"""

import psycopg
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy import URL

from app.repositories.database import database_url
from app.settings import RolePasswords

ADMIN_ROLE = "helpdesk_admin"
APP_ROLE = "app_rw"

_COMMON = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION"


def _set_role(connection: psycopg.Connection, role: str, rls: str, password: SecretStr) -> None:
    exists = connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role]).fetchone()
    if not exists:
        connection.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
    # Hashed here, so the plain password never reaches the server or its logs.
    hashed = connection.pgconn.encrypt_password(
        password.get_secret_value().encode(), role.encode(), b"scram-sha-256"
    ).decode()
    connection.execute(
        sql.SQL("ALTER ROLE {} WITH {} PASSWORD {}").format(
            sql.Identifier(role), sql.SQL(f"{_COMMON} {rls}"), sql.Literal(hashed)
        )
    )


def bootstrap(superuser_url: URL, admin_password: SecretStr, app_password: SecretStr) -> None:
    conninfo = superuser_url.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(conninfo) as connection:  # one transaction
        _set_role(connection, ADMIN_ROLE, "BYPASSRLS", admin_password)
        _set_role(connection, APP_ROLE, "NOBYPASSRLS", app_password)
        connection.execute("CREATE EXTENSION IF NOT EXISTS vector")
        connection.execute(
            sql.SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(sql.Identifier(ADMIN_ROLE))
        )
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(APP_ROLE))
        )
        # A database migrated before these roles existed has tables owned by the superuser.
        rows = connection.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tableowner <> %s",
            [ADMIN_ROLE],
        ).fetchall()
        for (table,) in rows:
            connection.execute(
                sql.SQL("ALTER TABLE {} OWNER TO {}").format(
                    sql.Identifier(table), sql.Identifier(ADMIN_ROLE)
                )
            )


def main() -> None:
    passwords = RolePasswords()
    bootstrap(database_url(), passwords.admin_password, passwords.app_password)


if __name__ == "__main__":
    main()
