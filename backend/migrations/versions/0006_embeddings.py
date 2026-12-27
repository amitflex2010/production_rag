"""Embeddings (story 2.4): find a chunk's vector by its hash, and queue files without vectors.

A version is ready only once every chunk has a vector, so the others are processed again.
"""

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"

UPGRADE = (
    "CREATE INDEX chunks_reuse ON chunks (tenant_id, content_hash, embedding_model)",
    # A fresh time, so a worker of the old version does not pick them up during the upgrade.
    "UPDATE document_versions v SET status = 'queued', attempts = 0, error = NULL, "
    "updated_at = now() WHERE v.status = 'ready' AND EXISTS (SELECT 1 FROM chunks c "
    "WHERE c.tenant_id = v.tenant_id AND c.version_id = v.id AND c.embedding IS NULL)",
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP INDEX chunks_reuse")
