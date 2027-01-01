"""listing fingerprint for jobs whose descriptions are fetched on demand (Greenhouse)

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable column: a plain ALTER TABLE ADD COLUMN, no table recreate (the expression indexes stay). Existing
    # rows stay NULL and get a fingerprint the first time their listing is described and compared.
    op.add_column("jobs", sa.Column("listing_hash", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("jobs", "listing_hash")  # ALTER TABLE DROP COLUMN (SQLite >= 3.35): indexes are kept
