"""REAL POSTGRES: a customer's pin move interleaved for real with the driver's "Picked up", with a second move of the
same address, and with a Delivered that moves the cap's origin (duplicate-address guard, spec 2026-11-18 §6.3, and
spec 2026-11-23 §4.2; the second and third parts are below their own headers).

The move asks the customer pin rules twice: once unlocked, before its writes, and once more under the locks it then
takes on every open order to the address (`AddressPinService.apply_pin_change`, delivery first, then order). A pickup
that commits between the two must refuse the move: the second answer decides, so a pin never moves under an order the
driver is carrying.

The interleaving is forced, not hoped for: the pickup is held at its locked read of the Delivery
(`StaffService.update_delivery_status`'s FOR UPDATE), the move is started only then, and the pickup is released only
once the move waits on that lock, so the move's unlocked check has already passed. Threads, waits and the held point
follow tests/integration/test_customer_cancel_races_pg.py.
"""

import threading
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.delivery import Delivery
from business_app.models.order import Order, OrderEditHistory
from business_app.models.user import UserAddress
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.order_address_change_service import OrderAddressChangeService
from business_app.services.order_service import OrderService
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod, UserRole, UserType
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.test_admin_order_address_change import address_fanout  # noqa: F401  fixture
from tests.integration.test_admin_order_reschedule import audit_events  # noqa: F401  fixture
from tests.integration.pg_race_harness import await_a_lock_waiter, finish, make_user, start_thread
from tests.integration.test_customer_cancel_races_pg import DRIVER_STATUS_URL

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_new_deadlocks")]

MOVE_URL = "/api/v1/auth/addresses/{address_id}/move"


def _world(pg_db):
    """A customer's saved address at the base pin, with a cash order the driver has accepted, not yet picked up:
    the customer may still move the pin."""
    customer = make_user(pg_db, "+998790000101", role=UserRole.CUSTOMER, user_type=UserType.INDIVIDUAL)
    driver = make_user(pg_db, "+998790000102", role=UserRole.DELIVERY_DRIVER, user_type=UserType.STAFF)
    address = UserAddress(
        user_id=customer.id,
        title="Uy",
        full_address="1 Race Street, Tashkent",
        street_address="1 Race Street",
        city="Tashkent",
        latitude=BASE[0],
        longitude=BASE[1],
        is_default=True,
    )
    pg_db.session.add(address)
    pg_db.session.flush()
    order = Order(
        user_id=customer.id,
        order_number=f"ORD-MOVE-{uuid.uuid4().hex[:8].upper()}",
        status=OrderStatus.CONFIRMED,
        payment_method=PaymentMethod.CASH,
        subtotal=Decimal("15000.00"),
        total_amount=Decimal("15000.00"),
        delivery_address_id=address.id,
    )
    pg_db.session.add(order)
    pg_db.session.flush()
    delivery = Delivery(
        order_id=order.id,
        status=DeliveryStatus.ASSIGNED,
        delivery_person_id=driver.id,
        scheduled_date=datetime.now(UTC),
        scheduled_time_slot="09:00-12:00",
    )
    pg_db.session.add(delivery)
    pg_db.session.commit()
    return SimpleNamespace(
        order_id=order.id,
        order_number=order.order_number,
        delivery_id=delivery.id,
        address_id=address.id,
        customer_headers={"Authorization": f"Bearer {create_access_token(identity=str(customer.id))}"},
        driver_headers={
            "Authorization": f"Bearer {create_access_token(identity=str(driver.id))}",
            "Content-Type": "application/json",
        },
    )


def test_a_pickup_committing_before_the_move_takes_its_locks_refuses_the_move(pg_app, pg_db, monkeypatch):
    world = _world(pg_db)
    target = at(100)
    pickup_holds_the_row = threading.Event()
    release_the_pickup = threading.Event()
    predicate = CashCollectionService.is_offline_settleable_electronic

    # `update_delivery_status` asks this right after its locked read of the Delivery and before it writes anything.
    def held_after_the_locked_read(cls, order):
        if threading.current_thread().name == "pickup" and not pickup_holds_the_row.is_set():
            pickup_holds_the_row.set()
            assert release_the_pickup.wait(timeout=30), "the test never released the pickup"
        return predicate(order)

    monkeypatch.setattr(
        CashCollectionService, "is_offline_settleable_electronic", classmethod(held_after_the_locked_read)
    )
    answers, errors = {}, []
    pickup = start_thread(
        "pickup",
        pg_app,
        # What staff_bot sends for Picked up.
        lambda client: client.put(
            DRIVER_STATUS_URL.format(delivery_id=world.delivery_id),
            json={"status": "picked_up"},
            headers=world.driver_headers,
        ),
        answers,
        errors,
        finally_set=pickup_holds_the_row,
    )
    move = start_thread(
        "move",
        pg_app,
        # What the bot's Move and Edit location send.
        lambda client: client.post(
            MOVE_URL.format(address_id=world.address_id),
            json={"latitude": target[0], "longitude": target[1], "point_source": "map_pin"},
            headers=world.customer_headers,
        ),
        answers,
        errors,
    )

    pickup.start()
    try:
        assert pickup_holds_the_row.wait(timeout=30), "the pickup never reached its locked read"
        assert errors == [], errors
        move.start()
        # The move passed its unlocked check (the stop was only accepted) and now queues on the pickup's row lock.
        assert await_a_lock_waiter(pg_db), "the move did not wait: it never reached the order locks"
        assert move.is_alive(), "the move finished while the pickup held the row"
    finally:
        release_the_pickup.set()
        finish(pickup, *([move] if move.ident else []))

    assert errors == []
    (pickup_status, pickup_body), (move_status, move_body) = answers["pickup"], answers["move"]
    assert pickup_status == 200, pickup_body
    assert pickup_body["data"]["status"] == "picked_up"
    assert move_status == 400, move_body
    assert move_body["error_code"] == "ADDRESS_PIN_WITH_DRIVER"
    assert {k: move_body["details"][k] for k in ("reason", "order_number")} == {
        "reason": "WITH_DRIVER",
        "order_number": world.order_number,
    }
    pg_db.session.expire_all()
    kept = pg_db.session.get(UserAddress, world.address_id)
    assert (kept.latitude, kept.longitude) == BASE
    assert OrderEditHistory.query.filter_by(order_id=world.order_id).count() == 0
    assert pg_db.session.get(Delivery, world.delivery_id).status is DeliveryStatus.PICKED_UP


# --------------------------------------------------------------------------- #
# Two moves of one address: the second reads the pin the first wrote
# --------------------------------------------------------------------------- #
#
# `apply_pin_change` locks the address row too, after the order locks (delivery, order, address), and reads the pin
# again under that lock. The second of two moves therefore measures from the pin the first one wrote: its history
# row, its audit event, the driver's "moved ~N m" and the move anchor the TOO_FAR cap is measured from all start from
# there, and an identical second move is a no-op. Move 1 is held inside its transaction, after every lock it takes (at
# its before-snapshot of the address); move 2 is started only then and must queue on one of those locks.


def _moving_world(pg_db, *, with_an_open_order):
    """A customer's saved address at the base pin, and an admin. With `with_an_open_order`, a cash order to it that a
    driver with a Telegram chat has accepted, not yet picked up: every move redirects it and tells the driver."""
    customer = make_user(pg_db, "+998790000111", role=UserRole.CUSTOMER, user_type=UserType.INDIVIDUAL)
    admin = make_user(pg_db, "+998790000113", role=UserRole.ADMIN, user_type=UserType.STAFF)
    address = UserAddress(
        user_id=customer.id,
        title="Uy",
        full_address="1 Race Street, Tashkent",
        city="Tashkent",
        latitude=BASE[0],
        longitude=BASE[1],
        is_default=True,
    )
    pg_db.session.add(address)
    pg_db.session.flush()
    order_id = None
    if with_an_open_order:
        driver = make_user(pg_db, "+998790000112", role=UserRole.DELIVERY_DRIVER, user_type=UserType.STAFF)
        driver.telegram_id = "7000000112"
        order = Order(
            user_id=customer.id,
            order_number=f"ORD-MOVE-{uuid.uuid4().hex[:8].upper()}",
            status=OrderStatus.CONFIRMED,
            payment_method=PaymentMethod.CASH,
            subtotal=Decimal("15000.00"),
            total_amount=Decimal("15000.00"),
            delivery_address_id=address.id,
        )
        pg_db.session.add(order)
        pg_db.session.flush()
        pg_db.session.add(
            Delivery(
                order_id=order.id,
                status=DeliveryStatus.ASSIGNED,
                delivery_person_id=driver.id,
                scheduled_date=datetime.now(UTC),
                scheduled_time_slot="09:00-12:00",
            )
        )
        order_id = order.id
    pg_db.session.commit()
    return SimpleNamespace(
        address_id=address.id,
        customer_id=customer.id,
        order_id=order_id,
        customer_headers={"Authorization": f"Bearer {create_access_token(identity=str(customer.id))}"},
        admin_headers={
            "Authorization": "Bearer "
            + create_access_token(identity=str(admin.id), additional_claims={"role": "admin"}),
            "Content-Type": "application/json",
        },
    )


def _second_move_queued_behind_the_first(pg_app, pg_db, monkeypatch, world, first, second, *, first_by_staff=False):
    """POST the bot's move body to `first` (or, `first_by_staff`, the admin Users page's pin edit) and, while that
    move is held after its locks, the bot's move body to `second`; the second must wait on a lock the first holds.
    Returns {"first": (status, body), "second": (status, body)}."""
    first_holds_its_locks = threading.Event()
    release_the_first = threading.Event()
    snapshot = OrderAddressChangeService.snapshot

    def held_at_the_before_snapshot(address):
        if threading.current_thread().name == "first" and not first_holds_its_locks.is_set():
            first_holds_its_locks.set()
            assert release_the_first.wait(timeout=30), "the test never released the first move"
        return snapshot(address)

    monkeypatch.setattr(OrderAddressChangeService, "snapshot", staticmethod(held_at_the_before_snapshot))
    answers, errors = {}, []

    def move_to(point):
        return lambda client: client.post(
            MOVE_URL.format(address_id=world.address_id),
            json={"latitude": point[0], "longitude": point[1], "point_source": "map_pin"},
            headers=world.customer_headers,
        )

    def staff_edit_to(point):
        return lambda client: client.put(
            f"/api/v1/admin/users/{world.customer_id}/addresses/{world.address_id}",
            json={"latitude": point[0], "longitude": point[1]},
            headers=world.admin_headers,
        )

    first_call = staff_edit_to(first) if first_by_staff else move_to(first)
    first_move = start_thread("first", pg_app, first_call, answers, errors, finally_set=first_holds_its_locks)
    second_move = start_thread("second", pg_app, move_to(second), answers, errors)
    first_move.start()
    try:
        assert first_holds_its_locks.wait(timeout=30), "the first move never reached its locked read"
        assert errors == [], errors
        second_move.start()
        assert await_a_lock_waiter(pg_db), "the second move did not wait for the first: nothing locked the address"
        assert second_move.is_alive(), "the second move finished while the first held its locks"
    finally:
        release_the_first.set()
        finish(first_move, *([second_move] if second_move.ident else []))
    assert errors == [], errors
    return answers


def _pin_of(snapshot):
    return pytest.approx((snapshot["latitude"], snapshot["longitude"]))


def _moved_events(audit_events):  # noqa: F811
    return [event for event in audit_events if event["action"] == "address_pin_moved"]


def test_the_second_move_of_an_address_starts_from_the_pin_the_first_wrote(
    pg_app, pg_db, monkeypatch, address_fanout, audit_events  # noqa: F811
):
    world = _moving_world(pg_db, with_an_open_order=True)
    first, second = at(100), at(-40)

    answers = _second_move_queued_behind_the_first(pg_app, pg_db, monkeypatch, world, first, second)

    assert [answers[name][0] for name in ("first", "second")] == [200, 200], answers
    pg_db.session.expire_all()
    kept = pg_db.session.get(UserAddress, world.address_id)
    assert (kept.latitude, kept.longitude) == pytest.approx(second)
    history = OrderEditHistory.query.filter_by(order_id=world.order_id).order_by(OrderEditHistory.id).all()
    assert [_pin_of(row.diff["address_before"]) for row in history] == [BASE, first]
    assert [row.diff["pin_moved_m"] for row in history] == [100, 140]
    assert [call["payload"]["pin_moved_m"] for call in address_fanout.calls["driver"]] == [100, 140]
    events = _moved_events(audit_events)
    assert [_pin_of(event["old_values"]) for event in events] == [BASE, first]
    assert [event["additional_data"]["pin_moved_m"] for event in events] == [100, 140]


def test_the_second_move_of_an_address_without_orders_waits_and_starts_from_the_first_pin(
    pg_app, pg_db, monkeypatch, address_fanout, audit_events  # noqa: F811
):
    """No order lock is taken here: the address row's own lock is what queues the second move."""
    world = _moving_world(pg_db, with_an_open_order=False)
    first, second = at(100), at(-40)

    answers = _second_move_queued_behind_the_first(pg_app, pg_db, monkeypatch, world, first, second)

    assert [answers[name][0] for name in ("first", "second")] == [200, 200], answers
    pg_db.session.expire_all()
    kept = pg_db.session.get(UserAddress, world.address_id)
    assert (kept.latitude, kept.longitude) == pytest.approx(second)
    events = _moved_events(audit_events)
    assert [_pin_of(event["old_values"]) for event in events] == [BASE, first]
    assert [event["additional_data"]["pin_moved_m"] for event in events] == [100, 140]


def test_the_move_cap_is_measured_from_the_anchor_the_first_move_wrote(
    pg_app, pg_db, monkeypatch, address_fanout, audit_events  # noqa: F811
):
    """Move 1 is a staff correction 100 m north, which anchors the cap at its pin (spec 2026-11-23 §4.2). The
    customer's move 100 m south passes its unlocked check (100 m from the current pin, no anchor yet); 200 m from the
    anchor move 1 wrote is past the cap, which the locked re-check reads."""
    cap = pg_app.config["ADDRESS_MOVE_MAX_M"]
    assert 100 <= cap - 2 and 200 >= cap + 2
    world = _moving_world(pg_db, with_an_open_order=True)
    first, second = at(100), at(-100)

    answers = _second_move_queued_behind_the_first(
        pg_app, pg_db, monkeypatch, world, first, second, first_by_staff=True
    )

    assert answers["first"][0] == 200, answers
    status, body = answers["second"]
    assert (status, body["error_code"], body["details"]["reason"]) == (400, "ADDRESS_MOVE_TOO_FAR", "TOO_FAR")
    pg_db.session.expire_all()
    kept = pg_db.session.get(UserAddress, world.address_id)
    assert (kept.latitude, kept.longitude) == pytest.approx(first)
    assert (kept.move_anchor_latitude, kept.move_anchor_longitude) == pytest.approx(first)
    assert OrderEditHistory.query.filter_by(order_id=world.order_id).count() == 1
    assert len(address_fanout.calls["driver"]) == 1
    assert len(_moved_events(audit_events)) == 1


def test_a_second_identical_move_is_a_no_op(pg_app, pg_db, monkeypatch, address_fanout, audit_events):  # noqa: F811
    """Two taps of the same pin: once the first lands, the second no longer moves anything, so it records, sends and
    audits nothing."""
    world = _moving_world(pg_db, with_an_open_order=True)
    target = at(100)

    answers = _second_move_queued_behind_the_first(pg_app, pg_db, monkeypatch, world, target, target)

    assert [answers[name][0] for name in ("first", "second")] == [200, 200], answers
    assert answers["second"][1]["data"]["address"]["latitude"] == pytest.approx(target[0])
    assert OrderEditHistory.query.filter_by(order_id=world.order_id).count() == 1
    assert len(address_fanout.calls["driver"]) == 1
    assert len(_moved_events(audit_events)) == 1


# --------------------------------------------------------------------------- #
# A delivery committing before the move's locks moves the origin
# --------------------------------------------------------------------------- #
#
# The cap is measured from the pin of the address's last delivery (spec 2026-11-23 §4.2). A Delivered that commits
# while the move waits on the order's lock is the last delivery the move's locked re-ask reads: the move is measured
# from that delivery's stamp, not from the one its unlocked check saw.

ADMIN_ORDER_STATUS_URL = "/api/v1/admin/orders/{order_id}/status"


def _confirmed_order(pg_db, customer_id, address_id):
    """A cash order to the address with NO Delivery row: nobody has it with a driver, so a move locks only its row."""
    order = Order(
        user_id=customer_id,
        order_number=f"ORD-ORIGIN-{uuid.uuid4().hex[:8].upper()}",
        status=OrderStatus.CONFIRMED,
        payment_method=PaymentMethod.CASH,
        subtotal=Decimal("15000.00"),
        total_amount=Decimal("15000.00"),
        delivery_address_id=address_id,
    )
    pg_db.session.add(order)
    pg_db.session.commit()
    return order.id


def _delivered_world(pg_db, client):
    """A customer's address delivered at the base pin through the admin Orders page, then moved 140 m north by the
    customer, with a second confirmed order to it that no driver has."""
    customer = make_user(pg_db, "+998790000121", role=UserRole.CUSTOMER, user_type=UserType.INDIVIDUAL)
    admin = make_user(pg_db, "+998790000122", role=UserRole.ADMIN, user_type=UserType.STAFF)
    address = UserAddress(
        user_id=customer.id,
        title="Uy",
        full_address="1 Race Street, Tashkent",
        city="Tashkent",
        latitude=BASE[0],
        longitude=BASE[1],
        is_default=True,
    )
    pg_db.session.add(address)
    pg_db.session.commit()
    world = SimpleNamespace(
        address_id=address.id,
        customer_headers={"Authorization": f"Bearer {create_access_token(identity=str(customer.id))}"},
        admin_headers={
            "Authorization": "Bearer "
            + create_access_token(identity=str(admin.id), additional_claims={"role": "admin"}),
            "Content-Type": "application/json",
        },
    )
    first = _confirmed_order(pg_db, customer.id, address.id)
    delivered = client.put(
        ADMIN_ORDER_STATUS_URL.format(order_id=first), json={"status": "delivered"}, headers=world.admin_headers
    )
    assert delivered.status_code == 200, delivered.get_data(as_text=True)
    moved = client.post(
        MOVE_URL.format(address_id=address.id),
        json={"latitude": at(140)[0], "longitude": at(140)[1], "point_source": "map_pin"},
        headers=world.customer_headers,
    )
    assert moved.status_code == 200, moved.get_data(as_text=True)
    world.second_order_id = _confirmed_order(pg_db, customer.id, address.id)
    return world


def test_a_delivery_committing_before_the_lock_moves_the_origin(pg_app, pg_db, monkeypatch):
    world = _delivered_world(pg_db, pg_app.test_client())
    target = at(-100)  # 100 m from the base pin (the only committed delivery); 240 m from the second one
    delivery_holds_the_order = threading.Event()
    release_the_delivery = threading.Event()
    stamp = OrderService._update_status_fields

    # Runs after the Delivered's claim of the order row (its status UPDATE), and stamps the pin, uncommitted.
    def held_after_the_stamp(self, order, new_status):
        stamp(self, order, new_status)
        if threading.current_thread().name == "deliver" and not delivery_holds_the_order.is_set():
            delivery_holds_the_order.set()
            assert release_the_delivery.wait(timeout=30), "the test never released the delivery"

    monkeypatch.setattr(OrderService, "_update_status_fields", held_after_the_stamp)
    answers, errors = {}, []
    deliver = start_thread(
        "deliver",
        pg_app,
        # What Orders.js sends for Delivered.
        lambda client: client.put(
            ADMIN_ORDER_STATUS_URL.format(order_id=world.second_order_id),
            json={"status": "delivered"},
            headers=world.admin_headers,
        ),
        answers,
        errors,
        finally_set=delivery_holds_the_order,
    )
    move = start_thread(
        "move",
        pg_app,
        lambda client: client.post(
            MOVE_URL.format(address_id=world.address_id),
            json={"latitude": target[0], "longitude": target[1], "point_source": "map_pin"},
            headers=world.customer_headers,
        ),
        answers,
        errors,
    )

    deliver.start()
    try:
        assert delivery_holds_the_order.wait(timeout=30), "the delivery never reached its stamp"
        assert errors == [], errors
        move.start()
        # The move passed its unlocked check (100 m from the only committed delivery) and queues on order 2's row.
        assert await_a_lock_waiter(pg_db), "the move did not wait: it never reached the order locks"
        assert move.is_alive(), "the move finished while the delivery held the order"
    finally:
        release_the_delivery.set()
        finish(deliver, *([move] if move.ident else []))

    assert errors == []
    (deliver_status, deliver_body), (move_status, move_body) = answers["deliver"], answers["move"]
    assert deliver_status == 200, deliver_body
    assert move_status == 400, move_body
    assert (move_body["error_code"], move_body["details"]["reason"]) == ("ADDRESS_MOVE_TOO_FAR", "TOO_FAR")
    pg_db.session.expire_all()
    second = pg_db.session.get(Order, world.second_order_id)
    assert second.status == OrderStatus.DELIVERED
    assert (second.delivered_pin_latitude, second.delivered_pin_longitude) == pytest.approx(at(140))
    kept = pg_db.session.get(UserAddress, world.address_id)
    assert (kept.latitude, kept.longitude) == pytest.approx(at(140))
    assert (kept.move_anchor_latitude, kept.move_anchor_longitude, kept.move_anchor_at) == (None, None, None)
