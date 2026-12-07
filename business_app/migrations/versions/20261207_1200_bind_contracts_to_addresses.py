"""bind corporate contracts to delivery addresses; orders record the contract they were placed under

Revision ID: f6eead9f82b3
Revises: b4e7a2c9d031
Create Date: 2026-12-07 12:00:00.000000

Spec: docs/superpowers/specs/2026-12-07-contract-address-binding-design.md §3, §6.

Creates corporate_contract_addresses (contract_id, address_id → addresses.id ON DELETE RESTRICT) and
orders.contract_id. Backfill (`backfill`):
  * a live contract whose customer has exactly ONE address, and no other live contract of that customer overlapping
    its period, is bound to that address; every other live contract stays unbound (owner decision 2: an unbound
    contract applies nowhere until an admin binds it) and is printed;
  * orders.contract_id, in this order: the contract of the order's own ledger rows (`charge`, else `reserve`), so a
    delivered grocery order's later collection still mirrors; else the single contract its lines were priced under
    (any status but cancelled); else, for an open order, the customer's single in-force AMOUNT contract (a grocery
    order whose debt is charged at delivery).

Rollback strategy:
    downgrade() drops orders.contract_id and the table. LOSSY: every binding an admin made after the upgrade is lost,
    and the code of this release cannot run without them (deploy the previous image first).
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "f6eead9f82b3"
down_revision = "b4e7a2c9d031"
branch_labels = None
depends_on = None

TABLE = "corporate_contract_addresses"
FAR = "'9999-12-31'"
LIVE = "status <> 'terminated' AND is_active = TRUE"
OPEN_STATUSES = "('pending', 'confirmed', 'preparing', 'out_for_delivery')"


def backfill(bind) -> dict:
    """The data half of the upgrade: plain SQL that runs on Postgres and on the SQLite test database."""
    bound = bind.execute(
        sa.text(
            f"""
            INSERT INTO {TABLE} (contract_id, address_id, created_at)
            SELECT c.id, (SELECT a.id FROM addresses a WHERE a.user_id = c.user_id), CURRENT_TIMESTAMP
            FROM corporate_contracts c
            WHERE c.{LIVE.replace('AND ', 'AND c.')}
              AND (SELECT COUNT(*) FROM addresses a WHERE a.user_id = c.user_id) = 1
              AND NOT EXISTS (
                  SELECT 1 FROM corporate_contracts o
                  WHERE o.user_id = c.user_id AND o.id <> c.id AND o.{LIVE.replace('AND ', 'AND o.')}
                    AND o.start_date <= COALESCE(c.end_date, {FAR}) AND c.start_date <= COALESCE(o.end_date, {FAR})
              )
              AND NOT EXISTS (SELECT 1 FROM {TABLE} b WHERE b.contract_id = c.id)
            """
        )
    ).rowcount

    from_ledger = bind.execute(
        sa.text(
            """
            UPDATE orders SET contract_id = (
                SELECT l.contract_id FROM corporate_prepayment_ledger l
                WHERE l.order_id = orders.id AND l.event_type IN ('charge', 'reserve')
                ORDER BY CASE WHEN l.event_type = 'charge' THEN 0 ELSE 1 END, l.id
                LIMIT 1
            )
            WHERE contract_id IS NULL
              AND EXISTS (SELECT 1 FROM corporate_prepayment_ledger l
                          WHERE l.order_id = orders.id AND l.event_type IN ('charge', 'reserve'))
            """
        )
    ).rowcount

    from_lines = bind.execute(
        sa.text(
            """
            UPDATE orders SET contract_id = (
                SELECT MIN(oi.contract_id) FROM order_items oi WHERE oi.order_id = orders.id
            )
            WHERE contract_id IS NULL AND status <> 'cancelled'
              AND (SELECT COUNT(DISTINCT oi.contract_id) FROM order_items oi
                   WHERE oi.order_id = orders.id AND oi.contract_id IS NOT NULL) = 1
            """
        )
    ).rowcount

    in_force = (
        "k.tracking_mode = 'amount' AND k.status = 'active' AND k.is_active = TRUE "
        f"AND k.start_date <= CURRENT_TIMESTAMP AND COALESCE(k.end_date, {FAR}) >= CURRENT_TIMESTAMP"
    )
    from_amount = bind.execute(
        sa.text(
            f"""
            UPDATE orders SET contract_id = (
                SELECT k.id FROM corporate_contracts k WHERE k.user_id = orders.user_id AND {in_force}
            )
            WHERE contract_id IS NULL AND status IN {OPEN_STATUSES}
              AND (SELECT COUNT(*) FROM corporate_contracts k WHERE k.user_id = orders.user_id AND {in_force}) = 1
            """
        )
    ).rowcount

    unbound = bind.execute(
        sa.text(
            f"""
            SELECT c.id, c.contract_number FROM corporate_contracts c
            WHERE c.status = 'active' AND c.is_active = TRUE
              AND NOT EXISTS (SELECT 1 FROM {TABLE} b WHERE b.contract_id = c.id)
            ORDER BY c.id
            """
        )
    ).fetchall()
    return {
        "bound": bound,
        "orders_marked": from_ledger + from_lines + from_amount,
        "unbound_contract_ids": [row[0] for row in unbound],
        "unbound_contract_numbers": [row[1] for row in unbound],
    }


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "contract_id",
            sa.Integer(),
            sa.ForeignKey("corporate_contracts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("address_id", sa.Integer(), sa.ForeignKey("addresses.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.UniqueConstraint("contract_id", "address_id", name="uq_corporate_contract_address"),
    )
    op.create_index(f"ix_{TABLE}_contract_id", TABLE, ["contract_id"])
    op.create_index(f"ix_{TABLE}_address_id", TABLE, ["address_id"])
    op.add_column("orders", sa.Column("contract_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_orders_contract_id", "orders", "corporate_contracts", ["contract_id"], ["id"])
    op.create_index("ix_orders_contract_id", "orders", ["contract_id"])

    result = backfill(op.get_bind())
    print(
        f"[contract addresses] bound {result['bound']} contract(s); marked {result['orders_marked']} order(s); "
        f"UNBOUND live contracts (bind them in the admin Contracts page): {result['unbound_contract_numbers'] or 'none'}"
    )


def downgrade():
    op.drop_index("ix_orders_contract_id", table_name="orders")
    op.drop_constraint("fk_orders_contract_id", "orders", type_="foreignkey")
    op.drop_column("orders", "contract_id")
    op.drop_index(f"ix_{TABLE}_address_id", table_name=TABLE)
    op.drop_index(f"ix_{TABLE}_contract_id", table_name=TABLE)
    op.drop_table(TABLE)
