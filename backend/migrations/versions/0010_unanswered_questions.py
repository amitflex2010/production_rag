"""Story 4.2: what a question was searched as, and when an unanswered one was resolved."""

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"


def upgrade() -> None:
    # On the answer's row. searched_as is set only where a follow-up was rewritten.
    op.execute(
        "ALTER TABLE messages ADD searched_as text, ADD resolved_at timestamptz, "
        "ADD CONSTRAINT resolved_only_unanswered "
        "CHECK (resolved_at IS NULL OR answered IS FALSE)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE messages DROP COLUMN searched_as, DROP COLUMN resolved_at")
