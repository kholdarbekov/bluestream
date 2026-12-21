"""The end preview and the end audit (plan 2026-12-21 Phase 3, Task 3; O1c, O5, O10, R1, R2), through
GET /api/v1/admin/corporate/contracts/<id>/end-preview and the edit PUT the Contracts page sends after it."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from business_app import db as _db
from business_app.models.audit import AuditLog
from business_app.models.corporate import (
    CorporateContractStatus,
    CorporateContractTrackingMode,
    CorporatePrepaymentAccount,
    CorporatePrepaymentBalance,
    CorporatePrepaymentEventType,
    CorporatePrepaymentLedger,
)
from business_app.models.order import Order
from business_app.models.product import Product
from business_app.services.corporate_contract_service import CorporateContractService
from shared.enums import EntitySubtype, OrderStatus, PaymentMethod, SubscriptionStatus
from tests.integration.contract_pricing_factory import admin_headers, make_contract, make_workplace
from tests.integration.staff_departure_builders import every_row
from tests.integration.test_contract_address_admin_api import _bank_transfer_subscription
from tests.integration.test_contract_admin_edit_api import _ui_payload, form_start

pytestmark = pytest.mark.integration
BASE = "/api/v1/admin/corporate/contracts"


def _order(user, address, contract, status):
    order = Order(
        order_number=f"EP-{uuid4().hex[:8]}",
        user_id=user.id,
        status=status,
        subtotal=Decimal("30000"),
        total_amount=Decimal("30000"),
        delivery_address_id=address.id,
        contract_id=contract.id,
        payment_method=PaymentMethod.BUSINESS_ACCOUNT,
        order_source="admin",
    )
    _db.session.add(order)
    _db.session.flush()
    return order


def _reserve(contract, order, product, units):
    row = CorporatePrepaymentLedger(
        contract_id=contract.id,
        account_id=contract.prepayment_account.id,
        product_id=product.id,
        order_id=order.id,
        units=Decimal(units),
        currency="UZS",
        event_type=CorporatePrepaymentEventType.RESERVE,
        idempotency_key=f"reserve:test:{uuid4().hex[:8]}",
    )
    _db.session.add(row)
    _db.session.flush()
    return row


@pytest.fixture
def world(db, sample_product):
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product, prepaid_units=Decimal("21.00"))
    form_start(contract, days_ago=3)
    open_order = _order(user, office, contract, OrderStatus.CONFIRMED)
    delivered = _order(user, office, contract, OrderStatus.DELIVERED)
    open_reserve = _reserve(contract, open_order, sample_product, "2")
    released = _reserve(contract, open_order, sample_product, "1")
    _db.session.add(
        CorporatePrepaymentLedger(
            contract_id=contract.id,
            account_id=contract.prepayment_account.id,
            product_id=sample_product.id,
            order_id=open_order.id,
            units=Decimal("1"),
            currency="UZS",
            event_type=CorporatePrepaymentEventType.RELEASE,
            idempotency_key=f"release:reserve:{released.id}",
        )
    )
    _reserve(contract, delivered, sample_product, "3")  # a delivered order's reserve is not listed
    _db.session.commit()
    subscription = _bank_transfer_subscription(user, sample_product, office)
    subscription.status = SubscriptionStatus.TRIAL  # O10
    _db.session.commit()
    return user, office, contract, open_order, open_reserve, subscription


def _preview(app, admin_user, contract, **params):
    resp = app.test_client().get(
        f"{BASE}/{contract.id}/end-preview", query_string=params, headers=admin_headers(app, admin_user)
    )
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["data"]


def test_the_preview_lists_what_is_open_and_writes_nothing(app, db, world, admin_user, sample_product):
    user, office, contract, open_order, open_reserve, subscription = world
    before = every_row(db)

    data = _preview(app, admin_user, contract, status="terminated")

    assert every_row(db) == before
    assert data == {
        "contract_id": contract.id,
        "ends": True,
        "open_orders": [
            {
                "id": open_order.id,
                "status": "confirmed",
                "payment_method": "business_account",
                "delivery_address_id": office.id,
            }
        ],
        "open_reserves": [
            {"ledger_id": open_reserve.id, "order_id": open_order.id, "product_id": sample_product.id, "units": 2.0}
        ],
        "bound_address_ids": [office.id],
        "bank_transfer_subscriptions": [{"id": subscription.id, "status": "trial", "delivery_address_id": office.id}],
        "prepaid_units": [{"product_id": sample_product.id, "units": 21.0}],
        "debt_units": [],
        "amount_owed": None,
        "amount_credit": None,
    }


def _second_product(product):
    other = Product(
        name="Pure Water 10L",
        category_id=product.category_id,
        size="10L",
        volume=10.0,
        volume_unit="L",
        base_price=Decimal("9000.00"),
        stock_quantity=100,
        is_active=True,
    )
    _db.session.add(other)
    _db.session.flush()
    return other


def test_the_preview_splits_prepaid_units_from_units_taken_on_debt(app, db, admin_user, sample_product):  # F3
    user, _office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product, prepaid_units=Decimal("5.00"))
    in_debt = _second_product(sample_product)
    _db.session.add(
        CorporatePrepaymentBalance(
            account_id=contract.prepayment_account.id,
            product_id=in_debt.id,
            prepaid_units=Decimal("0.00"),
            reserved_units=Decimal("0.00"),
            consumed_units=Decimal("5.00"),
            is_active=True,
        )
    )
    _db.session.commit()

    data = _preview(app, admin_user, contract, status="terminated")

    assert data["prepaid_units"] == [{"product_id": sample_product.id, "units": 5.0}]
    assert data["debt_units"] == [{"product_id": in_debt.id, "units": 5.0}]
    assert (data["amount_owed"], data["amount_credit"]) == (None, None)  # a units contract has no money balance


@pytest.mark.parametrize(
    "outstanding, owed, credit",
    [("12500", 12500.0, None), ("-120000", None, 120000.0), ("0", None, None)],
)
def test_a_money_contract_shows_what_is_owed_or_its_credit(
    app, db, admin_user, sample_product, outstanding, owed, credit
):
    """models/corporate.py: outstanding_amount > 0 = the customer owes us, < 0 = the customer's credit (F3)."""
    user, _office = make_workplace(db, subtype=EntitySubtype.GROCERY_STORE)
    contract, _ = make_contract(db, user, sample_product, tracking_mode=CorporateContractTrackingMode.AMOUNT)
    _db.session.add(
        CorporatePrepaymentAccount(contract_id=contract.id, is_active=True, outstanding_amount=Decimal(outstanding))
    )
    _db.session.commit()

    data = _preview(app, admin_user, contract, status="terminated")

    assert (data["amount_owed"], data["amount_credit"]) == (owed, credit)
    assert (data["prepaid_units"], data["debt_units"]) == ([], [])


@pytest.mark.parametrize(
    "stored, params, ends",
    [
        (("active", True), {"status": "terminated"}, True),
        (("active", True), {"is_active": "false"}, True),
        (("active", True), {"status": "suspended"}, False),
        (("active", True), {}, False),
        (("suspended", True), {"status": "terminated", "is_active": "true"}, True),
        (("terminated", True), {"status": "active"}, False),  # reactivation is not an end
        (("active", False), {"status": "terminated"}, False),  # already not live
    ],
)
def test_ends_follows_the_live_rule(app, world, admin_user, stored, params, ends):  # Review Focus 2
    contract = world[2]
    contract.status, contract.is_active = CorporateContractStatus(stored[0]), stored[1]
    _db.session.commit()
    assert _preview(app, admin_user, contract, **params)["ends"] is ends


def test_a_bad_status_is_refused(app, world, admin_user):
    resp = app.test_client().get(
        f"{BASE}/{world[2].id}/end-preview?status=gone", headers=admin_headers(app, admin_user)
    )
    assert resp.status_code == 400 and resp.get_json()["errors"] == ["Invalid contract status"]


def test_a_bad_is_active_is_refused(app, world, admin_user):
    resp = app.test_client().get(
        f"{BASE}/{world[2].id}/end-preview?is_active=maybe", headers=admin_headers(app, admin_user)
    )
    assert resp.status_code == 400 and resp.get_json()["errors"] == ["Invalid boolean value"]


def test_an_unknown_contract_is_not_found(app, db, admin_user):
    resp = app.test_client().get(f"{BASE}/987654/end-preview", headers=admin_headers(app, admin_user))
    assert resp.status_code == 404


def _end_rows(contract):
    return AuditLog.query.filter_by(
        resource_type="corporate_contract", resource_id=str(contract.id), action="corporate_contract_ended"
    ).all()


@pytest.mark.parametrize("sent", [False, "false"])
def test_unticking_contract_is_active_audits_the_end(app, world, admin_user, sent):
    """The page's other way to end a contract. A JSON "false" is read as the preview reads it (E9): the preview
    says `ends`, and the save does end the contract."""
    contract = world[2]
    assert _preview(app, admin_user, contract, is_active=str(sent).lower())["ends"] is True
    resp = app.test_client().put(
        f"{BASE}/{contract.id}", json=_ui_payload(contract, is_active=sent), headers=admin_headers(app, admin_user)
    )
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["data"]["contract"]["is_active"] is False
    [row] = _end_rows(contract)
    assert row.old_values == {"is_active": True} and row.new_values == {"is_active": False}
    assert row.additional_data["open_orders"] == 1


def test_terminating_keeps_the_bindings_and_audits_the_end(app, world, admin_user):  # R1, O6
    user, office, contract, *_ = world
    resp = app.test_client().put(
        f"{BASE}/{contract.id}", json=_ui_payload(contract, status="terminated"), headers=admin_headers(app, admin_user)
    )
    assert resp.status_code == 200, resp.get_json()
    assert CorporateContractService().contract_address_ids(contract.id) == [office.id]
    [row] = _end_rows(contract)
    assert row.old_values == {"status": "active"} and row.new_values == {"status": "terminated"}
    assert {
        k: row.additional_data[k]
        for k in ("open_orders", "open_reserves", "bound_addresses", "bank_transfer_subscriptions")
    } == {"open_orders": 1, "open_reserves": 1, "bound_addresses": 1, "bank_transfer_subscriptions": 1}


def test_an_end_date_in_the_past_is_not_an_end(app, world, admin_user):  # R2, Review Focus 2
    contract = world[2]
    resp = app.test_client().put(
        f"{BASE}/{contract.id}",
        json=_ui_payload(contract, end_date=(datetime.now(UTC) - timedelta(days=1)).date().isoformat()),
        headers=admin_headers(app, admin_user),
    )
    assert resp.status_code == 200, resp.get_json()
    rows = AuditLog.query.filter(
        AuditLog.resource_type == "corporate_contract",
        AuditLog.resource_id == str(contract.id),
        AuditLog.action.in_(("corporate_contract_updated", "corporate_contract_ended")),
    ).all()
    assert [(row.action, row.additional_data["changed_fields"]) for row in rows] == [
        ("corporate_contract_updated", ["end_date"])
    ]


def test_the_addresses_window_counts_trial_subscriptions(app, db, admin_user, sample_product):  # O10
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product, bind=False)
    subscription = _bank_transfer_subscription(user, sample_product, office)
    subscription.status = SubscriptionStatus.TRIAL
    _db.session.commit()
    data = (
        app.test_client()
        .get(f"{BASE}/{contract.id}/addresses", headers=admin_headers(app, admin_user))
        .get_json()["data"]
    )
    assert [s["id"] for s in data["bank_transfer_subscriptions_off_contract"]] == [subscription.id]
