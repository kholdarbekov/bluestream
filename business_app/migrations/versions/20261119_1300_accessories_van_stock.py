"""accessories and van stock: vans, the ledger, loads, counts, cases, transfers, and the trip's van

Revision ID: 4e7a1c9b2d63
Revises: 9c4e2a7d1b58
Create Date: 2026-11-19 13:00:00.000000

Spec: docs/superpowers/specs/2026-11-18-cash-only-accessories-design.md §6.25. One revision for the whole build.

Added:
  * product_categories.kind (water | accessory, CHECK ck_product_categories_kind; every existing row 'water')
  * products.cash_only, products.suggest_at_checkout (false); products.size drops NOT NULL (an accessory has none)
  * product_offer_dismissals  a customer's "no thanks" to a suggested add-on
  * vehicles                  the company's vans (name unique; plate unique only when set)
  * driver_bottle_sessions.vehicle_id (NULL for every existing trip), the van's latest-trip index and the
    "one open trip per van" partial unique index (status = 'open' AND reopened_at IS NULL AND vehicle_id IS NOT NULL)
  * stock_holdings, stock_loads, stock_counts (+ _lines), stock_cases, stock_transfers (+ _lines),
    stock_movements (the append-only log)
No backfill and no seeded van: accessories do not exist yet and the admin creates the van at go-live.
DeliveryPerson's vehicle_* columns are not touched.

The tuples below are FROZEN copies of the shared.enums vocabularies (never import a live tuple into a migration);
tests/integration/test_van_stock_pg_constraints.py pins them equal.

Rollback strategy:
    downgrade() refuses (RuntimeError) while any van-stock row, any van, any trip with a van, any accessory
    category or any product without a size exists: dropping them would lose units, loads and charges the code this
    rolls back to knows nothing about. Export and clear them first. With none left it drops everything above.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "4e7a1c9b2d63"
down_revision = "9c4e2a7d1b58"
branch_labels = None
depends_on = None

# Frozen copies (CONVENTIONS.md): never import the live tuples into a migration.
_CATEGORY_KINDS = ("water", "accessory")
_PLACES = ("warehouse", "vehicle", "transit", "case", "order", "outside", "written_off", "unplaced")
_HOLDING_PLACES = ("warehouse", "vehicle")
_MOVEMENT_TYPES = (
    "receipt",
    "found",
    "load",
    "return",
    "delivery",
    "to_case",
    "from_case",
    "write_off",
    "correction",
    "transfer_send",
    "transfer_receive",
    "transfer_return",
)
_COUNT_KINDS = ("office", "handover", "recount")
_COUNT_ANSWERS = ("agreed", "disagreed")
_LOAD_KINDS = ("load", "return", "correction")
_LOAD_ANSWERS = ("correct", "not_correct")
_CASE_KINDS = (
    "van_short",
    "van_over",
    "load_disputed",
    "delivered_unrecorded",
    "transfer_short",
    "transfer_over",
    "warehouse_short",
    "warehouse_over",
)
_CASE_STATUSES = ("open", "decided", "superseded")
_CASE_DECISIONS = {
    "van_short": ("found", "counting_error", "charge", "write_off", "superseded"),
    "van_over": ("found", "load_not_recorded", "counting_error", "superseded"),
    "load_disputed": ("recorded_right", "corrected"),
    "delivered_unrecorded": ("load_not_recorded", "not_company_stock"),
    "transfer_short": ("back_to_sender", "receiver_has_them", "write_off"),
    "transfer_over": ("corrected", "counting_error"),
    "warehouse_short": ("found", "counting_error", "write_off"),
    "warehouse_over": ("found", "counting_error"),
}
_TRANSFER_STATUSES = ("pending", "received", "different", "rejected", "cancelled")

# In drop order: a table before every table it references (vans last).
_NEW_TABLES = (
    "stock_movements",
    "stock_transfer_lines",
    "stock_loads",
    "stock_cases",
    "stock_count_lines",
    "stock_counts",
    "stock_transfers",
    "stock_holdings",
    "product_offer_dismissals",
    "vehicles",
)


def _quoted(values):
    return ", ".join(f"'{v}'" for v in values)


def _decision_check():
    arms = " OR ".join(f"(kind = '{kind}' AND decision IN ({_quoted(ds)}))" for kind, ds in _CASE_DECISIONS.items())
    return f"decision IS NULL OR {arms}"


def _fk(table, column, target, *, nullable=True):
    return sa.Column(
        column, sa.Integer(), sa.ForeignKey(f"{target}.id", name=f"fk_{table}_{column}"), nullable=nullable
    )


def _stamps():
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def _false():
    return sa.text("false")


def upgrade():
    # -- Task 1's columns: the product's kind, cash-only and add-on flags, and a size an accessory does not have.
    op.add_column("product_categories", sa.Column("kind", sa.String(20), nullable=False, server_default="water"))
    op.create_check_constraint(
        "ck_product_categories_kind", "product_categories", f"kind IN ({_quoted(_CATEGORY_KINDS)})"
    )
    op.add_column("products", sa.Column("cash_only", sa.Boolean(), nullable=False, server_default=_false()))
    op.add_column("products", sa.Column("suggest_at_checkout", sa.Boolean(), nullable=False, server_default=_false()))
    op.alter_column(
        "products", "size", existing_type=postgresql.ENUM("5L", "10L", "19L", name="product_size_enum"), nullable=True
    )
    op.create_table(
        "product_offer_dismissals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("user_id", "product_id", name="uq_product_offer_dismissals_user_product"),
    )
    op.create_index("ix_product_offer_dismissals_user_id", "product_offer_dismissals", ["user_id"])
    op.create_index("ix_product_offer_dismissals_product_id", "product_offer_dismissals", ["product_id"])

    # -- Vans, and the trip's van.
    op.create_table(
        "vehicles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("plate_number", sa.String(20), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        _fk("vehicles", "created_by_user_id", "users"),
        *_stamps(),
        sa.UniqueConstraint("name", name="uq_vehicles_name"),
    )
    op.create_index(
        "uq_vehicles_plate_number",
        "vehicles",
        ["plate_number"],
        unique=True,
        postgresql_where=sa.text("plate_number IS NOT NULL"),
    )
    op.add_column("driver_bottle_sessions", sa.Column("vehicle_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_driver_bottle_sessions_vehicle_id", "driver_bottle_sessions", "vehicles", ["vehicle_id"], ["id"]
    )
    op.create_index("ix_driver_bottle_sessions_vehicle_started", "driver_bottle_sessions", ["vehicle_id", "started_at"])
    op.create_index(
        "uq_driver_bottle_sessions_open_vehicle",
        "driver_bottle_sessions",
        ["vehicle_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open' AND reopened_at IS NULL AND vehicle_id IS NOT NULL"),
    )

    # -- Balances.
    op.create_table(
        "stock_holdings",
        sa.Column("id", sa.Integer(), primary_key=True),
        _fk("stock_holdings", "product_id", "products", nullable=False),
        sa.Column("place", sa.String(16), nullable=False),
        _fk("stock_holdings", "vehicle_id", "vehicles"),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default=sa.text("0")),
        *_stamps(),
        sa.CheckConstraint("quantity >= 0", name="ck_stock_holdings_quantity_nonneg"),
        sa.CheckConstraint(f"place IN ({_quoted(_HOLDING_PLACES)})", name="ck_stock_holdings_place"),
        sa.CheckConstraint("(place = 'vehicle') = (vehicle_id IS NOT NULL)", name="ck_stock_holdings_vehicle_place"),
    )
    op.create_index(
        "uq_stock_holdings_warehouse_product",
        "stock_holdings",
        ["product_id"],
        unique=True,
        postgresql_where=sa.text("place = 'warehouse'"),
    )
    op.create_index(
        "uq_stock_holdings_vehicle_product",
        "stock_holdings",
        ["vehicle_id", "product_id"],
        unique=True,
        postgresql_where=sa.text("place = 'vehicle'"),
    )

    # -- Transfers.
    op.create_table(
        "stock_transfers",
        sa.Column("id", sa.Integer(), primary_key=True),
        _fk("stock_transfers", "from_vehicle_id", "vehicles", nullable=False),
        _fk("stock_transfers", "sender_user_id", "users", nullable=False),
        _fk("stock_transfers", "receiver_user_id", "users", nullable=False),
        _fk("stock_transfers", "to_vehicle_id", "vehicles"),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("alert_sent_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
        sa.CheckConstraint(f"status IN ({_quoted(_TRANSFER_STATUSES)})", name="ck_stock_transfers_status"),
    )
    op.create_index("ix_stock_transfers_status_sent", "stock_transfers", ["status", "sent_at"])
    op.create_table(
        "stock_transfer_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        _fk("stock_transfer_lines", "transfer_id", "stock_transfers", nullable=False),
        _fk("stock_transfer_lines", "product_id", "products", nullable=False),
        sa.Column("sent", sa.Integer(), nullable=False),
        sa.Column("counted", sa.Integer(), nullable=True),
        sa.UniqueConstraint("transfer_id", "product_id", name="uq_stock_transfer_lines_transfer_product"),
        sa.CheckConstraint("sent > 0", name="ck_stock_transfer_lines_sent_positive"),
        sa.CheckConstraint("counted IS NULL OR counted >= 0", name="ck_stock_transfer_lines_counted_nonneg"),
    )

    # -- Counts, cases and loads point at each other: counts first, then cases, then loads; the counts' and the cases'
    # load_id FKs come last, once stock_loads exists.
    op.create_table(
        "stock_counts",
        sa.Column("id", sa.Integer(), primary_key=True),
        _fk("stock_counts", "vehicle_id", "vehicles"),
        sa.Column("kind", sa.String(16), nullable=False),
        _fk("stock_counts", "counter_user_id", "users", nullable=False),
        _fk("stock_counts", "answering_driver_id", "users"),
        _fk("stock_counts", "incoming_driver_id", "users"),
        _fk("stock_counts", "incoming_session_id", "driver_bottle_sessions"),
        sa.Column("counted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answer", sa.String(16), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        _fk("stock_counts", "recount_of_id", "stock_counts"),
        sa.Column("recount_pending", sa.Boolean(), nullable=False, server_default=_false()),
        sa.Column("flagged_self", sa.Boolean(), nullable=False, server_default=_false()),
        sa.Column("load_id", sa.Integer(), nullable=True),
        *_stamps(),
        sa.CheckConstraint(f"kind IN ({_quoted(_COUNT_KINDS)})", name="ck_stock_counts_kind"),
        sa.CheckConstraint(f"answer IN ({_quoted(_COUNT_ANSWERS)})", name="ck_stock_counts_answer"),
        sa.CheckConstraint("(answer IS NULL) = (answered_at IS NULL)", name="ck_stock_counts_answered"),
    )
    op.create_index("ix_stock_counts_vehicle_counted", "stock_counts", ["vehicle_id", "counted_at"])
    op.create_table(
        "stock_count_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        _fk("stock_count_lines", "count_id", "stock_counts", nullable=False),
        _fk("stock_count_lines", "product_id", "products", nullable=False),
        sa.Column("expected", sa.Integer(), nullable=False),
        sa.Column("counted", sa.Integer(), nullable=False),
        sa.UniqueConstraint("count_id", "product_id", name="uq_stock_count_lines_count_product"),
        sa.CheckConstraint("expected >= 0", name="ck_stock_count_lines_expected_nonneg"),
        sa.CheckConstraint("counted >= 0", name="ck_stock_count_lines_counted_nonneg"),
    )
    op.create_table(
        "stock_cases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(24), nullable=False),
        _fk("stock_cases", "product_id", "products", nullable=False),
        _fk("stock_cases", "vehicle_id", "vehicles"),
        _fk("stock_cases", "driver_id", "users"),
        _fk("stock_cases", "second_driver_id", "users"),
        _fk("stock_cases", "opened_by_user_id", "users"),
        _fk("stock_cases", "count_id", "stock_counts"),
        _fk("stock_cases", "transfer_id", "stock_transfers"),
        _fk("stock_cases", "order_id", "orders"),
        sa.Column("load_id", sa.Integer(), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("charge_deadline", sa.Date(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("explained_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("second_explanation", sa.Text(), nullable=True),
        sa.Column("second_explained_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("witness_note", sa.Text(), nullable=True),
        sa.Column("decision", sa.String(24), nullable=True),
        sa.Column("charge_amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("decision_reason", sa.String(32), nullable=True),
        _fk("stock_cases", "decided_by_user_id", "users"),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("flagged_self", sa.Boolean(), nullable=False, server_default=_false()),
        sa.Column("notes", sa.Text(), nullable=True),
        *_stamps(),
        sa.CheckConstraint(f"kind IN ({_quoted(_CASE_KINDS)})", name="ck_stock_cases_kind"),
        sa.CheckConstraint(f"status IN ({_quoted(_CASE_STATUSES)})", name="ck_stock_cases_status"),
        sa.CheckConstraint("quantity > 0", name="ck_stock_cases_quantity_positive"),
        sa.CheckConstraint(_decision_check(), name="ck_stock_cases_decision_kind"),
    )
    op.create_index("ix_stock_cases_status_vehicle", "stock_cases", ["status", "vehicle_id"])
    op.create_index("ix_stock_cases_transfer", "stock_cases", ["transfer_id"])
    op.create_index("ix_stock_cases_load", "stock_cases", ["load_id"])
    op.create_table(
        "stock_loads",
        sa.Column("id", sa.Integer(), primary_key=True),
        _fk("stock_loads", "vehicle_id", "vehicles", nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        _fk("stock_loads", "actor_user_id", "users", nullable=False),
        _fk("stock_loads", "accountable_driver_id", "users"),
        _fk("stock_loads", "count_id", "stock_counts"),
        _fk("stock_loads", "case_id", "stock_cases"),
        sa.Column("answer", sa.String(16), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("flagged", sa.Boolean(), nullable=False, server_default=_false()),
        *_stamps(),
        sa.CheckConstraint(f"kind IN ({_quoted(_LOAD_KINDS)})", name="ck_stock_loads_kind"),
        sa.CheckConstraint(f"answer IN ({_quoted(_LOAD_ANSWERS)})", name="ck_stock_loads_answer"),
        sa.CheckConstraint("(answer IS NULL) = (answered_at IS NULL)", name="ck_stock_loads_answered"),
    )
    op.create_index("ix_stock_loads_vehicle_created", "stock_loads", ["vehicle_id", "created_at"])
    op.create_foreign_key("fk_stock_counts_load_id", "stock_counts", "stock_loads", ["load_id"], ["id"])
    op.create_foreign_key("fk_stock_cases_load_id", "stock_cases", "stock_loads", ["load_id"], ["id"])

    # -- The append-only log.
    op.create_table(
        "stock_movements",
        sa.Column("id", sa.Integer(), primary_key=True),
        _fk("stock_movements", "product_id", "products", nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("movement_type", sa.String(24), nullable=False),
        sa.Column("from_place", sa.String(16), nullable=False),
        _fk("stock_movements", "from_vehicle_id", "vehicles"),
        sa.Column("to_place", sa.String(16), nullable=False),
        _fk("stock_movements", "to_vehicle_id", "vehicles"),
        _fk("stock_movements", "accountable_driver_id", "users"),
        _fk("stock_movements", "delivering_driver_id", "users"),
        _fk("stock_movements", "order_id", "orders"),
        _fk("stock_movements", "delivery_id", "deliveries"),
        _fk("stock_movements", "count_id", "stock_counts"),
        _fk("stock_movements", "case_id", "stock_cases"),
        _fk("stock_movements", "transfer_id", "stock_transfers"),
        _fk("stock_movements", "load_id", "stock_loads"),
        _fk("stock_movements", "reverses_movement_id", "stock_movements"),
        _fk("stock_movements", "actor_user_id", "users"),
        sa.Column("flagged_self", sa.Boolean(), nullable=False, server_default=_false()),
        sa.Column("reason", sa.String(255), nullable=True),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("idempotency_key", name="uq_stock_movements_idempotency_key"),
        sa.CheckConstraint("quantity > 0", name="ck_stock_movements_quantity_positive"),
        sa.CheckConstraint(f"movement_type IN ({_quoted(_MOVEMENT_TYPES)})", name="ck_stock_movements_type"),
        sa.CheckConstraint(f"from_place IN ({_quoted(_PLACES)})", name="ck_stock_movements_from_place"),
        sa.CheckConstraint(f"to_place IN ({_quoted(_PLACES)})", name="ck_stock_movements_to_place"),
    )
    op.create_index("ix_stock_movements_product_occurred", "stock_movements", ["product_id", "occurred_at"])
    op.create_index("ix_stock_movements_order", "stock_movements", ["order_id"])
    op.create_index("ix_stock_movements_case", "stock_movements", ["case_id"])


def _refuse_while_data_exists(bind):
    counts = {table: bind.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar() for table in _NEW_TABLES}
    counts["driver_bottle_sessions with a van"] = bind.execute(
        sa.text("SELECT count(*) FROM driver_bottle_sessions WHERE vehicle_id IS NOT NULL")
    ).scalar()
    counts["accessory categories"] = bind.execute(
        sa.text("SELECT count(*) FROM product_categories WHERE kind <> 'water'")
    ).scalar()
    counts["products without a size"] = bind.execute(
        sa.text("SELECT count(*) FROM products WHERE size IS NULL")
    ).scalar()
    # The two flags this revision adds: the code it rolls back to sells a cash-only product on Click.
    counts["products with Cash only"] = bind.execute(sa.text("SELECT count(*) FROM products WHERE cash_only")).scalar()
    counts["products with Suggest at checkout"] = bind.execute(
        sa.text("SELECT count(*) FROM products WHERE suggest_at_checkout")
    ).scalar()
    held = {name: n for name, n in counts.items() if n}
    if held:
        raise RuntimeError(
            f"Refusing to downgrade: {held} would be lost, and the code this rolls back to knows nothing about "
            "them. Export them and delete the rows first."
        )


def downgrade():
    _refuse_while_data_exists(op.get_bind())
    op.drop_constraint("fk_stock_cases_load_id", "stock_cases", type_="foreignkey")
    op.drop_constraint("fk_stock_counts_load_id", "stock_counts", type_="foreignkey")
    op.drop_index("uq_driver_bottle_sessions_open_vehicle", table_name="driver_bottle_sessions")
    op.drop_index("ix_driver_bottle_sessions_vehicle_started", table_name="driver_bottle_sessions")
    op.drop_constraint("fk_driver_bottle_sessions_vehicle_id", "driver_bottle_sessions", type_="foreignkey")
    op.drop_column("driver_bottle_sessions", "vehicle_id")
    for table in _NEW_TABLES:
        op.drop_table(table)
    op.alter_column(
        "products", "size", existing_type=postgresql.ENUM("5L", "10L", "19L", name="product_size_enum"), nullable=False
    )
    op.drop_column("products", "suggest_at_checkout")
    op.drop_column("products", "cash_only")
    op.drop_constraint("ck_product_categories_kind", "product_categories", type_="check")
    op.drop_column("product_categories", "kind")
