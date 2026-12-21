"""Every block of a removal is settled by the office alone (spec 2026-12-16 R2, §7.1).

For each code the removal is refused with exactly that code and nothing changes. The office then works down the
preview's `blocks` as published, each through the route its admin page calls, with an admin's token, reading the
preview again after every step. Nobody signs in as the leaver and no staff-bot route is called in their name. Then the
removal goes through.

The worlds are setup rows, as the holdings tests build them (`test_staff_holdings_api.py`); what is asserted is what the
office routes and the removal answer. Only the staff bot's route-card push is replaced.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from business_app.models.bottle import DriverBottleTransfer
from business_app.models.delivery import Delivery
from business_app.models.payment import CashCollectionEvent, DriverCashHandoff, DriverCashSession
from business_app.models.user import User, UserAddress
from business_app.models.van_stock import StockCount
from business_app.services.staff_departure.holdings import BLOCK_CODES
from shared.enums import (
    DeliveryStatus,
    DriverBottleSessionStatus,
    DriverBottleTransferStatus,
    DriverCashSessionStatus,
    EntitySubtype,
    StockCountAnswer,
    StockCountKind,
    UserRole,
    UserType,
)
from tests.integration import shared_place_builders as places
from tests.integration._driver_expense_helpers import door_cash_on_trip, insert_expense
from tests.integration._van_stock_helpers import (
    make_accessory,
    make_van,
    office_count,
    pending_transfer,
    put_on_van,
    trip_on_van,
)
from tests.integration.staff_departure_builders import (
    add,
    ask_to_remove,
    every_row,
    remove_from_staff,
)
from tests.integration.trip_unit_builders import (
    delivery_for,
    member,
    nineteen,
    order_with_lines,
    trip,
    trip_category,
    trip_customer,
    trip_driver,
)
from tests.unit.test_staff_member_parity import make_user

pytestmark = pytest.mark.integration

ADMIN = "/api/v1/admin"
REASON = "Aziz left the company"


@pytest.fixture(autouse=True)
def route_cards():
    """The staff bot's route-card push (a webhook), answered as delivered."""
    with patch("business_app.services.route_edit_service.notify_route_updated", autospec=True, return_value=True):
        yield


# --------------------------------------------------------------------------- the office


@dataclass
class Office:
    """An admin at the admin pages: every call is a route the page calls, with the admin's token."""

    client: object
    headers: dict
    person_id: int
    colleague_id: int

    def call(self, method, path, body=None, *, status=200, **query):
        response = self.client.open(
            ADMIN + path, method=method, json=body, query_string=query or None, headers=self.headers
        )
        assert response.status_code == status, (method, path, response.get_json())
        return response.get_json()["data"]

    def get(self, path, **query):
        return self.call("GET", path, **query)

    def post(self, path, body, *, status=200):
        return self.call("POST", path, body, status=status)

    def preview(self) -> dict:
        return self.get(f"/staff/users/{self.person_id}/departure")

    def codes(self) -> list:
        return [block["code"] for block in self.preview()["blocks"]]

    def work_down(self) -> list:
        """Settle the first published block, read the preview again, until none is left. The codes settled, in turn."""
        settled = []
        for _ in range(2 * len(BLOCK_CODES)):
            blocks = self.preview()["blocks"]
            if not blocks:
                return settled
            block = blocks[0]
            CLEARS[block["code"]](self, block)
            assert block["code"] not in self.codes(), block
            settled.append(block["code"])
        raise AssertionError(f"still blocked after {settled}")


# --------------------------------------------------------------------------- how the office settles each code


def _stops_in_progress(office: Office, block: dict) -> None:
    """Dispatch: a picked-up stop back to the pool, one on its way to a colleague."""
    for delivery_id in block["ids"]:
        if Delivery.query.get(delivery_id).status == DeliveryStatus.PICKED_UP:
            office.post(f"/dispatch/stops/{delivery_id}/unassign", {"reason": REASON})
        else:
            office.post(f"/dispatch/stops/{delivery_id}/assign", {"driver_id": office.colleague_id})


def _claims_pending(office: Office, block: dict) -> None:
    """Driver expenses: Reject."""
    for expense_id in block["ids"]:
        office.post(f"/driver-expenses/{expense_id}/reject", {"reason": "Not a business expense"})


def verify_cash(office: Office, session_id: int, counted: float) -> None:
    """Cash reconciliation: Verify with the counted cash."""
    office.post(
        f"/staff/cash-reconciliation/sessions/{session_id}/verify",
        {"verified_cash": counted, "reason_code": "cash_count_matched", "notes": ""},
    )


def _cash_in_hand(office: Office, block: dict) -> None:
    """The office counts what the row says he holds."""
    (session_id,) = block["ids"]
    verify_cash(office, session_id, block["amount"])


def _cash_unchecked(office: Office, block: dict) -> None:
    """Each handed-in session, counted as he declared it on its detail."""
    for session_id in block["ids"]:
        verify_cash(
            office, session_id, office.get(f"/staff/cash-reconciliation/sessions/{session_id}")["declared_cash"]
        )


def _bottle_transfer_open(office: Office, block: dict) -> None:
    """Bottle transfers: Cancel a pending one; Resolve a disputed one at what was declared, after taking the receiver
    off the colleague's trip he rides on (the resolve would open him a trip of his own)."""
    rows = {row["id"]: row for row in office.get("/bottles/transfers", driver_user_id=office.person_id)["items"]}
    rides = [settle["ids"] for settle in office.preview()["settles"] if settle["code"] == "co_trip"]
    for transfer_id in block["ids"]:
        row = rows[transfer_id]
        if row["status"] == DriverBottleTransferStatus.PENDING.value:
            office.post(f"/bottles/transfers/{transfer_id}/cancel", {"reason": REASON})
            continue
        for (session_id,) in rides:
            office.post(f"/bottles/sessions/{session_id}/members/{office.person_id}/remove", {"reason": REASON})
        rides = []
        declared = {line["kind"]: line["declared"] for line in row["lines"] if line["kind"] != "product"}
        office.post(
            f"/bottles/transfers/{transfer_id}/resolve",
            {
                "resolvedFull": declared.get("full", 0),
                "resolvedEmpty": declared.get("empty", 0),
                "resolvedUnits": [
                    {"productId": line["product_id"], "quantity": line["declared"]}
                    for line in row["lines"]
                    if line["kind"] == "product"
                ],
                "resolutionNotes": "Counted again at the depot",
            },
        )


def _trip_open(office: Office, block: dict) -> None:
    """Bottle tracking: Force close with the bottles counted at the warehouse, what the trip has on board."""
    for session_id in block["ids"]:
        session = office.get(f"/bottles/sessions/{session_id}")
        counted = session["full_bottles_on_board"] + session["empties_on_board"]
        office.post(
            f"/bottles/sessions/{session_id}/force-close",
            {"reason": REASON, "bottles_returned_to_warehouse": counted, "units_returned": []},
        )


def _stock_transfer_pending(office: Office, block: dict) -> None:
    """Van stock, Transfers: Cancel transfer."""
    for transfer_id in block["ids"]:
        office.post(f"/van-stock/transfers/{transfer_id}/cancel", {"reason": REASON})


def _on_van(office: Office, vehicle_id: int) -> dict:
    """`{product id: units}` the Van stock page shows on the van."""
    (van,) = [van for van in office.get("/van-stock")["vans"] if van["id"] == vehicle_id]
    return {line["product_id"]: line["balance"] for line in van["lines"]}


def _van_stock_held(office: Office, block: dict) -> None:
    """Van stock: Return, everything the page shows on the van taken back to the warehouse."""
    for vehicle_id in block["ids"]:
        lines = [{"product_id": pid, "quantity": n} for pid, n in _on_van(office, vehicle_id).items() if n]
        office.post(f"/van-stock/vehicles/{vehicle_id}/returns", {"lines": lines}, status=201)


def _recount_pending(office: Office, block: dict) -> None:
    """Van stock, Counts: the recount of the disputed count, each box counted as the van really holds."""
    for count_id in block["ids"]:
        (count,) = office.get("/van-stock/counts", id=count_id)["items"]
        vehicle_id = count["vehicle"]["id"]
        dialog = office.get("/van-stock/counts/new", vehicle_id=vehicle_id, recount_of_id=count_id)
        assert dialog["block_code"] is None, dialog
        on_van = _on_van(office, vehicle_id)
        lines = [{"product_id": p["product_id"], "counted": on_van.get(p["product_id"], 0)} for p in dialog["products"]]
        office.post(
            "/van-stock/counts", {"vehicle_id": vehicle_id, "lines": lines, "recount_of_id": count_id}, status=201
        )


def _stock_case_open(office: Office, block: dict) -> None:
    """Van stock, Cases: close the count's answer when it still waits for him, then write the units off."""
    for case_id in block["ids"]:
        (case,) = office.get("/van-stock/cases", id=case_id)["items"]
        if case["count_id"] is not None:
            (count,) = office.get("/van-stock/counts", id=case["count_id"])["items"]
            if count["can_close_answer"]:
                office.post(f"/van-stock/counts/{count['id']}/close-answer", {"reason": REASON})
        office.post(
            f"/van-stock/cases/{case_id}/decide",
            {"decision": "write_off", "note": "Not on the van", "reason": "lost"},
        )


def _customer_type_linked(office: Office, block: dict) -> None:
    """Place groups: take each of his addresses out of its group."""
    (user_id,) = block["ids"]
    grouped = UserAddress.query.filter(UserAddress.user_id == user_id, UserAddress.address_group_id.isnot(None))
    for address in grouped.order_by(UserAddress.id).all():
        response = office.client.delete(
            f"{ADMIN}/place-groups/{address.address_group_id}/addresses/{address.id}",
            json={"reason": REASON},
            headers=office.headers,
        )
        assert response.status_code == 200, response.get_json()


CLEARS = {
    "stops_in_progress": _stops_in_progress,
    "claims_pending": _claims_pending,
    "cash_in_hand": _cash_in_hand,
    "cash_unchecked": _cash_unchecked,
    "bottle_transfer_open": _bottle_transfer_open,
    "trip_open": _trip_open,
    "stock_transfer_pending": _stock_transfer_pending,
    "van_stock_held": _van_stock_held,
    "recount_pending": _recount_pending,
    "stock_case_open": _stock_case_open,
    "customer_type_linked": _customer_type_linked,
}


# --------------------------------------------------------------------------- the worlds


def world(db) -> SimpleNamespace:
    """Aziz, the driver who leaves; Bobur and Olim, colleagues who stay; a pump."""
    return SimpleNamespace(
        db=db,
        aziz=trip_driver(db, "Aziz", telegram_id="930000501"),
        bobur=trip_driver(db, "Bobur", telegram_id="930000502"),
        olim=trip_driver(db, "Olim", telegram_id="930000503"),
        pump=make_accessory(db),
        water=nineteen(db, trip_category(db)),
        vans=iter(make_van(db, f"Van {n}", f"01A{n:03d}BC") for n in range(1, 10)),
        alone=True,
    )


def collected(db, driver, water, amount) -> CashCollectionEvent:
    """`amount` collected by `driver` at a door, for an order he delivered, on his current cash session."""
    order = order_with_lines(db, trip_customer(db), [(water, 10)])
    return db.session.get(
        CashCollectionEvent, door_cash_on_trip(db, order, order.user, driver, total=amount, cash=amount)
    )


def _with_stops(w):
    for status in (DeliveryStatus.PICKED_UP, DeliveryStatus.IN_TRANSIT):
        delivery_for(w.db, order_with_lines(w.db, trip_customer(w.db), [(w.water, 2)]), w.aziz, status)


def _with_claims(w):
    session = DriverCashSession.query.filter_by(driver_user_id=w.aziz.id, status=DriverCashSessionStatus.OPEN).first()
    if session is None:
        session = add(
            w.db,
            DriverCashSession(session_id="CLEARS-OPEN", driver_user_id=w.aziz.id, status=DriverCashSessionStatus.OPEN),
        )
    insert_expense(w.db, session.id, w.aziz.id, 30000)


def _with_cash_in_hand(w):
    collected(w.db, w.aziz, w.water, 150000)


def _with_cash_unchecked(w):
    """A trip's cash he handed in that nobody counted yet."""
    session = collected(w.db, w.aziz, w.water, 100000).driver_cash_session
    add(
        w.db,
        DriverCashHandoff(driver_cash_session_id=session.id, amount=Decimal("100000"), recorded_by_user_id=w.aziz.id),
    )
    session.status, session.declared_cash = DriverCashSessionStatus.SUBMITTED, Decimal("100000")
    w.db.session.commit()


def _with_bottle_transfers(w):
    """Bobur sent him 3 full twice: one waits for his answer, he disputed the other. Alone, he rides on Olim's trip."""
    sent_from = trip(w.db, w.bobur, bottles=20, status=DriverBottleSessionStatus.CLOSED)
    sent_from.bottles_transferred_out = 6
    for status in (DriverBottleTransferStatus.PENDING, DriverBottleTransferStatus.DISPUTED):
        add(
            w.db,
            DriverBottleTransfer(
                sender_session_id=sent_from.id,
                sender_driver_id=w.bobur.id,
                receiver_driver_id=w.aziz.id,
                declared_quantity=3,
                status=status,
            ),
        )
    if w.alone:
        member(w.db, trip(w.db, w.olim, bottles=20), w.aziz)


def _with_trip(w):
    trip(w.db, w.aziz, bottles=10)


def _with_stock_transfer(w):
    pending_transfer(w.db, next(w.vans), w.bobur, w.aziz)


def _with_van_stock(w):
    van = next(w.vans)
    trip_on_van(w.db, w.aziz, van, status="closed")
    put_on_van(w.db, van, w.pump, 3)


def _with_recount(w):
    """He disagreed with an office count of a van; the recount was asked for."""
    counter = make_user(w.db, role=UserRole.MANAGER)
    add(
        w.db,
        StockCount(
            vehicle_id=next(w.vans).id,
            kind=StockCountKind.OFFICE.value,
            counter_user_id=counter.id,
            answering_driver_id=w.aziz.id,
            answer=StockCountAnswer.DISAGREED.value,
            answered_at=datetime.now(UTC),
            recount_pending=True,
        ),
    )


def _with_stock_case(w, client, headers):
    """An office count found none of the one pump on his van; he has not answered it."""
    van = next(w.vans)
    trip_on_van(w.db, w.aziz, van, status="closed")
    put_on_van(w.db, van, w.pump, 1)
    response = office_count(client, headers, van, [(w.pump, 0)])
    assert response.status_code == 201, response.get_json()


def _with_old_staff_type(w):
    """His account still stores the retired type `staff` with a workplace subtype, and an address in a place group."""
    w.aziz.user_type, w.aziz.entity_subtype = UserType.STAFF, EntitySubtype.WORKPLACE
    places.group_of(w.db, places.pinned_address(w.db, w.aziz, places.BASE_LAT, places.BASE_LNG))


ADDS = {
    "stops_in_progress": _with_stops,
    "claims_pending": _with_claims,
    "cash_in_hand": _with_cash_in_hand,
    "cash_unchecked": _with_cash_unchecked,
    "bottle_transfer_open": _with_bottle_transfers,
    "trip_open": _with_trip,
    "stock_transfer_pending": _with_stock_transfer,
    "van_stock_held": _with_van_stock,
    "recount_pending": _with_recount,
    "stock_case_open": _with_stock_case,
    "customer_type_linked": _with_old_staff_type,
}

# What settling a code can open in its turn: resolving a transfer he never counted opens him a trip.
THEN = {"bottle_transfer_open": ["trip_open"]}


def build(w, code, client, headers):
    if code == "stock_case_open":
        _with_stock_case(w, client, headers)
    else:
        ADDS[code](w)


def refused_for(client, db, headers, person_id, codes):
    """The removal is refused with exactly `codes`, and nothing is written."""
    before = every_row(db)
    response = ask_to_remove(client, headers, person_id)
    body = response.get_json()
    assert (response.status_code, body["error_code"]) == (409, "STAFF_DEPARTURE_BLOCKED"), body
    assert [block["code"] for block in body["details"]["departure"]["blocks"]] == codes
    assert every_row(db) == before


# --------------------------------------------------------------------------- the tests


def test_every_block_code_has_a_way_out():
    """A new code cannot arrive without a world here and a way for the office to settle it."""
    assert tuple(CLEARS) == BLOCK_CODES
    assert tuple(ADDS) == BLOCK_CODES


@pytest.mark.parametrize("code", BLOCK_CODES)
def test_the_office_clears_it_alone(client, db, admin_claim_headers, code):
    w = world(db)
    build(w, code, client, admin_claim_headers)
    office = Office(client, admin_claim_headers, w.aziz.id, w.bobur.id)

    refused_for(client, db, admin_claim_headers, w.aziz.id, [code])

    assert office.work_down() == [code, *THEN.get(code, [])]
    departure = remove_from_staff(client, admin_claim_headers, w.aziz.id)["departure"]
    assert departure["user_id"] == w.aziz.id


def test_a_person_with_every_block_can_be_removed_in_the_listed_order(client, db, admin_claim_headers):
    """One driver holding every block at once. His own trip is open, so he rides on nobody's, and the disputed
    transfer lands on that trip: settling it opens nothing new."""
    w = world(db)
    w.alone = False
    # The handed-in session first: every later collection lands on the session he has now.
    for code in ("cash_unchecked", *(code for code in BLOCK_CODES if code != "cash_unchecked")):
        build(w, code, client, admin_claim_headers)
    office = Office(client, admin_claim_headers, w.aziz.id, w.bobur.id)

    refused_for(client, db, admin_claim_headers, w.aziz.id, list(BLOCK_CODES))

    assert office.work_down() == list(BLOCK_CODES)
    remove_from_staff(client, admin_claim_headers, w.aziz.id)
    db.session.expire_all()
    account = db.session.get(User, w.aziz.id)
    assert (account.role, account.staff_roles) == (UserRole.CUSTOMER, [])
