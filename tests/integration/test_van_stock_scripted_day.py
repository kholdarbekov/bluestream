"""A scripted day of van stock ends with the integrity check finding no drift (spec 2026-11-18 §6.12 "Invariant",
§6.28).

Per accessory: receipts + found - delivered - written off - cancelled founds = warehouse + every van + every open case +
every pending transfer. The nightly check (`van_stock.integrity_check`, `StockIntegrity.post`) recomputes it from the
movement log and posts any drift; after a day that touches every kind of movement it must report none.

The day, every step through the route the page or the bot calls, on the one clock (`van_stock_clock`) with the trips'
own clock (`BottleTrackingService._utc_now`) pinned to it, so the accountable driver (the opener of the van's latest
trip by `started_at`) follows the script:

* 08:00 a receipt of 10 pumps into the warehouse;
* 08:10 Aziz opens his trip on the Damas and Kamol his on the Labo; 08:20 two office counts and two loads (5 onto the
  Damas, 2 onto the Labo), each answered;
* 09:00 Bobur joins Aziz's trip; 10:00 Bobur (the co-driver) and Aziz each deliver a pump from the Damas;
* 11:00 a delivery of Bobur's fails: nothing moves;
* 12:00 Aziz gives Kamol a pump (van to van), Kamol counts it;
* 13:00 Aziz closes his trip; 14:00 Dilshod opens his on the Damas and his handover count finds 1 of the 2 on record;
* 15:00 the office marks Kamol's stop of 4 pumps delivered anyway (the Labo holds 3): found + delivery;
* 16:00 an office count of the Damas finds 0 of the 1 on record;
* 17:00 the drivers answer and the cases are decided: the handover shortage charged to Aziz, the office count a
  counting error, the delivered-without-a-unit case "Load was not recorded".

Celery publishes are read from the `enqueued` recorder, Slack posts from the `slack` recorder; nothing else is faked.
"""

import pytest

from business_app.models.van_stock import StockCase, StockCount
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.van_stock.ledger import StockBalances
from business_app.tasks.van_stock_tasks import integrity_check
from shared.enums import StockPlace
from staff_bot.api_client import StaffAPIClient
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `aziz`, `bobur`, `pump`, `slack`, ...)
    answer_load,
    aziz,
    bobur,
    close_trip,
    decide,
    explain,
    handover_lines,
    load,
    make_van,
    office_count,
    open_trip,
    opened,
    pump,
    receipt,
    slack,
    van,
    van_stock_clock,
    water,
)
from tests.integration.test_accessory_delivered_paths_api import STAFF_STATUS, _stop, bot_delivered, orders_page
from tests.integration.test_crew_van_stock_api import _join
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import big, trip_driver  # noqa: F401  (`big` is a fixture)

pytestmark = pytest.mark.integration

COUNT_ANSWER = "/api/v1/staff/stock/counts/{}/answer"
TRANSFERS = "/api/v1/staff/stock/transfers"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


def _ok(response, status=200):
    assert response.status_code == status, response.get_json()
    return response.get_json()["data"]


def _answer_count(client, app, driver, count_id, value):
    """The staff bot's ✅ Roziman / ❌ Rozi emasman on a count, with the driver's own token."""
    return client.post(COUNT_ANSWER.format(count_id), json={"answer": value}, headers=driver_headers(app, driver))


def test_a_scripted_day_leaves_no_drift(
    client,
    app,
    db,
    monkeypatch,
    van_stock_clock,
    slack,
    enqueued,
    aziz,
    bobur,
    pump,
    big,
    manager_claim_headers,
    admin_claim_headers,
):
    monkeypatch.setattr(BottleTrackingService, "_utc_now", staticmethod(van_stock_clock.now))
    clock = van_stock_clock
    kamol = trip_driver(db, "Kamol", telegram_id="910000003")
    dilshod = trip_driver(db, "Dilshod", telegram_id="910000004")
    damas, labo = make_van(db), make_van(db, "Labo", "01B456CD")
    manager, admin = manager_claim_headers, admin_claim_headers

    # 08:00 Receipt.
    clock.set_local(2026, 11, 19, 8, 0)
    _ok(receipt(client, manager, pump.id, 10), 201)

    # 08:10 Two trips on two vans: each opener answers for his van.
    clock.set_local(2026, 11, 19, 8, 10)
    aziz_trip = opened(open_trip(client, app, aziz, vehicle_id=damas.id, lines=water(big)))
    clock.set_local(2026, 11, 19, 8, 15)
    opened(open_trip(client, app, kamol, vehicle_id=labo.id, lines=water(big)))

    # 08:20 Loads: each a blind count first (empty, as recorded), then the load, answered ✅ by the van's driver.
    for at, vehicle, driver, units in ((20, damas, aziz, 5), (30, labo, kamol, 2)):
        clock.set_local(2026, 11, 19, 8, at)
        count = _ok(office_count(client, manager, vehicle, [(pump, 0)]), 201)
        _ok(_answer_count(client, app, driver, count["id"], "agree"))
        stock_load = _ok(load(client, manager, vehicle.id, count["id"], [(pump, units)]), 201)
        _ok(answer_load(client, app, driver, stock_load["id"], "correct"))

    # 09:00 Bobur rides with Aziz.
    clock.set_local(2026, 11, 19, 9, 0)
    _join(client, app, aziz, bobur, aziz_trip["id"])

    # 10:00 Deliveries from the Damas: by the co-driver, then by Aziz.
    clock.set_local(2026, 11, 19, 10, 0)
    for driver in (bobur, aziz):
        stop = _stop(db, driver, [(pump, 1)])  # SETUP ONLY: a cash stop at the door
        _ok(bot_delivered(client, app, stop, driver))

    # 11:00 A failure: the unit stays on the van.
    clock.set_local(2026, 11, 19, 11, 0)
    failing = _stop(db, bobur, [(pump, 1)])
    body = StaffAPIClient.delivery_status_body(
        "failed", {"fail_reason": "customer_unavailable"}, delivery_address_id=failing.order.delivery_address_id
    )
    _ok(client.put(STAFF_STATUS.format(failing.id), json=body, headers=driver_headers(app, bobur)))

    # 12:00 A transfer, van to van, counted blind.
    clock.set_local(2026, 11, 19, 12, 0)
    sent = _ok(
        client.post(
            TRANSFERS,
            json={"receiver_id": kamol.id, "lines": [{"product_id": pump.id, "quantity": 1}]},
            headers=driver_headers(app, aziz),
        ),
        201,
    )
    clock.set_local(2026, 11, 19, 12, 10)
    answered = _ok(
        client.post(
            f"{TRANSFERS}/{sent['id']}/answer",
            json={"lines": [{"product_id": pump.id, "counted": 1}]},
            headers=driver_headers(app, kamol),
        )
    )
    assert answered["status"] == "received"

    # 13:00 Aziz closes; 14:00 Dilshod opens on the Damas and counts 1 of the 2 on record.
    clock.set_local(2026, 11, 19, 13, 0)
    close_trip(client, app, aziz, water(big))
    clock.set_local(2026, 11, 19, 14, 0)
    opened(
        open_trip(client, app, dilshod, vehicle_id=damas.id, lines=water(big), handover_lines=handover_lines((pump, 1)))
    )
    [handover] = StockCount.query.filter_by(kind="handover").all()
    [handover_case] = StockCase.query.filter_by(count_id=handover.id).all()
    assert (handover_case.kind, handover_case.quantity, handover_case.driver_id) == ("van_short", 1, aziz.id)

    # 15:00 The office marks Kamol's stop of 4 delivered anyway: the Labo holds 3.
    clock.set_local(2026, 11, 19, 15, 0)
    big_stop = _stop(db, kamol, [(pump, 4)])  # SETUP ONLY
    _ok(orders_page(client, big_stop.order_id, admin, override_missing_units=True))
    [unrecorded] = StockCase.query.filter_by(kind="delivered_unrecorded").all()
    assert (unrecorded.quantity, unrecorded.vehicle_id, unrecorded.driver_id) == (1, labo.id, kamol.id)

    # 16:00 A short office count of the Damas: 0 of the 1 on record.
    clock.set_local(2026, 11, 19, 16, 0)
    short_count = _ok(office_count(client, admin, damas, [(pump, 0)]), 201)
    [short_case] = short_count["cases"]
    assert (short_case["kind"], short_case["quantity"]) == ("van_short", 1)

    # 17:00 The answers, then the decisions.
    clock.set_local(2026, 11, 19, 17, 0)
    _ok(_answer_count(client, app, aziz, handover.id, "agree"))
    _ok(_answer_count(client, app, dilshod, short_count["id"], "agree"))
    _ok(explain(client, app, aziz, handover_case.id, "I gave one to a customer and forgot to record it"))
    clock.set_local(2026, 11, 19, 17, 30)
    _ok(decide(client, manager, handover_case.id, "charge", note="Aziz explained the missing pump"))
    _ok(decide(client, manager, short_case["id"], "counting_error", note="Found under the seat"))
    _ok(decide(client, manager, unrecorded.id, "load_not_recorded", note="The office loaded it without a record"))
    db.session.expire_all()
    assert StockCase.query.filter_by(status="open").count() == 0

    # Where every pump is: 10 received, 1 found and its found cancelled, 6 delivered, 1 charged.
    held = (
        StockBalances.held([pump.id], StockPlace.WAREHOUSE)[pump.id],
        StockBalances.on_vehicle([pump.id], damas.id)[pump.id],
        StockBalances.on_vehicle([pump.id], labo.id)[pump.id],
        StockBalances.in_cases([pump.id])[pump.id],
        StockBalances.in_transit([pump.id])[pump.id],
    )
    assert held == (2, 1, 0, 0, 0)
    slack.clear()

    assert integrity_check.run() == 0
    assert slack == []
