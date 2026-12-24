"""Recording a prepayment, and a personal card transfer with no target order, through the endpoints the admin UI calls.

Owner rule 2026-12-24: delivered debts are paid first, oldest first; only the rest becomes prepayment. The preview the
admin confirms against must describe what the collection then does.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from flask_jwt_extended import create_access_token

from business_app import db as _db
from business_app.models.order import Order
from business_app.models.payment import CashCollectionEvent, Payment
from business_app.services.cash_collection_service import CashCollectionService
from shared.enums import OrderStatus, PaymentMethod, PaymentStatus, UserRole, UserStatus
from tests.unit._scope_money_helpers import link_users, make_user

COLLECTIONS_URL = "/api/v1/admin/staff/cash-reconciliation/collections"
PREVIEW_URL = f"{COLLECTIONS_URL}/preview"
USERS_URL = "/api/v1/admin/users"
WITH_BALANCE_URL = "/api/v1/admin/staff/cash-reconciliation/customers/with-prepayment-balance"

# What the two forms can send as "how it was received" with no order.
ORDERLESS_SOURCES = ["standalone_meeting", "personal_card_transfer"]


def _headers(app, user, role):
    # `manager_or_higher_required` compares the role CLAIM with the row's role, so both are set.
    user.status = UserStatus.ACTIVE.value
    user.role = UserRole(role)
    _db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(user.id), additional_claims={"role": role})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


@pytest.fixture
def headers(app, admin_user, db):
    return _headers(app, admin_user, "admin")


def _order(user, number, total, *, status=OrderStatus.DELIVERED, age_days=0):
    created = datetime.now(UTC) - timedelta(days=age_days)
    order = Order(
        user_id=user.id,
        order_number=number,
        status=status,
        subtotal=Decimal(total),
        delivery_fee=Decimal("0.00"),
        discount_amount=Decimal("0.00"),
        loyalty_discount=Decimal("0.00"),
        total_amount=Decimal(total),
        payment_method=PaymentMethod.CASH,
        created_at=created,
    )
    _db.session.add(order)
    _db.session.flush()
    payment = Payment(
        order_id=order.id,
        user_id=user.id,
        payment_method=PaymentMethod.CASH,
        amount=Decimal(total),
        amount_collected=Decimal("0.00"),
        outstanding_amount=Decimal(total),
        status=PaymentStatus.PENDING,
        currency="UZS",
        payment_id=f"pay-{number}",
        created_at=created,
    )
    _db.session.add(payment)
    _db.session.commit()
    return order, payment


def _body(user, amount, source="personal_card_transfer", **extra):
    return {
        "customer_id": user.id,
        "amount": amount,
        "source": source,
        "notes": "Paid ahead",
        "proof_data": {"channel": "admin_ui_prepayments"},
        **extra,
    }


def _preview(client, headers, user, amount):
    resp = client.post(PREVIEW_URL, json={"customer_id": user.id, "amount": amount}, headers=headers)
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["data"]


def _balance(user):
    return CashCollectionService().get_customer_prepaid_balance(user.id)


@pytest.mark.integration
class TestNewPrepayment:
    @pytest.mark.parametrize("source", ORDERLESS_SOURCES)
    def test_customer_without_orders_gets_the_whole_amount_as_prepayment(
        self, client, db, headers, sample_user, source
    ):
        found = client.get(USERS_URL, query_string={"search": sample_user.phone, "per_page": 20}, headers=headers)
        assert sample_user.id in [u["id"] for u in found.get_json()["data"]["items"]]

        plan = _preview(client, headers, sample_user, 80000)
        assert plan["applied_to_debts"] == 0
        assert plan["debt_allocations"] == []
        assert plan["becomes_prepayment"] == 80000
        assert plan["held_for_upcoming_orders"] == 0

        resp = client.post(COLLECTIONS_URL, json=_body(sample_user, 80000, source), headers=headers)
        assert resp.status_code == 201, resp.get_json()
        assert _balance(sample_user) == Decimal("80000.00")

        listed = client.get(WITH_BALANCE_URL, headers=headers).get_json()["data"]["items"]
        assert [(r["id"], r["available_prepayment_balance"]) for r in listed] == [(sample_user.id, 80000.0)]

    @pytest.mark.parametrize("source", ORDERLESS_SOURCES)
    def test_delivered_debts_are_paid_first_oldest_first(self, client, db, headers, sample_user, source):
        newer, newer_payment = _order(sample_user, "PP-NEW", "30000", age_days=1)
        older, older_payment = _order(sample_user, "PP-OLD", "20000", age_days=5)

        plan = _preview(client, headers, sample_user, 80000)
        assert [(a["order_number"], a["amount"]) for a in plan["debt_allocations"]] == [
            ("PP-OLD", 20000.0),
            ("PP-NEW", 30000.0),
        ]
        assert plan["applied_to_debts"] == 50000
        assert plan["becomes_prepayment"] == 30000

        resp = client.post(COLLECTIONS_URL, json=_body(sample_user, 80000, source), headers=headers)
        assert resp.status_code == 201, resp.get_json()
        for payment in (older_payment, newer_payment):
            assert Payment.query.get(payment.id).outstanding_amount == Decimal("0.00")
        assert _balance(sample_user) == Decimal("30000.00")

    def test_amount_below_the_oldest_debt_leaves_no_prepayment(self, client, db, headers, sample_user):
        _, older = _order(sample_user, "PP-OLD", "20000", age_days=5)
        _, newer = _order(sample_user, "PP-NEW", "30000", age_days=1)

        plan = _preview(client, headers, sample_user, 15000)
        assert [(a["order_number"], a["amount"], a["outstanding_after"]) for a in plan["debt_allocations"]] == [
            ("PP-OLD", 15000.0, 5000.0)
        ]
        assert plan["becomes_prepayment"] == 0

        client.post(COLLECTIONS_URL, json=_body(sample_user, 15000), headers=headers)
        assert Payment.query.get(older.id).outstanding_amount == Decimal("5000.00")
        assert Payment.query.get(newer.id).outstanding_amount == Decimal("30000.00")
        assert _balance(sample_user) == Decimal("0.00")

    def test_upcoming_cash_order_holds_its_share_of_the_prepayment(self, client, db, headers, sample_user):
        _order(sample_user, "PP-UPCOMING", "25000", status=OrderStatus.CONFIRMED)

        plan = _preview(client, headers, sample_user, 80000)
        assert plan["applied_to_debts"] == 0
        assert plan["becomes_prepayment"] == 80000
        assert plan["held_for_upcoming_orders"] == 25000

        client.post(COLLECTIONS_URL, json=_body(sample_user, 80000), headers=headers)
        assert _balance(sample_user) == Decimal("55000.00")

        # What is already held is not offered to the next prepayment again.
        assert _preview(client, headers, sample_user, 10000)["held_for_upcoming_orders"] == 0

    def test_linked_account_debt_is_previewed_and_paid(
        self, client, db, headers, sample_user
    ):
        sibling = make_user(db)
        link_users(db, [sample_user, sibling])
        _, sibling_debt = _order(sibling, "PP-LINKED", "20000")

        plan = _preview(client, headers, sample_user, 50000)
        assert plan["applied_to_debts"] == 20000
        assert plan["becomes_prepayment"] == 30000

        client.post(COLLECTIONS_URL, json=_body(sample_user, 50000), headers=headers)
        assert Payment.query.get(sibling_debt.id).outstanding_amount == Decimal("0.00")
        assert _balance(sample_user) == Decimal("30000.00")

    def test_a_named_order_is_still_paid_before_older_debts(self, client, db, headers, sample_user):
        _, older = _order(sample_user, "PP-OLD", "20000", age_days=5)
        target, target_payment = _order(sample_user, "PP-TARGET", "30000", age_days=1)

        resp = client.post(COLLECTIONS_URL, json=_body(sample_user, 30000, order_id=target.id), headers=headers)
        assert resp.status_code == 201, resp.get_json()
        assert Payment.query.get(target_payment.id).outstanding_amount == Decimal("0.00")
        assert Payment.query.get(older.id).outstanding_amount == Decimal("20000.00")

    def test_the_same_key_twice_records_one_payment(self, client, db, headers, sample_user):
        body = _body(sample_user, 80000, idempotency_key="prepay-key-1")
        first = client.post(COLLECTIONS_URL, json=body, headers=headers).get_json()
        second = client.post(COLLECTIONS_URL, json=body, headers=headers).get_json()
        assert first["data"]["cash_collection_event"]["id"] == second["data"]["cash_collection_event"]["id"]
        assert CashCollectionEvent.query.filter_by(customer_id=sample_user.id).count() == 1
        assert _balance(sample_user) == Decimal("80000.00")

    def test_a_transfer_with_no_order_can_be_corrected_down_to_zero(
        self, client, db, headers, sample_user
    ):
        event_id = client.post(COLLECTIONS_URL, json=_body(sample_user, 80000), headers=headers).get_json()["data"][
            "cash_collection_event"
        ]["id"]
        resp = client.post(
            f"/api/v1/admin/staff/cash-reconciliation/events/{event_id}/adjust",
            json={"new_amount": 0, "reason": "Recorded for the wrong person"},
            headers=headers,
        )
        assert resp.status_code == 200, resp.get_json()
        assert _balance(sample_user) == Decimal("0.00")


@pytest.mark.integration
class TestRefusals:
    def test_a_transfer_with_no_order_must_be_above_zero(self, client, db, headers, sample_user):
        resp = client.post(COLLECTIONS_URL, json=_body(sample_user, 0), headers=headers)
        assert resp.status_code == 400
        assert CashCollectionEvent.query.count() == 0

    def test_a_transfer_still_needs_notes(self, client, db, headers, sample_user):
        resp = client.post(COLLECTIONS_URL, json=_body(sample_user, 1000, notes=""), headers=headers)
        assert resp.status_code == 400
        assert CashCollectionEvent.query.count() == 0

    @pytest.mark.parametrize("amount", [0, -5])
    def test_preview_refuses_an_amount_that_is_not_above_zero(self, client, db, headers, sample_user, amount):
        resp = client.post(PREVIEW_URL, json={"customer_id": sample_user.id, "amount": amount}, headers=headers)
        assert resp.status_code == 400

    @pytest.mark.parametrize("body", [{"amount": 1000}, {"customer_id": 1}])
    def test_preview_names_a_missing_field(self, client, db, headers, body):
        assert client.post(PREVIEW_URL, json=body, headers=headers).status_code == 400

    def test_preview_of_an_unknown_customer_is_404(self, client, db, headers):
        resp = client.post(PREVIEW_URL, json={"customer_id": 999999, "amount": 1000}, headers=headers)
        assert resp.status_code == 404

    def test_preview_writes_nothing(self, client, db, headers, sample_user):
        _, debt = _order(sample_user, "PP-DEBT", "20000")
        _preview(client, headers, sample_user, 50000)
        assert CashCollectionEvent.query.count() == 0
        assert Payment.query.get(debt.id).outstanding_amount == Decimal("20000.00")

    @pytest.mark.parametrize("role,status", [("manager", 200), ("operator", 403), ("customer", 403)])
    def test_preview_is_for_managers_and_admins(self, client, app, db, admin_user, sample_user, role, status):
        resp = client.post(
            PREVIEW_URL,
            json={"customer_id": sample_user.id, "amount": 1000},
            headers=_headers(app, admin_user, role),
        )
        assert resp.status_code == status
