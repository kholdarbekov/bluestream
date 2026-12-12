"""Every `/delivery/active` row publishes the customer's collectible PRIOR debt (spec 2026-12-11 §1, option A).

The figure is not a new calculation: it is `resolve_collect_scope`'s `amount` / `debt_count` / `scope_type` for the
stop's customer, i.e. exactly what the driver's 💸 Collect screen reads as `collectible_now` from
`GET /api/v1/staff/customers/<id>/cod-statement`. Each test drives BOTH real endpoints the staff bot calls, with a
driver JWT, and asserts the card figure equals the collect figure for an ordinary customer, a single-place customer
and a grocery at a place (which is never widened).
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.delivery import Delivery, DeliveryPerson
from business_app.models.user import User
from business_app.services.cash_collection_service import CashCollectionService
from shared import business_config
from shared.enums import DeliveryStatus, OrderStatus, UserRole, UserType
from tests.unit._scope_money_helpers import (
    delivered_cod_order,
    make_address,
    make_place_group,
    make_user,
)


@pytest.fixture(autouse=True)
def _gate(app, monkeypatch):
    """Both halves of the place gate ON, and the Flask mirror restored afterwards (``app`` is session-scoped)."""
    original = app.config.get("PLACE_COD_COLLECTION_ENABLED")
    app.config["PLACE_COD_COLLECTION_ENABLED"] = True
    monkeypatch.setattr(business_config, "PLACE_COD_COLLECTION_ENABLED", True)
    yield
    app.config["PLACE_COD_COLLECTION_ENABLED"] = original


@pytest.fixture
def http(app):
    """A fresh client per test: the session-scoped ``client`` leaks JWT cookies between tests."""
    return app.test_client()


@pytest.fixture
def driver(db):
    suffix = uuid4().hex[:8]
    user = User(
        email=f"prior-debt-driver-{suffix}@example.com",
        phone=f"+99893{uuid4().int % 10000000:07d}",
        password_hash="x",
        first_name="Prior",
        last_name="Debt",
        user_type=UserType.STAFF,
        role=UserRole.DELIVERY_DRIVER,
        is_verified=True,
    )
    db.session.add(user)
    db.session.commit()
    # No location shared, so `annotate_active_items` makes no maps call.
    db.session.add(
        DeliveryPerson(user_id=user.id, full_name="Prior Debt", phone=user.phone, is_active=True, is_available=True)
    )
    db.session.commit()
    return user


@pytest.fixture
def headers(app, driver):
    with app.app_context():
        token = create_access_token(identity=str(driver.id))
    return {"Authorization": f"Bearer {token}"}


def _assign_stop(db, driver, customer, address, total=Decimal("20000.00")):
    """The stop on the driver's route: the customer's CURRENT, undelivered COD order with its own open payment."""
    order, _ = delivered_cod_order(db, customer, address=address, total=total, status=OrderStatus.CONFIRMED)
    delivery = Delivery(
        order_id=order.id,
        delivery_person_id=driver.id,
        status=DeliveryStatus.ASSIGNED,
        scheduled_date=datetime.now(UTC) + timedelta(hours=1),
        scheduled_time_slot="09:00-12:00",
    )
    db.session.add(delivery)
    db.session.commit()
    return delivery


def _active_rows(http, headers):
    response = http.get("/api/v1/staff/delivery/active", headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["items"]


def _row_for(http, headers, delivery):
    rows = [row for row in _active_rows(http, headers) if row["delivery_id"] == delivery.id]
    assert len(rows) == 1, rows
    return rows[0]


def _collectible_now(http, headers, customer_id):
    """What the driver's 💸 Collect screen offers for this customer (the bot reads `collectible_now`)."""
    response = http.get(f"/api/v1/staff/customers/{customer_id}/cod-statement", headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["collectible_now"]


def _prior_debt(row):
    return (row["customer_prior_debt_amount"], row["customer_prior_debt_count"], row["customer_prior_debt_scope"])


@pytest.mark.unit
class TestPriorDebtOnActiveDeliveryRows:
    def test_card_debt_equals_collect_screen_for_an_ordinary_customer(self, db, http, headers, driver):
        customer = make_user(db)
        home = make_address(db, customer)
        delivered_cod_order(db, customer, address=home, total=Decimal("12000.00"))
        delivered_cod_order(db, customer, address=home, total=Decimal("33000.00"))
        stop = _assign_stop(db, driver, customer, home)

        row = _row_for(http, headers, stop)

        assert _prior_debt(row) == (45000.0, 2, "cluster")
        assert row["customer_prior_debt_amount"] == _collectible_now(http, headers, customer.id)

    def test_card_debt_equals_collect_screen_at_a_single_place(self, db, http, headers, driver):
        # The A6 office: Alice 10 000 at home + 15 000 at office G, Bob 20 000 at office G.
        alice, bob = make_user(db), make_user(db)
        alice_home = make_address(db, alice)
        alice_desk, bob_desk = make_address(db, alice), make_address(db, bob)
        make_place_group(db, alice_desk, bob_desk)
        delivered_cod_order(db, alice, address=alice_home, total=Decimal("10000.00"))
        delivered_cod_order(db, alice, address=alice_desk, total=Decimal("15000.00"))
        delivered_cod_order(db, bob, address=bob_desk, total=Decimal("20000.00"))
        stop = _assign_stop(db, driver, alice, alice_desk)

        row = _row_for(http, headers, stop)

        assert _prior_debt(row) == (45000.0, 3, "place")
        assert row["customer_prior_debt_amount"] == _collectible_now(http, headers, alice.id)

    def test_card_debt_follows_the_place_gate_like_the_collect_screen(self, app, db, http, headers, driver):
        alice, bob = make_user(db), make_user(db)
        alice_desk, bob_desk = make_address(db, alice), make_address(db, bob)
        make_place_group(db, alice_desk, bob_desk)
        delivered_cod_order(db, alice, address=alice_desk, total=Decimal("15000.00"))
        delivered_cod_order(db, bob, address=bob_desk, total=Decimal("20000.00"))
        stop = _assign_stop(db, driver, alice, alice_desk)
        app.config["PLACE_COD_COLLECTION_ENABLED"] = False  # the autouse `_gate` restores it

        row = _row_for(http, headers, stop)

        # Gate off: no place widening on either surface, so Bob's 20 000 is on neither.
        assert _prior_debt(row) == (15000.0, 1, "cluster")
        assert row["customer_prior_debt_amount"] == _collectible_now(http, headers, alice.id)

    def test_card_debt_equals_collect_screen_for_a_grocery_at_a_place(self, db, http, headers, driver):
        # The plaza: grocery `mart` 8 000 at its shop + Alice 10 000 at her office, one grouped place.
        mart, alice = make_user(db, grocery=True), make_user(db)
        shop, office = make_address(db, mart), make_address(db, alice)
        make_place_group(db, shop, office, label="plaza")
        delivered_cod_order(db, mart, address=shop, total=Decimal("8000.00"))
        delivered_cod_order(db, alice, address=office, total=Decimal("10000.00"))
        stop = _assign_stop(db, driver, mart, shop)

        row = _row_for(http, headers, stop)

        # A grocery account is never widened to the place: its own debt only.
        assert _prior_debt(row) == (8000.0, 1, "cluster")
        assert row["customer_prior_debt_amount"] == _collectible_now(http, headers, mart.id)

    def test_current_undelivered_order_is_not_counted(self, db, http, headers, driver):
        customer = make_user(db)
        home = make_address(db, customer)
        delivered_cod_order(db, customer, address=home, total=Decimal("12000.00"))
        stop = _assign_stop(db, driver, customer, home, total=Decimal("50000.00"))

        row = _row_for(http, headers, stop)

        # The stop's own 50 000 is the "To collect now" line, never the prior debt.
        assert row["expected_cash_to_collect"] == 50000.0
        assert _prior_debt(row) == (12000.0, 1, "cluster")

    def test_no_debt_publishes_zero(self, db, http, headers, driver):
        customer = make_user(db)
        home = make_address(db, customer)
        stop = _assign_stop(db, driver, customer, home)

        row = _row_for(http, headers, stop)

        assert _prior_debt(row) == (0.0, 0, "cluster")
        assert row["customer_prior_debt_amount"] == _collectible_now(http, headers, customer.id)

    def test_route_with_two_stops_of_one_customer_computes_once(self, db, http, headers, driver):
        customer = make_user(db)
        home, work = make_address(db, customer), make_address(db, customer)
        delivered_cod_order(db, customer, address=home, total=Decimal("12000.00"))
        first = _assign_stop(db, driver, customer, home)
        second = _assign_stop(db, driver, customer, work)

        real = CashCollectionService.get_cluster_collect_basis
        with patch.object(
            CashCollectionService, "get_cluster_collect_basis", autospec=True, side_effect=real
        ) as spy:
            rows = {row["delivery_id"]: row for row in _active_rows(http, headers)}

        assert [call.args[1] for call in spy.call_args_list] == [customer.id]
        assert _prior_debt(rows[first.id]) == (12000.0, 1, "cluster")
        assert _prior_debt(rows[second.id]) == (12000.0, 1, "cluster")
