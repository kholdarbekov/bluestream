"""Postgres-only guarantees of migration 4e7a1c9b2d63 (accessories and van stock).

Runs the real migration on a throwaway database and asserts each constraint BY NAME. Each probe row breaks
exactly ONE check: Postgres reports the first failing CHECK in alphabetical order of name.
"""

import itertools
from datetime import UTC, datetime
from importlib import import_module

import pytest
from sqlalchemy import CheckConstraint, text
from sqlalchemy.exc import IntegrityError

from business_app.models.bottle import DriverBottleSession
from business_app.models.product import ProductCategory
from business_app.models.user import User
from business_app.models.van_stock import (
    StockCase,
    StockCount,
    StockCountLine,
    StockHolding,
    StockLoad,
    StockMovement,
    StockTransfer,
    StockTransferLine,
)
from business_app.models.vehicle import Vehicle
from shared.enums import (
    STOCK_CASE_DECISIONS,
    DriverBottleSessionStatus,
    StockCaseKind,
    StockMovementType,
    StockPlace,
)
from tests.integration._van_stock_helpers import make_accessory
from tests.integration.test_sales_agent_pg_constraints import (
    _constraint_def,
    _rollback_on_named_integrity,
)

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 19, 7, 0, tzinfo=UTC)
_phones = itertools.count(900000801)
_keys = itertools.count(1)
MODELS = (
    StockHolding,
    StockLoad,
    StockCount,
    StockCountLine,
    StockCase,
    StockTransfer,
    StockTransferLine,
    StockMovement,
)


def _load_migration():
    return import_module("business_app.migrations.versions.20261119_1300_accessories_van_stock")


def _user(pg_db):
    user = User(phone=f"+998{next(_phones)}", password_hash="not-a-real-hash", first_name="Aziz")
    pg_db.session.add(user)
    pg_db.session.commit()
    return user


def _van(pg_db, **values):
    van = Vehicle(name=values.pop("name", f"Damas {next(_keys)}"), **values)
    pg_db.session.add(van)
    pg_db.session.commit()
    return van


def _trip(user, van, **values):
    return DriverBottleSession(
        session_ref=f"PG-TRIP-{next(_keys)}",
        driver_user_id=user.id,
        vehicle_id=van.id,
        status=values.pop("status", DriverBottleSessionStatus.OPEN),
        started_at=NOW,
        **values,
    )


def test_the_migrations_frozen_tuples_match_the_shared_ones():
    from shared.enums import (
        StockCaseStatus,
        StockCountAnswer,
        StockCountKind,
        StockLoadAnswer,
        StockLoadKind,
        StockTransferStatus,
        ProductCategoryKind,
    )

    def values(enum_cls):
        return tuple(member.value for member in enum_cls)

    m = _load_migration()
    assert m._CASE_DECISIONS == {k: tuple(v) for k, v in STOCK_CASE_DECISIONS.items()}
    assert m._MOVEMENT_TYPES == values(StockMovementType)
    assert m._PLACES == values(StockPlace)
    assert m._CASE_KINDS == values(StockCaseKind)
    assert m._CASE_STATUSES == values(StockCaseStatus)
    assert m._COUNT_KINDS == values(StockCountKind)
    assert m._COUNT_ANSWERS == values(StockCountAnswer)
    assert m._LOAD_KINDS == values(StockLoadKind)
    assert m._LOAD_ANSWERS == values(StockLoadAnswer)
    assert m._TRANSFER_STATUSES == values(StockTransferStatus)
    assert m._CATEGORY_KINDS == values(ProductCategoryKind)


def test_the_migration_chains_on_the_ten_litre_head():
    assert _load_migration().down_revision == "9c4e2a7d1b58"


@pytest.mark.parametrize("model", MODELS + (ProductCategory,))
def test_the_models_check_text_is_the_migrations_check_text(pg_db, model):
    """The CHECK text lives twice (the model, the frozen migration). Render the model's text in Postgres on a
    column-for-column copy of the migrated table and compare it with what the migration created."""
    table = model.__table__.name
    checks = [c for c in model.__table__.constraints if isinstance(c, CheckConstraint)]
    migrated = {
        name
        for (name,) in pg_db.session.execute(
            text("SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:t)::oid AND contype = 'c'"),
            {"t": table},
        )
    }
    assert {c.name for c in checks} == migrated and checks
    scratch = f"parity_{table}"
    connection = pg_db.session.connection()
    connection.exec_driver_sql(f"CREATE TEMP TABLE {scratch} (LIKE {table})")
    for check in checks:
        connection.exec_driver_sql(f"ALTER TABLE {scratch} ADD CONSTRAINT {check.name} CHECK ({check.sqltext})")
        assert _constraint_def(pg_db, scratch, check.name) == _constraint_def(pg_db, table, check.name), check.name
    pg_db.session.rollback()


def _holding(**values):
    return StockHolding(**values)


@pytest.mark.parametrize(
    "table, row, constraint",
    [
        ("stock_holdings", {"place": "warehouse", "quantity": -1}, "ck_stock_holdings_quantity_nonneg"),
        ("stock_holdings", {"place": "vehicle", "vehicle_id": None, "quantity": 1}, "ck_stock_holdings_vehicle_place"),
        (
            "stock_holdings",
            {"place": "warehouse", "vehicle_id": "VAN", "quantity": 1},
            "ck_stock_holdings_vehicle_place",
        ),
        ("stock_holdings", {"place": "transit", "quantity": 1}, "ck_stock_holdings_place"),
        ("stock_movements", {"quantity": 0}, "ck_stock_movements_quantity_positive"),
        ("stock_movements", {"movement_type": "gift"}, "ck_stock_movements_type"),
        ("stock_movements", {"from_place": "moon"}, "ck_stock_movements_from_place"),
        ("stock_movements", {"to_place": "moon"}, "ck_stock_movements_to_place"),
        ("stock_cases", {"kind": "warehouse_short", "decision": "charge"}, "ck_stock_cases_decision_kind"),
        ("stock_cases", {"kind": "transfer_over", "decision": "superseded"}, "ck_stock_cases_decision_kind"),
        ("stock_cases", {"kind": "van_over", "decision": "charge"}, "ck_stock_cases_decision_kind"),
        ("stock_cases", {"kind": "load_disputed", "decision": "found"}, "ck_stock_cases_decision_kind"),
        ("stock_cases", {"kind": "mystery"}, "ck_stock_cases_kind"),
        ("stock_cases", {"status": "lost"}, "ck_stock_cases_status"),
        ("stock_cases", {"quantity": 0}, "ck_stock_cases_quantity_positive"),
        ("stock_loads", {"kind": "gift"}, "ck_stock_loads_kind"),
        ("stock_loads", {"answer": "maybe", "answered_at": NOW}, "ck_stock_loads_answer"),
        ("stock_loads", {"answer": "correct"}, "ck_stock_loads_answered"),
        ("stock_counts", {"kind": "gift"}, "ck_stock_counts_kind"),
        ("stock_counts", {"answer": "maybe", "answered_at": NOW}, "ck_stock_counts_answer"),
        ("stock_counts", {"answered_at": NOW}, "ck_stock_counts_answered"),
        ("stock_transfers", {"status": "lost"}, "ck_stock_transfers_status"),
        ("stock_transfer_lines", {"sent": 0}, "ck_stock_transfer_lines_sent_positive"),
        ("stock_transfer_lines", {"counted": -1}, "ck_stock_transfer_lines_counted_nonneg"),
        ("stock_count_lines", {"expected": -1}, "ck_stock_count_lines_expected_nonneg"),
        ("stock_count_lines", {"counted": -1}, "ck_stock_count_lines_counted_nonneg"),
    ],
)
def test_each_invalid_shape_is_refused_by_its_named_constraint(pg_db, table, row, constraint):
    user = _user(pg_db)
    van = _van(pg_db)
    pump = make_accessory(pg_db)
    pg_db.session.add(count := StockCount(vehicle_id=van.id, kind="office", counter_user_id=user.id, counted_at=NOW))
    pg_db.session.add(
        transfer := StockTransfer(
            from_vehicle_id=van.id, sender_user_id=user.id, receiver_user_id=user.id, status="pending", sent_at=NOW
        )
    )
    pg_db.session.commit()
    row = {k: (van.id if v == "VAN" else v) for k, v in row.items()}
    valid = {
        "stock_holdings": dict(product_id=pump.id, place="warehouse", quantity=1),
        "stock_movements": dict(
            product_id=pump.id,
            quantity=1,
            movement_type="receipt",
            from_place="outside",
            to_place="warehouse",
            idempotency_key=f"pg-key-{next(_keys)}",
        ),
        "stock_cases": dict(product_id=pump.id, kind="van_short", quantity=1, status="open"),
        "stock_loads": dict(vehicle_id=van.id, kind="load", actor_user_id=user.id),
        "stock_counts": dict(vehicle_id=van.id, kind="office", counter_user_id=user.id, counted_at=NOW),
        "stock_transfers": dict(
            from_vehicle_id=van.id, sender_user_id=user.id, receiver_user_id=user.id, status="pending", sent_at=NOW
        ),
        "stock_transfer_lines": dict(transfer_id=transfer.id, product_id=pump.id, sent=1),
        "stock_count_lines": dict(count_id=count.id, product_id=pump.id, expected=1, counted=1),
    }[table]
    model = {m.__table__.name: m for m in MODELS}[table]
    _rollback_on_named_integrity(pg_db, model(**{**valid, **row}), constraint)


def test_every_valid_decision_for_its_kind_is_accepted(pg_db):
    pump = make_accessory(pg_db)
    for kind, decisions in STOCK_CASE_DECISIONS.items():
        for decision in decisions:
            pg_db.session.add(StockCase(product_id=pump.id, kind=kind, quantity=1, status="open", decision=decision))
    pg_db.session.add(StockCase(product_id=pump.id, kind=StockCaseKind.VAN_SHORT.value, quantity=1, status="open"))
    pg_db.session.commit()
    assert StockCase.query.count() == sum(len(d) for d in STOCK_CASE_DECISIONS.values()) + 1


def test_one_open_trip_per_van(pg_db):
    first, second, third = _user(pg_db), _user(pg_db), _user(pg_db)
    van, other_van = _van(pg_db), _van(pg_db)
    pg_db.session.add(_trip(first, van))
    pg_db.session.commit()
    pg_db.session.add(_trip(second, other_van))  # another van: fine
    pg_db.session.commit()
    _rollback_on_named_integrity(pg_db, _trip(third, van), "uq_driver_bottle_sessions_open_vehicle")
    pg_db.session.add(_trip(third, van, status=DriverBottleSessionStatus.CLOSED))  # a closed one: fine
    pg_db.session.commit()
    # a reopened trip (reopened_at set) carries no van for stock, so it does not hold the van
    pg_db.session.add(_trip(third, van, reopened_at=NOW))
    pg_db.session.commit()


def test_a_trip_without_a_van_is_never_held_against_another(pg_db):
    one, two = _user(pg_db), _user(pg_db)
    for user in (one, two):
        trip = _trip(user, _van(pg_db))
        trip.vehicle_id = None
        pg_db.session.add(trip)
    pg_db.session.commit()


def test_plates_are_unique_only_when_set(pg_db):
    _van(pg_db, plate_number=None)
    _van(pg_db, plate_number=None)
    _van(pg_db, plate_number="01A123BC")
    with pytest.raises(IntegrityError) as refused:
        _van(pg_db, plate_number="01A123BC")
    assert refused.value.orig.diag.constraint_name == "uq_vehicles_plate_number"
    pg_db.session.rollback()


def test_a_vans_name_is_unique(pg_db):
    _van(pg_db, name="Damas 1")
    with pytest.raises(IntegrityError) as refused:
        _van(pg_db, name="Damas 1")
    assert refused.value.orig.diag.constraint_name == "uq_vehicles_name"
    pg_db.session.rollback()


def test_one_warehouse_balance_per_product_and_one_per_van(pg_db):
    pump = make_accessory(pg_db)
    van = _van(pg_db)
    pg_db.session.add_all(
        [
            StockHolding(product_id=pump.id, place="warehouse", quantity=1),
            StockHolding(product_id=pump.id, place="vehicle", vehicle_id=van.id, quantity=1),
        ]
    )
    pg_db.session.commit()
    _rollback_on_named_integrity(
        pg_db, StockHolding(product_id=pump.id, place="warehouse", quantity=2), "uq_stock_holdings_warehouse_product"
    )
    _rollback_on_named_integrity(
        pg_db,
        StockHolding(product_id=pump.id, place="vehicle", vehicle_id=van.id, quantity=2),
        "uq_stock_holdings_vehicle_product",
    )


def test_a_movements_idempotency_key_is_unique(pg_db):
    pump = make_accessory(pg_db)
    fields = dict(product_id=pump.id, quantity=1, movement_type="receipt", from_place="outside", to_place="warehouse")
    pg_db.session.add(StockMovement(idempotency_key="receipt:1", **fields))
    pg_db.session.commit()
    _rollback_on_named_integrity(
        pg_db, StockMovement(idempotency_key="receipt:1", **fields), "uq_stock_movements_idempotency_key"
    )


def test_a_count_holds_one_line_per_product(pg_db):
    user = _user(pg_db)
    pump = make_accessory(pg_db)
    count = StockCount(vehicle_id=None, kind="office", counter_user_id=user.id, counted_at=NOW)
    pg_db.session.add(count)
    pg_db.session.commit()
    pg_db.session.add(StockCountLine(count_id=count.id, product_id=pump.id, expected=1, counted=1))
    pg_db.session.commit()
    _rollback_on_named_integrity(
        pg_db,
        StockCountLine(count_id=count.id, product_id=pump.id, expected=2, counted=2),
        "uq_stock_count_lines_count_product",
    )


def test_timestamps_come_from_the_one_clock_not_the_database(pg_db):
    van = _van(pg_db)
    assert van.created_at.tzinfo is not None and van.updated_at.tzinfo is not None
    columns = dict(
        pg_db.session.execute(
            text(
                "SELECT table_name || '.' || column_name, column_default FROM information_schema.columns "
                "WHERE table_name IN ('vehicles','stock_holdings','stock_loads','stock_counts','stock_cases',"
                "'stock_transfers','stock_movements') AND column_name IN ('created_at','updated_at','occurred_at',"
                "'counted_at','discovered_at','sent_at')"
            )
        ).all()
    )
    assert columns and not {name for name, default in columns.items() if default}


def test_the_trip_table_gains_a_nullable_van_and_existing_trips_stay_null(pg_db):
    row = pg_db.session.execute(
        text(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'driver_bottle_sessions' AND column_name = 'vehicle_id'"
        )
    ).scalar()
    assert row == "YES"
    indexes = dict(
        pg_db.session.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'driver_bottle_sessions'")
        ).all()
    )
    assert "(vehicle_id, started_at)" in indexes["ix_driver_bottle_sessions_vehicle_started"]
    assert "reopened_at IS NULL" in indexes["uq_driver_bottle_sessions_open_vehicle"]


def test_task_ones_columns_are_in_the_schema(pg_db):
    cols = {
        (t, c): (null, default)
        for t, c, null, default in pg_db.session.execute(
            text(
                "SELECT table_name, column_name, is_nullable, column_default FROM information_schema.columns "
                "WHERE (table_name, column_name) IN (('product_categories','kind'),('products','cash_only'),"
                "('products','suggest_at_checkout'),('products','size'))"
            )
        )
    }
    assert cols[("product_categories", "kind")][0] == "NO" and "water" in cols[("product_categories", "kind")][1]
    assert cols[("products", "cash_only")][0] == "NO"
    assert cols[("products", "suggest_at_checkout")][0] == "NO"
    assert cols[("products", "size")][0] == "YES"
    _rollback_on_named_integrity(pg_db, ProductCategory(name="Bad", kind="gadget"), "ck_product_categories_kind")


def test_a_transfer_case_reaches_its_transfer_and_both_explanations(pg_db):
    user = _user(pg_db)
    van, other = _van(pg_db), _van(pg_db)
    pump = make_accessory(pg_db)
    transfer = StockTransfer(
        from_vehicle_id=van.id,
        to_vehicle_id=other.id,
        sender_user_id=user.id,
        receiver_user_id=user.id,
        status="different",
        sent_at=NOW,
    )
    pg_db.session.add(transfer)
    pg_db.session.commit()
    case = StockCase(
        product_id=pump.id,
        kind="transfer_short",
        quantity=1,
        status="open",
        transfer_id=transfer.id,
        driver_id=user.id,
        second_driver_id=user.id,
        explanation="mine",
        explained_at=NOW,
        second_explanation="theirs",
        second_explained_at=NOW,
    )
    pg_db.session.add(case)
    pg_db.session.commit()
    assert StockCase.query.filter_by(transfer_id=transfer.id).one().second_explanation == "theirs"
    _rollback_on_named_integrity(
        pg_db,
        StockCase(product_id=pump.id, kind="transfer_short", quantity=1, status="open", transfer_id=999999),
        "fk_stock_cases_transfer_id",
    )
    indexes = dict(
        pg_db.session.execute(text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'stock_cases'")).all()
    )
    assert "(transfer_id)" in indexes["ix_stock_cases_transfer"]


def test_a_disputed_load_case_reaches_its_load_and_the_load_keeps_no_back_link(pg_db):
    """A "not correct" opens one case per line, each pointing at its load (`stock_cases.load_id`); the link lives
    there only, so `stock_loads` has no `disputed_case_id`."""
    user = _user(pg_db)
    van = _van(pg_db)
    pump = make_accessory(pg_db)
    stock_load = StockLoad(vehicle_id=van.id, kind="load", actor_user_id=user.id)
    pg_db.session.add(stock_load)
    pg_db.session.commit()
    pg_db.session.add(
        StockCase(product_id=pump.id, kind="load_disputed", quantity=2, status="open", load_id=stock_load.id)
    )
    pg_db.session.commit()
    assert StockCase.query.filter_by(load_id=stock_load.id).one().quantity == 2
    _rollback_on_named_integrity(
        pg_db,
        StockCase(product_id=pump.id, kind="load_disputed", quantity=1, status="open", load_id=999999),
        "fk_stock_cases_load_id",
    )
    indexes = dict(
        pg_db.session.execute(text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'stock_cases'")).all()
    )
    assert "(load_id)" in indexes["ix_stock_cases_load"]
    columns = {
        name
        for (name,) in pg_db.session.execute(
            text("SELECT column_name FROM information_schema.columns WHERE table_name = 'stock_loads'")
        )
    }
    assert "disputed_case_id" not in columns


# --------------------------------------------------------------------------- #
# The rollback guard: the old code ignores `cash_only`, so the flags are data the downgrade would lose
# --------------------------------------------------------------------------- #


def test_the_downgrade_refuses_while_a_product_has_cash_only_or_suggest_at_checkout_set(pg_app, pg_db):
    """The columns `cash_only` and `suggest_at_checkout` are dropped by the downgrade, and the code it rolls back to
    sells a cash-only product on Click: while any product has either set the downgrade refuses (and changes nothing).
    Once neither is set it rolls back, and forward again to head (the round trip)."""
    from alembic import command

    from business_app.models.product import Product

    config = pg_app.extensions["migrate"].migrate.get_config()

    def version():
        return pg_db.session.execute(text("SELECT version_num FROM alembic_version")).scalar()

    head = version()
    category = ProductCategory(name="Water", description="w", is_active=True)
    pg_db.session.add(category)
    pg_db.session.flush()
    product = Product(
        name="Water 19L",
        description="d",
        category_id=category.id,
        size="19L",
        volume=19.0,
        volume_unit="L",
        base_price=18000,
        stock_quantity=10,
        is_active=True,
        cash_only=True,
    )
    pg_db.session.add(product)
    pg_db.session.commit()
    product_id = product.id

    def refused_with(flags):
        pg_db.session.execute(
            text("UPDATE products SET cash_only = :cash_only, suggest_at_checkout = :suggest WHERE id = :id"),
            {**flags, "id": product_id},
        )
        pg_db.session.commit()
        pg_db.session.remove()  # alembic migrates on its own connection
        try:
            command.downgrade(config, "9c4e2a7d1b58")
        except RuntimeError as refusal:
            return str(refusal)
        return None

    assert "'products with Cash only': 1" in refused_with({"cash_only": True, "suggest": False})
    assert version() == head
    assert "'products with Suggest at checkout': 1" in refused_with({"cash_only": False, "suggest": True})
    assert version() == head

    assert refused_with({"cash_only": False, "suggest": False}) is None
    assert version() == "9c4e2a7d1b58"
    pg_db.session.remove()
    command.upgrade(config, "head")
    assert version() == head
