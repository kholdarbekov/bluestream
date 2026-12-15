"""The Dispatch board shows a zone-held order with the red tag, never with a release time (owner 2026-12-14).

A dated Confirmed order with no Delivery row whose address the delivery zone refuses
(`OrderZoneService.zone_hold`) is never released to drivers. `GET /admin/dispatch/snapshot` (what Dispatch.js polls)
publishes `delivery_zone_hold` on every `scheduled`, `orders` and `unmapped` entry, the field name the admin Orders
payloads use, and a held entry's `release_at` is null: `OrderScheduleService.published_release_at` has no instant to
quote for it, so the Orders drawer (`GET /admin/orders/<id>`) agrees.

The out-of-zone pin is set with a core UPDATE past the ORM zone listener (SETUP ONLY), as in
tests/integration/test_zone_refusal_creation_api.py.
"""

from datetime import date, timedelta

import pytest

from business_app.models.order import Order
from business_app.models.user import UserAddress
from shared.enums import OrderStatus
from tests.zone_address_builders import in_zone_address

pytestmark = pytest.mark.integration

SNAPSHOT = "/api/v1/admin/dispatch/snapshot"
ORDER_DETAIL = "/api/v1/admin/orders/{}"

# Samarkand: outside TASHKENT_POLYGON.
OUTSIDE = (39.6542, 66.9597)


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


def _dated_order(db, user_id, delivery_date, pin):
    """A Confirmed order dated `delivery_date`, no Delivery row, on a fresh saved address re-pinned to `pin`
    (`"inside"` keeps the in-zone pin)."""
    address = in_zone_address(db, user_id)
    order = Order(
        user_id=user_id,
        status=OrderStatus.CONFIRMED,
        total_amount=30000,
        delivery_date=delivery_date,
        delivery_address_id=address.id,
        order_source="admin",
    )
    db.session.add(order)
    db.session.commit()
    if pin != "inside":
        _move(db, address.id, pin)
    return order.id


def _board(client, headers, day):
    resp = client.get(f"{SNAPSHOT}?date={day.isoformat()}", headers=headers)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["data"]


def _entry(entries, order_id):
    return next(e for e in entries if e["order_id"] == order_id)


def test_a_zone_held_scheduled_order_carries_the_tag_and_no_release_time(client, db, admin_user, admin_claim_headers):
    # Two days out: the release instant (that day's first shift start) is ahead of the wall clock at any hour.
    day = date.today() + timedelta(days=2)
    held = _dated_order(db, admin_user.id, day, OUTSIDE)
    twin = _dated_order(db, admin_user.id, day, "inside")

    board = _board(client, admin_claim_headers, day)

    held_entry = _entry(board["scheduled"], held)
    assert held_entry["delivery_zone_hold"] is True
    assert held_entry["release_at"] is None
    assert held_entry["delivery_date"] == day.isoformat()

    twin_entry = _entry(board["scheduled"], twin)
    assert twin_entry["delivery_zone_hold"] is False
    assert twin_entry["release_at"] is not None

    # The map pin (`orders[]`, OperationsMap's popup) carries the same answer.
    assert _entry(board["orders"], held)["delivery_zone_hold"] is True
    assert _entry(board["orders"], twin)["delivery_zone_hold"] is False
    assert held not in [p["order_id"] for p in board["pool"]]


def test_an_unpinned_order_is_held_on_the_not_on_the_map_list(client, db, admin_user, admin_claim_headers):
    day = date.today() + timedelta(days=2)
    unpinned = _dated_order(db, admin_user.id, day, None)

    board = _board(client, admin_claim_headers, day)

    entry = _entry(board["unmapped"], unpinned)
    assert entry["reason"] == "no_coordinates"
    assert entry["delivery_zone_hold"] is True
    assert _entry(board["scheduled"], unpinned)["release_at"] is None


def test_the_orders_drawer_quotes_no_release_time_for_a_held_order(client, db, admin_user, admin_claim_headers):
    day = date.today() + timedelta(days=2)
    held = _dated_order(db, admin_user.id, day, OUTSIDE)
    twin = _dated_order(db, admin_user.id, day, "inside")

    held_detail = client.get(ORDER_DETAIL.format(held), headers=admin_claim_headers).get_json()["data"]["order"]
    twin_detail = client.get(ORDER_DETAIL.format(twin), headers=admin_claim_headers).get_json()["data"]["order"]

    assert held_detail["delivery_zone_hold"] is True
    assert held_detail["awaiting_release"] is True
    assert held_detail["release_at"] is None
    assert twin_detail["delivery_zone_hold"] is False
    assert twin_detail["awaiting_release"] is True
    assert twin_detail["release_at"] is not None
