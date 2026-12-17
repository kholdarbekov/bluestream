"""stock_counts, stock_transfers: who in the office closed a count's answer or cancelled a transfer, when and why

Revision ID: 5a1d7c3e9b24
Revises: 3f8b6d2a9c41
Create Date: 2026-12-16 18:00:00.000000

The office settles what a driver has not answered (docs/superpowers/specs/2026-12-16-remove-from-staff-design.md
§5.4, §6.1): "Close without an answer" on a van count and "Cancel transfer" on a van-stock transfer. Nullable columns
only, NULL on every existing row: no count was closed and no transfer was cancelled by the office before this, so the
upgrade itself changes no behaviour. A transfer's "when" is its existing `answered_at`.

Rollback strategy:
    downgrade() drops the columns: who closed or cancelled, and why, is lost. A cancelled transfer stays cancelled; a
    closed count waits for its driver's answer again (its cases are decidable once 24 hours have passed).
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "5a1d7c3e9b24"
down_revision = "3f8b6d2a9c41"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("stock_counts", sa.Column("answer_closed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("stock_counts", sa.Column("answer_closed_by_user_id", sa.Integer(), nullable=True))
    op.add_column("stock_counts", sa.Column("answer_closed_reason", sa.String(length=500), nullable=True))
    op.create_foreign_key(
        "fk_stock_counts_answer_closed_by_user_id", "stock_counts", "users", ["answer_closed_by_user_id"], ["id"]
    )
    op.add_column("stock_transfers", sa.Column("cancelled_by_user_id", sa.Integer(), nullable=True))
    op.add_column("stock_transfers", sa.Column("cancel_reason", sa.String(length=500), nullable=True))
    op.create_foreign_key(
        "fk_stock_transfers_cancelled_by_user_id", "stock_transfers", "users", ["cancelled_by_user_id"], ["id"]
    )


def downgrade():
    op.drop_constraint("fk_stock_transfers_cancelled_by_user_id", "stock_transfers", type_="foreignkey")
    op.drop_column("stock_transfers", "cancel_reason")
    op.drop_column("stock_transfers", "cancelled_by_user_id")
    op.drop_constraint("fk_stock_counts_answer_closed_by_user_id", "stock_counts", type_="foreignkey")
    op.drop_column("stock_counts", "answer_closed_reason")
    op.drop_column("stock_counts", "answer_closed_by_user_id")
    op.drop_column("stock_counts", "answer_closed_at")
