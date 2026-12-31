"""Story 5.1: one row per model call and one per question, for latency, tokens and cost.

No question text and no user. The application may add rows and read them, never change them.
"""

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"

UPGRADE = (
    """
    CREATE TABLE usage_log (
      tenant_id uuid NOT NULL REFERENCES tenants,
      id bigint GENERATED ALWAYS AS IDENTITY,
      kind text NOT NULL
        CHECK (kind IN ('question', 'search', 'rewrite', 'answer', 'embedding')),
      model text,
      tokens_in int,
      tokens_out int,
      tokens_cached int,
      tokens_cache_write int,
      latency_ms int NOT NULL,
      failed boolean NOT NULL DEFAULT false,
      at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (tenant_id, id))
    """,
    "CREATE INDEX usage_log_at ON usage_log (tenant_id, at)",
    "GRANT SELECT, INSERT ON usage_log TO app_rw",
    "ALTER TABLE usage_log ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE usage_log FORCE ROW LEVEL SECURITY",
    "CREATE POLICY tenant_isolation ON usage_log "
    "USING (tenant_id = current_setting('app.tenant_id')::uuid) "
    "WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)",
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE usage_log")
