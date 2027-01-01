"""runs.stopped_by_version (a deploy restarts a run the previous release stopped) and runs.claimed_by (run ownership)

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Plain ALTER TABLE ADD COLUMN: nullable, no default, so existing runs get NULL (not stopped, not claimed).
    op.add_column("runs", sa.Column("stopped_by_version", sa.Text(), nullable=True))
    op.add_column("runs", sa.Column("claimed_by", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("runs", "claimed_by")  # ALTER TABLE DROP COLUMN (SQLite >= 3.35)
    op.drop_column("runs", "stopped_by_version")
