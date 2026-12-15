"""The admin flag of an order the delivery zone holds (zone refusal, owner 2026-12-14, decisions 2-3; plan
docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §6, Batch C).

The flag is derived: `OrderZoneService.zone_hold(order)` (an open order, Pending / Confirmed / Preparing, with no
delivery row, whose address the zone refuses). The Orders page reads it only from what the backend publishes:
- every `GET /admin/orders` row and the `GET /admin/orders/<id>` detail carry `delivery_zone_hold`, from the one
  helper both payloads share (`order_zone_fields`);
- `GET /admin/orders?zone_hold=true`, the page's "Outside delivery zone" toggle, lists exactly those orders;
- the user detail's `recent_orders` rows are `serialize_order_admin` rows too, so they carry it.

The fixture is one order per case. The expected set is the ruling, named by hand (`HELD`), and each published flag is
also checked against the real rule, never a copy of it. Legacy out-of-zone pins are written with a core UPDATE: the ORM
zone listener refuses such a write. Admin routes get a role-claim token. Nothing external is called.
"""

from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import update

from business_app.models.delivery import Delivery
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.services.order_zone_service import OrderZoneService
from shared.constants import DISPLAY_TIMEZONE
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod

pytestmark = [pytest.mark.integration, pytest.mark.api]

ORDERS = "/api/v1/admin/orders"
ORDER_DETAIL = "/api/v1/admin/orders/{}"
USER_DETAIL = "/api/v1/admin/users/{}"

# What the Orders page sends on first load (admin_ui/src/pages/Orders.js, `adminService.getOrders`): the empty search
# and status go along as empty strings.
ORDERS_PAGE_QUERY = {"page": 1, "per_page": 20, "search": "", "status": ""}
# The same, with the "Outside delivery zone" toggle on.
ZONE_HOLD_QUERY = {**ORDERS_PAGE_QUERY, "zone_hold": "true"}

IN_ZONE = (41.2995, 69.2401)
SAMARKAND = (39.6542, 66.9597)

# The ruling: which of the fixture's orders the zone holds.
HELD = {"pending_out", "confirmed_out", "preparing_out", "pending_no_pin"}


def _address(db, user, title, pin):
    """A saved address. An out-of-zone pin (or None) is a legacy row, written with a core UPDATE."""
    address = UserAddress(
        user_id=user.id,
        title=title,
        full_address=f"{title} ko'chasi 1",
        city="Toshkent",
        latitude=IN_ZONE[0],
        longitude=IN_ZONE[1],
    )
    db.session.add(address)
    db.session.commit()
    if pin != IN_ZONE:
        latitude, longitude = pin if pin is not None else (None, None)
        db.session.execute(
            update(UserAddress).where(UserAddress.id == address.id).values(latitude=latitude, longitude=longitude)
        )
        db.session.commit()
        db.session.expire(address)
    return address


def _order(db, user, number, address, *, status, delivery_status=None, driver=None):
    due = datetime.now(ZoneInfo(DISPLAY_TIMEZONE)).date() + timedelta(days=1)
    order = Order(
        user_id=user.id,
        order_number=number,
        status=status,
        subtotal=Decimal("45000.00"),
        delivery_fee=Decimal("0.00"),
        total_amount=Decimal("45000.00"),
        payment_method=PaymentMethod.CASH,
        delivery_address_id=address.id,
        delivery_date=due,
    )
    db.session.add(order)
    db.session.flush()
    if delivery_status is not None:
        db.session.add(
            Delivery(
                order_id=order.id,
                status=delivery_status,
                delivery_person_id=driver.id if delivery_status == DeliveryStatus.DELIVERED else None,
                scheduled_date=datetime.combine(due, time(9, 0), tzinfo=ZoneInfo(DISPLAY_TIMEZONE)),
                scheduled_time_slot="09:00-12:00",
            )
        )
    db.session.commit()
    return order


@pytest.fixture
def orders(db, sample_user, delivery_driver):
    inside = _address(db, sample_user, "Uy", IN_ZONE)
    outside = _address(db, sample_user, "Dacha", SAMARKAND)
    unpinned = _address(db, sample_user, "Ofis", None)
    return {
        # Held: open, no delivery row, the zone refuses the address.
        "pending_out": _order(db, sample_user, "ZH-PENDING-OUT", outside, status=OrderStatus.PENDING),
        "confirmed_out": _order(db, sample_user, "ZH-CONFIRMED-OUT", outside, status=OrderStatus.CONFIRMED),
        "preparing_out": _order(db, sample_user, "ZH-PREPARING-OUT", outside, status=OrderStatus.PREPARING),
        "pending_no_pin": _order(db, sample_user, "ZH-PENDING-NOPIN", unpinned, status=OrderStatus.PENDING),
        # Not held: a delivery row already exists (decision 4), the address is inside, or the order is closed.
        "held_row_out": _order(
            db,
            sample_user,
            "ZH-HELDROW-OUT",
            outside,
            status=OrderStatus.CONFIRMED,
            delivery_status=DeliveryStatus.RESCHEDULED,
        ),
        "pending_in": _order(db, sample_user, "ZH-PENDING-IN", inside, status=OrderStatus.PENDING),
        "delivered_out": _order(
            db,
            sample_user,
            "ZH-DELIVERED-OUT",
            outside,
            status=OrderStatus.DELIVERED,
            delivery_status=DeliveryStatus.DELIVERED,
            driver=delivery_driver,
        ),
        "cancelled_out": _order(db, sample_user, "ZH-CANCELLED-OUT", outside, status=OrderStatus.CANCELLED),
    }


def _get(client, path, headers, query=None):
    response = client.get(path, query_string=query, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def _ids(names, orders):
    return {orders[name].id for name in names}


def test_the_toggle_lists_exactly_the_held_orders_and_every_row_carries_the_flag(
    client, db, admin_claim_headers, orders
):
    payload = _get(client, ORDERS, admin_claim_headers, ZONE_HOLD_QUERY)

    rows = payload["data"]["items"]
    assert {row["id"] for row in rows} == _ids(HELD, orders)
    assert payload["meta"]["total"] == len(HELD)
    assert {row["delivery_zone_hold"] for row in rows} == {True}
    # The ids are the rule's own answer, not a second copy of it.
    assert {row["id"] for row in rows} == set(OrderZoneService.zone_hold_order_ids())


def test_the_unfiltered_list_flags_each_row_by_the_rule(client, db, admin_claim_headers, orders):
    rows = _get(client, ORDERS, admin_claim_headers, ORDERS_PAGE_QUERY)["data"]["items"]

    by_id = {row["id"]: row["delivery_zone_hold"] for row in rows}
    assert set(by_id) == _ids(orders, orders)
    assert by_id == {order.id: order.id in _ids(HELD, orders) for order in orders.values()}
    for order in orders.values():
        assert by_id[order.id] is OrderZoneService.zone_hold(db.session.get(Order, order.id))


def test_the_toggle_paginates_over_the_whole_held_set(client, db, admin_claim_headers, orders):
    first = _get(client, ORDERS, admin_claim_headers, {**ZONE_HOLD_QUERY, "per_page": 3})
    second = _get(client, ORDERS, admin_claim_headers, {**ZONE_HOLD_QUERY, "per_page": 3, "page": 2})

    assert (first["meta"]["total"], first["meta"]["pages"]) == (len(HELD), 2)
    assert len(first["data"]["items"]) == 3
    assert len(second["data"]["items"]) == 1
    seen = {row["id"] for row in first["data"]["items"]} | {row["id"] for row in second["data"]["items"]}
    assert seen == _ids(HELD, orders)


@pytest.mark.parametrize(
    "status, expected",
    [
        ("pending", {"pending_out", "pending_no_pin"}),
        ("confirmed", {"confirmed_out"}),
        ("preparing", {"preparing_out"}),
        ("delivered", set()),
    ],
)
def test_the_toggle_narrows_within_the_status_filter(client, db, admin_claim_headers, orders, status, expected):
    payload = _get(client, ORDERS, admin_claim_headers, {**ZONE_HOLD_QUERY, "status": status})

    assert {row["id"] for row in payload["data"]["items"]} == _ids(expected, orders)
    assert payload["meta"]["total"] == len(expected)


def test_the_toggle_off_lists_every_order(client, db, admin_claim_headers, orders):
    """The page sends no `zone_hold` key while the toggle is off; an explicit false lists everything too."""
    for query in (ORDERS_PAGE_QUERY, {**ORDERS_PAGE_QUERY, "zone_hold": "false"}):
        payload = _get(client, ORDERS, admin_claim_headers, query)
        assert {row["id"] for row in payload["data"]["items"]} == _ids(orders, orders)


def test_the_toggle_with_nothing_held_is_an_empty_page(client, db, admin_claim_headers, sample_user):
    inside = _address(db, sample_user, "Uy", IN_ZONE)
    _order(db, sample_user, "ZH-ONLY-IN", inside, status=OrderStatus.PENDING)

    payload = _get(client, ORDERS, admin_claim_headers, ZONE_HOLD_QUERY)

    assert payload["data"]["items"] == []
    assert payload["meta"]["total"] == 0


@pytest.mark.parametrize(
    "name", sorted(["pending_out", "confirmed_out", "pending_no_pin", "held_row_out", "pending_in"])
)
def test_the_detail_carries_the_same_flag_as_the_row(client, db, admin_claim_headers, orders, name):
    order = orders[name]

    detail = _get(client, ORDER_DETAIL.format(order.id), admin_claim_headers)["data"]["order"]
    row = next(
        row
        for row in _get(client, ORDERS, admin_claim_headers, ORDERS_PAGE_QUERY)["data"]["items"]
        if row["id"] == order.id
    )

    assert detail["delivery_zone_hold"] is (name in HELD)
    assert detail["delivery_zone_hold"] is row["delivery_zone_hold"]


def test_the_user_detail_recent_orders_carry_the_flag(client, db, admin_claim_headers, sample_user, orders):
    data = _get(client, USER_DETAIL.format(sample_user.id), admin_claim_headers)["data"]

    by_id = {row["id"]: row["delivery_zone_hold"] for row in data["recent_orders"]}
    assert by_id == {order.id: order.id in _ids(HELD, orders) for order in orders.values()}


def test_changing_the_address_inside_the_zone_clears_the_flag(client, db, admin_claim_headers, sample_user, orders):
    """Nothing to clear by hand: the flag is derived, so the next read of a moved order no longer lists it."""
    held = orders["pending_out"]
    inside = _address(db, sample_user, "Yangi uy", IN_ZONE)
    db.session.execute(update(Order).where(Order.id == held.id).values(delivery_address_id=inside.id))
    db.session.commit()

    rows = _get(client, ORDERS, admin_claim_headers, ZONE_HOLD_QUERY)["data"]["items"]

    assert {row["id"] for row in rows} == _ids(HELD - {"pending_out"}, orders)
    detail = _get(client, ORDER_DETAIL.format(held.id), admin_claim_headers)["data"]["order"]
    assert detail["delivery_zone_hold"] is False
