"""Chunks exist before their embeddings (story 2.3; story 2.4 fills them in).

Files already marked ready have no chunks, so they are queued again.
"""

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"

UPGRADE = (
    "ALTER TABLE chunks ALTER COLUMN embedding DROP NOT NULL, "
    "ALTER COLUMN embedding_model DROP NOT NULL, "
    "ADD CONSTRAINT chunks_embedding_pair "
    "CHECK ((embedding IS NULL) = (embedding_model IS NULL))",
    # A fresh time, so a worker of the old version does not pick them up during the upgrade.
    "UPDATE document_versions SET status = 'queued', attempts = 0, error = NULL, "
    "updated_at = now() WHERE status = 'ready'",
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DELETE FROM chunks WHERE embedding IS NULL")
    op.execute(
        "ALTER TABLE chunks DROP CONSTRAINT chunks_embedding_pair, "
        "ALTER COLUMN embedding SET NOT NULL, ALTER COLUMN embedding_model SET NOT NULL"
    )
