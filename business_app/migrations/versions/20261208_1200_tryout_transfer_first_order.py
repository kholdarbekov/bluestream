"""try-out first order: 'tryout_transfer' / 'transfer' ledger values and product_tryouts.first_order_id

Revision ID: a1c7e5d93b42
Revises: f6eead9f82b3
Create Date: 2026-12-08 12:00:00.000000

Added:
  * 'tryout_transfer' in the native enum bottle_ledger_event_type
  * 'transfer' in the native enum tryout_bottle_ledger_event_type
  * product_tryouts.first_order_id (nullable FK to orders, ON DELETE SET NULL, indexed)

Rollback strategy:
    downgrade() drops the index, FK and column only. Postgres cannot drop a value from a native enum, and a
    value nothing reads is harmless to the code this rolls back to... except that rows already written with it
    could not be loaded by that code; none exist until the transfer feature ships.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "a1c7e5d93b42"
down_revision = "f6eead9f82b3"
branch_labels = None
depends_on = None


def upgrade():
    # Postgres cannot use a new enum value in the transaction that adds it: commit it first.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE bottle_ledger_event_type ADD VALUE IF NOT EXISTS 'tryout_transfer'")
        op.execute("ALTER TYPE tryout_bottle_ledger_event_type ADD VALUE IF NOT EXISTS 'transfer'")

    with op.batch_alter_table("product_tryouts", schema=None) as batch_op:
        batch_op.add_column(sa.Column("first_order_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_product_tryouts_first_order_id", "orders", ["first_order_id"], ["id"], ondelete="SET NULL"
        )
        batch_op.create_index("ix_product_tryouts_first_order_id", ["first_order_id"], unique=False)


def downgrade():
    # The two enum values stay: Postgres cannot drop a value from a native enum.
    with op.batch_alter_table("product_tryouts", schema=None) as batch_op:
        batch_op.drop_index("ix_product_tryouts_first_order_id")
        batch_op.drop_constraint("fk_product_tryouts_first_order_id", type_="foreignkey")
        batch_op.drop_column("first_order_id")
