"""Story 4.3: when a rating was given, for listing the newest first."""

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"


def upgrade() -> None:
    op.execute("ALTER TABLE feedback ADD rated_at timestamptz NOT NULL DEFAULT now()")


def downgrade() -> None:
    op.execute("ALTER TABLE feedback DROP COLUMN rated_at")
