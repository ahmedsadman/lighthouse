"""board discovery: 'discovered' board origin, app_state table

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _ats_boards(origins: tuple[str, ...]) -> sa.Table:
    """ats_boards as created by 0001, with the given origin CHECK. Passed to batch mode as `copy_from` so the
    SQLite table recreate does not depend on constraint reflection."""
    return sa.Table(
        "ats_boards",
        sa.MetaData(),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("ats", sa.String(), nullable=False),
        sa.Column("slug", sa.String(), nullable=False),
        sa.Column("host", sa.String(), server_default="global", nullable=False),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("active", sa.Boolean(), server_default="1", nullable=False),
        sa.Column("last_fetched_at", sa.DateTime(), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
        sa.CheckConstraint("ats IN ('greenhouse', 'ashby', 'lever')", name="ck_ats_boards_ats"),
        sa.CheckConstraint("host IN ('global', 'eu')", name="ck_ats_boards_host"),
        sa.CheckConstraint(f"origin IN ({', '.join(repr(o) for o in origins)})", name="ck_ats_boards_origin"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ats", "slug"),
    )


def upgrade() -> None:
    with op.batch_alter_table(
        "ats_boards", copy_from=_ats_boards(("dataset", "manual", "discovered")), recreate="always"
    ):
        pass
    op.create_table(
        "app_state",
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("app_state")
    op.execute("UPDATE ats_boards SET origin = 'manual' WHERE origin = 'discovered'")
    with op.batch_alter_table("ats_boards", copy_from=_ats_boards(("dataset", "manual")), recreate="always"):
        pass
