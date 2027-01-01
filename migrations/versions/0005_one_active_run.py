"""runs: a partial unique index allowing at most one queued or running run (two workers overlap during a deploy)

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Every active row indexes the same constant, so a second queued/running run violates uniqueness; finished runs
    # are outside the WHERE and never conflict. Claiming the active run (queued -> running) keeps it the only one.
    op.create_index(
        "ux_runs_one_active",
        "runs",
        [sa.text("(1)")],
        unique=True,
        sqlite_where=sa.text("status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    op.drop_index("ux_runs_one_active", table_name="runs")
