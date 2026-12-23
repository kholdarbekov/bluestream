"""Stock cases: a manager's or admin's decision, the charge to a driver, the driver's written explanation and the
Cases tab (spec 2026-11-18 §6.16).

Driven through the routes the apps call: `GET /admin/van-stock/cases` (the Cases tab and the decision dialog, which
read only the published `case_rules`), `POST /admin/van-stock/cases/<id>/decide` (the dialog's Save), the staff bot's
`POST /staff/stock/cases/<id>/explanation` (✍️) and `GET /staff/stock/mine`; the counts, loads and answers that open
the cases go through their own routes. Celery publishes are read from the `enqueued` recorder and Slack posts from the
`slack` recorder. The clock is the one clock (`timezone_utils.get_utc_now`), pinned by `van_stock_clock`.
"""

from decimal import Decimal

import pytest

from business_app.models.product import Product
from business_app.models.van_stock import (
    StockCase,
    StockCount,
    StockLoad,
    StockMovement,
    StockTransfer,
    StockTransferLine,
)
from business_app.serializers.sales_serializers import _iso
from business_app.services.inventory_service import InventoryService
from business_app.services.van_stock.ledger import StockLedger
from business_app.utils.timezone_utils import ensure_utc
from shared.enums import (
    STOCK_CASE_DECISIONS,
    OrderStatus,
    StockCaseDecision,
    StockCaseKind,
    StockMovementType,
    StockPlace,
    StockTransferStatus,
    UserStatus,
)
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `slack`, `van_stock_clock`, ...)
    A_TG,
    CASES,
    PUSH,
    answer_load,
    as_driver,
    aziz,
    bobur,
    case_json,
    decide,
    explain,
    load,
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
    slack,
    take_back,
    trip_on_van,
    van,
    van_row,
    van_stock_clock,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import order_with_lines, trip_customer

pytestmark = pytest.mark.integration

B_TG = 910000002
COUNT_ANSWER = "/api/v1/staff/stock/counts/{}/answer"
LOAD_RECORDED = "load_recorded"

# Spec §6.16's table: what a manager or admin may decide, per kind, in the table's order. `superseded` is the
# system's own closing of a count's cases and is never offered.
DECISIONS = {
    "van_short": ["found", "counting_error", "charge", "write_off"],
    "van_over": ["found", "load_not_recorded", "counting_error"],
    "load_disputed": ["recorded_right", "corrected"],
    "delivered_unrecorded": ["load_not_recorded", "not_company_stock"],
    "transfer_short": ["back_to_sender", "receiver_has_them", "write_off"],
    "transfer_over": ["corrected", "counting_error"],
    "warehouse_short": ["found", "counting_error", "write_off"],
    "warehouse_over": ["found", "counting_error"],
}


@pytest.fixture
def handle(db):
    return make_accessory(db, name="Ko'tarish dastagi", price=40000)


@pytest.fixture
def other(db):
    return make_van(db, "Labo", "01B456CD")


def counted(client, headers, place, lines) -> dict:
    """An office count of `place` (a van, or None = the warehouse) that the test expects to be saved; its row."""
    r = office_count(client, headers, place, lines)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]


def case_of(count_row, product) -> int:
    return next(case["id"] for case in count_row["cases"] if case["product_id"] == product.id)


def agree(client, app, driver, count_id):
    r = client.post(COUNT_ANSWER.format(count_id), json={"answer": "agree"}, headers=driver_headers(app, driver))
    assert r.status_code == 200, r.get_json()


def explained(client, app, driver, case_id, text="Yo'lda yo'qotib qo'ydim"):
    r = explain(client, app, driver, case_id, text)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def refused(response, code, status=409, error_code="STOCK_CASE_DECISION_BLOCKED"):
    body = response.get_json()
    assert (response.status_code, body["error_code"], body["details"]) == (status, error_code, {"block_code": code})


def rules(decisions, code=None):
    """`case_rules` with every one of `decisions` allowed, or every one blocked by `code`."""
    if code is None:
        return {"can_decide": True, "allowed_decisions": list(decisions), "blocked_decisions": []}
    return {
        "can_decide": False,
        "allowed_decisions": [],
        "blocked_decisions": [{"decision": d, "block_code": code} for d in decisions],
    }


def decided(case_id) -> StockCase:
    from business_app import db

    db.session.expire_all()
    return db.session.get(StockCase, case_id)


def moves(case_id, ids):
    """The movements a decision wrote for the case (the count's own `to_case` left out), as tuples, vans by name."""
    names = {v: k for k, v in ids.items()}
    rows = (
        StockMovement.query.filter(StockMovement.case_id == case_id, StockMovement.movement_type != "to_case")
        .order_by(StockMovement.id)
        .all()
    )
    return [
        (
            m.movement_type,
            m.quantity,
            m.from_place,
            names.get(m.from_vehicle_id),
            m.to_place,
            names.get(m.to_vehicle_id),
            m.reason,
        )
        for m in rows
    ]


def decided_push(
    case_id, kind, decision, *, reason=None, quantity=1, vehicles=("Damas",), amount=None, product="Qo'l nasosi"
):
    return {
        "case_id": case_id,
        "kind": kind,
        "decision": decision,
        "reason": reason,
        "product_name": product,
        "quantity": quantity,
        "vehicle_names": list(vehicles),
        "charge_amount": amount,
    }


def short_on_van(client, app, db, headers, driver, van, product, *, held=3, found=2, agree_now=True) -> int:
    """`driver` answers for `van` holding `held`; an office count (by `headers`) finds `found`; he agrees. The
    van_short case's id."""
    trip_on_van(db, driver, van)
    put_on_van(db, van, product, held)
    row = counted(client, headers, van, [(product, found)])
    if agree_now:
        agree(client, app, driver, row["id"])
    return case_of(row, product)


# --------------------------------------------------------------------------- #
# Each kind, its decisions
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("kind", list(STOCK_CASE_DECISIONS))
def test_each_kind_accepts_exactly_its_decisions(
    kind, client, db, van_stock_clock, enqueued, aziz, pump, van, admin_claim_headers
):
    receipt(client, admin_claim_headers, pump.id, 5)
    trip_on_van(db, aziz, van)  # someone to charge, and to answer a correction onto the van
    case = open_case(db, van, pump, kind=StockCaseKind(kind))
    case.driver_id = aziz.id
    if kind.startswith("warehouse"):
        case.vehicle_id, case.driver_id = None, None
    if kind.startswith("transfer"):  # a transfer case always names its transfer
        transfer = pending_transfer(db, van, aziz, aziz)
        transfer.status, case.transfer_id = StockTransferStatus.DIFFERENT.value, transfer.id
    db.session.commit()
    enqueued.clear()

    assert case_json(client, admin_claim_headers, case.id)["case_rules"] == rules(DECISIONS[kind])
    for decision in StockCaseDecision:
        if decision.value in DECISIONS[kind]:
            continue
        refused(decide(client, admin_claim_headers, case.id, decision.value), "decision_not_allowed")
    assert (decided(case.id).status, StockMovement.query.filter_by(case_id=case.id).count(), enqueued) == (
        "open",
        0,
        [],
    )


# --- The decisions that move units, kind by kind (charges, "Load was not recorded" onto a van and "Correct to N" on
# --- a disputed load have their own tests below). Cases from counts come from the real count route; the others are
# --- SETUP ONLY rows until their builders (Tasks 16 and 22) exist.


def _van_short(ctx):
    put_on_van(ctx["db"], ctx["van"], ctx["pump"], 3)
    return case_of(counted(ctx["client"], ctx["admin"], ctx["van"], [(ctx["pump"], 2)]), ctx["pump"])


def _van_over(ctx):
    return case_of(counted(ctx["client"], ctx["admin"], ctx["van"], [(ctx["pump"], 2)]), ctx["pump"])


def _warehouse_short(ctx):
    receipt(ctx["client"], ctx["admin"], ctx["pump"].id, 3)
    return case_of(counted(ctx["client"], ctx["admin"], None, [(ctx["pump"], 2)]), ctx["pump"])


def _warehouse_over(ctx):
    return case_of(counted(ctx["client"], ctx["admin"], None, [(ctx["pump"], 2)]), ctx["pump"])


def _load_disputed(ctx):
    client, db, admin = ctx["client"], ctx["db"], ctx["admin"]
    receipt(client, admin, ctx["pump"].id, 5)
    trip_on_van(db, ctx["aziz"], ctx["van"])
    count_id = counted(client, admin, ctx["van"], [(ctx["pump"], 0)])["id"]
    assert load(client, admin, ctx["van"].id, count_id, [(ctx["pump"], 2)]).status_code == 201
    r = answer_load(client, ctx["app"], ctx["aziz"], StockLoad.query.one().id, "not_correct")
    return r.get_json()["data"]["disputed_case_ids"][0]


def _delivered_unrecorded(ctx):
    """SETUP ONLY (until Task 16's override): the found onto the van and the delivery for an order, then its case."""
    db, pump, van = ctx["db"], ctx["pump"], ctx["van"]
    receipt(ctx["client"], ctx["admin"], pump.id, 5)
    order = order_with_lines(db, trip_customer(db), [(pump, 1)], status=OrderStatus.DELIVERED)
    InventoryService.lock_product_rows([pump.id])
    found = StockLedger.move(
        pump.id,
        1,
        StockMovementType.FOUND,
        from_place=StockPlace.OUTSIDE,
        to_place=StockPlace.VEHICLE,
        to_vehicle_id=van.id,
        actor_user_id=ctx["admin_user"].id,
        order_id=order.id,
        reason="delivered_unrecorded",
    )
    StockLedger.move(
        pump.id,
        1,
        StockMovementType.DELIVERY,
        from_place=StockPlace.VEHICLE,
        from_vehicle_id=van.id,
        to_place=StockPlace.ORDER,
        actor_user_id=ctx["admin_user"].id,
        order_id=order.id,
    )
    db.session.commit()
    ctx["found_id"] = found.id
    case = open_case(db, van, pump, kind=StockCaseKind.DELIVERED_UNRECORDED)
    case.order_id, case.opened_by_user_id = order.id, ctx["admin_user"].id
    db.session.commit()
    return case.id


def _transfer(ctx, kind, counted_units):
    """SETUP ONLY (until Task 22): 3 pumps sent from `van` to `other`, the receiver counted `counted_units`."""
    db = ctx["db"]
    put_on_van(db, ctx["van"], ctx["pump"], 3)
    transfer = StockTransfer(
        from_vehicle_id=ctx["van"].id,
        to_vehicle_id=ctx["other"].id,
        sender_user_id=ctx["aziz"].id,
        receiver_user_id=ctx["bobur"].id,
        status=StockTransferStatus.DIFFERENT.value,
    )
    db.session.add(transfer)
    db.session.flush()
    db.session.add(StockTransferLine(transfer_id=transfer.id, product_id=ctx["pump"].id, sent=3, counted=counted_units))
    db.session.commit()
    case = open_case(db, ctx["other"], ctx["pump"], kind=kind, quantity=abs(counted_units - 3))
    case.vehicle_id, case.transfer_id, case.unit_price = None, transfer.id, Decimal("60000.00")
    db.session.commit()
    return case.id


def _transfer_short(ctx):
    return _transfer(ctx, StockCaseKind.TRANSFER_SHORT, 2)


def _transfer_over(ctx):
    return _transfer(ctx, StockCaseKind.TRANSFER_OVER, 5)


FROM_CASE_TO_VAN = [("from_case", 1, "case", None, "vehicle", "van", None)]
FROM_CASE_TO_WAREHOUSE = [("from_case", 1, "case", None, "warehouse", None, None)]


@pytest.mark.parametrize(
    "setup, decision, body, expected",
    [
        (_van_short, "found", {}, FROM_CASE_TO_VAN),
        (_van_short, "counting_error", {}, FROM_CASE_TO_VAN),
        (_van_short, "write_off", {"reason": "lost"}, [("write_off", 1, "case", None, "written_off", None, "lost")]),
        (_van_over, "found", {}, [("found", 2, "outside", None, "vehicle", "van", None)]),
        (_van_over, "counting_error", {}, []),
        (_load_disputed, "recorded_right", {}, []),
        (_delivered_unrecorded, "load_not_recorded", {}, [("correction", 1, "warehouse", None, "outside", None, None)]),
        (_delivered_unrecorded, "not_company_stock", {}, []),
        (_transfer_short, "back_to_sender", {}, FROM_CASE_TO_VAN),
        (_transfer_short, "receiver_has_them", {}, [("from_case", 1, "case", None, "vehicle", "other", None)]),
        (
            _transfer_short,
            "write_off",
            {"reason": "theft_reported"},
            [("write_off", 1, "case", None, "written_off", None, "theft_reported")],
        ),
        (_transfer_over, "corrected", {"quantity": 5}, [("correction", 2, "vehicle", "van", "vehicle", "other", None)]),
        (_transfer_over, "counting_error", {}, []),
        (_warehouse_short, "found", {}, FROM_CASE_TO_WAREHOUSE),
        (_warehouse_short, "counting_error", {}, FROM_CASE_TO_WAREHOUSE),
        (_warehouse_over, "found", {}, [("found", 2, "outside", None, "warehouse", None, None)]),
        (_warehouse_over, "counting_error", {}, []),
    ],
    ids=lambda v: v.__name__.strip("_") if callable(v) else None,
)
def test_each_decision_moves_the_units_where_the_table_says(
    setup,
    decision,
    body,
    expected,
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    slack,
    aziz,
    bobur,
    pump,
    van,
    other,
    admin_user,
    manager_user,
    admin_claim_headers,
    manager_claim_headers,
):
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, **locals()}
    case_id = setup(ctx)
    van_stock_clock.advance(minutes=5)

    r = decide(client, manager_claim_headers, case_id, decision, note="Checked on the shelf", **body)

    assert r.status_code == 200, r.get_json()
    case = decided(case_id)
    assert (case.status, case.decision, case.notes, case.decided_by_user_id, case.flagged_self) == (
        "decided",
        decision,
        "Checked on the shelf",
        manager_user.id,
        False,
    )
    assert ensure_utc(case.decided_at) == van_stock_clock.value
    assert moves(case_id, {"van": van.id, "other": other.id}) == expected
    for movement in StockMovement.query.filter_by(case_id=case_id).filter(StockMovement.movement_type != "to_case"):
        assert (movement.actor_user_id, movement.notes, movement.flagged_self) == (
            manager_user.id,
            "Checked on the shelf",
            False,
        )
        if movement.movement_type == "write_off":
            assert movement.unit_price == Decimal("60000.00")
        if movement.movement_type == "correction" and setup is _delivered_unrecorded:
            assert movement.reverses_movement_id == ctx["found_id"]
    assert r.get_json()["data"]["id"] == case_id
    assert slack == []


@pytest.mark.parametrize(
    "setup, decision, body, effect",
    [
        (_van_over, "found", {}, {"warehouse": 0, "vans": 2}),
        (_van_over, "load_not_recorded", {}, {"warehouse": -2, "vans": 2}),
        (_van_over, "counting_error", {}, {"warehouse": 0, "vans": 0}),
        (_van_short, "found", {}, {"warehouse": 0, "vans": 1}),
        (_van_short, "write_off", {"reason": "lost"}, {"warehouse": 0, "vans": 0}),
        (_warehouse_over, "found", {}, {"warehouse": 2, "vans": 0}),
        (_warehouse_short, "counting_error", {}, {"warehouse": 1, "vans": 0}),
        (_delivered_unrecorded, "load_not_recorded", {}, {"warehouse": -1, "vans": 0}),
        (_transfer_short, "receiver_has_them", {}, {"warehouse": 0, "vans": 1}),
        (_load_disputed, "recorded_right", {}, {"warehouse": 0, "vans": 0}),
    ],
    ids=lambda v: v.__name__.strip("_") if callable(v) else None,
)
def test_the_effect_a_case_publishes_is_what_the_decision_does(
    setup,
    decision,
    body,
    effect,
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    slack,
    aziz,
    bobur,
    pump,
    van,
    other,
    admin_user,
    admin_claim_headers,
    manager_claim_headers,
):
    """The decision dialog words `decision_effects`, so the admin sees before saving whether "Found" adds units or
    "Load was not recorded" takes them from the warehouse. Read against the Stock tab's own numbers."""
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, **locals()}
    if setup is not _load_disputed:  # it opens the trip itself
        trip_on_van(db, aziz, van)  # someone to answer warehouse stock put onto the van
    if setup is _van_over:
        receipt(client, admin_claim_headers, pump.id, 5)
    case_id = setup(ctx)
    van_stock_clock.advance(hours=25)  # past the driver's day to answer the count
    before = product_row(client, manager_claim_headers, pump)

    assert case_json(client, manager_claim_headers, case_id)["decision_effects"][decision] == effect
    r = decide(client, manager_claim_headers, case_id, decision, **body)

    assert r.status_code == 200, r.get_json()
    after = product_row(client, manager_claim_headers, pump)
    assert {"warehouse": after["warehouse"] - before["warehouse"], "vans": after["on_vans"] - before["on_vans"]} == effect
    # A decided case has nothing left to choose.
    assert r.get_json()["data"]["decision_effects"] == {}


def test_correct_to_n_publishes_no_effect(
    client, app, db, van_stock_clock, enqueued, slack, aziz, pump, van, admin_claim_headers
):
    """What it moves depends on the N the manager has yet to type."""
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, **locals()}
    case_id = _load_disputed(ctx)

    assert set(case_json(client, admin_claim_headers, case_id)["decision_effects"]) == {"recorded_right"}


def test_a_decision_needs_a_note_and_the_fields_it_asks_for(
    client, db, van_stock_clock, pump, van, manager_claim_headers, admin_claim_headers
):
    put_on_van(db, van, pump, 3)
    case_id = case_of(counted(client, admin_claim_headers, van, [(pump, 2)]), pump)

    for body in ({"note": ""}, {"note": "   "}):
        assert decide(client, manager_claim_headers, case_id, "found", **body).status_code == 400
    r = client.post(f"{CASES}/{case_id}/decide", json={"decision": "found"}, headers=manager_claim_headers)
    assert r.status_code == 400
    # A write-off names its reason, never "charged" (a charge sets it).
    for reason in (None, "charged", "eaten"):
        payload = {} if reason is None else {"reason": reason}
        assert decide(client, manager_claim_headers, case_id, "write_off", **payload).status_code == 400
    assert decide(client, manager_claim_headers, 987654, "found").get_json()["error_code"] == "STOCK_CASE_NOT_FOUND"
    assert decided(case_id).status == "open"


def test_a_case_is_decided_once(
    client, db, van_stock_clock, enqueued, pump, van, manager_claim_headers, admin_claim_headers
):
    put_on_van(db, van, pump, 3)
    case_id = case_of(counted(client, admin_claim_headers, van, [(pump, 2)]), pump)
    assert decide(client, manager_claim_headers, case_id, "found").status_code == 200

    refused(decide(client, manager_claim_headers, case_id, "counting_error"), "not_open")
    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == rules(DECISIONS["van_short"], "not_open")
    assert StockMovement.query.filter_by(case_id=case_id, movement_type="from_case").count() == 1


def test_an_operator_cannot_see_or_decide_cases(client, db, pump, van, operator_claim_headers, admin_claim_headers):
    put_on_van(db, van, pump, 3)
    case_id = case_of(counted(client, admin_claim_headers, van, [(pump, 2)]), pump)

    assert client.get(CASES, headers=operator_claim_headers).status_code == 403
    assert decide(client, operator_claim_headers, case_id, "found").status_code == 403


# --------------------------------------------------------------------------- #
# The charge
# --------------------------------------------------------------------------- #


def test_a_charge_books_a_charged_write_off_and_the_invariant_holds(
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    slack,
    aziz,
    pump,
    van,
    manager_user,
    manager_claim_headers,
    admin_claim_headers,
):
    receipt(client, admin_claim_headers, pump.id, 2)
    case_id = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump)
    explained(client, app, aziz, case_id)
    van_stock_clock.advance(hours=2)
    enqueued.clear()

    r = decide(client, manager_claim_headers, case_id, "charge", note="He lost it on the route")

    assert r.status_code == 200, r.get_json()
    row = r.get_json()["data"]
    assert {key: row[key] for key in ("status", "decision", "decision_reason", "charge_amount", "decided_by_name")} == {
        "status": "decided",
        "decision": "charge",
        "decision_reason": "charged",
        "charge_amount": 60000.0,
        "decided_by_name": "Malika Menejer",
    }
    assert row["decided_at"] == _iso(van_stock_clock.value)
    case = decided(case_id)
    assert (case.charge_amount, case.decision_reason, case.witness_note) == (Decimal("60000.00"), "charged", None)
    written_off = StockMovement.query.filter_by(case_id=case_id, movement_type="write_off").one()
    assert (
        written_off.quantity,
        written_off.from_place,
        written_off.to_place,
        written_off.reason,
        written_off.unit_price,
        written_off.actor_user_id,
    ) == (1, "case", "written_off", "charged", Decimal("60000.00"), manager_user.id)
    # Received 3 (onto the van) + 2 (warehouse) = 5; 1 charged and written off; 4 still held, none in a case.
    assert {k: product_row(client, manager_claim_headers, pump)[k] for k in ("warehouse", "on_vans", "in_cases")} == {
        "warehouse": 2,
        "on_vans": 2,
        "in_cases": 0,
    }
    assert db.session.get(Product, pump.id).stock_quantity == 4
    # A record for the accountant, never a deduction: only the driver is told.
    assert enqueued == [
        (
            PUSH,
            (A_TG, "case_decided", decided_push(case_id, "van_short", "charge", reason="charged", amount=60000.0)),
            {},
        )
    ]
    assert slack == []


def test_a_charge_needs_an_explanation_or_a_witness(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    case_id = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump)
    enqueued.clear()

    for witness in ({}, {"witness_note": "   "}):
        r = decide(client, manager_claim_headers, case_id, "charge", **witness)
        assert (r.status_code, r.get_json()["error_code"]) == (422, "STOCK_CHARGE_EVIDENCE_REQUIRED")
    assert (decided(case_id).status, StockMovement.query.filter_by(movement_type="write_off").count()) == ("open", 0)
    assert enqueued == []

    r = decide(client, manager_claim_headers, case_id, "charge", witness_note="Bobur saw him refuse to write one")

    assert r.status_code == 200, r.get_json()
    assert decided(case_id).witness_note == "Bobur saw him refuse to write one"
    assert r.get_json()["data"]["witness_note"] == "Bobur saw him refuse to write one"


def test_the_charge_deadline_clamps_to_the_month_end(
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    aziz,
    bobur,
    pump,
    van,
    other,
    manager_claim_headers,
    admin_claim_headers,
):
    van_stock_clock.set_local(2026, 11, 30, 2, 0)  # = 2026-11-29 21:00 UTC
    c1 = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump)
    c2 = short_on_van(client, app, db, admin_claim_headers, bobur, other, pump)
    assert case_json(client, manager_claim_headers, c1)["charge_deadline"] == "2027-02-28"
    explained(client, app, aziz, c1)
    explained(client, app, bobur, c2)

    van_stock_clock.set_local(2027, 2, 28, 23, 0)
    assert decide(client, manager_claim_headers, c1, "charge").status_code == 200

    van_stock_clock.set_local(2027, 3, 1, 0, 30)  # = 2027-02-28 19:30 UTC: still the deadline's UTC date
    r = decide(client, manager_claim_headers, c2, "charge")
    assert (r.status_code, r.get_json()["details"]["block_code"]) == (409, "charge_deadline_passed")
    # Write off stays possible.
    assert case_json(client, manager_claim_headers, c2)["case_rules"] == {
        "can_decide": True,
        "allowed_decisions": ["found", "counting_error", "write_off"],
        "blocked_decisions": [{"decision": "charge", "block_code": "charge_deadline_passed"}],
    }
    assert decide(client, manager_claim_headers, c2, "write_off", reason="lost").status_code == 200

    van_stock_clock.set_local(2026, 12, 1, 2, 0)  # = 2026-11-30 21:00 UTC; a third short count -> c3
    c3 = case_of(counted(client, admin_claim_headers, van, [(pump, 1)]), pump)
    # Months added to the UTC date would give 2027-02-28.
    assert case_json(client, manager_claim_headers, c3)["charge_deadline"] == "2027-03-01"


# --------------------------------------------------------------------------- #
# Who may decide
# --------------------------------------------------------------------------- #


def _manager_counted_it(ctx):
    case_id = short_on_van(ctx["client"], ctx["app"], ctx["db"], ctx["manager"], ctx["aziz"], ctx["van"], ctx["pump"])
    return case_id, "van_short"


def _manager_recorded_it(ctx):
    client, db, pump, van = ctx["client"], ctx["db"], ctx["pump"], ctx["van"]
    receipt(client, ctx["admin"], pump.id, 5)
    trip_on_van(db, ctx["aziz"], van)
    count_id = counted(client, ctx["admin"], van, [(pump, 0)])["id"]
    assert load(client, ctx["manager"], van.id, count_id, [(pump, 2)]).status_code == 201
    r = answer_load(client, ctx["app"], ctx["aziz"], StockLoad.query.one().id, "not_correct")
    return r.get_json()["data"]["disputed_case_ids"][0], "load_disputed"


def _manager_is_named_in_it(ctx):
    db = ctx["db"]
    trip_on_van(db, as_driver(db, ctx["manager_user"]), ctx["van"])
    put_on_van(db, ctx["van"], ctx["pump"], 3)
    case_id = case_of(counted(ctx["client"], ctx["admin"], ctx["van"], [(ctx["pump"], 2)]), ctx["pump"])
    assert decided(case_id).driver_id == ctx["manager_user"].id
    ctx["van_stock_clock"].advance(hours=24)
    return case_id, "van_short"


def _manager_took_the_van_over(ctx):
    """The incoming driver of a handover count. SETUP ONLY (until Task 19 writes handover counts): the count row is
    turned into a handover count received by the manager."""
    db = ctx["db"]
    trip_on_van(db, ctx["aziz"], ctx["van"])
    put_on_van(db, ctx["van"], ctx["pump"], 3)
    row = counted(ctx["client"], ctx["admin"], ctx["van"], [(ctx["pump"], 2)])
    count = db.session.get(StockCount, row["id"])
    count.kind, count.incoming_driver_id = "handover", ctx["manager_user"].id
    db.session.commit()
    ctx["van_stock_clock"].advance(hours=24)
    return case_of(row, ctx["pump"]), "van_short"


@pytest.mark.parametrize(
    "setup", [_manager_counted_it, _manager_recorded_it, _manager_is_named_in_it, _manager_took_the_van_over]
)
def test_a_manager_cannot_decide_his_own_case(
    setup,
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    aziz,
    pump,
    van,
    manager_user,
    manager_claim_headers,
    admin_claim_headers,
):
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, "manager": manager_claim_headers}
    ctx.update(aziz=aziz, pump=pump, van=van, manager_user=manager_user, van_stock_clock=van_stock_clock)
    case_id, kind = setup(ctx)
    enqueued.clear()

    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == rules(DECISIONS[kind], "self_decision")
    r = decide(client, manager_claim_headers, case_id, DECISIONS[kind][0])

    body = r.get_json()
    assert (r.status_code, body["error_code"], body["details"]) == (
        403,
        "STOCK_CASE_SELF_DECISION",
        {"case_id": case_id},
    )
    assert (decided(case_id).status, enqueued) == ("open", [])
    # An admin may decide it.
    assert case_json(client, admin_claim_headers, case_id)["case_rules"]["can_decide"] is True


def test_an_admin_deciding_his_own_case_is_flagged(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, admin_user, admin_claim_headers
):
    case_id = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump)
    assert case_json(client, admin_claim_headers, case_id)["case_rules"] == rules(DECISIONS["van_short"])

    r = decide(client, admin_claim_headers, case_id, "found", note="It was under the seat")

    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"]["flagged_self"] is True
    case = decided(case_id)
    assert (case.flagged_self, case.decided_by_user_id) == (True, admin_user.id)
    back = StockMovement.query.filter_by(case_id=case_id, movement_type="from_case").one()
    assert back.flagged_self is True


def test_a_warehouse_write_off_decision_is_admin_only(
    client, db, van_stock_clock, enqueued, pump, admin_user, manager_claim_headers, admin_claim_headers
):
    receipt(client, admin_claim_headers, pump.id, 3)
    case_id = case_of(counted(client, admin_claim_headers, None, [(pump, 2)]), pump)

    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == {
        "can_decide": True,
        "allowed_decisions": ["found", "counting_error"],
        "blocked_decisions": [{"decision": "write_off", "block_code": "admin_only"}],
    }
    refused(decide(client, manager_claim_headers, case_id, "write_off", reason="damaged"), "admin_only")
    assert decided(case_id).status == "open"

    # The admin who counted it may: allowed, and flagged.
    r = decide(client, admin_claim_headers, case_id, "write_off", reason="damaged")
    assert r.status_code == 200, r.get_json()
    case = decided(case_id)
    assert (case.decision, case.decision_reason, case.flagged_self) == ("write_off", "damaged", True)
    assert product_row(client, admin_claim_headers, pump)["warehouse"] == 2


# --------------------------------------------------------------------------- #
# Decisions that move warehouse stock onto a van go to its driver like a load
# --------------------------------------------------------------------------- #


def test_load_not_recorded_pushes_a_correction_and_not_correct_reopens(
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    aziz,
    pump,
    van,
    manager_user,
    manager_claim_headers,
    admin_claim_headers,
):
    receipt(client, admin_claim_headers, pump.id, 1)
    trip_on_van(db, aziz, van)
    row = counted(client, admin_claim_headers, van, [(pump, 2)])
    agree(client, app, aziz, row["id"])
    case_id = case_of(row, pump)

    # The warehouse holds 1 of the 2: refused, on the dialog and on the save.
    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == {
        "can_decide": True,
        "allowed_decisions": ["found", "counting_error"],
        "blocked_decisions": [{"decision": "load_not_recorded", "block_code": "warehouse_short"}],
    }
    refused(decide(client, manager_claim_headers, case_id, "load_not_recorded"), "warehouse_short")
    receipt(client, admin_claim_headers, pump.id, 4)
    van_stock_clock.advance(minutes=5)
    enqueued.clear()

    r = decide(client, manager_claim_headers, case_id, "load_not_recorded", note="Loaded on Monday, not entered")

    assert r.status_code == 200, r.get_json()
    correction = StockLoad.query.one()
    assert (
        correction.kind,
        correction.vehicle_id,
        correction.case_id,
        correction.count_id,
        correction.actor_user_id,
        correction.accountable_driver_id,
        correction.flagged,
        correction.answer,
    ) == ("correction", van.id, case_id, None, manager_user.id, aziz.id, True, None)
    moved = StockMovement.query.filter_by(case_id=case_id).one()
    assert (moved.movement_type, moved.quantity, moved.from_place, moved.to_place, moved.to_vehicle_id) == (
        "correction",
        2,
        "warehouse",
        "vehicle",
        van.id,
    )
    assert moved.load_id == correction.id
    assert van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 2, "free": 2}]
    assert product_row(client, manager_claim_headers, pump)["warehouse"] == 3
    assert enqueued == [
        (PUSH, (A_TG, "case_decided", decided_push(case_id, "van_over", "load_not_recorded", quantity=2)), {}),
        (
            PUSH,
            (
                A_TG,
                LOAD_RECORDED,
                {
                    "load_id": correction.id,
                    "kind": "correction",
                    "actor_name": "Malika Menejer",
                    "vehicle_name": "Damas",
                    "plate_number": "01A123BC",
                    "lines": [{"product_name": "Qo'l nasosi", "quantity": 2}],
                },
            ),
            {},
        ),
    ]

    # ❌ on the correction opens a load_disputed case for it, like any load.
    r = answer_load(client, app, aziz, correction.id, "not_correct")
    assert r.status_code == 200, r.get_json()
    disputed = db.session.get(StockCase, r.get_json()["data"]["disputed_case_ids"][0])
    assert (disputed.kind, disputed.load_id, disputed.quantity, disputed.opened_by_user_id) == (
        "load_disputed",
        correction.id,
        2,
        manager_user.id,
    )


@pytest.mark.parametrize(
    "right, expected, pushed",
    [
        (3, ("correction", 1, "warehouse", None, "vehicle", "van", None), True),
        (1, ("correction", 1, "vehicle", "van", "warehouse", None, None), False),
        (0, ("correction", 2, "vehicle", "van", "warehouse", None, None), False),
    ],
)
def test_correct_to_n_on_a_disputed_load_moves_the_difference(
    right,
    expected,
    pushed,
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    aziz,
    pump,
    van,
    manager_claim_headers,
    admin_claim_headers,
):
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, "pump": pump, "van": van, "aziz": aziz}
    case_id = _load_disputed(ctx)
    load_id = StockLoad.query.one().id
    enqueued.clear()

    # The recorded number is no correction.
    assert decide(client, manager_claim_headers, case_id, "corrected", quantity=2).status_code == 400
    assert decide(client, manager_claim_headers, case_id, "corrected").status_code == 400
    r = decide(client, manager_claim_headers, case_id, "corrected", quantity=right)

    assert r.status_code == 200, r.get_json()
    assert moves(case_id, {"van": van.id}) == [expected]
    loads = StockLoad.query.filter(StockLoad.id != load_id).all()
    events = [event for (_, (_, event, _), _) in enqueued]
    if pushed:
        assert [(load.kind, load.case_id, load.flagged) for load in loads] == [("correction", case_id, True)]
        assert events == ["case_decided", LOAD_RECORDED]
    else:
        assert loads == []
        assert events == ["case_decided"]
    assert enqueued[0][1][2] == decided_push(case_id, "load_disputed", "corrected", quantity=2)


def test_correct_to_n_toward_the_van_is_refused_when_the_warehouse_is_short(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, "pump": pump, "van": van, "aziz": aziz}
    case_id = _load_disputed(ctx)  # 5 received, 2 loaded: 3 left in the warehouse

    refused(decide(client, manager_claim_headers, case_id, "corrected", quantity=6), "warehouse_short")
    assert decide(client, manager_claim_headers, case_id, "corrected", quantity=5).status_code == 200


def test_correct_to_n_on_a_transfer_needs_the_sending_vans_free_units(
    client,
    app,
    db,
    van_stock_clock,
    aziz,
    bobur,
    pump,
    van,
    other,
    admin_user,
    manager_claim_headers,
    admin_claim_headers,
):
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, "pump": pump, "van": van}
    ctx.update(other=other, aziz=aziz, bobur=bobur, admin_user=admin_user)
    case_id = _transfer_over(ctx)  # sent 3, the receiver counted 5: the case holds the 2 over
    InventoryService.lock_product_rows([pump.id])
    StockLedger.move(
        pump.id,
        2,
        StockMovementType.RETURN,
        from_place=StockPlace.VEHICLE,
        from_vehicle_id=van.id,
        to_place=StockPlace.WAREHOUSE,
        actor_user_id=None,
    )
    db.session.commit()  # the sending van keeps 1

    # N is the number really sent: above what was recorded, at most what the receiver counted.
    for wrong in (3, 6):
        assert decide(client, manager_claim_headers, case_id, "corrected", quantity=wrong).status_code == 400
    refused(decide(client, manager_claim_headers, case_id, "corrected", quantity=5), "sending_van_short")
    assert decide(client, manager_claim_headers, case_id, "corrected", quantity=4).status_code == 200
    assert moves(case_id, {"van": van.id, "other": other.id}) == [
        ("correction", 1, "vehicle", "van", "vehicle", "other", None)
    ]


# --------------------------------------------------------------------------- #
# A count's cases wait for the driver; loads wait for the cases
# --------------------------------------------------------------------------- #


def test_a_count_case_waits_for_the_answer_or_24_hours(
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    aziz,
    bobur,
    pump,
    van,
    other,
    manager_claim_headers,
    admin_claim_headers,
):
    van_stock_clock.set_local(2026, 11, 19, 10, 0)
    case_id = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump, agree_now=False)
    waiting = rules(DECISIONS["van_short"], "waiting_for_answer")

    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == waiting
    refused(decide(client, manager_claim_headers, case_id, "found"), "waiting_for_answer")
    van_stock_clock.set_local(2026, 11, 20, 9, 59)
    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == waiting
    van_stock_clock.set_local(2026, 11, 20, 10, 1)
    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == rules(DECISIONS["van_short"])

    # An "agree" answer makes a count's cases decidable at once.
    second = short_on_van(client, app, db, admin_claim_headers, bobur, other, pump, agree_now=False)
    assert case_json(client, manager_claim_headers, second)["case_rules"] == waiting
    agree(client, app, bobur, decided(second).count_id)
    assert case_json(client, manager_claim_headers, second)["case_rules"] == rules(DECISIONS["van_short"])


def test_the_first_decision_on_a_counts_case_makes_a_later_disagree_stale(
    client, app, db, van_stock_clock, enqueued, aziz, pump, handle, van, manager_claim_headers, admin_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    put_on_van(db, van, handle, 3)
    row = counted(client, admin_claim_headers, van, [(pump, 2), (handle, 2)])
    van_stock_clock.advance(hours=24)
    assert decide(client, manager_claim_headers, case_of(row, pump), "counting_error").status_code == 200

    r = client.post(COUNT_ANSWER.format(row["id"]), json={"answer": "disagree"}, headers=driver_headers(app, aziz))

    assert (r.status_code, r.get_json()["error_code"]) == (409, "STOCK_ANSWER_STALE")
    assert decided(case_of(row, handle)).status == "open"


def test_a_disputed_load_decided_releases_loads(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, "pump": pump, "van": van, "aziz": aziz}
    case_id = _load_disputed(ctx)
    van_stock_clock.advance(minutes=10)
    next_count = counted(client, admin_claim_headers, van, [(pump, 2)])["id"]
    refused(
        load(client, admin_claim_headers, van.id, next_count, [(pump, 1)]),
        "open_case",
        error_code="STOCK_ACTION_BLOCKED",
    )
    enqueued.clear()

    assert decide(client, manager_claim_headers, case_id, "recorded_right").status_code == 200

    assert enqueued == [
        (PUSH, (A_TG, "case_decided", decided_push(case_id, "load_disputed", "recorded_right", quantity=2)), {})
    ]
    assert load(client, admin_claim_headers, van.id, next_count, [(pump, 1)]).status_code == 201


def test_a_short_count_decided_lets_the_load_follow_with_the_same_count_id(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    receipt(client, admin_claim_headers, pump.id, 5)
    case_id = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump)
    count_id = decided(case_id).count_id
    refused(
        load(client, admin_claim_headers, van.id, count_id, [(pump, 1)]), "open_case", error_code="STOCK_ACTION_BLOCKED"
    )
    van_stock_clock.advance(minutes=5)

    assert decide(client, manager_claim_headers, case_id, "found").status_code == 200  # a movement onto the van

    van_stock_clock.advance(minutes=5)
    assert load(client, admin_claim_headers, van.id, count_id, [(pump, 1)]).status_code == 201


def test_a_decision_on_another_counts_case_after_this_count_requires_a_new_count(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    receipt(client, admin_claim_headers, pump.id, 5)
    case_id = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump)
    van_stock_clock.advance(minutes=5)
    later = counted(client, admin_claim_headers, van, [(pump, 2)])["id"]
    van_stock_clock.advance(minutes=5)

    assert decide(client, manager_claim_headers, case_id, "found").status_code == 200

    refused(
        load(client, admin_claim_headers, van.id, later, [(pump, 1)]),
        "count_required",
        error_code="STOCK_ACTION_BLOCKED",
    )


# --------------------------------------------------------------------------- #
# The driver's written explanation
# --------------------------------------------------------------------------- #


def test_the_named_driver_explains_once_and_his_screen_stops_asking(
    client, app, db, van_stock_clock, enqueued, aziz, bobur, pump, van, manager_claim_headers, admin_claim_headers
):
    case_id = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump)
    brief = {
        "case_id": case_id,
        "kind": "van_short",
        "vehicle_names": ["Damas"],
        "product_name": "Qo'l nasosi",
        "quantity": 1,
        "discovered_at": _iso(van_stock_clock.value),
    }
    assert mine(client, app, aziz)["cases_needing_explanation"] == [brief]
    assert mine(client, app, bobur)["cases_needing_explanation"] == []
    van_stock_clock.advance(minutes=30)
    enqueued.clear()

    assert explained(client, app, aziz, case_id, "  Yo'lda yo'qotib qo'ydim  ") == {
        "case_id": case_id,
        "case_ids": [case_id],
        "explained_at": _iso(van_stock_clock.value),
    }

    row = case_json(client, manager_claim_headers, case_id)
    assert (row["explanation"], row["explained_at"]) == ("Yo'lda yo'qotib qo'ydim", _iso(van_stock_clock.value))
    assert mine(client, app, aziz)["cases_needing_explanation"] == []
    # Once given, it is the record a charge may rest on: a second one is refused and changes nothing.
    r = explain(client, app, aziz, case_id, "Boshqa gap")
    assert (r.status_code, r.get_json()["error_code"]) == (409, "STOCK_ANSWER_STALE")
    assert decided(case_id).explanation == "Yo'lda yo'qotib qo'ydim"
    # A driver the case does not name, and a case that does not exist, are not found; a blank text is refused.
    for driver, target in ((bobur, case_id), (aziz, 987654)):
        r = explain(client, app, driver, target, "Bilmayman")
        assert (r.status_code, r.get_json()["error_code"]) == (404, "STOCK_CASE_NOT_FOUND")
    assert explain(client, app, aziz, case_id, "   ").status_code == 400
    assert enqueued == []


def disputed_load(client, app, db, headers, driver, van, lines) -> list:
    """The office (`headers`) counts the empty van and loads `lines` `[(product, n)]`; `driver` answers ❌: the load's
    `load_disputed` case ids, one per product, in the page's order."""
    for product, n in lines:
        receipt(client, headers, product.id, n + 2)
    trip_on_van(db, driver, van)
    count_id = counted(client, headers, van, [(product, 0) for product, _n in lines])["id"]
    assert load(client, headers, van.id, count_id, lines).status_code == 201
    r = answer_load(client, app, driver, StockLoad.query.one().id, "not_correct")
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]["disputed_case_ids"]


def test_one_explanation_of_a_disputed_load_reaches_every_case_of_it(
    client, app, db, van_stock_clock, enqueued, aziz, pump, handle, van, manager_claim_headers, admin_claim_headers
):
    c1, c2 = disputed_load(client, app, db, admin_claim_headers, aziz, van, [(pump, 2), (handle, 3)])
    # The 🚚 screen asks once for the load: one brief, every product a line, ✍️ on its first case.
    assert mine(client, app, aziz)["cases_needing_explanation"] == [
        {
            "case_id": c1,
            "kind": "load_disputed",
            "vehicle_names": ["Damas"],
            "product_name": "Ko'tarish dastagi",
            "quantity": 3,
            "discovered_at": _iso(van_stock_clock.value),
            "lines": [
                {"case_id": c1, "product_name": "Ko'tarish dastagi", "quantity": 3},
                {"case_id": c2, "product_name": "Qo'l nasosi", "quantity": 2},
            ],
        }
    ]
    van_stock_clock.advance(minutes=30)
    enqueued.clear()

    assert explained(client, app, aziz, c1, "Yuklamada ikkalasi ham kam edi") == {
        "case_id": c1,
        "case_ids": [c1, c2],
        "explained_at": _iso(van_stock_clock.value),
    }

    # Both cases carry the one explanation and its one time: what each decision dialog reads.
    for case_id in (c1, c2):
        row = case_json(client, manager_claim_headers, case_id)
        assert (row["explanation"], row["explained_at"]) == (
            "Yuklamada ikkalasi ham kam edi",
            _iso(van_stock_clock.value),
        )
    # The other case's ✍️ (a prompt sent before the deploy) is already answered.
    r = explain(client, app, aziz, c2, "Boshqa gap")
    assert (r.status_code, r.get_json()["error_code"]) == (409, "STOCK_ANSWER_STALE")
    assert decided(c2).explanation == "Yuklamada ikkalasi ham kam edi"
    assert mine(client, app, aziz)["cases_needing_explanation"] == []
    # Decisions stay per product.
    assert decide(client, manager_claim_headers, c2, "recorded_right").status_code == 200
    assert (decided(c1).status, decided(c2).status) == ("open", "decided")
    assert enqueued == [
        (PUSH, (A_TG, "case_decided", decided_push(c2, "load_disputed", "recorded_right", quantity=2)), {})
    ]


def test_an_explanation_after_one_case_was_decided_fills_only_the_open_siblings(
    client, app, db, van_stock_clock, enqueued, aziz, pump, handle, van, manager_claim_headers, admin_claim_headers
):
    filter_ = make_accessory(db, name="Filtr", price=30000)
    c1, c2, c3 = disputed_load(client, app, db, admin_claim_headers, aziz, van, [(pump, 2), (handle, 3), (filter_, 1)])
    van_stock_clock.advance(minutes=10)
    assert decide(client, manager_claim_headers, c1, "recorded_right").status_code == 200
    before = decided(c1)
    decided_at, decided_by = before.decided_at, before.decided_by_user_id
    # The screen's one brief now names the first open case and lists only the open ones.
    assert mine(client, app, aziz)["cases_needing_explanation"] == [
        {
            "case_id": c2,
            "kind": "load_disputed",
            "vehicle_names": ["Damas"],
            "product_name": "Ko'tarish dastagi",
            "quantity": 3,
            "discovered_at": _iso(decided(c2).discovered_at),
            "lines": [
                {"case_id": c2, "product_name": "Ko'tarish dastagi", "quantity": 3},
                {"case_id": c3, "product_name": "Qo'l nasosi", "quantity": 2},
            ],
        }
    ]
    van_stock_clock.advance(minutes=10)

    # The push's ✍️ named the first case, decided meanwhile: the prompt was for the load, so its open cases take it.
    assert explained(client, app, aziz, c1, "Filtr bor edi, qolgani kam") == {
        "case_id": c1,
        "case_ids": [c2, c3],
        "explained_at": _iso(van_stock_clock.value),
    }

    first, second, third = decided(c1), decided(c2), decided(c3)
    assert (first.explanation, first.explained_at, first.status, first.decision) == (
        None,
        None,
        "decided",
        "recorded_right",
    )
    assert (ensure_utc(first.decided_at), first.decided_by_user_id) == (ensure_utc(decided_at), decided_by)
    assert [(c.explanation, ensure_utc(c.explained_at)) for c in (second, third)] == [
        ("Filtr bor edi, qolgani kam", van_stock_clock.value)
    ] * 2
    # Nothing open is left to explain: a second one is stale.
    r = explain(client, app, aziz, c1, "Yana")
    assert (r.status_code, r.get_json()["error_code"]) == (409, "STOCK_ANSWER_STALE")


def test_a_decided_case_takes_no_explanation(
    client, app, db, van_stock_clock, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    case_id = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump)
    assert decide(client, manager_claim_headers, case_id, "found").status_code == 200

    r = explain(client, app, aziz, case_id, "Topildi")

    assert (r.status_code, r.get_json()["error_code"]) == (409, "STOCK_ANSWER_STALE")
    assert decided(case_id).explanation is None


def test_both_drivers_of_a_transfer_case_explain_each_his_own(
    client,
    app,
    db,
    van_stock_clock,
    aziz,
    bobur,
    pump,
    van,
    other,
    admin_user,
    manager_claim_headers,
    admin_claim_headers,
):
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, "pump": pump, "van": van}
    ctx.update(other=other, aziz=aziz, bobur=bobur, admin_user=admin_user)
    case_id = _transfer_short(ctx)
    case = decided(case_id)
    case.driver_id, case.second_driver_id = aziz.id, bobur.id  # SETUP ONLY: Task 22 names both
    db.session.commit()

    explained(client, app, bobur, case_id, "3 ta emas, 2 ta oldim")
    assert mine(client, app, bobur)["cases_needing_explanation"] == []
    assert [c["case_id"] for c in mine(client, app, aziz)["cases_needing_explanation"]] == [case_id]
    explained(client, app, aziz, case_id, "3 ta berdim")

    row = case_json(client, manager_claim_headers, case_id)
    assert (row["explanation"], row["second_explanation"]) == ("3 ta berdim", "3 ta emas, 2 ta oldim")
    assert (row["driver_name"], row["second_driver_name"]) == ("Aziz", "Bobur")


# --------------------------------------------------------------------------- #
# The Cases tab
# --------------------------------------------------------------------------- #


def test_the_case_row_carries_what_the_decision_dialog_shows(
    client, app, db, van_stock_clock, aziz, pump, van, admin_user, manager_claim_headers, admin_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    row = counted(client, admin_claim_headers, van, [(pump, 2)])  # 12:00 on 19 Nov 2026 in Tashkent
    case_id = case_of(row, pump)

    assert case_json(client, manager_claim_headers, case_id) == {
        "id": case_id,
        "kind": "van_short",
        "status": "open",
        "product_id": pump.id,
        "product_name": "Qo'l nasosi",
        "vehicle": {"id": van.id, "name": "Damas", "plate_number": "01A123BC"},
        # The vans the case concerns (`case_vans`): one van, so no second one.
        "from_vehicle": {"id": van.id, "name": "Damas", "plate_number": "01A123BC"},
        "to_vehicle": None,
        "driver_id": aziz.id,
        "driver_name": "Aziz",
        "second_driver_id": None,
        "second_driver_name": None,
        "opened_by_name": "Admin User",
        "count_id": row["id"],
        "load_id": None,
        "transfer_id": None,
        "order_id": None,
        "quantity": 1,
        "discovered_at": _iso(van_stock_clock.value),
        "unit_price": 60000.0,
        "value": 60000.0,
        "charge_deadline": "2027-02-19",
        "days_to_deadline": 92,
        "lawyer_note": False,
        "explanation": None,
        "explained_at": None,
        "second_explanation": None,
        "second_explained_at": None,
        "witness_note": None,
        "decision": None,
        "decision_reason": None,
        "charge_amount": None,
        "decided_by_name": None,
        "decided_at": None,
        "flagged_self": False,
        "notes": None,
        "case_rules": rules(DECISIONS["van_short"], "waiting_for_answer"),
        "decision_effects": {
            "found": {"warehouse": 0, "vans": 1},
            "counting_error": {"warehouse": 0, "vans": 1},
            "charge": {"warehouse": 0, "vans": 0},
            "write_off": {"warehouse": 0, "vans": 0},
        },
    }
    # From the second month after discovery the charge screen adds the lawyer line.
    van_stock_clock.set_local(2026, 12, 18, 23, 59)
    assert case_json(client, manager_claim_headers, case_id)["lawyer_note"] is False
    van_stock_clock.set_local(2026, 12, 19, 0, 1)
    row = case_json(client, manager_claim_headers, case_id)
    assert (row["lawyer_note"], row["days_to_deadline"]) == (True, 62)


def _cases(client, headers, **query):
    r = client.get(CASES, query_string=query, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def test_the_charged_list_totals_by_decision_month(
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    aziz,
    bobur,
    pump,
    handle,
    van,
    other,
    manager_claim_headers,
    admin_claim_headers,
):
    van_stock_clock.set_local(2026, 11, 20, 10, 0)
    trip_on_van(db, aziz, van)
    trip_on_van(db, bobur, other)
    put_on_van(db, van, pump, 3)
    put_on_van(db, van, handle, 2)
    put_on_van(db, other, pump, 4)
    first = counted(client, admin_claim_headers, van, [(pump, 2), (handle, 1)])
    second = counted(client, admin_claim_headers, other, [(pump, 2), (handle, 0)])
    agree(client, app, aziz, first["id"])
    agree(client, app, bobur, second["id"])
    c1, c1_handle, c2 = case_of(first, pump), case_of(first, handle), case_of(second, pump)
    explained(client, app, aziz, c1)
    explained(client, app, bobur, c2)

    van_stock_clock.set_local(2026, 11, 30, 23, 0)
    assert decide(client, manager_claim_headers, c1, "charge").status_code == 200
    assert decide(client, manager_claim_headers, c1_handle, "write_off", reason="lost").status_code == 200
    van_stock_clock.set_local(2026, 12, 1, 0, 30)  # = 2026-11-30 19:30 UTC: December in Tashkent
    assert decide(client, manager_claim_headers, c2, "charge").status_code == 200

    november = _cases(client, manager_claim_headers, decision="charge", month="2026-11")
    assert ([row["id"] for row in november["items"]], november["charged_total"], november["total"]) == (
        [c1],
        60000.0,
        1,
    )
    december = _cases(client, manager_claim_headers, decision="charge", month="2026-12")
    assert ([row["id"] for row in december["items"]], december["charged_total"]) == ([c2], 120000.0)
    every = _cases(client, manager_claim_headers, decision="charge")
    assert ({row["id"] for row in every["items"]}, every["charged_total"]) == ({c1, c2}, 180000.0)
    bobur_only = _cases(client, manager_claim_headers, decision="charge", driver_id=bobur.id)
    assert ([row["id"] for row in bobur_only["items"]], bobur_only["charged_total"]) == ([c2], 120000.0)
    decided_in_november = _cases(client, manager_claim_headers, month="2026-11")
    assert ({row["id"] for row in decided_in_november["items"]}, decided_in_november["charged_total"]) == (
        {c1, c1_handle},
        None,
    )
    by_van = _cases(client, manager_claim_headers, vehicle_id=other.id)
    assert [row["id"] for row in by_van["items"]] == [c2]
    assert _cases(client, manager_claim_headers, status="open", kind="van_short")["items"] == []
    assert client.get(CASES, query_string={"month": "2026-13"}, headers=manager_claim_headers).status_code == 400


# --------------------------------------------------------------------------- #
# Fix round 1: nobody to charge or to answer, the van side of Correct to N, the order of the checks
# --------------------------------------------------------------------------- #


def test_a_case_naming_no_driver_cannot_be_charged(
    client, db, van_stock_clock, enqueued, pump, van, manager_claim_headers, admin_claim_headers
):
    put_on_van(db, van, pump, 3)  # nobody answers for the van
    case_id = case_of(counted(client, admin_claim_headers, van, [(pump, 2)]), pump)
    assert decided(case_id).driver_id is None

    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == {
        "can_decide": True,
        "allowed_decisions": ["found", "counting_error", "write_off"],
        "blocked_decisions": [{"decision": "charge", "block_code": "no_driver"}],
    }
    refused(decide(client, manager_claim_headers, case_id, "charge", witness_note="Bobur saw it"), "no_driver")
    case = decided(case_id)
    assert (case.status, case.witness_note, case.charge_amount) == ("open", None, None)


def test_a_correction_onto_a_van_nobody_answers_for_is_blocked(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, other, manager_claim_headers, admin_claim_headers
):
    receipt(client, admin_claim_headers, pump.id, 5)
    over = case_of(counted(client, admin_claim_headers, van, [(pump, 2)]), pump)  # a van nobody answers for

    assert case_json(client, manager_claim_headers, over)["case_rules"]["blocked_decisions"] == [
        {"decision": "load_not_recorded", "block_code": "no_driver"}
    ]
    refused(decide(client, manager_claim_headers, over, "load_not_recorded"), "no_driver")
    assert (StockLoad.query.count(), decided(over).status) == (0, "open")

    # A disputed load whose driver has since left: Correct to N toward the van has nobody to answer it; back to the
    # warehouse needs no answer.
    van_stock_clock.advance(minutes=5)
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, "pump": pump, "van": other}
    disputed = _load_disputed({**ctx, "aziz": aziz})  # on the other van: the first case still holds this one's loads
    aziz.status = UserStatus.INACTIVE
    db.session.commit()
    refused(decide(client, manager_claim_headers, disputed, "corrected", quantity=3), "no_driver")
    assert decide(client, manager_claim_headers, disputed, "corrected", quantity=1).status_code == 200


def test_correct_to_n_down_is_refused_when_the_van_holds_too_few(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, "pump": pump, "van": van, "aziz": aziz}
    case_id = _load_disputed(ctx)  # 2 loaded; the driver says not correct
    van_stock_clock.advance(minutes=5)
    assert take_back(client, admin_claim_headers, van.id, [(pump, 2)]).status_code == 201  # the van holds 0

    for right in (0, 1):  # 2 or 1 to take back off a van holding none: the case's refusal, not the ledger's
        refused(decide(client, manager_claim_headers, case_id, "corrected", quantity=right), "sending_van_short")
    assert StockMovement.query.filter_by(case_id=case_id).count() == 0
    assert decide(client, manager_claim_headers, case_id, "corrected", quantity=3).status_code == 200


def test_a_stray_quantity_or_witness_note_is_ignored_by_other_decisions(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, "pump": pump, "van": van, "aziz": aziz}
    disputed = _load_disputed(ctx)
    van_stock_clock.advance(minutes=5)
    short = case_of(counted(client, admin_claim_headers, van, [(pump, 1)]), pump)  # the van holds 2: 1 short
    agree(client, app, aziz, decided(short).count_id)

    # The recorded number, sent with Recorded right, is no Correct to N.
    assert decide(client, manager_claim_headers, disputed, "recorded_right", quantity=2).status_code == 200
    r = decide(client, manager_claim_headers, short, "counting_error", quantity=7, witness_note="Nobody saw anything")
    assert r.status_code == 200, r.get_json()
    assert (decided(short).witness_note, r.get_json()["data"]["witness_note"]) == (None, None)


def test_a_decided_case_answers_not_open_before_judging_n(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    ctx = {"client": client, "app": app, "db": db, "admin": admin_claim_headers, "pump": pump, "van": van, "aziz": aziz}
    case_id = _load_disputed(ctx)
    assert decide(client, manager_claim_headers, case_id, "recorded_right").status_code == 200

    for body in ({"quantity": 2}, {}):  # the recorded number, and no number: both 400 on an open case
        refused(decide(client, manager_claim_headers, case_id, "corrected", **body), "not_open")


def test_a_charge_on_a_case_with_no_price_is_refused_and_writes_nothing(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    case_id = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump)
    explained(client, app, aziz, case_id)
    case = decided(case_id)
    case.unit_price = None  # SETUP ONLY: every case stores that day's price when it opens
    db.session.commit()

    r = decide(client, manager_claim_headers, case_id, "charge")

    assert r.status_code == 500
    assert (decided(case_id).status, StockMovement.query.filter_by(movement_type="write_off").count()) == ("open", 0)


# --------------------------------------------------------------------------- #
# REAL POSTGRES: the product and case row locks, the Date deadline, tz-aware month bounds and the summed total
# --------------------------------------------------------------------------- #


def test_a_charge_and_the_charged_list_on_REAL_POSTGRES(pg_app, pg_db, van_stock_clock, enqueued):
    from flask_jwt_extended import create_access_token

    from business_app.models.user import User
    from shared.enums import UserRole, UserStatus, UserType
    from tests.integration.trip_unit_builders import trip_driver

    def office(role, n):
        user = User(
            email=f"pg-case-{role}@example.com",
            phone=f"+99890950000{n}",
            password_hash="x",
            first_name=role,
            user_type=UserType.STAFF,
            role=UserRole(role),
            status=UserStatus.ACTIVE,
            is_verified=True,
        )
        pg_db.session.add(user)
        pg_db.session.commit()
        token = create_access_token(identity=str(user.id), additional_claims={"role": role})
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    admin, manager = office("admin", 1), office("manager", 2)
    client = pg_app.test_client()
    driver = trip_driver(pg_db, "Aziz", telegram_id=str(A_TG))
    van, pump = make_van(pg_db), make_accessory(pg_db)
    van_stock_clock.set_local(2026, 11, 30, 2, 0)
    trip_on_van(pg_db, driver, van)
    put_on_van(pg_db, van, pump, 3)
    case_id = case_of(counted(client, admin, van, [(pump, 2)]), pump)
    explained(client, pg_app, driver, case_id)
    van_stock_clock.set_local(2026, 12, 1, 0, 30)  # 2026-11-30 19:30 UTC; the count is 22 h old: no answer yet
    refused(decide(client, manager, case_id, "charge"), "waiting_for_answer")
    van_stock_clock.set_local(2026, 12, 1, 3, 0)
    enqueued.clear()

    assert decide(client, manager, case_id, "charge").status_code == 200

    pg_db.session.expire_all()
    case = pg_db.session.get(StockCase, case_id)
    assert (case.status, case.charge_amount, str(case.charge_deadline)) == (
        "decided",
        Decimal("60000.00"),
        "2027-02-28",
    )
    assert ensure_utc(case.decided_at) == van_stock_clock.value
    december = _cases(client, manager, decision="charge", month="2026-12")
    assert ([row["id"] for row in december["items"]], december["charged_total"]) == ([case_id], 60000.0)
    assert _cases(client, manager, decision="charge", month="2026-11")["charged_total"] == 0.0
    assert [c[1][1] for c in enqueued] == ["case_decided"]
