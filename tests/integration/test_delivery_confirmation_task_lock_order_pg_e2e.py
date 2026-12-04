"""REAL POSTGRES: the legacy delivery-confirmation task takes the Delivered's locks before its trip guard (lock audit
L5; spec docs/superpowers/specs/2026-12-03-lock-hardening-design.md §2.5).

`process_delivery_confirmation_task` (queued by `POST /api/v1/delivery/driver/complete/<id>`) runs the bottle-trip
guard (`BottleTrackingService.assert_driver_can_progress_delivery`) before it moves the order to Delivered. For a stop
never bound to a trip (assigned from the office, so no bot accept bound it), the guard late-binds the order onto the
driver's open trip (`rebind_order_to_session`): the binding's INSERT takes FOR KEY SHARE on the Order row through its
foreign-key check, before the task holds the Delivery. A reschedule of the same order holds the Delivery and then
wants the Order FOR UPDATE, which waits on that KEY SHARE; the task then wanted the Delivery
(`OrderService.lock_for_delivered` inside `update_order_status`): 40P01.

The task now takes `OrderService.lock_for_delivered` first, as the driver's tap does (`StaffService.
update_delivery_status`), so whichever comes second waits on the Delivery:

* task first: X is delivered, bound once to the driver's trip; the reschedule then reads a delivered order and is
  refused (`reschedule_block_code`);
* reschedule first: an ARRIVED stop may be rescheduled, so X moves to tomorrow, off the driver's route; the task then
  reads it there, cannot deliver it and fails, writing nothing (no binding). Before, it failed the same way one retry
  later: its first run's claim found the order no longer OUT_FOR_DELIVERY (a ConflictError, retried in 180 s).

The interleaving is forced with `_double_tap` (test_bottle_transfer_races_pg_e2e.py), and the database's deadlock
counter must not move (`no_new_deadlocks`). The reschedule runs the route the Reschedule modal calls; the task runs as
its worker runs it, on its own thread, app context, session and connection. Celery publishing (`enqueued`) and the
customer notification are faked.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from business_app.models.bottle import DriverBottleSessionOrder
from business_app.models.delivery import Delivery
from business_app.models.order import Order, OrderStatusHistory
from business_app.models.product import Product
from business_app.models.van_stock import StockMovement
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.dispatch_service import DispatchService
from business_app.services.notification_service import NotificationService
from business_app.services.order_schedule_service import OrderScheduleService
from business_app.tasks.delivery_tasks import process_delivery_confirmation_task
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod, UserRole, UserType
from tests.integration.test_bottle_lock_order_pg_e2e import _customer, _drivers_trip, _stop, _water
from tests.integration.test_bottle_transfer_races_pg_e2e import _admin_bearer, _double_tap
from tests.integration.test_customer_cancel_races_pg import _user
from tests.integration.test_order_death_lock_order_pg_e2e import _error_code, _in_order, _redis
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

RESCHEDULE = "/api/v1/admin/orders/{}/schedule"
STOCK = 100  # the water's stock at setup (`_water`)


def _confirmation(notes=None):
    """What `POST /api/v1/delivery/driver/complete/<id>` queues (api/delivery.py `complete_delivery`) when the driver
    sends no photo and no signature."""
    return {"photos": [], "signature": None, "notes": notes, "customer_present": True}


def _confirmation_task_runs(delivery_id, confirmation):
    """The task's run on its worker, answered in the shape `_double_tap`'s threads read. `run`, in the thread's own
    app context (this test's Postgres app), as test_order_death_lock_order_pg_e2e.py runs its beat task."""

    def runs(_client):
        result = process_delivery_confirmation_task.run(delivery_id, confirmation)
        return SimpleNamespace(status_code=200, get_json=lambda: result)

    return runs


def _office_reschedules(admin, order_id, day):
    """What the Reschedule modal (Orders.js / Delivery.js) sends: the new day, no window, the reason."""
    headers = _admin_bearer(admin)
    body = {"delivery_date": day.isoformat(), "reason": "Customer away"}
    return lambda client: client.patch(RESCHEDULE.format(order_id), json=body, headers=headers)


@pytest.mark.parametrize("first", ["task", "reschedule"])
def test_the_confirmation_task_late_binding_its_order_and_a_reschedule_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Dilshod is at Aziza's door with her cash order X (one 18.9 L bottle), assigned to him from the office, so never
    bound to his open trip. His legacy Complete queues the confirmation task while the office reschedules X to
    tomorrow. Whichever comes second waits on X's Delivery, and the database detects no deadlock."""
    _redis()
    monkeypatch.setattr(NotificationService, "send_notification", lambda *a, **k: None)
    admin = _user(pg_db, "+998901281009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901281001", delivered=0)
    trip_id = trip.id
    stop = _stop(
        pg_db,
        _water(pg_db),
        _customer(pg_db, "+998901281002"),
        bottles=1,
        status=DeliveryStatus.ARRIVED,
        driver=driver,
        trip=None,
        payment_method=PaymentMethod.CASH,
    )
    delivery_id, order_id = stop.id, stop.order_id
    assert DriverBottleSessionOrder.query.filter_by(order_id=order_id).count() == 0
    # An ARRIVED stop may still be rescheduled (the ONE rule, read, not restated): the driver loses it.
    assert OrderScheduleService.reschedule_block_code(stop.order) is None
    tomorrow = DispatchService.today() + timedelta(days=1)
    water_id = stop.order.order_items[0].product_id
    taps = {
        "task": _confirmation_task_runs(delivery_id, _confirmation()),
        "reschedule": _office_reschedules(admin, order_id, tomorrow),
    }
    second = "reschedule" if first == "task" else "task"
    held = {
        # The guard's late-bind has inserted X's binding: the INSERT's key check holds X's Order row.
        "task": dict(owner=BottleTrackingService, held_method="rebind_order_to_session"),
        # The reschedule holds X's Delivery and then its Order.
        "reschedule": dict(owner=OrderScheduleService, held_method="lock_delivery_then_order"),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("task", "reschedule"),
    )

    (_, task_result), (reschedule_status, reschedule_body) = answers["task"], answers["reschedule"]
    pg_db.session.expire_all()
    order, delivery = pg_db.session.get(Order, order_id), pg_db.session.get(Delivery, delivery_id)
    bound_to = [row.session_id for row in DriverBottleSessionOrder.query.filter_by(order_id=order_id)]
    moves = [row.new_status for row in OrderStatusHistory.query.filter_by(order_id=order_id).order_by("id")]
    stock = pg_db.session.get(Product, water_id).stock_quantity
    assert StockMovement.query.count() == 0
    if first == "task":
        assert (task_result["success"], task_result["delivery_id"]) == (True, delivery_id), task_result
        assert (order.status, delivery.status) == (OrderStatus.DELIVERED, DeliveryStatus.DELIVERED)
        # The reschedule waited for the task, then read the delivered order and was refused for it.
        refusal = OrderScheduleService.reschedule_block_code(order)
        assert refusal == "ORDER_NOT_RESCHEDULABLE"
        assert (reschedule_status, _error_code(reschedule_body)) == (400, refusal), reschedule_body
        assert bound_to == [trip_id]
        assert (moves, stock) == ([OrderStatus.DELIVERED], STOCK - 1)
    else:
        assert reschedule_status == 200, reschedule_body
        # The task waited for the reschedule, then read X moved to tomorrow, off Dilshod's route: it cannot be
        # Delivered, so the task fails and writes nothing (a refusal, not a retry).
        assert (task_result["success"], task_result["delivery_id"]) == (False, delivery_id), task_result
        assert (order.status, delivery.status, delivery.delivery_person_id) == (
            OrderStatus.CONFIRMED,
            DeliveryStatus.RESCHEDULED,
            None,
        )
        assert order.delivery_date == tomorrow
        # No binding, no Delivered history row, no stock taken: only the reschedule's own move is on the order.
        assert (bound_to, moves, stock) == ([], [OrderStatus.CONFIRMED], STOCK)


@pytest.mark.parametrize("first", ["task", "reschedule"])
def test_a_duplicate_confirmation_of_a_delivered_order_and_a_reschedule_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza's cash order X (one 18.9 L bottle) is already Delivered by Dilshod, never bound to his open trip. A
    duplicate of his legacy Complete, with a note, runs the confirmation task again while the office tries to
    reschedule X. The task's guard late-binds X (the INSERT's key check holds X's Order row) and then writes the note
    on X's Delivery; the reschedule held the Delivery and wanted the Order FOR UPDATE: 40P01 while the task took its
    Delivered locks only for an order not yet delivered. It takes them on every run now, so whichever comes second
    waits on X's Delivery. In both orders: the reschedule is refused for the delivered order, the note is saved, X is
    bound once to the trip, and nothing is delivered twice (no history row, no stock)."""
    _redis()
    monkeypatch.setattr(NotificationService, "send_notification", lambda *a, **k: None)
    admin = _user(pg_db, "+998901282009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901282001", delivered=1)
    trip_id = trip.id
    stop = _stop(
        pg_db,
        _water(pg_db),
        _customer(pg_db, "+998901282002"),
        bottles=1,
        status=DeliveryStatus.DELIVERED,
        driver=driver,
        trip=None,
        payment_method=PaymentMethod.CASH,
    )
    delivery_id, order_id = stop.id, stop.order_id
    water_id = stop.order.order_items[0].product_id
    stop.order.status = OrderStatus.DELIVERED
    stop.delivered_at = datetime.now(UTC)
    pg_db.session.commit()
    assert DriverBottleSessionOrder.query.filter_by(order_id=order_id).count() == 0
    refusal = OrderScheduleService.reschedule_block_code(stop.order)
    assert refusal == "ORDER_NOT_RESCHEDULABLE"
    note = "Left with the building guard"
    taps = {
        "task": _confirmation_task_runs(delivery_id, _confirmation(note)),
        "reschedule": _office_reschedules(admin, order_id, DispatchService.today() + timedelta(days=1)),
    }
    second = "reschedule" if first == "task" else "task"
    held = {
        "task": dict(owner=BottleTrackingService, held_method="rebind_order_to_session"),
        "reschedule": dict(owner=OrderScheduleService, held_method="lock_delivery_then_order"),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("task", "reschedule"),
    )

    (_, task_result), (reschedule_status, reschedule_body) = answers["task"], answers["reschedule"]
    assert (task_result["success"], task_result["delivery_id"]) == (True, delivery_id), task_result
    assert (reschedule_status, _error_code(reschedule_body)) == (400, refusal), reschedule_body
    pg_db.session.expire_all()
    order, delivery = pg_db.session.get(Order, order_id), pg_db.session.get(Delivery, delivery_id)
    assert (order.status, delivery.status, delivery.delivery_person_id) == (
        OrderStatus.DELIVERED,
        DeliveryStatus.DELIVERED,
        driver.id,
    )
    assert delivery.delivery_notes == note
    assert [row.session_id for row in DriverBottleSessionOrder.query.filter_by(order_id=order_id)] == [trip_id]
    assert OrderStatusHistory.query.filter_by(order_id=order_id).count() == 0
    assert (pg_db.session.get(Product, water_id).stock_quantity, StockMovement.query.count()) == (STOCK, 0)
