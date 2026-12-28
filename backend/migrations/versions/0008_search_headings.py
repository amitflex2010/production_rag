"""Hybrid search (story 3.1): keyword search covers headings too, and weighs them higher."""

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"


def _search_is(expression: str) -> None:
    # Rewrites the column and rebuilds its index. Vectors are untouched.
    op.execute(f"ALTER TABLE chunks ALTER COLUMN search SET EXPRESSION AS ({expression})")


def upgrade() -> None:
    _search_is(
        "setweight(to_tsvector('english', coalesce(heading, '')), 'A') "
        "|| setweight(to_tsvector('english', content), 'B')"
    )


def downgrade() -> None:
    _search_is("to_tsvector('english', content)")
