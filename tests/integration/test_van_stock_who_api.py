"""Who answers for a van, and which van a driver delivers from (spec 2026-11-18 §6.12).

Driven through the driver's `GET /staff/stock/mine` and the van rows of the admin `GET /admin/van-stock`. Trips are
joined through the real join-request and approve routes and closed through the real close route with the body the
staff bot sends. A test about who takes the van opens through the real open route (`open_trip`, the bot's body);
the rest start from the setup-only `trip_on_van`.
"""

import pytest

from business_app.models.bottle import DriverBottleSession
from business_app.models.delivery import DeliveryPerson
from business_app.serializers.sales_serializers import _iso
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.van_stock_service import VanStockService
from shared.enums import DeliveryStatus, OrderStatus
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures are used by name)
    make_accessory,
    make_van,
    mine,
    open_trip,
    put_on_van,
    stock_page,
    trip_on_van,
)
from tests.integration.trip_unit_builders import (  # noqa: F401  (`big` is a fixture)
    big,
    delivery_for,
    order_with_lines,
    trip,
    trip_customer,
    trip_driver,
)

pytestmark = pytest.mark.integration

CLOSE = "/api/v1/staff/bottles/session/close"
JOIN_REQUEST = "/api/v1/staff/bottles/session/join-request"
APPROVE = JOIN_REQUEST + "/approve"
MOVEMENTS = "/api/v1/admin/van-stock/movements"
DELIVERY_PERSON = "/api/v1/admin/staff/delivery-persons/{}"
USER_STATUS = "/api/v1/admin/users/{}/status"


@pytest.fixture
def aziz(db):
    return trip_driver(db, "Aziz", telegram_id="910000001")


@pytest.fixture
def bobur(db):
    return trip_driver(db, "Bobur", telegram_id="910000002")


def _opened(client, app, db, driver, van):
    """`driver` opens a trip on `van` through the real route, with no water (a trip on a van may load none)."""
    r = open_trip(client, app, driver, vehicle_id=van.id, lines=[])
    assert r.status_code == 201, r.get_json()
    return db.session.get(DriverBottleSession, r.get_json()["data"]["id"])


def _join(client, app, owner, rider, session):
    """The rider asks to join the owner's trip and the owner approves, through the staff bot's two routes."""
    asked = client.post(JOIN_REQUEST, json={"session_id": session.id}, headers=driver_headers(app, rider))
    assert asked.status_code == 200, asked.get_json()
    approved = client.post(
        APPROVE, json={"session_id": session.id, "requester_id": rider.id}, headers=driver_headers(app, owner)
    )
    assert approved.status_code == 200, approved.get_json()


def _close(client, app, owner, big):
    """The owner closes his trip with the staff bot's body: nothing was loaded, so 0 back on the returnable line."""
    closed = client.post(
        CLOSE, json={"lines": [{"product_id": big.id, "quantity": 0}]}, headers=driver_headers(app, owner)
    )
    assert closed.status_code == 200, closed.get_json()


def _van_row(client, headers, van):
    return next(row for row in stock_page(client, headers)["vans"] if row["id"] == van.id)


def _stop(db, driver, product, quantity, status=DeliveryStatus.IN_TRANSIT):
    """A stop of `driver` carrying `quantity` of `product`, its delivery at `status` (setup only)."""
    order = order_with_lines(db, trip_customer(db), [(product, quantity)], status=OrderStatus.OUT_FOR_DELIVERY)
    return delivery_for(db, order, driver, status)


def _no_van(reason):
    return {
        "vehicle": None,
        "reason": reason,
        "is_accountable": False,
        "accountable_driver_name": None,
        "lines": [],
        "last_count": None,
        "cases_needing_explanation": [],
        "pending_transfers_in": 0,
        "pending_transfers_out": 0,
        "can_give": False,
    }


# --------------------------------------------------------------------------- #
# Who answers, and which van a driver delivers from
# --------------------------------------------------------------------------- #


def test_the_opener_answers_and_delivers_from_the_van(client, app, db, aziz, manager_claim_headers):
    van = make_van(db)
    pump = make_accessory(db)
    session = _opened(client, app, db, aziz, van)
    put_on_van(db, van, pump, 3)

    assert mine(client, app, aziz) == {
        "vehicle": {"id": van.id, "name": "Damas", "plate_number": "01A123BC"},
        "reason": None,
        "is_accountable": True,
        "accountable_driver_name": "Aziz",
        "lines": [{"product_id": pump.id, "name": "Qo'l nasosi", "on_board": 3, "promised": 0, "free": 3}],
        "last_count": None,
        "cases_needing_explanation": [],
        "pending_transfers_in": 0,
        "pending_transfers_out": 0,
        "can_give": False,
    }
    assert _van_row(client, manager_claim_headers, van) == {
        "id": van.id,
        "name": "Damas",
        "plate_number": "01A123BC",
        "accountable_driver": {"id": aziz.id, "name": "Aziz", "since": _iso(session.started_at)},
        "open_trip": {"id": session.id, "crew": ["Aziz"]},
        "lines": [{"product_id": pump.id, "balance": 3, "free": 3}],
        "last_count": None,
        "open_cases": 0,
        "pending_transfers": 0,
        "deactivate_block_code": "holds_units",
        "load_block_code": None,
    }
    # The ledger records who answered for the van at the moment of each movement.
    r = client.get(MOVEMENTS, query_string={"vehicle_id": van.id}, headers=manager_claim_headers)
    [load] = r.get_json()["data"]["items"]
    assert (load["type"], load["accountable_driver_id"], load["accountable_driver_name"]) == ("load", aziz.id, "Aziz")


def test_a_co_driver_delivers_from_the_trips_van_but_does_not_answer(
    client, app, db, aziz, bobur, manager_claim_headers
):
    van = make_van(db)
    pump = make_accessory(db)
    session = trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 2)
    _join(client, app, aziz, bobur, session)

    seen = mine(client, app, bobur)
    assert (seen["vehicle"]["id"], seen["reason"], seen["is_accountable"], seen["accountable_driver_name"]) == (
        van.id,
        None,
        False,
        "Aziz",
    )
    assert seen["lines"] == [{"product_id": pump.id, "name": "Qo'l nasosi", "on_board": 2, "promised": 0, "free": 2}]
    assert seen["can_give"] is False
    row = _van_row(client, manager_claim_headers, van)
    assert row["accountable_driver"]["id"] == aziz.id
    assert row["open_trip"] == {"id": session.id, "crew": ["Aziz", "Bobur"]}
    assert VanStockService.drivers_on(van.id) == [aziz.id, bobur.id]


def test_after_close_the_closer_still_answers_and_delivers(client, app, db, aziz, bobur, big, manager_claim_headers):
    van = make_van(db)
    session = trip_on_van(db, aziz, van)
    _join(client, app, aziz, bobur, session)

    _close(client, app, aziz, big)

    seen = mine(client, app, aziz)
    assert (seen["vehicle"]["id"], seen["reason"], seen["is_accountable"], seen["accountable_driver_name"]) == (
        van.id,
        None,
        True,
        "Aziz",
    )
    assert mine(client, app, bobur) == _no_van("no_trip")
    row = _van_row(client, manager_claim_headers, van)
    assert (row["accountable_driver"]["id"], row["open_trip"], row["deactivate_block_code"]) == (aziz.id, None, None)
    assert VanStockService.drivers_on(van.id) == [aziz.id]


def test_a_reopened_trip_gives_trip_reopened(client, app, db, aziz, admin_user, manager_claim_headers):
    van = make_van(db)
    session = trip_on_van(db, aziz, van, status="closed")
    BottleTrackingService().reopen_session(session.id, admin_user.id, reason="Order edited after delivery")

    assert mine(client, app, aziz) == _no_van("trip_reopened")
    row = _van_row(client, manager_claim_headers, van)
    # He still answers for the van (its latest trip is his, whatever its status), but a reopened trip is never the
    # van's open trip, and nobody delivers from the van through it.
    assert (row["accountable_driver"]["id"], row["open_trip"]) == (aziz.id, None)
    assert VanStockService.drivers_on(van.id) == []


def test_a_trip_without_a_van_gives_trip_no_vehicle(client, app, db, aziz):
    trip(db, aziz)

    assert mine(client, app, aziz) == _no_van("trip_no_vehicle")


def test_a_driver_who_never_had_a_trip_has_no_trip(client, app, aziz):
    assert mine(client, app, aziz) == _no_van("no_trip")


def test_a_later_trip_without_a_van_leaves_no_van_to_deliver_from(client, app, db, aziz, big):
    """The spec's literal reading: with no trip, a driver delivers from the van of his LATEST trip. A later trip with
    no van (say one opened by receiving a hand-off, then closed) gives `no_trip`, though he still answers for van X."""
    van = make_van(db)
    trip_on_van(db, aziz, van)
    _close(client, app, aziz, big)
    trip(db, aziz)  # a later trip of his, with no van
    _close(client, app, aziz, big)

    assert VanStockService.vehicle_for(aziz.id) == (None, "no_trip")
    assert VanStockService.accountable_driver(van.id) == aziz.id
    seen = mine(client, app, aziz)
    assert (seen["vehicle"], seen["reason"], seen["is_accountable"]) == (None, "no_trip", False)


def test_the_page_lists_active_vans_only(client, db, manager_claim_headers):
    active = make_van(db, "Damas", "01A123BC")
    make_van(db, "Labo", "01B456CD", is_active=False)

    assert [row["id"] for row in stock_page(client, manager_claim_headers)["vans"]] == [active.id]


def test_van_1_then_van_2_draws_from_van_2_only(client, app, db, aziz, big, manager_claim_headers):
    van1 = make_van(db, "Damas", "01A123BC")
    van2 = make_van(db, "Labo", "01B456CD")
    _opened(client, app, db, aziz, van1)
    _close(client, app, aziz, big)
    _opened(client, app, db, aziz, van2)
    _close(client, app, aziz, big)

    seen = mine(client, app, aziz)
    assert (seen["vehicle"]["id"], seen["is_accountable"]) == (van2.id, True)
    assert VanStockService.accountable_driver(van1.id) == aziz.id
    assert VanStockService.drivers_on(van1.id) == []
    assert VanStockService.drivers_on(van2.id) == [aziz.id]
    rows = {row["id"]: row for row in stock_page(client, manager_claim_headers)["vans"]}
    assert rows[van1.id]["accountable_driver"]["id"] == aziz.id


def test_another_driver_opening_on_the_van_takes_it_over(client, app, db, aziz, bobur, big, manager_claim_headers):
    van = make_van(db)
    _opened(client, app, db, aziz, van)
    _close(client, app, aziz, big)
    session = _opened(client, app, db, bobur, van)

    assert mine(client, app, aziz) == _no_van("no_trip")
    seen = mine(client, app, bobur)
    assert (seen["vehicle"]["id"], seen["is_accountable"]) == (van.id, True)
    row = _van_row(client, manager_claim_headers, van)
    assert (row["accountable_driver"]["id"], row["open_trip"]["id"]) == (bobur.id, session.id)


@pytest.mark.parametrize("how", ["driver_profile", "user_account"])
def test_a_deactivated_last_driver_leaves_an_empty_van_with_nobody(
    client, app, db, aziz, big, manager_claim_headers, how
):
    van = make_van(db)
    trip_on_van(db, aziz, van)
    _close(client, app, aziz, big)

    if how == "driver_profile":
        person = DeliveryPerson.query.filter_by(user_id=aziz.id).one()
        r = client.put(DELIVERY_PERSON.format(person.id), json={"is_active": False}, headers=manager_claim_headers)
    else:
        r = client.put(USER_STATUS.format(aziz.id), json={"status": "inactive"}, headers=manager_claim_headers)
    assert r.status_code == 200, r.get_json()

    row = _van_row(client, manager_claim_headers, van)
    assert (row["accountable_driver"], row["open_trip"]) == (None, None)
    assert VanStockService.accountable_driver(van.id) is None
    assert VanStockService.drivers_on(van.id) == []
    assert VanStockService.vehicle_for(aziz.id).vehicle_id is None


# --------------------------------------------------------------------------- #
# Free units: the van's balance less the units on its drivers' stops under way
# --------------------------------------------------------------------------- #


def test_free_units_subtract_stops_under_way(client, app, db, aziz, bobur, manager_claim_headers):
    van = make_van(db)
    pump = make_accessory(db)
    session = trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 5)
    _join(client, app, aziz, bobur, session)
    _stop(db, aziz, pump, 1)  # In transit: promised
    _stop(db, bobur, pump, 2, DeliveryStatus.ARRIVED)  # the co-driver's stop at the door: promised too
    _stop(db, aziz, pump, 4, DeliveryStatus.ASSIGNED)  # not set off yet: not promised

    line = {"product_id": pump.id, "name": "Qo'l nasosi", "on_board": 5, "promised": 3, "free": 2}
    assert mine(client, app, aziz)["lines"] == [line]
    assert mine(client, app, bobur)["lines"] == [line]
    assert _van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 5, "free": 2}]
    assert VanStockService.free_units(van.id, pump.id) == 2


def test_an_over_promised_van_publishes_free_0(client, app, db, aziz, manager_claim_headers):
    van = make_van(db)
    pump = make_accessory(db)
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 1)
    _stop(db, aziz, pump, 3)

    assert mine(client, app, aziz)["lines"] == [
        {"product_id": pump.id, "name": "Qo'l nasosi", "on_board": 1, "promised": 3, "free": 0}
    ]
    assert _van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 1, "free": 0}]
    assert VanStockService.free_units(van.id, pump.id) == -2  # the raw difference, for internal comparisons


def test_a_retired_accessory_is_listed_only_while_the_van_has_business_with_it(
    client, app, db, aziz, manager_claim_headers
):
    van = make_van(db)
    pump = make_accessory(db, name="A pump")  # active, nothing on the van: listed
    gone = make_accessory(db, name="B gone")  # retired, nothing on the van: dropped
    held = make_accessory(db, name="C held")  # retired, still on the van: listed
    owed = make_accessory(db, name="D owed")  # retired, on a stop under way: listed
    trip_on_van(db, aziz, van)
    put_on_van(db, van, held, 2)
    _stop(db, aziz, owed, 1)
    for product in (gone, held, owed):
        product.is_active = False
    db.session.commit()

    assert mine(client, app, aziz)["lines"] == [
        {"product_id": pump.id, "name": "A pump", "on_board": 0, "promised": 0, "free": 0},
        {"product_id": held.id, "name": "C held", "on_board": 2, "promised": 0, "free": 2},
        {"product_id": owed.id, "name": "D owed", "on_board": 0, "promised": 1, "free": 0},
    ]
    assert _van_row(client, manager_claim_headers, van)["lines"] == [
        {"product_id": pump.id, "balance": 0, "free": 0},
        {"product_id": held.id, "balance": 2, "free": 2},
        {"product_id": owed.id, "balance": 0, "free": 0},
    ]


def test_free_units_leave_out_the_stop_being_judged(db, aziz):
    van = make_van(db)
    pump = make_accessory(db)
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 1)
    delivery = _stop(db, aziz, pump, 1)

    assert VanStockService.free_units(van.id, pump.id) == 0
    assert VanStockService.free_units(van.id, pump.id, exclude_delivery_id=delivery.id) == 1


def test_a_stop_of_a_driver_on_another_van_does_not_count(db, aziz, bobur):
    van = make_van(db, "Damas", "01A123BC")
    other = make_van(db, "Labo", "01B456CD")
    pump = make_accessory(db)
    trip_on_van(db, aziz, van)
    trip_on_van(db, bobur, other)
    put_on_van(db, van, pump, 2)
    _stop(db, bobur, pump, 1)

    assert VanStockService.free_units(van.id, pump.id) == 2
    assert VanStockService.free_units(other.id, pump.id) == -1  # over-promised: never clamped


# --------------------------------------------------------------------------- #
# drivers_on is derived from vehicle_for, never a second definition
# --------------------------------------------------------------------------- #


def test_drivers_on_equals_every_driver_whose_vehicle_for_is_the_van(client, app, db, big, admin_user):
    drivers = [trip_driver(db, f"Driver{n}", telegram_id=f"92000000{n}") for n in range(8)]
    a, b, c, d, e, f, g, h = drivers
    crew_van, closed_van, handed_van, reopened_van, gone_van, empty_van = (
        make_van(db, name, f"01X{n:03d}AA")
        for n, name in enumerate(("Crew", "Closed", "Handed", "Reopened", "Gone", "Empty"))
    )
    # An open trip with a co-driver.
    _join(client, app, a, b, trip_on_van(db, a, crew_van))
    # A closed trip: its opener still answers and delivers from the van.
    trip_on_van(db, c, closed_van)
    _close(client, app, c, big)
    # Two closed trips in turn: the later opener answers; the earlier one has no van.
    trip_on_van(db, d, handed_van)
    _close(client, app, d, big)
    trip_on_van(db, e, handed_van)
    _close(client, app, e, big)
    # A reopened trip: no van for stock.
    reopened = trip_on_van(db, f, reopened_van, status="closed")
    BottleTrackingService().reopen_session(reopened.id, admin_user.id, reason="Order edited after delivery")
    # The last driver deactivated: nobody.
    trip_on_van(db, g, gone_van)
    _close(client, app, g, big)
    DeliveryPerson.query.filter_by(user_id=g.id).one().is_active = False
    db.session.commit()
    # A trip with no van.
    trip(db, h)

    vans = (crew_van, closed_van, handed_van, reopened_van, gone_van, empty_van)
    answers = {driver.id: VanStockService.vehicle_for(driver.id).vehicle_id for driver in drivers}
    for van in vans:
        assert VanStockService.drivers_on(van.id) == sorted(
            driver_id for driver_id, vehicle_id in answers.items() if vehicle_id == van.id
        ), van.name
    # The world is not trivial: a crew of two, one closer each, and four vans nobody delivers from.
    assert [len(VanStockService.drivers_on(van.id)) for van in vans] == [2, 1, 1, 0, 0, 0]


def test_stock_mine_is_for_drivers_only(client, operator_auth_headers):
    r = client.get("/api/v1/staff/stock/mine", headers=operator_auth_headers)

    assert (r.status_code, r.get_json()["error_code"]) == (403, "STAFF_NO_ROLE")
