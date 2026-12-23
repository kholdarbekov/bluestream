"""Office counts of a van or the warehouse, blind (spec 2026-11-18 §6.13 `self_record`, §6.15, §6.16, §6.21).

Driven through the routes the Van stock page calls: `GET /admin/van-stock/counts/new` (the empty boxes, never an
expected figure), `POST /admin/van-stock/counts` (expected vs counted only after submit) and the count list. A
difference opens a case per product; the case's Slack post and the named driver's explanation request come from the
`van_stock.alert_case_opened` task, run here by hand. Celery publishes are read from the `enqueued` recorder, Slack
posts from the `slack` recorder; the clock is the one clock (`timezone_utils.get_utc_now`), pinned.
"""

import inspect
import json
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from celery.exceptions import Retry

from business_app.models.van_stock import StockCase, StockCount, StockCountLine, StockHolding, StockMovement
from business_app.serializers.sales_serializers import _iso
from business_app.services.inventory_service import InventoryService
from business_app.tasks import staff_tasks
from business_app.tasks.staff_tasks import push_stock_event
from business_app.tasks.van_stock_tasks import alert_case_opened
from business_app.utils import timezone_utils
from shared.enums import (
    DeliveryStatus,
    OrderStatus,
    StockCaseKind,
    StockCountKind,
    UserStatus,
)
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (`slack`, `operator_claim_headers`: fixtures)
    A_TG,
    ALERT,
    PUSH,
    ZERO,
    aziz,
    as_driver,
    blocked,
    bobur,
    product_row,
    pump,
    ride_along,
    van,
    van_row,
    COUNTS,
    count_dialog,
    decide,
    make_accessory,
    make_van,
    mine,
    office_count,
    open_case,
    operator_claim_headers,
    pending_transfer,
    put_on_van,
    receipt,
    slack,
    stock_page,
    trip_on_van,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.unit.test_celery_task_wiring_cleanup import celery_app_module  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import (
    ADMIN_SITE,
    delivery_for,
    nineteen,
    order_with_lines,
    trip_category,
    trip_customer,
)

pytestmark = pytest.mark.integration

# 20:30 UTC on 30 Nov is 01:30 on 1 Dec in Tashkent: the charge deadline counts from the LOCAL day (1 Dec -> 1 Mar),
# never from the UTC instant (30 Nov -> 28 Feb).
NOW = datetime(2026, 11, 30, 20, 30, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(timezone_utils, "get_utc_now", lambda: NOW)
    return NOW


def answer_count(client, driver, count_id, value):
    """The staff bot's Roziman / Rozi emasman tap on a count, with the driver's own token."""
    return client.post(
        f"/api/v1/staff/stock/counts/{count_id}/answer",
        json={"answer": value},
        headers=driver_headers(client.application, driver),
    )


def _stop(db, driver, product, status=DeliveryStatus.IN_TRANSIT):
    """SETUP ONLY: a stop of `driver` carrying one `product`, its delivery at `status`."""
    order = order_with_lines(db, trip_customer(db), [(product, 1)], status=OrderStatus.OUT_FOR_DELIVERY)
    return delivery_for(db, order, driver, status)


# --------------------------------------------------------------------------- #
# Blind
# --------------------------------------------------------------------------- #


def test_the_count_dialog_never_carries_an_expected_figure(client, db, aziz, pump, van, manager_claim_headers):
    assert receipt(client, manager_claim_headers, pump.id, 5).status_code == 201
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)

    r = count_dialog(client, manager_claim_headers, van)

    assert r.status_code == 200, r.get_json()
    data = r.get_json()["data"]
    assert data == {
        "vehicle": {"id": van.id, "name": "Damas", "plate_number": "01A123BC"},
        "products": [{"product_id": pump.id, "name": "Qo'l nasosi"}],
        "block_code": None,
    }
    text = json.dumps(data)
    for word in ("expected", "balance", "quantity", "on_board"):
        assert word not in text


def test_the_warehouse_dialog_names_no_van(client, db, pump, manager_claim_headers):
    receipt(client, manager_claim_headers, pump.id, 5)
    r = count_dialog(client, manager_claim_headers)
    assert r.get_json()["data"] == {
        "vehicle": None,
        "products": [{"product_id": pump.id, "name": "Qo'l nasosi"}],
        "block_code": None,
    }


def test_an_unknown_van_is_404(client, db, manager_claim_headers):
    r = client.get(COUNTS + "/new", query_string={"vehicle_id": 987654}, headers=manager_claim_headers)
    assert (r.status_code, r.get_json()["error_code"]) == (404, "VEHICLE_NOT_FOUND")
    r = client.post(COUNTS, json={"vehicle_id": 987654, "lines": []}, headers=manager_claim_headers)
    assert (r.status_code, r.get_json()["error_code"]) == (404, "VEHICLE_NOT_FOUND")


def test_an_operator_cannot_count(client, db, van, operator_claim_headers):
    assert count_dialog(client, operator_claim_headers, van).status_code == 403


# --------------------------------------------------------------------------- #
# Differences open cases; the accountable driver answers every count
# --------------------------------------------------------------------------- #


def test_a_short_count_opens_a_case_and_tells_the_driver(
    client, app, db, clock, enqueued, slack, aziz, pump, van, manager_claim_headers, manager_user
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    enqueued.clear()

    r = office_count(client, manager_claim_headers, van, [(pump, 2)])

    assert r.status_code == 201, r.get_json()
    data = r.get_json()["data"]
    case = StockCase.query.one()
    count = StockCount.query.one()
    assert data == {
        "id": count.id,
        "kind": "office",
        "vehicle": {"id": van.id, "name": "Damas", "plate_number": "01A123BC"},
        "counter_name": "Malika Menejer",
        "answering_driver_name": "Aziz",
        "counted_at": _iso(NOW),
        "answer": None,
        "can_close_answer": True,
        "answer_closed": None,
        # Published once (`VanStockService.counts_differing`, as the Stock tab's last count reads it): the page never
        # works it out from the lines.
        "matched": False,
        # The stored flag of an admin's own recount (the Slack alert and the digest read the same column).
        "flagged_self": False,
        "lines": [{"product_id": pump.id, "name": "Qo'l nasosi", "expected": 3, "counted": 2, "difference": -1}],
        "cases": [{"id": case.id, "kind": "van_short", "product_id": pump.id, "quantity": 1, "status": "open"}],
    }
    # The case names the period's driver and holds the missing unit; the van's record drops to what was counted.
    assert (case.kind, case.quantity, case.driver_id, case.second_driver_id, case.count_id) == (
        "van_short",
        1,
        aziz.id,
        None,
        count.id,
    )
    assert (case.opened_by_user_id, case.vehicle_id, case.status) == (manager_user.id, van.id, "open")
    assert (case.unit_price, case.charge_deadline) == (Decimal("60000.00"), date(2027, 3, 1))
    assert timezone_utils.ensure_utc(case.discovered_at) == NOW == timezone_utils.ensure_utc(count.counted_at)
    assert count.answering_driver_id == aziz.id
    moved = StockMovement.query.filter_by(case_id=case.id).one()
    assert (moved.movement_type, moved.quantity, moved.from_place, moved.from_vehicle_id, moved.to_place) == (
        "to_case",
        1,
        "vehicle",
        van.id,
        "case",
    )
    assert moved.count_id == count.id
    assert van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 2, "free": 2}]
    assert product_row(client, manager_claim_headers, pump)["in_cases"] == 1

    assert enqueued == [
        (ZERO, (pump.id,), {}),  # one unit left what can be sold, into the case
        (
            PUSH,
            (
                A_TG,
                "count_recorded",
                {
                    "count_id": count.id,
                    "kind": "office",
                    "vehicle_name": "Damas",
                    "plate_number": "01A123BC",
                    "counter_name": "Malika Menejer",
                    "counted_at": _iso(NOW),
                    "lines": [{"product_name": "Qo'l nasosi", "counted": 2, "expected_if_different": 3}],
                },
            ),
            {},
        ),
        (ALERT, (case.id,), {}),
    ]
    assert slack == []  # the post is the task's, after the commit


def test_a_matching_count_still_goes_to_the_driver(client, db, clock, enqueued, aziz, pump, van, manager_claim_headers):
    handle = make_accessory(db, name="Ko'tarish dastagi")
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    put_on_van(db, van, handle, 5)
    enqueued.clear()

    r = office_count(client, manager_claim_headers, van, [(pump, 3), (handle, 5)])

    assert r.status_code == 201, r.get_json()
    count = StockCount.query.one()
    assert StockCase.query.count() == 0
    assert r.get_json()["data"]["matched"] is True
    assert enqueued == [
        (
            PUSH,
            (
                A_TG,
                "count_recorded",
                {
                    "count_id": count.id,
                    "kind": "office",
                    "vehicle_name": "Damas",
                    "plate_number": "01A123BC",
                    "counter_name": "Malika Menejer",
                    "counted_at": _iso(NOW),
                    "lines": [
                        {"product_name": "Ko'tarish dastagi", "counted": 5, "expected_if_different": None},
                        {"product_name": "Qo'l nasosi", "counted": 3, "expected_if_different": None},
                    ],
                },
            ),
            {},
        )
    ]
    assert [row["balance"] for row in van_row(client, manager_claim_headers, van)["lines"]] == [5, 3]


def test_the_case_opened_task_posts_slack_and_asks_the_named_driver_to_explain(
    client, db, clock, monkeypatch, enqueued, slack, aziz, pump, van, manager_claim_headers
):
    monkeypatch.setenv("FLASK_ENV", "testing")
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    office_count(client, manager_claim_headers, van, [(pump, 2)])
    case = StockCase.query.one()
    enqueued.clear()

    alert_case_opened.run(case.id)

    assert slack == [
        (
            (
                f"🚨 *Van stock case* — #{case.id} Van count short\n"
                "Van: Damas 01A123BC | Driver: Aziz\n"
                "Qo'l nasosi: 1 | Discovered: 2026-12-01 01:30\n"
                "Time: 2026-12-01 01:30:00 +0500 | Env: testing\n"
                f"Action: {ADMIN_SITE}/delivery/van-stock?case={case.id}",
            ),
            {},
        )
    ]
    assert enqueued == [
        (
            PUSH,
            (
                A_TG,
                "case_opened",
                {
                    "case_id": case.id,
                    "kind": "van_short",
                    "vehicle_names": ["Damas"],
                    "product_name": "Qo'l nasosi",
                    "quantity": 1,
                    "discovered_at": _iso(NOW),
                },
            ),
            {},
        )
    ]


def test_a_warehouse_case_alerts_slack_and_pushes_nothing(
    client, db, clock, monkeypatch, enqueued, slack, pump, manager_claim_headers
):
    monkeypatch.setenv("FLASK_ENV", "testing")
    receipt(client, manager_claim_headers, pump.id, 5)
    office_count(client, manager_claim_headers, None, [(pump, 7)])
    case = StockCase.query.one()
    enqueued.clear()

    alert_case_opened.run(case.id)

    assert slack == [
        (
            (
                f"🚨 *Van stock case* — #{case.id} Warehouse count over\n"
                "Van: warehouse | Driver: warehouse\n"
                "Qo'l nasosi: 2 | Discovered: 2026-12-01 01:30\n"
                "Time: 2026-12-01 01:30:00 +0500 | Env: testing\n"
                f"Action: {ADMIN_SITE}/delivery/van-stock?case={case.id}",
            ),
            {},
        )
    ]
    assert enqueued == []


def test_a_case_that_is_gone_posts_nothing(db, enqueued, slack):
    assert alert_case_opened.run(987654) is False
    assert (slack, enqueued) == ([], [])


def test_a_zero_record_count_finding_two_opens_van_over(
    client, db, clock, enqueued, aziz, pump, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 4)
    trip_on_van(db, aziz, van)
    movements_before = StockMovement.query.count()
    enqueued.clear()

    r = office_count(client, manager_claim_headers, van, [(pump, 2)])

    assert r.status_code == 201, r.get_json()
    case = StockCase.query.one()
    assert (case.kind, case.quantity, case.driver_id, case.charge_deadline) == ("van_over", 2, aziz.id, None)
    assert case.unit_price == Decimal("60000.00")
    # Nothing moves until a manager decides it.
    assert StockMovement.query.count() == movements_before
    assert van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 0, "free": 0}]
    row = product_row(client, manager_claim_headers, pump)
    assert (row["warehouse"], row["in_cases"]) == (4, 0)
    assert r.get_json()["data"]["lines"] == [
        {"product_id": pump.id, "name": "Qo'l nasosi", "expected": 0, "counted": 2, "difference": 2}
    ]
    assert [c[0] for c in enqueued] == [PUSH, ALERT]


def test_a_warehouse_count_opens_a_warehouse_case(client, db, clock, enqueued, pump, manager_claim_headers):
    receipt(client, manager_claim_headers, pump.id, 5)
    enqueued.clear()

    r = office_count(client, manager_claim_headers, None, [(pump, 4)])

    assert r.status_code == 201, r.get_json()
    data = r.get_json()["data"]
    case = StockCase.query.one()
    assert (data["vehicle"], data["answering_driver_name"]) == (None, None)
    assert (case.kind, case.quantity, case.vehicle_id, case.driver_id, case.charge_deadline) == (
        "warehouse_short",
        1,
        None,
        None,
        None,
    )
    moved = StockMovement.query.filter_by(case_id=case.id).one()
    assert (moved.movement_type, moved.from_place, moved.from_vehicle_id, moved.to_place) == (
        "to_case",
        "warehouse",
        None,
        "case",
    )
    row = product_row(client, manager_claim_headers, pump)
    assert (row["warehouse"], row["in_cases"], row["available"]) == (4, 1, 4)
    # No driver answers a warehouse count: only the case alert.
    assert enqueued == [(ZERO, (pump.id,), {}), (ALERT, (case.id,), {})]


# --------------------------------------------------------------------------- #
# Refused
# --------------------------------------------------------------------------- #


def _stop_under_way(db, ctx):
    _stop(db, ctx["aziz"], ctx["pump"])
    return ctx["manager_claim_headers"]


def _transfer_pending(db, ctx):
    pending_transfer(db, ctx["van"], ctx["aziz"], ctx["bobur"])
    return ctx["manager_claim_headers"]


def _transfer_pending_in(db, ctx):
    """A transfer from another van to Aziz, who is on this van: pending, so its `to_vehicle_id` is still null."""
    pending_transfer(db, make_van(db, "Labo", "01B456CD"), ctx["bobur"], ctx["aziz"])
    return ctx["manager_claim_headers"]


def _manager_is_the_driver(db, ctx):
    """The manager himself answers for the van: he opened its last trip."""
    session = ctx["session"]
    session.driver_user_id = as_driver(db, ctx["manager_user"]).id
    db.session.commit()
    return ctx["manager_claim_headers"]


def _admin_rides_along(db, ctx):
    ride_along(db, ctx["session"], ctx["admin_user"])
    return ctx["admin_claim_headers"]


def _recount_pending(db, ctx):
    db.session.add(
        StockCount(
            vehicle_id=ctx["van"].id,
            kind=StockCountKind.OFFICE.value,
            counter_user_id=ctx["admin_user"].id,
            recount_pending=True,
        )
    )
    db.session.commit()
    return ctx["manager_claim_headers"]


def _van_inactive(db, ctx):
    ctx["van"].is_active = False
    db.session.commit()
    return ctx["manager_claim_headers"]


@pytest.mark.parametrize(
    "setup, code",
    [
        (_stop_under_way, "stop_under_way"),
        (_transfer_pending, "transfer_pending"),
        (_transfer_pending_in, "transfer_pending"),
        (_manager_is_the_driver, "self_record"),
        (_admin_rides_along, "self_record"),
        (_recount_pending, "recount_pending"),
        (_van_inactive, "vehicle_inactive"),
    ],
    ids=[
        "stop_under_way",
        "transfer_pending_out",
        "transfer_pending_in",
        "self_record_manager",
        "self_record_rider",
        "recount",
        "inactive",
    ],
)
def test_counts_are_refused_while(
    client,
    db,
    enqueued,
    setup,
    code,
    aziz,
    bobur,
    pump,
    van,
    manager_user,
    admin_user,
    manager_claim_headers,
    admin_claim_headers,
):
    session = trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    headers = setup(db, dict(locals()))
    counts_before = StockCount.query.count()
    enqueued.clear()

    assert count_dialog(client, headers, van).get_json()["data"]["block_code"] == code
    blocked(office_count(client, headers, van, [(pump, 1)]), code)

    db.session.expire_all()
    assert StockCount.query.count() == counts_before
    assert (StockCase.query.count(), StockCountLine.query.count()) == (0, 0)
    assert StockHolding.query.filter_by(vehicle_id=van.id, product_id=pump.id).one().quantity == 3
    assert enqueued == []


@pytest.mark.parametrize("place", ["van", "warehouse"])
def test_a_count_waits_for_the_undecided_over_case_of_its_place(
    place, client, db, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    """An over case moves nothing until it is decided, so a second count would find the same units again and open a
    second case for them: deciding both would book them twice."""
    receipt(client, manager_claim_headers, pump.id, 10)
    trip_on_van(db, aziz, van)
    counted_place, elsewhere = (van, None) if place == "van" else (None, van)
    on_record = {"van": 0, "warehouse": 10}
    first = office_count(client, manager_claim_headers, counted_place, [(pump, on_record[place] + 3)])
    assert first.status_code == 201, first.get_json()

    dialog = count_dialog(client, manager_claim_headers, counted_place).get_json()["data"]
    assert dialog["block_code"] == "over_case_open"
    blocked(
        office_count(client, manager_claim_headers, counted_place, [(pump, on_record[place] + 3)]), "over_case_open"
    )
    assert (StockCount.query.count(), StockCase.query.count()) == (1, 1)
    # The other place is counted as usual.
    assert count_dialog(client, manager_claim_headers, elsewhere).get_json()["data"]["block_code"] is None

    if place == "van":
        count_id = first.get_json()["data"]["id"]
        assert answer_count(client, aziz, count_id, "agree").status_code == 200
    assert decide(client, admin_claim_headers, StockCase.query.one().id, "found").status_code == 200
    # Decided: the units are on record, so counting again matches and opens nothing.
    again = office_count(client, manager_claim_headers, counted_place, [(pump, on_record[place] + 3)])
    assert again.status_code == 201, again.get_json()
    assert StockCase.query.count() == 1


def test_a_short_case_does_not_hold_up_the_next_count(client, db, aziz, pump, van, manager_claim_headers):
    """A short count's units already left the record for the case, so the next count cannot find them missing again."""
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    assert office_count(client, manager_claim_headers, van, [(pump, 2)]).status_code == 201

    assert count_dialog(client, manager_claim_headers, van).get_json()["data"]["block_code"] is None
    assert office_count(client, manager_claim_headers, van, [(pump, 2)]).status_code == 201
    assert StockCase.query.count() == 1


def test_a_water_only_stop_under_way_never_blocks_a_count(client, db, clock, aziz, pump, van, manager_claim_headers):
    water = nineteen(db, trip_category(db))
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    _stop(db, aziz, water)

    assert count_dialog(client, manager_claim_headers, van).get_json()["data"]["block_code"] is None
    assert office_count(client, manager_claim_headers, van, [(pump, 3)]).status_code == 201


def test_a_count_missing_a_newly_active_accessory_is_refused(
    client, db, enqueued, aziz, pump, van, manager_claim_headers
):
    handle = make_accessory(db, name="Ko'tarish dastagi")
    handle.is_active = False
    db.session.commit()
    trip_on_van(db, aziz, van)

    dialog = count_dialog(client, manager_claim_headers, van).get_json()["data"]
    assert dialog["products"] == [{"product_id": pump.id, "name": "Qo'l nasosi"}]
    handle.is_active = True  # the handle is switched on while the screen is open
    db.session.commit()
    enqueued.clear()

    blocked(office_count(client, manager_claim_headers, van, [(pump, 0)]), "count_lines_changed")
    assert StockCount.query.count() == 0
    assert enqueued == []
    # A box for a product that is not an active accessory is the same refusal.
    water = nineteen(db, trip_category(db))
    blocked(
        office_count(client, manager_claim_headers, van, [(pump, 0), (handle, 0), (water, 0)]), "count_lines_changed"
    )


def test_a_product_counted_twice_is_a_400(client, db, pump, van, aziz, manager_claim_headers):
    trip_on_van(db, aziz, van)
    r = office_count(client, manager_claim_headers, van, [(pump, 1), (pump, 2)])
    assert r.status_code == 400, r.get_json()
    r = office_count(client, manager_claim_headers, van, [(pump, -1)])
    assert r.status_code == 400, r.get_json()
    assert StockCount.query.count() == 0


# --------------------------------------------------------------------------- #
# Which boxes: every active accessory, and every accessory still holding units anywhere
# --------------------------------------------------------------------------- #


def _retired(db, name):
    product = make_accessory(db, name=name)
    product.is_active = False
    db.session.commit()
    return product


def _boxes(client, headers, vehicle):
    return [row["name"] for row in count_dialog(client, headers, vehicle).get_json()["data"]["products"]]


def _units_on_van(db, product, van):
    put_on_van(db, van, product, 2)


def _units_in_a_case(db, product, van):
    open_case(db, van, product, kind=StockCaseKind.VAN_SHORT, quantity=1)


@pytest.mark.parametrize("where", [_units_on_van, _units_in_a_case], ids=["on_a_van", "in_an_open_case"])
def test_a_retired_accessory_still_holding_units_gets_a_box_on_every_count(
    client, db, where, aziz, pump, van, manager_claim_headers
):
    old = make_accessory(db, name="Eski nasos")
    where(db, old, van)
    old.is_active = False
    db.session.commit()
    _retired(db, "Eski dastak")  # retired, and no unit anywhere: no box
    other = make_van(db, "Labo", "01B456CD")
    trip_on_van(db, aziz, van)

    for place in (van, other, None):
        assert _boxes(client, manager_claim_headers, place) == ["Eski nasos", "Qo'l nasosi"], place


def test_a_count_that_leaves_out_a_retired_accessory_with_units_is_refused(
    client, db, clock, aziz, pump, van, manager_claim_headers
):
    old = make_accessory(db, name="Eski nasos")
    put_on_van(db, van, old, 2)
    old.is_active = False
    db.session.commit()
    trip_on_van(db, aziz, van)

    blocked(office_count(client, manager_claim_headers, van, [(pump, 0)]), "count_lines_changed")
    assert StockCount.query.count() == 0

    r = office_count(client, manager_claim_headers, van, [(pump, 0), (old, 2)])
    assert r.status_code == 201, r.get_json()
    assert [(line["name"], line["expected"], line["counted"]) for line in r.get_json()["data"]["lines"]] == [
        ("Eski nasos", 2, 2),
        ("Qo'l nasosi", 0, 0),
    ]


def test_a_count_locks_every_accessory_row(client, db, monkeypatch, aziz, pump, van, manager_claim_headers):
    """The set `count_block` re-reads (active, or holding units) is only settled under every accessory's row lock."""
    gone = _retired(db, "Eski dastak")
    water = nineteen(db, trip_category(db))
    trip_on_van(db, aziz, van)
    locked = []
    real = InventoryService.lock_product_rows

    def spy(product_ids):
        locked.append(sorted(set(product_ids)))
        return real(product_ids)

    monkeypatch.setattr(InventoryService, "lock_product_rows", staticmethod(spy))

    assert office_count(client, manager_claim_headers, van, [(pump, 0)]).status_code == 201
    assert locked == [sorted([pump.id, gone.id])]
    assert water.id not in locked[0]


# --------------------------------------------------------------------------- #
# The last count, on the stock page and the driver's 🚚 screen; the count list
# --------------------------------------------------------------------------- #


def test_the_last_count_shows_on_the_page_and_the_driver_screen(
    client, app, db, clock, aziz, pump, van, manager_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    receipt(client, manager_claim_headers, pump.id, 5)
    office_count(client, manager_claim_headers, van, [(pump, 3)])
    van_count = StockCount.query.filter_by(vehicle_id=van.id).one()
    office_count(client, manager_claim_headers, None, [(pump, 4)])
    warehouse_count = StockCount.query.filter_by(vehicle_id=None).one()

    expected_van = {
        "id": van_count.id,
        "kind": "office",
        "counted_at": _iso(NOW),
        "matched": True,
        "answer": None,
    }
    assert van_row(client, manager_claim_headers, van)["last_count"] == expected_van
    assert mine(client, app, aziz)["last_count"] == expected_van
    assert stock_page(client, manager_claim_headers)["warehouse"] == {
        "last_count": {
            "id": warehouse_count.id,
            "kind": "office",
            "counted_at": _iso(NOW),
            "matched": False,
            "answer": None,
        }
    }


def test_the_count_list_pages_counts_by_van(client, db, clock, aziz, pump, van, manager_claim_headers):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    first = office_count(client, manager_claim_headers, van, [(pump, 3)]).get_json()["data"]
    second = office_count(client, manager_claim_headers, None, [(pump, 0)]).get_json()["data"]

    r = client.get(COUNTS, query_string={"vehicle_id": van.id}, headers=manager_claim_headers)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"] == {"items": [first], "page": 1, "per_page": 20, "total": 1}

    everything = client.get(COUNTS, headers=manager_claim_headers).get_json()["data"]
    assert [row["id"] for row in everything["items"]] == [second["id"], first["id"]]

    warehouse = client.get(COUNTS, query_string={"place": "warehouse"}, headers=manager_claim_headers)
    assert warehouse.status_code == 200, warehouse.get_json()
    assert warehouse.get_json()["data"] == {"items": [second], "page": 1, "per_page": 20, "total": 1}

    # A van and the warehouse at once name two places: refused, never an empty page.
    both = client.get(COUNTS, query_string={"place": "warehouse", "vehicle_id": van.id}, headers=manager_claim_headers)
    assert both.status_code == 400, both.get_json()
    assert client.get(COUNTS, query_string={"place": "van"}, headers=manager_claim_headers).status_code == 400


def test_the_case_alert_and_the_stock_push_are_registered_where_workers_look(celery_app_module):
    """Prod workers import only the `include` list: a module missing from it registers nothing."""
    assert "business_app.tasks.van_stock_tasks" in celery_app_module.celery.conf.include
    assert (alert_case_opened.name, push_stock_event.name) == (ALERT, PUSH)
    assert {ALERT, PUSH} <= set(celery_app_module.celery.tasks)
    assert (push_stock_event.max_retries, push_stock_event.default_retry_delay) == (3, 60)


@pytest.fixture
def webhooks(monkeypatch):
    """Every staff-bot webhook the push task sends, bound against `_send_staff_webhook`; each answers `result`."""
    signature = inspect.signature(staff_tasks._send_staff_webhook)
    sent, outcome = [], {"result": True}

    def _send(*args, **kwargs):
        sent.append(dict(signature.bind(*args, **kwargs).arguments))
        return outcome["result"]

    monkeypatch.setattr(staff_tasks, "_send_staff_webhook", _send)
    return sent, outcome


def test_the_stock_push_posts_to_the_stock_route_keyed_on_its_own_id(webhooks):
    sent, _ = webhooks
    payload = {"case_id": 7, "kind": "van_short"}

    push_stock_event.push_request(id="task-abc")
    try:
        push_stock_event.run(A_TG, "case_opened", payload)
    finally:
        push_stock_event.pop_request()

    assert sent == [
        {
            "endpoint": "/internal/stock-event",
            "data": {
                "telegram_id": A_TG,
                "event": "case_opened",
                "payload": payload,
                "event_id": "stock-event:task-abc",
            },
        }
    ]


def test_the_stock_push_retries_a_failed_webhook(webhooks, monkeypatch):
    _, outcome = webhooks
    outcome["result"] = False
    retries = []

    def fake_retry(*args, **kwargs):
        inspect.signature(push_stock_event.retry).bind(*args, **kwargs)
        retries.append(kwargs)
        raise Retry()

    monkeypatch.setattr(push_stock_event, "retry", fake_retry)
    with pytest.raises(Retry):
        push_stock_event.run(A_TG, "count_recorded", {"count_id": 7})
    assert len(retries) == 1 and "count_recorded" in str(retries[0]["exc"])


# --------------------------------------------------------------------------- #
# REAL POSTGRES: the product lock (FOR NO KEY UPDATE), tz-aware columns, the CHECKs
# --------------------------------------------------------------------------- #


def test_a_short_count_on_REAL_POSTGRES(pg_app, pg_db, monkeypatch, enqueued):
    from flask_jwt_extended import create_access_token

    from business_app.models.bottle import DriverBottleSession
    from business_app.models.user import User
    from shared.enums import DriverBottleSessionStatus, UserRole, UserType

    monkeypatch.setattr(timezone_utils, "get_utc_now", lambda: NOW)
    manager = User(
        email="pg-count-manager@example.com",
        phone="+998909400001",
        password_hash="x",
        first_name="Malika",
        last_name="Menejer",
        user_type=UserType.STAFF,
        role=UserRole.MANAGER,
        status=UserStatus.ACTIVE,
        is_verified=True,
    )
    driver = User(
        email="pg-count-driver@example.com",
        phone="+998909400002",
        password_hash="x",
        first_name="Aziz",
        user_type=UserType.STAFF,
        role=UserRole.DELIVERY_DRIVER,
        status=UserStatus.ACTIVE,
        is_verified=True,
        telegram_id=str(A_TG),
    )
    pg_db.session.add_all([manager, driver])
    pg_db.session.commit()
    van = make_van(pg_db)
    pump = make_accessory(pg_db)
    pg_db.session.add(
        DriverBottleSession(
            session_ref="PG-COUNT-TRIP-1",
            driver_user_id=driver.id,
            vehicle_id=van.id,
            status=DriverBottleSessionStatus.OPEN,
            started_at=NOW,
        )
    )
    pg_db.session.commit()
    put_on_van(pg_db, van, pump, 3)
    token = create_access_token(identity=str(manager.id), additional_claims={"role": "manager"})
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    enqueued.clear()

    r = office_count(pg_app.test_client(), headers, van, [(pump, 2)])

    assert r.status_code == 201, r.get_json()
    pg_db.session.expire_all()
    case = StockCase.query.one()
    count = StockCount.query.one()
    assert (case.kind, case.quantity, case.driver_id) == ("van_short", 1, driver.id)
    assert case.charge_deadline == date(2027, 3, 1)
    assert case.discovered_at == count.counted_at == NOW
    assert StockHolding.query.filter_by(vehicle_id=van.id, product_id=pump.id).one().quantity == 2
    assert [c[0] for c in enqueued] == [ZERO, PUSH, ALERT]
