"""Versions and deletion (story 2.5): the worker also finds versions to remove.

A version is removable if its document is deleted or a newer version is current. The lookup
still returns ids only.
"""

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"

_WAITING = """(v.status = 'queued' AND v.updated_at <= now() - queued_before)
         OR (v.status = 'processing' AND v.updated_at <= now() - stale_before)"""

_REMOVABLE = """
         OR EXISTS (SELECT 1 FROM public.documents d
           LEFT JOIN public.document_versions c
             ON c.tenant_id = d.tenant_id AND c.id = d.current_version_id
           WHERE d.tenant_id = v.tenant_id AND d.id = v.document_id
             AND (d.deleted_at IS NOT NULL OR c.created_at > v.created_at))"""


def _replace(condition: str) -> None:
    # CREATE OR REPLACE keeps the owner and the grants.
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION pending_versions(queued_before interval, stale_before interval)
        RETURNS TABLE (tenant_id uuid, version_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
          SELECT v.tenant_id, v.id FROM public.document_versions v
          WHERE {condition}
          ORDER BY v.updated_at
          LIMIT 500
        $$
        """
    )


def upgrade() -> None:
    _replace(_WAITING + _REMOVABLE)


def downgrade() -> None:
    _replace(_WAITING)
