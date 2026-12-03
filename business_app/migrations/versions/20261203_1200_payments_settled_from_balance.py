"""payments.settled_from_balance: a CASH payment settled from the customer's balance names no collector

Revision ID: b4e7a2c9d031
Revises: 5d3b9e1a7c24
Create Date: 2026-12-03 12:00:00.000000

Owner rule 7 (B4 rework, 2026-12-02 — no phantom collector): a CASH payment completed by money with no banknotes
behind it (a late Click debit, a cancelled Click/card order's credit) records NO collector and is marked as settled
from the customer's balance. Until now `ck_payments_cash_completed_requires_collector` (ARCH-006, a6c1b9d0e201)
forced a collector onto every completed cash payment, so the code stamped the delivering driver or the admin as the
collector of money they never held. The CHECK becomes

    payment_method <> 'cash' OR status <> 'completed' OR collected_by IS NOT NULL OR settled_from_balance

under its old name, and `payments.settled_from_balance BOOLEAN NOT NULL DEFAULT false` is added.

Upgrade needs no backfill: the old CHECK guaranteed that every existing CASH completed row already has a collector,
so `false` is right for every row and the wider CHECK holds for all of them. On Postgres 11+ adding a NOT NULL column
with a constant default is a metadata-only change (no table rewrite). Both directions use `batch_alter_table`, which
issues plain ALTERs on Postgres and recreates the table on SQLite (where a CHECK cannot be altered in place).

Downgrade policy: rows that the old CHECK would reject (cash, completed, no collector, settled from balance) are
found with `BALANCE_SETTLED_VIOLATORS_SQL`. If any exist the downgrade REFUSES, names the payment ids and writes
nothing — no collector is invented for money nobody collected. The way back is then to roll back the code but KEEP
both new revision files (this one and B21's `20261202_1200_admin_ui_page_owned_keys.py`, `5d3b9e1a7c24`) in
`business_app/migrations/versions/` on the rolled-back checkout: the old compose `migrate` service runs
`flask db upgrade`, which must find the recorded head (it is then a no-op), and every service waits on it. The old
code runs on this schema once these revision files stay present (it never sets the flag; the CHECK is only wider).
Never `stamp` an older revision instead: a later re-deploy would re-run the ADD COLUMN and fail. With no such row the
downgrade restores the old CHECK and drops the column in one batch.
"""

import sqlalchemy as sa
from alembic import op

revision = "b4e7a2c9d031"
down_revision = "5d3b9e1a7c24"
branch_labels = None
depends_on = None

CHECK_NAME = "ck_payments_cash_completed_requires_collector"
OLD_CHECK = "payment_method <> 'cash' OR status <> 'completed' OR collected_by IS NOT NULL"
NEW_CHECK = f"{OLD_CHECK} OR settled_from_balance"

# The downgrade's probe (quoted by the deploy runbook): payments only the new CHECK admits.
BALANCE_SETTLED_VIOLATORS_SQL = (
    "SELECT id FROM payments WHERE payment_method = 'cash' AND status = 'completed' "
    "AND collected_by IS NULL AND settled_from_balance ORDER BY id"
)


def upgrade():
    with op.batch_alter_table("payments") as batch:
        batch.add_column(sa.Column("settled_from_balance", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.drop_constraint(CHECK_NAME, type_="check")
        batch.create_check_constraint(CHECK_NAME, NEW_CHECK)


def downgrade():
    violators = [row[0] for row in op.get_bind().execute(sa.text(BALANCE_SETTLED_VIOLATORS_SQL))]
    if violators:
        ids = ", ".join(str(payment_id) for payment_id in violators)
        raise RuntimeError(
            "Refusing to downgrade: payments settled from the customer's balance have no collector and would break "
            f"the old {CHECK_NAME}. payment ids: [{ids}]. Roll back the code but keep this schema AND both revision "
            "files (20261203_1200_payments_settled_from_balance.py, 20261202_1200_admin_ui_page_owned_keys.py) in "
            "business_app/migrations/versions/ on the rolled-back checkout, so the old `migrate` service still finds "
            "the head and starts; the old code runs on this schema once they stay present (it never sets the flag; "
            "the CHECK is only wider). Never `flask db stamp` an older revision."
        )

    with op.batch_alter_table("payments") as batch:
        batch.drop_constraint(CHECK_NAME, type_="check")
        batch.create_check_constraint(CHECK_NAME, OLD_CHECK)
        batch.drop_column("settled_from_balance")
