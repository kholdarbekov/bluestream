"""REAL POSTGRES: confirming an order never waits for its held delivery (lock audit L3; spec
docs/superpowers/specs/2026-12-03-lock-hardening-design.md §2.3).

A PENDING order's delivery row can be held in `rescheduled` (R23: a reschedule never confirms an order, so an unpaid
order's row is held even on a due day). Confirming the order releases it: the Click COMPLETE takes the order's row
(`CashCollectionService.lock_gateway_orders`), claims CONFIRMED (`OrderService._claim_status_transition`), and
`OrderScheduleService.ensure_delivery_if_due` hands the held row to `_release_held_delivery`, which needs the Delivery
row. Every other writer of a delivery takes the Delivery first and then the Order (`lock_delivery_then_order`), so a
reschedule of the same order in between deadlocked (40P01) with the confirm.

`_release_held_delivery` now takes the Delivery row FOR UPDATE SKIP LOCKED. A row another transaction holds is left
as it is and the release answers None, as for a row that is not due yet:

* a reschedule that held the row re-decides it itself once the confirm has committed (a CONFIRMED order's row lands
  `scheduled` when due);
* a writer that holds the row and never re-decides it (the Deliveries page's notes edit) leaves it to the release
  sweep, `release_due_scheduled_orders`, within `SCHEDULED_RELEASE_SWEEP_MINUTES` (owner yes, 2026-12-03).

The interleaving is forced with `double_tap` (pg_race_harness.py), or, where the second side must
NOT wait, with a hold of its own. Each request runs the route the app calls on its own thread, app context, session
and connection. The database's deadlock counter must not move (`no_new_deadlocks`). Celery publishing is faked
(`enqueued`), and on the Click path the fiscal-receipt queue and the notification sender (`_click_rail`). The clock is
noon in Tashkent on the real date (`local_noon`), so the held row is due whatever time the suite runs.
"""

import logging
import threading
from datetime import UTC, datetime, time

import pytest
from sqlalchemy import event, text

from business_app.models.delivery import Delivery, DeliveryStatusHistory
from business_app.models.order import Order
from business_app.models.payment import CashCollectionEvent, Payment
from business_app.services.admin_delivery_service import AdminDeliveryService
from business_app.services.order_schedule_service import OrderScheduleService
from business_app.services.order_service import OrderService
from business_app.tasks.order_tasks import release_due_scheduled_orders
from business_app.utils.delivery_window import window_slot_label
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod, PaymentStatus, UserRole, UserType
from tests.integration.pg_race_harness import (
    LOCK_WAIT_BOUND_S,
    admin_bearer,
    double_tap,
    finish,
    make_user,
    start_thread,
)
from tests.integration.payment_builders import seed_click_payment
from tests.integration.test_bottle_lock_order_pg_e2e import _customer, _water
from tests.integration.test_order_death_lock_order_pg_e2e import (
    _click_complete,
    _click_rail,
    _error_code,
    _in_order,
    _orders_page_cancels,
    _redis,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import order_with_lines

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

RESCHEDULE = "/api/v1/admin/orders/{}/schedule"
ADMIN_DELIVERY = "/api/v1/admin/deliveries/{}"
# The customer's own window, and the one the office moves her to (both still open at noon).
MORNING = (time(10, 0), time(13, 0))
AFTERNOON = ("15:00", "18:00")
HOLD_NOTE = "Rescheduled to {}"
SCHEDULE_LOGGER = "business_app.services.order_schedule_service"
# The history row the release itself writes: `(changed_by, automatic, notes)`.
RELEASED = (None, True, "Released to drivers on its rescheduled date")


def _held_click_order(pg_db, phone, today):
    """Aziza's unpaid Click order X (2 bottles, 30 000) for today, morning window, its PENDING payment, and its
    delivery held in `rescheduled`, driverless, as a reschedule of a PENDING order leaves it (R23). Seeded directly,
    the way test_scheduled_order_release_e2e.py `_hold` seeds the held shape. Returns `(order, payment, delivery)`."""
    order = order_with_lines(
        pg_db, _customer(pg_db, phone), [(_water(pg_db), 2)], status=OrderStatus.PENDING,
        payment_method=PaymentMethod.CLICK,
    )
    order.delivery_date = today
    order.delivery_window_start, order.delivery_window_end = MORNING
    delivery = Delivery(
        order_id=order.id,
        status=DeliveryStatus.RESCHEDULED,
        delivery_person_id=None,
        estimated_delivery_time=None,
        scheduled_date=datetime.combine(today, time(0, 0), tzinfo=UTC),
        scheduled_time_slot=window_slot_label(*MORNING),
        delivery_attempts=1,
    )
    pg_db.session.add(delivery)
    pg_db.session.flush()
    pg_db.session.add(
        DeliveryStatusHistory(
            delivery_id=delivery.id,
            old_status=DeliveryStatus.FAILED,
            new_status=DeliveryStatus.RESCHEDULED,
            changed_by=None,
            notes=HOLD_NOTE.format(today.isoformat()),
        )
    )
    pg_db.session.commit()
    payment = seed_click_payment(pg_db, order, f"PAY-HELD-{order.id}")
    return order, payment, delivery


def _orders_page_reschedules(admin, order_id, today):
    """What the Reschedule modal (Orders.js / Delivery.js) sends: today, the afternoon window, the reason."""
    headers = admin_bearer(admin)
    body = {
        "delivery_date": today.isoformat(),
        "delivery_window_start": AFTERNOON[0],
        "delivery_window_end": AFTERNOON[1],
        "reason": "Customer asked for the afternoon",
    }
    return lambda client: client.patch(RESCHEDULE.format(order_id), json=body, headers=headers)


def _deliveries_page_saves_notes(admin, delivery_id, notes):
    """What Delivery.js `handleUpdateSubmit` sends when the office only edits the row's notes: its own status."""
    headers = admin_bearer(admin)
    body = {"status": "rescheduled", "notes": notes}
    return lambda client: client.put(ADMIN_DELIVERY.format(delivery_id), json=body, headers=headers)


def _history_after_the_hold(delivery_id):
    """The delivery's history rows after the seeded hold, as `(old, new, changed_by, automatic, notes)`."""
    rows = DeliveryStatusHistory.query.filter_by(delivery_id=delivery_id).order_by(DeliveryStatusHistory.id).all()
    return [(r.old_status, r.new_status, r.changed_by, bool(r.automatic), r.notes) for r in rows[1:]]


# --------------------------------------------------------------------------- #
# The office reschedules the held stop while Click confirms its order
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["complete", "reschedule"])
def test_a_payment_confirming_an_order_whose_held_delivery_is_being_rescheduled_does_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, local_noon, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza's unpaid Click order X is for today, its delivery held (`rescheduled`) because X is PENDING. She pays
    (Click COMPLETE) while the office moves X to this afternoon. The COMPLETE held X's Order row (its claim) and then
    needed X's Delivery row to release it; the reschedule held the Delivery and waited for the Order: 40P01. The
    release now skips a Delivery row another transaction holds, so in both orders the payment is answered 0, X is
    CONFIRMED, the reschedule answers 200, and the row is back in today's pool (`scheduled`), released by whichever
    decided last:

    * complete first: the release finds the row held by the reschedule and leaves it; the reschedule, behind the
      confirm, reads X CONFIRMED and lands the row `scheduled` itself;
    * reschedule first: the reschedule keeps the row held (X is still PENDING); the confirm, behind it, releases it."""
    _redis()
    _click_rail(pg_app, monkeypatch)
    today = local_noon.date()
    admin = make_user(pg_db, "+998901281009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    admin_id = admin.id
    order, payment, delivery = _held_click_order(pg_db, "+998901281002", today)
    order_id, payment_id, delivery_id = order.id, payment.id, delivery.id
    taps = {
        "complete": _click_complete(order.order_number, payment_id, order.total_amount, "958001"),
        "reschedule": _orders_page_reschedules(admin, order_id, today),
    }
    second = "reschedule" if first == "complete" else "complete"
    held = {
        # Its claim has taken X's Order row (after its Payment row); the release has not run yet.
        "complete": dict(owner=OrderService, held_method="_claim_status_transition"),
        # X's Delivery, then X's Order, both locked; nothing written yet.
        "reschedule": dict(owner=OrderScheduleService, held_method="lock_delivery_then_order"),
    }[first]

    answers = _in_order(
        first,
        double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("complete", "reschedule"),
    )

    (complete_status, complete_body), (reschedule_status, reschedule_body) = (
        answers["complete"],
        answers["reschedule"],
    )
    assert (complete_status, complete_body["error"]) == (200, 0), complete_body
    assert reschedule_status == 200, reschedule_body
    pg_db.session.expire_all()
    order = pg_db.session.get(Order, order_id)
    delivery = pg_db.session.get(Delivery, delivery_id)
    assert pg_db.session.get(Payment, payment_id).status == PaymentStatus.COMPLETED
    assert (order.status, order.is_paid, order.delivery_date) == (OrderStatus.CONFIRMED, True, today)
    assert (order.delivery_window_start, order.delivery_window_end) == (time(15, 0), time(18, 0))
    assert (delivery.status, delivery.delivery_person_id) == (DeliveryStatus.SCHEDULED, None)
    assert delivery.estimated_delivery_time is not None
    if first == "complete":
        released_by = (admin_id, False, HOLD_NOTE.format(today.isoformat()))
    else:
        released_by = RELEASED
    assert _history_after_the_hold(delivery_id) == [
        (DeliveryStatus.RESCHEDULED, DeliveryStatus.SCHEDULED, *released_by)
    ]
    # Nothing is left for the sweep.
    assert release_due_scheduled_orders.run() == {"released": 0, "failed": 0, "awaiting": 0, "zone_held": 0}


# --------------------------------------------------------------------------- #
# The office cancels the held order while Click confirms it
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["complete", "cancel"])
def test_a_payment_confirming_an_order_the_office_is_cancelling_does_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, local_noon, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza's unpaid Click order X is for today, its delivery held (`rescheduled`). She pays (Click COMPLETE) while
    the office cancels X on the Orders page. Every death takes X's Delivery and then X's Order
    (`OrderService.lock_for_dead_transition`, lock audit L1); the COMPLETE held X's Order (its claim) and then needed
    the Delivery to release it: 40P01. The release now skips a Delivery row another transaction holds:

    * complete first: X is CONFIRMED and paid; its release finds the row held by the cancel and leaves it. The cancel,
      which judged X PENDING before it waited, finds X moved and applies nothing (`ORDER_STATUS_CONFLICT`, answered as
      every other conflict on this route: a bare 400). The row stays held until the next sweep tick releases it;
    * cancel first: X and its delivery are cancelled; the COMPLETE, behind it, meets a cancelled payment that owes
      nothing and is refused (-2, the amount no longer matches, as in test_order_death_lock_order_pg_e2e.py's deadline
      sweep): nothing confirmed, credited or released."""
    _redis()
    _click_rail(pg_app, monkeypatch)
    today = local_noon.date()
    admin = make_user(pg_db, "+998901283009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    order, payment, delivery = _held_click_order(pg_db, "+998901283002", today)
    order_id, payment_id, delivery_id, customer_id = order.id, payment.id, delivery.id, order.user_id
    taps = {
        "complete": _click_complete(order.order_number, payment_id, order.total_amount, "958201"),
        "cancel": _orders_page_cancels(admin, order_id, "Customer called to cancel"),
    }
    second = "cancel" if first == "complete" else "complete"
    held = {
        # Its claim has taken X's Order row (after its Payment row); the release has not run yet.
        "complete": dict(owner=OrderService, held_method="_claim_status_transition"),
        # The death's entry: X's Delivery, then X's Order, both locked; nothing written yet.
        "cancel": dict(owner=OrderService, held_method="lock_for_dead_transition"),
    }[first]

    answers = _in_order(
        first,
        double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("complete", "cancel"),
    )

    (complete_status, complete_body), (cancel_status, cancel_body) = answers["complete"], answers["cancel"]
    pg_db.session.expire_all()
    order = pg_db.session.get(Order, order_id)
    delivery = pg_db.session.get(Delivery, delivery_id)
    payment = pg_db.session.get(Payment, payment_id)
    credits = CashCollectionEvent.query.filter_by(customer_id=customer_id).all()
    if first == "complete":
        assert (complete_status, complete_body["error"]) == (200, 0), complete_body
        assert (cancel_status, _error_code(cancel_body)) == (400, None), cancel_body
        assert (order.status, order.is_paid, payment.status) == (
            OrderStatus.CONFIRMED,
            True,
            PaymentStatus.COMPLETED,
        )
        assert credits == []
        # Skipped by the release, re-decided by nobody: still held, then released by the sweep.
        assert delivery.status == DeliveryStatus.RESCHEDULED
        assert _history_after_the_hold(delivery_id) == []
        assert release_due_scheduled_orders.run() == {"released": 1, "failed": 0, "awaiting": 0, "zone_held": 0}
        pg_db.session.expire_all()
        delivery = pg_db.session.get(Delivery, delivery_id)
        assert (delivery.status, delivery.delivery_person_id) == (DeliveryStatus.SCHEDULED, None)
        assert _history_after_the_hold(delivery_id) == [
            (DeliveryStatus.RESCHEDULED, DeliveryStatus.SCHEDULED, *RELEASED)
        ]
    else:
        assert cancel_status == 200, cancel_body
        assert (complete_status, complete_body["error"]) == (200, -2), complete_body
        assert (order.status, order.is_paid, payment.status) == (
            OrderStatus.CANCELLED,
            False,
            PaymentStatus.CANCELLED,
        )
        assert delivery.status == DeliveryStatus.CANCELLED
        assert credits == []
        assert release_due_scheduled_orders.run() == {"released": 0, "failed": 0, "awaiting": 0, "zone_held": 0}


# --------------------------------------------------------------------------- #
# A notes edit holds the row while Click confirms: the sweep releases it
# --------------------------------------------------------------------------- #


def test_a_held_delivery_busy_when_its_order_is_confirmed_is_released_by_the_sweep(
    pg_app, pg_db, monkeypatch, enqueued, local_noon, caplog  # noqa: F811 -- `enqueued` is the fixture
):
    """The office is saving a note on X's held row on the Deliveries page (it locks the Delivery row, never the
    Order) when Aziza's Click payment confirms X. The confirm does not wait for the row: it answers 0 at once, X is
    CONFIRMED and paid, and the row stays held, logged as left for the sweep. The note is saved behind it. The next
    sweep tick (`release_due_scheduled_orders`) releases the row into today's pool, once: `scheduled`, driverless,
    with an ETA, one automatic history row, the note kept."""
    _redis()
    _click_rail(pg_app, monkeypatch)
    today = local_noon.date()
    admin = make_user(pg_db, "+998901282009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    order, payment, delivery = _held_click_order(pg_db, "+998901282002", today)
    order_id, payment_id, delivery_id = order.id, payment.id, delivery.id

    notes_holds = threading.Event()
    release_the_notes = threading.Event()
    normalize = AdminDeliveryService._normalize_status

    def held(raw_status):
        # Called after the notes edit has locked the Delivery row, before it commits.
        result = normalize(raw_status)
        if threading.current_thread().name == "notes" and not notes_holds.is_set():
            notes_holds.set()
            assert release_the_notes.wait(timeout=3 * LOCK_WAIT_BOUND_S), "the test never released the notes edit"
        return result

    monkeypatch.setattr(AdminDeliveryService, "_normalize_status", staticmethod(held))
    answers, errors = {}, []
    notes = start_thread(
        "notes", pg_app, _deliveries_page_saves_notes(admin, delivery_id, "Gate code 4512"), answers, errors,
        finally_set=notes_holds,
    )
    complete = start_thread(
        "complete", pg_app, _click_complete(order.order_number, payment_id, order.total_amount, "958101"), answers,
        errors,
    )

    # The app's logging config stops `business_app.*` records at their own handlers (`propagate = False`), so the
    # capture handler is put on the service's logger itself, as test_order_notification_outcome_log.py does.
    schedule_logger = logging.getLogger(SCHEDULE_LOGGER)
    schedule_logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO, logger=SCHEDULE_LOGGER)
    notes.start()
    try:
        assert notes_holds.wait(timeout=LOCK_WAIT_BOUND_S), "the notes edit never reached its hold point"
        assert errors == [], errors
        complete.start()
        complete.join(timeout=LOCK_WAIT_BOUND_S)
        assert not complete.is_alive(), "the payment waited for the delivery row the notes edit holds"
        assert errors == [], errors
        # While the notes edit still holds the row: X is confirmed and paid, its row untouched.
        pg_db.session.expire_all()
        assert pg_db.session.get(Order, order_id).status == OrderStatus.CONFIRMED
        assert pg_db.session.get(Payment, payment_id).status == PaymentStatus.COMPLETED
        assert pg_db.session.get(Delivery, delivery_id).status == DeliveryStatus.RESCHEDULED
    finally:
        release_the_notes.set()
        finish(notes, *([complete] if complete.ident else []))
        schedule_logger.removeHandler(caplog.handler)

    assert errors == [], errors
    complete_status, complete_body = answers["complete"]
    assert (complete_status, complete_body["error"]) == (200, 0), complete_body
    notes_status, notes_body = answers["notes"]
    assert notes_status == 200, notes_body
    busy = [
        r.getMessage()
        for r in caplog.records
        if r.name == SCHEDULE_LOGGER and "busy" in r.getMessage()
    ]
    assert busy == [f"Held delivery {delivery_id} for order {order_id} busy; left for the release sweep"]
    pg_db.session.expire_all()
    delivery = pg_db.session.get(Delivery, delivery_id)
    assert (delivery.status, delivery.delivery_notes) == (DeliveryStatus.RESCHEDULED, "Gate code 4512")
    assert _history_after_the_hold(delivery_id) == []
    offers_before = len(enqueued)

    assert release_due_scheduled_orders.run() == {"released": 1, "failed": 0, "awaiting": 0, "zone_held": 0}

    pg_db.session.expire_all()
    delivery = pg_db.session.get(Delivery, delivery_id)
    assert (delivery.status, delivery.delivery_person_id, delivery.delivery_notes) == (
        DeliveryStatus.SCHEDULED,
        None,
        "Gate code 4512",
    )
    assert delivery.estimated_delivery_time is not None
    assert _history_after_the_hold(delivery_id) == [(DeliveryStatus.RESCHEDULED, DeliveryStatus.SCHEDULED, *RELEASED)]
    # Offered to the drivers: the auto-assign timer and the diversion evaluator, for this row.
    assert sorted(name for name, args, _ in enqueued[offers_before:] if args == (delivery_id,)) == [
        "business_app.tasks.delivery_tasks.auto_assign_delivery_task",
        "business_app.tasks.delivery_tasks.evaluate_pool_insertion_suggestions_task",
    ]
    assert pg_db.session.get(Order, order_id).status == OrderStatus.CONFIRMED
    # A second tick finds nothing left.
    assert release_due_scheduled_orders.run() == {"released": 0, "failed": 0, "awaiting": 0, "zone_held": 0}


# --------------------------------------------------------------------------- #
# A child-row insert naming the held row does not make the release skip it
# --------------------------------------------------------------------------- #


def test_a_child_row_insert_naming_the_held_delivery_does_not_make_the_release_skip_it(
    pg_app, pg_db, monkeypatch, enqueued, local_noon, caplog  # noqa: F811 -- `enqueued` is the fixture
):
    """Another transaction is inserting a history row for X's held delivery and has not committed: its foreign-key
    check holds the delivery FOR KEY SHARE, and nothing else. Aziza's Click payment confirms X meanwhile. The release
    takes the row FOR NO KEY UPDATE SKIP LOCKED, which a KEY SHARE holder does not block, so it is NOT skipped: the
    COMPLETE answers 0 without waiting, and the row is back in today's pool at once (`scheduled`, driverless, an ETA,
    the automatic release history row), with no "busy" line. A FOR UPDATE SKIP LOCKED (`_lock_delivery`'s strength)
    would have skipped it, which the probe below shows on the same held row."""
    _redis()
    _click_rail(pg_app, monkeypatch)
    today = local_noon.date()
    order, payment, delivery = _held_click_order(pg_db, "+998901284002", today)
    order_id, payment_id, delivery_id = order.id, payment.id, delivery.id
    history = DeliveryStatusHistory.__table__
    schedule_logger = logging.getLogger(SCHEDULE_LOGGER)
    schedule_logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO, logger=SCHEDULE_LOGGER)
    answers, errors = {}, []
    complete = start_thread(
        "complete", pg_app, _click_complete(order.order_number, payment_id, order.total_amount, "958301"), answers,
        errors,
    )

    child = pg_db.engine.connect()
    child_insert = child.begin()
    try:
        # The child insert, left open: its FK check holds the delivery row FOR KEY SHARE until it ends.
        child.execute(
            history.insert().values(
                delivery_id=delivery_id,
                old_status=DeliveryStatus.RESCHEDULED,
                new_status=DeliveryStatus.RESCHEDULED,
                changed_by=None,
                changed_at=datetime.now(UTC),
                automatic=True,
                notes="child row in flight",
            )
        )
        with pg_db.engine.connect() as probe:
            skipped_by = {
                strength: probe.execute(
                    text(f"SELECT id FROM deliveries WHERE id = :id FOR {strength} SKIP LOCKED"), {"id": delivery_id}
                ).scalars().all()
                for strength in ("UPDATE", "NO KEY UPDATE")
            }
            probe.rollback()
        assert skipped_by == {"UPDATE": [], "NO KEY UPDATE": [delivery_id]}

        complete.start()
        complete.join(timeout=LOCK_WAIT_BOUND_S)
        assert not complete.is_alive(), "the payment waited behind a child-row insert"
        assert errors == [], errors
    finally:
        child_insert.rollback()
        child.close()
        finish(*([complete] if complete.ident else []))
        schedule_logger.removeHandler(caplog.handler)

    complete_status, complete_body = answers["complete"]
    assert (complete_status, complete_body["error"]) == (200, 0), complete_body
    pg_db.session.expire_all()
    order = pg_db.session.get(Order, order_id)
    delivery = pg_db.session.get(Delivery, delivery_id)
    assert (order.status, order.is_paid) == (OrderStatus.CONFIRMED, True)
    assert pg_db.session.get(Payment, payment_id).status == PaymentStatus.COMPLETED
    assert (delivery.status, delivery.delivery_person_id) == (DeliveryStatus.SCHEDULED, None)
    assert delivery.estimated_delivery_time is not None
    assert _history_after_the_hold(delivery_id) == [(DeliveryStatus.RESCHEDULED, DeliveryStatus.SCHEDULED, *RELEASED)]
    assert [r.getMessage() for r in caplog.records if r.name == SCHEDULE_LOGGER and "busy" in r.getMessage()] == []
    assert release_due_scheduled_orders.run() == {"released": 0, "failed": 0, "awaiting": 0, "zone_held": 0}


# --------------------------------------------------------------------------- #
# The release sweep ticks while Click confirms the held order
# --------------------------------------------------------------------------- #


def _sweep_tick(pg_app, results, errors, finally_set):
    """One tick of the release sweep: the Celery task body `release_due_scheduled_orders`, called directly on a thread
    of its own (its own app context, session and connection), as a worker runs it. Celery publishing is faked
    (`enqueued`). `finally_set` is set however it ends, as `start_thread`'s."""

    def run():
        with pg_app.app_context():
            try:
                results.append(release_due_scheduled_orders.run())
            except Exception as exc:  # noqa: BLE001 -- named by the assertion that reads `errors`
                errors.append(f"sweep: {exc!r}")
            finally:
                finally_set.set()

    return threading.Thread(target=run, name="sweep")


@pytest.mark.parametrize("first", ["sweep", "confirm"])
def test_the_held_slot_sweep_and_a_confirm_of_the_same_order_serialize(
    pg_app, pg_db, monkeypatch, enqueued, local_noon, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza's unpaid Click order X is for today, its delivery held (`rescheduled`) because X is PENDING. She pays
    (Click COMPLETE) while a tick of the release sweep runs. The two never take the same row: the sweep picks its
    orders with a plain read of the committed rows, and only a CONFIRMED or PREPARING order is one of them
    (`held_order_candidates_filter`); the confirm's claim (X's Order row) and its release of the held row
    (`_release_held_delivery`) commit together. So a tick that reads X before the confirm commits leaves X alone,
    and neither side waits for the other:

    * sweep first: held right after its candidate read, in which X is PENDING. The confirm, run to its end meanwhile,
      releases the row itself; the tick resumes and releases nothing;
    * confirm first: held right after its claim (X's Order row taken, CONFIRMED not committed). The tick, run to its
      end meanwhile, reads X PENDING and releases nothing; the confirm then releases the row.

    Either way exactly one release, the confirm's: the payment is answered 0, X is CONFIRMED and paid, its row is back
    in today's pool (`scheduled`, driverless, an ETA) with one automatic release history row, the tick counts
    nothing, and the next tick finds nothing left."""
    _redis()
    _click_rail(pg_app, monkeypatch)
    today = local_noon.date()
    order, payment, delivery = _held_click_order(pg_db, "+998901285002", today)
    order_id, payment_id, delivery_id = order.id, payment.id, delivery.id
    answers, errors, ticks = {}, [], []
    holds = {"sweep": threading.Event(), "confirm": threading.Event()}
    # Set only at the hold point. `holds[side]` is also its thread's `finally_set`, so it alone cannot tell a side
    # that reached its hold from one that just ended -- and two sides run one after the other would still pass.
    reached = {"sweep": threading.Event(), "confirm": threading.Event()}
    release_the_first = threading.Event()

    def hold_here(side):
        if threading.current_thread().name == side and not holds[side].is_set():
            reached[side].set()
            holds[side].set()
            assert release_the_first.wait(timeout=3 * LOCK_WAIT_BOUND_S), f"the test never released the {side}"

    claim = OrderService._claim_status_transition

    def held_claim(self, *args, **kwargs):
        result = claim(self, *args, **kwargs)
        if first == "confirm":
            hold_here("confirm")
        return result

    def held_after_the_candidate_read(conn, cursor, statement, parameters, context, executemany):
        if first == "sweep" and "FROM orders LEFT OUTER JOIN deliveries" in statement:
            hold_here("sweep")

    monkeypatch.setattr(OrderService, "_claim_status_transition", held_claim)
    event.listen(pg_db.engine, "after_cursor_execute", held_after_the_candidate_read)
    threads = {
        "sweep": _sweep_tick(pg_app, ticks, errors, holds["sweep"]),
        "confirm": start_thread(
            "confirm",
            pg_app,
            _click_complete(order.order_number, payment_id, order.total_amount, "958401"),
            answers,
            errors,
            finally_set=holds["confirm"],
        ),
    }
    second = "confirm" if first == "sweep" else "sweep"
    threads[first].start()
    try:
        assert holds[first].wait(timeout=LOCK_WAIT_BOUND_S), f"the {first} never reached its hold point"
        assert reached[first].is_set(), f"the {first} ended without reaching its hold point: the two never overlapped"
        assert errors == [], errors
        threads[second].start()
        threads[second].join(timeout=LOCK_WAIT_BOUND_S)
        assert not threads[second].is_alive(), f"the {second} waited for the {first}"
        assert threads[first].is_alive(), f"the {first} did not stay held while the {second} ran"
        assert errors == [], errors
    finally:
        release_the_first.set()
        finish(*(thread for thread in threads.values() if thread.ident))
        event.remove(pg_db.engine, "after_cursor_execute", held_after_the_candidate_read)

    assert errors == [], errors
    complete_status, complete_body = answers["confirm"]
    assert (complete_status, complete_body["error"]) == (200, 0), complete_body
    assert ticks == [{"released": 0, "failed": 0, "awaiting": 0, "zone_held": 0}]
    pg_db.session.expire_all()
    order = pg_db.session.get(Order, order_id)
    delivery = pg_db.session.get(Delivery, delivery_id)
    assert (order.status, order.is_paid) == (OrderStatus.CONFIRMED, True)
    assert pg_db.session.get(Payment, payment_id).status == PaymentStatus.COMPLETED
    assert (delivery.status, delivery.delivery_person_id) == (DeliveryStatus.SCHEDULED, None)
    assert delivery.estimated_delivery_time is not None
    assert _history_after_the_hold(delivery_id) == [(DeliveryStatus.RESCHEDULED, DeliveryStatus.SCHEDULED, *RELEASED)]
    assert release_due_scheduled_orders.run() == {"released": 0, "failed": 0, "awaiting": 0, "zone_held": 0}
