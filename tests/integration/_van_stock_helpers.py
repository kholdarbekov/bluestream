"""Fixture builders the accessories / van-stock tests share (spec 2026-11-18). Later tasks extend this file."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.bottle import DriverSessionMembership
from business_app.models.product import Product, ProductCategory
from business_app.models.van_stock import StockCase, StockCount, StockHolding, StockTransfer
from business_app.models.vehicle import Vehicle
from business_app.services.inventory_service import InventoryService
from business_app.services.van_stock.ledger import StockLedger
from business_app.utils import timezone_utils
from shared.constants import DISPLAY_TIMEZONE
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration.trip_unit_builders import (  # noqa: F401  (slack: fixture re-exported to van-stock tests)
    order_with_lines,
    slack,
    trip,
    trip_customer,
    trip_driver,
)  # noqa: F401  (`slack` is re-exported, never redefined)
from shared.enums import (
    DriverBottleSessionStatus,
    DriverSessionMembershipStatus,
    OrderStatus,
    ProductCategoryKind,
    StockCaseKind,
    StockCaseStatus,
    StockMovementType,
    StockPlace,
    StockTransferStatus,
    UserStatus,
)

VAN_STOCK = "/api/v1/admin/van-stock"
RECEIPTS = VAN_STOCK + "/receipts"
COUNTS = VAN_STOCK + "/counts"
MINE = "/api/v1/staff/stock/mine"
VAN = VAN_STOCK + "/vehicles/{}"
LOAD_ANSWER = "/api/v1/staff/stock/loads/{}/answer"
CASES = VAN_STOCK + "/cases"
CASE_EXPLANATION = "/api/v1/staff/stock/cases/{}/explanation"


class VanStockClock:
    """The one clock (`timezone_utils.get_utc_now`), pinned: an instant that only moves when a test moves it.

    `set_utc` / `set_local` take either one datetime (a naive one is read in that zone) or the wall-clock numbers
    `(y, m, d, h=0, mi=0)`: UTC for `set_utc`, Tashkent (`DISPLAY_TIMEZONE`) for `set_local`."""

    START = datetime(2026, 11, 19, 7, 0, tzinfo=UTC)

    def __init__(self, start: datetime = START):
        self.value = start

    def now(self) -> datetime:
        return self.value

    @staticmethod
    def _moment(when, zone) -> datetime:
        if len(when) == 1 and isinstance(when[0], datetime):
            moment = when[0]
            return moment if moment.tzinfo is not None else moment.replace(tzinfo=zone)
        return datetime(*when, tzinfo=zone)

    def set_utc(self, *when) -> datetime:
        """Pin to a UTC instant: `set_utc(datetime)` or `set_utc(y, m, d, h=0, mi=0)`."""
        self.value = self._moment(when, UTC).astimezone(UTC)
        return self.value

    def set_local(self, *when) -> datetime:
        """Pin to a Tashkent wall-clock time: `set_local(datetime)` or `set_local(y, m, d, h=0, mi=0)`."""
        return self.set_utc(self._moment(when, ZoneInfo(DISPLAY_TIMEZONE)))

    def advance(self, **delta) -> datetime:
        """Move on by a `timedelta`'s keywords (`hours=24`)."""
        return self.set_utc(self.value + timedelta(**delta))


@pytest.fixture
def van_stock_clock(monkeypatch):
    """The one clock, pinned at 07:00 UTC on 19 Nov 2026 (12:00 in Tashkent); it patches
    `business_app.utils.timezone_utils.get_utc_now` only. `set_local`, `set_utc` and `advance` move it."""
    clock = VanStockClock()
    monkeypatch.setattr(timezone_utils, "get_utc_now", clock.now)
    return clock


@pytest.fixture
def operator_claim_headers(app, operator_user):
    """An OPERATOR's headers (role CLAIM, as `validate_admin_action` routes read it); the one copy for van-stock
    tests."""
    with app.app_context():
        token = create_access_token(identity=str(operator_user.id), additional_claims={"role": "operator"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def make_accessory(db, *, name="Qo'l nasosi", price=60000, cash_only=True, suggest=False, tryout=False):
    """A pump/handle: a product in an accessory-kind category, no size, sold for cash, never a try-out."""
    category = ProductCategory(name="Aksessuarlar", kind=ProductCategoryKind.ACCESSORY.value, is_active=True)
    db.session.add(category)
    db.session.flush()
    product = Product(
        name=name,
        category_id=category.id,
        size=None,
        base_price=Decimal(str(price)),
        cash_only=cash_only,
        suggest_at_checkout=suggest,
        is_tryout_eligible=tryout,
        is_active=True,
    )
    db.session.add(product)
    db.session.commit()
    return product


def receipt(client, headers, product_id, qty):
    """The Van stock page's Receive: `qty` units from a supplier into the warehouse (the body the page posts)."""
    return client.post(
        RECEIPTS,
        json={"product_id": product_id, "quantity": qty, "reason": "supplier", "note": ""},
        headers=headers,
    )


def stock_page(client, headers):
    """`GET /admin/van-stock`'s data: what the Van stock page reads."""
    r = client.get(VAN_STOCK, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def count_dialog(client, headers, vehicle=None):
    """`GET /admin/van-stock/counts/new`: the blind Count screen the page opens for a van (None = the warehouse)."""
    query = {"vehicle_id": vehicle.id} if vehicle is not None else {}
    return client.get(COUNTS + "/new", query_string=query, headers=headers)


def office_count(client, headers, vehicle, counted):
    """The Count screen's Save: `counted` is `[(product, n)]`, one box per product; `vehicle` None = the warehouse."""
    return client.post(
        COUNTS,
        json={
            "vehicle_id": vehicle.id if vehicle is not None else None,
            "lines": [{"product_id": product.id, "counted": n} for product, n in counted],
        },
        headers=headers,
    )


def load_form(client, headers, vehicle_id, count_id) -> dict:
    """`GET /admin/van-stock/vehicles/<id>/load-form?count_id=`'s data: Load step 2, drawn after the count."""
    query = {"count_id": count_id} if count_id is not None else {}
    r = client.get(VAN.format(vehicle_id) + "/load-form", query_string=query, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def load(client, headers, vehicle_id, count_id, lines):
    """The Load form's Save: `lines` is `[(product, n)]`, after the step-1 count `count_id`."""
    return client.post(
        VAN.format(vehicle_id) + "/loads",
        json={"count_id": count_id, "lines": [{"product_id": p.id, "quantity": n} for p, n in lines]},
        headers=headers,
    )


def take_back(client, headers, vehicle_id, lines):
    """The Van stock page's Return: what the office took off the van, `[(product, n)]`; no count."""
    return client.post(
        VAN.format(vehicle_id) + "/returns",
        json={"lines": [{"product_id": p.id, "quantity": n} for p, n in lines]},
        headers=headers,
    )


def answer_load(client, app, driver, load_id, value):
    """The staff bot's ✅ To'g'ri / ❌ Noto'g'ri tap on a load or return, with the driver's own token."""
    return client.post(LOAD_ANSWER.format(load_id), json={"answer": value}, headers=driver_headers(app, driver))


def case_json(client, headers, case_id) -> dict:
    """One row of the Cases tab (`GET /admin/van-stock/cases`), found by id: what the decision dialog reads."""
    r = client.get(CASES, query_string={"per_page": 100}, headers=headers)
    assert r.status_code == 200, r.get_json()
    return next(row for row in r.get_json()["data"]["items"] if row["id"] == case_id)


def decide(client, headers, case_id, decision, **body):
    """The decision dialog's Save: the decision, the note it always asks for, and the fields the decision needs
    (`reason`, `quantity`, `witness_note`)."""
    note = body.pop("note", "Checked with the driver")
    return client.post(f"{CASES}/{case_id}/decide", json={"decision": decision, "note": note, **body}, headers=headers)


def explain(client, app, driver, case_id, text):
    """The staff bot's ✍️ reply to a case: the driver's written explanation, with his own token."""
    return client.post(CASE_EXPLANATION.format(case_id), json={"text": text}, headers=driver_headers(app, driver))


def mine(client, app, driver):
    """`GET /staff/stock/mine`'s data: what the driver's 🚚 screen reads, with his own token."""
    r = client.get(MINE, headers=driver_headers(app, driver))
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def make_van(db, name="Damas", plate="01A123BC", *, is_active=True):
    """A van, active unless told otherwise (the admin's vans list writes the same row); the one van builder."""
    van = Vehicle(name=name, plate_number=plate, is_active=is_active)
    db.session.add(van)
    db.session.commit()
    return van


OPEN_TRIP = "/api/v1/staff/bottles/session/open"
LOAD_SCREEN = "/api/v1/staff/bottles/session/load-screen"
CLOSE_TRIP = "/api/v1/staff/bottles/session/close"


def open_trip(client, app, driver, *, vehicle_id=None, lines=None, handover_lines=None):
    """The staff bot's Load ✅: the body `StaffAPIClient.open_bottle_session(token, lines=...)` sends, `{"lines",
    "vehicle_id", "handover_lines"}`, with the driver's own token. `lines` is `[{product_id, quantity}]` (water only);
    a 0-water open on a van is `lines=[]`. `handover_lines` is `[{product_id, counted}]`."""
    body = {"lines": lines or [], "vehicle_id": vehicle_id, "handover_lines": handover_lines}
    return client.post(OPEN_TRIP, json=body, headers=driver_headers(app, driver))


def load_screen(client, app, driver) -> dict:
    """`GET /staff/bottles/session/load-screen`'s data: the bot's one read at Load, with the driver's own token."""
    r = client.get(LOAD_SCREEN, headers=driver_headers(app, driver))
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def close_trip(client, app, driver, lines=None):
    """The staff bot's Close ✅ (`{"lines": [...]}`): every asked line; `lines` None closes a trip that loaded no
    water."""
    r = client.post(CLOSE_TRIP, json={"lines": lines or []}, headers=driver_headers(app, driver))
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


# --- Setup-only rows: a test needs them before the route that writes them exists. Production code is what it asserts.


def trip_on_van(db, driver, vehicle, *, status="open"):
    """SETUP ONLY (the real open is `open_trip`; tests not about the open start here): a bottle trip of `driver`
    carrying `vehicle_id`."""
    session = trip(db, driver, status=DriverBottleSessionStatus(status))
    session.vehicle_id = vehicle.id
    db.session.commit()
    return session


def holding(db, vehicle, product, quantity):
    """SETUP ONLY (until Task 4's ledger): `quantity` of `product` on `vehicle`, a `StockHolding` row inserted
    directly."""
    row = StockHolding(product_id=product.id, place=StockPlace.VEHICLE.value, vehicle_id=vehicle.id, quantity=quantity)
    db.session.add(row)
    db.session.commit()
    return row


def put_on_van(db, vehicle, product, n):
    """SETUP ONLY (the load route asks for a count first; tests that are not about loads start here): `n` units
    received into the warehouse and loaded onto `vehicle`, two movements written through the one ledger under the
    product row lock."""
    InventoryService.lock_product_rows([product.id])
    StockLedger.move(
        product.id,
        n,
        StockMovementType.RECEIPT,
        from_place=StockPlace.OUTSIDE,
        to_place=StockPlace.WAREHOUSE,
        actor_user_id=None,
        reason="supplier",
    )
    StockLedger.move(
        product.id,
        n,
        StockMovementType.LOAD,
        from_place=StockPlace.WAREHOUSE,
        to_place=StockPlace.VEHICLE,
        to_vehicle_id=vehicle.id,
        actor_user_id=None,
    )
    db.session.commit()


def pending_transfer(db, from_vehicle, sender, receiver, *, receiver_van=None):
    """SETUP ONLY (until Task 22): a transfer still waiting for the receiver's answer. Its `to_vehicle_id` stays
    null, as it does until the receiver answers (spec §6.17): the van it goes to is the one its receiver is on.

    `receiver_van` puts the receiver on that van first, with no open trip: his latest trip there, closed, so he still
    answers for it and delivers from it (`drivers_on`)."""
    if receiver_van is not None:
        trip_on_van(db, receiver, receiver_van, status="closed")
    row = StockTransfer(
        from_vehicle_id=from_vehicle.id,
        to_vehicle_id=None,
        sender_user_id=sender.id,
        receiver_user_id=receiver.id,
        status=StockTransferStatus.PENDING.value,
    )
    db.session.add(row)
    db.session.commit()
    return row


def open_case(db, vehicle, product, *, kind=StockCaseKind.VAN_SHORT, quantity=1):
    """SETUP ONLY (until Task 9): a case a manager has not decided yet."""
    row = StockCase(
        kind=kind.value,
        product_id=product.id,
        vehicle_id=vehicle.id,
        quantity=quantity,
        status=StockCaseStatus.OPEN.value,
    )
    db.session.add(row)
    db.session.commit()
    return row


# --- Shared by the counts and recount tests ---

A_TG = 910000001
PUSH = "staff.push_stock_event"
ALERT = "van_stock.alert_case_opened"
# A disputed load: one Slack post and one ✍️ for all its cases (B22).
ALERT_LOAD = "van_stock.alert_load_disputed"
# Published after the commit of every write that makes an accessory less available (`van_stock_zero_dispatch`).
ZERO = "van_stock.alert_sellable_zero"


@pytest.fixture
def aziz(db):
    return trip_driver(db, "Aziz", telegram_id=str(A_TG))


@pytest.fixture
def bobur(db):
    return trip_driver(db, "Bobur", telegram_id="910000002")


@pytest.fixture
def pump(db):
    return make_accessory(db)


@pytest.fixture
def van(db):
    return make_van(db)


def van_row(client, headers, van):
    return next(row for row in stock_page(client, headers)["vans"] if row["id"] == van.id)


def product_row(client, headers, product):
    return next(row for row in stock_page(client, headers)["products"] if row["product_id"] == product.id)


def ride_along(db, session, rider):
    """SETUP ONLY: `rider` is an active co-driver of `session` (the join routes are a delivery driver's)."""
    db.session.add(
        DriverSessionMembership(
            session_id=session.id,
            session_owner_id=session.driver_user_id,
            member_driver_id=rider.id,
            status=DriverSessionMembershipStatus.ACTIVE,
        )
    )
    db.session.commit()


def as_driver(db, user):
    """The office person also holds the driver role, so he can answer for a van."""
    user.staff_roles = ["delivery_driver"]
    user.status = UserStatus.ACTIVE
    db.session.commit()
    return user


def blocked(response, code):
    body = response.get_json()
    assert (response.status_code, body["error_code"], body["details"]) == (
        409,
        "STOCK_ACTION_BLOCKED",
        {"block_code": code},
    ), body


# --- Shared by the trip-open, handover-count, crew and transfer tests ---


def water(big, n=10):
    """The Load picker's water line: `n` of the 18.9 L product."""
    return [{"product_id": big.id, "quantity": n}]


def opened(response):
    """The trip payload of an open the test expects to succeed."""
    assert response.status_code == 201, response.get_json()
    return response.get_json()["data"]


def open_blocked(response, code):
    """An open refused for the van, with that block code."""
    body = response.get_json()
    assert (response.status_code, body["error_code"], body["details"]) == (
        409,
        "BOTTLE_SESSION_VEHICLE_BLOCKED",
        {"block_code": code},
    ), body


def handed_over(client, app, db, outgoing, van, big, pump, n=2):
    """`outgoing` opened on `van` through the route, then `n` pumps were loaded and he closed: he still answers for
    them."""
    opened(open_trip(client, app, outgoing, vehicle_id=van.id, lines=water(big)))
    put_on_van(db, van, pump, n)
    close_trip(client, app, outgoing, water(big))


def handover_lines(*pairs):
    """The bot's `handover_lines`: one box per previewed product, `[(product, n)]`."""
    return [{"product_id": product.id, "counted": n} for product, n in pairs]


def handover(client, app, db, aziz, bobur, van, big, pump, *, on_record=3, counted=2):
    """Aziz opened on the van, `on_record` pumps were loaded and he closed; Bobur opens on it, counting `counted`.
    Returns (Bobur's trip payload, the count)."""
    handed_over(client, app, db, aziz, van, big, pump, n=on_record)
    [row] = [row for row in load_screen(client, app, bobur)["vehicles"] if row["id"] == van.id]
    assert row["handover_count_products"] == [{"product_id": pump.id, "name": "Qo'l nasosi"}]
    trip = opened(
        open_trip(
            client, app, bobur, vehicle_id=van.id, lines=water(big), handover_lines=handover_lines((pump, counted))
        )
    )
    return trip, StockCount.query.filter_by(kind="handover").one()


# --- Shared by the accessory-only side-effect tests (Task 28) ---


def delivered_with_lines(db, user, when, lines=(), *, reward_lines=(), address=None, paid=False):
    """A DELIVERED order whose delivered instant is `when` (its DELIVERED history row), carrying `(product, qty)` paid
    lines and free `reward_lines`; `paid` marks it fully paid, as a collected cash order is."""
    from tests.integration.reorder_reminder_builders import add_order_lines, delivered_order

    order = add_order_lines(db, delivered_order(db, user, when, address=address), lines, reward_lines=reward_lines)
    if paid:
        order.is_paid = True
        order.paid_at = when
        db.session.commit()
    return order


def held_open(db, product, quantity=1):
    """SETUP ONLY: another customer's open (confirmed) order holding `quantity` units, written as a row so no Redis
    hold stands behind it: only the order itself holds the units."""
    return order_with_lines(db, trip_customer(db), [(product, quantity)], status=OrderStatus.CONFIRMED)
