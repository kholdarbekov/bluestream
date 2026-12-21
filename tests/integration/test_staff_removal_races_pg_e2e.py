"""REAL POSTGRES: the removal from staff, through its route, against every request that can touch what the person holds
(spec 2026-12-16 remove-from-staff §6.3, §6.4).

Each race runs both ways round:

* Removal first: the removal is held with every lock taken (`StaffHoldings.report` runs only under them). The other
  request must be seen waiting on one of its rows, then answers what it answers to a person who left.
* Removal second: the other request is held right after its own lock. The removal never waits for a row: it gives way
  with 409 STAFF_DEPARTURE_BUSY and changes nothing (`staff_departure_races.ahead_of_a_removal`). The request then
  finishes as if alone, and Remove pressed again answers what the person now holds.

Then the removal's own retry: freed at its first pause, it succeeds; a stop assigned while it took its locks is pooled
too; and of two admins removing each other, one is left.

Every test runs under `no_new_deadlocks`. Celery publishing (`enqueued`) is the only thing faked; the pause between
two attempts is 0 except where the retry is under test.

Run: bash scripts/precommit-backend-tests.sh -n0 tests/integration/test_staff_removal_races_pg_e2e.py
"""

import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from business_app import db
from business_app.models.bottle import DriverBottleSession, DriverBottleTransfer, DriverSessionMembership
from business_app.models.delivery import Delivery
from business_app.models.order import Order, OrderItem
from business_app.models.payment import CashCollectionEvent
from business_app.models.sales import Outlet
from business_app.models.sales_visits import Visit
from business_app.models.staff_departure import StaffDeparture
from business_app.models.user import User, UserAddress
from business_app.models.van_stock import StockTransfer
from business_app.services.address_pin_service import AddressPinService
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.delivery_assignment_service import DeliveryAssignmentService
from business_app.services.inventory_service import InventoryService
from business_app.services.order_address_change_service import OrderAddressChangeService
from business_app.services.order_edit_service import OrderEditService
from business_app.services.order_service import OrderService
from business_app.services.sales.agent_order_approval_service import AgentOrderApprovalService
from business_app.services.staff_departure import locks, service
from business_app.services.staff_service import StaffService
from business_app.services.tryout_service import TryoutService
from shared.enums import (
    DeliveryStatus,
    DriverBottleSessionStatus,
    DriverSessionMembershipStatus,
    OrderStatus,
    ProductCategoryKind,
    UserRole,
    UserStatus,
    UserType,
)
from tests.integration._van_stock_helpers import make_accessory, make_van, put_on_van, ride_along, trip_on_van
from tests.integration.address_guard_geometry import at
from tests.integration.driver_counter_builders import admin_assigns, cash_stop, use_suite_redis
from tests.integration.pg_race_harness import (
    LOCK_WAIT_BOUND_S,
    bearer,
    double_tap,
    finish,
    make_user,
    start_thread,
    tables_waited_on,
)
from tests.integration.staff_departure_builders import stop_of
from tests.integration.staff_departure_races import (
    ahead_of_a_removal,
    behind_a_removal,
    blocks_of,
    departures_of,
    make_kamol,
    office,
    ready_to_remove,
    removes,
)
from tests.integration.test_admin_order_address_change import address_fanout  # noqa: F401 -- a fixture
from tests.integration.test_admin_order_reschedule import audit_events  # noqa: F401 -- a fixture
from tests.integration.test_bottle_lock_order_pg_e2e import (
    _admin_edits,
    _approves,
    _customer,
    _delivered_on_the_trip,
    _drivers_trip,
    _open_cod_debt,
    _water,
)
from tests.integration.test_bottle_transfer_races_pg_e2e import OPEN_SESSION
from tests.integration.test_customer_cancel_races_pg import CANCEL_BODY, CANCEL_URL
from tests.integration.test_outlet_pin_lock_order_pg import ORDER_URL
from tests.integration.test_outlet_pin_lock_order_pg import _world as _a_shop_at_its_order_step
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.test_sales_agent_order_hold_pg import _payload
from tests.integration.test_staff_departure_cash_races_pg_e2e import DEBT, REFUSAL, _office_collects
from tests.integration.test_staff_departure_driver_races_pg_e2e import _sends_five_full
from tests.integration.test_staff_departure_login_race_pg_e2e import TELEGRAM, _kamol_signs_in
from tests.integration.test_staff_departure_tryout_races_pg_e2e import (
    ACCEPT,
    COMPLETED,
    HANDOFF,
    OPEN,
    THE_HANDOFF,
    THE_PICKUP,
    _a_tryout,
    _admin,
    _form,
    _tasks,
)
from tests.integration.test_van_stock_races_pg_e2e import _blocked, _on_van, _sends
from tests.integration.trip_unit_builders import nineteen, trip, trip_category, trip_customer, trip_driver
from tests.unit.test_outlet_dedupe import PIN

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

REMOVAL_FIRST = ["removal first", "other first"]
SHOPS_TO_NOBODY = {"outlets_to": None}


def _race(pg_app, pg_db, monkeypatch, first, *, admin, user_id, tap, held, **body):
    """The race of `tap` and the removal of `user_id`, `first` going first. Removal first: the request's `(status,
    body)` and the tables it waited on. Removal second (`held` is the request's `(owner, method)`): the request's
    `(status, body)` and the answer of Remove pressed again afterwards."""
    if first == "removal first":
        return behind_a_removal(pg_app, pg_db, monkeypatch, admin, user_id, tap, **body)
    owner, held_method = held
    answer = ahead_of_a_removal(
        pg_app, pg_db, monkeypatch, admin, user_id, tap, owner=owner, held_method=held_method, **body
    )
    pg_db.session.rollback()
    again = removes(admin, user_id, **body)(pg_app.test_client())
    pg_db.session.expire_all()
    return answer, (again.status_code, again.get_json())


def _settled(again):
    status, body = again
    assert status == 200, body
    return [item["code"] for item in body["data"]["departure"]["settled"]["items"]]


# --------------------------------------------------------------------------- #
# An edit of an order he delivered on a trip now closed
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_an_order_edit(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Dilshod delivered Aziza 2 bottles on a trip he has closed since. The office adds a 3rd while it removes him.
    Either way the edit is applied and reopens his trip for the bottle (behind the removal, the trip of somebody who
    left: the Former staff list shows it); ahead of the removal, Remove pressed again stops at that trip."""
    admin = office(pg_db)
    driver, closed = _drivers_trip(pg_db, "+998901259101", delivered=2)
    water = _water(pg_db)
    order_id, line_id = _delivered_on_the_trip(pg_db, driver, closed, water, "+998901259102")
    closed.status, closed.closed_at = DriverBottleSessionStatus.CLOSED, datetime.now(UTC) - timedelta(minutes=10)
    closed.closed_by_user_id, closed.bottles_returned_to_warehouse, closed.discrepancy = driver.id, 8, 0
    pg_db.session.commit()
    driver_id, trip_id = driver.id, closed.id
    edits = _admin_edits(admin, order_id, [(line_id, water.id, 3)], "Customer took one more")

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=admin,
        user_id=driver_id,
        tap=edits,
        held=(OrderEditService, "_build_plan"),
    )

    assert status == 200, body
    assert [line.quantity for line in OrderItem.query.filter_by(order_id=order_id)] == [3]
    assert pg_db.session.get(DriverBottleSession, trip_id).status == DriverBottleSessionStatus.OPEN
    if first == "removal first":
        assert then == ["delivery_persons"]
    else:
        assert blocks_of(then) == ["trip_open"]


# --------------------------------------------------------------------------- #
# The customer cancels the stop he holds
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_a_customer_cancel(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Aziza cancels the order Aziz is to bring her while the office removes him: either way it ends cancelled. Behind
    the removal it was pooled first, so no driver is left on it; ahead of it the stop is dead, so the removal pressed
    again has no stop to pool."""
    admin = office(pg_db)
    aziz = trip_driver(pg_db, "Aziz", telegram_id="930000601")
    customer = trip_customer(pg_db)
    stop = stop_of(pg_db, aziz, DeliveryStatus.ASSIGNED, customer=customer)
    aziz_id, delivery_id, order_id, headers = aziz.id, stop.id, stop.order_id, bearer(customer)

    def cancels(client):
        """What the customer bot and the web send for Cancel."""
        return client.post(CANCEL_URL.format(order_id=order_id), json=CANCEL_BODY, headers=headers)

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=admin,
        user_id=aziz_id,
        tap=cancels,
        held=(OrderService, "lock_for_dead_transition"),
    )

    assert status == 200, body
    assert pg_db.session.get(Order, order_id).status == OrderStatus.CANCELLED
    delivery = pg_db.session.get(Delivery, delivery_id)
    if first == "removal first":
        assert (delivery.status, delivery.delivery_person_id, then) == (DeliveryStatus.CANCELLED, None, ["deliveries"])
    else:
        assert (delivery.status, delivery.delivery_person_id) == (DeliveryStatus.CANCELLED, aziz_id)
        assert "stops_assigned" not in _settled(then)


# --------------------------------------------------------------------------- #
# His own trip open
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", REMOVAL_FIRST)
@pytest.mark.parametrize("profile", ["profile", "no_profile"])
def test_a_removal_and_a_trip_open(pg_app, pg_db, monkeypatch, enqueued, profile, first):  # noqa: F811
    """Kamol taps Load at the depot while the office removes him. Behind the removal he gets the staff door's answer;
    ahead of it, his trip is open and the removal pressed again stops at it."""
    admin = office(pg_db)
    kamol, his_table = make_kamol(pg_db, profile)
    kamol_id, headers = kamol.id, bearer(kamol)

    def opens(client):
        """What the staff bot sends for Kamol's Load."""
        return client.post(OPEN_SESSION, json={"bottles_loaded": 10}, headers=headers)

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=admin,
        user_id=kamol_id,
        tap=opens,
        held=(BottleTrackingService, "_lock_delivery_persons"),
    )

    his_trips = [(t.status, t.bottles_loaded) for t in DriverBottleSession.query.filter_by(driver_user_id=kamol_id)]
    if first == "removal first":
        assert (status, body.get("error_code")) == (403, "STAFF_NO_ROLE"), body
        assert (his_trips, then) == ([], [his_table])
    else:
        assert status == 201, body
        assert his_trips == [(DriverBottleSessionStatus.OPEN, 10)]
        assert blocks_of(then) == ["trip_open"]


# --------------------------------------------------------------------------- #
# The owner of a trip takes him on
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_a_join(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Olim approves Kamol's request to ride on his trip while the office removes Kamol. Behind the removal Olim reads
    that the request is no longer valid; ahead of it, Kamol rides, and the removal pressed again takes him off."""
    admin = office(pg_db)
    olim = trip_driver(pg_db, "Olim", telegram_id="930000611")
    kamol_id = trip_driver(pg_db, "Kamol", telegram_id="930000612").id
    trip_id = trip(pg_db, olim, bottles=40).id

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=admin,
        user_id=kamol_id,
        tap=_approves(olim, trip_id, kamol_id),
        held=(BottleTrackingService, "_assert_can_join"),
    )

    rides = [m.status for m in DriverSessionMembership.query.filter_by(session_id=trip_id, member_driver_id=kamol_id)]
    if first == "removal first":
        assert (status, body.get("error_code")) == (409, "BOTTLE_JOIN_REQUEST_STALE"), body
        assert (rides, then) == ([], ["delivery_persons"])
    else:
        assert status == 200, body
        assert "co_trip" in _settled(then)
        assert rides == [DriverSessionMembershipStatus.REVOKED]


# --------------------------------------------------------------------------- #
# Bottles and van stock sent to him
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_a_bottle_send(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Aziz hands Kamol 5 full bottles while the office removes Kamol. Behind the removal the send reads him gone;
    ahead of it the transfer is open, and the removal pressed again stops at it."""
    admin = office(pg_db)
    aziz = trip_driver(pg_db, "Aziz", telegram_id="930000621")
    kamol_id = trip_driver(pg_db, "Kamol", telegram_id="930000622").id
    trip(pg_db, aziz, bottles=7)

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=admin,
        user_id=kamol_id,
        tap=_sends_five_full(aziz, kamol_id),
        held=(BottleTrackingService, "_transfer_recipients_query"),
    )

    transfers = [(t.receiver_driver_id, t.declared_quantity) for t in DriverBottleTransfer.query]
    if first == "removal first":
        assert (status, body.get("error_code")) == (400, "BOTTLE_TRANSFER_RECEIVER_INVALID"), body
        assert (transfers, then) == ([], ["delivery_persons"])
    else:
        assert status == 201, body
        assert transfers == [(kamol_id, 5)]
        assert blocks_of(then) == ["bottle_transfer_open"]


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_a_van_stock_send(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Aziz (van 1, 2 pumps) gives a pump to Kamol, who co-drives Bobur's trip on van 2, while the office removes
    Kamol. Behind the removal Kamol drives no van; ahead of it the pump is on its way to him, and the removal pressed
    again stops at it."""
    admin = office(pg_db)
    aziz = trip_driver(pg_db, "Aziz", telegram_id="930000631")
    bobur = trip_driver(pg_db, "Bobur", telegram_id="930000632")
    kamol = trip_driver(pg_db, "Kamol", telegram_id="930000633")
    kamol_id = kamol.id
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van_1, van_2 = make_van(pg_db), make_van(pg_db, "Labo", "01B456CD")
    van_1_id = van_1.id
    trip_on_van(pg_db, aziz, van_1, status="closed")
    put_on_van(pg_db, van_1, pump, 2)
    ride_along(pg_db, trip_on_van(pg_db, bobur, van_2), kamol)

    answer, then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=admin,
        user_id=kamol_id,
        tap=_sends(aziz, kamol_id, [(pump_id, 1)]),
        held=(InventoryService, "lock_product_rows"),
    )

    if first == "removal first":
        _blocked(answer, "receiver_no_vehicle", "STOCK_TRANSFER_BLOCKED")
        assert (StockTransfer.query.count(), _on_van(van_1_id, pump_id), then) == (0, 2, ["products"])
    else:
        assert answer[0] == 201, answer[1]
        assert StockTransfer.query.count() == 1
        assert blocks_of(then) == ["stock_transfer_pending"]


# --------------------------------------------------------------------------- #
# The office gives him a stop
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_an_office_assign(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """The office assigns Kamol a pool stop while it removes him. Behind the removal the assign finds no driver (the
    route answers every refusal of an assignment 400, the code in `data`); ahead of it he holds the stop, and the
    removal pressed again puts it back in the pool."""
    admin = office(pg_db)
    kamol_id = trip_driver(pg_db, "Kamol", telegram_id="930000641").id
    water = nineteen(pg_db, trip_category(pg_db))
    delivery_id = cash_stop(pg_db, water, trip_customer(pg_db), None, bottles=2, status=DeliveryStatus.SCHEDULED).id

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=admin,
        user_id=kamol_id,
        tap=admin_assigns(admin, delivery_id, kamol_id),
        held=(DeliveryAssignmentService, "accept_block"),
    )

    delivery = pg_db.session.get(Delivery, delivery_id)
    if first == "removal first":
        assert (status, body["data"]) == (400, {"error_code": "STAFF_DRIVER_NOT_FOUND"}), body
        assert then == ["delivery_persons"]
    else:
        assert status == 200, body
        assert "stops_assigned" in _settled(then)
    assert (delivery.status, delivery.delivery_person_id) == (DeliveryStatus.SCHEDULED, None)


# --------------------------------------------------------------------------- #
# Try-outs: his Accept, his Handed over of an accessory
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_a_tryout_accept(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Kamol accepts a pool hand-off while the office removes him. Behind the removal he gets the staff door's answer;
    ahead of it the task is his, and the removal pressed again puts it back in the pool."""
    admin = _admin(pg_db)
    kamol = trip_driver(pg_db, "Kamol", telegram_id="930000651")
    kamol_id, headers = kamol.id, bearer(kamol)
    tryout_id, task_id = _a_tryout(admin, nineteen(pg_db, trip_category(pg_db)).id)

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=admin,
        user_id=kamol_id,
        tap=lambda client: client.post(ACCEPT.format(task_id), json={}, headers=headers),
        held=(BottleTrackingService, "_lock_delivery_persons"),
    )

    if first == "removal first":
        assert (status, body.get("error_code")) == (403, "STAFF_NO_ROLE"), body
        assert then == ["delivery_persons"]
    else:
        assert status == 200, body
        assert "tryout_tasks" in _settled(then)
    assert _tasks(tryout_id) == {THE_HANDOFF: (OPEN, None)}


def _a_tryout_of_a_pump_and_water(pg_db, admin):
    """SETUP ONLY: a pool hand-off of a pump and an 18.9 L, the pump made an accessory after the try-out was made (the
    item check refuses an accessory, as `_a_tryout_pump` does). Returns `(try-out id, hand-off task id)`."""
    pump = make_accessory(pg_db, tryout=True)
    pump.category.kind = ProductCategoryKind.WATER.value
    pg_db.session.commit()
    form = _form(pump.id)
    form["items"].append({"product_id": nineteen(pg_db, trip_category(pg_db)).id, "quantity": 1})
    tryout = TryoutService.create_tryout(form, admin.id)
    (task,) = tryout.tasks
    tryout_id, task_id = tryout.id, task.id
    pump.category.kind = ProductCategoryKind.ACCESSORY.value
    pg_db.session.commit()
    return tryout_id, task_id


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_a_handoff_of_an_accessory(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Kamol taps Handed over on a pool hand-off of a pump and an 18.9 L while the office removes him. Both are at the
    door, so the tap is booked either way; the pickup of the bottle it creates ends in the pool."""
    admin = _admin(pg_db)
    kamol = trip_driver(pg_db, "Kamol", telegram_id="930000661")
    kamol_id, headers = kamol.id, bearer(kamol)
    tryout_id, task_id = _a_tryout_of_a_pump_and_water(pg_db, admin)

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=admin,
        user_id=kamol_id,
        tap=lambda client: client.post(HANDOFF.format(task_id), json={}, headers=headers),
        held=(InventoryService, "lock_product_rows"),
    )

    assert status == 200, body
    if first == "removal first":
        assert _tasks(tryout_id) == {THE_HANDOFF: (COMPLETED, None), THE_PICKUP: (OPEN, None)}
        assert then == ["products"]
    else:
        assert "tryout_tasks" in _settled(then)
        assert _tasks(tryout_id) == {THE_HANDOFF: (COMPLETED, kamol_id), THE_PICKUP: (OPEN, None)}


# --------------------------------------------------------------------------- #
# Cash recorded in his name
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_a_cash_collection(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Aziza owes 30 000 for water Bobur delivered. The office records it with Kamol as the collector while it removes
    Kamol. Behind the removal he may not collect; ahead of it the cash is in his hands, and the removal pressed again
    stops at it."""
    admin = office(pg_db)
    kamol_id = trip_driver(pg_db, "Kamol", telegram_id="930000671").id
    bobur, his_trip = _drivers_trip(pg_db, "+998901259111", delivered=2)
    customer = _customer(pg_db, "+998901259112")
    _open_cod_debt(
        pg_db, bobur, his_trip, _water(pg_db), customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=3)
    )

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=admin,
        user_id=kamol_id,
        tap=_office_collects(admin, customer.id, kamol_id, 30000),
        held=(CashCollectionService, "lock_settlement_entry"),
    )

    collected = [event.amount for event in CashCollectionEvent.query.filter_by(collector_user_id=kamol_id)]
    if first == "removal first":
        assert (status, body.get("errors")) == (400, [REFUSAL]), body
        assert (collected, then) == ([], ["delivery_persons"])
    else:
        assert status == 201, body
        assert collected == [DEBT]
        assert blocks_of(then) == ["cash_in_hand"]


# --------------------------------------------------------------------------- #
# His staff-bot login
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_a_staff_bot_login(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Kamol opens the staff bot while the office removes him. Behind the removal he gets no token; ahead of it he
    signs in, and the removal pressed again ends that login."""
    admin = office(pg_db)
    kamol_id, signs_in = _kamol_signs_in(pg_app, pg_db, "telegram")

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=admin,
        user_id=kamol_id,
        tap=signs_in,
        held=(StaffService, "_extract_staff_roles"),
    )

    if first == "removal first":
        assert (status, body.get("error_code"), "access_token" in str(body)) == (403, "STAFF_NO_ROLE", False), body
        assert then == ["users"]
    else:
        assert status == 200, body
        assert "profiles" in _settled(then)
        refreshed = pg_app.test_client().post(
            "/api/v1/staff/auth/refresh", headers={"Authorization": f"Bearer {body['data']['refresh_token']}"}
        )
        assert refreshed.status_code == 401, refreshed.get_json()
    user = pg_db.session.get(User, kamol_id)
    assert (user.role, user.staff_roles, user.telegram_id) == (UserRole.CUSTOMER, [], TELEGRAM)


# --------------------------------------------------------------------------- #
# A sales agent: his order at a shop, the shop's pin moved
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_an_agents_order(
    pg_app, pg_db, monkeypatch, enqueued, address_fanout, audit_events, first  # noqa: F811
):
    """Sardor, a sales agent, places an order on his open visit while the office removes him (his shop to nobody).
    Behind the removal the visit is over; ahead of it the order is placed, and the visit keeps it when the removal,
    pressed again, ends it."""
    shop = _a_shop_at_its_order_step(pg_db)
    agent_id = pg_db.session.get(Visit, shop.visit_id).agent_user_id

    def orders(client):
        """What the staff bot posts for the agent's order."""
        return client.post(
            ORDER_URL.format(visit_id=shop.visit_id), json=_payload(shop.product_id), headers=shop.agent_headers
        )

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=pg_db.session.get(User, shop.admin_id),
        user_id=agent_id,
        tap=orders,
        held=(AgentOrderApprovalService, "same_day_agent_order_ids"),
        **SHOPS_TO_NOBODY,
    )

    visit_orders = [order.id for order in Order.query.filter_by(visit_id=shop.visit_id)]
    if first == "removal first":
        assert (status, body.get("error_code")) == (409, "SALES_VISIT_NOT_OPEN"), body
        assert (visit_orders, then) == ([], ["visits"])
    else:
        assert status == 201, body
        assert "open_visit" in _settled(then)
        assert len(visit_orders) == 1
    assert pg_db.session.get(Visit, shop.visit_id).status != "in_progress"


def _moves_the_pin(shop, target):
    """`call(client)`: the office moves the shop's pin (`AddressPinService.apply_pin_change(..., outlet=)`, as
    test_outlet_pin_lock_order_pg.py's `_move` does), answered `(200, "moved")`."""

    def call(_client):
        AddressPinService.apply_pin_change(
            db.session.get(UserAddress, shop.address_id),
            {"latitude": target[0], "longitude": target[1]},
            actor=db.session.get(User, shop.admin_id),
            customer_rules=False,
            outlet=db.session.get(Outlet, shop.outlet_id),
        )
        return SimpleNamespace(status_code=200, get_json=lambda: "moved")

    return call


@pytest.mark.parametrize("first", REMOVAL_FIRST)
def test_a_removal_and_a_pin_move_of_his_shop(
    pg_app, pg_db, monkeypatch, enqueued, address_fanout, audit_events, first  # noqa: F811
):
    """The office moves the pin of Sardor's shop while it removes him. Either way the pin moves, and the shop goes to
    nobody."""
    shop = _a_shop_at_its_order_step(pg_db)
    agent_id = pg_db.session.get(Visit, shop.visit_id).agent_user_id
    target = at(100, origin=PIN)

    (status, body), then = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first,
        admin=pg_db.session.get(User, shop.admin_id),
        user_id=agent_id,
        tap=_moves_the_pin(shop, target),
        held=(OrderAddressChangeService, "snapshot"),
        **SHOPS_TO_NOBODY,
    )

    assert (status, body) == (200, "moved")
    outlet = pg_db.session.get(Outlet, shop.outlet_id)
    assert (outlet.latitude, outlet.longitude) == pytest.approx(target)
    if first == "removal first":
        assert then == ["outlets"]
    else:
        assert "outlets" in _settled(then)
    assert departures_of(pg_db, agent_id) == 1


# --------------------------------------------------------------------------- #
# The removal starts over
# --------------------------------------------------------------------------- #


def _kamol_and_a_pool_stop(pg_db):
    """Kamol, a driver with nothing to hold, and a 2-bottle cash stop in the pool: `(his id, the delivery's id)`."""
    kamol_id = trip_driver(pg_db, "Kamol", telegram_id="930000681").id
    water = nineteen(pg_db, trip_category(pg_db))
    return kamol_id, cash_stop(pg_db, water, trip_customer(pg_db), None, bottles=2, status=DeliveryStatus.SCHEDULED).id


def _his_stops(pg_db, user_id, delivery_id):
    """`(status, driver)` of the stop, and how many deliveries name him."""
    pg_db.session.expire_all()
    delivery = pg_db.session.get(Delivery, delivery_id)
    return (delivery.status, delivery.delivery_person_id), Delivery.query.filter_by(delivery_person_id=user_id).count()


def test_a_removal_retries_and_succeeds_when_the_row_is_freed(pg_app, pg_db, monkeypatch, enqueued):  # noqa: F811
    """The office assigns Kamol a stop and is held with his row, when another admin presses Remove. The removal gives
    way; while it pauses, the assign commits. The next attempt finds the stop and pools it."""
    use_suite_redis()
    admin = office(pg_db)
    kamol_id, delivery_id = _kamol_and_a_pool_stop(pg_db)
    holds, release = threading.Event(), threading.Event()
    real = DeliveryAssignmentService.accept_block

    def held(*args, **kwargs):
        result = real(*args, **kwargs)
        if threading.current_thread().name == "assign" and not holds.is_set():
            holds.set()
            assert release.wait(timeout=3 * LOCK_WAIT_BOUND_S), "the test never released the assign"
        return result

    monkeypatch.setattr(DeliveryAssignmentService, "accept_block", staticmethod(held))
    answers, errors, pauses = {}, [], []
    assign = start_thread("assign", pg_app, admin_assigns(admin, delivery_id, kamol_id), answers, errors, holds)

    def pause(attempt):
        """The first pause frees the row: the assign commits before the next attempt."""
        pauses.append(attempt)
        release.set()
        finish(assign)

    monkeypatch.setattr(service, "_pause", pause)
    assign.start()
    try:
        assert holds.wait(timeout=LOCK_WAIT_BOUND_S), "the assign never reached its hold"
        response = removes(admin, kamol_id)(pg_app.test_client())
    finally:
        release.set()
        finish(assign)

    assert errors == [], errors
    assert answers["assign"][0] == 200, answers["assign"]
    assert (response.status_code, pauses) == (200, [0]), response.get_json()
    assert "stops_assigned" in _settled((response.status_code, response.get_json()))
    assert departures_of(pg_db, kamol_id) == 1
    assert _his_stops(pg_db, kamol_id, delivery_id) == ((DeliveryStatus.SCHEDULED, None), 0)


def test_a_stop_assigned_while_the_removal_took_its_locks_is_pooled_too(
    pg_app, pg_db, monkeypatch, enqueued  # noqa: F811
):
    """The removal has locked Kamol's stops (none) and not yet his profile, when the office assigns him a pool stop:
    the assign waits for nothing and commits. Under its locks the removal finds a stop it does not hold, starts over,
    and pools that one too."""
    admin = office(pg_db)
    kamol_id, delivery_id = _kamol_and_a_pool_stop(pg_db)
    ready_to_remove(monkeypatch)
    pauses = []
    monkeypatch.setattr(service, "_pause", pauses.append)
    waited_on = []

    removed, assigned = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=locks,
        held_method="_held_deliveries",
        first_tap=removes(admin, kamol_id),
        second_tap=admin_assigns(admin, delivery_id, kamol_id),
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
        must_wait=False,
    )

    assert (assigned[0], waited_on) == (200, []), assigned
    assert (removed[0], pauses) == (200, [0]), removed
    assert "stops_assigned" in _settled(removed)
    assert departures_of(pg_db, kamol_id) == 1
    assert _his_stops(pg_db, kamol_id, delivery_id) == ((DeliveryStatus.SCHEDULED, None), 0)


# --------------------------------------------------------------------------- #
# Two admins remove each other
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("second_comes", ["while the first holds its locks", "after the first committed"])
def test_two_admins_removing_each_other_leave_one_admin(pg_app, pg_db, monkeypatch, second_comes):
    """Anvar removes Bekzod while Bekzod removes Anvar: each would leave the other as the last admin. The second gives
    way while the first holds its locks; once the first committed, Bekzod's login is over and the door refuses it.
    One admin is left."""
    ready_to_remove(monkeypatch)
    anvar = make_user(pg_db, "+998901259121", role=UserRole.ADMIN, user_type=UserType.STAFF)
    bekzod = make_user(pg_db, "+998901259122", role=UserRole.ADMIN, user_type=UserType.STAFF)
    anvar_id, bekzod_id = anvar.id, bekzod.id
    anvar_removes, bekzod_removes = removes(anvar, bekzod_id), removes(bekzod, anvar_id)

    if second_comes == "after the first committed":
        first = anvar_removes(pg_app.test_client())
        second = bekzod_removes(pg_app.test_client())
        first, second = (first.status_code, first.get_json()), (second.status_code, second.get_json())
    else:
        first, second = double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            owner=locks,
            held_method="lock_for_departure",
            first_tap=anvar_removes,
            second_tap=bekzod_removes,
            must_wait=False,
        )

    assert first[0] == 200, first
    if second_comes == "after the first committed":
        assert second == (401, {"error": "Token Revoked", "message": "The token has been revoked.", "reauth": True})
    else:
        assert (second[0], second[1].get("error_code")) == (409, "STAFF_DEPARTURE_BUSY"), second
    pg_db.session.expire_all()
    admins = User.query.filter_by(role=UserRole.ADMIN, status=UserStatus.ACTIVE).all()
    assert [admin.id for admin in admins] == [anvar_id]
    assert [row.user_id for row in StaffDeparture.query] == [bekzod_id]
