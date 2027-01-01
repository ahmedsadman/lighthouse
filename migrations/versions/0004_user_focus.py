"""users.focus: what a person is looking for (relocation / remote / both); the Jobs page defaults to it

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A plain ALTER TABLE ADD COLUMN, no table recreate: SQLite accepts a NOT NULL column with a default and a
    # column CHECK here (it checks existing rows, which all get 'both'). The CHECK is attached to the column, so
    # DROP COLUMN can still remove it.
    op.add_column(
        "users",
        sa.Column(
            "focus",
            sa.Text(),
            sa.CheckConstraint("focus IN ('relocation', 'remote', 'both')", name="ck_users_focus"),
            server_default="both",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "focus")  # ALTER TABLE DROP COLUMN (SQLite >= 3.35)
