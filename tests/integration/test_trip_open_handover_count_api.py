"""The handover count at a trip's open on a van (spec 2026-11-18 §6.18, §6.15).

A driver opening a trip on a van another driver answers for, with units on record, counts it blind: the staff bot's
Load ✅ sends `handover_lines` beside the water (`open_trip`, the bot's real body). The count is recorded as a
HANDOVER count; each difference opens a van_short / van_over case naming the OUTGOING driver; the outgoing driver
answers through `POST /staff/stock/counts/<id>/answer` and a Disagree waits for an office recount. Loads go through
the Load form's routes, recounts through the Count screen's, and the Handovers tab reads
`GET /admin/van-stock/handovers`. Celery publishes are read from the `enqueued` recorder; nothing else is faked.
"""

import pytest

from business_app.models.bottle import DriverBottleSession
from business_app.models.van_stock import StockCase, StockCount, StockCountLine, StockLoad
from business_app.serializers.sales_serializers import _iso
from business_app.tasks.delivery_monitoring_tasks import reoffer_pool_deliveries_task
from shared.enums import UserRole
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures are used by name)
    A_TG,
    ALERT,
    COUNTS,
    PUSH,
    VAN_STOCK,
    ZERO,
    as_driver,
    aziz,
    blocked,
    bobur,
    close_trip,
    count_dialog,
    load,
    load_form,
    load_screen,
    make_accessory,
    make_van,
    mine,
    office_count,
    open_trip,
    operator_claim_headers,
    pump,
    put_on_van,
    receipt,
    van,
    van_row,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration._van_stock_helpers import handed_over as _handed_over
from tests.integration._van_stock_helpers import handover as _handover
from tests.integration._van_stock_helpers import handover_lines as _counted
from tests.integration._van_stock_helpers import open_blocked as _blocked
from tests.integration._van_stock_helpers import opened as _opened
from tests.integration._van_stock_helpers import water as _water
from tests.integration.test_trip_open_on_van_api import _record_locks, kamol  # noqa: F401  (`kamol` is a fixture)
from tests.integration.trip_unit_builders import big  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

B_TG = 910000002
ANSWER = "/api/v1/staff/stock/counts/{}/answer"
HANDOVERS = VAN_STOCK + "/handovers"
REOFFER = (reoffer_pool_deliveries_task.name, (), {})


def _answer(client, app, driver, count_id, value):
    """The staff bot's ✅ Roziman / ❌ Rozi emasman tap, with the driver's own token."""
    return client.post(ANSWER.format(count_id), json={"answer": value}, headers=driver_headers(app, driver))


def count_lines(count):
    """The count's lines, by product id."""
    return StockCountLine.query.filter_by(count_id=count.id).order_by(StockCountLine.product_id).all()


def _manager(app, user):
    from flask_jwt_extended import create_access_token

    with app.app_context():
        token = create_access_token(identity=str(user.id), additional_claims={"role": "manager"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _payloads(count, *, counted, expected_if_different):
    lines = [{"product_name": "Qo'l nasosi", "counted": counted, "expected_if_different": expected_if_different}]
    return (
        {"count_id": count.id, "vehicle_name": "Damas", "incoming_driver_name": "Bobur", "lines": lines},
        {"count_id": count.id, "vehicle_name": "Damas", "outgoing_driver_name": "Aziz", "lines": lines},
    )


# --------------------------------------------------------------------------- #
# The count at the open
# --------------------------------------------------------------------------- #


def test_a_matching_handover_count_opens_no_case(
    client, app, db, aziz, bobur, van, big, pump, manager_claim_headers, enqueued
):
    _handed_over(client, app, db, aziz, van, big, pump, n=3)
    enqueued.clear()

    trip = _opened(
        open_trip(client, app, bobur, vehicle_id=van.id, lines=_water(big), handover_lines=_counted((pump, 3)))
    )

    count = StockCount.query.one()
    assert (count.kind, count.counter_user_id, count.answering_driver_id, count.incoming_driver_id) == (
        "handover",
        bobur.id,
        aziz.id,
        bobur.id,
    )
    assert (count.incoming_session_id, count.vehicle_id, count.answer, count.recount_pending) == (
        trip["id"],
        van.id,
        None,
        False,
    )
    assert [(line.product_id, line.expected, line.counted) for line in count_lines(count)] == [(pump.id, 3, 3)]
    assert StockCase.query.count() == 0
    assert van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 3, "free": 3}]
    assert (mine(client, app, bobur)["is_accountable"], mine(client, app, aziz)["is_accountable"]) == (True, False)
    told_aziz, told_bobur = _payloads(count, counted=3, expected_if_different=None)
    assert enqueued == [  # after the commit: the pool re-offer, then the handover's pushes
        REOFFER,
        (PUSH, (A_TG, "handover_count", told_aziz), {}),
        (PUSH, (B_TG, "handover_result", told_bobur), {}),
    ]


def test_a_smaller_count_books_the_shortage_to_the_outgoing_driver(
    client, app, db, aziz, bobur, van, big, pump, manager_claim_headers, enqueued
):
    _handed_over(client, app, db, aziz, van, big, pump, n=3)
    enqueued.clear()

    trip = _opened(
        open_trip(client, app, bobur, vehicle_id=van.id, lines=_water(big), handover_lines=_counted((pump, 2)))
    )

    count, case = StockCount.query.one(), StockCase.query.one()
    assert (count.kind, count.answering_driver_id, count.incoming_driver_id, count.incoming_session_id) == (
        "handover",
        aziz.id,
        bobur.id,
        trip["id"],
    )
    assert (case.kind, case.quantity, case.driver_id, case.second_driver_id, case.count_id, case.status) == (
        "van_short",
        1,
        aziz.id,
        None,
        count.id,
        "open",
    )
    assert (case.vehicle_id, case.opened_by_user_id) == (van.id, bobur.id)
    assert van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 2, "free": 2}]
    assert mine(client, app, bobur)["is_accountable"] is True
    assert mine(client, app, bobur)["last_count"] == {
        "id": count.id,
        "kind": "handover",
        "counted_at": _iso(count.counted_at),
        "matched": False,
        "answer": None,
    }
    told_aziz, told_bobur = _payloads(count, counted=2, expected_if_different=3)
    assert enqueued == [
        (ZERO, (pump.id,), {}),  # the short unit went into the case, at the open's commit
        REOFFER,
        (PUSH, (A_TG, "handover_count", told_aziz), {}),
        (PUSH, (B_TG, "handover_result", told_bobur), {}),
        (ALERT, (case.id,), {}),
    ]

    # The outgoing driver answers it; the incoming one cannot.
    r = _answer(client, app, bobur, count.id, "agree")
    assert (r.status_code, r.get_json()["error_code"]) == (404, "STOCK_COUNT_NOT_FOUND")
    r = _answer(client, app, aziz, count.id, "agree")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"]["answer"] == "agreed"
    db.session.expire_all()
    assert db.session.get(StockCount, count.id).cases_decidable is True


def test_a_larger_count_opens_van_over_naming_the_outgoing_driver(
    client, app, db, aziz, bobur, van, big, pump, manager_claim_headers, enqueued
):
    _, count = _handover(client, app, db, aziz, bobur, van, big, pump, on_record=1, counted=3)

    case = StockCase.query.one()
    assert (case.kind, case.quantity, case.driver_id, case.count_id) == ("van_over", 2, aziz.id, count.id)
    # An over count moves nothing until a manager decides it.
    assert van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 1, "free": 1}]


def test_an_open_needing_no_count_takes_none(client, app, db, aziz, bobur, van, big, pump, enqueued):
    """Nothing on record: Bobur opens with no lines and no count is written."""
    _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))
    close_trip(client, app, aziz, _water(big))
    enqueued.clear()

    _opened(open_trip(client, app, bobur, vehicle_id=van.id, lines=_water(big)))

    assert StockCount.query.count() == 0
    assert enqueued == [REOFFER]


def test_a_van_holding_only_a_retired_pump_asks_for_a_count_with_that_box(
    client, app, db, aziz, bobur, van, big, monkeypatch, enqueued
):
    """The boxes are `count_products()`: every active accessory and every retired one still holding units; the
    open's step-1 product lock covers those same rows, accessories only."""
    retired = make_accessory(db, name="Qo'l nasosi")
    handle = make_accessory(db, name="Ruchka")
    old = make_accessory(db, name="Eski")  # retired, holding nothing anywhere: no box, no lock
    _handed_over(client, app, db, aziz, van, big, retired, n=1)
    retired.is_active = old.is_active = False
    db.session.commit()

    [row] = load_screen(client, app, bobur)["vehicles"]
    assert row["handover_count_products"] == [
        {"product_id": retired.id, "name": "Qo'l nasosi"},
        {"product_id": handle.id, "name": "Ruchka"},
    ]
    steps = []
    _record_locks(monkeypatch, steps)

    _opened(
        open_trip(
            client, app, bobur, vehicle_id=van.id, lines=_water(big), handover_lines=_counted((retired, 1), (handle, 0))
        )
    )

    count = StockCount.query.one()
    assert [(line.product_id, line.expected, line.counted) for line in count_lines(count)] == [
        (retired.id, 1, 1),
        (handle.id, 0, 0),
    ]
    assert StockCase.query.count() == 0
    labels = [label for label, _a, _k in steps]
    assert labels == [
        "products",
        "delivery_persons",
        "anchor",
        "trip_table",
        "vehicle",
        "open_block",
        "on_vehicle",
        "products",
    ]
    # Step 1: the count's rows, never the water nor a retired accessory holding nothing; the count re-takes them.
    assert list(steps[0][1][0]) == sorted([retired.id, handle.id])
    assert sorted(steps[-1][1][0]) == sorted([retired.id, handle.id])


# --------------------------------------------------------------------------- #
# The outgoing driver's answer, and the recount
# --------------------------------------------------------------------------- #


def test_the_outgoing_driver_disagrees(
    client, app, db, aziz, bobur, kamol, van, big, pump, manager_claim_headers, enqueued
):
    _, count = _handover(client, app, db, aziz, bobur, van, big, pump, on_record=3, counted=2)
    case = StockCase.query.one()
    receipt(client, manager_claim_headers, pump.id, 5)
    enqueued.clear()

    r = _answer(client, app, aziz, count.id, "disagree")

    assert r.status_code == 200, r.get_json()
    db.session.expire_all()
    count, case = db.session.get(StockCount, count.id), db.session.get(StockCase, case.id)
    assert (count.answer, count.recount_pending, count.cases_decidable) == ("disagreed", True, False)
    assert (case.status, case.decision) == ("superseded", "superseded")
    assert van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 3, "free": 3}]
    assert enqueued == [("van_stock.alert_count_disputed", (count.id,), {})]

    # Loads wait for the recount (a handover count is never a load's step 1 anyway), and so does an office count.
    assert load_form(client, manager_claim_headers, van.id, count.id)["block_code"] == "recount_pending"
    blocked(load(client, manager_claim_headers, van.id, count.id, [(pump, 1)]), "recount_pending")
    assert count_dialog(client, manager_claim_headers, van).get_json()["data"]["block_code"] == "recount_pending"
    blocked(office_count(client, manager_claim_headers, van, [(pump, 3)]), "recount_pending")
    # Another driver's open waits too; Bobur, who answers for the van now, opens his next trip on it.
    close_trip(client, app, bobur, _water(big))
    [row] = load_screen(client, app, kamol)["vehicles"]
    assert row["block_code"] == "recount_pending"
    _blocked(open_trip(client, app, kamol, vehicle_id=van.id, lines=_water(big)), "recount_pending")
    assert load_screen(client, app, bobur)["vehicles"][0]["block_code"] is None
    assert _opened(open_trip(client, app, bobur, vehicle_id=van.id, lines=_water(big)))["vehicle"]["id"] == van.id
    assert StockLoad.query.count() == 0 and StockCount.query.count() == 1


def test_the_incoming_driver_cannot_recount(
    client, app, db, aziz, bobur, van, big, pump, admin_claim_headers, enqueued
):
    """Bobur is also a manager. While he is on the van he is its accountable driver; after he closes and is no
    driver any more, only "the incoming driver of a handover count" names him (`recount_block`): still `self_record`,
    not `recount_by_counter`. An admin who is none of these recounts, and its cases name the outgoing driver."""
    as_driver(db, bobur).role = UserRole.MANAGER
    db.session.commit()
    _, count = _handover(client, app, db, aziz, bobur, van, big, pump, on_record=3, counted=2)
    assert _answer(client, app, aziz, count.id, "disagree").status_code == 200
    bobur_office = _manager(app, bobur)
    recount_body = {"vehicle_id": van.id, "recount_of_id": count.id, "lines": [{"product_id": pump.id, "counted": 2}]}

    def refused():
        query = {"vehicle_id": van.id, "recount_of_id": count.id}
        dialog = client.get(COUNTS + "/new", query_string=query, headers=bobur_office)
        assert dialog.get_json()["data"]["block_code"] == "self_record"
        blocked(client.post(COUNTS, json=recount_body, headers=bobur_office), "self_record")

    refused()  # on the van: he answers for it
    close_trip(client, app, bobur, _water(big))
    bobur.staff_roles = []  # a manager only: nobody answers for the van, nobody is on it
    db.session.commit()
    refused()  # only the handover count's incoming driver names him now

    enqueued.clear()
    r = client.post(COUNTS, json=recount_body, headers=admin_claim_headers)
    assert r.status_code == 201, r.get_json()
    recount = StockCount.query.filter_by(kind="recount").one()
    [short] = StockCase.query.filter_by(count_id=recount.id).all()
    assert (recount.answering_driver_id, short.driver_id, short.kind, short.quantity) == (
        aziz.id,
        aziz.id,
        "van_short",
        1,
    )
    db.session.expire_all()
    assert db.session.get(StockCount, count.id).recount_pending is False


# --------------------------------------------------------------------------- #
# A handover count never serves as a load's step 1
# --------------------------------------------------------------------------- #


def test_a_load_after_a_handover_needs_an_office_count(
    client, app, db, aziz, bobur, van, big, pump, manager_claim_headers, enqueued
):
    _, handover = _handover(client, app, db, aziz, bobur, van, big, pump, on_record=3, counted=3)
    receipt(client, manager_claim_headers, pump.id, 5)

    assert load_form(client, manager_claim_headers, van.id, handover.id)["block_code"] == "count_required"
    blocked(load(client, manager_claim_headers, van.id, handover.id, [(pump, 1)]), "count_required")

    r = office_count(client, manager_claim_headers, van, [(pump, 3)])
    assert r.status_code == 201, r.get_json()
    office_id = r.get_json()["data"]["id"]
    assert load_form(client, manager_claim_headers, van.id, office_id)["block_code"] is None
    assert load(client, manager_claim_headers, van.id, office_id, [(pump, 2)]).status_code == 201
    # The office count served that load; it serves no other.
    blocked(load(client, manager_claim_headers, van.id, office_id, [(pump, 1)]), "count_required")
    assert van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 5, "free": 5}]


# --------------------------------------------------------------------------- #
# The Handovers tab
# --------------------------------------------------------------------------- #


def _trip_ids(driver):
    return [
        t.id for t in DriverBottleSession.query.filter_by(driver_user_id=driver.id).order_by(DriverBottleSession.id)
    ]


def test_the_handovers_list(
    client, app, db, aziz, bobur, kamol, van, big, pump, manager_claim_headers, operator_claim_headers, enqueued
):
    """The van's trips where the driver changed, newest first: the first trip on a van and a driver's next trip on
    his own van are no handover."""
    labo = make_van(db, "Labo", "01B456CD")
    _, count = _handover(client, app, db, aziz, bobur, van, big, pump, on_record=3, counted=2)  # Damas: Aziz -> Bobur
    close_trip(client, app, bobur, _water(big))
    _opened(open_trip(client, app, bobur, vehicle_id=van.id, lines=_water(big)))  # Bobur again: no handover
    close_trip(client, app, bobur, _water(big))
    _opened(open_trip(client, app, aziz, vehicle_id=labo.id, lines=_water(big)))  # Labo's first trip
    close_trip(client, app, aziz, _water(big))
    _opened(open_trip(client, app, kamol, vehicle_id=labo.id, lines=_water(big)))  # Labo: Aziz -> Kamol, nothing
    assert _answer(client, app, aziz, count.id, "agree").status_code == 200
    trips = {t.id: t for t in DriverBottleSession.query.all()}
    [kamol_trip] = _trip_ids(kamol)
    bobur_trip = _trip_ids(bobur)[0]

    r = client.get(HANDOVERS, headers=manager_claim_headers)

    assert r.status_code == 200, r.get_json()
    damas = {"id": van.id, "name": "Damas", "plate_number": "01A123BC"}
    labo_ref = {"id": labo.id, "name": "Labo", "plate_number": "01B456CD"}
    kamol_row = {
        "trip_id": kamol_trip,
        "vehicle": labo_ref,
        "started_at": _iso(trips[kamol_trip].started_at),
        "driver": {"id": kamol.id, "name": "Kamol"},
        "previous_driver": {"id": aziz.id, "name": "Aziz"},
        "count": None,
        "nothing_on_record": True,
    }
    bobur_row = {
        "trip_id": bobur_trip,
        "vehicle": damas,
        "started_at": _iso(trips[bobur_trip].started_at),
        "driver": {"id": bobur.id, "name": "Bobur"},
        "previous_driver": {"id": aziz.id, "name": "Aziz"},
        "count": {
            "id": count.id,
            "lines": [{"product_id": pump.id, "name": "Qo'l nasosi", "expected": 3, "counted": 2, "difference": -1}],
            "answer": "agreed",
        },
        "nothing_on_record": False,
    }
    assert r.get_json()["data"] == {"items": [kamol_row, bobur_row], "page": 1, "per_page": 20, "total": 2}

    one_van = client.get(HANDOVERS, query_string={"vehicle_id": van.id}, headers=manager_claim_headers)
    assert one_van.get_json()["data"]["items"] == [bobur_row]
    paged = client.get(HANDOVERS, query_string={"page": 2, "per_page": 1}, headers=manager_claim_headers)
    assert paged.get_json()["data"] == {"items": [bobur_row], "page": 2, "per_page": 1, "total": 2}
    assert client.get(HANDOVERS, headers=operator_claim_headers).status_code == 403


# --------------------------------------------------------------------------- #
# REAL POSTGRES: the count under the open's locks, and the Handovers tab's window query
# --------------------------------------------------------------------------- #


@pytest.mark.e2e
def test_a_handover_count_on_REAL_POSTGRES(pg_app, pg_db, enqueued):  # noqa: F811
    """The open re-requests the product rows its step 1 took (FOR NO KEY UPDATE), writes the count and the case in
    its own transaction, and the Handovers tab's `lag()` window reads the change of driver."""
    from tests.integration._van_stock_helpers import trip_on_van
    from tests.integration.test_bottle_transfer_races_pg_e2e import _admin_bearer, _bearer
    from tests.integration.test_customer_cancel_races_pg import _user
    from tests.integration.trip_unit_builders import trip_driver
    from shared.enums import UserType

    ali = trip_driver(pg_db, "Ali", telegram_id="900000291")
    vali = trip_driver(pg_db, "Vali", telegram_id="900000292")
    admin = _user(pg_db, "+998901251291", role=UserRole.ADMIN, user_type=UserType.STAFF)
    van = make_van(pg_db)
    pump = make_accessory(pg_db)
    trip_on_van(pg_db, ali, van, status="closed")
    put_on_van(pg_db, van, pump, 3)
    client = pg_app.test_client()
    enqueued.clear()

    r = client.post(
        "/api/v1/staff/bottles/session/open",
        json={"lines": [], "vehicle_id": van.id, "handover_lines": _counted((pump, 2))},
        headers=_bearer(vali),
    )

    assert r.status_code == 201, r.get_json()
    trip_id = r.get_json()["data"]["id"]
    pg_db.session.expire_all()
    count, case = StockCount.query.one(), StockCase.query.one()
    assert (count.kind, count.answering_driver_id, count.incoming_driver_id, count.incoming_session_id) == (
        "handover",
        ali.id,
        vali.id,
        trip_id,
    )
    assert (case.kind, case.quantity, case.driver_id, case.count_id) == ("van_short", 1, ali.id, count.id)
    assert [(name, args[1]) for name, args, _ in enqueued if name == PUSH] == [
        (PUSH, "handover_count"),
        (PUSH, "handover_result"),
    ]
    listed = client.get(HANDOVERS, headers=_admin_bearer(admin))
    assert listed.status_code == 200, listed.get_json()
    [row] = listed.get_json()["data"]["items"]
    assert (row["trip_id"], row["previous_driver"], row["count"]["id"], row["nothing_on_record"]) == (
        trip_id,
        {"id": ali.id, "name": "Ali"},
        count.id,
        False,
    )


# --------------------------------------------------------------------------- #
# Fix round 1
# --------------------------------------------------------------------------- #


def test_a_box_the_open_did_not_lock_at_step_1_refuses_the_open(
    client, app, db, aziz, bobur, van, big, pump, monkeypatch, enqueued
):
    """The step-1 set was read before a product joined `count_products()` (a retired one gaining units, say): the
    count would take that row after the DeliveryPerson rows, so the open is refused `handover_count_changed` and
    writes nothing; the bot asks again."""
    from business_app.services.inventory_service import InventoryService
    from business_app.services.van_stock.trip_open import VanStockTripOpen

    handle = make_accessory(db, name="Ruchka")
    _handed_over(client, app, db, aziz, van, big, pump, n=3)
    [row] = load_screen(client, app, bobur)["vehicles"]
    boxes = [p["product_id"] for p in row["handover_count_products"]]
    assert boxes == [pump.id, handle.id]

    def stale_step_one():  # step 1 as read a moment before the handle joined the boxes
        InventoryService.lock_product_rows([pump.id])
        return [pump.id]

    monkeypatch.setattr(VanStockTripOpen, "lock_accessories", staticmethod(stale_step_one))
    enqueued.clear()

    r = open_trip(
        client, app, bobur, vehicle_id=van.id, lines=_water(big), handover_lines=_counted((pump, 3), (handle, 0))
    )

    _blocked(r, "handover_count_changed")
    db.session.expire_all()
    assert DriverBottleSession.query.filter_by(driver_user_id=bobur.id).count() == 0
    assert (StockCount.query.count(), StockCase.query.count()) == (0, 0)
    assert enqueued == []


def test_a_failed_announce_never_fails_the_committed_open(
    client, app, db, aziz, bobur, van, big, pump, monkeypatch, enqueued
):
    """The pushes run after the commit: a DB read that fails there is logged; the open still answers 201."""
    from sqlalchemy.exc import OperationalError

    from business_app.services.van_stock import counts

    def db_down(_count):
        raise OperationalError("SELECT vehicles", {}, Exception("connection lost"))

    _handed_over(client, app, db, aziz, van, big, pump, n=3)
    monkeypatch.setattr(counts, "_handover_payloads", db_down)
    enqueued.clear()

    r = open_trip(client, app, bobur, vehicle_id=van.id, lines=_water(big), handover_lines=_counted((pump, 2)))

    assert r.status_code == 201, r.get_json()
    db.session.expire_all()
    trip = db.session.get(DriverBottleSession, r.get_json()["data"]["id"])
    assert (trip.driver_user_id, trip.vehicle_id) == (bobur.id, van.id)
    assert StockCount.query.filter_by(incoming_session_id=trip.id).count() == 1
    # The commit's own publish and the re-offer go out; the failed announce publishes nothing.
    assert enqueued == [(ZERO, (pump.id,), {}), REOFFER]


def test_a_failed_announce_whose_refresh_fails_too_never_fails_the_committed_open(
    client, app, db, aziz, bobur, van, big, pump, monkeypatch, enqueued
):
    """The DB goes down during the announce: its read fails, and so does the refresh of the trip the rollback
    expired. The log line names the trip by the id read before, so the committed open still answers 201."""
    from unittest.mock import patch

    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import loading

    from business_app.services.bottle_tracking_service import BottleTrackingService
    from business_app.services.van_stock import counts

    def connection_lost(*_args, **_kwargs):
        raise OperationalError("SELECT driver_bottle_sessions", {}, Exception("connection lost"))

    refresh_fails = patch.object(loading, "load_on_ident", side_effect=connection_lost)

    def db_goes_down(_count):
        refresh_fails.start()  # from here every refresh of an expired row fails too
        connection_lost()

    real_announce = BottleTrackingService._announce_handover

    def announce_then_the_db_is_back(session):
        try:
            real_announce(session)
        finally:
            refresh_fails.stop()

    _handed_over(client, app, db, aziz, van, big, pump, n=3)
    monkeypatch.setattr(counts, "_handover_payloads", db_goes_down)
    monkeypatch.setattr(BottleTrackingService, "_announce_handover", staticmethod(announce_then_the_db_is_back))
    enqueued.clear()

    r = open_trip(client, app, bobur, vehicle_id=van.id, lines=_water(big), handover_lines=_counted((pump, 2)))

    assert r.status_code == 201, r.get_json()
    db.session.expire_all()
    trip = db.session.get(DriverBottleSession, r.get_json()["data"]["id"])
    assert (trip.driver_user_id, trip.vehicle_id) == (bobur.id, van.id)


def test_the_shortage_movement_is_the_outgoing_drivers(
    client, app, db, aziz, bobur, van, big, pump, manager_claim_headers, enqueued
):
    """Controller ruling: the handover van_short's `to_case` movement records the OUTGOING driver as accountable, so
    the Movements tab filtered by his id finds it."""
    from business_app.models.van_stock import StockMovement

    _, count = _handover(client, app, db, aziz, bobur, van, big, pump, on_record=3, counted=2)
    case = StockCase.query.one()
    moved = StockMovement.query.filter_by(case_id=case.id, movement_type="to_case").one()
    assert (moved.accountable_driver_id, moved.actor_user_id, moved.count_id) == (aziz.id, bobur.id, count.id)

    r = client.get(VAN_STOCK + "/movements", query_string={"driver_id": aziz.id}, headers=manager_claim_headers)
    assert r.status_code == 200, r.get_json()
    [row] = [m for m in r.get_json()["data"]["items"] if m["id"] == moved.id]
    assert (row["type"], row["accountable_driver_id"], row["accountable_driver_name"], row["quantity"]) == (
        "to_case",
        aziz.id,
        "Aziz",
        1,
    )
    mine_b = client.get(VAN_STOCK + "/movements", query_string={"driver_id": bobur.id}, headers=manager_claim_headers)
    assert moved.id not in [m["id"] for m in mine_b.get_json()["data"]["items"]]


def test_a_handover_count_is_never_a_recount(app, db, aziz, van, pump):
    from business_app.services.van_stock.counts import StockCounts
    from shared.enums import StockCountKind

    with pytest.raises(ValueError, match="recount"):
        StockCounts.submit(
            van.id,
            [{"product_id": pump.id, "counted": 0}],
            aziz.id,
            kind=StockCountKind.HANDOVER,
            recount_of_id=1,
            answering_driver_id=aziz.id,
            incoming_driver_id=aziz.id,
            trip_id=1,
        )
    assert StockCount.query.count() == 0
