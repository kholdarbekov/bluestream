"""The `orders` group's new-order, order-list and price-change settings on the admin Settings page (spec 2026-12-13).

Each value is saved through `PATCH /api/v1/admin/settings` the way the admin UI saves it (an admin role CLAIM), then
the consumer's real path answers by it: the `auto_confirm_pending_orders` sweep (ORDER_AUTO_CONFIRM_AFTER_MINUTES),
the Redis hold `POST /orders/` writes (INVENTORY_RESERVATION_TTL), the admin order list `GET /admin/orders`
(ORDER_ITEMS_SUMMARY_LIMIT), and the Price changes page: `GET /admin/settings/client` publishes the form's starting
values and `POST /admin/price-changes` without them stores them (PRICE_CHANGE_DEFAULT_*). With no row each answers
exactly as before the Settings page existed (15 min, 1800 s, 3 lines, 7 and 14 days).
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from business_app.models.order import Order, OrderItem
from business_app.models.payment import Payment
from business_app.models.product import Product
from business_app.models.user import UserAddress
from business_app.services.inventory_service import InventoryService
from business_app.tasks.order_tasks import auto_confirm_pending_orders
from business_app.utils.local_windows import local_date
from shared import business_config
from shared.enums import OrderStatus, PaymentMethod, PaymentStatus
from shared.redis_keyspace import RedisKeyspace
from shared.settings import get_setting
from tests.integration.price_courtesy_builders import person

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
CLIENT_SETTINGS = "/api/v1/admin/settings/client"
RESET = "/api/v1/admin/settings/reset"
ORDERS = "/api/v1/orders/"
ADMIN_ORDERS = "/api/v1/admin/orders"
PRICE_CHANGES = "/api/v1/admin/price-changes"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client(use_cookies=False)


def save(client, admin, changes):
    return client.patch(SETTINGS, json={"changes": changes}, headers=admin)


def saved(client, admin, changes):
    response = save(client, admin, changes)
    assert response.status_code == 200, response.get_data(as_text=True)


def reset(client, admin, keys):
    response = client.post(RESET, json={"keys": keys}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


# --- Zero rows: today's values ---------------------------------------------------------------------------------------


def test_with_no_row_every_value_is_the_one_the_code_used_before(app):
    assert get_setting("ORDER_AUTO_CONFIRM_AFTER_MINUTES") == 15
    assert get_setting("INVENTORY_RESERVATION_TTL") == 1800
    assert InventoryService().reservation_ttl == 1800
    assert get_setting("ORDER_ITEMS_SUMMARY_LIMIT") == 3
    assert get_setting("PRICE_CHANGE_DEFAULT_REMINDER_LEAD_DAYS") == 7
    assert get_setting("PRICE_CHANGE_DEFAULT_COURTESY_DAYS") == 14


# --- ORDER_AUTO_CONFIRM_AFTER_MINUTES: the auto-confirm sweep ------------------------------------------------------


def _pending_cash_order(db, user, *, minutes_old):
    """A PENDING cash order placed `minutes_old` ago, with an in-zone address (what CONFIRMED requires) and a
    future delivery date (no delivery row is due), the shape the sweep confirms."""
    address = UserAddress(
        user_id=user.id,
        title="Home",
        full_address="Amir Temur 1",
        street_address="Amir Temur 1",
        city="Tashkent",
        latitude=41.31,
        longitude=69.28,
        is_default=True,
    )
    db.session.add(address)
    db.session.flush()
    order = Order(
        user_id=user.id,
        status=OrderStatus.PENDING,
        subtotal=Decimal("25000.00"),
        total_amount=Decimal("25000.00"),
        payment_method=PaymentMethod.CASH,
        delivery_address_id=address.id,
        delivery_date=date.today() + timedelta(days=3),
        order_source="web",
    )
    db.session.add(order)
    db.session.flush()
    order.created_at = datetime.now(UTC) - timedelta(minutes=minutes_old)
    db.session.add(
        Payment(
            order_id=order.id,
            user_id=user.id,
            amount=order.total_amount,
            payment_method=PaymentMethod.CASH,
            status=PaymentStatus.PENDING,
        )
    )
    db.session.commit()
    return order


def test_the_sweep_confirms_a_waiting_order_only_after_the_saved_minutes(client, db, admin_claim_headers, sample_user):
    order = _pending_cash_order(db, sample_user, minutes_old=20)

    # The stock hold must outlast the longer wait plus the 10-minute check (owner decision 8), so it goes up with it.
    saved(client, admin_claim_headers, {"ORDER_AUTO_CONFIRM_AFTER_MINUTES": 30, "INVENTORY_RESERVATION_TTL": 2400})
    assert auto_confirm_pending_orders()["confirmed_count"] == 0
    db.session.refresh(order)
    assert order.status == OrderStatus.PENDING

    # Back to the default 15: the 20-minute-old order is now due.
    reset(client, admin_claim_headers, ["ORDER_AUTO_CONFIRM_AFTER_MINUTES", "INVENTORY_RESERVATION_TTL"])
    assert auto_confirm_pending_orders()["confirmed_count"] == 1
    db.session.refresh(order)
    assert order.status == OrderStatus.CONFIRMED


def test_the_auto_confirm_minutes_are_bounded(client, admin_claim_headers):
    for refused in (0, 1441):
        response = save(client, admin_claim_headers, {"ORDER_AUTO_CONFIRM_AFTER_MINUTES": refused})
        assert response.status_code == 400, refused
    assert get_setting("ORDER_AUTO_CONFIRM_AFTER_MINUTES") == 15


# --- INVENTORY_RESERVATION_TTL: the hold a new order writes ----------------------------------------------------------


def _hold_ttl(order_id, product_id):
    redis_client = InventoryService()._get_redis_client()
    assert redis_client is not None, "the suite's test Redis must be reachable"
    return redis_client.ttl(RedisKeyspace.inventory_reservation(order_id, product_id))


def _bot_order(customer, product):
    """The customer bot's confirm (`telegram_bot/handlers/orders.py`): method, source, the cart's lines."""
    return {
        "delivery_address_id": customer.address.id,
        "payment_method": "cash",
        "source": "telegram",
        "items": [{"product_id": product.id, "quantity": 2}],
    }


def test_a_new_order_holds_its_stock_for_the_saved_time(app, client, db, admin_claim_headers, sample_product):
    customer = person(app, db, "+998935557201")

    # 1500 s is the shortest hold today's auto-confirm allows: 60 x (15 min wait + the 10-minute check).
    saved(client, admin_claim_headers, {"INVENTORY_RESERVATION_TTL": 1500})
    created = client.post(ORDERS, json=_bot_order(customer, sample_product), headers=customer.headers)
    assert created.status_code == 201, created.get_data(as_text=True)
    first = Order.query.order_by(Order.id.desc()).first()
    assert 1490 <= _hold_ttl(first.id, sample_product.id) <= 1500

    reset(client, admin_claim_headers, ["INVENTORY_RESERVATION_TTL"])
    created = client.post(ORDERS, json=_bot_order(customer, sample_product), headers=customer.headers)
    assert created.status_code == 201, created.get_data(as_text=True)
    second = Order.query.order_by(Order.id.desc()).first()
    assert second.id != first.id
    assert 1790 <= _hold_ttl(second.id, sample_product.id) <= 1800


def test_a_hold_shorter_than_the_auto_confirm_wait_is_refused_whichever_key_is_saved(client, admin_claim_headers):
    """Owner decision 8: the hold must last 60 x (auto-confirm wait + how often the check runs) seconds, or the bottles
    count as free while the order still waits. Today's values pass (1800 >= 60 x (15 + 10)); each of the three keys
    can break the rule, and the refusal sits on the hold."""
    least = (
        "Must be at least {} seconds: the auto-confirm wait ({} min) plus how often the auto-confirm check runs ({} min)"
    )

    for changes, words in (
        ({"INVENTORY_RESERVATION_TTL": 1499}, least.format(1500, 15, 10)),
        ({"ORDER_AUTO_CONFIRM_AFTER_MINUTES": 25}, least.format(2100, 25, 10)),
        ({"SCHEDULE_AUTO_CONFIRM_ORDERS_EVERY_MINUTES": 30}, least.format(2700, 15, 30)),
    ):
        response = save(client, admin_claim_headers, changes)
        assert response.status_code == 400, changes
        assert response.get_json()["data"]["errors"] == {"INVENTORY_RESERVATION_TTL": words}, changes

    assert (
        get_setting("INVENTORY_RESERVATION_TTL"),
        get_setting("ORDER_AUTO_CONFIRM_AFTER_MINUTES"),
        get_setting("SCHEDULE_AUTO_CONFIRM_ORDERS_EVERY_MINUTES"),
    ) == (1800, 15, 10)
    # Raised together, the longer wait goes through.
    saved(client, admin_claim_headers, {"ORDER_AUTO_CONFIRM_AFTER_MINUTES": 25, "INVENTORY_RESERVATION_TTL": 2100})


# --- ORDER_ITEMS_SUMMARY_LIMIT: the admin order list -----------------------------------------------------------------


def _six_line_order(db, order, sample_category, sample_product):
    products = [sample_product]
    for n in range(2, 7):
        product = Product(
            name=f"Product {n}", category_id=sample_category.id, size="19L", base_price=Decimal("15000.00"),
            is_active=True,
        )
        db.session.add(product)
        db.session.flush()
        products.append(product)
    for quantity, product in enumerate(products, start=1):
        db.session.add(
            OrderItem(
                order_id=order.id, product_id=product.id, quantity=quantity, unit_price=Decimal("15000.00"),
                discount_amount=Decimal("0.00"), total_price=Decimal("15000.00") * quantity,
            )
        )
    db.session.commit()


def _listed_row(client, admin, order_id):
    response = client.get(ADMIN_ORDERS, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.get_json()["data"]
    rows = data["items"] if isinstance(data, dict) else data
    return next(row for row in rows if row["id"] == order_id)


def test_the_admin_order_list_shows_the_saved_number_of_products(client, db, admin_claim_headers, sample_order,
                                                                 sample_category, sample_product):
    _six_line_order(db, sample_order, sample_category, sample_product)
    assert len(_listed_row(client, admin_claim_headers, sample_order.id)["items_summary"]) == 3

    saved(client, admin_claim_headers, {"ORDER_ITEMS_SUMMARY_LIMIT": 5})
    assert len(_listed_row(client, admin_claim_headers, sample_order.id)["items_summary"]) == 5

    reset(client, admin_claim_headers, ["ORDER_ITEMS_SUMMARY_LIMIT"])
    assert len(_listed_row(client, admin_claim_headers, sample_order.id)["items_summary"]) == 3


# --- PRICE_CHANGE_DEFAULT_*: the Price changes form and the save ----------------------------------------------------


def _price_change_body(product, **lengths):
    """The admin modal's body (PriceChangeFormModal `toPayload`), here without lengths unless given."""
    today = local_date()
    return {
        "announce_on": (today + timedelta(days=7)).isoformat(),
        "change_on": (today + timedelta(days=35)).isoformat(),
        "items": [{"product_id": product.id, "new_price": 20000, "courtesy_cap": 2}],
        **lengths,
    }


def _scheduled_lengths(client, admin, body):
    response = client.post(PRICE_CHANGES, json=body, headers=admin)
    assert response.status_code == 201, response.get_data(as_text=True)
    row = response.get_json()["data"]["price_change"]
    return row["id"], row["reminder_lead_days"], row["courtesy_days"]


def _cancel(client, admin, price_change_id):
    response = client.post(f"{PRICE_CHANGES}/{price_change_id}/cancel", json={}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def test_the_price_change_form_starts_at_the_saved_lengths_and_a_save_without_them_stores_them(
    client, db, admin_claim_headers, sample_product
):
    published = client.get(CLIENT_SETTINGS, headers=admin_claim_headers).get_json()["data"]
    assert (published["PRICE_CHANGE_DEFAULT_REMINDER_LEAD_DAYS"], published["PRICE_CHANGE_DEFAULT_COURTESY_DAYS"]) == (
        7,
        14,
    )
    pc_id, lead, courtesy = _scheduled_lengths(client, admin_claim_headers, _price_change_body(sample_product))
    assert (lead, courtesy) == (7, 14)
    _cancel(client, admin_claim_headers, pc_id)

    saved(
        client,
        admin_claim_headers,
        {"PRICE_CHANGE_DEFAULT_REMINDER_LEAD_DAYS": 5, "PRICE_CHANGE_DEFAULT_COURTESY_DAYS": 21},
    )
    published = client.get(CLIENT_SETTINGS, headers=admin_claim_headers).get_json()["data"]
    assert (published["PRICE_CHANGE_DEFAULT_REMINDER_LEAD_DAYS"], published["PRICE_CHANGE_DEFAULT_COURTESY_DAYS"]) == (
        5,
        21,
    )
    pc_id, lead, courtesy = _scheduled_lengths(client, admin_claim_headers, _price_change_body(sample_product))
    assert (lead, courtesy) == (5, 21)
    _cancel(client, admin_claim_headers, pc_id)

    # What the admin types on the form wins over the starting value.
    body = _price_change_body(sample_product, reminder_lead_days=10, courtesy_days=30)
    pc_id, lead, courtesy = _scheduled_lengths(client, admin_claim_headers, body)
    assert (lead, courtesy) == (10, 30)


def test_a_saved_reminder_default_is_still_checked_against_the_dates(client, db, admin_claim_headers, sample_product):
    # A 28-day announce-to-change gap: a reminder 30 days ahead falls before the announcement.
    saved(client, admin_claim_headers, {"PRICE_CHANGE_DEFAULT_REMINDER_LEAD_DAYS": 30})
    response = client.post(PRICE_CHANGES, json=_price_change_body(sample_product), headers=admin_claim_headers)
    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["error_code"] == "PRICE_CHANGE_REMINDER_INVALID"


def test_the_courtesy_default_cannot_pass_the_courtesy_ceiling(client, admin_claim_headers):
    ceiling = business_config.PRICE_CHANGE_MAX_COURTESY_DAYS
    refused = save(client, admin_claim_headers, {"PRICE_CHANGE_DEFAULT_COURTESY_DAYS": ceiling + 1})
    assert refused.status_code == 400, refused.get_data(as_text=True)
    saved(client, admin_claim_headers, {"PRICE_CHANGE_DEFAULT_COURTESY_DAYS": ceiling})
    assert get_setting("PRICE_CHANGE_DEFAULT_COURTESY_DAYS") == ceiling
