"""What was uploaded: file name, type and size of a document version (story 2.1)."""

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE document_versions ADD COLUMN original_name text, "
        "ADD COLUMN content_type text, "
        "ADD COLUMN size_bytes bigint CHECK (size_bytes > 0)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE document_versions DROP COLUMN original_name, "
        "DROP COLUMN content_type, DROP COLUMN size_bytes"
    )
