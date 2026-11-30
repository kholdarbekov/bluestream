"""The order-edit preview names every line the edit moves on the driver's trip, the returnable one first, and each
balance change by its product (the Orders page reads `trip_effect.lines` and `bottle_balance.changes[].product_name`).

Driven through the route the admin Orders page calls, with the body Orders.js sends.
"""

from datetime import UTC, datetime, timedelta

import pytest

from business_app.models.bottle import DriverBottleSessionUnit
from shared.enums import DeliveryStatus, OrderStatus
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    big,
    bind,
    delivery_for,
    driver,
    order_with_lines,
    small,
    trip,
)

pytestmark = pytest.mark.integration

PREVIEW = "/api/v1/admin/orders/{}/edit-preview"


def _trip_with_ten_litre_line(db, driver, small):  # noqa: F811
    """An open trip with 10 bottles and a 10 L line made before the order below was delivered."""
    s = trip(db, driver, bottles=10, units={small.id: 12})
    for line in DriverBottleSessionUnit.query.filter_by(session_id=s.id):
        line.created_at = datetime.now(UTC) - timedelta(hours=2)
    db.session.commit()
    return s


def _delivered_order(db, customer, lines, carrier, session):
    order = order_with_lines(db, customer, lines, status=OrderStatus.DELIVERED)
    delivered = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    delivery = delivery_for(db, order, carrier, DeliveryStatus.DELIVERED)
    delivery.delivered_at = delivered
    delivery.actual_delivery_time = delivered
    db.session.commit()
    bind(db, session, order, carrier)
    return order


def _body(order, quantities):
    """What Orders.js sends: every line of the order, with `quantities` ({product id: new quantity}) applied."""
    return {
        "items": [
            {
                "orderItemId": item.id,
                "productId": item.product_id,
                "quantity": quantities.get(item.product_id, item.quantity),
            }
            for item in order.order_items
        ],
        "reason": "Customer changed the order at the door",
    }


def test_the_preview_names_both_trip_lines(
    client, db, admin_claim_headers, driver, big, small, sample_user
):  # noqa: F811
    s = _trip_with_ten_litre_line(db, driver, small)
    order = _delivered_order(db, sample_user, [(big, 3), (small, 2)], driver, s)

    r = client.post(PREVIEW.format(order.id), json=_body(order, {big.id: 5, small.id: 1}), headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    summary = r.get_json()["data"]["cascade_summary"]
    assert summary["trip_effect"]["lines"] == [
        {"product_id": big.id, "product_name": "19 Litr suv", "delta": 2.0},
        {"product_id": small.id, "product_name": "10 Litr suv", "delta": -1},
    ]
    assert summary["trip_effect"]["bottles"] == 2.0
    assert summary["trip_effect"]["units"] == [{"product_id": small.id, "product_name": "10 Litr suv", "delta": -1}]
    assert summary["bottle_balance"]["changes"] == [
        {"product_id": big.id, "product_name": "19 Litr suv", "delta_bottles": 2.0}
    ]


def test_a_ten_litre_only_edit_has_no_returnable_line(
    client, db, admin_claim_headers, driver, big, small, sample_user
):  # noqa: F811
    s = _trip_with_ten_litre_line(db, driver, small)
    order = _delivered_order(db, sample_user, [(big, 3), (small, 2)], driver, s)

    r = client.post(PREVIEW.format(order.id), json=_body(order, {small.id: 4}), headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    summary = r.get_json()["data"]["cascade_summary"]
    assert summary["trip_effect"]["lines"] == [{"product_id": small.id, "product_name": "10 Litr suv", "delta": 2}]
    assert summary["trip_effect"]["bottles"] == 0.0
    assert summary["bottle_balance"]["changes"] == []
