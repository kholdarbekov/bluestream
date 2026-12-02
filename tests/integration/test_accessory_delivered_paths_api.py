"""The Delivered of an accessory order books its units off the van, on every path (spec 2026-11-18 §6.14).

One `delivery` movement per product, van -> order, under the key `deliver:{order_id}:{product_id}`. When the driver's
van does not hold the units, or he is on no van, or the order has no driver, every path refuses with
`STOCK_NOT_ON_BOARD` (`details.reason`, `details.lines`) and the refusal publishes `details.can_override` from the one
`VanStockBooking.override_block` rule. Failed, reassigned, returned and cancelled move nothing; water moves nothing.

Driven through the routes the apps call, with the bodies they send:

* the staff bot's Delivered: `PUT /staff/delivery/<id>/status`, the body `StaffAPIClient.delivery_status_body` builds;
* the Orders page: `PUT /admin/orders/<id>/status` `{status, notes}` (Orders.js `updateOrderStatus`);
* the Delivery page: `PUT /admin/deliveries/<id>` `{status, notes}` (Delivery.js `handleUpdateSubmit`);
* the legacy driver app: `POST /delivery/driver/complete/<id>` and the Celery task it queues;
* the bulk actions: `POST /admin/bulk-actions` (`adminService.performBulkAction`), order and delivery kinds.

Celery publishes are read from the `enqueued` recorder; nothing else is faked.
"""

import pytest
from celery.exceptions import Retry
from flask_jwt_extended import create_access_token

from business_app.models.delivery import Delivery
from business_app.models.order import Order
from business_app.models.product import Product
from business_app.models.van_stock import StockHolding, StockMovement
from business_app.services.order_service import OrderService
from business_app.services.van_stock.booking import VanStockBooking
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.tasks.delivery_tasks import process_delivery_confirmation_task
from business_app.utils.exceptions import ConflictError
from shared.enums import DeliveryStatus, OrderStatus, StockPlace
from staff_bot.api_client import StaffAPIClient
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `aziz`, `bobur`, `pump`, `van`, ...)
    as_driver,
    aziz,
    bobur,
    make_accessory,
    operator_claim_headers,
    pump,
    put_on_van,
    ride_along,
    trip_on_van,
    van,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.test_tryout_handoff_trip_units import HANDOFF, _handoff_task_id
from tests.integration.trip_unit_builders import (
    delivery_for,
    nineteen,
    order_with_lines,
    staff_headers,
    ten_litre,
    trip,
    trip_category,
    trip_customer,
)

pytestmark = pytest.mark.integration

STAFF_STATUS = "/api/v1/staff/delivery/{}/status"
ORDER_STATUS = "/api/v1/admin/orders/{}/status"
DELIVERY_PAGE = "/api/v1/admin/deliveries/{}"
LEGACY_COMPLETE = "/api/v1/delivery/driver/complete/{}"
BULK = "/api/v1/admin/bulk-actions"
REASSIGN = "/api/v1/admin/staff/delivery/reassign/{}"
PUMP_PRICE = 60000


# --------------------------------------------------------------------------- #
# Builders and the apps' calls
# --------------------------------------------------------------------------- #


def _stop(db, driver, lines, *, status=DeliveryStatus.ARRIVED, order_status=OrderStatus.OUT_FOR_DELIVERY):
    """A cash order of `(product, quantity)` lines whose delivery `driver` holds (None: nobody), at `status`."""
    order = order_with_lines(db, trip_customer(db), lines, status=order_status)
    return delivery_for(db, order, driver, status)


def _claim_headers(app, user, role):
    """An office person's headers: the role CLAIM the admin routes read for `actor_role`."""
    with app.app_context():
        token = create_access_token(identity=str(user.id), additional_claims={"role": role})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def bot_delivered(client, app, delivery, driver, *, cash=PUMP_PRICE):
    """The staff bot's Delivered with the cash taken at the door, the body its API client builds."""
    body = StaffAPIClient.delivery_status_body(
        "delivered", {"cash_collected": cash}, delivery_address_id=delivery.order.delivery_address_id
    )
    return client.put(STAFF_STATUS.format(delivery.id), json=body, headers=driver_headers(app, driver))


def orders_page(client, order_id, headers, status="delivered", **extra):
    """Orders.js `updateOrderStatus`: `{status, notes}` (+ `reason` for a cancel or a return)."""
    return client.put(ORDER_STATUS.format(order_id), json={"status": status, "notes": "", **extra}, headers=headers)


def delivery_page(client, delivery_id, headers, status="delivered", **extra):
    """Delivery.js `handleUpdateSubmit`: `{status, notes}` (+ `reason` for a return)."""
    return client.put(
        DELIVERY_PAGE.format(delivery_id), json={"status": status, "notes": None, **extra}, headers=headers
    )


def bulk(client, headers, target_type, ids):
    """`adminService.performBulkAction('mark_delivered', targetType, ids)`."""
    return client.post(
        BULK,
        json={"action": "mark_delivered", "target_type": target_type, "target_ids": ids, "parameters": {}},
        headers=headers,
    )


def refusal(response):
    """`(status, error_code, details)` of a refusal, from either envelope: the staff and legacy routes put the code at
    the top; the admin routes put it under `data` (what Orders.js and Delivery.js read)."""
    body = response.get_json()
    carrier = body.get("data") if isinstance(body.get("data"), dict) else body
    return response.status_code, carrier.get("error_code"), carrier.get("details")


def _movements(order_id=None):
    query = StockMovement.query.filter_by(movement_type="delivery")
    return (query.filter_by(order_id=order_id) if order_id is not None else query).all()


def _on_van(van, product):
    row = StockHolding.query.filter_by(
        product_id=product.id, place=StockPlace.VEHICLE.value, vehicle_id=van.id
    ).one_or_none()
    return 0 if row is None else row.quantity


def _short(product, needed, on_board):
    return {"product_id": product.id, "product_name": product.name, "needed": needed, "on_board": on_board}


def _request_ended(db):
    """What every real request ends with: Flask-SQLAlchemy's teardown removes the session, rolling back whatever the
    request left uncommitted. The test's app context outlives the request, so the test does it here; what is still
    there afterwards was committed."""
    db.session.rollback()


def _unchanged(db, delivery, *, delivery_status=DeliveryStatus.ARRIVED, order_status=OrderStatus.OUT_FOR_DELIVERY):
    """Nothing the refused Delivered did was committed: the statuses and the van are as they were."""
    _request_ended(db)
    stored = db.session.get(Delivery, delivery.id)
    order = db.session.get(Order, delivery.order_id)
    assert (stored.status, order.status) == (delivery_status, order_status)
    assert _movements(order.id) == []


@pytest.fixture
def on_van(db, aziz, van):
    """Aziz has opened his trip on the van: he answers for it and delivers from it."""
    return trip_on_van(db, aziz, van)


# --------------------------------------------------------------------------- #
# The booking
# --------------------------------------------------------------------------- #


def test_a_driver_on_a_van_with_units_books_the_delivery(client, app, db, aziz, van, pump, on_van, enqueued):
    put_on_van(db, van, pump, 3)
    stop = _stop(db, aziz, [(pump, 1)])

    response = bot_delivered(client, app, stop, aziz)

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    [movement] = _movements(stop.order_id)
    assert {
        "type": movement.movement_type,
        "quantity": movement.quantity,
        "product": movement.product_id,
        "from": (movement.from_place, movement.from_vehicle_id),
        "to": (movement.to_place, movement.to_vehicle_id),
        "order": movement.order_id,
        "delivery": movement.delivery_id,
        "accountable": movement.accountable_driver_id,
        "delivering": movement.delivering_driver_id,
        "actor": movement.actor_user_id,
        "key": movement.idempotency_key,
    } == {
        "type": "delivery",
        "quantity": 1,
        "product": pump.id,
        "from": ("vehicle", van.id),
        "to": ("order", None),
        "order": stop.order_id,
        "delivery": stop.id,
        "accountable": aziz.id,
        "delivering": aziz.id,
        "actor": aziz.id,
        "key": f"deliver:{stop.order_id}:{pump.id}",
    }
    assert _on_van(van, pump) == 2
    # The accessory's stored number is the projection (warehouse + vans + in transit): the unit left it.
    assert db.session.get(Product, pump.id).stock_quantity == 2
    assert db.session.get(Order, stop.order_id).status == OrderStatus.DELIVERED


def test_a_delivered_order_with_two_pumps_needs_two_on_the_van(client, app, db, aziz, van, pump, on_van, enqueued):
    put_on_van(db, van, pump, 1)
    stop = _stop(db, aziz, [(pump, 2)])

    response = bot_delivered(client, app, stop, aziz, cash=2 * PUMP_PRICE)

    assert refusal(response) == (
        409,
        "STOCK_NOT_ON_BOARD",
        {"reason": "short", "lines": [_short(pump, 2, 1)], "can_override": False},
    )
    _unchanged(db, stop)
    assert _on_van(van, pump) == 1


def test_a_second_stop_on_the_way_does_not_hold_the_unit_back(client, app, db, aziz, van, pump, on_van, enqueued):
    """The van's one pump, two of Aziz's stops On the way that each want it: the Delivered is judged on what the van
    holds, so the first stop he marks gets it, and the other is refused when its turn comes."""
    put_on_van(db, van, pump, 1)
    first = _stop(db, aziz, [(pump, 1)])
    second = _stop(db, aziz, [(pump, 1)], status=DeliveryStatus.IN_TRANSIT)

    assert bot_delivered(client, app, first, aziz).status_code == 200
    second.status = DeliveryStatus.ARRIVED
    db.session.commit()
    assert refusal(bot_delivered(client, app, second, aziz))[1:] == (
        "STOCK_NOT_ON_BOARD",
        {"reason": "short", "lines": [_short(pump, 1, 0)], "can_override": False},
    )


@pytest.mark.parametrize("path", ["staff_bot", "orders_page_manager", "orders_page_operator", "delivery_page_admin"])
def test_short_or_no_van_is_refused_on(
    path, client, app, db, aziz, van, pump, on_van, manager_user, operator_user, admin_user, enqueued
):
    """The van holds no pump. Every path refuses with the same code and lines; the published `can_override` is
    the override rule's answer for the caller (only a non-riding admin may; on the Delivery page, which records him as
    the cash collector, only one the collector rule accepts, so this admin holds the driver role)."""
    stop = _stop(db, aziz, [(pump, 1)])

    if path == "staff_bot":
        response = bot_delivered(client, app, stop, aziz)
    elif path == "orders_page_manager":
        response = orders_page(client, stop.order_id, _claim_headers(app, manager_user, "manager"))
    elif path == "orders_page_operator":
        response = orders_page(client, stop.order_id, _claim_headers(app, operator_user, "operator"))
    else:
        response = delivery_page(client, stop.id, _claim_headers(app, as_driver(db, admin_user), "admin"))

    assert refusal(response) == (
        409,
        "STOCK_NOT_ON_BOARD",
        {"reason": "short", "lines": [_short(pump, 1, 0)], "can_override": path == "delivery_page_admin"},
    )
    _unchanged(db, stop)


@pytest.mark.parametrize("reason", ["no_trip", "trip_no_vehicle", "trip_reopened"])
def test_a_driver_on_no_van_is_refused_with_vehicle_fors_reason(
    reason, client, app, db, aziz, van, pump, admin_user, enqueued
):
    if reason == "trip_no_vehicle":
        trip(db, aziz)
    elif reason == "trip_reopened":
        session = trip_on_van(db, aziz, van, status="closed")
        BottleTrackingService().reopen_session(session.id, admin_user.id, reason="Order edited after delivery")
    put_on_van(db, van, pump, 2)
    stop = _stop(db, aziz, [(pump, 1)])

    response = bot_delivered(client, app, stop, aziz)

    assert refusal(response) == (
        409,
        "STOCK_NOT_ON_BOARD",
        {"reason": reason, "lines": [_short(pump, 1, 0)], "can_override": False},
    )
    _unchanged(db, stop)


@pytest.mark.parametrize(
    "actor,page,can",
    [
        ("admin", "orders_page", True),
        # The Delivery page records its actor as the cash collector: a plain admin cannot be one, one holding the
        # driver role (not this delivery's driver, not in the van) can.
        ("admin", "delivery_page", False),
        ("admin_with_driver_role", "delivery_page", True),
        ("admin_who_is_the_driver", "orders_page", False),
        ("admin_riding_as_co_driver", "delivery_page", False),
        ("manager", "orders_page", False),
    ],
)
def test_can_override_is_published_from_the_override_rule(
    actor, page, can, client, app, db, aziz, van, pump, on_van, admin_user, manager_user, enqueued
):
    driver = aziz
    if actor == "admin_who_is_the_driver":
        driver = as_driver(db, admin_user)
    elif actor == "admin_riding_as_co_driver":
        ride_along(db, on_van, as_driver(db, admin_user))
    elif actor == "admin_with_driver_role":
        as_driver(db, admin_user)
    stop = _stop(db, driver, [(pump, 1)])
    office, role = (manager_user, "manager") if actor == "manager" else (admin_user, "admin")
    headers = _claim_headers(app, office, role)

    if page == "orders_page":
        response = orders_page(client, stop.order_id, headers)
    else:
        response = delivery_page(client, stop.id, headers)

    status, code, details = refusal(response)
    assert (status, code, details["can_override"]) == (409, "STOCK_NOT_ON_BOARD", can)
    _unchanged(db, stop)
    # One rule: the published flag is `override_block(...) is None`, nothing else; the Delivery page (a cash order)
    # names its actor as the collector.
    order = db.session.get(Order, stop.order_id)
    collector = office.id if page == "delivery_page" else None
    assert (
        VanStockBooking.override_block(order, actor_user_id=office.id, actor_role=role, collector_user_id=collector)
        is None
    ) == can


def test_the_legacy_route_refuses_before_queueing(client, app, db, aziz, van, pump, on_van, enqueued):
    stop = _stop(db, aziz, [(pump, 1)])

    response = client.post(
        LEGACY_COMPLETE.format(stop.id),
        json={"photos": [], "notes": "Handed over", "customer_present": True},
        headers=driver_headers(app, aziz),
    )

    assert response.status_code == 400
    body = response.get_json()
    assert (body["error_code"], body["details"]) == (
        "STOCK_NOT_ON_BOARD",
        {"reason": "short", "lines": [_short(pump, 1, 0)], "can_override": False},
    )
    assert [name for name, _args, _kwargs in enqueued if name == process_delivery_confirmation_task.name] == []
    _unchanged(db, stop)


@pytest.fixture
def retries(monkeypatch):
    """Every retry the legacy task asks Celery for, as the kwargs it passed; it then raises Celery's `Retry`, as the
    real `Task.retry` does when it re-queues."""
    asked = []

    def record(*_args, **kwargs):
        asked.append(kwargs)
        raise Retry("recorded")

    monkeypatch.setattr(process_delivery_confirmation_task, "retry", record)
    return asked


def _scope_lock_timeout(monkeypatch):
    """The trip tally's place-scope lock times out (Postgres 55P03; `_record_delivery_bottles` re-raises it as
    BOTTLE_SCOPE_LOCK_TIMEOUT): a transient conflict of the Delivered transition, not the van's."""

    def timed_out(self, order, bottles_returned, updated_by):
        raise ConflictError(
            "This address is temporarily locked by an administrative update (lock timeout); nothing was saved.",
            error_code="BOTTLE_SCOPE_LOCK_TIMEOUT",
        )

    monkeypatch.setattr(OrderService, "_record_delivery_bottles", timed_out)


def test_the_legacy_task_refuses_too_and_does_not_retry(app, db, aziz, van, pump, on_van, retries, enqueued):
    """The van emptied between the route's check and the task: the task's own transition refuses, and it ends without
    a retry (a retry cannot put a pump on the van)."""
    stop = _stop(db, aziz, [(pump, 1)])

    result = process_delivery_confirmation_task(stop.id, {"photos": [], "notes": None, "customer_present": True})

    assert (result["success"], result["error_code"]) == (False, "STOCK_NOT_ON_BOARD")
    assert retries == []
    # The task ends its own transaction (no request teardown runs after a task): read in the session it used.
    db.session.expire_all()
    assert (db.session.get(Delivery, stop.id).status, db.session.get(Order, stop.order_id).status) == (
        DeliveryStatus.ARRIVED,
        OrderStatus.OUT_FOR_DELIVERY,
    )
    assert _movements(stop.order_id) == []


def test_a_scope_lock_timeout_in_the_legacy_task_still_retries(app, db, aziz, monkeypatch, retries, enqueued):
    """Any other conflict of the transition keeps the task's retry: a lock that times out now is free seconds later."""
    big = nineteen(db, trip_category(db))
    trip(db, aziz, bottles=10)
    stop = _stop(db, aziz, [(big, 2)])
    _scope_lock_timeout(monkeypatch)

    with pytest.raises(Retry):
        process_delivery_confirmation_task(stop.id, {"photos": [], "notes": None, "customer_present": True})

    [asked] = retries
    assert (type(asked["exc"]), asked["exc"].error_code) == (ConflictError, "BOTTLE_SCOPE_LOCK_TIMEOUT")
    db.session.expire_all()
    assert db.session.get(Order, stop.order_id).status == OrderStatus.OUT_FOR_DELIVERY


def test_the_legacy_route_and_task_book_a_van_that_holds_the_unit(client, app, db, aziz, van, pump, on_van, enqueued):
    put_on_van(db, van, pump, 1)
    stop = _stop(db, aziz, [(pump, 1)])

    response = client.post(
        LEGACY_COMPLETE.format(stop.id), json={"photos": [], "notes": None}, headers=driver_headers(app, aziz)
    )
    assert response.status_code == 200, response.get_json()
    [(_name, args, _kwargs)] = [c for c in enqueued if c[0] == process_delivery_confirmation_task.name]
    result = process_delivery_confirmation_task(*args)

    assert result["success"] is True
    db.session.expire_all()
    [movement] = _movements(stop.order_id)
    assert (movement.from_vehicle_id, movement.delivering_driver_id, movement.actor_user_id) == (
        van.id,
        aziz.id,
        aziz.id,
    )
    assert _on_van(van, pump) == 0


@pytest.fixture
def logged(app, monkeypatch):
    """The app logger's warning and exception calls, as `(level, message)`; both still reach the real logger."""
    calls = []
    for level in ("warning", "exception"):
        real = getattr(app.logger, level)

        def record(message, *args, _level=level, _real=real, **kwargs):
            calls.append((_level, message % args if args else message))
            return _real(message, *args, **kwargs)

        monkeypatch.setattr(app.logger, level, record)
    return calls


def _bulk_logs(logged):
    return [(level, message) for level, message in logged if message.startswith("Bulk ")]


@pytest.mark.parametrize("kind", ["order", "delivery"])
def test_bulk_lists_the_refused_order_and_delivers_the_rest(
    kind, client, app, db, aziz, van, pump, on_van, admin_user, logged, enqueued
):
    put_on_van(db, van, pump, 1)
    short = _stop(db, aziz, [(pump, 2)])
    covered = _stop(db, aziz, [(pump, 1)])
    ids = [short.order_id, covered.order_id] if kind == "order" else [short.id, covered.id]

    response = bulk(client, _claim_headers(app, admin_user, "admin"), kind, ids)

    assert response.status_code == 200, response.get_json()
    results = response.get_json()["data"]["results"]
    assert (results["success_count"], results["failed_count"]) == (1, 1)
    [error] = results["errors"]
    assert error == {f"{kind}_id": ids[0], "error": "The van does not hold the units this order needs"}
    # An expected refusal: a warning, no stack trace.
    assert _bulk_logs(logged) == [
        (
            "warning",
            f"Bulk {kind} action 'mark_delivered' refused for {kind}_id={ids[0]}: "
            "The van does not hold the units this order needs",
        )
    ]
    _unchanged(db, short)
    assert db.session.get(Order, covered.order_id).status == OrderStatus.DELIVERED
    assert [m.quantity for m in _movements(covered.order_id)] == [1]
    assert _on_van(van, pump) == 0


@pytest.mark.parametrize("kind", ["order", "delivery"])
def test_bulk_logs_any_other_conflict_with_its_stack(
    kind, client, app, db, aziz, admin_user, monkeypatch, logged, enqueued
):
    """Only the van refusal is an expected one: another conflict of the transition is listed too, and logged as a
    failure with its stack (`logger.exception`)."""
    big = nineteen(db, trip_category(db))
    trip(db, aziz, bottles=10)
    stop = _stop(db, aziz, [(big, 2)])
    _scope_lock_timeout(monkeypatch)
    target = stop.order_id if kind == "order" else stop.id

    response = bulk(client, _claim_headers(app, admin_user, "admin"), kind, [target])

    assert response.status_code == 200, response.get_json()
    [error] = response.get_json()["data"]["results"]["errors"]
    assert error[f"{kind}_id"] == target
    assert [level for level, _message in _bulk_logs(logged)] == ["exception"]


@pytest.mark.parametrize("delivery_row", ["driverless", "none"])
def test_an_accessory_order_without_a_driver_is_refused(delivery_row, client, app, db, van, pump, admin_user, enqueued):
    put_on_van(db, van, pump, 2)
    if delivery_row == "driverless":
        stop = _stop(db, None, [(pump, 1)], status=DeliveryStatus.SCHEDULED)
        order_id = stop.order_id
    else:
        order_id = order_with_lines(db, trip_customer(db), [(pump, 1)], status=OrderStatus.CONFIRMED).id

    response = orders_page(client, order_id, _claim_headers(app, admin_user, "admin"))

    assert refusal(response) == (
        409,
        "STOCK_NOT_ON_BOARD",
        {"reason": "no_driver", "lines": [_short(pump, 1, 0)], "can_override": False},
    )
    _request_ended(db)
    assert db.session.get(Order, order_id).status != OrderStatus.DELIVERED
    assert _movements(order_id) == []


@pytest.mark.parametrize("event", ["failed", "reassigned", "returned", "cancelled"])
def test_no_movement_for(event, client, app, db, aziz, bobur, van, pump, on_van, admin_user, enqueued):
    put_on_van(db, van, pump, 1)
    stop = _stop(db, aziz, [(pump, 1)])
    admin = _claim_headers(app, admin_user, "admin")

    if event == "failed":
        body = StaffAPIClient.delivery_status_body(
            "failed", {"fail_reason": "customer_unavailable"}, delivery_address_id=stop.order.delivery_address_id
        )
        response = client.put(STAFF_STATUS.format(stop.id), json=body, headers=driver_headers(app, aziz))
    elif event == "reassigned":
        response = client.put(REASSIGN.format(stop.id), json={"new_delivery_person_id": bobur.id}, headers=admin)
    elif event == "returned":
        response = delivery_page(client, stop.id, admin, status="returned", reason="Customer moved away")
    else:
        response = orders_page(client, stop.order_id, admin, status="cancelled", reason="Customer cancelled")

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert StockMovement.query.filter_by(order_id=stop.order_id).all() == []
    assert _on_van(van, pump) == 1


@pytest.mark.parametrize("water", ["nineteen", "ten_litre", "subscription"])
def test_water_orders_write_no_movement(water, client, app, db, aziz, admin_user, enqueued):
    category = trip_category(db)
    product = ten_litre(db, category) if water == "ten_litre" else nineteen(db, category)
    trip(db, aziz, bottles=10, units={product.id: 10} if water == "ten_litre" else None)
    stop = _stop(db, aziz, [(product, 2)])
    if water == "subscription":
        stop.order.is_subscription_order = True
        db.session.commit()

    response = orders_page(client, stop.order_id, _claim_headers(app, admin_user, "admin"))

    assert response.status_code == 200, response.get_json()
    assert db.session.get(Order, stop.order_id).status == OrderStatus.DELIVERED
    assert StockMovement.query.count() == 0


def test_a_ten_litre_tryout_handoff_writes_no_movement(client, app, db, aziz, enqueued):
    small = ten_litre(db, trip_category(db))
    trip(db, aziz, units={small.id: 12})
    task_id = _handoff_task_id(db, aziz, [(small, 2)])

    with app.app_context():
        headers = staff_headers(aziz)
    response = client.post(HANDOFF.format(task_id), json={}, headers=headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert StockMovement.query.count() == 0


def test_a_replayed_booking_returns_the_same_movement(client, app, db, aziz, van, pump, on_van, enqueued):
    """The van's only pump went with the order. Booking it again returns that movement through the ledger's key; the
    empty van is not judged again (a booked product is not short) and nothing moves."""
    put_on_van(db, van, pump, 1)
    stop = _stop(db, aziz, [(pump, 1)])
    assert bot_delivered(client, app, stop, aziz).status_code == 200
    db.session.expire_all()
    [booked] = _movements(stop.order_id)

    order = OrderService.lock_for_delivered(stop.order_id)
    replayed = VanStockBooking.book_delivered(order, updated_by=aziz.id)
    db.session.commit()

    assert [m.id for m in replayed] == [booked.id]
    assert len(_movements(stop.order_id)) == 1
    assert _on_van(van, pump) == 0


def test_a_mixed_order_books_only_its_accessories(client, app, db, aziz, van, pump, enqueued):
    """18.9 L and a pump on one order: the water keeps the trip and the warehouse stock, the pump leaves the van."""
    big = nineteen(db, trip_category(db))
    session = trip(db, aziz, bottles=10)
    session.vehicle_id = van.id
    db.session.commit()
    handle = make_accessory(db, name="Ko'tarish dastagi", price=25000)
    put_on_van(db, van, pump, 2)
    put_on_van(db, van, handle, 2)
    stop = _stop(db, aziz, [(big, 2), (pump, 1), (handle, 2)])

    response = bot_delivered(client, app, stop, aziz, cash=2 * 15000 + PUMP_PRICE + 2 * 25000)

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    booked = sorted((m.product_id, m.quantity, m.idempotency_key) for m in _movements(stop.order_id))
    assert booked == [
        (pump.id, 1, f"deliver:{stop.order_id}:{pump.id}"),
        (handle.id, 2, f"deliver:{stop.order_id}:{handle.id}"),
    ]
    assert (_on_van(van, pump), _on_van(van, handle)) == (1, 0)
