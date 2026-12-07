"""REAL POSTGRES: a Deliveries-page Returned and the same driver's Delivered of another stop queue on his
DeliveryPerson row (spec docs/superpowers/specs/2026-12-04-owner-decisions-batch-design.md §4.9, O9).

`AdminDeliveryService._apply_status_update` took the stop off the driver's route (his route row) and only then synced
his counters (his DeliveryPerson row), while a Delivered writes his DeliveryPerson row first and his route row last:
route -> DP against DP -> route, a deadlock (40P01). The Returned now syncs his counters, under his row locked FOR NO
KEY UPDATE (`StaffService.lock_driver_counter_rows`), before it touches his route, as an order cancel does: both take
his DP row first and queue on it (THE lock order: the block above `CashCollectionService.lock_order_rows`).

The interleaving is forced (`double_tap`): the first request is held right after a named step, the second must be seen
waiting on a lock the first holds, on `delivery_persons`, and the database's deadlock counter must not move
(`no_new_deadlocks`). Each request runs the route the app calls, on its own thread, app context, session and
connection. Celery publishing is faked (`enqueued`).
"""

from datetime import UTC, datetime

import pytest

from business_app.models.delivery import Delivery, DeliveryRoute
from business_app.models.order import Order
from business_app.models.payment import Payment
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.route_optimization_service import RouteOptimizationService
from business_app.services.staff_service import StaffService
from shared.enums import DeliveryStatus, OrderStatus, PaymentStatus, UserRole, UserType
from tests.integration.driver_counter_builders import (
    admin_returns,
    cash_delivered,
    cash_stop,
    counters_of,
    set_counters,
    use_suite_redis,
)
from tests.integration.eta_plan_builders import store_route
from tests.integration.pg_race_harness import double_tap, make_user, tables_waited_on
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import nineteen, trip, trip_category, trip_customer, trip_driver

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]


def _world(pg_db):
    """Dilshod's open trip with two stops he has arrived at: A (Aziza's 2-bottle cash order) and B (Bobur's 3-bottle
    cash order, 45 000), both on his route today, A then B. His counters read 2 active, 5 delivered."""
    use_suite_redis()
    admin = make_user(pg_db, "+998901276009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver = trip_driver(pg_db, "Dilshod", telegram_id="7276001")
    session = trip(pg_db, driver, bottles=10)
    water = nineteen(pg_db, trip_category(pg_db))
    a = cash_stop(pg_db, water, trip_customer(pg_db), driver, bottles=2, status=DeliveryStatus.ARRIVED, session=session)
    b = cash_stop(pg_db, water, trip_customer(pg_db), driver, bottles=3, status=DeliveryStatus.ARRIVED, session=session)
    route_id = store_route(pg_db, driver, [a.id, b.id], datetime.now(UTC)).id
    set_counters(pg_db, driver.id, current_active_deliveries=2, total_deliveries=5, successful_deliveries=5)
    taps = {
        "returned": admin_returns(admin, a.id, "Customer moved away"),
        "delivered": cash_delivered(driver, b.id, 45000),
    }
    ids = dict(driver=driver.id, a=a.id, a_order=a.order_id, b=b.id, b_order=b.order_id, route=route_id)
    return taps, ids


def _both_applied(pg_db, answers, ids):
    returned, delivered = answers["returned"], answers["delivered"]
    assert (returned[0], delivered[0]) == (200, 200), answers
    pg_db.session.expire_all()
    assert pg_db.session.get(Delivery, ids["a"]).status == DeliveryStatus.RETURNED
    assert pg_db.session.get(Order, ids["a_order"]).status == OrderStatus.RETURNED
    assert pg_db.session.get(Delivery, ids["b"]).status == DeliveryStatus.DELIVERED
    assert pg_db.session.get(Order, ids["b_order"]).status == OrderStatus.DELIVERED
    assert Payment.query.filter_by(order_id=ids["b_order"]).one().status == PaymentStatus.COMPLETED
    assert pg_db.session.get(DeliveryRoute, ids["route"]).optimized_order == []
    assert counters_of(pg_db, ids["driver"]) == (0, 6, 6)


def test_a_returned_waits_for_a_delivered_on_the_drivers_row(
    pg_app, pg_db, monkeypatch, enqueued  # noqa: F811 -- `enqueued` is the fixture
):
    """Dilshod taps Delivered on B with Bobur's 45 000 while the office returns A ("Customer moved away"). The
    Delivered is held after it wrote his counters, as it takes its settlement batch. The Returned took A off his route
    and then waited for his row; the Delivered then waited for his route row: 40P01. The Returned now waits for his
    row before it touches the route, and both finish."""
    taps, ids = _world(pg_db)
    waited = []

    delivered, returned = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=CashCollectionService,
        held_method="lock_order_settlement_candidates",
        first_tap=taps["delivered"],
        second_tap=taps["returned"],
        on_waiter_seen=lambda db: waited.append(tables_waited_on(db)),
    )

    _both_applied(pg_db, {"returned": returned, "delivered": delivered}, ids)
    assert waited == [["delivery_persons"]]


@pytest.mark.parametrize(
    "held",
    [
        # After it took A off his route (the DP row is held by then, once fixed).
        dict(owner=RouteOptimizationService, held_method="drop_from_route"),
        # After its counter sync counted, the point it used to reach with his route row written and his DP row not.
        dict(owner=StaffService, held_method="get_active_delivery_counts"),
    ],
    ids=["after_drop_from_route", "after_the_count"],
)
def test_a_delivered_waits_for_a_returned_on_the_drivers_row(
    pg_app, pg_db, monkeypatch, enqueued, held  # noqa: F811 -- `enqueued` is the fixture
):
    """The other order: the office's Returned of A is held first. It now holds Dilshod's DP row from its counter sync,
    which comes before it touches his route, so his Delivered of B waits on that row and finishes after it."""
    taps, ids = _world(pg_db)
    waited = []

    returned, delivered = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        first_tap=taps["returned"],
        second_tap=taps["delivered"],
        on_waiter_seen=lambda db: waited.append(tables_waited_on(db)),
        **held,
    )

    _both_applied(pg_db, {"returned": returned, "delivered": delivered}, ids)
    assert waited == [["delivery_persons"]]
