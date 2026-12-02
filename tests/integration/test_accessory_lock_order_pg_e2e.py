"""REAL POSTGRES: a Delivered and an office edit that share product rows never deadlock (spec 2026-11-18 §6.20).

The lock order every Delivered and every edit apply keeps: the entry rows (a Delivered's Delivery row, then its Order
row; an edit's Order row, after the bound driver's DeliveryPerson row FOR KEY SHARE), then the product rows in one
id-ordered statement (`InventoryService.lock_product_rows`), then everything else (the settlement batch's Payment rows,
the DeliveryPerson write, the bottle scope, the trip).

* The staff Delivered wrote the driver's DeliveryPerson row and locked the customer's settlement batch (her open COD
  debts' Payment rows) before it claimed the order and locked its product rows; an office edit of one of her
  delivered cash orders locks the product rows it takes stock from, then writes that order's payment. Each held what
  the other wanted next (40P01). The Delivered now takes the Order row and the product rows right after its Delivery
  row, so it waits for the edit before it locks anything the edit needs.
* An edit adding a pump to a cash order locks the pump's row (an accessory row the plan changes), as a Delivered of
  another order with a pump does: the two serialize on it, so the availability check each makes under the lock is
  decisive.
* The driver's Delivered and the office's Delivered (the Orders page) of one order: the Orders page took the Order row
  (its claim) and the Delivery row last (`complete_delivery`), the staff path the Delivery row first and the Order row
  at its claim (40P01). Both now take the Delivery row, then the Order row, then the product rows: one waits for the
  other, which wins.
* An edit that commits while the Delivered waits on the order's row: the Delivered re-reads the order's lines under
  that lock, so its bottle tally, its stock and its cash are the edited ones.

The interleaving is forced as test_bottle_lock_order_pg_e2e.py forces its own (`_double_tap`): the first request is
held right after a call that returns with its locks taken, the second starts only then and must wait on a lock the
first holds. Each request runs on its own thread, app context, session and connection. Celery publishing is the only
thing faked (`enqueued`).
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from business_app.models.bottle import BottleLedger, DriverBottleSession
from business_app.models.order import Order, OrderItem, OrderStatusHistory
from business_app.models.payment import Payment
from business_app.models.product import Product
from business_app.services.inventory_service import InventoryService
from business_app.services.order_edit_service import OrderEditService
from shared.enums import (
    BottleLedgerEventType,
    DeliveryStatus,
    OrderStatus,
    PaymentMethod,
    PaymentStatus,
    UserRole,
    UserType,
)
from business_app.models.van_stock import StockMovement
from tests.integration._van_stock_helpers import make_accessory, make_van, put_on_van
from tests.integration.test_bottle_lock_order_pg_e2e import (
    ADMIN_ORDER_STATUS,
    _admin_edits,
    _cash_delivered,
    _customer,
    _drivers_trip,
    _open_cod_debt,
    _stop,
    _water,
)
from tests.integration.test_bottle_transfer_races_pg_e2e import _admin_bearer, _double_tap
from tests.integration.test_customer_cancel_races_pg import _user
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture

pytestmark = [pytest.mark.integration, pytest.mark.e2e]

PUMP_PRICE = Decimal("60000.00")


def _pending_cod_payment(pg_db, order):
    """The pending cash payment a cash order carries from checkout until the driver collects."""
    payment = Payment(
        order_id=order.id,
        user_id=order.user_id,
        payment_method=PaymentMethod.CASH,
        amount=order.total_amount,
        amount_collected=Decimal("0.00"),
        outstanding_amount=order.total_amount,
        currency="UZS",
        status=PaymentStatus.PENDING,
        payment_id=f"PAY-ACC-{order.id}",
    )
    pg_db.session.add(payment)
    pg_db.session.commit()
    return payment


def _with_a_pump(pg_db, order, pump):
    """Add one pump to `order` (its line and its price in the totals)."""
    pg_db.session.add(
        OrderItem(order_id=order.id, product_id=pump.id, quantity=1, unit_price=PUMP_PRICE, total_price=PUMP_PRICE)
    )
    order.subtotal = order.total_amount = order.total_amount + PUMP_PRICE
    pg_db.session.commit()


def _cash_stop_at_the_door(pg_db, driver, trip, water, customer, *, bottles, pump=None):
    """A cash order of `bottles` x 18.9 L (and one `pump`, if given) Dilshod is at the door with, on his trip, with its
    pending payment. Returns the delivery."""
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
    if pump is not None:
        _with_a_pump(pg_db, stop.order, pump)
    _pending_cod_payment(pg_db, stop.order)
    return stop


def _trip_on_a_van_with(pg_db, trip, pump, units):
    """Dilshod's trip carries a van holding `units` pumps, so a Delivered with a pump can book it off the van (spec
    §6.14, Task 15). Returns the van's id."""
    van = make_van(pg_db)
    trip.vehicle_id = van.id
    pg_db.session.commit()
    put_on_van(pg_db, van, pump, units)
    return van.id


def _delivered_pumps(order_id):
    return [m.quantity for m in StockMovement.query.filter_by(order_id=order_id, movement_type="delivery")]


def _no_deadlock(*bodies):
    for body in bodies:
        assert "deadlock" not in str(body), body


# --------------------------------------------------------------------------- #
# An edit and a Delivered in one customer's cluster
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("edit", ["adds_a_pump", "adds_a_bottle"])
def test_an_edit_adding_a_pump_and_a_delivered_with_a_pump_same_cluster_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, edit  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza has two cash orders. Dilshod is at her door with order B (3 bottles of 18.9 L and a pump) and taps
    Delivered with the 105 000 she pays. Meanwhile the office edits her order A:

    * adds_a_pump: A (2 bottles, not delivered yet) gets a pump. The edit locks the pump's row, the row B's Delivered
      locks too: the Delivered must wait for the edit, then both finish.
    * adds_a_bottle: A was delivered earlier on this trip (2 bottles, 30 000 she still owes, so it is in her settlement
      batch) and gets a 3rd bottle. The edit locks the 18.9 L row, then writes A's payment; the Delivered wrote the
      driver's row and locked her settlement batch (A's payment with it) before it locked the 18.9 L row (40P01). It
      now waits on the product rows before it locks the batch.

    Held right after the edit's stock step, the Delivered must wait, and both must finish with every bottle, every
    unit of stock and every sum booked once."""
    admin = _user(pg_db, "+998901263009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901263001", delivered=2 if edit == "adds_a_bottle" else 0)
    trip_id = trip.id
    water = _water(pg_db)
    water_id = water.id
    pump = make_accessory(pg_db)
    pump_id = pump.id
    _trip_on_a_van_with(pg_db, trip, pump, 2)
    customer = _customer(pg_db, "+998901263002")
    if edit == "adds_a_bottle":
        a_order_id, a_line_id, a_payment_id = _open_cod_debt(
            pg_db, driver, trip, water, customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=1)
        )
        edited = [(a_line_id, water_id, 3)]
    else:
        a_stop = _stop(
            pg_db,
            water,
            customer,
            bottles=2,
            status=DeliveryStatus.ASSIGNED,
            driver=driver,
            payment_method=PaymentMethod.CASH,
        )
        a_payment_id = _pending_cod_payment(pg_db, a_stop.order).id
        a_order_id, a_line_id = a_stop.order_id, a_stop.order.order_items[0].id
        edited = [(a_line_id, water_id, 2), (None, pump_id, 1)]
    b_stop = _cash_stop_at_the_door(pg_db, driver, trip, water, customer, bottles=3, pump=pump)
    b_stop_id, b_order_id = b_stop.id, b_stop.order_id
    b_total = int(Decimal("45000.00") + PUMP_PRICE)

    (edit_status, edit_body), (delivered_status, delivered_body) = _double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=OrderEditService,
        held_method="_cascade_inventory",
        first_tap=_admin_edits(admin, a_order_id, edited, "Customer asked by phone"),
        second_tap=_cash_delivered(driver, b_stop_id, b_total),
    )

    _no_deadlock(edit_body, delivered_body)
    assert edit_status == 200, edit_body
    assert delivered_status == 200, delivered_body
    assert delivered_body["data"]["status"] == "delivered"
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, b_order_id).status == OrderStatus.DELIVERED
    assert _delivered_pumps(b_order_id) == [1]
    a_lines = sorted((line.product_id, line.quantity) for line in pg_db.session.get(Order, a_order_id).order_items)
    b_payment = Payment.query.filter_by(order_id=b_order_id).one()
    a_payment = pg_db.session.get(Payment, a_payment_id)
    assert b_payment.amount == Decimal(b_total)
    # Her 105 000 is booked once, across her open debts (the cluster's settlement takes the oldest first).
    assert a_payment.amount_collected + b_payment.amount_collected == Decimal(b_total)
    trip_row = pg_db.session.get(DriverBottleSession, trip_id)
    if edit == "adds_a_bottle":
        assert a_lines == [(water_id, 3)]
        assert a_payment.amount == Decimal("45000.00")
        assert a_payment.outstanding_amount + b_payment.outstanding_amount == Decimal("45000.00")
        assert trip_row.bottles_delivered == 2 + 1 + 3
        assert pg_db.session.get(Product, water_id).stock_quantity == 100 - 1 - 3
    else:
        assert a_lines == sorted([(water_id, 2), (pump_id, 1)])
        assert a_payment.amount == Decimal("30000.00") + PUMP_PRICE
        assert (b_payment.amount_collected, b_payment.outstanding_amount) == (Decimal(b_total), Decimal("0.00"))
        assert trip_row.bottles_delivered == 3
        assert pg_db.session.get(Product, water_id).stock_quantity == 100 - 3


# --------------------------------------------------------------------------- #
# The driver's Delivered and the Orders page's Delivered of one order
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["orders_page", "staff"])
def test_staff_and_orders_page_delivered_of_one_order_one_wins_no_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Dilshod taps Delivered at Aziza's door (3 bottles and a pump, cash) while the office marks the same order
    Delivered on the Orders page. Whichever starts first is held right after it locks the order's product rows; the
    other must wait for it, then neither may deadlock: the first delivers the order, the second finds it delivered
    (the driver's tap is refused as a replay, the Orders page's move changes nothing), and every bottle, unit of stock
    and status row is booked once."""
    admin = _user(pg_db, "+998901263019", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901263011", delivered=0)
    trip_id = trip.id
    water = _water(pg_db)
    water_id = water.id
    pump = make_accessory(pg_db)
    _trip_on_a_van_with(pg_db, trip, pump, 1)
    stop = _cash_stop_at_the_door(pg_db, driver, trip, water, _customer(pg_db, "+998901263012"), bottles=3, pump=pump)
    stop_id, order_id = stop.id, stop.order_id
    total = int(Decimal("45000.00") + PUMP_PRICE)
    headers = _admin_bearer(admin)

    def orders_page(client):
        """What Orders.js sends when the office picks Delivered for the order."""
        return client.put(ADMIN_ORDER_STATUS.format(order_id), json={"status": "delivered"}, headers=headers)

    taps = {"staff": _cash_delivered(driver, stop_id, total), "orders_page": orders_page}
    second = "staff" if first == "orders_page" else "orders_page"

    (first_status, first_body), (second_status, second_body) = _double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=InventoryService,
        held_method="lock_rows_for_delivered",
        first_tap=taps[first],
        second_tap=taps[second],
    )

    _no_deadlock(first_body, second_body)
    assert first_status == 200, first_body
    if second == "staff":
        assert second_status == 400, second_body
        assert second_body["error_code"] == "STAFF_INVALID_STATUS_TRANSITION"
    else:
        assert second_status == 200, second_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, order_id).status == OrderStatus.DELIVERED
    assert OrderStatusHistory.query.filter_by(order_id=order_id, new_status=OrderStatus.DELIVERED).count() == 1
    assert pg_db.session.get(DriverBottleSession, trip_id).bottles_delivered == 3
    assert [(row.event_type, row.quantity) for row in BottleLedger.query.filter_by(order_id=order_id)] == [
        (BottleLedgerEventType.DELIVERY, Decimal("3.00"))
    ]
    assert pg_db.session.get(Product, water_id).stock_quantity == 100 - 3
    assert _delivered_pumps(order_id) == [1]


# --------------------------------------------------------------------------- #
# An edit that commits while the Delivered waits on the order's row
# --------------------------------------------------------------------------- #


def test_a_delivered_reads_the_lines_an_edit_committed_while_it_waited(
    pg_app, pg_db, monkeypatch, enqueued  # noqa: F811 -- `enqueued` is the fixture
):
    """Dilshod is at a cash door with 2 bottles; the customer phoned for 3, and the office's edit holds the order when
    he taps Delivered. The Delivered must wait for the edit, then book 3: on the trip, on her bottle balance and off the
    stock, and settle the 45 000 he collects against the edited total."""
    admin = _user(pg_db, "+998901263029", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901263021", delivered=0)
    trip_id = trip.id
    water = _water(pg_db)
    water_id = water.id
    stop = _cash_stop_at_the_door(pg_db, driver, trip, water, _customer(pg_db, "+998901263022"), bottles=2)
    stop_id, order_id, line_id = stop.id, stop.order_id, stop.order.order_items[0].id

    (edit_status, edit_body), (delivered_status, delivered_body) = _double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=OrderEditService,
        held_method="_cascade_inventory",
        first_tap=_admin_edits(admin, order_id, [(line_id, water_id, 3)], "Customer phoned for 3"),
        second_tap=_cash_delivered(driver, stop_id, 45000),
    )

    _no_deadlock(edit_body, delivered_body)
    assert edit_status == 200, edit_body
    assert delivered_status == 200, delivered_body
    assert delivered_body["data"]["status"] == "delivered"
    pg_db.session.expire_all()
    assert pg_db.session.get(DriverBottleSession, trip_id).bottles_delivered == 3
    assert [(row.event_type, row.quantity) for row in BottleLedger.query.filter_by(order_id=order_id)] == [
        (BottleLedgerEventType.DELIVERY, Decimal("3.00"))
    ]
    assert pg_db.session.get(Product, water_id).stock_quantity == 100 - 3
    assert pg_db.session.get(Order, order_id).total_amount == Decimal("45000.00")
    payment = Payment.query.filter_by(order_id=order_id).one()
    assert (payment.amount, payment.amount_collected, payment.outstanding_amount) == (
        Decimal("45000.00"),
        Decimal("45000.00"),
        Decimal("0.00"),
    )
