"""REAL POSTGRES: the order edits hold their Order row FOR NO KEY UPDATE and never upgrade it (O10; spec
docs/superpowers/specs/2026-12-04-owner-decisions-batch-design.md §4.10).

The Orders page's item edit (`POST /api/v1/admin/orders/<id>/edit`, `OrderEditService.apply_edit`) and its
collected-cash edit (`POST /api/v1/admin/orders/<id>/collected-cash`, `OrderCashEditService.apply_edit`) take their
Order row FOR NO KEY UPDATE at the entry (`CashCollectionService.lock_order_rows`) and then re-read it under its own
lock. That re-read asked FOR UPDATE: an upgrade of a row they hold, which conflicts with FOR KEY SHARE, the lock any
insert of a row naming the order takes for its foreign-key check (a Payment, an order line, an edit history row). Both
re-reads now ask FOR NO KEY UPDATE, the strength they already hold, so neither waits for a KEY SHARE holder and no KEY
SHARE waits for them.

Each route, two interleavings:
* a raw connection holds `FOR KEY SHARE` on the order and stays open: the route answers 200 without queueing on
  `orders`;
* the route is held right after its re-read (on the first call after it: `OrderEditService._build_plan`,
  `OrderCashEditService.preview`): a raw `FOR KEY SHARE` on the order returns at once.

The second interleaving cannot use `double_tap`, which proves the second side waits: here it must not. Its hold is
built the way `double_tap` builds its own, around `start_thread`. Each request runs the route the app calls, on its
own thread, app context, session and connection. Celery publishing is faked (`enqueued`).

Run alone: bash scripts/precommit-backend-tests.sh tests/integration/test_order_edit_key_share_pg_e2e.py -x
"""

import threading
import time
from decimal import Decimal

import psycopg2
import pytest

from business_app.models.order import Order, OrderEditHistory, OrderItem
from business_app.models.payment import CashCollectionEvent, Payment
from business_app.services.order_cash_edit_service import OrderCashEditService
from business_app.services.order_edit_service import OrderEditService
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod, PaymentStatus, UserRole, UserType
from tests.integration.pg_race_harness import (
    LOCK_WAIT_BOUND_S,
    finish,
    lock_waiters,
    make_user,
    start_thread,
)
from tests.integration.test_bottle_lock_order_pg_e2e import (
    _admin_edits,
    _alone,
    _cash_delivered,
    _customer,
    _drivers_trip,
    _stop,
    _water,
)
from tests.integration.test_collection_delivery_lock_order_pg_e2e import _cash_stop_at_the_door, _edits_collected_cash
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

# THE bound on a lock wait: a route blocked behind the KEY SHARE holder never answers while it holds, so any route
# that answers within it did not wait.
ROUTE_BOUND_S = LOCK_WAIT_BOUND_S
KEY_SHARE_BOUND_S = 2.0
KEY_SHARE = "SELECT id FROM orders WHERE id = %s FOR KEY SHARE"
NO_KEY_UPDATE_NOWAIT = "SELECT id FROM orders WHERE id = %s FOR NO KEY UPDATE NOWAIT"


# --------------------------------------------------------------------------- #
# The world: one order per route
# --------------------------------------------------------------------------- #


def _pending_order(pg_db, admin_phone, customer_phone):
    """Aziza's pending cash order (2 bottles of 19 L at 15 000) and the office's edit of it to 3 bottles. Returns
    `(order id, the edit's tap)`."""
    admin = make_user(pg_db, admin_phone, role=UserRole.ADMIN, user_type=UserType.STAFF)
    water = _water(pg_db)
    customer = _customer(pg_db, customer_phone)
    stop = _stop(pg_db, water, customer, bottles=2, status=DeliveryStatus.PENDING, payment_method=PaymentMethod.CASH)
    order = stop.order
    order.status = OrderStatus.PENDING
    pg_db.session.commit()
    order_id, line_id, water_id = order.id, order.order_items[0].id, water.id
    pg_db.session.rollback()
    return order_id, _admin_edits(admin, order_id, [(line_id, water_id, 3)], "Customer wants one more")


def _assert_edited_to_three_bottles(pg_db, order_id, body):
    """The edit applied once: the line is 3 bottles, the order 45 000, one history row with the route's reason."""
    pg_db.session.expire_all()
    order = pg_db.session.get(Order, order_id)
    assert order.status == OrderStatus.PENDING
    assert [(line.quantity, line.total_price) for line in OrderItem.query.filter_by(order_id=order_id)] == [
        (3, Decimal("45000.00"))
    ]
    assert (order.subtotal, order.total_amount) == (Decimal("45000.00"), Decimal("45000.00"))
    [history] = OrderEditHistory.query.filter_by(order_id=order_id).all()
    assert (history.id, history.reason) == (body["data"]["history_id"], "Customer wants one more")


def _delivered_cash_order(pg_app, pg_db, admin_phone, driver_phone, customer_phone):
    """Dilshod delivered Aziza's cash order (2 bottles, 30 000) and typed 30 000 at the door, through the bot's real
    Delivered; the office corrects it to 20 000 ("Typo at the door"). Returns `(order id, payment id, the original
    collection's id, the edit's tap)`."""
    admin = make_user(pg_db, admin_phone, role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, driver_phone, delivered=0)
    water = _water(pg_db)
    customer = _customer(pg_db, customer_phone)
    delivery_id, order_id, payment_id, total = _cash_stop_at_the_door(pg_db, water, customer, driver, trip, bottles=2)
    assert total == Decimal("30000.00")
    pg_db.session.rollback()
    delivered_status, delivered_body = _alone(pg_app, _cash_delivered(driver, delivery_id, 30000))
    assert delivered_status == 200, delivered_body
    [original] = CashCollectionEvent.query.filter_by(order_id=order_id, voided_at=None).all()
    assert original.amount == Decimal("30000.00")
    original_id = original.id
    pg_db.session.rollback()
    return order_id, payment_id, original_id, _edits_collected_cash(admin, order_id, 20000, "Typo at the door")


def _assert_corrected_to_twenty_thousand(pg_db, order_id, payment_id, original_id, body):
    """The correction applied once: the original collection is voided, one live 20 000 replaces it, and the order owes
    the other 10 000."""
    pg_db.session.expire_all()
    [replacement] = CashCollectionEvent.query.filter_by(order_id=order_id, voided_at=None).all()
    assert (replacement.id, replacement.amount) == (body["data"]["replacement_event_id"], Decimal("20000.00"))
    assert pg_db.session.get(CashCollectionEvent, original_id).voided_at is not None
    payment = pg_db.session.get(Payment, payment_id)
    assert (payment.status, payment.amount_collected, payment.outstanding_amount) == (
        PaymentStatus.PARTIALLY_PAID,
        Decimal("20000.00"),
        Decimal("10000.00"),
    )
    assert pg_db.session.get(Order, order_id).status == OrderStatus.DELIVERED


def _world(route, pg_app, pg_db, phones):
    """`(order id, the route's tap, its outcome check)` of `route`."""
    if route == "edit":
        order_id, tap = _pending_order(pg_db, phones[0], phones[2])
        return order_id, tap, lambda body: _assert_edited_to_three_bottles(pg_db, order_id, body)
    order_id, payment_id, original_id, tap = _delivered_cash_order(pg_app, pg_db, *phones)
    return order_id, tap, lambda body: _assert_corrected_to_twenty_thousand(
        pg_db, order_id, payment_id, original_id, body
    )


# The first call each route makes after its locked re-read of the order.
HELD_AFTER_THE_RE_READ = {
    "edit": (OrderEditService, "_build_plan"),
    "collected_cash": (OrderCashEditService, "preview"),
}


# --------------------------------------------------------------------------- #
# A KEY SHARE holder first
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "route, phones",
    [
        ("edit", ("+998901295009", "+998901295001", "+998901295002")),
        ("collected_cash", ("+998901295109", "+998901295101", "+998901295102")),
    ],
)
def test_the_route_does_not_wait_for_a_key_share_holder(
    pg_app, pg_db, enqueued, route, phones  # noqa: F811 -- `enqueued` is the fixture
):
    """A transaction that inserts a row naming the order (its foreign-key check: FOR KEY SHARE) is open when the office
    applies the edit. The edit never queues behind it: it answers 200 within the lock-wait bound, and no connection
    waits on a lock."""
    order_id, tap, assert_applied = _world(route, pg_app, pg_db, phones)

    holder = pg_db.engine.raw_connection()
    answers, errors = {}, []
    edit = start_thread("edit", pg_app, tap, answers, errors)
    try:
        with holder.cursor() as cursor:
            cursor.execute(KEY_SHARE, (order_id,))
            assert cursor.fetchall() == [(order_id,)]
        edit.start()
        edit.join(timeout=ROUTE_BOUND_S)
        # `lock_waiters`, not `tables_waited_on`: an upgrade of a row its transaction already holds waits on the
        # holder's transaction id without taking the row's tuple lock, so it names no table. It counts every waiter of
        # this test's own database (`pg_app`), where nothing else runs.
        waiting = lock_waiters(pg_db)
        answered_in_time = not edit.is_alive()
    finally:
        holder.rollback()
        holder.close()
        if edit.ident:
            finish(edit)

    assert (answered_in_time, waiting) == (True, 0)
    assert errors == [], errors
    status, body = answers["edit"]
    assert status == 200, body
    assert_applied(body)


# --------------------------------------------------------------------------- #
# The route first
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "route, phones",
    [
        ("edit", ("+998901296009", "+998901296001", "+998901296002")),
        ("collected_cash", ("+998901296109", "+998901296101", "+998901296102")),
    ],
)
def test_a_key_share_never_waits_for_the_route(
    pg_app, pg_db, monkeypatch, enqueued, route, phones  # noqa: F811 -- `enqueued` is the fixture
):
    """The office's edit holds the order, right after its re-read under its own lock, when a transaction inserting a
    row that names the order takes its foreign-key check (FOR KEY SHARE). That check returns at once (within 2 s),
    while another writer of the order (FOR NO KEY UPDATE) is still refused: the edit holds the row there, so edits and
    every other writer still exclude each other. The edit is then released and answers 200, applied once."""
    order_id, tap, assert_applied = _world(route, pg_app, pg_db, phones)
    owner, held_method = HELD_AFTER_THE_RE_READ[route]
    route_holds, release_the_route = threading.Event(), threading.Event()
    original = getattr(owner, held_method)

    def held(*args, **kwargs):
        result = original(*args, **kwargs)
        if threading.current_thread().name == "edit" and not route_holds.is_set():
            route_holds.set()
            assert release_the_route.wait(timeout=3 * LOCK_WAIT_BOUND_S), "the test never released the route"
        return result

    monkeypatch.setattr(owner, held_method, held)
    answers, errors = {}, []
    edit = start_thread("edit", pg_app, tap, answers, errors, finally_set=route_holds)
    checker = pg_db.engine.raw_connection()
    edit.start()
    try:
        assert route_holds.wait(timeout=LOCK_WAIT_BOUND_S), "the route never reached its hold point"
        assert errors == [], errors
        with checker.cursor() as cursor:
            cursor.execute(f"SET lock_timeout = '{int(KEY_SHARE_BOUND_S * 1000)}ms'")
            started = time.monotonic()
            cursor.execute(KEY_SHARE, (order_id,))
            took = time.monotonic() - started
            assert cursor.fetchall() == [(order_id,)]
            # The positive control: the route does hold the order at this point.
            with pytest.raises(psycopg2.errors.LockNotAvailable):
                cursor.execute(NO_KEY_UPDATE_NOWAIT, (order_id,))
        assert took < KEY_SHARE_BOUND_S
        assert edit.is_alive(), "the route finished before the test released it"
    finally:
        checker.rollback()
        checker.close()
        release_the_route.set()
        finish(edit)

    assert errors == [], errors
    status, body = answers["edit"]
    assert status == 200, body
    assert_applied(body)
