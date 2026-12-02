"""Opening the bottle trip on a van (spec 2026-11-18 §6.18, lock order §6.20).

Driven through the routes the staff bot calls, with its bodies: `GET /staff/bottles/session/load-screen` (its one read
at Load: the 10 L keys plus `vehicles`, `preselected_vehicle_id`, `van_free_to_open` and `van_line`) and
`POST /staff/bottles/session/open` with `{"lines", "vehicle_id", "handover_lines"}` (`open_trip`). Trips close
through the real close route; a co-driver rides along through the setup builder (the join routes are tested
elsewhere). Celery publishes are read from the `enqueued` recorder; nothing else is faked.

Whether a handover count is asked, and its boxes, have one answer (`handover_count_products`), which the preview
publishes and `open_block` compares the open's lines with. The count itself is tested in
test_trip_open_handover_count_api.py.
"""

import json
import re

import pytest

from business_app.models.bottle import DriverBottleSession
from business_app.models.user import User
from business_app.models.van_stock import StockCount
from business_app.models.vehicle import Vehicle
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.inventory_service import InventoryService
from business_app.services.staff_service import StaffService
from business_app.services.van_stock_service import VanStockService
from shared.enums import DeliveryStatus, OrderStatus
from staff_bot.api_client import StaffAPIClient
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures are used by name)
    OPEN_TRIP,
    aziz,
    bobur,
    close_trip,
    load_screen,
    make_accessory,
    make_van,
    mine,
    office_count,
    open_trip,
    pending_transfer,
    pump,
    put_on_van,
    ride_along,
    trip_on_van,
    van,
)
from tests.integration._van_stock_helpers import handed_over as _handed_over
from tests.integration._van_stock_helpers import open_blocked as _blocked
from tests.integration._van_stock_helpers import opened as _opened
from tests.integration._van_stock_helpers import water as _water
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import (  # noqa: F401  (`big`, `small` are fixtures)
    CONFIRM,
    big,
    bot_body,
    delivery_for,
    order_with_lines,
    sent_transfer,
    small,
    staff_headers,
    trip,
    trip_customer,
    trip_driver,
)

pytestmark = pytest.mark.integration

ADMIN_SESSIONS = "/api/v1/admin/bottles/sessions"

COUNT_ANSWER = "/api/v1/staff/stock/counts/{}/answer"
RESOLVE = "/api/v1/admin/bottles/transfers/{}/resolve"
STAFF_STATUS = "/api/v1/staff/delivery/{}/status"
VAN_KEYS = {"vehicles", "preselected_vehicle_id", "van_free_to_open", "van_line"}
NO_VAN_LINE = {"kind": "none", "vehicle_id": None, "owner_name": None, "session_id": None}
PUMP_PRICE = 60000


@pytest.fixture
def kamol(db):
    return trip_driver(db, "Kamol", telegram_id="910000003")


def _row(van, *, count=(), accountable=None):
    """One `vehicles` row of a van with no open trip and no refusal, as the load screen publishes it; `accountable`
    is the driver who answers for the van (None: a van nobody opened a trip on yet)."""
    return {
        "id": van.id,
        "name": van.name,
        "plate_number": van.plate_number,
        "open_trip_id": None,
        "open_trip_driver_name": None,
        "accountable_driver_name": accountable.full_name if accountable is not None else None,
        "handover_count_products": [{"product_id": p.id, "name": p.name} for p in count],
        "block_code": None,
        "empty_load_ok": True,
    }


def _on_the_way(db, driver, lines):
    """A cash stop of `driver` carrying `(product, quantity)` lines, set off On the way (setup only)."""
    order = order_with_lines(db, trip_customer(db), lines, status=OrderStatus.OUT_FOR_DELIVERY)
    return delivery_for(db, order, driver, DeliveryStatus.IN_TRANSIT)


def _trips_of(driver):
    return DriverBottleSession.query.filter_by(driver_user_id=driver.id).order_by(DriverBottleSession.id).all()


# --------------------------------------------------------------------------- #
# The load screen and the open
# --------------------------------------------------------------------------- #


def test_one_free_van_is_preselected_and_opening_on_it_makes_the_opener_accountable(
    client, app, db, aziz, van, big, enqueued
):
    ls = load_screen(client, app, aziz)  # the bot's one read at Load
    assert ls["refusal"] is None and ls["preselected_vehicle_id"] == van.id and ls["van_free_to_open"] is True
    assert ls["vehicles"] == [_row(van)]
    assert ls["van_line"] == {"kind": "preselected", "vehicle_id": van.id, "owner_name": None, "session_id": None}

    data = _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))

    assert data["vehicle"] == {"id": van.id, "name": "Damas", "plate_number": "01A123BC"}  # serialize_bottle_session
    assert data["bottles_loaded"] == 10
    assert mine(client, app, aziz)["is_accountable"] is True
    assert VanStockService.open_trip(van.id).id == data["id"]


def test_the_load_screen_keeps_the_10_l_keys(client, app, db, aziz, bobur, kamol, big, small):
    """Adding a van leaves the 10 L keys alone: `lines`, `products`, `refusal` (its `lines` and `units` included) and
    `open_session` are byte for byte what the same screen gave before the van existed, for a free driver, a driver
    on his own trip and a co-driver. The byte guard against the payload as it was before this build is the recorded
    fixtures (`test_trip_lines_fixtures.py`, `load_screen_*`)."""
    trip(db, bobur, bottles=40, units={small.id: 12})  # Bobur's own open trip (no van)
    ride_along(db, trip(db, kamol, bottles=20, units={small.id: 4}), aziz)  # Aziz co-drives Kamol's
    drivers = (aziz, bobur, trip_driver(db, "Dilshod", telegram_id="910000004"))
    before = {d.id: load_screen(client, app, d) for d in drivers}

    van = make_van(db)
    after = {d.id: load_screen(client, app, d) for d in drivers}

    for d in drivers:
        assert set(after[d.id]) == set(before[d.id]) == {"lines", "products", "refusal", "open_session"} | VAN_KEYS
        for key in ("lines", "products", "refusal", "open_session"):
            assert json.dumps(after[d.id][key], sort_keys=True) == json.dumps(before[d.id][key], sort_keys=True)
    assert after[aziz.id]["refusal"]["lines"] and after[aziz.id]["refusal"]["units"]
    free = after[drivers[2].id]
    assert (free["vehicles"], free["preselected_vehicle_id"]) == ([_row(van)], van.id)
    for refused in (aziz, bobur):  # a co-driver, or a driver with an open trip, gets no vans
        assert (after[refused.id]["vehicles"], after[refused.id]["preselected_vehicle_id"]) == ([], None)
        assert (after[refused.id]["van_free_to_open"], after[refused.id]["van_line"]) == (False, None)


def test_with_no_active_van_the_load_screen_offers_none_and_the_trip_opens_without_one(
    client, app, db, aziz, big, enqueued
):
    make_van(db, "Old", "01Z999ZZ", is_active=False)

    ls = load_screen(client, app, aziz)

    assert (ls["vehicles"], ls["preselected_vehicle_id"], ls["van_free_to_open"]) == ([], None, False)
    assert ls["van_line"] == NO_VAN_LINE
    assert _opened(open_trip(client, app, aziz, lines=_water(big)))["vehicle"] is None


def test_several_free_vans_preselect_the_one_he_answers_for_else_he_chooses(
    client, app, db, aziz, bobur, big, enqueued
):
    damas, labo = make_van(db), make_van(db, "Labo", "01B456CD")

    assert load_screen(client, app, aziz)["van_line"] == {**NO_VAN_LINE, "kind": "choose"}
    _opened(open_trip(client, app, aziz, vehicle_id=labo.id, lines=_water(big)))
    close_trip(client, app, aziz, _water(big))

    ls = load_screen(client, app, aziz)
    assert (ls["preselected_vehicle_id"], ls["van_line"]["kind"]) == (labo.id, "preselected")
    assert [row["id"] for row in ls["vehicles"]] == [damas.id, labo.id]  # by name
    assert load_screen(client, app, bobur)["preselected_vehicle_id"] is None


def test_a_lone_free_van_the_driver_cannot_open_on_is_not_preselected(
    client, app, db, aziz, bobur, van, big, pump, enqueued
):
    """Preselection names only a van he can open on (no trip, no block): a lone free van under `stop_under_way`
    (Aziz delivers a pump from it after his close) is listed with its block, and the driver chooses."""
    _handed_over(client, app, db, aziz, van, big, pump)
    _on_the_way(db, aziz, [(pump, 1)])

    ls = load_screen(client, app, bobur)

    [row] = ls["vehicles"]
    assert (row["open_trip_id"], row["block_code"], row["empty_load_ok"]) == (None, "stop_under_way", False)
    assert (ls["preselected_vehicle_id"], ls["van_line"]) == (None, {**NO_VAN_LINE, "kind": "choose"})
    assert ls["van_free_to_open"] is True  # no trip on it: the water-receive line still reads it as free


def test_the_same_drivers_next_trip_asks_no_count(client, app, db, aziz, van, big, pump, enqueued):
    _handed_over(client, app, db, aziz, van, big, pump)

    ls = load_screen(client, app, aziz)

    assert ls["vehicles"] == [_row(van, accountable=aziz)]
    assert _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))["vehicle"]["id"] == van.id


def test_another_driver_on_a_van_with_nothing_on_record_asks_no_count(
    client, app, db, aziz, bobur, van, big, pump, enqueued
):
    _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))
    close_trip(client, app, aziz, _water(big))

    assert load_screen(client, app, bobur)["vehicles"] == [_row(van, accountable=aziz)]
    _opened(open_trip(client, app, bobur, vehicle_id=van.id, lines=_water(big)))
    assert (mine(client, app, bobur)["is_accountable"], mine(client, app, aziz)["is_accountable"]) == (True, False)


def test_a_van_with_units_names_products_and_no_figure(client, app, db, aziz, bobur, van, big, pump, enqueued):
    retired = make_accessory(db, name="Ruchka")
    retired.is_active = False
    db.session.commit()
    _handed_over(client, app, db, aziz, van, big, pump, n=3)
    put_on_van(db, van, retired, 1)

    ls = load_screen(client, app, bobur)

    [row] = ls["vehicles"]
    # The boxes are `count_products()`: the active pump and the retired handle still holding a unit.
    assert row["handover_count_products"] == [
        {"product_id": pump.id, "name": "Qo'l nasosi"},
        {"product_id": retired.id, "name": "Ruchka"},
    ]
    assert row == _row(van, count=[pump, retired], accountable=aziz)
    text = json.dumps(ls["vehicles"])
    assert all(word not in text for word in ('"quantity"', '"balance"', '"on_board"', '"counted"'))


def test_the_preview_and_the_open_read_one_answer(client, app, db, aziz, bobur, kamol, pump, big, enqueued):
    """For every van, the open compares its lines with what the preview published: exactly those products is not
    `handover_count_changed`; any other set (none, or one extra) is."""
    plain = make_van(db, "Plain", "01P000PP")  # nobody ever opened on it
    own = make_van(db, "Own", "01O000OO")  # Kamol's own van, with units
    handed = make_van(db, "Handed", "01H000HH")  # Aziz's van, with units: Kamol must count
    empty_handed = make_van(db, "Empty", "01E000EE")  # Bobur's van, nothing on record
    _handed_over(client, app, db, kamol, own, big, pump)
    _handed_over(client, app, db, aziz, handed, big, pump)
    _opened(open_trip(client, app, bobur, vehicle_id=empty_handed.id, lines=_water(big)))
    close_trip(client, app, bobur, _water(big))
    extra = make_accessory(db, name="Ruchka")

    rows = {row["id"]: row for row in load_screen(client, app, kamol)["vehicles"]}
    assert rows[handed.id]["handover_count_products"] == [
        {"product_id": pump.id, "name": "Qo'l nasosi"},
        {"product_id": extra.id, "name": "Ruchka"},
    ]
    assert [rows[v.id]["handover_count_products"] for v in (plain, own, empty_handed)] == [[], [], []]

    for vehicle in (plain, own, handed, empty_handed):
        previewed = [{"product_id": p["product_id"], "counted": 1} for p in rows[vehicle.id]["handover_count_products"]]
        one_more = previewed + [{"product_id": extra.id if not previewed else 999999, "counted": 0}]
        for lines in [one_more] + ([previewed[1:], []] if previewed else []):
            _blocked(
                open_trip(client, app, kamol, vehicle_id=vehicle.id, handover_lines=lines), "handover_count_changed"
            )
        locked = [p.id for p in VanStockService.count_products()]  # what the open's step 1 locks
        block = VanStockService.open_block(vehicle.id, kamol.id, handover_lines=previewed, locked_product_ids=locked)
        assert block is None

    # With exactly the previewed boxes, the van that needs a count opens and takes it; a van that needs none opens.
    opened = _opened(
        open_trip(
            client,
            app,
            kamol,
            vehicle_id=handed.id,
            handover_lines=[{"product_id": p.id, "counted": 2} for p in (pump, extra)],
        )
    )
    assert opened["vehicle"]["id"] == handed.id
    assert StockCount.query.filter_by(kind="handover", incoming_session_id=opened["id"]).count() == 1
    close_trip(client, app, kamol)
    assert _opened(open_trip(client, app, kamol, vehicle_id=own.id, lines=_water(big)))["vehicle"]["id"] == own.id


def test_an_open_whose_count_need_changed_is_refused_handover_count_changed(
    client, app, db, aziz, bobur, van, big, pump, enqueued
):
    """Review Focus 5: the preview asked no count (nothing on record), then a load put units on the van."""
    _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))
    close_trip(client, app, aziz, _water(big))
    assert load_screen(client, app, bobur)["vehicles"][0]["handover_count_products"] == []

    put_on_van(db, van, pump, 2)

    _blocked(open_trip(client, app, bobur, vehicle_id=van.id, lines=_water(big)), "handover_count_changed")
    assert _trips_of(bobur) == []
    assert load_screen(client, app, bobur)["vehicles"][0]["handover_count_products"] == [
        {"product_id": pump.id, "name": "Qo'l nasosi"}
    ]


# --------------------------------------------------------------------------- #
# The refusals
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "code,block",
    [
        ("vehicle_busy", "vehicle_busy"),
        ("vehicle_inactive", "vehicle_inactive"),
        ("stop_under_way_outgoing", "stop_under_way"),
        ("stop_under_way_own", "stop_under_way"),
        ("transfer_pending_from", "transfer_pending"),
        ("transfer_pending_to", "transfer_pending"),
        ("recount_pending", "recount_pending"),
    ],
)
def test_an_open_on_a_van_is_refused(
    code, block, client, app, db, aziz, bobur, kamol, van, big, pump, manager_claim_headers, enqueued
):
    """Each refusal is published on the van's row first, then refused by the open; "without a van" still opens."""
    opener = bobur
    if code == "vehicle_busy":
        session = _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))
    elif code == "vehicle_inactive":
        van.is_active = False
        db.session.commit()
    elif code == "stop_under_way_outgoing":  # Aziz delivers a pump from the van after his close
        _handed_over(client, app, db, aziz, van, big, pump)
        _on_the_way(db, aziz, [(pump, 1)])
    elif code == "stop_under_way_own":  # Bobur's own pump stop, from his old van
        _handed_over(client, app, db, bobur, make_van(db, "Labo", "01B456CD"), big, pump)
        _on_the_way(db, bobur, [(pump, 1)])
    elif code == "transfer_pending_from":
        _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))
        close_trip(client, app, aziz, _water(big))
        pending_transfer(db, van, aziz, kamol)
    elif code == "transfer_pending_to":  # to Aziz, the driver on the van now
        _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))
        close_trip(client, app, aziz, _water(big))
        pending_transfer(db, make_van(db, "Labo", "01B456CD"), kamol, aziz)
    else:  # Aziz disagreed with the office count; the recount has not been made
        _handed_over(client, app, db, aziz, van, big, pump, n=3)
        assert office_count(client, manager_claim_headers, van, [(pump, 2)]).status_code == 201
        answered = client.post(
            COUNT_ANSWER.format(StockCount.query.one().id),
            json={"answer": "disagree"},
            headers=driver_headers(app, aziz),
        )
        assert answered.status_code == 200, answered.get_json()

    ls = load_screen(client, app, opener)
    if code == "vehicle_inactive":
        assert ls["vehicles"] == [] and ls["van_line"] == NO_VAN_LINE
    else:
        [row] = [r for r in ls["vehicles"] if r["id"] == van.id]
        assert row["block_code"] == block and row["empty_load_ok"] is False
    if code == "vehicle_busy":
        assert (row["open_trip_id"], row["open_trip_driver_name"]) == (session["id"], "Aziz")
        assert ls["van_line"] == {
            "kind": "busy",
            "vehicle_id": van.id,
            "owner_name": "Aziz",
            "session_id": session["id"],
        }
        assert ls["van_free_to_open"] is False

    _blocked(open_trip(client, app, opener, vehicle_id=van.id, lines=_water(big)), block)
    assert [t.vehicle_id for t in _trips_of(opener) if t.status.value == "open"] == []
    assert _opened(open_trip(client, app, opener, lines=_water(big)))["vehicle"] is None  # without a van


def test_the_accountable_driver_is_not_refused_for_his_own_disputed_count(
    client, app, db, aziz, van, big, pump, manager_claim_headers, enqueued
):
    _handed_over(client, app, db, aziz, van, big, pump, n=3)
    assert office_count(client, manager_claim_headers, van, [(pump, 2)]).status_code == 201
    answered = client.post(
        COUNT_ANSWER.format(StockCount.query.one().id), json={"answer": "disagree"}, headers=driver_headers(app, aziz)
    )
    assert answered.status_code == 200, answered.get_json()

    assert load_screen(client, app, aziz)["vehicles"] == [_row(van, accountable=aziz)]
    _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))


def test_zero_water_opens_on_a_van_and_is_refused_without_one(client, app, db, aziz, bobur, van, big, enqueued):
    assert load_screen(client, app, aziz)["vehicles"][0]["empty_load_ok"] is True

    assert _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=[]))["bottles_loaded"] == 0
    r = open_trip(client, app, bobur, lines=[])  # the bot's real empty body: the request model accepts it
    assert (r.status_code, r.get_json()["error_code"]) == (400, "BOTTLE_SESSION_EMPTY_LOAD")
    r = open_trip(client, app, bobur, lines=[{"product_id": big.id, "quantity": 0}])
    assert (r.status_code, r.get_json()["error_code"]) == (400, "BOTTLE_SESSION_EMPTY_LOAD")


def test_the_legacy_body_takes_the_van_too(client, app, db, aziz, bobur, big, enqueued):
    """The running bot's old body (`bottles_loaded` + `units`), kept for the restart window, carries `vehicle_id`."""
    damas, labo = make_van(db), make_van(db, "Labo", "01B456CD")
    body = {"bottles_loaded": 0, "units": [], "vehicle_id": damas.id}

    assert _opened(client.post(OPEN_TRIP, json=body, headers=driver_headers(app, aziz)))["vehicle"]["id"] == damas.id
    body = {"bottles_loaded": 12, "vehicle_id": labo.id, "handover_lines": None}
    data = _opened(client.post(OPEN_TRIP, json=body, headers=driver_headers(app, bobur)))
    assert (data["vehicle"]["id"], data["bottles_loaded"]) == (labo.id, 12)


def test_the_bots_body_today_still_opens_without_a_van(client, app, db, aziz, van, big, monkeypatch, enqueued):
    """`StaffAPIClient.open_bottle_session(token, lines=...)` as the bot calls it now (no van keys yet)."""
    _endpoint, body = bot_body(monkeypatch, "open_bottle_session", lines=_water(big, 5))
    assert body == {"lines": _water(big, 5)}

    data = _opened(client.post(OPEN_TRIP, json=body, headers=driver_headers(app, aziz)))

    assert (data["vehicle"], data["bottles_loaded"]) == (None, 5)


def test_a_bad_handover_line_is_refused_by_the_request_model(client, app, db, aziz, van, pump):
    for lines in (
        [{"product_id": pump.id, "counted": -1}],
        [{"product_id": pump.id, "counted": 1}, {"product_id": pump.id, "counted": 2}],
    ):
        r = open_trip(client, app, aziz, vehicle_id=van.id, handover_lines=lines)
        assert r.status_code == 400, r.get_json()
    assert _trips_of(aziz) == []


def test_an_active_co_driver_cannot_open_with_or_without_a_van(client, app, db, aziz, bobur, van, big, enqueued):
    owned = _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))
    ride_along(db, db.session.get(DriverBottleSession, owned["id"]), bobur)

    for vehicle_id in (van.id, None):
        r = open_trip(client, app, bobur, vehicle_id=vehicle_id, lines=_water(big))
        assert (r.status_code, r.get_json()["error_code"]) == (409, "BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE")
    ls = load_screen(client, app, bobur)
    assert (ls["refusal"]["owner_name"], ls["vehicles"]) == ("Aziz", [])


def test_transfer_and_resolve_opened_trips_have_no_van(
    client, app, db, aziz, bobur, kamol, van, small, admin_claim_headers, enqueued
):
    _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=[{"product_id": small.id, "quantity": 12}]))
    to_kamol = sent_transfer(client, aziz, kamol, units={small.id: 6})
    to_bobur = sent_transfer(client, aziz, bobur, units={small.id: 4})

    counted = client.post(
        CONFIRM.format(to_kamol),
        json={"lines": [{"product_id": small.id, "quantity": 6}]},
        headers=staff_headers(kamol),
    )
    assert counted.status_code == 200, counted.get_json()
    disputed = client.post(
        CONFIRM.format(to_bobur),
        json={"lines": [{"product_id": small.id, "quantity": 0}]},
        headers=staff_headers(bobur),
    )
    assert disputed.status_code == 200, disputed.get_json()
    resolved = client.post(
        RESOLVE.format(to_bobur),
        json={
            "resolvedFull": 0,
            "resolvedEmpty": 0,
            "resolvedUnits": [{"productId": small.id, "quantity": 4}],
            "resolutionNotes": "Counted again at the depot",
        },
        headers=admin_claim_headers,
    )
    assert resolved.status_code == 200, resolved.get_json()

    for receiver in (kamol, bobur):
        [opened] = _trips_of(receiver)
        assert opened.vehicle_id is None
        assert mine(client, app, receiver)["reason"] == "trip_no_vehicle"
    assert VanStockService.open_trip(van.id).driver_user_id == aziz.id


def test_a_reopened_trip_is_not_the_vans_open_trip(client, app, db, aziz, bobur, van, big, pump, admin_user, enqueued):
    closed = _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))
    close_trip(client, app, aziz, _water(big))
    BottleTrackingService().reopen_session(closed["id"], admin_user.id, reason="Order edited after delivery")

    # Not busy: a reopened trip holds no van.
    assert load_screen(client, app, bobur)["vehicles"] == [_row(van, accountable=aziz)]
    opened = _opened(open_trip(client, app, bobur, vehicle_id=van.id, lines=_water(big)))
    put_on_van(db, van, pump, 2)
    order = order_with_lines(db, trip_customer(db), [(pump, 1)], status=OrderStatus.OUT_FOR_DELIVERY)
    stop = delivery_for(db, order, aziz, DeliveryStatus.ARRIVED)

    body = StaffAPIClient.delivery_status_body(
        "delivered", {"cash_collected": PUMP_PRICE}, delivery_address_id=order.delivery_address_id
    )
    r = client.put(STAFF_STATUS.format(stop.id), json=body, headers=driver_headers(app, aziz))

    answer = r.get_json()
    assert (r.status_code, answer["error_code"], answer["details"]["reason"]) == (
        409,
        "STOCK_NOT_ON_BOARD",
        "trip_reopened",
    )
    assert db.session.get(DriverBottleSession, closed["id"]).vehicle_id == van.id  # kept for the record
    assert VanStockService.open_trip(van.id).id == opened["id"]


def test_after_close_units_stay_and_the_closer_still_draws_from_the_van(
    client, app, db, aziz, van, big, pump, enqueued
):
    _handed_over(client, app, db, aziz, van, big, pump, n=2)

    seen = mine(client, app, aziz)
    assert (seen["vehicle"]["id"], seen["is_accountable"], seen["lines"][0]["on_board"]) == (van.id, True, 2)
    order = order_with_lines(db, trip_customer(db), [(pump, 1)], status=OrderStatus.OUT_FOR_DELIVERY)
    stop = delivery_for(db, order, aziz, DeliveryStatus.ARRIVED)
    body = StaffAPIClient.delivery_status_body(
        "delivered", {"cash_collected": PUMP_PRICE}, delivery_address_id=order.delivery_address_id
    )
    r = client.put(STAFF_STATUS.format(stop.id), json=body, headers=driver_headers(app, aziz))

    assert r.status_code == 200, r.get_json()
    assert mine(client, app, aziz)["lines"][0]["on_board"] == 1


def test_van_free_to_open_is_false_when_every_van_has_a_trip(client, app, db, aziz, bobur, kamol, big, enqueued):
    damas, labo = make_van(db), make_van(db, "Labo", "01B456CD")
    assert load_screen(client, app, kamol)["van_free_to_open"] is True
    _opened(open_trip(client, app, aziz, vehicle_id=damas.id, lines=_water(big)))
    assert load_screen(client, app, kamol)["van_free_to_open"] is True
    _opened(open_trip(client, app, bobur, vehicle_id=labo.id, lines=_water(big)))

    ls = load_screen(client, app, kamol)

    assert (ls["van_free_to_open"], ls["preselected_vehicle_id"]) == (False, None)
    assert [row["block_code"] for row in ls["vehicles"]] == ["vehicle_busy", "vehicle_busy"]
    assert ls["van_line"] == {**NO_VAN_LINE, "kind": "choose"}


def test_the_vans_unique_index_is_mapped_to_vehicle_busy(client, app, db, aziz, bobur, van, big, monkeypatch, enqueued):
    """The partial unique index is the backstop behind the van's row lock: a racer that committed its trip on the van
    after this open's check (simulated by letting the check pass) is refused `vehicle_busy`, never a 500."""
    _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))
    monkeypatch.setattr(VanStockService, "open_block", staticmethod(lambda *a, **k: None))

    _blocked(open_trip(client, app, bobur, vehicle_id=van.id, lines=_water(big)), "vehicle_busy")
    assert _trips_of(bobur) == []


# --------------------------------------------------------------------------- #
# The lock order of every open (spec §6.18, §6.20; pre-flight F1)
# --------------------------------------------------------------------------- #


def _record_locks(monkeypatch, steps):
    """Record, in order, each lock step the open takes, passing every call through to production."""
    from business_app.services.van_stock.trip_open import VanStockTripOpen
    from business_app.services.vehicle_service import VehicleService

    def through(owner, name, label):
        real = getattr(owner, name)

        def call(*args, **kwargs):
            steps.append((label, args, kwargs))
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, staticmethod(call))

    through(InventoryService, "lock_product_rows", "products")
    through(BottleTrackingService, "_lock_delivery_persons", "delivery_persons")
    through(StaffService, "anchor_driver_at_warehouse", "anchor")
    through(BottleTrackingService, "lock_trip_table", "trip_table")
    through(VehicleService, "lock", "vehicle")
    through(VanStockService, "open_block", "open_block")
    through(VanStockTripOpen, "open_on_vehicle", "on_vehicle")


@pytest.mark.parametrize("with_van", [True, False])
def test_every_open_takes_the_locks_in_one_order(
    with_van, client, app, db, aziz, bobur, kamol, van, big, small, pump, monkeypatch, enqueued
):
    """The count's accessories (`count_products()`; never the counted water, which stays behind the trips-table lock,
    F1) -> the DeliveryPerson rows of
    the opener, the van's accountable driver and its drivers, in one user-id-ordered statement -> the anchor -> the
    trips table -> the van's row -> `open_block` -> the insert, which the trip takes the van on (`open_on_vehicle`).
    Without a van: the same order, no van steps."""
    make_accessory(db, name="Ruchka").is_active = False
    db.session.commit()
    _opened(open_trip(client, app, kamol, vehicle_id=van.id, lines=_water(big)))
    close_trip(client, app, kamol, _water(big))
    steps = []
    _record_locks(monkeypatch, steps)

    _opened(open_trip(client, app, aziz, vehicle_id=van.id if with_van else None, lines=_water(big)))

    labels = [label for label, _a, _k in steps]
    if with_van:
        assert labels == ["products", "delivery_persons", "anchor", "trip_table", "vehicle", "open_block", "on_vehicle"]
        assert sorted(steps[1][1][0]) == list(steps[1][1][0]) == sorted([aziz.id, kamol.id])
    else:
        assert labels == ["products", "delivery_persons", "anchor", "trip_table"]
        assert list(steps[1][1][0]) == [aziz.id]
    # The active accessory, never the counted 10 L nor the retired one that holds nothing (no box).
    assert list(steps[0][1][0]) == [pump.id]
    assert steps[3][1] == ("ROW EXCLUSIVE",)


# --------------------------------------------------------------------------- #
# The admin trips list reads the vans joined (F26)
# --------------------------------------------------------------------------- #


def _vehicle_reads(client, db, headers, count_queries):
    """The statements `GET /admin/bottles/sessions` sends that read the vans table on their own (a lazy load per row);
    the joined read of the list is not one. The session's identity map is emptied first, so a van already loaded by
    the test cannot hide a per-row read."""
    db.session.expunge_all()
    with count_queries() as counted:
        r = client.get(ADMIN_SESSIONS, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]["items"], [q for q in counted.statements if re.search(r"\bFROM vehicles\b", q)]


def test_the_admin_trips_list_reads_its_vans_in_the_list_query(client, db, admin_claim_headers, count_queries):
    """Two trips on vans, then five: no per-row read of the vans table either way (`joinedload`)."""
    pairs = [
        (trip_driver(db, f"Driver{n}", telegram_id=f"91100{n:04d}").id, make_van(db, f"Van {n}", f"01V{n:03d}VV").id)
        for n in range(5)
    ]

    def on_vans(chosen):
        for driver_id, van_id in chosen:
            trip_on_van(db, db.session.get(User, driver_id), db.session.get(Vehicle, van_id), status="closed")

    on_vans(pairs[:2])
    items, reads = _vehicle_reads(client, db, admin_claim_headers, count_queries)
    assert (len(items), reads) == (2, [])

    on_vans(pairs[2:])
    items, reads = _vehicle_reads(client, db, admin_claim_headers, count_queries)
    assert (len(items), reads) == (5, [])
    assert {item["vehicle"]["id"] for item in items} == {van_id for _driver_id, van_id in pairs}
