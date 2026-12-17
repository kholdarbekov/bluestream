"""REAL POSTGRES: every van-stock race of spec 2026-11-18 §6.28 "Postgres race tests" (Task 44).

The lock order every path keeps (§6.20, F1/F2/F14): DeliveryPerson -> Order -> product rows (`InventoryService.
lock_product_rows`, FOR NO KEY UPDATE, one id-ordered statement) -> balances -> trip. A Delivered takes its Delivery
row, then its Order row, then the product rows. A trip open on a van takes every accessory row, then the DeliveryPerson
rows of the opener, the van's accountable driver and its drivers (one user-id-ordered statement), then the trips table
and the van's row. A count, load, transfer send or answer takes every accessory row first.

Each race below runs both requests through the route the app calls, with the body its client sends, on its own thread,
app context, session and connection (two gunicorn workers). The first is held right after the lock it takes first
(`double_tap`), the second starts only then and must be seen waiting on a lock (`await_a_lock_waiter`); every wait is
bounded. Each asserts each side's exact status and the business outcome; the database's deadlock counter must not
move (40P01, the `no_new_deadlocks` fixture):

* Two creates for the last unit (the bot's `POST /orders/` twice, and the bot against the operator's phone order,
  `POST /staff/operator/orders`, either first): one is placed, the other refused `ORDER_STOCK_UNAVAILABLE`.
* A create and an office edit adding the last unit to another order, either first: one wins, the other is refused.
* An edit of order A and a cash Delivered of order B (a pump on B) in one customer's cluster, with 10 L lines on one
  shared trip (product rows vs the trip row), either first: both finish, every unit booked once.
* A trip open on a van and the staff-bot Delivered of the outgoing driver's stop, either first: the booking always
  names the outgoing driver (never lands in the new period); behind the Delivered the open's handover count expects
  what the Delivered left, ahead of it the open is refused `stop_under_way`.
* A join and the joiner's Delivered booking, either first: the movement names the van `vehicle_for` read.
* An office Delivered and an office count of the same van, either first: the count's expected is the van before or
  after the delivery, never between.
* Two loads for the last warehouse unit: one is refused `warehouse_short`.
* A transfer send and an office Delivered from the sending van for the same unit, either first: one is refused.
* A transfer answer and an office count of the receiving van, either first: serialized (the count behind the answer
  expects the units landed; ahead of it the count is refused `transfer_pending`).
* The owner's close and a co-driver's On the way tap with an accessory (with bottles, and accessory-only), the owner's
  user id the higher, either first: no deadlock; behind the tap the close is refused
  `BOTTLE_SESSION_CREW_STOCK_UNDER_WAY`.
* A trip open and an accessory stop of the outgoing driver moving into On the way, either first: one waits for the
  other; behind the tap the open is refused `stop_under_way`.
* A trip open and a transfer answer to the outgoing driver, either first: behind the answer the open counts the units
  landed; ahead of it the open is refused `transfer_pending`.
* A trip open and an office load, either first: behind the load the open counts it; ahead of it the load is refused
  `handover_after_count`.
* The office's Close without an answer and the driver's Disagree of one count, either first: the second is refused
  `STOCK_ANSWER_STALE`, and the case's units go back to the van only behind a Disagree that won.
* Two office cancels of one pending transfer: the units go back once, the second is refused `STOCK_ANSWER_STALE`.
* A trip open on a van and a 10 L "counted on the bottle trip" setting change: serialized on the trips table.
* An edit of order A adding a pump (and a bottle) and A's own Delivered, on the staff path and the Orders-page path,
  either first: no deadlock, and the booking covers exactly the lines that committed (behind the Delivered the edit is
  refused `accessory_after_delivery`). The Orders-page edit-first case is the Orders-page variant of
  test_accessory_lock_order_pg_e2e.py's "a Delivered reads the lines an edit committed while it waited".
* A non-cash order with an accessory line: its Delivered locks the accessory's row and not the water's (whose stock
  was taken at CONFIRMED); a cash order's locks both.
* The 15-minute reconcile holding a discovered Click id for order X (one transaction, one trailing commit) and Click's
  COMPLETE of her lower order Y, which takes Y's and her debt X's Order rows, either first: the reconcile polls in
  ascending order id, so neither deadlocks; and the discovered id is still saved only by that one commit.

Already pinned elsewhere, run beside this file: two opens on one van (also before any accessory exists,
`vehicle_busy`, never a 500) in test_trip_open_on_van_pg_e2e.py; the edit adding a pump or a bottle vs a Delivered
with a pump in one cluster (18.9 L), and the staff and Orders-page Delivered of one order, in
test_accessory_lock_order_pg_e2e.py.

Celery publishing is the only thing faked (`enqueued`); Slack is reached only through Celery tasks, which it records.
"""

import inspect
import os
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from flask import current_app
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from business_app.models.bottle import (
    BottleLedger,
    DriverBottleSession,
    DriverBottleSessionUnit,
    DriverSessionMembership,
)
from business_app.models.delivery import Delivery
from business_app.models.order import Order, OrderItem
from business_app.models.payment import CashCollectionAllocation, CashCollectionEvent, Payment
from business_app.models.product import Product
from business_app.models.van_stock import StockCase, StockCount, StockCountLine, StockMovement, StockTransfer
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.inventory_service import InventoryService
from business_app.services.order_service import OrderService
from business_app.services.van_stock import transfers as transfers_module
from business_app.services.van_stock.booking import VanStockBooking
from business_app.services.van_stock.counts import StockCounts
from business_app.services.van_stock.ledger import StockBalances
from business_app.tasks.payment_tasks import reconcile_pending_payments
from business_app.utils.exceptions import ProviderUnavailableError
from shared.enums import (
    DeliveryStatus,
    DriverBottleSessionStatus,
    DriverSessionMembershipStatus,
    OrderStatus,
    PaymentMethod,
    PaymentStatus,
    StockPlace,
    UserRole,
    UserType,
)
from staff_bot.api_client import StaffAPIClient
from tests.integration._van_stock_helpers import (
    COUNTS,
    OPEN_TRIP,
    RECEIPTS,
    VAN,
    VAN_STOCK,
    make_accessory,
    make_van,
    put_on_van,
    trip_on_van,
)
from tests.integration.contract_pricing_factory import make_staff
from tests.integration.price_courtesy_builders import person
from tests.integration.reorder_reminder_builders import claim_headers
from tests.integration.test_accessory_availability_api import (
    ORDERS,
    PHONE_ORDER,
    STOCK_REFUSED,
    _bot_order,
    _phone_order,
)
from tests.integration.test_accessory_lock_order_pg_e2e import (
    PUMP_PRICE,
    _cash_stop_at_the_door,
    _delivered_pumps,
    _pending_cod_payment,
    _trip_on_a_van_with,
)
from tests.integration.test_bottle_lock_order_pg_e2e import (
    ADMIN_ORDER_STATUS,
    LOADED,
    _admin_edits,
    _cash_delivered,
    _closes,
    _collects_a_debt,
    _customer,
    _drivers_trip,
    _held_at_the_trips_table_lock,
    _open_cod_debt,
    _stop,
    _taps,
    _water,
)
from tests.integration.pg_race_harness import (
    admin_bearer,
    await_a_lock_waiter,
    bearer,
    double_tap,
    finish,
    make_user,
    start_thread,
)
from tests.integration.test_bottle_transfer_races_pg_e2e import APPROVE_JOIN
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (
    delivery_for,
    order_with_lines,
    ten_litre,
    trip,
    trip_category,
    trip_customer,
    trip_driver,
)

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]


TRANSFERS = "/api/v1/staff/stock/transfers"
ADMIN_PRODUCT = "/api/v1/admin/products/{}"


# --------------------------------------------------------------------------- #
# The world and the apps' calls (ids only cross into the request threads)
# --------------------------------------------------------------------------- #


def _redis():
    """`pg_app` is built without the suite's REDIS_URL, and an order's create and an edit touch stock reservations in
    Redis: the precedent of test_sales_agent_order_hold_pg.py."""
    current_app.config["REDIS_URL"] = os.environ["REDIS_URL"]


def _office(pg_db, phone, role):
    """An office person (admin or manager) and the headers the admin pages send: the role CLAIM."""
    user = make_user(pg_db, phone, role=role, user_type=UserType.STAFF)
    return user, claim_headers(current_app, user, role.value)


def _in_warehouse(headers, product_id, quantity):
    """The Van stock page's Receive: `quantity` units from a supplier into the warehouse."""
    r = current_app.test_client().post(
        RECEIPTS,
        json={"product_id": product_id, "quantity": quantity, "reason": "supplier", "note": ""},
        headers=headers,
    )
    assert r.status_code == 201, r.get_json()


def _stop_of(pg_db, driver, lines, *, delivery_status, order_status, payment_method=PaymentMethod.CASH):
    """A cash order of `(product, quantity)` lines whose delivery `driver` holds at `delivery_status`. Returns
    `(delivery id, order id, its delivery address id)`."""
    order = order_with_lines(pg_db, trip_customer(pg_db), lines, status=order_status, payment_method=payment_method)
    delivery = delivery_for(pg_db, order, driver, delivery_status)
    return delivery.id, order.id, order.delivery_address_id


def _at_the_door(pg_db, driver, lines):
    """A cash stop `driver` has Arrived at."""
    return _stop_of(
        pg_db, driver, lines, delivery_status=DeliveryStatus.ARRIVED, order_status=OrderStatus.OUT_FOR_DELIVERY
    )


def _bot_delivered(driver, delivery_id, address_id, cash):
    """The staff bot's Delivered with the cash the driver typed, the body `StaffAPIClient` builds."""
    body = StaffAPIClient.delivery_status_body("delivered", {"cash_collected": cash}, delivery_address_id=address_id)
    headers = bearer(driver)
    return lambda client: client.put(f"/api/v1/staff/delivery/{delivery_id}/status", json=body, headers=headers)


def _orders_page_delivered(order_id, headers):
    """Orders.js `updateOrderStatus`: `{status, notes}`."""
    return lambda client: client.put(
        ADMIN_ORDER_STATUS.format(order_id), json={"status": "delivered", "notes": ""}, headers=headers
    )


def _opens_on(driver, van_id, *, counted=None, lines=None):
    """The staff bot's Load ✅ on the van: `lines` the water typed (none on a pumps-only shift) and the handover count
    `counted` (`[(product id, n)]`) when the load screen asked one."""
    body = {
        "lines": lines or [],
        "vehicle_id": van_id,
        "handover_lines": None if counted is None else [{"product_id": p, "counted": n} for p, n in counted],
    }
    headers = bearer(driver)
    return lambda client: client.post(OPEN_TRIP, json=body, headers=headers)


def _counts(headers, van_id, counted):
    """The Count screen's Save for the van: one box per accessory, `[(product id, n)]`."""
    body = {"vehicle_id": van_id, "lines": [{"product_id": p, "counted": n} for p, n in counted]}
    return lambda client: client.post(COUNTS, json=body, headers=headers)


def _loads(headers, van_id, count_id, lines):
    """The Load form's Save after the step-1 count: `[(product id, n)]`."""
    body = {"count_id": count_id, "lines": [{"product_id": p, "quantity": n} for p, n in lines]}
    return lambda client: client.post(VAN.format(van_id) + "/loads", json=body, headers=headers)


def _sends(sender, receiver_id, lines):
    """The 🚚 Give's Send, with the sender's own token: `[(product id, n)]`."""
    body = {"receiver_id": receiver_id, "lines": [{"product_id": p, "quantity": n} for p, n in lines]}
    headers = bearer(sender)
    return lambda client: client.post(TRANSFERS, json=body, headers=headers)


def _answers(receiver, transfer_id, counted):
    """The receiver's blind count of a van-stock transfer: `[(product id, n)]`."""
    body = {"lines": [{"product_id": p, "counted": n} for p, n in counted]}
    headers = bearer(receiver)
    return lambda client: client.post(f"{TRANSFERS}/{transfer_id}/answer", json=body, headers=headers)


def _approves(owner, session_id, requester_id):
    """The trip owner's ✅ on a join request, as the staff bot sends it."""
    headers = bearer(owner)
    return lambda client: client.post(
        APPROVE_JOIN, json={"session_id": session_id, "requester_id": requester_id}, headers=headers
    )


def _now(tap):
    """Run one request on the test's own thread (setup through the real route)."""
    response = tap(current_app.test_client())
    return response.status_code, response.get_json()


def _hold_after_first_product_lock(pg_app, pg_db, monkeypatch, first_tap, second_tap):
    """The first request held right after its first `InventoryService.lock_product_rows` (its product step: a create's
    basket, an edit's changed rows, a Delivered's rows, a trip open's accessories, a count, load, send or answer)."""
    return double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=InventoryService,
        held_method="lock_product_rows",
        first_tap=first_tap,
        second_tap=second_tap,
    )


def _hold_after_first_delivery_person_lock(pg_app, pg_db, monkeypatch, first_tap, second_tap):
    """The first request held right after its first `BottleTrackingService._lock_delivery_persons`: a trip open's
    step 2, a close's crew lock, an accessory stop's crew lock on its way into On the way."""
    return double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=BottleTrackingService,
        held_method="_lock_delivery_persons",
        first_tap=first_tap,
        second_tap=second_tap,
    )


def _in_order(first, answers, names):
    """`{name: (status, body)}` from `double_tap`'s `(first answer, second answer)`, `names` = `(a, b)` with `first`
    one of them."""
    a, b = names
    second = b if first == a else a
    return {first: answers[0], second: answers[1]}


def _deliveries(order_id):
    """`[(van id, accountable driver, delivering driver, quantity)]` of the order's delivery movements."""
    return [
        (m.from_vehicle_id, m.accountable_driver_id, m.delivering_driver_id, m.quantity)
        for m in StockMovement.query.filter_by(order_id=order_id, movement_type="delivery").order_by(StockMovement.id)
    ]


def _on_van(van_id, product_id):
    return StockBalances.on_vehicle([product_id], van_id)[product_id]


def _in_the_warehouse(product_id):
    return StockBalances.held([product_id], StockPlace.WAREHOUSE)[product_id]


def _blocked(answer, code, error_code="STOCK_ACTION_BLOCKED"):
    status, body = answer
    assert (status, body.get("error_code"), (body.get("details") or {}).get("block_code")) == (
        409,
        error_code,
        code,
    ), body


def _open_blocked(answer, code):
    _blocked(answer, code, "BOTTLE_SESSION_VEHICLE_BLOCKED")


def _handover_lines(trip_id):
    """`[(expected, counted)]` of the trip's handover count, or [] when none was taken."""
    count = StockCount.query.filter_by(incoming_session_id=trip_id, kind="handover").one_or_none()
    if count is None:
        return []
    return [(line.expected, line.counted) for line in StockCountLine.query.filter_by(count_id=count.id)]


def _orders_with(product_id):
    """The ids of the orders holding a line of the product."""
    return sorted({item.order_id for item in OrderItem.query.filter_by(product_id=product_id)})


def _code_of(body):
    """A refusal's code from either envelope (top level, or under `data`)."""
    return body.get("error_code") or (body.get("data") or {}).get("error_code")


def _an_hour_ago():
    return datetime.now(UTC) - timedelta(hours=1)


# --------------------------------------------------------------------------- #
# Two creates for the last unit
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "first, second", [("bot", "bot"), ("bot", "operator"), ("operator", "bot")], ids=["bot-bot", "bot-op", "op-bot"]
)
def test_two_creates_for_the_last_unit_place_one(pg_app, pg_db, monkeypatch, enqueued, first, second):  # noqa: F811
    """One pump is left in the warehouse. Ali confirms it in the customer bot while Vali confirms it too, or the
    operator takes Vali's call and confirms a phone order for it. Each create locks the basket's accessory rows first
    and asks availability again under them before its commit: the second waits for the first, then reads the unit
    promised and is refused `ORDER_STOCK_UNAVAILABLE`. Exactly one order holds the pump."""
    _redis()
    _manager, manager_headers = _office(pg_db, "+998901440001", UserRole.MANAGER)
    pump = make_accessory(pg_db)
    pump_id = pump.id
    _in_warehouse(manager_headers, pump_id, 1)
    ali, vali = person(pg_app, pg_db, "+998901440002"), person(pg_app, pg_db, "+998901440003")
    operator_headers = claim_headers(pg_app, make_staff(pg_db, UserRole.OPERATOR, "+998901440004"), "operator")
    ali_id, vali_id = ali.user.id, vali.user.id

    def orders(channel, customer):
        """The customer bot's confirm for `customer`, or the operator's phone order taking her call."""
        one = [(pump, 1)]
        if channel == "bot":
            body, headers, route = _bot_order(customer, one), customer.headers, ORDERS
        else:
            body, headers, route = _phone_order(customer, one), operator_headers, PHONE_ORDER
        return lambda client: client.post(route, json=body, headers=headers)

    (first_status, first_answer), (second_status, second_answer) = _hold_after_first_product_lock(
        pg_app, pg_db, monkeypatch, orders(first, ali), orders(second, vali)
    )

    assert first_status == 201, first_answer
    assert second_status == 400, second_answer
    assert _code_of(second_answer) == STOCK_REFUSED
    pg_db.session.expire_all()
    holders = Order.query.filter(Order.user_id.in_([ali_id, vali_id])).all()
    assert [order.user_id for order in holders] == [ali_id]
    assert [(item.product_id, item.quantity) for item in holders[0].order_items] == [(pump_id, 1)]


# --------------------------------------------------------------------------- #
# A create and an edit adding the last unit
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["create", "edit"])
def test_a_create_and_an_edit_adding_the_last_unit_one_wins(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """One pump is left. Ali confirms it in the bot while the office adds it to Zarina's confirmed water order (Edit
    items, Apply). Both lock the pump's row before their decisive availability check: whichever is second waits, then
    is refused (the create `ORDER_STOCK_UNAVAILABLE`, the edit `ORDER_EDIT_BLOCKED` with `stock_unavailable`)."""
    _redis()
    admin, manager_headers = _office(pg_db, "+998901440101", UserRole.ADMIN)
    pump = make_accessory(pg_db)
    pump_id = pump.id
    _in_warehouse(manager_headers, pump_id, 1)
    water = _water(pg_db)
    water_id = water.id
    zarina = trip_customer(pg_db)
    edited = order_with_lines(pg_db, zarina, [(water, 2)], status=OrderStatus.CONFIRMED)
    edited_id, line_id = edited.id, edited.order_items[0].id
    ali = person(pg_app, pg_db, "+998901440102")
    ali_id = ali.user.id
    create_body, create_headers = _bot_order(ali, [(pump, 1)]), ali.headers

    def creates(client):
        return client.post(ORDERS, json=create_body, headers=create_headers)

    edits = _admin_edits(admin, edited_id, [(line_id, water_id, 2), (None, pump_id, 1)], "Customer wants a pump")
    taps = {"create": creates, "edit": edits}
    second = "edit" if first == "create" else "create"

    answers = _in_order(
        first,
        _hold_after_first_product_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("create", "edit"),
    )

    (create_status, create_body), (edit_status, edit_body) = answers["create"], answers["edit"]
    pg_db.session.expire_all()
    if first == "create":
        assert create_status == 201, create_body
        assert edit_status == 400, edit_body
        assert _code_of(edit_body) == "ORDER_EDIT_BLOCKED"
        assert "stock_unavailable" in str(edit_body)
        assert _orders_with(pump_id) == [o.id for o in Order.query.filter_by(user_id=ali_id)]
    else:
        assert edit_status == 200, edit_body
        assert create_status == 400, create_body
        assert _code_of(create_body) == STOCK_REFUSED
        assert Order.query.filter_by(user_id=ali_id).count() == 0
        assert _orders_with(pump_id) == [edited_id]


# --------------------------------------------------------------------------- #
# An edit and a cash Delivered in one cluster, 10 L lines on one shared trip
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["edit", "delivered"])
@pytest.mark.parametrize("edit", ["adds_a_pump", "adds_ten_litre"])
def test_an_edit_and_a_cash_delivered_with_ten_litre_on_one_trip_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, edit, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza has two cash orders of 10 L on Dilshod's trip (the trip's 10 L line counts them). He is at her door with
    order B (3 x 10 L and a pump) and taps Delivered with what she pays, while the office edits her order A:

    * adds_a_pump: A (2 x 10 L, not delivered yet) gets a pump: the edit locks the pump's row, B's Delivered locks it
      too.
    * adds_ten_litre: A was delivered earlier on this trip (2 x 10 L, unpaid, in her settlement batch) and gets a 3rd:
      the edit locks the 10 L row and then adds it to the trip's 10 L line and writes A's payment; the Delivered locks
      the 10 L and pump rows, then her settlement batch, then tallies the same trip line (product rows vs the trip row).

    Whichever is first is held after its product lock; the other waits on it, and both finish with every 10 L unit,
    every pump and every sum booked once."""
    admin = make_user(pg_db, "+998901440209", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, the_trip = _drivers_trip(pg_db, "+998901440201", delivered=0)
    trip_id = the_trip.id
    small = ten_litre(pg_db, trip_category(pg_db))
    small_id = small.id
    # The trip had its 10 L line before A was delivered (an hour ago), so A's 10 L were tallied on it.
    pg_db.session.add(
        DriverBottleSessionUnit(
            session_id=trip_id,
            product_id=small_id,
            loaded=LOADED,
            delivered=2 if edit == "adds_ten_litre" else 0,
            created_at=_an_hour_ago() - timedelta(minutes=30),
        )
    )
    pg_db.session.commit()
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van_id = _trip_on_a_van_with(pg_db, the_trip, pump, 2)
    customer = _customer(pg_db, "+998901440202")
    if edit == "adds_ten_litre":
        a_order_id, a_line_id, a_payment_id = _open_cod_debt(
            pg_db, driver, the_trip, small, customer, bottles=2, delivered_at=_an_hour_ago()
        )
        edited = [(a_line_id, small_id, 3)]
    else:
        a_stop = _stop(
            pg_db,
            small,
            customer,
            bottles=2,
            status=DeliveryStatus.ASSIGNED,
            driver=driver,
            payment_method=PaymentMethod.CASH,
        )
        a_payment_id = _pending_cod_payment(pg_db, a_stop.order).id
        a_order_id, a_line_id = a_stop.order_id, a_stop.order.order_items[0].id
        edited = [(a_line_id, small_id, 2), (None, pump_id, 1)]
    b_stop = _cash_stop_at_the_door(pg_db, driver, the_trip, small, customer, bottles=3, pump=pump)
    b_stop_id, b_order_id = b_stop.id, b_stop.order_id
    b_total = int(b_stop.order.total_amount)
    taps = {
        "edit": _admin_edits(admin, a_order_id, edited, "Customer asked by phone"),
        "delivered": _cash_delivered(driver, b_stop_id, b_total),
    }
    second = "delivered" if first == "edit" else "edit"

    answers = _in_order(
        first,
        _hold_after_first_product_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("edit", "delivered"),
    )

    (edit_status, edit_body), (delivered_status, delivered_body) = answers["edit"], answers["delivered"]
    assert edit_status == 200, edit_body
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, b_order_id).status == OrderStatus.DELIVERED
    assert _delivered_pumps(b_order_id) == [1]
    session = pg_db.session.get(DriverBottleSession, trip_id)
    [(line_product, line_delivered)] = [(u.product_id, u.delivered) for u in session.unit_lines]
    a_payment = pg_db.session.get(Payment, a_payment_id)
    b_payment = Payment.query.filter_by(order_id=b_order_id).one()
    # Her cash is booked once, across her open debts.
    assert a_payment.amount_collected + b_payment.amount_collected == b_total
    if edit == "adds_ten_litre":
        assert (line_product, line_delivered) == (small_id, 2 + 3 + 1)
        assert pg_db.session.get(Product, small_id).stock_quantity == 1000 - 3 - 1
        assert _on_van(van_id, pump_id) == 1
    else:
        assert (line_product, line_delivered) == (small_id, 3)
        assert pg_db.session.get(Product, small_id).stock_quantity == 1000 - 3
        lines = sorted((i.product_id, i.quantity) for i in pg_db.session.get(Order, a_order_id).order_items)
        assert lines == sorted([(small_id, 2), (pump_id, 1)])
        # B's pump left the van; A's is promised, still on board.
        assert _on_van(van_id, pump_id) == 1
    assert pg_db.session.get(DriverBottleSession, trip_id).bottles_delivered == 0


@pytest.mark.parametrize("first", ["delivered", "edit"])
def test_a_delivered_settling_an_older_debt_and_an_edit_of_that_debt_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Defect 1 found by this task (water only, no accessory involved). Aziza owes 30 000 for order A (2 bottles,
    delivered earlier on Dilshod's trip). Dilshod is at her door with order B (3 bottles, cash) and taps Delivered with
    the 45 000 she hands over; the cluster's settlement pays her oldest debt first, so it marks A paid (A's Order row).
    Meanwhile the office edits A to 3 bottles.

    The Delivered took B's Delivery and Order rows, then the 18.9 L row, and wrote A's Order row only at the
    settlement; the edit holds A's Order row and waits for the 18.9 L row: 40P01. Every settlement now takes the Order
    rows it writes, its own with them, in one ascending statement before any product or Payment row (THE settlement lock
    order, `CashCollectionService.lock_order_rows`): the Delivered at its entry (`OrderService.lock_for_delivered`), the
    edit at its own (`OrderEditService._lock_settlement_orders`). Whichever is first, the other waits on A's row:

    * Delivered first: her 45 000 pays A's 30 000, then 15 000 of B; the edit then raises A to 45 000;
    * edit first: A is 45 000 when the Delivered settles, so her 45 000 pays A in full and B stays owed."""
    admin = make_user(pg_db, "+998901440309", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, the_trip = _drivers_trip(pg_db, "+998901440301", delivered=2)
    trip_id = the_trip.id
    water = _water(pg_db)
    water_id = water.id
    customer = _customer(pg_db, "+998901440302")
    a_order_id, a_line_id, a_payment_id = _open_cod_debt(
        pg_db, driver, the_trip, water, customer, bottles=2, delivered_at=_an_hour_ago()
    )
    b_stop = _cash_stop_at_the_door(pg_db, driver, the_trip, water, customer, bottles=3)
    b_stop_id, b_order_id = b_stop.id, b_stop.order_id
    taps = {
        "delivered": _cash_delivered(driver, b_stop_id, 45000),
        "edit": _admin_edits(admin, a_order_id, [(a_line_id, water_id, 3)], "Customer kept one more"),
    }
    second = "edit" if first == "delivered" else "delivered"

    answers = _in_order(
        first,
        _hold_after_first_product_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("delivered", "edit"),
    )

    (delivered_status, delivered_body), (edit_status, edit_body) = answers["delivered"], answers["edit"]
    assert delivered_status == 200, delivered_body
    assert edit_status == 200, edit_body
    pg_db.session.expire_all()
    a_payment = pg_db.session.get(Payment, a_payment_id)
    b_payment = Payment.query.filter_by(order_id=b_order_id).one()
    if first == "delivered":
        assert (a_payment.amount, a_payment.amount_collected, a_payment.outstanding_amount) == (45000, 30000, 15000)
        assert (b_payment.amount, b_payment.amount_collected, b_payment.outstanding_amount) == (45000, 15000, 30000)
        assert pg_db.session.get(Order, a_order_id).is_paid is False
    else:
        assert (a_payment.amount, a_payment.amount_collected, a_payment.outstanding_amount) == (45000, 45000, 0)
        assert (b_payment.amount, b_payment.amount_collected, b_payment.outstanding_amount) == (45000, 0, 45000)
        assert pg_db.session.get(Order, a_order_id).is_paid is True
    _projections_agree([a_order_id, b_order_id])
    assert pg_db.session.get(DriverBottleSession, trip_id).bottles_delivered == 2 + 3 + 1
    assert pg_db.session.get(Product, water_id).stock_quantity == 100 - 3 - 1


# --------------------------------------------------------------------------- #
# Fix round 1: every settlement takes its Order rows before any Payment row
# --------------------------------------------------------------------------- #


def _projections_agree(order_ids):
    """Each order's `is_paid` is its payment's projection: the settlement wrote the Order row it locked."""
    for order_id in order_ids:
        order = Order.query.get(order_id)
        payment = Payment.query.filter_by(order_id=order_id).one()
        assert order.is_paid is (payment.status == PaymentStatus.COMPLETED), (order_id, payment.status)


def _trip_cash(driver_id):
    """The driver's cash across his sessions, as the reconciliation screens read it
    (`DriverReconciliationService.cash_figures(session).gross`)."""
    from business_app.models.payment import DriverCashSession
    from business_app.services.driver_reconciliation_service import DriverReconciliationService

    service = DriverReconciliationService()
    return sum(
        (service.cash_figures(session).gross for session in DriverCashSession.query.filter_by(driver_user_id=driver_id)),
        Decimal("0.00"),
    )


def _cash_conserved():
    """Every live cash event's money is allocated or left as credit: Σ amount = Σ live allocations + Σ unapplied."""
    events = CashCollectionEvent.query.filter(CashCollectionEvent.voided_at.is_(None)).all()
    allocated = sum(
        (
            a.allocated_amount
            for a in CashCollectionAllocation.query.filter(
                CashCollectionAllocation.reversed_at.is_(None),
                CashCollectionAllocation.cash_collection_event_id.in_([e.id for e in events] or [0]),
            )
        ),
        Decimal("0.00"),
    )
    assert sum((e.amount for e in events), Decimal("0.00")) == allocated + sum(
        (e.unapplied_amount for e in events), Decimal("0.00")
    )


def _hold_after_first_order_lock(pg_app, pg_db, monkeypatch, first_tap, second_tap):
    """The first request held right after its first `CashCollectionService.lock_order_rows`: a settlement's Order rows
    (the Delivered's entry, a collection's, the collected-cash edit's, the Click COMPLETE's)."""
    return double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=CashCollectionService,
        held_method="lock_order_rows",
        first_tap=first_tap,
        second_tap=second_tap,
    )


def _office_collects(kind, admin, customer_id, order_id, amount):
    """The admin cash-reconciliation page's Record collection (`POST /admin/staff/cash-reconciliation/collections`):
    a standalone meeting with the customer, or a personal card transfer for the order."""
    body = {
        "customer_id": customer_id,
        "amount": amount,
        "order_id": order_id if kind == "admin_card_transfer" else None,
        "source": "personal_card_transfer" if kind == "admin_card_transfer" else "standalone_meeting",
        "notes": "Paid her debt at the office",
    }
    headers = admin_bearer(admin)
    return lambda client: client.post("/api/v1/admin/staff/cash-reconciliation/collections", json=body, headers=headers)


@pytest.mark.parametrize("first", ["collection", "delivered"])
@pytest.mark.parametrize("kind", ["staff", "admin", "admin_card_transfer"])
def test_a_collection_paying_a_debt_and_a_delivered_settling_it_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, kind, first  # noqa: F811
):
    """Aziza owes 30 000 for order A. Dilshod is at her door with order B (3 bottles, cash) and taps Delivered with
    45 000, while her 30 000 for A is recorded elsewhere: by Dilshod as a debt payment (`POST /staff/cash-collections`),
    or at the office (`POST /admin/staff/cash-reconciliation/collections`, a standalone meeting or a personal card
    transfer for A). Every settlement takes the Order rows it writes (A's, B's) in one ascending statement before any
    Payment row, so the second waits for the first on an Order row, never holding a Payment the first needs. Both
    finish, and her 75 000 pays A and B in full, whichever came first."""
    admin = make_user(pg_db, "+998901441309", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, the_trip = _drivers_trip(pg_db, "+998901441301", delivered=2)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901441302")
    customer_id = customer.id
    a_order_id, _a_line_id, a_payment_id = _open_cod_debt(
        pg_db, driver, the_trip, water, customer, bottles=2, delivered_at=_an_hour_ago()
    )
    b_stop = _cash_stop_at_the_door(pg_db, driver, the_trip, water, customer, bottles=3)
    b_stop_id, b_order_id = b_stop.id, b_stop.order_id
    if kind == "staff":
        collects = _collects_a_debt(driver, customer_id, 30000)
    else:
        collects = _office_collects(kind, admin, customer_id, a_order_id, 30000)
    taps = {"collection": collects, "delivered": _cash_delivered(driver, b_stop_id, 45000)}
    second = "delivered" if first == "collection" else "collection"

    answers = _in_order(
        first,
        _hold_after_first_order_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("collection", "delivered"),
    )

    (collection_status, collection_body), (delivered_status, delivered_body) = (
        answers["collection"],
        answers["delivered"],
    )
    assert collection_status in (200, 201), collection_body
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    for payment in (pg_db.session.get(Payment, a_payment_id), Payment.query.filter_by(order_id=b_order_id).one()):
        assert (payment.amount_collected, payment.outstanding_amount, payment.status) == (
            payment.amount,
            0,
            PaymentStatus.COMPLETED,
        )
    _projections_agree([a_order_id, b_order_id])
    _cash_conserved()


@pytest.mark.parametrize("first", ["cash_edit", "delivered"])
def test_a_collected_cash_edit_and_a_delivered_in_one_cluster_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Aziza owes 30 000 for order C (delivered two hours ago; the lower ids). Order A (30 000) was delivered an hour
    ago and Dilshod recorded 10 000 for it. The office corrects A's collected cash up to 40 000
    (`POST /admin/orders/<id>/collected-cash`: the event is reversed and replayed, oldest debt first, so C's Order row
    is written) while Dilshod taps Delivered at her door with order B (3 bottles, 45 000). The correction takes A's row
    and every row its reversal and replay
    write in one ascending statement, as the Delivered takes B's and its batch's, before any credit event or Payment
    row: the second waits for the first. Both finish; her 85 000 is booked once over A, B and C."""
    admin = make_user(pg_db, "+998901441409", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, the_trip = _drivers_trip(pg_db, "+998901441401", delivered=4)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901441402")
    # C first: the older debt has the lower ids, so an ascending lock takes C's row before A's.
    c_order_id, _c_line, c_payment_id = _open_cod_debt(
        pg_db, driver, the_trip, water, customer, bottles=2, delivered_at=_an_hour_ago() - timedelta(hours=1)
    )
    a_order_id, _a_line, a_payment_id = _open_cod_debt(
        pg_db, driver, the_trip, water, customer, bottles=2, delivered_at=_an_hour_ago()
    )
    assert c_order_id < a_order_id
    # SETUP ONLY: Dilshod's 10 000 recorded against A at its door (one cash event of A, as the edit requires).
    a_order = pg_db.session.get(Order, a_order_id)
    CashCollectionService().post_collection(
        customer_id=customer.id,
        amount=Decimal("10000"),
        source="delivery_completion",
        collector_user_id=driver.id,
        recorded_by_user_id=driver.id,
        order_id=a_order_id,
        delivery_id=a_order.delivery.id,
        notes="Paid part at the door",
        manual_allocations=[{"payment_id": a_payment_id, "amount": Decimal("10000")}],
        allocation_mode="manual",
    )
    assert pg_db.session.get(Payment, a_payment_id).amount_collected == 10000
    b_stop = _cash_stop_at_the_door(pg_db, driver, the_trip, water, customer, bottles=3)
    b_stop_id, b_order_id = b_stop.id, b_stop.order_id
    headers = admin_bearer(admin)
    taps = {
        "cash_edit": lambda client: client.post(
            f"/api/v1/admin/orders/{a_order_id}/collected-cash",
            json={"new_amount": 40000, "reason": "Driver collected 40 000"},
            headers=headers,
        ),
        "delivered": _cash_delivered(driver, b_stop_id, 45000),
    }
    second = "delivered" if first == "cash_edit" else "cash_edit"

    answers = _in_order(
        first,
        _hold_after_first_order_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("cash_edit", "delivered"),
    )

    (edit_status, edit_body), (delivered_status, delivered_body) = answers["cash_edit"], answers["delivered"]
    assert edit_status == 200, edit_body
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    payments = [
        pg_db.session.get(Payment, a_payment_id),
        pg_db.session.get(Payment, c_payment_id),
        Payment.query.filter_by(order_id=b_order_id).one(),
    ]
    # 40 000 + 45 000 against 30 000 + 30 000 + 45 000 owed: all of it allocated, none left as credit.
    assert sum((p.amount_collected for p in payments), Decimal("0.00")) == 85000
    assert all(0 <= p.amount_collected <= p.amount for p in payments)
    _projections_agree([a_order_id, b_order_id, c_order_id])
    _cash_conserved()


@pytest.mark.parametrize("first", ["click", "delivered"])
def test_a_late_click_debit_credited_onto_a_debt_and_a_delivered_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Aziza's Click order X (20 000) was cancelled; a genuine Click debit for it arrives late
    (`POST /payments/webhook/click`, COMPLETE): the 20 000 is credited as a BACKFILL collection, which pays her open
    debts oldest first (owner rule 1, 2026-12-02), writing their Order rows. Dilshod meanwhile taps Delivered at her
    door with order B (45 000). The COMPLETE takes her debts' Order rows before X's Payment row (X's own row stays
    after its Payment, as on every gateway writer of the rail), and the Delivered takes A's with B's: the second waits
    for the first. Both finish, her 65 000 is booked once, and the end is the same in both orders:
    * [click] first: the Click 20 000 part-pays A (30 000), then Dilshod's 45 000 pays A's last 10 000 and 35 000 of B;
    * [delivered] first: Dilshod's 45 000 pays A in full and 15 000 of B, then the Click 20 000 pays B on to 35 000.
    The last money on A is always Dilshod's banknotes, so he is A's collector (rule 7: real cash keeps its collector;
    gateway money names nobody), and his trip cash rose by exactly the 45 000 he took."""
    from tests.integration.fake_gateways import (
        TEST_CLICK_SHOP_SECRET_KEY,
        apply_test_provider_secrets,
        make_click_webhook_form,
    )
    from tests.integration.payment_builders import seed_click_payment
    from business_app.services.notification_service import NotificationService
    from business_app.services.payment_service import PaymentService

    _redis()  # the webhook's replay guard
    apply_test_provider_secrets(pg_app)
    monkeypatch.setattr(PaymentService, "queue_click_fiscalization", lambda self, payment_id: None)
    monkeypatch.setattr(NotificationService, "send_notification", lambda *a, **k: None)
    driver, the_trip = _drivers_trip(pg_db, "+998901441501", delivered=2)
    driver_id = driver.id
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901441502")
    a_order_id, _a_line, a_payment_id = _open_cod_debt(
        pg_db, driver, the_trip, water, customer, bottles=2, delivered_at=_an_hour_ago()
    )
    x_order = order_with_lines(
        pg_db, customer, [(water, 2)], status=OrderStatus.CANCELLED, payment_method=PaymentMethod.CLICK
    )
    x_order.total_amount = Decimal("20000")
    x_payment = seed_click_payment(pg_db, x_order, "PAY_CLICK_LATE")
    x_payment.amount = Decimal("20000")
    x_payment.status = PaymentStatus.CANCELLED
    x_payment.failure_reason = "Auto-cancelled: gateway status unknown past timeout"
    pg_db.session.commit()
    form = make_click_webhook_form(
        action="1",
        click_trans_id="944001",
        merchant_trans_id=x_order.order_number,
        amount="20000",
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        merchant_prepare_id=str(x_payment.id),
        click_paydoc_id="778441",
    )
    b_stop = _cash_stop_at_the_door(pg_db, driver, the_trip, water, customer, bottles=3)
    b_stop_id, b_order_id = b_stop.id, b_stop.order_id
    # The amounts the end state below is pinned on: A owes 30 000, B is 45 000.
    a_amount = pg_db.session.get(Payment, a_payment_id).amount
    assert (a_amount, Payment.query.filter_by(order_id=b_order_id).one().amount) == (
        Decimal("30000.00"),
        Decimal("45000.00"),
    )
    trip_cash_before = _trip_cash(driver_id)
    taps = {
        "click": lambda client: client.post(
            "/api/v1/payments/webhook/click", data=form, content_type="application/x-www-form-urlencoded"
        ),
        "delivered": _cash_delivered(driver, b_stop_id, 45000),
    }
    second = "delivered" if first == "click" else "click"

    answers = _in_order(
        first,
        _hold_after_first_order_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("click", "delivered"),
    )

    (click_status, click_body), (delivered_status, delivered_body) = answers["click"], answers["delivered"]
    assert (click_status, click_body["error"]) == (200, -4), click_body
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    assert CashCollectionEvent.query.filter_by(idempotency_key="click-late-debit:944001").count() == 1
    a_payment = pg_db.session.get(Payment, a_payment_id)
    b_payment = Payment.query.filter_by(order_id=b_order_id).one()
    late = CashCollectionEvent.query.filter_by(idempotency_key="click-late-debit:944001").one()
    reserved = sum(
        (
            a.allocated_amount
            for a in CashCollectionAllocation.query.filter(
                CashCollectionAllocation.cash_collection_event_id == late.id,
                CashCollectionAllocation.reversed_at.is_(None),
                CashCollectionAllocation.allocation_mode == "prepaid_reservation",
            )
        ),
        Decimal("0.00"),
    )
    assert (
        a_payment.status,
        a_payment.amount_collected,
        a_payment.collected_by,
        a_payment.settled_from_balance,
    ) == (PaymentStatus.COMPLETED, Decimal("30000.00"), driver_id, False)
    assert (b_payment.status, b_payment.amount_collected) == (PaymentStatus.PARTIALLY_PAID, Decimal("35000.00"))
    assert (late.unapplied_amount, reserved) == (Decimal("0.00"), Decimal("0.00"))
    assert _trip_cash(driver_id) - trip_cash_before == Decimal("45000.00")
    _projections_agree([a_order_id, b_order_id])
    _cash_conserved()


# --------------------------------------------------------------------------- #
# A trip open on a van and the outgoing driver's Delivered
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["delivered", "open"])
def test_a_trip_open_and_the_outgoing_drivers_delivered_never_book_into_the_new_period(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Aziz closed his trip on the van: he still answers for its 3 pumps, and he is at a door with one of them. Bobur
    opens his trip on the van at the depot, counting what he finds, while Aziz taps Delivered. The open takes every
    accessory row and then the DeliveryPerson rows; the Delivered takes its Delivery, Order and product rows before it
    writes Aziz's DeliveryPerson row. So they queue on the pump's row and never deadlock, and the booking names Aziz:

    * Delivered first: it books the pump off the van in Aziz's period; the open then counts the 2 left (expected 2).
    * Open first: Aziz's stop is under way with a pump, so the open is refused `stop_under_way`; the Delivered books
      in Aziz's period."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004401")
    bobur = trip_driver(pg_db, "Bobur", telegram_id="900004402")
    aziz_id, bobur_id = aziz.id, bobur.id
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van = make_van(pg_db)
    van_id = van.id
    trip_on_van(pg_db, aziz, van, status="closed")
    put_on_van(pg_db, van, pump, 3)
    delivery_id, order_id, address_id = _at_the_door(pg_db, aziz, [(pump, 1)])
    taps = {
        "delivered": _bot_delivered(aziz, delivery_id, address_id, PUMP_PRICE),
        "open": _opens_on(bobur, van_id, counted=[(pump_id, 2 if first == "delivered" else 3)]),
    }
    second = "open" if first == "delivered" else "delivered"

    answers = _in_order(
        first,
        _hold_after_first_product_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("delivered", "open"),
    )

    (delivered_status, delivered_body), open_answer = answers["delivered"], answers["open"]
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    assert _deliveries(order_id) == [(van_id, aziz_id, aziz_id, 1)]
    if first == "delivered":
        assert open_answer[0] == 201, open_answer[1]
        trip_id = open_answer[1]["data"]["id"]
        assert _handover_lines(trip_id) == [(2, 2)]
        assert StockCase.query.count() == 0
    else:
        _open_blocked(open_answer, "stop_under_way")
        assert DriverBottleSession.query.filter_by(driver_user_id=bobur_id).count() == 0
    assert _on_van(van_id, pump_id) == 2


# --------------------------------------------------------------------------- #
# A join and the joiner's booking
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["delivered", "join"])
def test_a_join_and_the_joiners_booking_name_the_van_read(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Bobur answers for van 2 (his trip on it closed, 2 pumps on board) and is at a door with a pump. Aziz, on his
    open trip on van 1 (2 pumps), approves Bobur's join while Bobur taps Delivered. A join locks Bobur's DeliveryPerson
    row and the trip, never a product row, so it is not guarded against the booking (spec §6.12): the booking reads
    `vehicle_for` once, and its movement names the van of that moment.

    * Delivered first (held after the booking, Bobur's DeliveryPerson row written): the join waits for it; the pump
      left van 2, and Bobur is on Aziz's trip afterwards.
    * Join first (held after its rules): the Delivered waits on Bobur's row, then reads him on Aziz's trip: the pump
      leaves van 1."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004411")
    bobur = trip_driver(pg_db, "Bobur", telegram_id="900004412")
    aziz_id, bobur_id = aziz.id, bobur.id
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van_1, van_2 = make_van(pg_db), make_van(pg_db, "Labo", "01B456CD")
    van_1_id, van_2_id = van_1.id, van_2.id
    aziz_trip_id = trip_on_van(pg_db, aziz, van_1).id
    put_on_van(pg_db, van_1, pump, 2)
    trip_on_van(pg_db, bobur, van_2, status="closed")
    put_on_van(pg_db, van_2, pump, 2)
    delivery_id, order_id, address_id = _at_the_door(pg_db, bobur, [(pump, 1)])
    taps = {
        "delivered": _bot_delivered(bobur, delivery_id, address_id, PUMP_PRICE),
        "join": _approves(aziz, aziz_trip_id, bobur_id),
    }
    second = "join" if first == "delivered" else "delivered"
    if first == "delivered":
        held = (VanStockBooking, "book_delivered")
    else:
        held = (BottleTrackingService, "_assert_can_join")

    answers = _in_order(
        first,
        double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            owner=held[0],
            held_method=held[1],
            first_tap=taps[first],
            second_tap=taps[second],
        ),
        ("delivered", "join"),
    )

    (delivered_status, delivered_body), (join_status, join_body) = answers["delivered"], answers["join"]
    assert delivered_status == 200, delivered_body
    assert join_status == 200, join_body
    pg_db.session.expire_all()
    assert [
        m.session_id
        for m in DriverSessionMembership.query.filter_by(
            member_driver_id=bobur_id, status=DriverSessionMembershipStatus.ACTIVE
        )
    ] == [aziz_trip_id]
    if first == "delivered":
        assert _deliveries(order_id) == [(van_2_id, bobur_id, bobur_id, 1)]
        assert (_on_van(van_1_id, pump_id), _on_van(van_2_id, pump_id)) == (2, 1)
    else:
        assert _deliveries(order_id) == [(van_1_id, aziz_id, bobur_id, 1)]
        assert (_on_van(van_1_id, pump_id), _on_van(van_2_id, pump_id)) == (1, 2)


# --------------------------------------------------------------------------- #
# Delivered and a count of the same van
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["delivered", "count"])
def test_a_delivered_and_a_count_of_the_same_van_expect_before_or_after(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """The van holds 3 pumps; Aziz is at a door with an order of one and taps Delivered while a manager counts the van.
    The count reads its expected figure, and whether a stop of the van's drivers is under way, under every accessory's
    row lock, the lock the Delivered holds while it books. So the count never reads a figure between the two:

    * Delivered first: the count waits, then expects the 2 left (and opens no case: the shelf matches);
    * count first: it reads Aziz's stop still under way with a pump (the unit not yet handed over) and is refused
      `stop_under_way`, before any expected figure is read; the Delivered then books the pump."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004421")
    aziz_id = aziz.id
    _manager, manager_headers = _office(pg_db, "+998901440402", UserRole.MANAGER)
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van = make_van(pg_db)
    van_id = van.id
    trip_on_van(pg_db, aziz, van, status="closed")
    put_on_van(pg_db, van, pump, 3)
    delivery_id, order_id, address_id = _at_the_door(pg_db, aziz, [(pump, 1)])
    taps = {
        "delivered": _bot_delivered(aziz, delivery_id, address_id, PUMP_PRICE),
        "count": _counts(manager_headers, van_id, [(pump_id, 2 if first == "delivered" else 3)]),
    }
    second = "count" if first == "delivered" else "delivered"

    answers = _in_order(
        first,
        _hold_after_first_product_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("delivered", "count"),
    )

    (delivered_status, delivered_body), (count_status, count_body) = answers["delivered"], answers["count"]
    assert delivered_status == 200, delivered_body
    if first == "delivered":
        assert count_status == 201, count_body
        assert [(line["expected"], line["counted"]) for line in count_body["data"]["lines"]] == [(2, 2)]
    else:
        _blocked(answers["count"], "stop_under_way")
    pg_db.session.expire_all()
    assert _deliveries(order_id) == [(van_id, aziz_id, aziz_id, 1)]
    assert StockCase.query.count() == 0
    assert _on_van(van_id, pump_id) == 2


# --------------------------------------------------------------------------- #
# Two loads for the last warehouse unit
# --------------------------------------------------------------------------- #


def test_two_loads_for_the_last_warehouse_unit_one_is_refused(pg_app, pg_db, monkeypatch, enqueued):  # noqa: F811
    """One pump is left in the warehouse. Two managers each count a van (empty, as recorded) and load the pump onto it
    at once. Each load locks every accessory row before it reads the warehouse: the second waits, reads 0 and is
    refused `warehouse_short`."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004431")
    bobur = trip_driver(pg_db, "Bobur", telegram_id="900004432")
    _m1, first_headers = _office(pg_db, "+998901440501", UserRole.MANAGER)
    _m2, second_headers = _office(pg_db, "+998901440502", UserRole.MANAGER)
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van_1, van_2 = make_van(pg_db), make_van(pg_db, "Labo", "01B456CD")
    van_1_id, van_2_id = van_1.id, van_2.id
    trip_on_van(pg_db, aziz, van_1, status="closed")
    trip_on_van(pg_db, bobur, van_2, status="closed")
    _in_warehouse(first_headers, pump_id, 1)
    counts = []
    for headers, van_id in ((first_headers, van_1_id), (second_headers, van_2_id)):
        status, body = _now(_counts(headers, van_id, [(pump_id, 0)]))
        assert status == 201, body
        counts.append(body["data"]["id"])

    (first_status, first_body), second_answer = _hold_after_first_product_lock(
        pg_app,
        pg_db,
        monkeypatch,
        _loads(first_headers, van_1_id, counts[0], [(pump_id, 1)]),
        _loads(second_headers, van_2_id, counts[1], [(pump_id, 1)]),
    )

    assert first_status == 201, first_body
    _blocked(second_answer, "warehouse_short")
    assert second_answer[1]["details"]["product_id"] == pump_id
    pg_db.session.expire_all()
    assert (_in_the_warehouse(pump_id), _on_van(van_1_id, pump_id), _on_van(van_2_id, pump_id)) == (0, 1, 0)


# --------------------------------------------------------------------------- #
# A transfer send and a Delivered from the sending van
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["send", "delivered"])
def test_a_transfer_send_and_a_delivered_of_the_same_unit_one_is_refused(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Aziz answers for van 1, which holds one pump, and his order of it is at the door. He gives the pump to Bobur
    (van 2) while the office marks the order Delivered on the Orders page. Both lock every accessory row before they
    read the van, so the send reads the van's free units (the holding less the units promised to stops under way)
    either before the Delivered or after it: the unit is promised to the stop, then gone, and the send is refused
    `promised_to_stops` both ways; the Delivered books it. The unit leaves the van once."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004441")
    bobur = trip_driver(pg_db, "Bobur", telegram_id="900004442")
    aziz_id, bobur_id = aziz.id, bobur.id
    _admin_user, admin_headers = _office(pg_db, "+998901440601", UserRole.ADMIN)
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van_1, van_2 = make_van(pg_db), make_van(pg_db, "Labo", "01B456CD")
    van_1_id = van_1.id
    trip_on_van(pg_db, aziz, van_1, status="closed")
    put_on_van(pg_db, van_1, pump, 1)
    trip_on_van(pg_db, bobur, van_2, status="closed")
    _delivery_id, order_id, _address = _at_the_door(pg_db, aziz, [(pump, 1)])
    taps = {
        "send": _sends(aziz, bobur_id, [(pump_id, 1)]),
        "delivered": _orders_page_delivered(order_id, admin_headers),
    }
    second = "delivered" if first == "send" else "send"

    answers = _in_order(
        first,
        _hold_after_first_product_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("send", "delivered"),
    )

    delivered_status, delivered_body = answers["delivered"]
    _blocked(answers["send"], "promised_to_stops", "STOCK_TRANSFER_BLOCKED")
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    assert _deliveries(order_id) == [(van_1_id, aziz_id, aziz_id, 1)]
    assert _on_van(van_1_id, pump_id) == 0
    assert StockTransfer.query.count() == 0


# --------------------------------------------------------------------------- #
# A transfer answer and a count of the receiving van
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["answer", "count"])
def test_a_transfer_answer_and_a_count_of_the_receiving_van_serialize(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Aziz (van 1) sent Bobur 2 pumps; Bobur answers for van 2, which holds 1. Bobur counts the 2 he received while a
    manager counts van 2. Both lock every accessory row first: behind the answer the count expects the 3 now on van 2;
    ahead of it the count reads the transfer still pending and is refused `transfer_pending`, and the answer lands."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004451")
    bobur = trip_driver(pg_db, "Bobur", telegram_id="900004452")
    bobur_id = bobur.id
    _manager, manager_headers = _office(pg_db, "+998901440701", UserRole.MANAGER)
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van_1, van_2 = make_van(pg_db), make_van(pg_db, "Labo", "01B456CD")
    van_1_id, van_2_id = van_1.id, van_2.id
    trip_on_van(pg_db, aziz, van_1, status="closed")
    put_on_van(pg_db, van_1, pump, 2)
    trip_on_van(pg_db, bobur, van_2, status="closed")
    put_on_van(pg_db, van_2, pump, 1)
    status, body = _now(_sends(aziz, bobur_id, [(pump_id, 2)]))
    assert status == 201, body
    transfer_id = body["data"]["id"]
    taps = {
        "answer": _answers(bobur, transfer_id, [(pump_id, 2)]),
        "count": _counts(manager_headers, van_2_id, [(pump_id, 3 if first == "answer" else 1)]),
    }
    second = "count" if first == "answer" else "answer"

    answers = _in_order(
        first,
        _hold_after_first_product_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("answer", "count"),
    )

    (answer_status, answer_body), (count_status, count_body) = answers["answer"], answers["count"]
    assert answer_status == 200, answer_body
    assert answer_body["data"]["status"] == "received"
    if first == "answer":
        assert count_status == 201, count_body
        assert [(line["expected"], line["counted"]) for line in count_body["data"]["lines"]] == [(3, 3)]
    else:
        _blocked(answers["count"], "transfer_pending")
    pg_db.session.expire_all()
    assert (_on_van(van_1_id, pump_id), _on_van(van_2_id, pump_id)) == (0, 3)
    assert StockCase.query.count() == 0


# --------------------------------------------------------------------------- #
# The office settles what a driver has not answered (spec 2026-12-16 §5.4)
# --------------------------------------------------------------------------- #


def _stale(answer):
    status, body = answer
    assert (status, body.get("error_code")) == (409, "STOCK_ANSWER_STALE"), body


@pytest.mark.parametrize("first", ["close", "disagree"])
def test_a_close_and_a_drivers_disagree_of_one_count_one_wins(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """A count found 2 of the 3 pumps on Aziz's van and he has not answered. The manager closes it without an answer
    while Aziz taps Disagree. Both decide under the count's row: the second reads the first's outcome and is stale.
    Behind a Disagree the case is superseded and its unit is back on the van; behind a close nothing moved."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004461")
    _manager, manager_headers = _office(pg_db, "+998901440711", UserRole.MANAGER)
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van = make_van(pg_db)
    van_id = van.id
    trip_on_van(pg_db, aziz, van, status="closed")
    put_on_van(pg_db, van, pump, 3)
    status, body = _now(_counts(manager_headers, van_id, [(pump_id, 2)]))
    assert status == 201, body
    count_id = body["data"]["id"]
    aziz_headers = bearer(aziz)
    taps = {
        "close": lambda client: client.post(
            f"{COUNTS}/{count_id}/close-answer", json={"reason": "Aziz left the company"}, headers=manager_headers
        ),
        "disagree": lambda client: client.post(
            f"/api/v1/staff/stock/counts/{count_id}/answer", json={"answer": "disagree"}, headers=aziz_headers
        ),
    }
    second = "disagree" if first == "close" else "close"

    won, lost = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StockCounts,
        held_method="_lock_count",
        first_tap=taps[first],
        second_tap=taps[second],
    )

    assert won[0] == 200, won[1]
    _stale(lost)
    pg_db.session.expire_all()
    count, case = pg_db.session.get(StockCount, count_id), StockCase.query.one()
    moved_back = StockMovement.query.filter_by(case_id=case.id, movement_type="from_case").count()
    if first == "close":
        assert (count.answer, count.recount_pending, count.answer_closed_reason) == (
            None,
            False,
            "Aziz left the company",
        )
        assert (case.status, moved_back, _on_van(van_id, pump_id)) == ("open", 0, 2)
    else:
        assert (count.answer, count.recount_pending, count.answer_closed_at) == ("disagreed", True, None)
        assert (case.status, moved_back, _on_van(van_id, pump_id)) == ("superseded", 1, 3)


def test_two_office_cancels_of_one_transfer_move_the_units_once(pg_app, pg_db, monkeypatch, enqueued):  # noqa: F811
    """Aziz sent Bobur 2 of his 3 pumps. Two managers press Cancel transfer at the same moment: the units go back to
    Aziz's van once, under the first one's name, and the second is told it is already closed."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004471")
    bobur = trip_driver(pg_db, "Bobur", telegram_id="900004472")
    first_manager, first_headers = _office(pg_db, "+998901440721", UserRole.MANAGER)
    _second_manager, second_headers = _office(pg_db, "+998901440722", UserRole.MANAGER)
    first_manager_id = first_manager.id
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van_1, van_2 = make_van(pg_db), make_van(pg_db, "Labo", "01B456CD")
    van_1_id = van_1.id
    trip_on_van(pg_db, aziz, van_1, status="closed")
    put_on_van(pg_db, van_1, pump, 3)
    trip_on_van(pg_db, bobur, van_2, status="closed")
    status, body = _now(_sends(aziz, bobur.id, [(pump_id, 2)]))
    assert status == 201, body
    transfer_id = body["data"]["id"]

    def cancels(headers, reason):
        return lambda client: client.post(
            f"{VAN_STOCK}/transfers/{transfer_id}/cancel", json={"reason": reason}, headers=headers
        )

    won, lost = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=transfers_module,
        held_method="_lock_transfer",
        first_tap=cancels(first_headers, "The first reason"),
        second_tap=cancels(second_headers, "The second reason"),
    )

    assert won[0] == 200, won[1]
    _stale(lost)
    pg_db.session.expire_all()
    transfer = pg_db.session.get(StockTransfer, transfer_id)
    assert (transfer.status, transfer.cancelled_by_user_id, transfer.cancel_reason) == (
        "cancelled",
        first_manager_id,
        "The first reason",
    )
    [back] = StockMovement.query.filter_by(transfer_id=transfer_id, movement_type="transfer_return").all()
    assert (back.quantity, back.actor_user_id, _on_van(van_1_id, pump_id)) == (2, first_manager_id, 3)


# --------------------------------------------------------------------------- #
# The owner's close and a co-driver's On the way tap with an accessory
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["close", "tap"])
@pytest.mark.parametrize("stop", ["bottles_and_pump", "pump_only"])
def test_the_owners_close_and_a_co_drivers_on_the_way_tap_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, stop, first  # noqa: F811
):
    """Aziz owns the trip on the van and Bobur rides with him; Aziz's user id is the higher (§6.18(b)). Bobur taps On
    the way for a stop holding a pump (with 2 bottles of 18.9 L, or the pump alone) while Aziz closes the trip. Both
    take the crew's DeliveryPerson rows in one user-id-ordered statement before anything else: no deadlock, and

    * close first: the close finishes (no stop under way yet) and the tap goes through behind it;
    * tap first: the close waits, then reads Bobur's stop under way and is refused
      `BOTTLE_SESSION_CREW_STOCK_UNDER_WAY`; the trip stays open."""
    bobur = trip_driver(pg_db, "Bobur", telegram_id="900004461")
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004462")
    assert aziz.id > bobur.id
    aziz_id, bobur_id = aziz.id, bobur.id
    pump = make_accessory(pg_db)
    van = make_van(pg_db)
    the_trip = trip(pg_db, aziz, bottles=LOADED)
    the_trip.vehicle_id = van.id
    pg_db.session.add(
        DriverSessionMembership(
            session_id=the_trip.id,
            session_owner_id=aziz_id,
            member_driver_id=bobur_id,
            status=DriverSessionMembershipStatus.ACTIVE,
        )
    )
    pg_db.session.commit()
    trip_id = the_trip.id
    put_on_van(pg_db, van, pump, 2)
    lines = [(_water(pg_db), 2), (pump, 1)] if stop == "bottles_and_pump" else [(pump, 1)]
    delivery_id, _order_id, _address = _stop_of(
        pg_db, bobur, lines, delivery_status=DeliveryStatus.PICKED_UP, order_status=OrderStatus.OUT_FOR_DELIVERY
    )
    taps = {"close": _closes(aziz, LOADED), "tap": _taps(bobur, delivery_id, "in_transit")}
    second = "tap" if first == "close" else "close"

    answers = _in_order(
        first,
        _hold_after_first_delivery_person_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("close", "tap"),
    )

    (close_status, close_body), (tap_status, tap_body) = answers["close"], answers["tap"]
    assert tap_status == 200, tap_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Delivery, delivery_id).status == DeliveryStatus.IN_TRANSIT
    trip_status = pg_db.session.get(DriverBottleSession, trip_id).status
    if first == "close":
        assert close_status == 200, close_body
        assert trip_status == DriverBottleSessionStatus.CLOSED
    else:
        assert close_status == 409, close_body
        assert close_body["error_code"] == "BOTTLE_SESSION_CREW_STOCK_UNDER_WAY"
        assert trip_status == DriverBottleSessionStatus.OPEN


# --------------------------------------------------------------------------- #
# A trip open and the outgoing driver's accessory stop moving into On the way
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["open", "tap"])
def test_a_trip_open_and_the_outgoing_drivers_on_the_way_tap_serialize(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Aziz closed his trip on the van and still answers for its 2 pumps; he has picked up an order of one. Bobur opens
    his trip on the van while Aziz taps On the way. The open locks Aziz's DeliveryPerson row (the van's accountable
    driver) with its own; the tap of a stop holding an accessory locks Aziz's row too. One waits for the other:

    * open first: the open takes the van (no stop under way yet) and the tap goes through behind it;
    * tap first: the open waits, then reads Aziz's stop under way and is refused `stop_under_way`."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004471")
    bobur = trip_driver(pg_db, "Bobur", telegram_id="900004472")
    bobur_id = bobur.id
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van = make_van(pg_db)
    van_id = van.id
    trip_on_van(pg_db, aziz, van, status="closed")
    put_on_van(pg_db, van, pump, 2)
    delivery_id, _order_id, _address = _stop_of(
        pg_db, aziz, [(pump, 1)], delivery_status=DeliveryStatus.PICKED_UP, order_status=OrderStatus.OUT_FOR_DELIVERY
    )
    taps = {"open": _opens_on(bobur, van_id, counted=[(pump_id, 2)]), "tap": _taps(aziz, delivery_id, "in_transit")}
    second = "tap" if first == "open" else "open"

    answers = _in_order(
        first,
        _hold_after_first_delivery_person_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("open", "tap"),
    )

    open_answer, (tap_status, tap_body) = answers["open"], answers["tap"]
    assert tap_status == 200, tap_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Delivery, delivery_id).status == DeliveryStatus.IN_TRANSIT
    if first == "open":
        assert open_answer[0] == 201, open_answer[1]
        assert _handover_lines(open_answer[1]["data"]["id"]) == [(2, 2)]
    else:
        _open_blocked(open_answer, "stop_under_way")
        assert DriverBottleSession.query.filter_by(driver_user_id=bobur_id).count() == 0


# --------------------------------------------------------------------------- #
# A trip open and a transfer answer to the outgoing driver
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["answer", "open"])
def test_a_trip_open_and_a_transfer_answer_to_the_outgoing_driver_serialize(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Aziz closed his trip on van 1 (1 pump on board) and still answers for it; Kamol (van 2) sent him 2 pumps. Aziz
    counts the 2 he received while Bobur opens his trip on van 1. Both lock every accessory row first:

    * answer first: the 2 land on van 1; the open, behind it, counts the 3 there (expected 3);
    * open first: the open reads the transfer to van 1's driver still pending and is refused `transfer_pending`; the
      answer then lands the 2 on van 1."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004481")
    bobur = trip_driver(pg_db, "Bobur", telegram_id="900004482")
    kamol = trip_driver(pg_db, "Kamol", telegram_id="900004483")
    aziz_id, bobur_id = aziz.id, bobur.id
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van_1, van_2 = make_van(pg_db), make_van(pg_db, "Labo", "01B456CD")
    van_1_id = van_1.id
    trip_on_van(pg_db, aziz, van_1, status="closed")
    put_on_van(pg_db, van_1, pump, 1)
    trip_on_van(pg_db, kamol, van_2, status="closed")
    put_on_van(pg_db, van_2, pump, 2)
    status, body = _now(_sends(kamol, aziz_id, [(pump_id, 2)]))
    assert status == 201, body
    transfer_id = body["data"]["id"]
    taps = {
        "answer": _answers(aziz, transfer_id, [(pump_id, 2)]),
        "open": _opens_on(bobur, van_1_id, counted=[(pump_id, 3 if first == "answer" else 1)]),
    }
    second = "open" if first == "answer" else "answer"

    answers = _in_order(
        first,
        _hold_after_first_product_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("answer", "open"),
    )

    (answer_status, answer_body), open_answer = answers["answer"], answers["open"]
    assert answer_status == 200, answer_body
    assert answer_body["data"]["status"] == "received"
    pg_db.session.expire_all()
    if first == "answer":
        assert open_answer[0] == 201, open_answer[1]
        assert _handover_lines(open_answer[1]["data"]["id"]) == [(3, 3)]
    else:
        _open_blocked(open_answer, "transfer_pending")
        assert DriverBottleSession.query.filter_by(driver_user_id=bobur_id).count() == 0
    assert _on_van(van_1_id, pump_id) == 3
    assert StockCase.query.count() == 0


# --------------------------------------------------------------------------- #
# A trip open and a load
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["load", "open"])
def test_a_trip_open_and_a_load_serialize(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Aziz closed his trip on the van (1 pump on board) and still answers for it. A manager counted the van (1, as
    recorded) and loads 2 more while Bobur opens his trip on it. Both lock every accessory row first:

    * load first: the open, behind it, counts the 3 now on board (expected 3);
    * open first: Bobur answers for the van now, so the load, behind the open, is refused `handover_after_count`."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900004491")
    bobur = trip_driver(pg_db, "Bobur", telegram_id="900004492")
    _manager, manager_headers = _office(pg_db, "+998901440901", UserRole.MANAGER)
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van = make_van(pg_db)
    van_id = van.id
    trip_on_van(pg_db, aziz, van, status="closed")
    put_on_van(pg_db, van, pump, 1)
    _in_warehouse(manager_headers, pump_id, 2)
    status, body = _now(_counts(manager_headers, van_id, [(pump_id, 1)]))
    assert status == 201, body
    count_id = body["data"]["id"]
    taps = {
        "load": _loads(manager_headers, van_id, count_id, [(pump_id, 2)]),
        "open": _opens_on(bobur, van_id, counted=[(pump_id, 3 if first == "load" else 1)]),
    }
    second = "open" if first == "load" else "load"

    answers = _in_order(
        first,
        _hold_after_first_product_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("load", "open"),
    )

    load_answer, open_answer = answers["load"], answers["open"]
    assert open_answer[0] == 201, open_answer[1]
    pg_db.session.expire_all()
    if first == "load":
        assert load_answer[0] == 201, load_answer[1]
        assert _handover_lines(open_answer[1]["data"]["id"]) == [(3, 3)]
        assert (_in_the_warehouse(pump_id), _on_van(van_id, pump_id)) == (0, 3)
    else:
        _blocked(load_answer, "handover_after_count")
        assert _handover_lines(open_answer[1]["data"]["id"]) == [(1, 1)]
        assert (_in_the_warehouse(pump_id), _on_van(van_id, pump_id)) == (2, 1)
    assert StockCase.query.count() == 0


# --------------------------------------------------------------------------- #
# A trip open on a van and a 10 L setting change
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "first, counted_before, tick",
    [("save", False, True), ("open", False, True), ("open", True, False)],
    ids=["save-first-tick", "open-first-tick", "open-first-untick"],
)
def test_a_setting_change_and_a_trip_open_on_a_van_serialize(
    pg_app, pg_db, monkeypatch, enqueued, first, counted_before, tick  # noqa: F811
):
    """Dilshod opens his trip on the van (10 x 18.9 L, plus 4 x 10 L when the Load screen offered it; a pump exists,
    so the open first locks its row, then his DeliveryPerson row, then the trips table) while an admin ticks or unticks
    10 L's "counted on the bottle trip". The save locks the 10 L row, then the trips table in SHARE mode: they meet only
    on the trips table, in the new lock order, and whichever is second waits and reads what the first committed."""
    admin = make_user(pg_db, "+998901441001", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver = trip_driver(pg_db, "Dilshod", telegram_id="900004501")
    driver_id = driver.id
    make_accessory(pg_db)
    van_id = make_van(pg_db).id
    big_id = _water(pg_db).id
    small_id = ten_litre(pg_db, trip_category(pg_db), counted=counted_before).id
    lines = [(big_id, LOADED)] + ([(small_id, 4)] if counted_before else [])
    body = {
        "lines": [{"product_id": p, "quantity": n} for p, n in lines],
        "vehicle_id": van_id,
        "handover_lines": None,
    }
    headers = bearer(driver)

    def opens(client):
        return client.post(OPEN_TRIP, json=body, headers=headers)

    def saves(client):
        """What Products.js sends when the admin saves the ticked or unticked box."""
        return client.put(
            ADMIN_PRODUCT.format(small_id), json={"counted_on_bottle_trip": tick}, headers=admin_bearer(admin)
        )

    (first_status, first_body), (second_status, second_body) = _held_at_the_trips_table_lock(
        pg_app,
        pg_db,
        monkeypatch,
        held_mode="SHARE" if first == "save" else "ROW EXCLUSIVE",
        first_tap=saves if first == "save" else opens,
        second_tap=opens if first == "save" else saves,
    )
    (open_status, open_body), (save_status, save_body) = (
        ((second_status, second_body), (first_status, first_body))
        if first == "save"
        else ((first_status, first_body), (second_status, second_body))
    )

    assert open_status == 201, open_body
    assert open_body["data"]["vehicle"]["id"] == van_id
    pg_db.session.expire_all()
    (opened,) = DriverBottleSession.query.filter_by(driver_user_id=driver_id).all()
    assert opened.vehicle_id == van_id
    if first == "save":
        assert save_status == 200, save_body
        assert [(u["product_id"], u["loaded"]) for u in open_body["data"]["units"]] == [(small_id, 0)]
    else:
        assert save_status == 409, save_body
        assert save_body["error_code"] == "TRIP_UNIT_SETTING_BLOCKED"
        expected_units = [(small_id, 4)] if counted_before else []
        assert [(u["product_id"], u["loaded"]) for u in open_body["data"]["units"]] == expected_units
        assert pg_db.session.get(Product, small_id).counted_on_bottle_trip is counted_before


# --------------------------------------------------------------------------- #
# An edit adding a pump to order A while A's own Delivered runs
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["edit", "delivered"])
@pytest.mark.parametrize("path", ["staff", "orders_page"])
def test_an_edit_adding_a_pump_and_the_orders_own_delivered_book_what_committed(
    pg_app, pg_db, monkeypatch, enqueued, path, first  # noqa: F811
):
    """Dilshod is at a cash door with order A (2 bottles of 18.9 L) on his trip on the van (2 pumps). The customer
    phoned for a 3rd bottle and a pump, and the office applies that edit while A is marked Delivered: by Dilshod's tap
    (staff) or on the Orders page. Every Delivered takes the order's Delivery row, then its Order row, then its product
    rows; the edit takes the Order row, then the rows it changes. No deadlock, and the booking covers exactly the lines
    that committed:

    * edit first: the Delivered waits on the Order row, re-reads the lines and books 3 bottles (trip, ledger, stock)
      and the pump off the van;
    * Delivered first: it books 2 bottles and no pump; the edit, behind it, finds the order delivered and is refused
      (`accessory_after_delivery`: no pump is added to a delivered order)."""
    admin = make_user(pg_db, "+998901441109", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, the_trip = _drivers_trip(pg_db, "+998901441101", delivered=0)
    driver_id, trip_id = driver.id, the_trip.id
    water = _water(pg_db)
    water_id = water.id
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van_id = _trip_on_a_van_with(pg_db, the_trip, pump, 2)
    stop = _cash_stop_at_the_door(pg_db, driver, the_trip, water, _customer(pg_db, "+998901441102"), bottles=2)
    stop_id, order_id, line_id = stop.id, stop.order_id, stop.order.order_items[0].id
    edits = _admin_edits(admin, order_id, [(line_id, water_id, 3), (None, pump_id, 1)], "Customer phoned for more")
    if path == "staff":
        delivers = _cash_delivered(driver, stop_id, 45000 + int(PUMP_PRICE) if first == "edit" else 30000)
    else:
        delivers = _orders_page_delivered(order_id, admin_bearer(admin))
    taps = {"edit": edits, "delivered": delivers}
    second = "delivered" if first == "edit" else "edit"

    answers = _in_order(
        first,
        _hold_after_first_product_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("edit", "delivered"),
    )

    (edit_status, edit_body), (delivered_status, delivered_body) = answers["edit"], answers["delivered"]
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, order_id).status == OrderStatus.DELIVERED
    bottles = 3 if first == "edit" else 2
    assert pg_db.session.get(DriverBottleSession, trip_id).bottles_delivered == bottles
    assert pg_db.session.get(Product, water_id).stock_quantity == 100 - bottles
    assert [float(row.quantity) for row in BottleLedger.query.filter_by(order_id=order_id)] == [float(bottles)]
    if first == "edit":
        assert edit_status == 200, edit_body
        assert _deliveries(order_id) == [(van_id, driver_id, driver_id, 1)]
        assert _on_van(van_id, pump_id) == 1
    else:
        assert edit_status == 400, edit_body
        assert "accessory_after_delivery" in str(edit_body)
        assert _deliveries(order_id) == []
        assert _on_van(van_id, pump_id) == 2
        lines = sorted((i.product_id, i.quantity) for i in pg_db.session.get(Order, order_id).order_items)
        assert lines == [(water_id, 2)]


# --------------------------------------------------------------------------- #
# The rows a Delivered locks: a non-cash order with an accessory
# --------------------------------------------------------------------------- #


def _row_is_locked(pg_db, product_id) -> bool:
    """Whether another transaction holds a lock on the product's row that a stock writer's lock would wait for: a
    fresh connection asks `lock_product_rows`' own strength, NOWAIT."""
    with pg_db.engine.connect() as connection:
        try:
            connection.execute(
                text("SELECT id FROM products WHERE id = :id FOR NO KEY UPDATE NOWAIT"), {"id": product_id}
            )
        except OperationalError as exc:
            assert "could not obtain lock" in str(exc), exc
            return True
        finally:
            connection.rollback()
    return False


@pytest.mark.parametrize("method", ["click", "cash"])
def test_a_delivered_locks_the_accessory_rows_and_only_a_cash_orders_water(
    pg_app, pg_db, monkeypatch, enqueued, method  # noqa: F811
):
    """Dilshod taps Delivered at a door with 2 bottles and a pump. Held right after the Delivered's product step
    (`lock_rows_for_delivered`), the rows it holds are probed from another connection: the pump's always (the driver's
    hand-over books it); the water's only for a cash order, whose stock is taken at Delivered. A Click order's water
    stock was taken at CONFIRMED, so its row stays free for every other writer. The tap then finishes and books the
    pump."""
    driver, the_trip = _drivers_trip(pg_db, "+998901441201", delivered=0)
    driver_id = driver.id
    water = _water(pg_db)
    water_id = water.id
    pump = make_accessory(pg_db, cash_only=method == "cash")
    pump_id = pump.id
    van_id = _trip_on_a_van_with(pg_db, the_trip, pump, 1)
    payment_method = PaymentMethod.CLICK if method == "click" else PaymentMethod.CASH
    stop = _stop(
        pg_db,
        water,
        _customer(pg_db, "+998901441202"),
        bottles=2,
        status=DeliveryStatus.ARRIVED,
        driver=driver,
        trip=the_trip,
        payment_method=payment_method,
    )
    order = stop.order
    pg_db.session.add(
        OrderItem(order_id=order.id, product_id=pump_id, quantity=1, unit_price=PUMP_PRICE, total_price=PUMP_PRICE)
    )
    order.subtotal = order.total_amount = order.total_amount + PUMP_PRICE
    if method == "click":
        order.is_paid = True
        pg_db.session.add(
            Payment(
                order_id=order.id,
                user_id=order.user_id,
                payment_method=PaymentMethod.CLICK,
                amount=order.total_amount,
                amount_collected=order.total_amount,
                outstanding_amount=0,
                currency="UZS",
                status=PaymentStatus.COMPLETED,
                payment_id=f"PAY-CLICK-{order.id}",
            )
        )
    pg_db.session.commit()
    if method == "cash":
        _pending_cod_payment(pg_db, order)
    stop_id, order_id = stop.id, order.id
    total = int(order.total_amount)
    delivers = _cash_delivered(driver, stop_id, total if method == "cash" else 0)

    holds, release = threading.Event(), threading.Event()
    original = InventoryService.lock_rows_for_delivered

    def held(order_):
        original(order_)
        if threading.current_thread().name == "first" and not holds.is_set():
            holds.set()
            assert release.wait(timeout=30), "the test never released the Delivered"

    monkeypatch.setattr(InventoryService, "lock_rows_for_delivered", staticmethod(held))
    answers, errors = {}, []
    first = start_thread("first", pg_app, delivers, answers, errors, finally_set=holds)
    first.start()
    try:
        assert holds.wait(timeout=30), "the Delivered never reached its product step"
        assert errors == [], errors
        locked = {product_id: _row_is_locked(pg_db, product_id) for product_id in (pump_id, water_id)}
    finally:
        release.set()
        finish(first)

    assert errors == []
    assert locked == {pump_id: True, water_id: method == "cash"}
    status, body = answers["first"]
    assert status == 200, body
    pg_db.session.expire_all()
    assert _deliveries(order_id) == [(van_id, driver_id, driver_id, 1)]


# --------------------------------------------------------------------------- #
# Fix round 2: the ring-3 sweep never waits; every gateway writer takes the Order before its Payment
# --------------------------------------------------------------------------- #


def _runs_through_while_held(pg_app, pg_db, monkeypatch, *, owner, held_method, first_tap, second_tap):
    """Run `first_tap`, hold it right after its first `owner.<held_method>`, then run `second_tap` to its end while the
    first still holds its locks: the second must never wait on them (bounded: 20 s). Returns each tap's
    `(status, body)`."""
    first_holds, release_the_first = threading.Event(), threading.Event()
    original = getattr(owner, held_method)

    def held(*args, **kwargs):
        result = original(*args, **kwargs)
        if threading.current_thread().name == "first" and not first_holds.is_set():
            first_holds.set()
            assert release_the_first.wait(timeout=30), "the test never released the first tap"
        return result

    is_static = isinstance(inspect.getattr_static(owner, held_method), staticmethod)
    monkeypatch.setattr(owner, held_method, staticmethod(held) if is_static else held)
    answers, errors = {}, []
    first = start_thread("first", pg_app, first_tap, answers, errors, finally_set=first_holds)
    second = start_thread("second", pg_app, second_tap, answers, errors)
    first.start()
    try:
        assert first_holds.wait(timeout=30), "the first tap never reached its hold point"
        assert errors == [], errors
        second.start()
        second.join(timeout=20)
        assert not second.is_alive(), "the second tap waited on a lock the first holds"
    finally:
        release_the_first.set()
        finish(first, second)
    assert errors == []
    return answers["first"], answers["second"]


def _gateways(pg_app, monkeypatch):
    """The Click rail configured as production configures it; fiscalization and customer notices left out."""
    from business_app.services.notification_service import NotificationService
    from business_app.services.payment_service import PaymentService
    from tests.integration.fake_gateways import apply_test_provider_secrets

    _redis()  # the webhook's replay guard, the cancel's reservations
    apply_test_provider_secrets(pg_app)
    monkeypatch.setattr(PaymentService, "queue_click_fiscalization", lambda self, payment_id: None)
    monkeypatch.setattr(NotificationService, "send_notification", lambda *a, **k: None)


def _click_callback(order, payment, *, action, click_trans_id):
    """Click's PREPARE (`action` "0") or COMPLETE ("1") for the order, signed as Click signs it."""
    from tests.integration.fake_gateways import TEST_CLICK_SHOP_SECRET_KEY, make_click_webhook_form

    form = make_click_webhook_form(
        action=action,
        click_trans_id=click_trans_id,
        merchant_trans_id=order.order_number,
        amount=str(int(order.total_amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        merchant_prepare_id=str(payment.id) if action == "1" else None,
        click_paydoc_id=f"77{click_trans_id}",
    )
    return lambda client: client.post(
        "/api/v1/payments/webhook/click", data=form, content_type="application/x-www-form-urlencoded"
    )


def _unpaid_click_order(pg_db, customer, water, *, status=OrderStatus.PENDING):
    """An unpaid Click order of 2 bottles, its payment window open, its Click payment PENDING."""
    from tests.integration.payment_builders import seed_click_payment

    order = order_with_lines(pg_db, customer, [(water, 2)], status=status, payment_method=PaymentMethod.CLICK)
    order.online_payable_since = datetime.now(UTC)
    payment = seed_click_payment(pg_db, order, f"PAY_CLICK_{order.id}")
    pg_db.session.commit()
    return order, payment


@pytest.mark.parametrize("first", ["delivered", "collection"])
def test_a_surplus_collections_sweep_and_the_delivered_of_the_pending_order_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Aziza owes nothing; Dilshod is at her door with order Z (3 bottles, cash, 45 000, its payment pending) and taps
    Delivered with 45 000 while the office records 45 000 she paid in advance (a standalone meeting). The collection
    has nothing to pay, so its ring-3 sweep reserves the credit against her pending orders and, covered, settles Z: it
    writes Z's Payment and Z's Order row. The Delivered takes Z's Order row, then (later) its Payment.

    The sweep now takes Z's Payment AND Order rows SKIP LOCKED in one statement, so it never waits:
    * Delivered first (held after its product rows, Z's Order held): the collection runs to its end without waiting;
      the sweep skips Z, and the 45 000 stays her prepaid balance;
    * collection first (held inside the sweep, Z's rows held): the Delivered waits on Z's Order row, then finds Z
      settled by the reservation, and the 45 000 it collects becomes her prepaid balance."""
    admin = make_user(pg_db, "+998901441609", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, the_trip = _drivers_trip(pg_db, "+998901441601", delivered=0)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901441602")
    customer_id = customer.id
    z_stop = _cash_stop_at_the_door(pg_db, driver, the_trip, water, customer, bottles=3)
    z_stop_id, z_order_id = z_stop.id, z_stop.order_id
    collects = _office_collects("admin", admin, customer_id, None, 45000)
    delivers = _cash_delivered(driver, z_stop_id, 45000)

    if first == "delivered":
        (delivered_status, delivered_body), (collection_status, collection_body) = _runs_through_while_held(
            pg_app,
            pg_db,
            monkeypatch,
            owner=InventoryService,
            held_method="lock_product_rows",
            first_tap=delivers,
            second_tap=collects,
        )
    else:
        (collection_status, collection_body), (delivered_status, delivered_body) = double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            owner=CashCollectionService,
            held_method="reserve_customer_prepaid_credit_for_payment",
            first_tap=collects,
            second_tap=delivers,
        )

    assert collection_status == 201, collection_body
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    z_payment = Payment.query.filter_by(order_id=z_order_id).one()
    assert (z_payment.amount_collected, z_payment.status) == (45000, PaymentStatus.COMPLETED)
    assert pg_db.session.get(Order, z_order_id).status == OrderStatus.DELIVERED
    assert CashCollectionService().get_customer_prepaid_balance(customer_id) == 45000
    _projections_agree([z_order_id])
    _cash_conserved()


@pytest.mark.parametrize("first", ["complete", "delivered"])
@pytest.mark.parametrize("debt", ["no_debt", "debt_with_a_higher_id"])
def test_a_click_complete_and_the_cash_delivered_of_the_same_order_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, debt, first  # noqa: F811
):
    """Aziza's Click order X (2 bottles, 30 000) is out for delivery, its Click payment auto-cancelled; Dilshod is at
    her door and taps Delivered with the 30 000 she hands him (X settles as cash at the door) while her genuine Click
    debit arrives late (`POST /payments/webhook/click`, COMPLETE): Case C. With `debt_with_a_higher_id` she also owes
    order Y, delivered and unpaid, whose ids are higher than X's.

    Both take X's Order row (and her debts' rows) in one ascending statement before X's Payment row (THE lock order;
    the COMPLETE took its Payment first, and later left X out of its Order pre-lock): the second waits for the first,
    and neither deadlocks. Every sum is booked once, and each order's `is_paid` is its payment's."""
    _gateways(pg_app, monkeypatch)
    driver, the_trip = _drivers_trip(pg_db, "+998901441701", delivered=0)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901441702")
    x_stop = _stop(
        pg_db,
        water,
        customer,
        bottles=2,
        status=DeliveryStatus.ARRIVED,
        driver=driver,
        trip=the_trip,
        payment_method=PaymentMethod.CLICK,
    )
    x_order = x_stop.order
    from tests.integration.payment_builders import seed_click_payment

    x_payment = seed_click_payment(pg_db, x_order, "PAY_CLICK_X")
    x_payment.status = PaymentStatus.CANCELLED
    x_payment.failure_reason = "Auto-cancelled: gateway status unknown past timeout"
    pg_db.session.commit()
    x_stop_id, x_order_id = x_stop.id, x_order.id
    order_ids = [x_order_id]
    if debt == "debt_with_a_higher_id":
        y_order_id, _y_line, _y_payment = _open_cod_debt(
            pg_db, driver, the_trip, water, customer, bottles=1, delivered_at=_an_hour_ago()
        )
        assert y_order_id > x_order_id
        order_ids.append(y_order_id)
    taps = {
        "complete": _click_callback(x_order, x_payment, action="1", click_trans_id="945001"),
        "delivered": _cash_delivered(driver, x_stop_id, 30000),
    }
    second = "delivered" if first == "complete" else "complete"

    answers = _in_order(
        first,
        _hold_after_first_order_lock(pg_app, pg_db, monkeypatch, taps[first], taps[second]),
        ("complete", "delivered"),
    )

    (complete_status, complete_body), (delivered_status, delivered_body) = answers["complete"], answers["delivered"]
    assert complete_status == 200, complete_body
    assert complete_body["error"] in (0, -4), complete_body
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, x_order_id).status == OrderStatus.DELIVERED
    _projections_agree(order_ids)
    _cash_conserved()


@pytest.mark.parametrize("first", ["pay", "edit"])
def test_the_customers_pay_and_an_office_edit_of_the_same_order_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Aziza taps Pay on her unpaid Click order X (2 bottles, 30 000: `POST /orders/<id>/retry-payment`, the amount
    her screen showed) while the office edits X to 3 bottles. Pay takes X's Order row, then its Payment row (it took the
    Payment first); the edit takes X's Order row, then the product rows, then re-prices X's Payment. The second waits
    for the first on X's Order row:
    * Pay first: the link opens for 30 000, then the edit re-prices X to 45 000;
    * edit first: X is 45 000 when Pay reads it, so Pay is refused `STATE_CHANGED` (her screen showed 30 000)."""
    from business_app.services import payment_service as payment_service_module

    _gateways(pg_app, monkeypatch)
    admin = make_user(pg_db, "+998901441809", role=UserRole.ADMIN, user_type=UserType.STAFF)
    water = _water(pg_db)
    water_id = water.id
    customer = _customer(pg_db, "+998901441802")
    x_order, _x_payment = _unpaid_click_order(pg_db, customer, water)
    x_order_id, x_line_id = x_order.id, x_order.order_items[0].id
    customer_headers = bearer(customer)

    def pays(client):
        return client.post(
            f"/api/v1/orders/{x_order_id}/retry-payment",
            json={"channel": "bot", "expected_amount": "30000.00"},
            headers=customer_headers,
        )

    edits = _admin_edits(admin, x_order_id, [(x_line_id, water_id, 3)], "Customer wants one more")
    if first == "pay":
        (pay_status, pay_body), (edit_status, edit_body) = double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            owner=payment_service_module,
            held_method="pay_refusal",
            first_tap=pays,
            second_tap=edits,
        )
    else:
        (edit_status, edit_body), (pay_status, pay_body) = _hold_after_first_order_lock(
            pg_app, pg_db, monkeypatch, edits, pays
        )

    assert edit_status == 200, edit_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, x_order_id).total_amount == 45000
    if first == "pay":
        assert pay_status == 200, pay_body
    else:
        assert pay_status == 409, pay_body


@pytest.mark.parametrize("first", ["prepare", "cancel"])
def test_a_click_prepare_and_the_customers_cancel_of_the_same_order_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Aziza cancels her unpaid Click order X (`POST /orders/<id>/cancel`, the body both clients send) while Click's
    PREPARE for it arrives. The cancel takes X's Order row, then cancels its Payment; PREPARE takes X's Order row, then
    its Payment row (it took the Payment first). The second waits for the first on X's Order row, and neither
    deadlocks:
    * PREPARE first: the payment is prepared; the cancel, behind it, still cancels the order;
    * cancel first: PREPARE, behind it, finds the order cancelled and refuses it."""
    _gateways(pg_app, monkeypatch)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901441902")
    x_order, x_payment = _unpaid_click_order(pg_db, customer, water)
    x_order_id = x_order.id
    customer_headers = bearer(customer)
    prepares = _click_callback(x_order, x_payment, action="0", click_trans_id="946001")

    def cancels(client):
        return client.post(
            f"/api/v1/orders/{x_order_id}/cancel", json={"expected_via": "cancel"}, headers=customer_headers
        )

    if first == "prepare":
        (prepare_status, prepare_body), (cancel_status, cancel_body) = _hold_after_first_order_lock(
            pg_app, pg_db, monkeypatch, prepares, cancels
        )
    else:
        (cancel_status, cancel_body), (prepare_status, prepare_body) = double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            owner=OrderService,
            held_method="customer_cancel_block_code",
            first_tap=cancels,
            second_tap=prepares,
        )

    assert prepare_status == 200, prepare_body
    assert cancel_status == 200, cancel_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, x_order_id).status == OrderStatus.CANCELLED
    if first == "prepare":
        assert prepare_body["error"] == 0, prepare_body
    else:
        assert prepare_body["error"] != 0, prepare_body


# --------------------------------------------------------------------------- #
# Fix round 4: the reconcile takes its Order rows in ascending id across its loop
# --------------------------------------------------------------------------- #


def _crash_window_click_payment(pg_db, order, reference):
    """The order's Click payment PENDING with no Click id recorded (the crash window `status_by_mti` recovers), past
    the reconcile's threshold."""
    from tests.integration.payment_builders import seed_click_payment

    payment = seed_click_payment(pg_db, order, reference)
    payment.provider_data = {}
    payment.created_at = datetime.now(UTC) - timedelta(minutes=30)
    pg_db.session.commit()
    return payment


def _click_merchant_api(monkeypatch, click_ids, on_call):
    """Click's merchant API (external I/O) as the reconcile calls it. `click_ids` is `{order number: Click id}`:
    `status_by_mti` answers the order's id, `payment/status` answers 1 (processing: still pending).
    `on_call(endpoint label, order number)` runs first, and may raise as the transport does."""

    def merchant_request(
        self,
        payload=None,
        *,
        configured_url=None,
        fallback_path,
        method="POST",
        endpoint_label=None,
        expect_error_code=True,
    ):
        if endpoint_label == "payment_status_by_mti":
            number = next(n for n in click_ids if f"/{n}/" in fallback_path)
            on_call(endpoint_label, number)
            return {"error_code": 0, "payment_id": click_ids[number]}
        if endpoint_label == "payment_status":
            number = next(n for n, click_id in click_ids.items() if fallback_path.rstrip("/").endswith(f"/{click_id}"))
            on_call(endpoint_label, number)
            return {"error_code": 0, "payment_status": 1, "payment_id": click_ids[number]}
        raise AssertionError(f"unexpected Click call {endpoint_label}")

    from business_app.services.click_payment_provider_service import ClickPaymentProviderService

    monkeypatch.setitem(current_app.config, "CLICK_TEST_MODE", False)
    monkeypatch.setattr(ClickPaymentProviderService, "merchant_request", merchant_request)


@pytest.mark.parametrize("first", ["reconcile", "complete"])
def test_the_reconciles_held_discovery_and_a_click_complete_crediting_that_debt_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Aziza has two Click orders, both PENDING with no Click id recorded (the crash window): Y, unpaid, its link open
    (the lower ids), and X, at her door (the higher ids). The 15-minute reconcile loads both, and while it asks Click
    about the first, Dilshod delivers X and takes 10 000 of its 30 000 in cash: X is now a cash debt, which the
    reconcile's copy does not know. The reconcile discovers X's Click id (`status_by_mti`), so it holds X's Order and
    Payment rows until its one trailing commit, and Click's COMPLETE of Y (`POST /payments/webhook/click`) takes Y's
    Order row and her debts' (X's) in one ascending statement.

    The reconcile polls in ascending order id, so it takes Y before X, as the COMPLETE does; polled X first (X's
    payment row sits first in the table), it held X and then waited for Y while the COMPLETE held Y and waited for X:
    * reconcile first: the COMPLETE arrives while the reconcile holds X's discovery and waits behind it;
    * COMPLETE first (held right after its Order rows): the reconcile waits behind it.
    Neither deadlocks: Y is paid once by the COMPLETE, X stays her 20 000 cash debt, and the reconcile's discovered
    Click id for X is saved at its trailing commit."""
    _gateways(pg_app, monkeypatch)
    driver, the_trip = _drivers_trip(pg_db, "+998901442001", delivered=0)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901442002")
    y_order = order_with_lines(
        pg_db, customer, [(water, 2)], status=OrderStatus.PENDING, payment_method=PaymentMethod.CLICK
    )
    y_order.online_payable_since = datetime.now(UTC)
    pg_db.session.commit()
    x_stop = _stop(
        pg_db,
        water,
        customer,
        bottles=2,
        status=DeliveryStatus.ARRIVED,
        driver=driver,
        trip=the_trip,
        payment_method=PaymentMethod.CLICK,
    )
    x_order = x_stop.order
    x_payment = _crash_window_click_payment(pg_db, x_order, "PAY_CLICK_X")
    y_payment = _crash_window_click_payment(pg_db, y_order, "PAY_CLICK_Y")
    x_order_id, y_order_id, x_payment_id, y_payment_id = x_order.id, y_order.id, x_payment.id, y_payment.id
    x_number, y_number = x_order.order_number, y_order.order_number
    assert y_order_id < x_order_id
    unordered = [row.id for row in pg_db.session.query(Payment.id).filter(Payment.status == PaymentStatus.PENDING)]
    assert unordered == [
        x_payment_id,
        y_payment_id,
    ], "X's payment no longer sits first: an unordered loop reaches Y first"
    completes_y = _click_callback(y_order, y_payment, action="1", click_trans_id="947001")  # Click id 77947001
    delivers_x = _cash_delivered(SimpleNamespace(id=driver.id), x_stop.id, 10000)

    answers, errors, waited, calls = {}, [], [], []
    complete = start_thread("complete", pg_app, completes_y, answers, errors)
    complete_holds, release_the_complete = threading.Event(), threading.Event()

    def release_once_the_reconcile_waits():
        with pg_app.app_context():
            waited.append(await_a_lock_waiter(pg_db))
        release_the_complete.set()

    releaser = threading.Thread(target=release_once_the_reconcile_waits, name="releaser")
    if first == "complete":
        lock_order_rows = CashCollectionService.lock_order_rows

        def held(*args, **kwargs):
            result = lock_order_rows(*args, **kwargs)
            if threading.current_thread().name == "complete" and not complete_holds.is_set():
                complete_holds.set()
                assert release_the_complete.wait(timeout=30), "the test never released the COMPLETE"
            return result

        monkeypatch.setattr(CashCollectionService, "lock_order_rows", staticmethod(held))

    def on_call(endpoint, number):
        if not calls:
            # The run's first Click call: the reconcile has loaded both payments and locked nothing yet.
            delivered = start_thread("delivered", pg_app, delivers_x, answers, errors)
            delivered.start()
            finish(delivered)
            if first == "complete":
                complete.start()
                assert complete_holds.wait(timeout=30), "the COMPLETE never reached its Order rows"
                releaser.start()
        calls.append((endpoint, number))
        if first == "reconcile" and (endpoint, number) == ("payment_status", x_number):
            # X's id is discovered and flushed: the reconcile holds X's Order and Payment rows.
            complete.start()
            waited.append(await_a_lock_waiter(pg_db))

    _click_merchant_api(monkeypatch, {x_number: 948001001, y_number: 77947001}, on_call)
    try:
        result = reconcile_pending_payments.run()
    finally:
        release_the_complete.set()
        finish(*[thread for thread in (complete, releaser) if thread.ident])

    assert errors == []
    assert result["errors"] == 0, result
    assert waited == [True], "the second side never waited on a lock the first holds"
    assert answers["delivered"][0] == 200, answers["delivered"]
    complete_status, complete_body = answers["complete"]
    assert (complete_status, complete_body["error"]) == (200, 0), complete_body
    pg_db.session.expire_all()
    y_payment = pg_db.session.get(Payment, y_payment_id)
    assert (y_payment.status, y_payment.provider_data["click"]["click_paydoc_id"]) == (
        PaymentStatus.COMPLETED,
        "77947001",
    )
    x_payment = pg_db.session.get(Payment, x_payment_id)
    assert pg_db.session.get(Order, x_order_id).status == OrderStatus.DELIVERED
    assert (x_payment.payment_method, x_payment.amount_collected, x_payment.outstanding_amount) == (
        PaymentMethod.CASH,
        10000,
        20000,
    )
    assert x_payment.provider_data["click"]["click_paydoc_id"] == "948001001"
    _projections_agree([x_order_id, y_order_id])
    _cash_conserved()


@pytest.mark.parametrize("then", ["still_pending", "click_unreachable"])
def test_the_reconcile_keeps_a_discovered_click_id_only_through_its_one_commit(
    pg_app, pg_db, monkeypatch, enqueued, then  # noqa: F811
):
    """Unchanged by the ascending order: the loop is still one transaction with one trailing commit. Aziza's Click
    order A and Bobur's B (the higher id) are both PENDING with no Click id. The reconcile discovers A's id and leaves
    A pending, then asks about B:
    * B is still pending at Click: the trailing commit saves both discovered ids;
    * Click is unreachable while asked about B: that iteration rolls back, and A's discovery goes with it (the next
      run rediscovers it). Nothing is counted as an error and both payments stay PENDING."""
    _gateways(pg_app, monkeypatch)
    water = _water(pg_db)
    orders = {}
    for name, phone in (("a", "+998901442101"), ("b", "+998901442102")):
        order = order_with_lines(
            pg_db, _customer(pg_db, phone), [(water, 2)], status=OrderStatus.PENDING, payment_method=PaymentMethod.CLICK
        )
        order.online_payable_since = datetime.now(UTC)
        pg_db.session.commit()
        orders[name] = (order, _crash_window_click_payment(pg_db, order, f"PAY_CLICK_{name.upper()}").id)
    (a_order, a_payment_id), (b_order, b_payment_id) = orders["a"], orders["b"]
    assert a_order.id < b_order.id
    a_number, b_number = a_order.order_number, b_order.order_number
    calls = []

    def on_call(endpoint, number):
        calls.append((endpoint, number))
        if then == "click_unreachable" and number == b_number:
            raise ProviderUnavailableError("Click merchant API unreachable")

    _click_merchant_api(monkeypatch, {a_number: 949001001, b_number: 949002001}, on_call)
    result = reconcile_pending_payments.run()

    assert (result["errors"], result["unchanged"]) == (0, 2), result
    assert calls[:3] == [
        ("payment_status_by_mti", a_number),
        ("payment_status", a_number),
        ("payment_status_by_mti", b_number),
    ]
    pg_db.session.expire_all()
    saved = {
        payment_id: (payment.status, (payment.provider_data or {}).get("click", {}).get("click_paydoc_id"))
        for payment_id in (a_payment_id, b_payment_id)
        for payment in [pg_db.session.get(Payment, payment_id)]
    }
    if then == "still_pending":
        assert saved == {
            a_payment_id: (PaymentStatus.PENDING, "949001001"),
            b_payment_id: (PaymentStatus.PENDING, "949002001"),
        }
    else:
        assert saved == {a_payment_id: (PaymentStatus.PENDING, None), b_payment_id: (PaymentStatus.PENDING, None)}
