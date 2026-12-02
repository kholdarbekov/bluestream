"""address move origin: the pin at DELIVERED on orders, the 150 m anchor on addresses

Revision ID: 8c2d6f4a1b97
Revises: 4e7a1c9b2d63
Create Date: 2026-12-02 12:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "8c2d6f4a1b97"
down_revision = "4e7a1c9b2d63"
branch_labels = None
depends_on = None


def upgrade():
    # All nullable, no backfill: an order delivered before this shipped has no stamp, an address no anchor.
    op.add_column("orders", sa.Column("delivered_pin_latitude", sa.Float(), nullable=True))
    op.add_column("orders", sa.Column("delivered_pin_longitude", sa.Float(), nullable=True))
    op.add_column("addresses", sa.Column("move_anchor_latitude", sa.Float(), nullable=True))
    op.add_column("addresses", sa.Column("move_anchor_longitude", sa.Float(), nullable=True))
    op.add_column("addresses", sa.Column("move_anchor_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("addresses", "move_anchor_at")
    op.drop_column("addresses", "move_anchor_longitude")
    op.drop_column("addresses", "move_anchor_latitude")
    op.drop_column("orders", "delivered_pin_longitude")
    op.drop_column("orders", "delivered_pin_latitude")
