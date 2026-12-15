"""The `orders` group's limits and fees on the admin Settings page (spec 2026-12-13, group `orders`).

Each value is saved through `PATCH /api/v1/admin/settings` the way the admin UI saves it (an admin role CLAIM), then
the consumer's real route answers by it: the bot's order quote and `POST /orders/` (MAX_ORDER_ITEMS,
DEFAULT_DELIVERY_FEE), the website's cart estimate (MAX_CART_ITEMS), `GET /cart/` (the empty cart's fee),
`GET /orders/quick-reorder` (REORDER_SUGGESTION_MAX_QTY, REORDER_SUGGESTION_HISTORY_DAYS), the cart page's data
(MAX_QUANTITY_PER_ITEM). With no row, every one answers exactly as before the Settings page existed.

Owner decisions of 2026-12-14: an order limit lowered below what an ACTIVE or PAUSED subscription holds is refused,
naming those subscriptions (7, paused added by its 2b follow-up 1: a paused one bills again on resume); the
quick-reorder counts are code values again, not settings (33); the broken, unused emergency-order route and its
settings are gone (6).
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from flask import current_app

from business_app.models.order import Order
from business_app.models.product import Product
from business_app.models.subscription import Subscription, SubscriptionItem
from business_app.services import cart_service
from business_app.utils.local_windows import local_date
from business_app.utils.timezone_utils import get_utc_now
from shared import business_config
from shared.enums import PaymentMethod, SubscriptionFrequency, SubscriptionStatus
from shared.settings import REGISTRY, get_setting
from tests.integration._van_stock_helpers import delivered_with_lines
from tests.integration.price_courtesy_builders import person

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
QUOTE = "/api/v1/orders/cart/estimate"
ORDERS = "/api/v1/orders/"
EMERGENCY = "/api/v1/orders/emergency"
WEB_ESTIMATE = "/api/v1/cart/estimate"
QUICK_REORDER = "/api/v1/orders/quick-reorder"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client(use_cookies=False)


@pytest.fixture
def ali(app, db):
    return person(app, db, "+998935557101")


@pytest.fixture
def second_water(db, sample_category):
    product = Product(
        name="Pure Water 10L",
        category_id=sample_category.id,
        size="10L",
        volume=10.0,
        volume_unit="L",
        base_price=Decimal("12000.00"),
        stock_quantity=100,
        is_active=True,
        created_at=datetime.now(UTC),
    )
    db.session.add(product)
    db.session.commit()
    return product


def save(client, admin, changes):
    return client.patch(SETTINGS, json={"changes": changes}, headers=admin)


def saved(client, admin, changes):
    response = save(client, admin, changes)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


def reset(client, admin, keys):
    response = client.post(RESET, json={"keys": keys}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def lines(*pairs):
    return [{"product_id": product.id, "quantity": quantity} for product, quantity in pairs]


def bot_quote(client, customer, *pairs):
    """The bot's confirm-screen quote (`estimate_cart`): the cart's lines, the method, the address."""
    return client.post(
        QUOTE,
        json={"items": lines(*pairs), "delivery_address_id": customer.address.id, "payment_method": "cash"},
        headers=customer.headers,
    )


def bot_order(customer, *pairs):
    """The customer bot's confirm (`telegram_bot/handlers/orders.py`): method, source, the cart's lines."""
    return {
        "delivery_address_id": customer.address.id,
        "payment_method": "cash",
        "source": "telegram",
        "items": lines(*pairs),
    }


def web_estimate(client, customer, *pairs):
    """checkout.js's `estimatePayload`: the cart lines under `cart_items`."""
    return client.post(
        WEB_ESTIMATE,
        json={"cart_items": lines(*pairs), "delivery_address_id": customer.address.id, "payment_method": "cash"},
        headers=customer.headers,
    )


def error_text(response):
    body = response.get_json()
    return " ".join(str(part) for part in (body.get("message"), body.get("error"), body.get("data")) if part)


# --- Zero rows: today's values ---------------------------------------------------------------------------------------


def test_with_no_row_every_value_is_the_one_the_code_used_before(app):
    assert {
        key: get_setting(key)
        for key in (
            "MAX_ORDER_ITEMS",
            "MAX_CART_ITEMS",
            "MAX_QUANTITY_PER_ITEM",
            "DEFAULT_DELIVERY_FEE",
            "ADD_ON_HIDE_DAYS",
        )
    } == {
        "MAX_ORDER_ITEMS": business_config.MAX_ORDER_ITEMS,
        "MAX_CART_ITEMS": business_config.MAX_CART_ITEMS,
        "MAX_QUANTITY_PER_ITEM": business_config.MAX_QUANTITY_PER_ITEM,
        "DEFAULT_DELIVERY_FEE": business_config.DEFAULT_DELIVERY_FEE,
        "ADD_ON_HIDE_DAYS": business_config.ADD_ON_HIDE_DAYS,
    }
    # The literals that moved into the defs.
    assert (get_setting("REORDER_SUGGESTION_MAX_QTY"), get_setting("REORDER_SUGGESTION_HISTORY_DAYS")) == (10, 90)
    # The backend's config readers and the store agree.
    with app.app_context():
        for key in ("MAX_ORDER_ITEMS", "MAX_CART_ITEMS", "MAX_QUANTITY_PER_ITEM", "DEFAULT_DELIVERY_FEE"):
            assert current_app.config[key] == get_setting(key), key


# --- Item limits ----------------------------------------------------------------------------------------------------


def test_the_order_and_cart_line_limits_follow_the_setting(client, db, admin_claim_headers, ali, sample_product,
                                                           second_water):
    two_lines = ((sample_product, 2), (second_water, 1))
    assert bot_quote(client, ali, *two_lines).status_code == 200
    assert web_estimate(client, ali, *two_lines).status_code == 200

    # A subscription may not hold more products than one order: its cap comes down with the order cap.
    saved(client, admin_claim_headers, {"MAX_ORDER_ITEMS": 1, "MAX_CART_ITEMS": 1, "MAX_SUBSCRIPTION_ITEMS": 1})

    refused_order = client.post(ORDERS, json=bot_order(ali, *two_lines), headers=ali.headers)
    assert refused_order.status_code == 400, refused_order.get_data(as_text=True)
    assert "more than 1 items" in error_text(refused_order)
    assert Order.query.count() == 0
    refused_cart = web_estimate(client, ali, *two_lines)
    assert refused_cart.status_code == 400, refused_cart.get_data(as_text=True)
    assert "Maximum 1 items allowed in cart" in error_text(refused_cart)
    # One line is still fine.
    assert bot_quote(client, ali, (sample_product, 2)).status_code == 200

    reset(client, admin_claim_headers, ["MAX_ORDER_ITEMS", "MAX_CART_ITEMS", "MAX_SUBSCRIPTION_ITEMS"])
    created = client.post(ORDERS, json=bot_order(ali, *two_lines), headers=ali.headers)
    assert created.status_code == 201, created.get_data(as_text=True)


def test_a_lowered_cart_cap_still_shows_a_bigger_cart_on_the_cart_page(client, db, admin_claim_headers, ali,
                                                                      sample_product, second_water):
    """cart.js loadCart posts every browser-cart line to POST /products/bulk and shows only its error state on a
    refusal. Nothing caps the lines when a product is added, so after the cap comes down the page must still list a
    bigger cart (for the customer to remove lines); the quote is what refuses it."""
    saved(client, admin_claim_headers, {"MAX_ORDER_ITEMS": 1, "MAX_CART_ITEMS": 1, "MAX_SUBSCRIPTION_ITEMS": 1})

    page = client.post(
        "/api/v1/products/bulk", json={"product_ids": [sample_product.id, second_water.id], "language": "uz"}
    )
    assert page.status_code == 200, page.get_data(as_text=True)
    assert {row["id"] for row in page.get_json()["data"]["products"]} == {sample_product.id, second_water.id}

    refused = web_estimate(client, ali, (sample_product, 2), (second_water, 1))
    assert refused.status_code == 400, refused.get_data(as_text=True)


def test_a_cart_larger_than_an_order_is_refused_on_either_key(client, db, admin_claim_headers):
    lowered_order = save(client, admin_claim_headers, {"MAX_ORDER_ITEMS": 10})
    assert lowered_order.status_code == 400, lowered_order.get_data(as_text=True)
    assert lowered_order.get_json()["data"]["errors"] == {
        "MAX_CART_ITEMS": "Must not exceed the maximum products in one order (10)"
    }

    raised_cart = save(client, admin_claim_headers, {"MAX_CART_ITEMS": business_config.MAX_ORDER_ITEMS + 1})
    assert raised_cart.status_code == 400
    assert list(raised_cart.get_json()["data"]["errors"]) == ["MAX_CART_ITEMS"]

    saved(client, admin_claim_headers, {"MAX_ORDER_ITEMS": 10, "MAX_CART_ITEMS": 10})
    assert (get_setting("MAX_ORDER_ITEMS"), get_setting("MAX_CART_ITEMS")) == (10, 10)


def test_the_cart_page_caps_its_steppers_at_the_saved_per_product_maximum(client, db, admin_claim_headers):
    # The staff bot's sales stock grid (largest 50) may not offer more than one order line holds, so it comes down too.
    saved(client, admin_claim_headers, {"MAX_QUANTITY_PER_ITEM": 30,
                                        "SALES_STOCK_QTY_CHOICES": [0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30]})

    page = client.get("/cart")
    assert page.status_code == 200
    assert '"max_qty": 30' in page.get_data(as_text=True)


def test_an_order_line_above_the_saved_per_product_maximum_is_refused(client, db, admin_claim_headers, ali,
                                                                      sample_product):
    assert bot_quote(client, ali, (sample_product, 5)).status_code == 200

    # The keys that may not exceed the cap come down with it (the bot's subscription buttons: largest step 3 + 1; the
    # staff bot's sales stock and try-out grids).
    saved(client, admin_claim_headers, {"MAX_QUANTITY_PER_ITEM": 4, "REORDER_SUGGESTION_MAX_QTY": 4,
                                        "TELEGRAM_SUBSCRIPTION_QUANTITY_OFFSETS": [0, 1, 2, 3],
                                        "SALES_STOCK_QTY_CHOICES": [0, 1, 2, 3, 4],
                                        "SALES_TRYOUT_QTY_CHOICES": [0, 1, 2, 3, 4]})

    refused = client.post(ORDERS, json=bot_order(ali, (sample_product, 5)), headers=ali.headers)
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert Order.query.count() == 0


# --- "Your usual" -----------------------------------------------------------------------------------------------------


def test_the_your_usual_quantity_is_capped_by_the_setting(client, db, admin_claim_headers, ali, sample_product):
    delivered_with_lines(db, ali.user, get_utc_now() - timedelta(days=5), [(sample_product, 8)], paid=True)

    def suggested():
        response = client.get(QUICK_REORDER, headers=ali.headers)
        assert response.status_code == 200, response.get_data(as_text=True)
        return [row["suggested_quantity"] for row in response.get_json()["data"]["quick_reorder_suggestions"]]

    assert suggested() == [8]  # today's cap of 10 leaves the average alone

    saved(client, admin_claim_headers, {"REORDER_SUGGESTION_MAX_QTY": 3})
    assert suggested() == [3]

    # Never above what one order line may hold.
    above = save(client, admin_claim_headers, {"MAX_QUANTITY_PER_ITEM": 2})
    assert above.status_code == 400
    assert "REORDER_SUGGESTION_MAX_QTY" in above.get_json()["data"]["errors"]  # (the bot's buttons refuse it too)


def usual(client, customer, **query):
    """GET /orders/quick-reorder as the customer bot sends it (`limit` only), or with the `query` a client adds."""
    response = client.get(QUICK_REORDER, query_string=query, headers=customer.headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return [row["product_id"] for row in response.get_json()["data"]["quick_reorder_suggestions"]]


def test_your_usual_reads_the_saved_history_window(client, db, admin_claim_headers, ali, sample_product):
    delivered_with_lines(db, ali.user, get_utc_now() - timedelta(days=100), [(sample_product, 2)], paid=True)

    assert usual(client, ali, limit=1) == []  # today's 90 days leave the 100-day-old order out

    saved(client, admin_claim_headers, {"REORDER_SUGGESTION_HISTORY_DAYS": 120})
    assert usual(client, ali, limit=1) == [sample_product.id]
    # A client that names its own window still gets it.
    assert usual(client, ali, limit=1, period_days=30) == []

    reset(client, admin_claim_headers, ["REORDER_SUGGESTION_HISTORY_DAYS"])
    assert usual(client, ali, limit=1) == []


def test_the_suggestion_counts_are_the_code_values(client, db, admin_claim_headers, ali, sample_product,
                                                  second_water, monkeypatch):
    """Owner decision 33: how many suggestions a client gets when it does not say (5) and the most it may ask for (10)
    are code values again; only the history window stays on the Settings page."""
    when = get_utc_now() - timedelta(days=5)
    delivered_with_lines(db, ali.user, when, [(sample_product, 2), (second_water, 1)], paid=True)
    delivered_with_lines(db, ali.user, when, [(sample_product, 2)], paid=True)

    assert (cart_service.QUICK_REORDER_DEFAULT_COUNT, cart_service.QUICK_REORDER_MAX_COUNT) == (5, 10)
    assert usual(client, ali) == [sample_product.id, second_water.id]
    assert usual(client, ali, limit=1) == [sample_product.id]  # what the customer bot asks for
    monkeypatch.setattr(cart_service, "QUICK_REORDER_MAX_COUNT", 1)
    assert usual(client, ali, limit=10) == [sample_product.id]  # a client's larger ask is capped

    for key in ("REORDER_SUGGESTION_DEFAULT_COUNT", "REORDER_SUGGESTION_MAX_COUNT"):
        assert key not in REGISTRY
        refused = save(client, admin_claim_headers, {key: 3})
        assert refused.status_code == 400
        assert refused.get_json()["data"]["errors"] == {key: "Unknown setting"}


# --- Delivery fee ---------------------------------------------------------------------------------------------------


def test_the_saved_delivery_fee_is_quoted_and_charged(client, db, admin_claim_headers, ali, sample_product):
    fee_before = business_config.DEFAULT_DELIVERY_FEE
    quote = bot_quote(client, ali, (sample_product, 2))
    assert quote.status_code == 200
    assert quote.get_json()["data"]["pricing"]["delivery_fee"] == fee_before

    saved(client, admin_claim_headers, {"DEFAULT_DELIVERY_FEE": 7000})

    quote = bot_quote(client, ali, (sample_product, 2))
    assert quote.get_json()["data"]["pricing"]["delivery_fee"] == 7000
    web = web_estimate(client, ali, (sample_product, 2))
    assert web.status_code == 200, web.get_data(as_text=True)
    assert web.get_json()["data"]["estimate"]["pricing"]["delivery_fee"] == 7000

    created = client.post(ORDERS, json=bot_order(ali, (sample_product, 2)), headers=ali.headers)
    assert created.status_code == 201, created.get_data(as_text=True)
    order = Order.query.one()
    assert order.delivery_fee == Decimal("7000")
    assert order.total_amount == Decimal("30000") + Decimal("7000")

    # The order keeps its fee when the admin resets it.
    reset(client, admin_claim_headers, ["DEFAULT_DELIVERY_FEE"])
    assert bot_quote(client, ali, (sample_product, 2)).get_json()["data"]["pricing"]["delivery_fee"] == fee_before
    assert db.session.get(Order, order.id).delivery_fee == Decimal("7000")


# --- An order limit an active or paused subscription needs (owner decision 7) ---------------------------------------


def _subscription(db, customer, *pairs, status=SubscriptionStatus.ACTIVE):
    """SETUP ONLY: a subscription holding `pairs` ((product, quantity), ...) as its lines."""
    subscription = Subscription(
        subscription_number=f"SUB-LIMIT-{Subscription.query.count() + 1}",
        user_id=customer.user.id,
        status=status,
        name="Water",
        frequency=SubscriptionFrequency.WEEKLY,
        billing_amount=Decimal("30000.00"),
        next_delivery_date=local_date() + timedelta(days=7),
        delivery_address_id=customer.address.id,
        payment_method=PaymentMethod.CASH,
        start_date=datetime.now(UTC),
    )
    db.session.add(subscription)
    db.session.flush()
    for product, quantity in pairs:
        item = SubscriptionItem(
            subscription_id=subscription.id, product_id=product.id, quantity=quantity, unit_price=product.base_price
        )
        item.calculate_total()
        db.session.add(item)
    db.session.commit()
    return subscription


def _named(subscription, customer):
    user = customer.user
    return f"#{subscription.id} {user.full_name} ({user.phone})"


def test_an_order_limit_below_an_active_or_paused_subscription_is_refused_and_names_it(
        client, db, admin_claim_headers, ali, sample_product, second_water):
    two_lines = _subscription(db, ali, (sample_product, 6), (second_water, 1))
    bob = person(client.application, db, "+998935557102")
    one_line = _subscription(db, bob, (sample_product, 3))
    # A paused subscription bills again once it is resumed, so it counts like an active one (2b follow-up 1).
    paused = _subscription(db, bob, (sample_product, 9), (second_water, 9), status=SubscriptionStatus.PAUSED)
    for ended in (SubscriptionStatus.CANCELLED, SubscriptionStatus.EXPIRED):  # never billed again: never counts
        _subscription(db, bob, (sample_product, 9), (second_water, 9), status=ended)

    products = save(client, admin_claim_headers,
                    {"MAX_ORDER_ITEMS": 1, "MAX_CART_ITEMS": 1, "MAX_SUBSCRIPTION_ITEMS": 1})
    assert products.status_code == 400, products.get_data(as_text=True)
    body = products.get_json()
    assert body["data"]["error_code"] == "SETTINGS_INVALID"
    assert body["data"]["errors"] == {
        "MAX_ORDER_ITEMS": "Active or paused subscriptions hold more products than this; edit them first: "
        f"{_named(two_lines, ali)}, {_named(paused, bob)}"
    }

    # The keys that may not exceed the per-product cap come down with it, so only the subscriptions refuse the save.
    quantity = save(client, admin_claim_headers, {
        "MAX_QUANTITY_PER_ITEM": 2, "REORDER_SUGGESTION_MAX_QTY": 2, "TELEGRAM_SUBSCRIPTION_QUANTITY_OFFSETS": [0, 1],
        "SALES_STOCK_QTY_CHOICES": [0, 1, 2], "SALES_TRYOUT_QTY_CHOICES": [0, 1, 2],
    })
    assert quantity.status_code == 400, quantity.get_data(as_text=True)
    assert quantity.get_json()["data"]["errors"] == {
        "MAX_QUANTITY_PER_ITEM": "Active or paused subscriptions hold a larger quantity of one product than this; "
        f"edit them first: {_named(two_lines, ali)}, {_named(one_line, bob)}, {_named(paused, bob)}"
    }
    # Nothing was saved.
    assert (get_setting("MAX_ORDER_ITEMS"), get_setting("MAX_QUANTITY_PER_ITEM")) == (
        business_config.MAX_ORDER_ITEMS,
        business_config.MAX_QUANTITY_PER_ITEM,
    )

    # Editing the active one down to one line is not enough while the paused one still holds two.
    SubscriptionItem.query.filter_by(subscription_id=two_lines.id, product_id=second_water.id).delete()
    db.session.commit()  # SETUP ONLY: the admin's edit of the subscription
    still = save(client, admin_claim_headers, {"MAX_ORDER_ITEMS": 1, "MAX_CART_ITEMS": 1, "MAX_SUBSCRIPTION_ITEMS": 1})
    assert still.status_code == 400, still.get_data(as_text=True)
    assert still.get_json()["data"]["errors"] == {
        "MAX_ORDER_ITEMS": "Active or paused subscriptions hold more products than this; edit them first: "
        f"{_named(paused, bob)}"
    }

    # Once the paused one is edited down too, the same save goes through.
    SubscriptionItem.query.filter_by(subscription_id=paused.id, product_id=second_water.id).delete()
    db.session.commit()  # SETUP ONLY: the admin's edit of the subscription
    saved(client, admin_claim_headers, {"MAX_ORDER_ITEMS": 1, "MAX_CART_ITEMS": 1, "MAX_SUBSCRIPTION_ITEMS": 1})
    assert get_setting("MAX_ORDER_ITEMS") == 1


def test_raising_an_order_limit_or_resetting_it_upward_is_never_refused_by_a_subscription(
        client, db, admin_claim_headers, ali, sample_product, second_water):
    saved(client, admin_claim_headers, {"MAX_QUANTITY_PER_ITEM": 30,
                                        "SALES_STOCK_QTY_CHOICES": [0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30]})
    _subscription(db, ali, (sample_product, 40))  # SETUP ONLY: already above the saved cap

    saved(client, admin_claim_headers, {"MAX_QUANTITY_PER_ITEM": 35})  # raised, still below the 40: allowed
    reset(client, admin_claim_headers, ["MAX_QUANTITY_PER_ITEM"])  # back up to the default
    assert get_setting("MAX_QUANTITY_PER_ITEM") == business_config.MAX_QUANTITY_PER_ITEM


def test_a_reset_that_lowers_an_order_limit_below_an_active_subscription_is_refused(client, db, admin_claim_headers,
                                                                                    ali, sample_product):
    raised = business_config.MAX_QUANTITY_PER_ITEM * 2
    saved(client, admin_claim_headers, {"MAX_QUANTITY_PER_ITEM": raised})
    between = _subscription(db, ali, (sample_product, business_config.MAX_QUANTITY_PER_ITEM + 1))

    refused = client.post(RESET, json={"keys": ["MAX_QUANTITY_PER_ITEM"]}, headers=admin_claim_headers)

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["error_code"] == "SETTINGS_INVALID"
    assert refused.get_json()["data"]["errors"] == {
        "MAX_QUANTITY_PER_ITEM": "Active or paused subscriptions hold a larger quantity of one product than this; "
        f"edit them first: {_named(between, ali)}"
    }
    assert get_setting("MAX_QUANTITY_PER_ITEM") == raised  # the override stays


def test_the_refusal_names_the_first_twenty_subscriptions_and_counts_the_rest(client, db, admin_claim_headers, ali,
                                                                              sample_product, second_water):
    subscriptions = [_subscription(db, ali, (sample_product, 1), (second_water, 1)) for _ in range(22)]

    refused = save(client, admin_claim_headers,
                   {"MAX_ORDER_ITEMS": 1, "MAX_CART_ITEMS": 1, "MAX_SUBSCRIPTION_ITEMS": 1})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    named = ", ".join(_named(subscription, ali) for subscription in subscriptions[:20])
    assert refused.get_json()["data"]["errors"] == {
        "MAX_ORDER_ITEMS": "Active or paused subscriptions hold more products than this; edit them first: "
        f"{named} and 2 more"
    }


# --- The emergency-order route is gone (owner decision 6) -----------------------------------------------------------


def test_the_emergency_route_and_its_settings_are_gone(client, db, admin_claim_headers, ali, sample_product):
    ali.user.is_premium = True
    db.session.commit()

    gone = client.post(EMERGENCY, json=bot_order(ali, (sample_product, 2)), headers=ali.headers)

    assert gone.status_code in (404, 405), gone.get_data(as_text=True)
    assert Order.query.count() == 0
    for key in ("EMERGENCY_DELIVERY_FEE", "EMERGENCY_DELIVERY_HOURS", "EMERGENCY_ORDER_DAILY_LIMIT",
                "EMERGENCY_ORDER_RATE_LIMIT"):
        assert key not in REGISTRY
        assert save(client, admin_claim_headers, {key: 1}).get_json()["data"]["errors"] == {key: "Unknown setting"}
