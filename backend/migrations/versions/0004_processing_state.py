"""Processing state of a version, and the lookup the worker uses to find waiting work (story 2.2).

pending_versions is the one exception to tenant isolation outside migrations and tenant setup:
it runs as the migration role, which bypasses row-level security, and returns ids only.
"""

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"

UPGRADE = (
    "ALTER TABLE document_versions ADD COLUMN attempts int NOT NULL DEFAULT 0, "
    "ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now()",
    "UPDATE document_versions SET updated_at = created_at",
    """
    CREATE FUNCTION pending_versions(queued_before interval, stale_before interval)
    RETURNS TABLE (tenant_id uuid, version_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT v.tenant_id, v.id FROM public.document_versions v
      WHERE (v.status = 'queued' AND v.updated_at <= now() - queued_before)
         OR (v.status = 'processing' AND v.updated_at <= now() - stale_before)
      ORDER BY v.updated_at
      LIMIT 500
    $$
    """,
    "REVOKE ALL ON FUNCTION pending_versions(interval, interval) FROM PUBLIC",
    "GRANT EXECUTE ON FUNCTION pending_versions(interval, interval) TO app_rw",
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP FUNCTION pending_versions(interval, interval)")
    op.execute("ALTER TABLE document_versions DROP COLUMN attempts, DROP COLUMN updated_at")
