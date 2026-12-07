"""The data half of migration 20261207_1200 (spec 2026-12-07 §6): which contracts are bound, which orders record a
contract. Runs the migration's own `backfill` against the test database."""

import importlib.util
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from business_app.models.corporate import (
    CorporateContractAddress,
    CorporatePrepaymentAccount,
    CorporatePrepaymentEventType,
    CorporatePrepaymentLedger,
)
from business_app.models.order import Order
from business_app.models.user import UserAddress
from shared.enums import CorporateContractTrackingMode, EntitySubtype, OrderStatus, PaymentMethod
from tests.integration.contract_pricing_factory import make_contract, make_workplace
from tests.unit.test_corporate_contract_service import _create_order_with_item

pytestmark = pytest.mark.integration

MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "business_app/migrations/versions/20261207_1200_bind_contracts_to_addresses.py"
)


def _backfill(db):
    spec = importlib.util.spec_from_file_location("bind_contracts_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = module.backfill(db.session.connection())
    db.session.commit()
    db.session.expire_all()
    return result


def _bound(contract):
    return [row.address_id for row in CorporateContractAddress.query.filter_by(contract_id=contract.id)]


def _add_address(db, user, title):
    address = UserAddress(user_id=user.id, title=title, full_address=title, city="Tashkent", latitude=41.3, longitude=69.2)
    db.session.add(address)
    db.session.commit()
    return address


def test_backfill_binds_the_only_address(db, sample_product):
    user, address = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product, bind=False)

    result = _backfill(db)

    assert _bound(contract) == [address.id]
    assert contract.id not in result["unbound_contract_ids"]


def test_backfill_leaves_zero_and_multi_address_contracts_unbound(db, sample_product):
    two, _office = make_workplace(db)
    _add_address(db, two, "Home")
    two_contract, _ = make_contract(db, two, sample_product, bind=False)
    none, only = make_workplace(db)
    db.session.delete(only)
    db.session.commit()
    none_contract, _ = make_contract(db, none, sample_product, bind=False)

    result = _backfill(db)

    assert _bound(two_contract) == [] and _bound(none_contract) == []
    assert {two_contract.id, none_contract.id} <= set(result["unbound_contract_ids"])


def test_backfill_skips_overlapping_contracts(db, sample_product):
    user, _address = make_workplace(db)
    first, _ = make_contract(db, user, sample_product, bind=False)
    second, _ = make_contract(db, user, sample_product, bind=False)

    result = _backfill(db)

    assert _bound(first) == [] and _bound(second) == []
    assert {first.id, second.id} <= set(result["unbound_contract_ids"])


def test_backfill_binds_a_renewal_that_does_not_overlap(db, sample_product):
    user, address = make_workplace(db)
    old, _ = make_contract(db, user, sample_product, bind=False)
    old.start_date = datetime.now(UTC) - timedelta(days=400)
    old.end_date = datetime.now(UTC) - timedelta(days=2)
    db.session.commit()
    new, _ = make_contract(db, user, sample_product, bind=False)

    _backfill(db)

    assert _bound(old) == [address.id] and _bound(new) == [address.id]


def test_backfill_takes_contract_from_ledger_rows(db, sample_product):
    user, _ = make_workplace(db)
    units, row = make_contract(db, user, sample_product, bind=False)
    delivered = _create_order_with_item(user.id, sample_product.id, 2, Decimal("12000.00"), contract_id=units.id,
                                        contract_product_price_id=row.id)
    delivered.status = OrderStatus.DELIVERED
    account = CorporatePrepaymentAccount.query.filter_by(contract_id=units.id).one()
    db.session.add(CorporatePrepaymentLedger(
        contract_id=units.id, account_id=account.id, order_id=delivered.id,
        event_type=CorporatePrepaymentEventType.RESERVE, units=Decimal("2"), idempotency_key=f"r-{delivered.id}"))

    grocer, _ = make_workplace(db, subtype=EntitySubtype.GROCERY_STORE)
    amount, _ = make_contract(db, grocer, sample_product, tracking_mode=CorporateContractTrackingMode.AMOUNT, bind=False)
    grocery_account = CorporatePrepaymentAccount(contract_id=amount.id, is_active=True)
    db.session.add(grocery_account)
    db.session.flush()
    charged = _create_order_with_item(grocer.id, sample_product.id, 2, Decimal("15000.00"),
                                      payment_method=PaymentMethod.CASH)
    charged.status = OrderStatus.DELIVERED
    db.session.add(CorporatePrepaymentLedger(
        contract_id=amount.id, account_id=grocery_account.id, order_id=charged.id,
        event_type=CorporatePrepaymentEventType.CHARGE, amount=Decimal("30000"),
        idempotency_key=f"charge:order:{charged.id}"))
    db.session.commit()

    _backfill(db)

    assert Order.query.get(delivered.id).contract_id == units.id
    assert Order.query.get(charged.id).contract_id == amount.id


def test_backfill_marks_open_orders_from_their_lines(db, sample_product):
    user, _ = make_workplace(db)
    contract, row = make_contract(db, user, sample_product, bind=False)
    cash_at_contract_price = _create_order_with_item(
        user.id, sample_product.id, 2, Decimal("13500.00"), contract_id=contract.id,
        contract_product_price_id=row.id, payment_method=PaymentMethod.CASH)
    cancelled = _create_order_with_item(
        user.id, sample_product.id, 2, Decimal("13500.00"), contract_id=contract.id,
        contract_product_price_id=row.id, payment_method=PaymentMethod.CASH)
    cancelled.status = OrderStatus.CANCELLED

    grocer, _ = make_workplace(db, subtype=EntitySubtype.GROCERY_STORE)
    amount, _ = make_contract(db, grocer, sample_product, tracking_mode=CorporateContractTrackingMode.AMOUNT, bind=False)
    open_grocery = _create_order_with_item(grocer.id, sample_product.id, 2, Decimal("15000.00"),
                                           payment_method=PaymentMethod.CASH)
    delivered_grocery = _create_order_with_item(grocer.id, sample_product.id, 2, Decimal("15000.00"),
                                                payment_method=PaymentMethod.CASH)
    delivered_grocery.status = OrderStatus.DELIVERED
    db.session.commit()

    _backfill(db)

    assert Order.query.get(cash_at_contract_price.id).contract_id == contract.id
    assert Order.query.get(cancelled.id).contract_id is None
    assert Order.query.get(open_grocery.id).contract_id == amount.id
    assert Order.query.get(delivered_grocery.id).contract_id is None
