"""Row-level security and grants for the application role (docs/DATA-MODEL.md).

The roles themselves are created by app.repositories.bootstrap.
A later migration that adds a table must protect it and grant on it itself.
"""

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"

# Explicit, so migration bookkeeping (alembic_version) is left out.
TABLES = (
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
)
# Everything not listed here gets SELECT, INSERT, UPDATE and DELETE.
PRIVILEGES = {"tenants": "SELECT", "audit_log": "SELECT, INSERT"}


def upgrade() -> None:
    for table in TABLES:
        column = "id" if table == "tenants" else "tenant_id"
        # No missing_ok: a query without a tenant context is an error, not an empty result.
        own_tenant = f"{column} = current_setting('app.tenant_id')::uuid"
        privileges = PRIVILEGES.get(table, "SELECT, INSERT, UPDATE, DELETE")
        op.execute(f"GRANT {privileges} ON {table} TO app_rw")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING ({own_tenant}) WITH CHECK ({own_tenant})"
        )


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP POLICY tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON {table} FROM app_rw")
