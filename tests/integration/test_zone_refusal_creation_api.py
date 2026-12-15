"""Zone refusal at placement (owner decisions 1 and 6, 2026-12-14; plan docs/superpowers/plans/
2026-12-14-zone-refusal-build-plan.md §4.1-§4.6, §4.9, §4.10).

An order is never placed for a saved address the delivery zone refuses (outside TASHKENT_POLYGON, or no map pin), and
nothing is written: no order, payment, line, courtesy claim, corporate ledger row, audit row or Redis stock reservation.
Every creator meets ONE refusal (`geo_validation.order_address_outside_zone_error`, a plain coded 400):

* the customer checkout `POST /api/v1/orders/` (the bot's `source: telegram`, the website's `source: web`) on cash,
  Click and Bank Transfer, answered in the customer envelope (`message`, `data.error_code`);
* the admin create `POST /api/v1/admin/orders` and the customer's "Order again" `POST /api/v1/orders/repeat/<id>`;
* the cash rescue after a payment-provider failure (real Postgres: the one-time rescue mark is NOT used up);
* the operator's phone order `POST /api/v1/staff/operator/orders`, a `@handle_api_exception` route: 400 (never 500)
  with the code at top level;
* the sales agent's visit: `GET /visits/current` hides Order (`outside_delivery_zone`), the quote and the order refuse;
* subscriptions: customer create, address change and its preview (`data.error_code` on the customer routes), admin
  create and edit; billing skips a legacy out-of-zone subscription's delivery with the customer notice and advances.

Addresses are moved outside with a core UPDATE, which the ORM's save-time zone listener never sees: a row saved
before the zone guard existed, or outside a zone made smaller since. Driven through the routes the clients call, with
the bodies they send. Only external I/O is replaced (Celery publishes, the Click link, the route notifications).
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import text

from business_app import redis_client
from business_app.models.audit import AuditLog
from business_app.models.corporate import CorporatePrepaymentLedger
from business_app.models.delivery import Delivery
from business_app.models.order import Order, OrderItem
from business_app.models.payment import Payment
from business_app.models.price_change import PriceCourtesy
from business_app.models.sales import Outlet
from business_app.models.sales_visits import Visit
from business_app.models.subscription import Subscription, SubscriptionLog
from business_app.models.user import UserAddress
from business_app.services import subscription_notices
from business_app.services.order_service import CASH_RESCUE_MARK
from business_app.tasks import subscription_tasks
from business_app.tasks.subscription_tasks import process_daily_subscription_billing
from business_app.utils.geo_validation import ORDER_ADDRESS_OUTSIDE_ZONE_CODE, order_address_outside_zone_message
from shared.enums import EntitySubtype, OrderStatus, PaymentMethod, UserType
from tests.integration.contract_pricing_factory import admin_headers, customer_headers, make_contract, make_workplace
from tests.integration.price_courtesy_builders import person
from tests.integration.sales_route_builders import approved_outlet, start_visit
from tests.integration.test_subscription_action_guards import (  # noqa: F401  (`clock`, `monday`, `web`: fixtures)
    ADMIN_BASE,
    BASE,
    _create,
    _orders,
    _row,
    _state,
    clock,
    monday,
    web,
)
from tests.integration.trip_unit_builders import order_with_lines

pytestmark = pytest.mark.integration

ORDERS = "/api/v1/orders/"
REPEAT = "/api/v1/orders/repeat/{}"
RESCUE = "/api/v1/orders/{}/retry-with-cash"
PHONE_ORDER = "/api/v1/staff/operator/orders"
ADMIN_ORDERS = "/api/v1/admin/orders"
VISITS = "/api/v1/staff/sales/visits"
SALES_QUOTE = "/api/v1/staff/sales/outlets/{}/order-estimate"

# Samarkand: outside the zone. The in-zone pin is the plan's (`41.2995, 69.2401`).
OUTSIDE = (39.6542, 66.9597)
INSIDE = (41.2995, 69.2401)


# --------------------------------------------------------------------------- #
# Harness
# --------------------------------------------------------------------------- #


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


def _move(db, address_id, pin):
    """SETUP ONLY: re-pin a saved address with a core UPDATE (None = no pin), past the ORM's zone listener."""
    lat, lng = pin if pin is not None else (None, None)
    db.session.execute(
        UserAddress.__table__.update()
        .where(UserAddress.__table__.c.id == address_id)
        .values(latitude=lat, longitude=lng)
    )
    db.session.commit()
    db.session.expire_all()


def _refuse_address(db, address_id, kind):
    """`kind` "outside": pinned in Samarkand; "no_pin": no map pin at all."""
    _move(db, address_id, OUTSIDE if kind == "outside" else None)


def _code(response):
    """A refusal's code, wherever its route's envelope carries it (top level, or `data.error_code`)."""
    body = response.get_json() or {}
    return body.get("error_code") or (body.get("data") or {}).get("error_code")


def _written(db):
    """Every row and key a placement writes, counted."""
    db.session.expire_all()
    return {
        "orders": Order.query.count(),
        "payments": Payment.query.count(),
        "order_items": OrderItem.query.count(),
        "deliveries": Delivery.query.count(),
        "courtesy_uses": PriceCourtesy.query.count(),
        "corporate_ledger": CorporatePrepaymentLedger.query.count(),
        "audit_logs": AuditLog.query.count(),
        "reservations": len(redis_client.keys("inventory_reservation:*")),
    }


def _lines(product, quantity=2):
    return [{"product_id": product.id, "quantity": quantity}]


def _checkout_body(address_id, product, method, source):
    """What the customer bot (`telegram_bot/handlers/orders.py`, source "telegram") and the website's checkout.js
    (`orderBody`, source "web") post to `POST /api/v1/orders/`."""
    body = {
        "items": _lines(product),
        "delivery_address_id": address_id,
        "payment_method": method,
        "source": source,
    }
    if source == "web":
        body.update(delivery_date=None, delivery_window_start=None, delivery_window_end=None, delivery_notes=None)
    return body


def _refused_in_the_customer_envelope(response):
    assert response.status_code == 400, response.get_data(as_text=True)
    body = response.get_json()
    assert body["message"] == order_address_outside_zone_message()
    assert body["data"]["error_code"] == ORDER_ADDRESS_OUTSIDE_ZONE_CODE


@pytest.fixture
def ali(app, db):
    return person(app, db, "+998935550401")


@pytest.fixture
def workplace(app, db, sample_product):
    """A workplace customer whose company contract covers its office (Bank Transfer is on its menu there)."""
    user, office = make_workplace(db)
    make_contract(db, user, sample_product)
    return SimpleNamespace(user=user, address=office, headers=customer_headers(app, user))


# --------------------------------------------------------------------------- #
# §4.1 the customer checkout, bot and web, every rail
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("source", ["telegram", "web"])
@pytest.mark.parametrize("method", ["cash", "click", "business_account"])
def test_the_checkout_refuses_an_out_of_zone_address_and_writes_nothing(
    app, client, db, ali, workplace, sample_product, source, method
):
    customer = workplace if method == "business_account" else ali
    _refuse_address(db, customer.address.id, "outside")
    before = _written(db)

    response = client.post(
        ORDERS, json=_checkout_body(customer.address.id, sample_product, method, source), headers=customer.headers
    )

    _refused_in_the_customer_envelope(response)
    assert _written(db) == before


def test_the_checkout_refuses_an_address_with_no_map_pin(client, db, ali, sample_product):
    _refuse_address(db, ali.address.id, "no_pin")
    before = _written(db)

    response = client.post(
        ORDERS, json=_checkout_body(ali.address.id, sample_product, "cash", "telegram"), headers=ali.headers
    )

    _refused_in_the_customer_envelope(response)
    assert _written(db) == before


@pytest.mark.parametrize("method", ["cash", "business_account"])
def test_an_in_zone_address_is_placed(client, db, ali, workplace, sample_product, method):
    """The control: the same bodies at an address inside the zone are placed."""
    customer = workplace if method == "business_account" else ali

    response = client.post(
        ORDERS, json=_checkout_body(customer.address.id, sample_product, method, "telegram"), headers=customer.headers
    )

    assert response.status_code == 201, response.get_data(as_text=True)
    assert Order.query.filter_by(user_id=customer.user.id).count() == 1


# --------------------------------------------------------------------------- #
# §4.2 the admin create, §4.3 "Order again"
# --------------------------------------------------------------------------- #


def test_the_admin_create_refuses_an_out_of_zone_address(app, client, db, ali, admin_user, sample_product):
    """The admin Orders page's create modal body, with the role-claim admin token."""
    _refuse_address(db, ali.address.id, "outside")
    before = _written(db)

    response = client.post(
        ADMIN_ORDERS,
        json={
            "user_id": ali.user.id,
            "delivery_address_id": ali.address.id,
            "payment_method": "cash",
            "delivery_notes": "",
            "consume_marking_codes": False,
            "items": _lines(sample_product),
        },
        headers=admin_headers(app, admin_user),
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    assert _code(response) == ORDER_ADDRESS_OUTSIDE_ZONE_CODE
    assert order_address_outside_zone_message() in response.get_data(as_text=True)
    assert _written(db) == before


def test_order_again_refuses_when_the_original_address_is_out_of_zone(client, db, ali, sample_product):
    # SETUP ONLY: a delivered order; its address has since moved outside the zone.
    original = order_with_lines(db, ali.user, [(sample_product, 2)], status=OrderStatus.DELIVERED)
    _refuse_address(db, original.delivery_address_id, "outside")
    before = _written(db)

    response = client.post(REPEAT.format(original.id), headers=ali.headers)

    _refused_in_the_customer_envelope(response)
    assert _written(db) == before


# --------------------------------------------------------------------------- #
# §4.5 the operator's phone order
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("kind", ["outside", "no_pin"])
def test_the_operator_phone_order_is_a_coded_400_not_a_500(
    client, db, ali, sample_product, operator_auth_headers, kind
):
    """The operator bot's confirm body (`staff_bot/handlers/operator/create_order.py`)."""
    _refuse_address(db, ali.address.id, kind)
    before = _written(db)

    response = client.post(
        PHONE_ORDER,
        json={
            "client_id": ali.user.id,
            "items": _lines(sample_product),
            "delivery_address_id": ali.address.id,
            "payment_method": "cash",
            "delivery_notes": None,
        },
        headers=operator_auth_headers,
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    body = response.get_json()
    assert (body["error"], body["error_code"]) == ("VALIDATION_ERROR", ORDER_ADDRESS_OUTSIDE_ZONE_CODE)
    assert body["message"] == order_address_outside_zone_message()
    assert _written(db) == before


# --------------------------------------------------------------------------- #
# §4.6 the sales agent's visit order step
# --------------------------------------------------------------------------- #


def test_a_visit_at_an_out_of_zone_outlet_hides_order_and_the_quote_and_the_order_refuse(
    client, db, sample_product, sales_agent_auth_headers, operator_auth_headers
):
    sample_product.in_sales_stock_check = True
    db.session.commit()
    outlet = approved_outlet(client, sales_agent_auth_headers, operator_auth_headers)
    visit_id = start_visit(client, sales_agent_auth_headers, outlet["id"])["id"]
    client.post(f"{VISITS}/{visit_id}/checkin", json={"skipped": True}, headers=sales_agent_auth_headers)
    counted = client.post(
        f"{VISITS}/{visit_id}/stock-check",
        json={"items": [{"product_id": sample_product.id, "on_hand_qty": 3}]},
        headers=sales_agent_auth_headers,
    )
    assert counted.status_code == 200, counted.get_data(as_text=True)
    # A legacy outlet: its address is outside the zone (outlet pins are zone-guarded on save today).
    _refuse_address(db, db.session.get(Outlet, outlet["id"]).address_id, "outside")
    before = _written(db)

    current = client.get(f"{VISITS}/current", headers=sales_agent_auth_headers)
    quote = client.post(
        SALES_QUOTE.format(outlet["id"]),
        json={"items": _lines(sample_product), "payment_method": "cash"},
        headers=sales_agent_auth_headers,
    )
    placed = client.post(
        f"{VISITS}/{visit_id}/order",
        json={
            "items": _lines(sample_product),
            "payment_method": "cash",
            "delivery_date": None,
            "delivery_window_start": None,
            "delivery_window_end": None,
            "delivery_notes": None,
        },
        headers=sales_agent_auth_headers,
    )

    assert current.status_code == 200, current.get_data(as_text=True)
    published = current.get_json()["data"]
    assert (published["can_order"], published["order_blocked_reason"]) == (False, "outside_delivery_zone")
    assert (quote.status_code, _code(quote)) == (400, ORDER_ADDRESS_OUTSIDE_ZONE_CODE), quote.get_json()
    assert placed.status_code == 400, placed.get_data(as_text=True)
    assert (placed.get_json()["error"], placed.get_json()["error_code"]) == (
        "VALIDATION_ERROR",
        ORDER_ADDRESS_OUTSIDE_ZONE_CODE,
    )
    assert _written(db) == before
    visit = db.session.get(Visit, visit_id)
    assert (visit.current_step, visit.order) == ("order", None)
    assert Order.query.filter_by(visit_id=visit_id).count() == 0


# --------------------------------------------------------------------------- #
# §4.9 subscriptions: customer and admin
# --------------------------------------------------------------------------- #


@pytest.fixture
def notices():
    """The Celery publishes a subscription makes (external I/O): the first-order task, the route notifications, the
    Click link, and the customer notice task, recorded by log id."""
    published = []
    with patch.object(subscription_tasks.create_subscription_delivery_task, "delay"), patch(
        "business_app.api.subscriptions.get_notification_service"
    ), patch(
        "business_app.services.payment_service.PaymentService.create_payment_link",
        lambda self, payment_id, **_: {"payment_url": f"https://my.click.uz/services/pay?id={payment_id}"},
    ), patch.object(
        subscription_tasks.send_subscription_notice_task, "delay", side_effect=lambda log_id: published.append(log_id)
    ):
        yield published


def _outside_address(db, user, title="Dacha"):
    """SETUP ONLY: a second saved address of `user`, outside the zone (a core insert, past the zone listener)."""
    address_id = db.session.execute(
        UserAddress.__table__.insert().values(
            user_id=user.id, title=title, full_address="Samarkand 1", latitude=OUTSIDE[0], longitude=OUTSIDE[1]
        )
    ).inserted_primary_key[0]
    db.session.commit()
    return address_id


def _subscription_body(address_id, product):
    """The body the website and the bot post to `POST /api/v1/subscriptions/`."""
    return {
        "name": "Home water",
        "frequency": "weekly",
        "delivery_day_of_week": 3,
        "delivery_address_id": address_id,
        "payment_method": "cash",
        "items": _lines(product),
        "auto_renew": True,
    }


def test_a_customer_subscription_at_an_out_of_zone_address_is_refused_with_its_code(
    db, web, monday, notices, sample_user, sample_product  # noqa: F811
):
    outside_id = _outside_address(db, sample_user)

    response = web.post(f"{BASE}/", _subscription_body(outside_id, sample_product))

    _refused_in_the_customer_envelope(response)
    assert Subscription.query.filter_by(user_id=sample_user.id).count() == 0


def test_moving_a_customer_subscription_out_of_zone_is_refused_by_the_save_and_its_preview(
    db, web, monday, notices, sample_user, user_address, sample_product  # noqa: F811
):
    sub_id = _create(web, user_address.id, _lines(sample_product), payment_method="cash")
    outside_id = _outside_address(db, sample_user)
    state = _state(web, sub_id)

    preview = web.post(f"{BASE}/{sub_id}/preview", {"delivery_address_id": outside_id})
    saved = web.put(f"{BASE}/{sub_id}", {"delivery_address_id": outside_id, "expected_state": state})

    _refused_in_the_customer_envelope(preview)
    _refused_in_the_customer_envelope(saved)
    assert _row(db, sub_id).delivery_address_id == user_address.id


def _admin_subscription_body(user, address_id, product):
    """The admin Subscriptions page's create form (admin_ui/src/pages/Subscriptions.js)."""
    return {
        "user_id": user.id,
        "name": "Weekly Water",
        "description": None,
        "frequency": "weekly",
        "delivery_day_of_week": 3,
        "delivery_day_of_month": None,
        "delivery_time_slot_id": None,
        "delivery_address_id": address_id,
        "payment_method": "cash",
        "auto_renew": True,
        "discount_percentage": 0,
        "loyalty_points_multiplier": None,
        "items": _lines(product),
    }


def test_the_admin_subscription_create_and_edit_refuse_an_out_of_zone_address(
    app, client, db, notices, admin_user, sample_user, user_address, sample_product
):
    headers = admin_headers(app, admin_user)
    outside_id = _outside_address(db, sample_user)

    created_outside = client.post(
        ADMIN_BASE, json=_admin_subscription_body(sample_user, outside_id, sample_product), headers=headers
    )
    created = client.post(
        ADMIN_BASE, json=_admin_subscription_body(sample_user, user_address.id, sample_product), headers=headers
    )
    assert created.status_code == 201, created.get_data(as_text=True)
    sub_id = created.get_json()["data"]["subscription"]["id"]
    # The admin edit form resends every field; only the address changes.
    edited = client.put(
        f"{ADMIN_BASE}/{sub_id}",
        json={
            "name": "Weekly Water",
            "frequency": "weekly",
            "delivery_day_of_week": 3,
            "delivery_day_of_month": None,
            "delivery_time_slot_id": None,
            "delivery_address_id": outside_id,
            "payment_method": "cash",
            "auto_renew": True,
            "discount_percentage": 0,
            "override_edit_any_status": False,
            "override_manual_billing_amount": False,
            "override_manual_billing_dates": False,
        },
        headers=headers,
    )
    # The same form resending the unchanged in-zone address still saves.
    resent = client.put(
        f"{ADMIN_BASE}/{sub_id}",
        json={"name": "Weekly Water", "delivery_address_id": user_address.id},
        headers=headers,
    )

    for refused in (created_outside, edited):
        assert refused.status_code == 400, refused.get_data(as_text=True)
        assert _code(refused) == ORDER_ADDRESS_OUTSIDE_ZONE_CODE
    assert resent.status_code == 200, resent.get_data(as_text=True)
    assert Subscription.query.filter_by(user_id=sample_user.id).count() == 1
    assert _row(db, sub_id).delivery_address_id == user_address.id


# --------------------------------------------------------------------------- #
# §4.10 subscription billing: skipped with the notice, the clock advances, no retry
# --------------------------------------------------------------------------- #


def _skips(db, sub_id):
    db.session.expire_all()
    return SubscriptionLog.query.filter_by(subscription_id=sub_id, action=subscription_notices.DELIVERY_SKIPPED).all()


def _bill_a_legacy_out_of_zone_subscription(db, web, clock, monday, notices, address_id, product, method):  # noqa: F811
    """A subscription set up at an in-zone address whose pin has since moved outside, billed by the daily job on
    the Wednesday before its Thursday."""
    sub_id = _create(web, address_id, _lines(product), payment_method=method)
    next_before = _row(db, sub_id).next_delivery_date
    _refuse_address(db, address_id, "outside")
    clock.at(monday + timedelta(days=2))

    process_daily_subscription_billing()

    return sub_id, next_before


@pytest.mark.parametrize("method", ["cash", "business_account"])
def test_billing_skips_a_legacy_out_of_zone_subscription_once_and_advances(
    db, web, clock, monday, notices, sample_user, user_address, sample_product, method  # noqa: F811
):
    address = user_address
    if method == "business_account":
        # The customer is a workplace whose contract covers this address (the `office` precedent).
        sample_user.user_type = UserType.ENTITY
        sample_user.entity_subtype = EntitySubtype.WORKPLACE
        sample_user.company_name = "Acme"
        db.session.commit()
        make_contract(db, sample_user, sample_product)

    sub_id, next_before = _bill_a_legacy_out_of_zone_subscription(
        db, web, clock, monday, notices, address.id, sample_product, method
    )
    # A second run of the job does not retry the skipped delivery.
    process_daily_subscription_billing()

    [skip] = _skips(db, sub_id)
    assert skip.extra_data["skipped_by"] == "system"
    assert skip.extra_data["reason_code"] == subscription_notices.SKIP_OUTSIDE_DELIVERY_ZONE == "outside_delivery_zone"
    assert skip.extra_data["skipped_dates"] == [next_before.isoformat()]
    assert notices == [skip.id]
    assert _orders(db, sub_id) == []
    assert _row(db, sub_id).next_delivery_date == next_before + timedelta(days=7)


# --------------------------------------------------------------------------- #
# §4.4 the cash rescue after a payment-provider failure (real Postgres)
# --------------------------------------------------------------------------- #


def test_the_cash_rescue_of_an_out_of_zone_order_is_refused_and_not_used_up(pg_app, pg_db, monkeypatch):
    """The checkout cancelled Aziza's Click order X when Asl belgisi was down and offered "Pay in cash". X's address is
    outside the zone now: the rescue is refused BEFORE it writes the once-only mark, so after an admin fixes the pin
    the customer can still rescue it."""
    from tests.integration.price_change_builders import bottles
    from tests.integration.price_courtesy_builders import water
    from tests.integration.test_cash_rescue_lock_order_pg_e2e import _cancelled_click_order
    from tests.integration.test_order_death_lock_order_pg_e2e import _click_rail, _redis

    _redis()
    _click_rail(pg_app, monkeypatch)
    product = water(pg_db, bottles(pg_db).p19)
    aziza = person(pg_app, pg_db, "+998901281101")
    cancelled = _cancelled_click_order(aziza, product)
    cancelled_id, payment_id, address_id = cancelled.id, cancelled.payment.id, aziza.address.id
    _move(pg_db, address_id, OUTSIDE)
    orders_before = Order.query.filter_by(user_id=aziza.user.id).count()

    refused = pg_app.test_client().post(RESCUE.format(cancelled_id), headers=aziza.headers)

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["message"] == order_address_outside_zone_message()
    with pg_db.engine.connect() as fresh:
        provider_data = fresh.execute(
            text("SELECT provider_data FROM payments WHERE id = :id"), {"id": payment_id}
        ).scalar_one()
        orders_now = fresh.execute(
            text("SELECT count(*) FROM orders WHERE user_id = :id"), {"id": aziza.user.id}
        ).scalar_one()
    assert CASH_RESCUE_MARK not in (provider_data or {})
    assert orders_now == orders_before

    # An admin fixes the pin: the rescue now places the cash order.
    _move(pg_db, address_id, INSIDE)
    rescued = pg_app.test_client().post(RESCUE.format(cancelled_id), headers=aziza.headers)

    assert rescued.status_code == 201, rescued.get_data(as_text=True)
    pg_db.session.expire_all()
    new_order = pg_db.session.get(Order, rescued.get_json()["data"]["order"]["id"])
    assert (new_order.status, new_order.payment_method) == (OrderStatus.PENDING, PaymentMethod.CASH)
    assert CASH_RESCUE_MARK in (pg_db.session.get(Payment, payment_id).provider_data or {})
