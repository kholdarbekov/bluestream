"""Write guards: every path that puts a payment method on an order (spec 2026-11-18 §6.5 W1-W4, W7).

A basket whose paid lines hold a cash-only product (a pump) may only be written on a cash rail (`is_cod_rail`).
`basket_rules.assert_method_allowed_for_basket` refuses every other method with `PAYMENT_METHOD_NOT_OFFERED_FOR_ITEMS`
on the customer's order and emergency (W1, with `data.error_code`, [C14]), the bot's and the web's quotes (W3),
the operator's phone order, its quote and its retry (W2), the admin create and quote, the sales agent's order and quote
(W1/W2) and subscription billing (W1). The admin's payment-method change lists `cash_only_items` (W4). A late Click
debit on such an order is logged as an error and never refused (W7). The PSP cash rescue is the cash rail by
construction, so the guard lets it through, pump and all. A repeat copies only the water (Task 28), so it never meets
the rule.

Driven through the routes the clients call, with the bodies they send. Setup-only rows are marked.
"""

import logging
from datetime import timedelta
from decimal import Decimal

import pytest

from business_app.models.order import Order, OrderItem, OrderStatusHistory
from business_app.models.payment import Payment
from business_app.models.subscription import Subscription, SubscriptionItem
from business_app.utils.local_windows import local_date
from business_app.utils.timezone_utils import get_utc_now
from business_app.utils.translations import get_translation
from shared.enums import (
    OrderStatus,
    PaymentMethod,
    PaymentStatus,
    SubscriptionFrequency,
    SubscriptionStatus,
)
from tests.integration._van_stock_helpers import make_accessory, pump, receipt  # noqa: F401  (`pump` is a fixture)
from tests.integration.fake_gateways import TEST_CLICK_SHOP_SECRET_KEY, make_click_webhook_form
from tests.integration.payment_builders import seed_click_payment
from tests.integration.price_courtesy_builders import person
from tests.integration.reorder_reminder_builders import (
    add_order_lines,
    at,
    seed_translations,
    subscription,
    subscription_delivery,
)
from tests.integration.sales_route_builders import approved_outlet, start_visit
from tests.integration.trip_unit_builders import order_with_lines

pytestmark = pytest.mark.integration

ORDERS = "/api/v1/orders/"
EMERGENCY = "/api/v1/orders/emergency"
REPEAT = "/api/v1/orders/repeat/{}"
RESCUE = "/api/v1/orders/{}/retry-with-cash"
QUOTE = "/api/v1/orders/cart/estimate"
WEB_QUOTE = "/api/v1/cart/estimate"
PHONE_ORDER = "/api/v1/staff/operator/orders"
PHONE_QUOTE = "/api/v1/staff/operator/users/{}/order-estimate"
ADMIN_ORDERS = "/api/v1/admin/orders"
ADMIN_QUOTE = "/api/v1/admin/orders/quote"
ADMIN_ORDER = "/api/v1/admin/orders/{}"
METHOD_PREVIEW = "/api/v1/admin/orders/{}/payment-method/preview"
METHOD_APPLY = "/api/v1/admin/orders/{}/payment-method"
VISITS = "/api/v1/staff/sales/visits"
SALES_QUOTE = "/api/v1/staff/sales/outlets/{}/order-estimate"
BILLING = "/api/v1/admin/subscriptions/{}/billing/process"
CLICK_WEBHOOK = "/api/v1/payments/webhook/click"

REFUSED = "PAYMENT_METHOD_NOT_OFFERED_FOR_ITEMS"
REFUSAL_KEY = "api.orders.error.payment_method_not_offered_for_items"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


@pytest.fixture
def stocked_pump(client, pump, manager_claim_headers):
    """A pump with units to sell, so the only thing that can refuse it is the payment rule."""
    assert receipt(client, manager_claim_headers, pump.id, 10).status_code == 201
    return pump


@pytest.fixture
def ali(app, db):
    return person(app, db, "+998935550301")


# --- The bodies the clients send ------------------------------------------------------------------------------------


def _lines(lines):
    return [{"product_id": product.id, "quantity": quantity} for product, quantity in lines]


def _bot_order(customer, lines, method):
    """The customer bot's confirm (`telegram_bot/handlers/orders.py`): method, source, the cart's lines."""
    return {
        "delivery_address_id": customer.address.id,
        "payment_method": method,
        "source": "telegram",
        "items": _lines(lines),
    }


def _bot_quote(customer, lines, method):
    """The bot's confirm-screen quote (`estimate_cart`)."""
    return {
        "items": _lines(lines),
        "delivery_address_id": customer.address.id,
        "payment_method": method,
        "reward_id": None,
    }


def _web_quote(customer, lines, method):
    """checkout.js's quote (`POST /api/v1/cart/estimate`)."""
    return {"cart_items": _lines(lines), "delivery_address_id": customer.address.id, "payment_method": method}


def _phone_order(customer, lines, method, **extra):
    """The operator bot's confirm (`staff_bot/handlers/operator/create_order.py`)."""
    return {
        "client_id": customer.user.id,
        "items": _lines(lines),
        "delivery_address_id": customer.address.id,
        "payment_method": method,
        "delivery_notes": None,
        **extra,
    }


def _admin_order(customer, lines, method):
    """The admin Orders page's create modal: its form fields, the rows reduced to `{product_id, quantity}`."""
    return {
        "user_id": customer.user.id,
        "delivery_address_id": customer.address.id,
        "payment_method": method,
        "delivery_notes": "",
        "consume_marking_codes": False,
        "items": _lines(lines),
    }


# --- Reads ----------------------------------------------------------------------------------------------------------


def _code(response):
    """A refusal's code, wherever its route's envelope carries it (top level, or `data.error_code`)."""
    body = response.get_json() or {}
    return body.get("error_code") or (body.get("data") or {}).get("error_code")


def _orders_of(user):
    return Order.query.filter(Order.user_id == user.id).count()


def _at_the_sales_order_screen(client, db, water, agent_headers, operator_headers):
    """The three taps that reach the agent's order screen: an approved outlet, a visit, check-in skipped and the shelf
    counted. Returns `(outlet, visit_id)`."""
    water.in_sales_stock_check = True
    db.session.commit()
    outlet = approved_outlet(client, agent_headers, operator_headers)
    visit_id = start_visit(client, agent_headers, outlet["id"])["id"]
    client.post(f"{VISITS}/{visit_id}/checkin", json={"skipped": True}, headers=agent_headers)
    counted = client.post(
        f"{VISITS}/{visit_id}/stock-check",
        json={"items": [{"product_id": water.id, "on_hand_qty": 3}]},
        headers=agent_headers,
    )
    assert counted.status_code == 200, counted.get_json()
    return outlet, visit_id


# --- W1-W3: a non-cash method with a pump is refused on every path -------------------------------------------------


def _customer_post_orders(ctx, method):
    return ctx.client.post(ORDERS, json=_bot_order(ctx.ali, ctx.basket, method), headers=ctx.ali.headers)


def _emergency(ctx, method):
    ctx.ali.user.is_premium = True  # emergency orders are a premium perk
    ctx.db.session.commit()
    return ctx.client.post(EMERGENCY, json=_bot_order(ctx.ali, ctx.basket, method), headers=ctx.ali.headers)


def _cart_estimate(ctx, method):
    return ctx.client.post(QUOTE, json=_bot_quote(ctx.ali, ctx.basket, method), headers=ctx.ali.headers)


def _web_cart_estimate(ctx, method):
    return ctx.client.post(WEB_QUOTE, json=_web_quote(ctx.ali, ctx.basket, method), headers=ctx.ali.headers)


def _phone_create(ctx, method):
    return ctx.client.post(PHONE_ORDER, json=_phone_order(ctx.ali, ctx.basket, method), headers=ctx.operator)


def _phone_estimate(ctx, method):
    return ctx.client.post(
        PHONE_QUOTE.format(ctx.ali.user.id),
        json={"items": _lines(ctx.basket), "payment_method": method},
        headers=ctx.operator,
    )


def _phone_requote(ctx, method):
    # A total the screen showed that no longer holds would be answered 409 with a requote on `method`. The basket's
    # rule comes first: the order is refused, never re-quoted on a method it may not use.
    body = _phone_order(ctx.ali, ctx.basket, method, expected_total="1.00")
    return ctx.client.post(PHONE_ORDER, json=body, headers=ctx.operator)


def _admin_create(ctx, method):
    return ctx.client.post(ADMIN_ORDERS, json=_admin_order(ctx.ali, ctx.basket, method), headers=ctx.admin)


def _admin_quote(ctx, method):
    return ctx.client.post(ADMIN_QUOTE, json=_admin_order(ctx.ali, ctx.basket, method), headers=ctx.admin)


def _sales_agent(ctx, method):
    _, visit_id = _at_the_sales_order_screen(ctx.client, ctx.db, ctx.water, ctx.agent, ctx.operator)
    response = ctx.client.post(
        f"{VISITS}/{visit_id}/order",
        json={"items": _lines(ctx.basket), "payment_method": method},
        headers=ctx.agent,
    )
    assert Order.query.filter_by(visit_id=visit_id).count() == 0
    return response


def _sales_agent_estimate(ctx, method):
    outlet, _ = _at_the_sales_order_screen(ctx.client, ctx.db, ctx.water, ctx.agent, ctx.operator)
    return ctx.client.post(
        SALES_QUOTE.format(outlet["id"]),
        json={"items": _lines(ctx.basket), "payment_method": method},
        headers=ctx.agent,
    )


# (path, the method the path's client may send, whether the route answers in the customer `data.error_code` envelope)
PATHS = {
    "customer_post_orders": (_customer_post_orders, "click", True),
    "customer_post_orders_card_alias": (_customer_post_orders, "card", True),
    "customer_post_orders_business_account": (_customer_post_orders, "business_account", True),
    "emergency": (_emergency, "click", True),
    "cart_estimate": (_cart_estimate, "click", False),
    "web_cart_estimate": (_web_cart_estimate, "click", False),
    "phone_create": (_phone_create, "click", False),
    "phone_estimate": (_phone_estimate, "click", False),
    "phone_requote": (_phone_requote, "click", False),
    "admin_create": (_admin_create, "click", True),
    "admin_quote": (_admin_quote, "click", True),
    "sales_agent": (_sales_agent, "business_account", False),
    "sales_agent_estimate": (_sales_agent_estimate, "business_account", False),
}


class _Ctx:
    def __init__(self, **fields):
        self.__dict__.update(fields)


@pytest.mark.parametrize("path", sorted(PATHS))
def test_a_non_cod_method_with_a_pump_is_refused(
    path,
    app,
    client,
    db,
    ali,
    stocked_pump,
    sample_product,
    operator_auth_headers,
    admin_claim_headers,
    sales_agent_auth_headers,
):
    call, method, customer_envelope = PATHS[path]
    ctx = _Ctx(
        client=client,
        db=db,
        ali=ali,
        water=sample_product,
        basket=[(sample_product, 2), (stocked_pump, 1)],
        operator=operator_auth_headers,
        admin=admin_claim_headers,
        agent=sales_agent_auth_headers,
    )
    before = _orders_of(ali.user)

    response = call(ctx, method)

    assert (response.status_code, _code(response)) == (400, REFUSED), response.get_json()
    if customer_envelope:
        assert response.get_json()["data"]["error_code"] == REFUSED
    if path.startswith(("customer_", "emergency", "cart_", "web_")):
        # The customer reads the seeded perk-toned sentence: never a reason, never "cash".
        message = response.get_json()["message"]
        with app.app_context():
            assert message == get_translation(REFUSAL_KEY)
        assert "cash" not in message.lower()
    assert _orders_of(ali.user) == before


def test_a_repeat_of_a_click_order_with_a_pump_copies_the_water_only_and_stays_on_click(
    client, db, ali, stocked_pump, sample_product
):
    """A repeat copies `OrderService.reorderable_lines` (spec §6.8): the paid water, never an accessory (Task 28). So
    the repeat of a Click order that held a pump is a water-only basket, which Click may carry: 201 on Click, and no
    pump line is ever written on Click."""
    # SETUP ONLY: a delivered Click order holding a pump, as one written before the guard existed.
    original = order_with_lines(
        db,
        ali.user,
        [(sample_product, 2), (stocked_pump, 1)],
        status=OrderStatus.DELIVERED,
        payment_method=PaymentMethod.CLICK,
    )

    response = client.post(REPEAT.format(original.id), headers=ali.headers)

    assert response.status_code == 201, response.get_json()
    order = response.get_json()["data"]["order"]
    assert order["payment_method"] == "click"
    assert [(i["product_id"], i["quantity"]) for i in order["order_items"]] == [(sample_product.id, 2)]


REORDER_REFUSAL_KEY = "api.orders.actions.reorder.refusal"
FILL_FROM_ORDER = "/api/v1/cart/fill-from-order/{}"


def _refused_in_her_words(app, db, ali, response):
    with app.app_context():
        expected = get_translation(REORDER_REFUSAL_KEY, "uz")
    assert response.status_code == 409, response.get_data(as_text=True)
    assert response.get_json()["message"] == expected
    assert expected != REORDER_REFUSAL_KEY
    assert "cash" not in expected.lower()


@pytest.fixture
def uz_refusal(app, db, ali):
    seed_translations(db, [REORDER_REFUSAL_KEY])
    ali.user.preferred_language = "uz"
    db.session.commit()


def _nothing_to_copy(db, ali, stocked_pump):
    # SETUP ONLY: a delivered order holding only an accessory line.
    return order_with_lines(db, ali.user, [(stocked_pump, 1)], status=OrderStatus.DELIVERED)


def _a_subscription_delivery(db, ali, water):
    # SETUP ONLY: a delivery that a subscription billed.
    plan = subscription(db, ali.user, status=SubscriptionStatus.ACTIVE)
    return add_order_lines(db, subscription_delivery(db, ali.user, plan, at(-2)), [(water, 3)])


def test_repeating_an_order_with_nothing_to_copy_answers_409(
    app, client, db, ali, stocked_pump, uz_refusal
):
    original = _nothing_to_copy(db, ali, stocked_pump)
    before = _orders_of(ali.user)

    response = client.post(REPEAT.format(original.id), headers=ali.headers)

    _refused_in_her_words(app, db, ali, response)
    assert _orders_of(ali.user) == before


def test_repeating_a_subscription_delivery_answers_409(app, client, db, ali, sample_product, uz_refusal):
    original = _a_subscription_delivery(db, ali, sample_product)
    before = _orders_of(ali.user)

    response = client.post(REPEAT.format(original.id), headers=ali.headers)

    _refused_in_her_words(app, db, ali, response)
    assert _orders_of(ali.user) == before


def _envelope(response):
    """A refusal's body as a client reads it: every key and its value, less the stamps of the one request."""
    return {
        key: value
        for key, value in response.get_json().items()
        if key not in {"timestamp", "path", "request_id", "trace_id"}
    }


def test_fill_from_order_answers_the_same_409(app, client, db, ali, stocked_pump, sample_product, uz_refusal):
    """The reorder button's route and the repeat route answer one refused order with the same body (one builder of
    the refusal, one envelope), in the customer's words."""
    for original in (_nothing_to_copy(db, ali, stocked_pump), _a_subscription_delivery(db, ali, sample_product)):
        filled = client.post(FILL_FROM_ORDER.format(original.id), headers=ali.headers)
        repeated = client.post(REPEAT.format(original.id), headers=ali.headers)
        _refused_in_her_words(app, db, ali, filled)
        _refused_in_her_words(app, db, ali, repeated)
        assert _envelope(repeated) == _envelope(filled)


def test_the_cash_rail_with_a_pump_is_accepted_and_a_quote_without_a_method_is_not_refused(
    client, ali, stocked_pump, sample_product, operator_auth_headers
):
    basket = [(sample_product, 2), (stocked_pump, 1)]

    # The operator's screen quotes before the rail is picked: no method, no refusal (W2 "only with a method").
    unpicked = client.post(
        PHONE_QUOTE.format(ali.user.id), json={"items": _lines(basket)}, headers=operator_auth_headers
    )
    assert unpicked.status_code == 200, unpicked.get_json()
    assert client.post(QUOTE, json=_bot_quote(ali, basket, "cash"), headers=ali.headers).status_code == 200

    placed = client.post(ORDERS, json=_bot_order(ali, basket, "cash"), headers=ali.headers)
    assert placed.status_code == 201, placed.get_json()
    assert placed.get_json()["data"]["order"]["payment_method"] == "cash"
    phoned = client.post(PHONE_ORDER, json=_phone_order(ali, basket, "cash"), headers=operator_auth_headers)
    assert phoned.status_code == 201, phoned.get_json()


def test_a_water_basket_on_click_is_untouched(client, ali, sample_product, admin_claim_headers):
    placed = client.post(
        ADMIN_ORDERS, json=_admin_order(ali, [(sample_product, 2)], "click"), headers=admin_claim_headers
    )
    assert placed.status_code == 201, placed.get_json()


# --- R1: a pump-only basket -----------------------------------------------------------------------------------------


def test_a_pump_only_basket_is_201_with_fee_and_minimum(app, client, db, ali, manager_claim_headers, monkeypatch):
    """The minimum (20 000 so'm on the gross basket) and the fee apply exactly as to water (spec §6.2)."""
    monkeypatch.setitem(app.config, "DEFAULT_DELIVERY_FEE", 5000)
    handle = make_accessory(db, name="Dastak", price=10000)
    pump_ = make_accessory(db, name="Nasos", price=60000)
    for product in (handle, pump_):
        assert receipt(client, manager_claim_headers, product.id, 5).status_code == 201

    below = client.post(ORDERS, json=_bot_order(ali, [(handle, 1)], "cash"), headers=ali.headers)
    assert (below.status_code, below.get_json()["data"]["error_code"]) == (400, "ORDER_MIN_AMOUNT"), below.get_json()

    placed = client.post(ORDERS, json=_bot_order(ali, [(pump_, 1)], "cash"), headers=ali.headers)
    assert placed.status_code == 201, placed.get_json()
    order = db.session.get(Order, placed.get_json()["data"]["order"]["id"])
    assert (order.subtotal, order.delivery_fee, order.total_amount) == (
        Decimal("60000.00"),
        Decimal("5000.00"),
        Decimal("65000.00"),
    )
    assert order.payment_method == PaymentMethod.CASH


def test_a_pump_only_phone_order_needs_no_minimum_and_takes_the_typed_fee(
    client, db, ali, manager_claim_headers, operator_auth_headers
):
    """Owner ruling R1: phone orders keep today's rules even with only accessories."""
    handle = make_accessory(db, name="Dastak", price=10000)
    assert receipt(client, manager_claim_headers, handle.id, 5).status_code == 201

    typed = client.post(
        PHONE_ORDER, json=_phone_order(ali, [(handle, 1)], "cash", delivery_fee=7000), headers=operator_auth_headers
    )
    assert typed.status_code == 201, typed.get_json()
    order = db.session.get(Order, typed.get_json()["data"]["id"])
    assert (order.subtotal, order.delivery_fee, order.total_amount) == (
        Decimal("10000.00"),
        Decimal("7000.00"),
        Decimal("17000.00"),
    )

    # The bot's own body types no fee: 0, and still no minimum.
    untyped = client.post(PHONE_ORDER, json=_phone_order(ali, [(handle, 1)], "cash"), headers=operator_auth_headers)
    assert untyped.status_code == 201, untyped.get_json()
    assert db.session.get(Order, untyped.get_json()["data"]["id"]).total_amount == Decimal("10000.00")


# --- W4: the admin's payment-method change --------------------------------------------------------------------------


def _preview(client, headers, order, method):
    response = client.post(METHOD_PREVIEW.format(order.id), json={"new_method": method}, headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["blocking_reasons"]


def test_the_admin_method_change_to_click_lists_cash_only_items(
    client, db, ali, stocked_pump, sample_product, admin_claim_headers
):
    # SETUP ONLY: a business-account order holding a pump, as one written before the guard existed (W1 refuses it now).
    held = order_with_lines(
        db, ali.user, [(sample_product, 2), (stocked_pump, 1)], payment_method=PaymentMethod.BUSINESS_ACCOUNT
    )
    pump_name = stocked_pump.name

    assert f"cash_only_items: {pump_name}" in _preview(client, admin_claim_headers, held, "click")
    applied = client.post(
        METHOD_APPLY.format(held.id),
        json={"new_method": "click", "reason": "Customer asked"},
        headers=admin_claim_headers,
    )
    assert applied.status_code == 400, applied.get_json()
    assert f"cash_only_items: {pump_name}" in applied.get_data(as_text=True)
    assert db.session.get(Order, held.id).payment_method == PaymentMethod.BUSINESS_ACCOUNT
    # The order page never offers the target the change would refuse (the dropdown is derived from the preview).
    detail = client.get(ADMIN_ORDER.format(held.id), headers=admin_claim_headers)
    assert detail.status_code == 200, detail.get_json()
    data = detail.get_json()["data"]
    assert "click" not in (data.get("order") or data)["allowed_target_methods"]

    # A cash order holding a pump, placed on the real route: moving it to the business account is refused too.
    placed = client.post(ORDERS, json=_bot_order(ali, [(stocked_pump, 1)], "cash"), headers=ali.headers)
    assert placed.status_code == 201, placed.get_json()
    cash_order = db.session.get(Order, placed.get_json()["data"]["order"]["id"])
    assert f"cash_only_items: {pump_name}" in _preview(client, admin_claim_headers, cash_order, "business_account")

    # A water order is never blocked by it.
    water_only = order_with_lines(db, ali.user, [(sample_product, 2)], payment_method=PaymentMethod.BUSINESS_ACCOUNT)
    assert not any(r.startswith("cash_only_items") for r in _preview(client, admin_claim_headers, water_only, "click"))


# --- Codes reach the screens [C14] ----------------------------------------------------------------------------------


def test_post_orders_stock_refusal_carries_its_code(client, db, ali, pump, sample_product):
    """No unit of the pump is for sale: the order and the emergency order each say which refusal it is. The repeat
    copies the water only (Task 28), so it says it when the water is out."""
    basket = [(sample_product, 2), (pump, 1)]
    ali.user.is_premium = True
    # SETUP ONLY: an earlier delivered order of the same basket.
    original = order_with_lines(db, ali.user, basket, status=OrderStatus.DELIVERED)

    responses = [
        client.post(ORDERS, json=_bot_order(ali, basket, "cash"), headers=ali.headers),
        client.post(EMERGENCY, json=_bot_order(ali, basket, "cash"), headers=ali.headers),
    ]
    sample_product.stock_quantity = 0  # SETUP ONLY: the water runs out before the repeat
    db.session.commit()
    responses.append(client.post(REPEAT.format(original.id), headers=ali.headers))

    for response in responses:
        assert (response.status_code, response.get_json()["data"]["error_code"]) == (
            400,
            "ORDER_STOCK_UNAVAILABLE",
        ), response.get_json()


# --- The PSP cash rescue and subscription billing -------------------------------------------------------------------


def test_the_psp_cash_rescue_of_a_basket_with_a_pump_goes_through_on_cash(
    client, db, ali, stocked_pump, sample_product
):
    """The rescue re-creates the cancelled order on the cash rail (`rescue_order_after_psp_failure` writes "cash"), so
    the guard it passes through (W1) lets it through: it can never write a pump on Click."""
    # SETUP ONLY: the Click order `create_order` cancelled while Asl belgisi was down (written before the guard).
    cancelled = order_with_lines(
        db,
        ali.user,
        [(sample_product, 2), (stocked_pump, 1)],
        status=OrderStatus.CANCELLED,
        payment_method=PaymentMethod.CLICK,
    )
    db.session.add(
        OrderStatusHistory(
            order_id=cancelled.id,
            old_status=OrderStatus.PENDING,
            new_status=OrderStatus.CANCELLED,
            notes="tax_committee_unavailable",
        )
    )
    db.session.add(
        Payment(
            order_id=cancelled.id,
            user_id=ali.user.id,
            payment_method=PaymentMethod.CLICK,
            amount=Decimal("0.00"),
            status=PaymentStatus.CANCELLED,
        )
    )
    db.session.commit()

    rescued = client.post(RESCUE.format(cancelled.id), headers=ali.headers)

    assert rescued.status_code == 201, rescued.get_json()
    order = rescued.get_json()["data"]["order"]
    assert order["payment_method"] == "cash"
    assert sorted((i["product_id"], i["quantity"]) for i in order["order_items"]) == sorted(
        [(sample_product.id, 2), (stocked_pump.id, 1)]
    )


def test_subscription_billing_never_writes_a_pump_on_click(client, db, ali, stocked_pump, admin_claim_headers):
    """The real billing entry point (the admin's "Create next order now", the same function the daily job runs).
    Today W1 refuses it inside `create_order`; once subscriptions are water only (Task 28, W6) no live subscription can
    hold a pump and W1 is the backstop."""
    day = local_date() + timedelta(days=3)
    # SETUP ONLY: a Click subscription holding a pump, written as a row (no subscription write path may create one).
    subscription = Subscription(
        user_id=ali.user.id,
        name="Water",
        status=SubscriptionStatus.ACTIVE,
        frequency=SubscriptionFrequency.WEEKLY,
        delivery_day_of_week=day.weekday(),
        delivery_address_id=ali.address.id,
        payment_method=PaymentMethod.CLICK,
        billing_amount=Decimal("60000.00"),
        start_date=get_utc_now(),
        next_delivery_date=day,
    )
    db.session.add(subscription)
    db.session.flush()
    db.session.add(
        SubscriptionItem(
            subscription_id=subscription.id,
            product_id=stocked_pump.id,
            quantity=1,
            unit_price=stocked_pump.base_price,
            total_price=stocked_pump.base_price,
        )
    )
    db.session.commit()
    subscription_id = subscription.id

    response = client.post(BILLING.format(subscription_id), headers=admin_claim_headers, json={})

    assert response.status_code == 200, response.get_json()
    data = response.get_json()["data"]
    assert (data["success"], data["created_order_ids"], data["advanced"]) == (False, [], False), data
    assert data["error"] == get_translation(REFUSAL_KEY)
    assert Order.query.filter_by(subscription_id=subscription_id).count() == 0
    db.session.expire_all()
    assert db.session.get(Subscription, subscription_id).next_delivery_date == day


# --- W7: a late Click debit -----------------------------------------------------------------------------------------


def _late_click_debit(caplog, app, client, order, payment, trans_id):
    """Click's COMPLETE for `payment`, a genuine debit, with the app's error log recorded. The app logger does not
    propagate (logging_config), so the recorder is attached to it; nothing reaches Sentry or Slack."""
    form = make_click_webhook_form(
        action="1",
        click_trans_id=trans_id,
        merchant_trans_id=order.order_number,
        amount=str(int(order.total_amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        merchant_prepare_id=str(payment.id),
        error=0,
        click_paydoc_id=f"7{trans_id}",
    )
    app.logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.ERROR, logger="business_app"):
            return client.post(CLICK_WEBHOOK, data=form, content_type="application/x-www-form-urlencoded")
    finally:
        app.logger.removeHandler(caplog.handler)


def _cash_only_errors(caplog):
    return [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR and "cash-only" in r.getMessage()]


@pytest.fixture
def pump_on_the_order(db, order_with_address, stocked_pump):
    """SETUP ONLY: the pump line, as the door addition leaves it (the order's totals already include its price)."""
    db.session.add(
        OrderItem(
            order_id=order_with_address.id,
            product_id=stocked_pump.id,
            quantity=1,
            unit_price=Decimal("15000.00"),
            total_price=Decimal("15000.00"),
        )
    )
    db.session.commit()
    return order_with_address


def test_a_late_click_debit_on_a_cash_only_line_is_logged_not_refused(
    caplog, matrix_app, matrix_client, db, pump_on_the_order, stocked_pump, no_fiscalization
):
    """A Click order converted to cash at the door, then a pump added on cash (allowed: Task 26's door addition), then
    the customer's Click debit lands anyway (Case C). The money is real: the order goes back to Click as always [C9],
    and the meeting with a cash-only line is logged as an error for the office."""
    order = pump_on_the_order
    payment = seed_click_payment(db, order)
    # SETUP ONLY: what the conversion to cash and the driver's collection leave behind.
    collector_id = payment.user_id
    payment.payment_method = PaymentMethod.CASH
    payment.status = PaymentStatus.COMPLETED
    payment.collected_by = collector_id
    order.payment_method = PaymentMethod.CASH
    order.is_paid = True
    db.session.commit()

    response = _late_click_debit(caplog, matrix_app, matrix_client, order, payment, "950001")

    assert response.get_json()["error"] == 0  # accepted, never refused
    db.session.expire_all()
    assert db.session.get(Payment, payment.id).payment_method == PaymentMethod.CLICK
    assert db.session.get(Order, order.id).payment_method == PaymentMethod.CLICK
    assert _cash_only_errors(caplog) == [
        f"Late Click debit 950001 settled order {order.order_number} on Click, but it holds cash-only lines: "
        f"{stocked_pump.name}"
    ], [r.getMessage() for r in caplog.records]


def test_a_late_click_debit_accepted_after_a_timeout_cancel_is_logged_too(
    caplog, matrix_app, matrix_client, db, pump_on_the_order, stocked_pump, no_fiscalization
):
    """Case A: the reconcile cancelled the Click payment, then the debit landed on the still-live order. Accepted and
    fulfilled as always; a cash-only line on it (an order written before the guard) is logged."""
    order = pump_on_the_order
    payment = seed_click_payment(db, order)
    payment.status = PaymentStatus.CANCELLED
    order.payment_method = PaymentMethod.CLICK
    db.session.commit()

    response = _late_click_debit(caplog, matrix_app, matrix_client, order, payment, "950002")

    assert response.get_json()["error"] == 0
    db.session.expire_all()
    assert db.session.get(Payment, payment.id).status == PaymentStatus.COMPLETED
    assert _cash_only_errors(caplog) == [
        f"Late Click debit 950002 settled order {order.order_number} on Click, but it holds cash-only lines: "
        f"{stocked_pump.name}"
    ]


def test_a_late_click_debit_on_a_water_order_logs_nothing(
    caplog, matrix_app, matrix_client, db, order_with_address, no_fiscalization
):
    payment = seed_click_payment(db, order_with_address)
    payment.status = PaymentStatus.CANCELLED
    db.session.commit()

    response = _late_click_debit(caplog, matrix_app, matrix_client, order_with_address, payment, "950003")

    assert response.get_json()["error"] == 0
    assert _cash_only_errors(caplog) == []
