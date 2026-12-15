"""The `orders` group's edit window and hourly order-check thresholds on the admin Settings page (spec 2026-12-13).

Each value is saved through `PATCH /api/v1/admin/settings` the way the admin UI saves it (an admin role CLAIM), then
the consumer's real path answers by it: the order page (`GET /admin/orders/<id>`, `edit_window_remaining_hours`) and
the Edit Items preview (`POST /admin/orders/<id>/edit-preview`) for ORDER_EDIT_WINDOW_HOURS; the hourly
`monitor_order_anomalies` task for LARGE_ORDER_THRESHOLD_UZS and ORDER_ANOMALY_MAX_ORDERS_PER_HOUR. With no row each
answers exactly as before the Settings page existed (72 h, 500 000 UZS, more than 3 orders an hour).
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from business_app.models.order import Order, OrderItem
from business_app.tasks import order_tasks
from shared import business_config
from shared.enums import OrderStatus, PaymentMethod
from shared.settings import get_setting

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client(use_cookies=False)


def saved(client, admin, changes):
    response = client.patch(SETTINGS, json={"changes": changes}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def reset(client, admin, keys):
    response = client.post(RESET, json={"keys": keys}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _order(db, user, product, *, total, created_at=None, delivered_hours_ago=None):
    """A cash order of `product` x1 at `total`; with `delivered_hours_ago`, delivered (and paid) that long ago."""
    amount = Decimal(total)
    order = Order(
        user_id=user.id,
        status=OrderStatus.DELIVERED if delivered_hours_ago is not None else OrderStatus.CONFIRMED,
        subtotal=amount,
        discount_amount=Decimal("0.00"),
        delivery_fee=Decimal("0.00"),
        loyalty_discount=Decimal("0.00"),
        total_amount=amount,
        payment_method=PaymentMethod.CASH,
        is_paid=delivered_hours_ago is not None,
        created_at=created_at or datetime.now(UTC),
    )
    if delivered_hours_ago is not None:
        order.paid_at = datetime.now(UTC) - timedelta(hours=delivered_hours_ago)
    db.session.add(order)
    db.session.flush()
    db.session.add(
        OrderItem(
            order_id=order.id,
            product_id=product.id,
            quantity=1,
            unit_price=amount,
            discount_amount=Decimal("0.00"),
            total_price=amount,
        )
    )
    db.session.commit()
    return order


def _edit_preview(client, admin, order):
    """The Edit Items preview exactly as Orders.js sends it: one line, one more unit."""
    item = order.order_items[0]
    payload = {
        "items": [{"orderItemId": item.id, "productId": item.product_id, "quantity": item.quantity + 1}],
        "reason": "customer asked for one more",
    }
    response = client.post(f"/api/v1/admin/orders/{order.id}/edit-preview", json=payload, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def _order_page(client, admin, order):
    response = client.get(f"/api/v1/admin/orders/{order.id}", headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]["order"]


def _expired(preview):
    return any("edit_window_expired" in reason for reason in preview["blocking_reasons"])


def test_with_no_row_every_value_is_the_one_the_code_used_before(app):
    with app.app_context():
        assert get_setting("ORDER_EDIT_WINDOW_HOURS") == business_config.ORDER_EDIT_WINDOW_HOURS == 72
        assert get_setting("LARGE_ORDER_THRESHOLD_UZS") == business_config.LARGE_ORDER_THRESHOLD_UZS == 500000
        assert get_setting("ORDER_ANOMALY_MAX_ORDERS_PER_HOUR") == 3


def test_the_saved_edit_window_opens_and_closes_edit_items_on_a_delivered_order(
    client, db, admin_claim_headers, sample_user, sample_product
):
    order = _order(db, sample_user, sample_product, total="20000.00", delivered_hours_ago=100)

    # No row: 72 h, so an order delivered 100 h ago is past its window.
    assert _expired(_edit_preview(client, admin_claim_headers, order))
    page = _order_page(client, admin_claim_headers, order)
    assert page["is_editable"] is False
    assert page["edit_window_remaining_hours"] == 0.0

    saved(client, admin_claim_headers, {"ORDER_EDIT_WINDOW_HOURS": 120})
    assert not _expired(_edit_preview(client, admin_claim_headers, order))
    page = _order_page(client, admin_claim_headers, order)
    assert page["is_editable"] is True
    assert 19.0 < page["edit_window_remaining_hours"] <= 20.0

    reset(client, admin_claim_headers, ["ORDER_EDIT_WINDOW_HOURS"])
    assert _expired(_edit_preview(client, admin_claim_headers, order))


def test_a_zero_edit_window_is_refused(client, db, admin_claim_headers):
    response = client.patch(SETTINGS, json={"changes": {"ORDER_EDIT_WINDOW_HOURS": 0}}, headers=admin_claim_headers)
    assert response.status_code == 400, response.get_data(as_text=True)
    assert "ORDER_EDIT_WINDOW_HOURS" in response.get_data(as_text=True)


def _flagged(result):
    assert "error" not in result, result
    return sorted(anomaly["type"] for anomaly in result["anomalies"])


def test_the_hourly_order_check_flags_by_the_saved_thresholds(
    client, db, admin_claim_headers, sample_user, sample_product
):
    for _ in range(2):
        _order(db, sample_user, sample_product, total="60000.00")

    # No row: 2 orders in an hour is not "more than 3"; 60 000 is not above 500 000.
    assert _flagged(order_tasks.monitor_order_anomalies.run()) == []

    saved(client, admin_claim_headers, {"ORDER_ANOMALY_MAX_ORDERS_PER_HOUR": 1, "LARGE_ORDER_THRESHOLD_UZS": 50000})
    assert _flagged(order_tasks.monitor_order_anomalies.run()) == ["excessive_orders", "large_order", "large_order"]

    saved(client, admin_claim_headers, {"ORDER_ANOMALY_MAX_ORDERS_PER_HOUR": 2, "LARGE_ORDER_THRESHOLD_UZS": 60000})
    assert _flagged(order_tasks.monitor_order_anomalies.run()) == []  # both are "more than", not "at least"

    reset(client, admin_claim_headers, ["ORDER_ANOMALY_MAX_ORDERS_PER_HOUR", "LARGE_ORDER_THRESHOLD_UZS"])
    assert _flagged(order_tasks.monitor_order_anomalies.run()) == []
