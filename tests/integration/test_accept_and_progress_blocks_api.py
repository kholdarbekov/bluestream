"""The accept and progress refusals, published before the tap (button audit B-14, B-16, B-18, B-21).

The pool row and the new-order push carry `accept_block_code`: the refusal `POST /staff/delivery/accept/<id>` would
answer with, from the same decider (`DeliveryAssignmentService.accept_block`). It never judges capacity: a short trip
keeps Accept, and the accept itself says how short. The active row carries `progress_block_code`: the refusal the
next forward step (`StaffService.next_forward_status`, from the shared driver transition table) would answer with,
from the guard's own decider (`BottleTrackingService.progress_block`). Every `BOTTLE_SESSION_REQUIRED` refusal says in
`details.joinable` whether there is a trip to join, so the remedy row shows Join only when it can work (B-18).

Driven through the routes and bodies the staff bot sends (`StaffAPIClient`). Only the staff-bot webhook is recorded.
"""

import pytest
from sqlalchemy import event

from business_app.models.delivery import Delivery
from business_app.models.payment import DriverCashSession
from business_app.models.user import User
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.order_service import OrderService
from business_app.tasks import staff_tasks
from business_app.tasks.staff_tasks import notify_staff_new_order
from business_app.utils.exceptions import ValidationError
from shared.enums import DeliveryStatus, DriverCashSessionStatus, UserRole, UserStatus, UserType
from staff_bot.api_client import StaffAPIClient
from tests.call_spy import spy
from tests.integration.trip_unit_builders import (  # noqa: F401 -- fixtures
    big,
    delivery_for,
    driver,
    order_with_lines,
    owner,
    staff_headers,
    strict,
    trip,
    trip_customer,
)

pytestmark = pytest.mark.integration

POOL = "/api/v1/staff/delivery/pool"
ACCEPT = "/api/v1/staff/delivery/accept/{}"
ACTIVE = "/api/v1/staff/delivery/active"
STATUS = "/api/v1/staff/delivery/{}/status"

REQUIRED = "BOTTLE_SESSION_REQUIRED"
CAPACITY = "BOTTLE_SESSION_CAPACITY_EXCEEDED"
COD_BLOCKED = "STAFF_DRIVER_COD_BLOCKED"


def _pool_delivery(db, product, quantity):
    """A cash order of `quantity` × `product`, its delivery in the pool (no driver)."""
    order = order_with_lines(db, trip_customer(db), [(product, quantity)])
    return delivery_for(db, order, None, status=DeliveryStatus.SCHEDULED)


def _pool(client, user):
    response = client.get(POOL, headers=staff_headers(user))
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


def _pool_row(data, delivery_id):
    (row,) = [row for row in data["items"] if row["delivery_id"] == delivery_id]
    return row


def _active(client, user):
    response = client.get(ACTIVE, headers=staff_headers(user))
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


def _cod_blocked(db, user):
    db.session.add(
        DriverCashSession(
            session_id=f"CASH-BLOCKED-{user.id}",
            driver_user_id=user.id,
            status=DriverCashSessionStatus.MISMATCH,
            blocked_from_cod=True,
        )
    )
    db.session.commit()


def _operator(db):
    user = User(
        email="pool-operator@example.com",
        phone="+998977770001",
        password_hash="not-a-real-hash",
        first_name="Operator",
        role=UserRole.OPERATOR,
        user_type=UserType.STAFF,
        status=UserStatus.ACTIVE,
    )
    db.session.add(user)
    db.session.commit()
    return user


# --------------------------------------------------------------------------- #
# The pool (B-16) and the accept refusal (B-18)
# --------------------------------------------------------------------------- #


def test_pool_rows_carry_the_accept_block(client, app, db, driver, big):
    """No trip, a 19 L order: Accept would be refused for a trip, and there is no trip anyone could join."""
    delivery = _pool_delivery(db, big, 2)

    data = _pool(client, driver)

    assert _pool_row(data, delivery.id)["accept_block_code"] == REQUIRED
    assert data["joinable"] is False


def test_a_cod_blocked_driver_sees_the_reason_code(client, app, db, driver, big):
    """On a trip with room, but blocked from cash orders: the row says so, and Accept answers the same."""
    trip(db, driver, bottles=10)
    _cod_blocked(db, driver)
    delivery = _pool_delivery(db, big, 2)

    assert _pool_row(_pool(client, driver), delivery.id)["accept_block_code"] == COD_BLOCKED
    response = client.post(ACCEPT.format(delivery.id), headers=staff_headers(driver))
    assert response.status_code == 400, response.get_json()
    assert response.get_json()["error_code"] == COD_BLOCKED


def test_a_capacity_short_row_keeps_accept(client, app, db, driver, big):
    """One free bottle, five ordered: the row keeps Accept; the accept itself says how short the trip is."""
    trip(db, driver, bottles=1)
    delivery = _pool_delivery(db, big, 5)

    assert _pool_row(_pool(client, driver), delivery.id)["accept_block_code"] is None
    response = client.post(ACCEPT.format(delivery.id), headers=staff_headers(driver))
    assert response.status_code == 400, response.get_json()
    assert response.get_json()["error_code"] == CAPACITY


def test_an_operator_s_pool_rows_carry_no_accept_block(client, app, db, big):
    delivery = _pool_delivery(db, big, 2)

    assert _pool_row(_pool(client, _operator(db)), delivery.id)["accept_block_code"] is None


@pytest.mark.parametrize("other_trip_open", [True, False], ids=["joinable", "nothing_to_join"])
def test_the_required_refusal_says_whether_anything_is_joinable(client, app, db, driver, owner, big, other_trip_open):
    if other_trip_open:
        trip(db, owner, bottles=10)
    delivery = _pool_delivery(db, big, 2)

    assert _pool(client, driver)["joinable"] is other_trip_open
    response = client.post(ACCEPT.format(delivery.id), headers=staff_headers(driver))

    body = response.get_json()
    assert response.status_code == 400, body
    assert body["error_code"] == REQUIRED
    assert body["details"] == {"joinable": other_trip_open, "validation_errors": []}


# --------------------------------------------------------------------------- #
# The new-order push (B-14)
# --------------------------------------------------------------------------- #


def test_the_push_carries_a_block_per_recipient(monkeypatch, app, db, driver, owner, big):
    """Dilshod has no trip; Olim's trip has room. Dilshod could join Olim's trip, so the push says joinable."""
    trip(db, owner, bottles=10)
    delivery = _pool_delivery(db, big, 2)
    sent = spy(monkeypatch, staff_tasks, "_send_staff_webhook", result=True)

    notify_staff_new_order.run(order_id=delivery.order_id)

    [((endpoint, body), kwargs)] = sent
    assert (endpoint, kwargs) == ("/internal/new-order", {})
    assert sorted(body["delivery_person_telegram_ids"]) == ["900000001", "900000002"]
    assert body["order_info"]["delivery_id"] == delivery.id
    assert body["accept_block_codes"] == {"900000001": REQUIRED, "900000002": None}
    assert body["joinable"] is True


def test_one_recipient_whose_block_cannot_be_read_does_not_stop_the_push(monkeypatch, app, db, driver, owner, big):
    """Olim's refusal cannot be worked out (the decider raises for them): the push still goes to both drivers, Olim's
    without a block code (the accept itself still refuses what it must), Dilshod's with their own; the failure is
    logged at warning, naming the recipient and the delivery."""
    from business_app.services.delivery_assignment_service import DeliveryAssignmentService

    trip(db, owner, bottles=10)
    delivery = _pool_delivery(db, big, 2)
    sent = spy(monkeypatch, staff_tasks, "_send_staff_webhook", result=True)
    real_block = DeliveryAssignmentService.accept_block
    failure = RuntimeError("trip read failed")

    def accept_block(delivery_row, user_id):
        if user_id == owner.id:
            raise failure
        return real_block(delivery_row, user_id)

    monkeypatch.setattr(DeliveryAssignmentService, "accept_block", staticmethod(accept_block))
    warnings = []
    monkeypatch.setattr(staff_tasks.logger, "warning", lambda *args, **kwargs: warnings.append((args, kwargs)))

    notify_staff_new_order.run(order_id=delivery.order_id)

    [((endpoint, body), _kwargs)] = sent
    assert endpoint == "/internal/new-order"
    assert sorted(body["delivery_person_telegram_ids"]) == ["900000001", "900000002"]
    assert body["accept_block_codes"] == {"900000001": REQUIRED, "900000002": None}
    assert body["joinable"] is True
    assert warnings == [(
        ("new-order push: accept block for user %s on delivery %s could not be read, sent without one: %s",
         owner.id, delivery.id, failure),
        {},
    )]


# --------------------------------------------------------------------------- #
# The stop's next step (B-21)
# --------------------------------------------------------------------------- #


def _assigned_stop(db, driver, product, case):
    """An ASSIGNED stop of 5 bottles whose Picked up would answer `case`."""
    if case == "capacity":
        trip(db, driver, bottles=1)
    elif case == "ok":
        trip(db, driver, bottles=10)
    order = order_with_lines(db, trip_customer(db), [(product, 5)])
    return delivery_for(db, order, driver, status=DeliveryStatus.ASSIGNED)


PUBLISHED = {"required": REQUIRED, "capacity": CAPACITY, "ok": None, "legacy": None}


@pytest.mark.parametrize("case", list(PUBLISHED))
def test_active_rows_carry_the_progress_block(client, app, db, monkeypatch, driver, big, case):
    strict(app, monkeypatch, case != "legacy")
    delivery = _assigned_stop(db, driver, big, case)

    data = _active(client, driver)

    (row,) = data["items"]
    assert (row["delivery_id"], row["status"]) == (delivery.id, "assigned")
    assert row["progress_block_code"] == PUBLISHED[case]
    assert data["joinable"] is False


def _active_with_trip_reads(db, client, user):
    """`GET /delivery/active` and the number of trip-capacity reads it ran: the trip, its co-drivers and unit lines
    (`driver_bottle_session*`, `driver_session_memberships`), and the crew's stops on their way
    (`promised_stops_query`, which filters deliveries by a set of drivers)."""
    reads = []

    def record(_conn, _cursor, statement, _parameters, _context, _executemany):
        if any(
            marker in statement
            for marker in ("driver_bottle_session", "driver_session_memberships", "deliveries.delivery_person_id IN")
        ):
            reads.append(statement)

    event.listen(db.engine, "before_cursor_execute", record)
    try:
        data = _active(client, user)
    finally:
        event.remove(db.engine, "before_cursor_execute", record)
    return data, len(reads)


def test_the_active_list_reads_the_trip_once_however_many_stops(client, app, db, monkeypatch, driver, big):
    """Every stop's `progress_block_code` comes from one read of the driver's trip and its free figures per request,
    not one per row: ASSIGNED and PICKED_UP stops are never among the stops on their way, so the free figure is the
    same for each of them. 7 bottles on board: a 5-bottle stop can be picked up, an 8-bottle one cannot."""
    strict(app, monkeypatch, True)
    trip(db, driver, bottles=7)
    customer = trip_customer(db)
    delivery_for(db, order_with_lines(db, customer, [(big, 5)]), driver, status=DeliveryStatus.ASSIGNED)

    one, one_stop_reads = _active_with_trip_reads(db, client, driver)

    more = ((8, DeliveryStatus.ASSIGNED), (5, DeliveryStatus.PICKED_UP), (8, DeliveryStatus.PICKED_UP))
    for quantity, status in more:
        delivery_for(db, order_with_lines(db, customer, [(big, quantity)]), driver, status=status)

    four, four_stop_reads = _active_with_trip_reads(db, client, driver)

    assert [row["progress_block_code"] for row in one["items"]] == [None]
    assert [(row["status"], row["progress_block_code"]) for row in four["items"]] == [
        ("assigned", None),
        ("assigned", CAPACITY),
        ("picked_up", None),
        ("picked_up", CAPACITY),
    ]
    assert four_stop_reads == one_stop_reads


def test_active_data_says_whether_anything_is_joinable(client, app, db, monkeypatch, driver, owner, big):
    strict(app, monkeypatch, True)
    trip(db, owner, bottles=10)
    _assigned_stop(db, driver, big, "required")

    assert _active(client, driver)["joinable"] is True


@pytest.mark.parametrize("case", list(PUBLISHED))
def test_the_progress_guard_agrees_with_its_published_block(client, app, db, monkeypatch, driver, big, case):
    """The bot's Picked up tap, with the body `StaffAPIClient` sends, answers what the row published."""
    strict(app, monkeypatch, case != "legacy")
    delivery = _assigned_stop(db, driver, big, case)
    (row,) = _active(client, driver)["items"]

    response = client.put(
        STATUS.format(delivery.id),
        json=StaffAPIClient.delivery_status_body("picked_up"),
        headers=staff_headers(driver),
    )

    body = response.get_json()
    if row["progress_block_code"] is None:
        assert response.status_code == 200, body
        db.session.expire_all()
        assert db.session.get(Delivery, delivery.id).status is DeliveryStatus.PICKED_UP
    else:
        assert response.status_code == 400, body
        assert body["error_code"] == row["progress_block_code"]


def test_the_progress_guard_s_required_refusal_says_whether_anything_is_joinable(
    client, app, db, monkeypatch, driver, owner, big
):
    strict(app, monkeypatch, True)
    trip(db, owner, bottles=10)
    delivery = _assigned_stop(db, driver, big, "required")

    response = client.put(
        STATUS.format(delivery.id),
        json=StaffAPIClient.delivery_status_body("picked_up"),
        headers=staff_headers(driver),
    )

    body = response.get_json()
    assert response.status_code == 400, body
    assert body["error_code"] == REQUIRED
    assert body["details"] == {"joinable": True, "validation_errors": []}


# --------------------------------------------------------------------------- #
# The other BOTTLE_SESSION_REQUIRED raise sites carry `joinable` too (pre-flight rev2, Important 1)
# --------------------------------------------------------------------------- #


def test_the_driverless_progress_refusal_carries_joinable(app, db, monkeypatch, owner, big):
    """A stop with no driver: nobody to join a trip for, so `joinable` is False even with a trip open."""
    strict(app, monkeypatch, True)
    trip(db, owner, bottles=10)
    delivery = _pool_delivery(db, big, 2)

    with pytest.raises(ValidationError) as refused:
        BottleTrackingService().assert_driver_can_progress_delivery(delivery, to_status=DeliveryStatus.PICKED_UP)

    assert (refused.value.error_code, refused.value.details) == (REQUIRED, {"joinable": False})
    assert BottleTrackingService().progress_block(delivery, DeliveryStatus.PICKED_UP) == REQUIRED


def test_the_delivered_refusal_carries_joinable(app, db, monkeypatch, driver, owner, big):
    """The Delivered tally's own refusal (an order with no usable trip binding) names the stop's driver's options."""
    strict(app, monkeypatch, True)
    trip(db, owner, bottles=10)
    order = order_with_lines(db, trip_customer(db), [(big, 2)])
    delivery_for(db, order, driver, status=DeliveryStatus.ARRIVED)

    with pytest.raises(ValidationError) as refused:
        OrderService()._handle_missing_bottle_session_on_delivery(order, "no binding")

    assert (refused.value.error_code, refused.value.details) == (REQUIRED, {"joinable": True})
