"""Story 4.4: a support address per tenant, one ticket per answer, and the lookup the worker uses
to find tickets not yet emailed.

unsent_tickets is the second exception to tenant isolation (after pending_versions): it runs as
the migration role, which bypasses row-level security, and returns ids only.
"""

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"

UPGRADE = (
    "ALTER TABLE tenants ADD support_email text",
    "ALTER TABLE tickets ADD created_at timestamptz NOT NULL DEFAULT now(), "
    "ADD emailed_at timestamptz, ADD CONSTRAINT one_ticket_per_answer "
    "UNIQUE (tenant_id, message_id)",
    """
    CREATE FUNCTION unsent_tickets(older_than interval)
    RETURNS TABLE (tenant_id uuid, ticket_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT t.tenant_id, t.id FROM public.tickets t
      WHERE t.emailed_at IS NULL AND t.created_at <= now() - older_than
      ORDER BY t.created_at
      LIMIT 500
    $$
    """,
    "REVOKE ALL ON FUNCTION unsent_tickets(interval) FROM PUBLIC",
    "GRANT EXECUTE ON FUNCTION unsent_tickets(interval) TO app_rw",
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP FUNCTION unsent_tickets(interval)")
    op.execute(
        "ALTER TABLE tickets DROP CONSTRAINT one_ticket_per_answer, "
        "DROP COLUMN created_at, DROP COLUMN emailed_at"
    )
    op.execute("ALTER TABLE tenants DROP COLUMN support_email")
