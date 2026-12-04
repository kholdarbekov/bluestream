"""REAL POSTGRES: a settlement entry that writes a Delivery takes that Delivery before its Orders (lock audit L4; spec
docs/superpowers/specs/2026-12-03-lock-hardening-design.md §2.4).

A cash collection naming a stop (`POST /api/v1/staff/cash-collections` with a `delivery_id`), a correction of a
collection (`CashCollectionService.adjust_event_amount`) and the Orders page's collected-cash edit
(`POST /api/v1/admin/orders/<id>/collected-cash`) end by writing the stop's Delivery row (its `cash_collected`,
`_refresh_legacy_cash_projections`). Each took its Order rows at its entry and the Delivery only there, at the end;
the driver's Delivered on that stop takes the Delivery first and then the same Order rows
(`OrderService.lock_for_delivered`): 40P01. Each now takes the Delivery at its entry, before its Orders
(`CashCollectionService.lock_settlement_entry`). A collection naming no stop takes no Delivery: it still queues on the
Orders a Delivered of the same customer holds.

The interleaving is forced the way test_bottle_transfer_races_pg_e2e.py forces its own (`_double_tap`): the first
request is held right after a named step, the second must be seen waiting on a lock the first holds (and here, on
which table), and the database's deadlock counter must not move (`no_new_deadlocks`). Each request runs the route the
app calls, on its own thread, app context, session and connection. Celery publishing is faked (`enqueued`).
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from business_app.models.delivery import Delivery
from business_app.models.payment import CashCollectionAllocation, CashCollectionEvent, Payment
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.order_service import OrderService
from shared.enums import (
    CashCollectionSource,
    DeliveryStatus,
    DriverCashSessionStatus,
    PaymentMethod,
    PaymentStatus,
    UserRole,
    UserType,
)
from tests.integration import test_bottle_transfer_races_pg_e2e as transfer_races
from tests.integration.test_bottle_lock_order_pg_e2e import (
    CASH_COLLECTIONS,
    _alone,
    _cash_delivered,
    _collects_a_debt,
    _customer,
    _drivers_trip,
    _open_cod_debt,
    _stop,
    _water,
)
from tests.integration.test_bottle_transfer_races_pg_e2e import _admin_bearer, _bearer, _double_tap
from tests.integration.test_customer_cancel_races_pg import _user
from tests.integration.test_order_death_lock_order_pg_e2e import _error_code, _in_order, _paid_once
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

COLLECTED_CASH = "/api/v1/admin/orders/{}/collected-cash"
ADJUST_EVENT = "/api/v1/admin/staff/cash-reconciliation/events/{}/adjust"
SUBMIT_SESSION = "/api/v1/staff/reconciliation/session/submit"


# --------------------------------------------------------------------------- #
# The world and the apps' calls (ids only cross into the request threads)
# --------------------------------------------------------------------------- #


def _cash_stop_at_the_door(pg_db, water, customer, driver, trip, *, bottles):
    """Dilshod at `customer`'s door with her cash order (`bottles` bottles, delivery ARRIVED), its COD payment
    PENDING as checkout leaves it. Returns `(delivery id, order id, payment id, total)`."""
    stop = _stop(
        pg_db,
        water,
        customer,
        bottles=bottles,
        status=DeliveryStatus.ARRIVED,
        driver=driver,
        trip=trip,
        payment_method=PaymentMethod.CASH,
    )
    total = stop.order.total_amount
    payment = Payment(
        order_id=stop.order_id,
        user_id=customer.id,
        payment_method=PaymentMethod.CASH,
        amount=total,
        amount_collected=Decimal("0.00"),
        outstanding_amount=total,
        currency="UZS",
        status=PaymentStatus.PENDING,
        payment_id=f"PAY-L4-{stop.order_id}",
    )
    pg_db.session.add(payment)
    pg_db.session.commit()
    return stop.id, stop.order_id, payment.id, total


def _collects_at_the_stop(driver, customer_id, delivery_id, amount):
    """A driver's collection of a customer's old debt at the stop he is at: the route's `next_delivery` shape (the
    source it defaults to when a `delivery_id` is sent). Notes are required for it, and no `order_id`: only a delivered
    order may be targeted, and the stop's order is not delivered yet."""
    body = {
        "customer_id": customer_id,
        "amount": amount,
        "delivery_id": delivery_id,
        "source": "next_delivery",
        "notes": "Paid the old debt at the door",
    }
    headers = _bearer(driver)
    return lambda client: client.post(CASH_COLLECTIONS, json=body, headers=headers)


def _edits_collected_cash(admin, order_id, new_amount, reason):
    """What Orders.js sends for Apply on the order's Edit collected cash dialog."""
    body = {"new_amount": new_amount, "reason": reason}
    headers = _admin_bearer(admin)
    return lambda client: client.post(COLLECTED_CASH.format(order_id), json=body, headers=headers)


def _tables_waited_on(pg_db):
    """The tables whose rows the connections now waiting on a lock are queued for: a row-lock waiter holds (or queues
    for) the row's tuple lock while it waits for the holder's transaction."""
    with pg_db.engine.connect() as connection:
        return sorted(
            relname
            for (relname,) in connection.execute(
                text(
                    "SELECT DISTINCT c.relname FROM pg_locks t JOIN pg_class c ON c.oid = t.relation "
                    "WHERE t.locktype = 'tuple' "
                    "AND t.database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
                    "AND t.pid IN (SELECT pid FROM pg_locks WHERE NOT granted)"
                )
            )
        )


def _record_what_the_second_waits_on(monkeypatch, pg_db):
    """`_double_tap`'s lock-waiter poll, also recording the tables the second request is seen waiting on. Returns the
    list each sighting is appended to."""
    seen = []
    original = transfer_races._await_a_lock_waiter

    def await_and_name(db, *args, **kwargs):
        waiting = original(db, *args, **kwargs)
        if waiting:
            seen.append(_tables_waited_on(db))
        return waiting

    monkeypatch.setattr(transfer_races, "_await_a_lock_waiter", await_and_name)
    return seen


def _live_allocations(names):
    """`(event name, payment id, amount, mode)` of every live allocation, in booking order; `names` maps event ids."""
    return [
        (names[a.cash_collection_event_id], a.payment_id, a.allocated_amount, a.allocation_mode)
        for a in CashCollectionAllocation.query.filter_by(reversed_at=None).order_by(CashCollectionAllocation.id)
    ]


def _live_cash_at(delivery_id):
    """What the live collections at the stop add up to: what its `cash_collected` must say."""
    return sum(
        (Decimal(str(e.amount)) for e in CashCollectionEvent.query.filter_by(delivery_id=delivery_id, voided_at=None)),
        Decimal("0.00"),
    )


# --------------------------------------------------------------------------- #
# A debt collected at a stop while the driver taps Delivered on that stop
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["collection", "delivered"])
def test_a_next_delivery_collection_and_the_delivered_of_that_stop_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza owes Dilshod a delivered cash order Y (2 bottles, 30 000). He is at her door with her cash order Z
    (3 bottles, 45 000). He records her 30 000 for Y against the stop he is at (a `next_delivery` collection naming
    Z's delivery) while the same stop's Delivered goes in with the 45 000 for Z.

    The collection held Y's Order row and wrote Z's Delivery (its `cash_collected`) last; the Delivered holds Z's
    Delivery and then wants Y's and Z's Order rows: 40P01. The collection now takes Z's Delivery first, so whichever
    comes second waits on that Delivery, and both finish with every sum booked once: Y and Z each paid in full exactly
    once, and Z's delivery says the 75 000 both left at it.
    * collection first: its 30 000 pays Y; the Delivered's 45 000 pays Z;
    * delivered first: the 45 000 pays Y (oldest first) and 15 000 of Z; the collection's 30 000 pays the rest of Z."""
    driver, trip = _drivers_trip(pg_db, "+998901281001", delivered=2)
    driver_id = driver.id
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901281002")
    customer_id = customer.id
    y_order_id, _y_line, y_payment_id = _open_cod_debt(
        pg_db, driver, trip, water, customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=3)
    )
    z_delivery_id, z_order_id, z_payment_id, z_total = _cash_stop_at_the_door(
        pg_db, water, customer, driver, trip, bottles=3
    )
    y_total = pg_db.session.get(Payment, y_payment_id).amount
    assert (y_total, z_total) == (Decimal("30000.00"), Decimal("45000.00"))
    assert y_order_id < z_order_id
    taps = {
        "collection": _collects_at_the_stop(driver, customer_id, z_delivery_id, int(y_total)),
        "delivered": _cash_delivered(driver, z_delivery_id, int(z_total)),
    }
    second = "delivered" if first == "collection" else "collection"
    held = {
        # The collection's entry: Z's Delivery, then the Order rows of its batch (Y's).
        "collection": dict(owner=CashCollectionService, held_method="lock_order_rows"),
        # The Delivered's entry: Z's Delivery, then Y's and Z's Order rows, then the product rows.
        "delivered": dict(owner=OrderService, held_method="lock_for_delivered"),
    }[first]
    waited_on = _record_what_the_second_waits_on(monkeypatch, pg_db)

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("collection", "delivered"),
    )

    (collection_status, collection_body), (delivered_status, delivered_body) = (
        answers["collection"],
        answers["delivered"],
    )
    assert collection_status == 201, collection_body
    assert delivered_status == 200, delivered_body
    # Whichever came second queued on Z's Delivery, the first row both take.
    assert waited_on == [["deliveries"]]
    pg_db.session.expire_all()
    [collection] = CashCollectionEvent.query.filter_by(source=CashCollectionSource.NEXT_DELIVERY).all()
    [door_cash] = CashCollectionEvent.query.filter_by(source=CashCollectionSource.DELIVERY_COMPLETION).all()
    assert (collection.delivery_id, collection.amount, collection.collector_user_id) == (
        z_delivery_id,
        y_total,
        driver_id,
    )
    assert (door_cash.delivery_id, door_cash.amount, door_cash.order_id) == (z_delivery_id, z_total, z_order_id)
    _paid_once(pg_db.session.get(Payment, y_payment_id))
    _paid_once(pg_db.session.get(Payment, z_payment_id))
    paid = _live_allocations({collection.id: "collection", door_cash.id: "delivered"})
    if first == "collection":
        assert paid == [
            ("collection", y_payment_id, Decimal("30000.00"), "auto"),
            ("delivered", z_payment_id, Decimal("45000.00"), "auto"),
        ]
    else:
        assert paid == [
            ("delivered", y_payment_id, Decimal("30000.00"), "auto"),
            ("delivered", z_payment_id, Decimal("15000.00"), "auto"),
            ("collection", z_payment_id, Decimal("30000.00"), "auto"),
        ]
    z_delivery = pg_db.session.get(Delivery, z_delivery_id)
    assert z_delivery.status == DeliveryStatus.DELIVERED
    assert z_delivery.cash_collected == _live_cash_at(z_delivery_id) == y_total + z_total


# --------------------------------------------------------------------------- #
# The office corrects a stop's collected cash while the driver's Delivered on it is replayed
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["cash_edit", "replayed_tap"])
def test_a_collected_cash_edit_and_a_replayed_delivered_tap_on_that_stop_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza owes Dilshod a delivered cash order Y (2 bottles, 30 000). He delivered her cash order O (2 bottles,
    30 000) and typed 40 000 at the door: it paid Y (oldest first) and 10 000 of O. She had handed him 30 000, so the
    office corrects O's collected cash to 30 000 ("Typo at the door") while the bot replays his Delivered tap on O's
    stop (a retry after a lost answer).

    The edit held O's and Y's Order rows and wrote O's Delivery (its `cash_collected`) last; the replayed tap holds
    O's Delivery and then wants O's and Y's Order rows (`lock_for_delivered`) before it is refused: 40P01. The edit now
    takes O's Delivery first, so whichever comes second waits on that Delivery. In both orders the edit applies (O's
    one collection is 30 000 and pays Y again, O is open for its full 30 000), the replay is refused as a status move
    the stop has already made, and the delivery says 30 000."""
    admin = _user(pg_db, "+998901282009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901282001", delivered=2)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901282002")
    y_order_id, _y_line, y_payment_id = _open_cod_debt(
        pg_db, driver, trip, water, customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=3)
    )
    o_delivery_id, o_order_id, o_payment_id, o_total = _cash_stop_at_the_door(
        pg_db, water, customer, driver, trip, bottles=2
    )
    assert y_order_id < o_order_id
    pg_db.session.rollback()
    # Setup through the real route: the Delivered the bot later replays.
    delivered_status, delivered_body = _alone(pg_app, _cash_delivered(driver, o_delivery_id, 40000))
    assert delivered_status == 200, delivered_body
    [original] = CashCollectionEvent.query.filter_by(delivery_id=o_delivery_id, voided_at=None).all()
    assert (original.order_id, original.amount) == (o_order_id, Decimal("40000.00"))
    pg_db.session.rollback()
    taps = {
        "cash_edit": _edits_collected_cash(admin, o_order_id, 30000, "Typo at the door"),
        "replayed_tap": _cash_delivered(driver, o_delivery_id, 40000),
    }
    second = "replayed_tap" if first == "cash_edit" else "cash_edit"
    held = {
        # The edit's entry: O's Delivery, then O's and Y's Order rows.
        "cash_edit": dict(owner=CashCollectionService, held_method="lock_order_rows"),
        # The replayed tap's entry: O's Delivery, then O's (and its batch's) Order rows, then the product rows.
        "replayed_tap": dict(owner=OrderService, held_method="lock_for_delivered"),
    }[first]
    waited_on = _record_what_the_second_waits_on(monkeypatch, pg_db)

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("cash_edit", "replayed_tap"),
    )

    (edit_status, edit_body), (replay_status, replay_body) = answers["cash_edit"], answers["replayed_tap"]
    assert edit_status == 200, edit_body
    assert (replay_status, _error_code(replay_body)) == (400, "STAFF_INVALID_STATUS_TRANSITION"), replay_body
    assert waited_on == [["deliveries"]]
    pg_db.session.expire_all()
    [replacement] = CashCollectionEvent.query.filter_by(delivery_id=o_delivery_id, voided_at=None).all()
    assert replacement.id == edit_body["data"]["replacement_event_id"]
    assert (replacement.order_id, replacement.amount) == (o_order_id, Decimal("30000.00"))
    assert pg_db.session.get(CashCollectionEvent, original.id).voided_at is not None
    _paid_once(pg_db.session.get(Payment, y_payment_id))
    o_payment = pg_db.session.get(Payment, o_payment_id)
    assert (o_payment.status, o_payment.amount_collected, o_payment.outstanding_amount) == (
        PaymentStatus.PENDING,
        Decimal("0.00"),
        o_total,
    )
    assert _live_allocations({replacement.id: "replacement"}) == [
        ("replacement", y_payment_id, Decimal("30000.00"), "auto")
    ]
    o_delivery = pg_db.session.get(Delivery, o_delivery_id)
    assert o_delivery.status == DeliveryStatus.DELIVERED
    assert o_delivery.cash_collected == _live_cash_at(o_delivery_id) == Decimal("30000.00")


# --------------------------------------------------------------------------- #
# The office corrects a collection made at a stop while the driver taps Delivered on that stop
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["adjust", "delivered"])
def test_a_reconciliation_adjust_of_a_collection_at_a_stop_and_that_stops_delivered_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza owes Dilshod a delivered cash order Y (2 bottles, 30 000). At her door with her cash order Z (3 bottles,
    45 000) he recorded 20 000 of her debt against the stop (a `next_delivery` collection E naming Z's delivery) and
    handed his cash in, which closed that trip's cash session (submitted). The office finds he counted one note twice
    and corrects E to 10 000 on the reconciliation page while his Delivered of Z goes in with the 45 000.

    The adjustment held Y's Order row (E paid part of it) and wrote Z's Delivery (its `cash_collected`) last; the
    Delivered holds Z's Delivery and then wants Y's and Z's Order rows: 40P01. `adjust_event_amount` now takes E's
    Delivery first, so whichever comes second waits on that Delivery. In both orders E is voided and replaced by
    10 000, every sum is booked once and Z's delivery says the 55 000 left at it:
    * adjust first: the 10 000 pays Y; the Delivered's 45 000 pays the rest of Y (20 000) and 25 000 of Z;
    * delivered first: the 45 000 pays the rest of Y (10 000) and 35 000 of Z; the correction takes E's 20 000 off Y
      and its 10 000 pays Y again."""
    admin = _user(pg_db, "+998901284009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901284001", delivered=2)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901284002")
    customer_id = customer.id
    _y_order_id, _y_line, y_payment_id = _open_cod_debt(
        pg_db, driver, trip, water, customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=3)
    )
    z_delivery_id, z_order_id, z_payment_id, z_total = _cash_stop_at_the_door(
        pg_db, water, customer, driver, trip, bottles=3
    )
    pg_db.session.rollback()
    # Setup through the real routes: the collection at the stop, then the hand-in that submits its session.
    collected_status, collected_body = _alone(pg_app, _collects_at_the_stop(driver, customer_id, z_delivery_id, 20000))
    assert collected_status == 201, collected_body
    event_id = collected_body["data"]["cash_collection_event"]["id"]
    handed_in_status, handed_in_body = _alone(
        pg_app,
        lambda client: client.post(SUBMIT_SESSION, json={"declared_cash": 20000}, headers=_bearer(driver)),
    )
    assert handed_in_status == 200, handed_in_body
    original = pg_db.session.get(CashCollectionEvent, event_id)
    assert (original.delivery_id, original.amount) == (z_delivery_id, Decimal("20000.00"))
    assert original.driver_cash_session.status == DriverCashSessionStatus.SUBMITTED
    pg_db.session.rollback()
    adjust_headers = _admin_bearer(admin)
    taps = {
        # What the reconciliation page sends for Adjust on the event's row.
        "adjust": lambda client: client.post(
            ADJUST_EVENT.format(event_id),
            json={"new_amount": 10000, "reason": "Counted one note twice"},
            headers=adjust_headers,
        ),
        "delivered": _cash_delivered(driver, z_delivery_id, int(z_total)),
    }
    second = "delivered" if first == "adjust" else "adjust"
    held = {
        # The adjustment's entry: E's Delivery (Z's), then the Order rows its reversal and replay write (Y's).
        "adjust": dict(owner=CashCollectionService, held_method="lock_order_rows"),
        # The Delivered's entry: Z's Delivery, then Y's and Z's Order rows, then the product rows.
        "delivered": dict(owner=OrderService, held_method="lock_for_delivered"),
    }[first]
    waited_on = _record_what_the_second_waits_on(monkeypatch, pg_db)

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("adjust", "delivered"),
    )

    (adjust_status, adjust_body), (delivered_status, delivered_body) = answers["adjust"], answers["delivered"]
    assert adjust_status == 200, adjust_body
    assert delivered_status == 200, delivered_body
    assert waited_on == [["deliveries"]]
    pg_db.session.expire_all()
    replacement_id = adjust_body["data"]["cash_collection_event"]["id"]
    assert pg_db.session.get(CashCollectionEvent, event_id).voided_at is not None
    [replacement] = CashCollectionEvent.query.filter_by(
        source=CashCollectionSource.NEXT_DELIVERY, voided_at=None
    ).all()
    assert (replacement.id, replacement.delivery_id, replacement.amount) == (
        replacement_id,
        z_delivery_id,
        Decimal("10000.00"),
    )
    [door_cash] = CashCollectionEvent.query.filter_by(source=CashCollectionSource.DELIVERY_COMPLETION).all()
    assert (door_cash.delivery_id, door_cash.order_id, door_cash.amount) == (z_delivery_id, z_order_id, z_total)
    paid = _live_allocations({replacement.id: "replacement", door_cash.id: "delivered"})
    if first == "adjust":
        assert paid == [
            ("replacement", y_payment_id, Decimal("10000.00"), "auto"),
            ("delivered", y_payment_id, Decimal("20000.00"), "auto"),
            ("delivered", z_payment_id, Decimal("25000.00"), "auto"),
        ]
        # (collected, outstanding) of Y and of Z.
        figures = ((Decimal("30000.00"), Decimal("0.00")), (Decimal("25000.00"), Decimal("20000.00")))
    else:
        assert paid == [
            ("delivered", y_payment_id, Decimal("10000.00"), "auto"),
            ("delivered", z_payment_id, Decimal("35000.00"), "auto"),
            ("replacement", y_payment_id, Decimal("10000.00"), "auto"),
        ]
        figures = ((Decimal("20000.00"), Decimal("10000.00")), (Decimal("35000.00"), Decimal("10000.00")))
    y_payment, z_payment = pg_db.session.get(Payment, y_payment_id), pg_db.session.get(Payment, z_payment_id)
    assert (
        (y_payment.amount_collected, y_payment.outstanding_amount),
        (z_payment.amount_collected, z_payment.outstanding_amount),
    ) == figures
    z_delivery = pg_db.session.get(Delivery, z_delivery_id)
    assert z_delivery.status == DeliveryStatus.DELIVERED
    assert z_delivery.cash_collected == _live_cash_at(z_delivery_id) == Decimal("55000.00")


# --------------------------------------------------------------------------- #
# A debt collected away from any stop while the same customer's Delivered is in flight
# --------------------------------------------------------------------------- #


def test_a_collection_without_a_delivery_locks_no_delivery(
    pg_app, pg_db, monkeypatch, enqueued  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza owes Dilshod a delivered cash order Y (2 bottles, 30 000), and he is at her door with her cash order Z
    (3 bottles, 45 000), tapping Delivered with the 45 000. At the same moment the 30 000 she gave him for Y at the
    market goes in through the staff bot's debt flow, naming no stop (a standalone meeting).

    The collection takes no Delivery: it queues on the Order rows the Delivered holds (Y's), then pays what the
    Delivered left. No deadlock; the 45 000 pays Y and 15 000 of Z, the 30 000 pays the rest of Z; Y and Z are each paid
    in full exactly once; the collection names no stop, and Z's delivery says only the Delivered's 45 000."""
    driver, trip = _drivers_trip(pg_db, "+998901283001", delivered=2)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901283002")
    customer_id = customer.id
    _y_order_id, _y_line, y_payment_id = _open_cod_debt(
        pg_db, driver, trip, water, customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=3)
    )
    z_delivery_id, z_order_id, z_payment_id, z_total = _cash_stop_at_the_door(
        pg_db, water, customer, driver, trip, bottles=3
    )
    pg_db.session.rollback()
    waited_on = _record_what_the_second_waits_on(monkeypatch, pg_db)

    (delivered_status, delivered_body), (collection_status, collection_body) = _double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=OrderService,
        held_method="lock_for_delivered",
        first_tap=_cash_delivered(driver, z_delivery_id, int(z_total)),
        second_tap=_collects_a_debt(driver, customer_id, 30000),
    )

    assert delivered_status == 200, delivered_body
    assert collection_status == 201, collection_body
    # The collection queued on the Order rows the Delivered holds, never on a Delivery.
    assert waited_on == [["orders"]]
    pg_db.session.expire_all()
    [collection] = CashCollectionEvent.query.filter_by(source=CashCollectionSource.STANDALONE_MEETING).all()
    [door_cash] = CashCollectionEvent.query.filter_by(source=CashCollectionSource.DELIVERY_COMPLETION).all()
    assert (collection.delivery_id, collection.order_id, collection.amount) == (None, None, Decimal("30000.00"))
    assert (door_cash.delivery_id, door_cash.order_id, door_cash.amount) == (z_delivery_id, z_order_id, z_total)
    _paid_once(pg_db.session.get(Payment, y_payment_id))
    _paid_once(pg_db.session.get(Payment, z_payment_id))
    assert _live_allocations({collection.id: "collection", door_cash.id: "delivered"}) == [
        ("delivered", y_payment_id, Decimal("30000.00"), "auto"),
        ("delivered", z_payment_id, Decimal("15000.00"), "auto"),
        ("collection", z_payment_id, Decimal("30000.00"), "auto"),
    ]
    assert pg_db.session.get(Delivery, z_delivery_id).cash_collected == _live_cash_at(z_delivery_id) == z_total
