"""Story 5.2: a tenant's own limits. Empty means the default from settings, never unlimited.

The application may read them; only the operator, as the admin role, changes them.
"""

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE tenants "
        "ADD COLUMN monthly_question_limit int CHECK (monthly_question_limit >= 0), "
        "ADD COLUMN daily_upload_limit int CHECK (daily_upload_limit >= 0)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE tenants DROP COLUMN monthly_question_limit, DROP COLUMN daily_upload_limit"
    )
