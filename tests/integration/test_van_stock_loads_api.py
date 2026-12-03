"""Loads onto a van and returns from it (spec 2026-11-18 §6.13), and the driver's answer (§6.16 `load_disputed`).

Driven through the routes the apps call: `GET /admin/van-stock/vehicles/<id>/load-form?count_id=` (Load step 2, after
the step-1 count), `POST /admin/van-stock/vehicles/<id>/loads`, `POST /admin/van-stock/vehicles/<id>/returns` and the
staff bot's `POST /staff/stock/loads/<id>/answer`. Celery publishes are read from the `enqueued` recorder; a disputed
load's one Slack post and one ✍️ request come from `van_stock.alert_load_disputed`, run here by hand against the
`slack` recorder. The clock is the
one clock (`timezone_utils.get_utc_now`), pinned by `van_stock_clock` at 12:00 on 19 Nov 2026 in Tashkent.
"""

from datetime import UTC, date, datetime

import pytest

from business_app.models.van_stock import StockCase, StockCount, StockLoad, StockMovement, StockTransfer
from business_app.serializers.sales_serializers import _iso
from business_app.services.inventory_service import InventoryService
from business_app.tasks.van_stock_tasks import alert_load_disputed
from business_app.utils import timezone_utils
from business_app.utils.local_windows import local_date
from shared.enums import DeliveryStatus, OrderStatus, StockCaseKind, StockCaseStatus, StockTransferStatus, UserStatus
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `slack`, `van_stock_clock`, ...)
    A_TG,
    ALERT_LOAD,
    COUNTS,
    PUSH,
    answer_load,
    as_driver,
    aziz,
    blocked,
    bobur,
    load,
    load_form,
    make_accessory,
    make_van,
    mine,
    office_count,
    open_case,
    operator_claim_headers,
    pending_transfer,
    product_row,
    pump,
    put_on_van,
    receipt,
    ride_along,
    slack,
    take_back,
    trip_on_van,
    van,
    van_row,
    van_stock_clock,
)
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import ADMIN_SITE, delivery_for, order_with_lines, trip_customer

pytestmark = pytest.mark.integration

COUNT_ANSWER = "/api/v1/staff/stock/counts/{}/answer"


@pytest.fixture
def handle(db):
    return make_accessory(db, name="Ko'tarish dastagi", price=40000)


def counted(client, headers, van, lines):
    """An office count of the van that the test expects to be saved; returns its id."""
    r = office_count(client, headers, van, lines)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]["id"]


def order_for(db, driver, lines, *, delivery_date, status=DeliveryStatus.ASSIGNED):
    """SETUP ONLY: an open order of `lines` assigned to `driver`, due on `delivery_date` (None = as soon as
    possible)."""
    order = order_with_lines(db, trip_customer(db), lines, status=OrderStatus.CONFIRMED)
    order.delivery_date = delivery_date
    db.session.commit()
    delivery_for(db, order, driver, status)
    return order


def need(form, product):
    return next(line["todays_need"] for line in form["lines"] if line["product_id"] == product.id)


def balance(client, headers, van, product):
    return next(line["balance"] for line in van_row(client, headers, van)["lines"] if line["product_id"] == product.id)


# --------------------------------------------------------------------------- #
# The load
# --------------------------------------------------------------------------- #


def test_a_load_starts_with_its_count_and_saves_two_accessories_once(
    client, app, db, van_stock_clock, enqueued, aziz, pump, handle, van, manager_user, manager_claim_headers
):
    assert receipt(client, manager_claim_headers, pump.id, 5).status_code == 201
    assert receipt(client, manager_claim_headers, handle.id, 5).status_code == 201
    trip_on_van(db, aziz, van)
    order_for(db, aziz, [(pump, 1)], delivery_date=date(2026, 11, 19))
    count_id = counted(client, manager_claim_headers, van, [(pump, 0), (handle, 0)])
    enqueued.clear()

    assert load_form(client, manager_claim_headers, van.id, count_id) == {
        "lines": [
            {"product_id": handle.id, "name": "Ko'tarish dastagi", "on_van_after_count": 0, "todays_need": 0},
            {"product_id": pump.id, "name": "Qo'l nasosi", "on_van_after_count": 0, "todays_need": 1},
        ],
        "block_code": None,
    }

    r = load(client, manager_claim_headers, van.id, count_id, [(pump, 2), (handle, 3)])

    assert r.status_code == 201, r.get_json()
    stock_load = StockLoad.query.one()
    assert r.get_json()["data"] == {
        "id": stock_load.id,
        "kind": "load",
        "vehicle": {"id": van.id, "name": "Damas", "plate_number": "01A123BC"},
        "count_id": count_id,
        "accountable_driver_name": "Aziz",
        "answer": None,
        "lines": [
            {"product_id": handle.id, "name": "Ko'tarish dastagi", "quantity": 3},
            {"product_id": pump.id, "name": "Qo'l nasosi", "quantity": 2},
        ],
    }
    assert (stock_load.kind, stock_load.count_id, stock_load.actor_user_id, stock_load.accountable_driver_id) == (
        "load",
        count_id,
        manager_user.id,
        aziz.id,
    )
    assert db.session.get(StockCount, count_id).load_id == stock_load.id
    moved = StockMovement.query.filter_by(load_id=stock_load.id).order_by(StockMovement.product_id).all()
    assert [
        (m.movement_type, m.product_id, m.quantity, m.from_place, m.to_place, m.to_vehicle_id, m.accountable_driver_id)
        for m in moved
    ] == [
        ("load", pump.id, 2, "warehouse", "vehicle", van.id, aziz.id),
        ("load", handle.id, 3, "warehouse", "vehicle", van.id, aziz.id),
    ]
    # On the van at once, and off the warehouse shelf.
    assert [(line["product_id"], line["on_board"]) for line in mine(client, app, aziz)["lines"]] == [
        (handle.id, 3),
        (pump.id, 2),
    ]
    assert (
        product_row(client, manager_claim_headers, pump)["warehouse"],
        product_row(client, manager_claim_headers, handle)["warehouse"],
    ) == (3, 2)
    assert enqueued == [
        (
            PUSH,
            (
                A_TG,
                "load_recorded",
                {
                    "load_id": stock_load.id,
                    "kind": "load",
                    "actor_name": "Malika Menejer",
                    "vehicle_name": "Damas",
                    "plate_number": "01A123BC",
                    "lines": [
                        {"product_name": "Ko'tarish dastagi", "quantity": 3},
                        {"product_name": "Qo'l nasosi", "quantity": 2},
                    ],
                },
            ),
            {},
        )
    ]

    # Saved once: the count served this load; the next load needs a new count.
    assert load_form(client, manager_claim_headers, van.id, count_id)["block_code"] == "count_required"
    blocked(load(client, manager_claim_headers, van.id, count_id, [(pump, 1)]), "count_required")
    assert StockLoad.query.count() == 1


def test_a_load_the_warehouse_cannot_cover_is_refused_and_writes_nothing(
    client, db, van_stock_clock, enqueued, aziz, pump, handle, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    receipt(client, manager_claim_headers, handle.id, 1)
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0), (handle, 0)])
    enqueued.clear()

    r = load(client, manager_claim_headers, van.id, count_id, [(pump, 2), (handle, 2)])

    body = r.get_json()
    assert (r.status_code, body["error_code"], body["details"]) == (
        409,
        "STOCK_ACTION_BLOCKED",
        {"block_code": "warehouse_short", "product_id": handle.id},
    )
    db.session.expire_all()
    assert (StockLoad.query.count(), StockMovement.query.filter_by(movement_type="load").count()) == (0, 0)
    assert db.session.get(StockCount, count_id).load_id is None
    assert enqueued == []


def test_a_load_body_needs_lines_each_once_and_above_zero(
    client, db, van_stock_clock, aziz, pump, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0)])

    for lines in ([], [(pump, 0)], [(pump, 1), (pump, 1)]):
        assert load(client, manager_claim_headers, van.id, count_id, lines).status_code == 400
        assert take_back(client, manager_claim_headers, van.id, lines).status_code == 400
    assert StockLoad.query.count() == 0


def test_an_unknown_van_is_404(client, db, van_stock_clock, pump, manager_claim_headers):
    for r in (
        client.get("/api/v1/admin/van-stock/vehicles/987654/load-form", headers=manager_claim_headers),
        client.post(
            "/api/v1/admin/van-stock/vehicles/987654/loads",
            json={"count_id": 1, "lines": [{"product_id": pump.id, "quantity": 1}]},
            headers=manager_claim_headers,
        ),
        client.post(
            "/api/v1/admin/van-stock/vehicles/987654/returns",
            json={"lines": [{"product_id": pump.id, "quantity": 1}]},
            headers=manager_claim_headers,
        ),
    ):
        assert (r.status_code, r.get_json()["error_code"]) == (404, "VEHICLE_NOT_FOUND")


def test_an_operator_cannot_load(client, db, van_stock_clock, aziz, pump, van, operator_claim_headers):
    trip_on_van(db, aziz, van)
    r = client.get(f"/api/v1/admin/van-stock/vehicles/{van.id}/load-form", headers=operator_claim_headers)
    assert r.status_code == 403


# --------------------------------------------------------------------------- #
# The driver's answer
# --------------------------------------------------------------------------- #


def test_correct_records_the_answer_and_lists_what_is_on_the_van(
    client, app, db, van_stock_clock, enqueued, aziz, pump, handle, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    receipt(client, manager_claim_headers, handle.id, 5)
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0), (handle, 0)])
    load(client, manager_claim_headers, van.id, count_id, [(pump, 2)])
    stock_load = StockLoad.query.one()
    enqueued.clear()
    van_stock_clock.advance(minutes=5)

    r = answer_load(client, app, aziz, stock_load.id, "correct")

    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"] == {
        "load_id": stock_load.id,
        "answer": "correct",
        "disputed_case_ids": [],
        # "Qayd qilindi. Mashinada: …": what the van holds now, the handle it does not hold left out.
        "on_board": [{"product_name": "Qo'l nasosi", "quantity": 2}],
    }
    db.session.expire_all()
    stock_load = StockLoad.query.one()
    assert (stock_load.answer, timezone_utils.ensure_utc(stock_load.answered_at)) == ("correct", van_stock_clock.value)
    assert StockCase.query.count() == 0
    assert enqueued == []


def test_not_correct_opens_a_disputed_case_and_blocks_loads(
    client, app, db, monkeypatch, van_stock_clock, enqueued, slack, aziz, pump, van, manager_user, manager_claim_headers
):
    monkeypatch.setenv("FLASK_ENV", "testing")
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0)])
    load(client, manager_claim_headers, van.id, count_id, [(pump, 2)])
    stock_load = StockLoad.query.one()
    enqueued.clear()

    r = answer_load(client, app, aziz, stock_load.id, "not_correct")

    assert r.status_code == 200, r.get_json()
    case = StockCase.query.one()
    assert r.get_json()["data"] == {
        "load_id": stock_load.id,
        "answer": "not_correct",
        "disputed_case_ids": [case.id],
        "on_board": [{"product_name": "Qo'l nasosi", "quantity": 2}],
    }
    assert (case.kind, case.product_id, case.quantity, case.vehicle_id, case.driver_id, case.status) == (
        "load_disputed",
        pump.id,
        2,
        van.id,
        aziz.id,
        "open",
    )
    # The recorder is who opened it (Task 12's self set); no units move into a load_disputed case.
    assert (case.opened_by_user_id, case.count_id, case.charge_deadline) == (manager_user.id, None, None)
    assert timezone_utils.ensure_utc(case.discovered_at) == van_stock_clock.value
    assert StockMovement.query.filter_by(case_id=case.id).count() == 0
    assert balance(client, manager_claim_headers, van, pump) == 2
    db.session.expire_all()
    assert (StockLoad.query.one().answer, case.load_id) == ("not_correct", stock_load.id)
    assert enqueued == [(ALERT_LOAD, (stock_load.id,), {})]
    assert slack == []  # the post is the task's, after the commit

    enqueued.clear()
    assert alert_load_disputed.run(stock_load.id) is True
    assert slack == [
        (
            (
                f"🚨 *Van stock case* — Load disputed, load #{stock_load.id}\n"
                "Van: Damas 01A123BC | Driver: Aziz\n"
                "Discovered: 2026-11-19 12:00\n"
                f"Qo'l nasosi: 2 — #{case.id} {ADMIN_SITE}/delivery/van-stock?case={case.id}\n"
                "Time: 2026-11-19 12:00:00 +0500 | Env: testing",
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
                    "kind": "load_disputed",
                    "vehicle_names": ["Damas"],
                    "product_name": "Qo'l nasosi",
                    "quantity": 2,
                    "discovered_at": _iso(van_stock_clock.value),
                },
            ),
            {},
        )
    ]

    # The next load waits for the decision, even after a fresh matching count.
    van_stock_clock.advance(minutes=10)
    next_count = counted(client, manager_claim_headers, van, [(pump, 2)])
    assert load_form(client, manager_claim_headers, van.id, next_count)["block_code"] == "open_case"
    blocked(load(client, manager_claim_headers, van.id, next_count, [(pump, 1)]), "open_case")
    assert StockLoad.query.count() == 1


def test_not_correct_on_a_two_line_load_opens_a_case_per_line_and_loads_wait_for_all(
    client, app, db, van_stock_clock, enqueued, aziz, pump, handle, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    receipt(client, manager_claim_headers, handle.id, 5)
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0), (handle, 0)])
    load(client, manager_claim_headers, van.id, count_id, [(pump, 2), (handle, 3)])
    stock_load = StockLoad.query.one()
    enqueued.clear()

    r = answer_load(client, app, aziz, stock_load.id, "not_correct")

    assert r.status_code == 200, r.get_json()
    cases = StockCase.query.order_by(StockCase.id).all()
    # One case per line, in the page's order: each its product and the recorded quantity, linked to the load.
    assert [(c.kind, c.product_id, c.quantity, c.load_id, c.driver_id, c.status) for c in cases] == [
        ("load_disputed", handle.id, 3, stock_load.id, aziz.id, "open"),
        ("load_disputed", pump.id, 2, stock_load.id, aziz.id, "open"),
    ]
    assert r.get_json()["data"]["disputed_case_ids"] == [c.id for c in cases]
    # One alert for the load, never one per case (B22): one Slack post and one ✍️ for both.
    assert enqueued == [(ALERT_LOAD, (stock_load.id,), {})]

    # Loads wait while any of the load's cases is open. SETUP ONLY (until Task 12's decide route): decided in place.
    van_stock_clock.advance(minutes=10)
    cases[0].status, cases[0].decision = "decided", "recorded_right"
    db.session.commit()
    fresh = counted(client, manager_claim_headers, van, [(pump, 2), (handle, 3)])
    blocked(load(client, manager_claim_headers, van.id, fresh, [(pump, 1)]), "open_case")
    cases[1].status, cases[1].decision = "decided", "recorded_right"
    db.session.commit()
    assert load_form(client, manager_claim_headers, van.id, fresh)["block_code"] is None
    assert load(client, manager_claim_headers, van.id, fresh, [(pump, 1)]).status_code == 201


def test_a_disputed_load_posts_once_and_asks_once(
    client, app, db, monkeypatch, van_stock_clock, enqueued, slack, aziz, pump, handle, van, manager_claim_headers
):
    monkeypatch.setenv("FLASK_ENV", "testing")
    receipt(client, manager_claim_headers, pump.id, 5)
    receipt(client, manager_claim_headers, handle.id, 5)
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0), (handle, 0)])
    load(client, manager_claim_headers, van.id, count_id, [(pump, 2), (handle, 3)])
    stock_load = StockLoad.query.one()
    assert answer_load(client, app, aziz, stock_load.id, "not_correct").status_code == 200
    handle_case, pump_case = StockCase.query.order_by(StockCase.id).all()
    enqueued.clear()

    assert alert_load_disputed.run(stock_load.id) is True

    assert len(slack) == 1
    (text,), kwargs = slack[0]
    assert kwargs == {}
    lines = text.split("\n")
    assert lines[0] == f"🚨 *Van stock case* — Load disputed, load #{stock_load.id}"
    assert lines[1] == "Van: Damas 01A123BC | Driver: Aziz"
    assert lines[2] == "Discovered: 2026-11-19 12:00"
    assert lines[3] == f"Ko'tarish dastagi: 3 — #{handle_case.id} {ADMIN_SITE}/delivery/van-stock?case={handle_case.id}"
    assert lines[4] == f"Qo'l nasosi: 2 — #{pump_case.id} {ADMIN_SITE}/delivery/van-stock?case={pump_case.id}"
    assert lines[5] == "Time: 2026-11-19 12:00:00 +0500 | Env: testing"
    assert len(lines) == 6
    # One ✍️ request for the whole load: its first case is the one the button names, every product a line.
    assert enqueued == [
        (
            PUSH,
            (
                A_TG,
                "case_opened",
                {
                    "case_id": handle_case.id,
                    "kind": "load_disputed",
                    "vehicle_names": ["Damas"],
                    "product_name": "Ko'tarish dastagi",
                    "quantity": 3,
                    "discovered_at": _iso(van_stock_clock.value),
                    "lines": [
                        {"case_id": handle_case.id, "product_name": "Ko'tarish dastagi", "quantity": 3},
                        {"case_id": pump_case.id, "product_name": "Qo'l nasosi", "quantity": 2},
                    ],
                },
            ),
            {},
        )
    ]
    # A load that is gone posts nothing.
    slack.clear()
    enqueued.clear()
    assert alert_load_disputed.run(987654) is False
    assert (slack, enqueued) == ([], [])


def test_the_answer_locks_every_accessory_row(
    client, app, db, monkeypatch, van_stock_clock, aziz, pump, handle, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0), (handle, 0)])
    load(client, manager_claim_headers, van.id, count_id, [(pump, 2)])
    stock_load = StockLoad.query.one()
    locked = []
    real = InventoryService.lock_product_rows

    def spy(product_ids, *args, **kwargs):
        locked.append(set(product_ids))
        return real(product_ids, *args, **kwargs)

    monkeypatch.setattr(InventoryService, "lock_product_rows", staticmethod(spy))

    assert answer_load(client, app, aziz, stock_load.id, "not_correct").status_code == 200
    assert locked == [{pump.id, handle.id}]  # every accessory (spec §6.20), the one the load did not carry too


def test_a_second_answer_to_a_load_is_stale(
    client, app, db, van_stock_clock, enqueued, aziz, bobur, pump, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0)])
    load(client, manager_claim_headers, van.id, count_id, [(pump, 2)])
    stock_load = StockLoad.query.one()
    assert answer_load(client, app, aziz, stock_load.id, "correct").status_code == 200
    enqueued.clear()

    for value in ("correct", "not_correct"):
        r = answer_load(client, app, aziz, stock_load.id, value)
        assert (r.status_code, r.get_json()["error_code"]) == (409, "STOCK_ANSWER_STALE")
    # A driver the load was not sent to, and a load that does not exist, are not found.
    for driver, load_id in ((bobur, stock_load.id), (aziz, 987654)):
        r = answer_load(client, app, driver, load_id, "not_correct")
        assert (r.status_code, r.get_json()["error_code"]) == (404, "STOCK_LOAD_NOT_FOUND")
    db.session.expire_all()
    assert (StockLoad.query.one().answer, StockCase.query.count()) == ("correct", 0)
    assert enqueued == []


def test_an_answer_needs_correct_or_not_correct(
    client, app, db, van_stock_clock, aziz, pump, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0)])
    load(client, manager_claim_headers, van.id, count_id, [(pump, 2)])
    stock_load = StockLoad.query.one()

    assert answer_load(client, app, aziz, stock_load.id, "agree").status_code == 400
    assert StockLoad.query.one().answer is None


# --------------------------------------------------------------------------- #
# load_block, in the spec's order
# --------------------------------------------------------------------------- #


def test_another_movement_after_the_count_requires_a_new_count(
    client, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    van_stock_clock.advance(minutes=1)
    count_id = counted(client, manager_claim_headers, van, [(pump, 3)])
    van_stock_clock.advance(minutes=1)
    # A return between the count and the load moves the van's balance after the count.
    assert take_back(client, manager_claim_headers, van.id, [(pump, 1)]).status_code == 201

    assert load_form(client, manager_claim_headers, van.id, count_id)["block_code"] == "count_required"
    blocked(load(client, manager_claim_headers, van.id, count_id, [(pump, 1)]), "count_required")

    # No count, another van's count, and a count id that does not exist: the same refusal.
    other = make_van(db, "Labo", "01B456CD")
    other_count = counted(client, admin_claim_headers, other, [(pump, 0)])
    for stale in (None, other_count, 987654):
        assert load_form(client, manager_claim_headers, van.id, stale)["block_code"] == "count_required"
        blocked(load(client, manager_claim_headers, van.id, stale, [(pump, 1)]), "count_required")

    van_stock_clock.advance(minutes=1)
    fresh = counted(client, manager_claim_headers, van, [(pump, 2)])
    assert load_form(client, manager_claim_headers, van.id, fresh)["block_code"] is None
    assert load(client, manager_claim_headers, van.id, fresh, [(pump, 1)]).status_code == 201
    assert balance(client, manager_claim_headers, van, pump) == 3


def test_a_van_with_no_accountable_driver_cannot_be_loaded(
    client, db, van_stock_clock, aziz, pump, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0)])

    assert load_form(client, manager_claim_headers, van.id, count_id)["block_code"] == "no_driver"
    blocked(load(client, manager_claim_headers, van.id, count_id, [(pump, 1)]), "no_driver")

    # A van whose last driver left has none either.
    trip_on_van(db, aziz, van, status="closed")
    aziz.status = UserStatus.INACTIVE
    db.session.commit()
    blocked(load(client, manager_claim_headers, van.id, count_id, [(pump, 1)]), "no_driver")
    assert StockLoad.query.count() == 0


def test_an_inactive_van_cannot_be_loaded(client, db, van_stock_clock, aziz, pump, van, manager_claim_headers):
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0)])
    van.is_active = False
    db.session.commit()

    assert load_form(client, manager_claim_headers, van.id, count_id)["block_code"] == "vehicle_inactive"
    blocked(load(client, manager_claim_headers, van.id, count_id, [(pump, 1)]), "vehicle_inactive")


def test_a_pending_recount_blocks_loads(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    van_stock_clock.advance(minutes=1)
    disputed = counted(client, manager_claim_headers, van, [(pump, 2)])
    r = client.post(COUNT_ANSWER.format(disputed), json={"answer": "disagree"}, headers=driver_headers(app, aziz))
    assert r.status_code == 200, r.get_json()

    assert load_form(client, manager_claim_headers, van.id, disputed)["block_code"] == "recount_pending"
    blocked(load(client, manager_claim_headers, van.id, disputed, [(pump, 1)]), "recount_pending")

    van_stock_clock.advance(minutes=1)
    r = client.post(
        COUNTS,
        json={"vehicle_id": van.id, "recount_of_id": disputed, "lines": [{"product_id": pump.id, "counted": 3}]},
        headers=admin_claim_headers,
    )
    assert r.status_code == 201, r.get_json()
    recount_id = r.get_json()["data"]["id"]

    # The disagreed count never serves; its recount does.
    blocked(load(client, manager_claim_headers, van.id, disputed, [(pump, 1)]), "count_required")
    assert load_form(client, manager_claim_headers, van.id, recount_id)["block_code"] is None
    assert load(client, manager_claim_headers, van.id, recount_id, [(pump, 1)]).status_code == 201


def test_a_case_from_the_previous_drivers_period_still_blocks(
    client, db, van_stock_clock, aziz, bobur, pump, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van, status="closed")
    case = open_case(db, van, pump)
    case.driver_id = aziz.id
    db.session.commit()
    trip_on_van(db, bobur, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0)])

    assert load_form(client, manager_claim_headers, van.id, count_id)["block_code"] == "open_case"
    blocked(load(client, manager_claim_headers, van.id, count_id, [(pump, 1)]), "open_case")


@pytest.mark.parametrize("named_as", ["driver_id", "second_driver_id"])
def test_a_case_naming_the_accountable_driver_on_another_van_blocks_his_van(
    named_as, client, db, van_stock_clock, aziz, pump, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    elsewhere = open_case(db, make_van(db, "Labo", "01B456CD"), pump, kind=StockCaseKind.TRANSFER_SHORT)
    setattr(elsewhere, named_as, aziz.id)
    db.session.commit()
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0)])

    blocked(load(client, manager_claim_headers, van.id, count_id, [(pump, 1)]), "open_case")


def test_a_stop_under_way_blocks_a_load(client, db, van_stock_clock, aziz, pump, van, manager_claim_headers):
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 1)
    van_stock_clock.advance(minutes=1)
    count_id = counted(client, manager_claim_headers, van, [(pump, 1)])
    order_for(db, aziz, [(pump, 1)], delivery_date=date(2026, 11, 19), status=DeliveryStatus.IN_TRANSIT)

    assert load_form(client, manager_claim_headers, van.id, count_id)["block_code"] == "stop_under_way"
    blocked(load(client, manager_claim_headers, van.id, count_id, [(pump, 1)]), "stop_under_way")


@pytest.mark.parametrize("direction", ["from_this_van", "to_a_driver_on_it"])
def test_a_pending_transfer_blocks_a_load(
    direction, client, db, van_stock_clock, aziz, bobur, pump, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0)])
    if direction == "from_this_van":
        pending_transfer(db, van, aziz, bobur)
    else:
        pending_transfer(db, make_van(db, "Labo", "01B456CD"), bobur, aziz)

    assert load_form(client, manager_claim_headers, van.id, count_id)["block_code"] == "transfer_pending"
    blocked(load(client, manager_claim_headers, van.id, count_id, [(pump, 1)]), "transfer_pending")


def test_another_drivers_trip_on_the_van_after_the_count_is_handover_after_count(
    client, db, van_stock_clock, aziz, bobur, pump, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van, status="closed")
    count_id = counted(client, manager_claim_headers, van, [(pump, 0)])
    assert db.session.get(StockCount, count_id).answering_driver_id == aziz.id
    trip_on_van(db, bobur, van)  # SETUP (until Task 19): Bobur opens a trip on the van after the count

    assert load_form(client, manager_claim_headers, van.id, count_id)["block_code"] == "handover_after_count"
    blocked(load(client, manager_claim_headers, van.id, count_id, [(pump, 1)]), "handover_after_count")


def test_a_retired_accessory_still_held_is_on_the_form_and_loads(
    client, db, van_stock_clock, aziz, pump, handle, van, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    receipt(client, manager_claim_headers, handle.id, 2)
    handle.is_active = False
    db.session.commit()
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0), (handle, 0)])

    form = load_form(client, manager_claim_headers, van.id, count_id)

    assert [line["product_id"] for line in form["lines"]] == [handle.id, pump.id]
    assert load(client, manager_claim_headers, van.id, count_id, [(handle, 2)]).status_code == 201
    assert balance(client, manager_claim_headers, van, handle) == 2


@pytest.mark.parametrize("end", ["sending_van", "receiving_van"])
def test_a_transfer_case_blocks_both_vans(
    end, client, db, van_stock_clock, aziz, bobur, pump, van, manager_user, manager_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 5)
    other = make_van(db, "Labo", "01B456CD")
    trip_on_van(db, aziz, van)
    trip_on_van(db, bobur, other)
    # SETUP ONLY (until Task 22): an answered transfer from `van` to `other` whose case names neither driver.
    transfer = StockTransfer(
        from_vehicle_id=van.id,
        to_vehicle_id=other.id,
        sender_user_id=aziz.id,
        receiver_user_id=bobur.id,
        status=StockTransferStatus.DIFFERENT.value,
    )
    db.session.add(transfer)
    db.session.commit()
    case = open_case(db, other, pump, kind=StockCaseKind.TRANSFER_SHORT)
    case.vehicle_id, case.transfer_id = None, transfer.id
    db.session.commit()
    target = van if end == "sending_van" else other
    count_id = counted(client, manager_claim_headers, target, [(pump, 0)])

    assert load_form(client, manager_claim_headers, target.id, count_id)["block_code"] == "open_case"
    blocked(load(client, manager_claim_headers, target.id, count_id, [(pump, 1)]), "open_case")


def _manager_answers_for_the_van(db, ctx):
    trip_on_van(db, as_driver(db, ctx["manager_user"]), ctx["van"])
    return ctx["manager_claim_headers"]


def _admin_rides_along(db, ctx):
    ride_along(db, trip_on_van(db, ctx["aziz"], ctx["van"]), ctx["admin_user"])
    return ctx["admin_claim_headers"]


@pytest.mark.parametrize(
    "setup", [_manager_answers_for_the_van, _admin_rides_along], ids=["manager_is_the_driver", "admin_rides_along"]
)
def test_self_record_refuses_load_and_return(
    setup,
    client,
    db,
    van_stock_clock,
    enqueued,
    aziz,
    pump,
    van,
    manager_user,
    admin_user,
    manager_claim_headers,
    admin_claim_headers,
):
    receipt(client, admin_claim_headers, pump.id, 5)
    headers = setup(db, dict(locals()))
    put_on_van(db, van, pump, 2)
    enqueued.clear()

    assert load_form(client, headers, van.id, None)["block_code"] == "self_record"
    blocked(load(client, headers, van.id, None, [(pump, 1)]), "self_record")
    blocked(take_back(client, headers, van.id, [(pump, 1)]), "self_record")
    assert (StockLoad.query.count(), enqueued) == (0, [])
    assert balance(client, admin_claim_headers, van, pump) == 2


# --------------------------------------------------------------------------- #
# Today's need, on the Tashkent day
# --------------------------------------------------------------------------- #


def test_todays_need_uses_the_tashkent_day(client, db, van_stock_clock, aziz, pump, handle, van, manager_claim_headers):
    trip_on_van(db, aziz, van)
    count_id = counted(client, manager_claim_headers, van, [(pump, 0), (handle, 0)])
    # Two open pump orders assigned to Aziz, who is on the van; the 19th's also carries a handle.
    order_for(db, aziz, [(pump, 1), (handle, 1)], delivery_date=date(2026, 11, 19))
    order_for(db, aziz, [(pump, 1)], delivery_date=date(2026, 11, 20))

    van_stock_clock.set_local(2026, 11, 20, 0, 30)  # = 2026-11-19 19:30 UTC
    form = load_form(client, manager_claim_headers, van.id, count_id)
    assert need(form, pump) == 1  # the 20th's order only
    assert need(form, handle) == 0  # a UTC day would still count the 19th's handle

    van_stock_clock.set_local(2026, 11, 19, 23, 59)  # = 2026-11-19 18:59 UTC
    form = load_form(client, manager_claim_headers, van.id, count_id)
    assert need(form, pump) == 1  # the 19th's order only
    assert need(form, handle) == 1


def test_todays_need_counts_asap_orders_and_only_this_vans_open_stops(
    client, db, van_stock_clock, aziz, bobur, pump, van, manager_claim_headers
):
    trip_on_van(db, aziz, van)
    trip_on_van(db, bobur, make_van(db, "Labo", "01B456CD"))
    count_id = counted(client, manager_claim_headers, van, [(pump, 0)])
    order_for(db, aziz, [(pump, 2)], delivery_date=None)  # as soon as possible: due today
    order_for(db, aziz, [(pump, 1)], delivery_date=date(2026, 11, 19), status=DeliveryStatus.DELIVERED)
    order_for(db, aziz, [(pump, 1)], delivery_date=date(2026, 11, 19), status=DeliveryStatus.FAILED)
    order_for(db, bobur, [(pump, 4)], delivery_date=date(2026, 11, 19))  # another van's driver

    assert need(load_form(client, manager_claim_headers, van.id, count_id), pump) == 2


def test_the_clock_fixture_is_the_one_clock(van_stock_clock):
    assert timezone_utils.get_utc_now() == datetime(2026, 11, 19, 7, 0, tzinfo=UTC)
    van_stock_clock.set_local(2026, 11, 30, 2, 0)
    assert timezone_utils.get_utc_now() == datetime(2026, 11, 29, 21, 0, tzinfo=UTC)
    assert local_date(timezone_utils.get_utc_now()) == date(2026, 11, 30)
    van_stock_clock.set_utc(2026, 11, 30, 20, 30)
    assert local_date(timezone_utils.get_utc_now()) == date(2026, 12, 1)
    van_stock_clock.advance(hours=1)
    assert van_stock_clock.now() == datetime(2026, 11, 30, 21, 30, tzinfo=UTC)


# --------------------------------------------------------------------------- #
# Returns
# --------------------------------------------------------------------------- #


def test_a_return_needs_no_count_and_is_never_blocked_by_a_case(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_user, manager_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    open_case(db, van, pump)
    db.session.add(StockCount(vehicle_id=van.id, kind="office", counter_user_id=manager_user.id, recount_pending=True))
    db.session.commit()
    assert load_form(client, manager_claim_headers, van.id, None)["block_code"] == "open_case"
    enqueued.clear()

    r = take_back(client, manager_claim_headers, van.id, [(pump, 2)])

    assert r.status_code == 201, r.get_json()
    stock_load = StockLoad.query.one()
    assert r.get_json()["data"] == {
        "id": stock_load.id,
        "kind": "return",
        "vehicle": {"id": van.id, "name": "Damas", "plate_number": "01A123BC"},
        "count_id": None,
        "accountable_driver_name": "Aziz",
        "answer": None,
        "lines": [{"product_id": pump.id, "name": "Qo'l nasosi", "quantity": 2}],
    }
    moved = StockMovement.query.filter_by(load_id=stock_load.id).one()
    assert (moved.movement_type, moved.quantity, moved.from_place, moved.from_vehicle_id, moved.to_place) == (
        "return",
        2,
        "vehicle",
        van.id,
        "warehouse",
    )
    assert balance(client, manager_claim_headers, van, pump) == 1
    assert product_row(client, manager_claim_headers, pump)["warehouse"] == 2
    assert enqueued == [
        (
            PUSH,
            (
                A_TG,
                "load_recorded",
                {
                    "load_id": stock_load.id,
                    "kind": "return",
                    "actor_name": "Malika Menejer",
                    "vehicle_name": "Damas",
                    "plate_number": "01A123BC",
                    "lines": [{"product_name": "Qo'l nasosi", "quantity": 2}],
                },
            ),
            {},
        )
    ]

    # The driver answers a return like a load; on a van with nothing left, "Mashinada" lists nothing.
    take_back(client, manager_claim_headers, van.id, [(pump, 1)])
    last = StockLoad.query.order_by(StockLoad.id.desc()).first()
    assert answer_load(client, app, aziz, last.id, "correct").get_json()["data"]["on_board"] == []


def test_a_return_of_more_than_the_van_holds_is_refused(
    client, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 1)
    enqueued.clear()

    r = take_back(client, manager_claim_headers, van.id, [(pump, 2)])

    body = r.get_json()
    assert (r.status_code, body["error_code"], body["details"]) == (
        409,
        "STOCK_ACTION_BLOCKED",
        {"block_code": "balance_below_zero", "product_id": pump.id},
    )
    db.session.expire_all()
    assert (StockLoad.query.count(), enqueued) == (0, [])
    assert balance(client, manager_claim_headers, van, pump) == 1


# --------------------------------------------------------------------------- #
# The Load button on the page: `load_block_code`, `load_block`'s checks that need no count
# --------------------------------------------------------------------------- #


def test_the_page_publishes_why_a_van_cannot_be_loaded_before_anyone_counts(
    client, db, van_stock_clock, aziz, pump, van, manager_user, manager_claim_headers
):
    # Nobody answers for the van yet.
    assert van_row(client, manager_claim_headers, van)["load_block_code"] == "no_driver"

    trip_on_van(db, aziz, van)
    # A van that may be counted and loaded: no block before the count (the count itself is the next step).
    assert van_row(client, manager_claim_headers, van)["load_block_code"] is None
    assert load_form(client, manager_claim_headers, van.id, None)["block_code"] == "count_required"

    case = open_case(db, van, pump)
    assert van_row(client, manager_claim_headers, van)["load_block_code"] == "open_case"
    case.status = StockCaseStatus.DECIDED.value
    db.session.commit()

    db.session.add(StockCount(vehicle_id=van.id, kind="office", counter_user_id=manager_user.id, recount_pending=True))
    db.session.commit()
    assert van_row(client, manager_claim_headers, van)["load_block_code"] == "recount_pending"
    # The same answer the load form gives for that van before a count: one rule.
    assert load_form(client, manager_claim_headers, van.id, None)["block_code"] == "recount_pending"


@pytest.mark.parametrize(
    "setup", [_manager_answers_for_the_van, _admin_rides_along], ids=["manager_is_the_driver", "admin_rides_along"]
)
def test_the_load_block_on_the_page_is_the_viewers_own(
    setup,
    client,
    db,
    van_stock_clock,
    aziz,
    pump,
    van,
    manager_user,
    admin_user,
    manager_claim_headers,
    admin_claim_headers,
):
    """`self_record` depends on who asks: the person on the van sees it, another office person does not."""
    own = setup(db, dict(locals()))
    other = admin_claim_headers if own is manager_claim_headers else manager_claim_headers

    assert van_row(client, own, van)["load_block_code"] == "self_record"
    assert van_row(client, other, van)["load_block_code"] is None
