"""Van-to-van transfers of accessories (spec 2026-11-18 §6.17, §6.16 transfer cases, §6.20 lock order).

Driven through the routes the staff bot calls, with the bodies it sends: `GET /staff/stock/transfers/recipients`,
`POST /staff/stock/transfers` (Send: van -> in transit), `GET /staff/stock/transfers/pending` (the inbox, no numbers
for the receiver), `POST /staff/stock/transfers/<id>/answer` (his blind count, or ❌ Olmadim) and `.../cancel` (the
sender, while pending); the admin's `GET /admin/van-stock/transfers`; the timeout alert `van_stock.transfer_alerts`,
run here by hand. Celery publishes are read from the `enqueued` recorder and Slack posts from the `slack` recorder.
The clock is the one clock (`timezone_utils.get_utc_now`), pinned by `van_stock_clock`.
"""

import pytest

from business_app.models.delivery import DeliveryPerson
from business_app.models.user import User
from business_app.models.van_stock import StockCase, StockMovement, StockTransfer, StockTransferLine
from business_app.serializers.sales_serializers import _iso
from business_app.tasks.van_stock_tasks import alert_case_opened, alert_transfer_rejected, transfer_alerts
from shared.enums import DeliveryStatus, OrderStatus
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `slack`, `van_stock_clock`, ...)
    A_TG,
    ALERT,
    PUSH,
    VAN_STOCK,
    ZERO,
    aziz,
    bobur,
    case_json,
    count_dialog,
    decide,
    handover,
    load_form,
    load_screen,
    make_accessory,
    make_van,
    mine,
    office_count,
    open_blocked,
    open_case,
    open_trip,
    product_row,
    pump,
    put_on_van,
    ride_along,
    slack,
    trip_on_van,
    van,
    van_stock_clock,
    water,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import (  # noqa: F401  (`big` is a fixture)
    ADMIN_SITE,
    big,
    delivery_for,
    order_with_lines,
    trip_customer,
    trip_driver,
)
from tests.unit.test_celery_task_wiring_cleanup import celery_app_module  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

B_TG = 910000002
K_TG = 910000003
TRANSFERS = "/api/v1/staff/stock/transfers"
RECIPIENTS = TRANSFERS + "/recipients"
PENDING = TRANSFERS + "/pending"
ADMIN_TRANSFERS = VAN_STOCK + "/transfers"
COUNT_ANSWER = "/api/v1/staff/stock/counts/{}/answer"
REJECT_ALERT = "van_stock.alert_transfer_rejected"
HUB = "/api/v1/staff/driver/hub"


@pytest.fixture
def kamol(db):
    return trip_driver(db, "Kamol", telegram_id=str(K_TG))


@pytest.fixture
def other(db):
    return make_van(db, "Labo", "01B456CD")


@pytest.fixture
def handle(db):
    return make_accessory(db, name="Ko'tarish dastagi", price=40000)


def _on_two_vans(db, aziz, bobur, van, other, pump, n=3):
    """Aziz answers for `van` (his trip on it closed) with `n` pumps on board; Bobur answers for `other`."""
    trip_on_van(db, aziz, van, status="closed")
    put_on_van(db, van, pump, n)
    trip_on_van(db, bobur, other, status="closed")


def send(client, app, sender, receiver, lines):
    """The 🚚 Give's Send: `lines` is `[(product, n)]`, with the sender's own token."""
    body = {"receiver_id": receiver.id, "lines": [{"product_id": p.id, "quantity": n} for p, n in lines]}
    return client.post(TRANSFERS, json=body, headers=driver_headers(app, sender))


def sent(client, app, sender, receiver, lines) -> int:
    r = send(client, app, sender, receiver, lines)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]["id"]


def answer(client, app, receiver, transfer_id, counted):
    """The receiver's blind count: `counted` is `[(product, n)]`, one box per product he was told of."""
    body = {"lines": [{"product_id": p.id, "counted": n} for p, n in counted]}
    return client.post(f"{TRANSFERS}/{transfer_id}/answer", json=body, headers=driver_headers(app, receiver))


def reject(client, app, receiver, transfer_id):
    """❌ Olmadim."""
    return client.post(
        f"{TRANSFERS}/{transfer_id}/answer", json={"reject": True}, headers=driver_headers(app, receiver)
    )


def cancel(client, app, sender, transfer_id):
    return client.post(f"{TRANSFERS}/{transfer_id}/cancel", headers=driver_headers(app, sender))


def _get(client, app, driver, path):
    r = client.get(path, headers=driver_headers(app, driver))
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def transfer_blocked(response, code):
    body = response.get_json()
    assert (response.status_code, body["error_code"], body["details"]) == (
        409,
        "STOCK_TRANSFER_BLOCKED",
        {"block_code": code},
    ), body


def _keys(value):
    """Every dict key anywhere in a JSON value."""
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


def _moves(transfer_id):
    return [
        (m.movement_type, m.quantity, m.from_place, m.from_vehicle_id, m.to_place, m.to_vehicle_id)
        for m in StockMovement.query.filter_by(transfer_id=transfer_id).order_by(StockMovement.id)
    ]


def _transfer(db, transfer_id) -> StockTransfer:
    db.session.expire_all()
    return db.session.get(StockTransfer, transfer_id)


def _pump_line(client, app, driver, pump):
    """The pump's line on the driver's 🚚 screen, `(on_board, free)`, or None when it is not listed."""
    rows = [
        (line["on_board"], line["free"]) for line in mine(client, app, driver)["lines"] if line["product_id"] == pump.id
    ]
    return rows[0] if rows else None


def _outcome(transfer_id, status, lines, *, to_vehicle_name="Labo", cancelled_by_office=False):
    return {
        "transfer_id": transfer_id,
        "status": status,
        "cancelled_by_office": cancelled_by_office,
        "sender_name": "Aziz",
        "receiver_name": "Bobur",
        "from_vehicle_name": "Damas",
        "to_vehicle_name": to_vehicle_name,
        "lines": lines,
    }


def _on_the_way(db, driver, lines):
    """A cash stop of `driver` carrying `(product, quantity)` lines, set off On the way (setup only)."""
    order = order_with_lines(db, trip_customer(db), lines, status=OrderStatus.OUT_FOR_DELIVERY)
    return delivery_for(db, order, driver, DeliveryStatus.IN_TRANSIT)


# --------------------------------------------------------------------------- #
# Who can be given to
# --------------------------------------------------------------------------- #


def test_with_one_van_the_recipients_list_is_empty_and_points_to_joining(client, app, db, aziz, bobur, van, pump):
    trip_on_van(db, aziz, van, status="closed")
    put_on_van(db, van, pump, 3)

    assert _get(client, app, aziz, RECIPIENTS) == {"recipients": [], "hint": "join_trip"}
    # One van: the 🚚 screen is drawn, Give is not.
    assert _get(client, app, aziz, HUB)["stock"] == {
        "screen": True,
        "give": False,
        "incoming_pending": 0,
        "outgoing_pending": 0,
        "van_free_to_open": True,
    }
    assert mine(client, app, aziz)["can_give"] is False
    transfer_blocked(send(client, app, aziz, bobur, [(pump, 1)]), "receiver_no_vehicle")


def test_the_recipients_are_the_drivers_on_every_other_active_van(
    client, app, db, aziz, bobur, kamol, van, other, pump
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    isuzu = make_van(db, "Isuzu", "01C789EF")
    ride_along(db, trip_on_van(db, kamol, isuzu), trip_driver(db, "Dilshod", telegram_id="910000004"))
    make_van(db, "Retired", "01D000AA", is_active=False)

    data = _get(client, app, aziz, RECIPIENTS)

    assert data["hint"] is None
    assert [(r["name"], r["vehicle_name"]) for r in data["recipients"]] == [
        ("Dilshod", "Isuzu"),
        ("Kamol", "Isuzu"),
        ("Bobur", "Labo"),
    ]
    assert data["recipients"][2] == {"driver_id": bobur.id, "name": "Bobur", "vehicle_name": "Labo"}
    assert mine(client, app, aziz)["can_give"] is True
    assert _get(client, app, aziz, HUB)["stock"]["give"] is True
    # Bobur is on Labo too, but the 🚚 Give is his van's accountable driver's: Kamol's co-driver gives nothing.
    dilshod = data["recipients"][0]["driver_id"]
    assert mine(client, app, db.session.get(User, dilshod))["can_give"] is False


def test_with_two_vans_and_nobody_on_the_other_there_is_no_give_and_no_join_hint(
    client, app, db, aziz, van, other, pump
):
    trip_on_van(db, aziz, van, status="closed")
    put_on_van(db, van, pump, 3)

    assert _get(client, app, aziz, RECIPIENTS) == {"recipients": [], "hint": None}
    assert mine(client, app, aziz)["can_give"] is False
    assert _get(client, app, aziz, HUB)["stock"]["give"] is False


def test_a_deactivated_co_driver_is_neither_offered_nor_accepted(client, app, db, aziz, bobur, kamol, van, other, pump):
    """Kamol co-drives Bobur's open trip on Labo when the office deactivates him: he stays on the trip, but nobody can
    give him anything, and the list and the Send say so alike."""
    trip_on_van(db, aziz, van, status="closed")
    put_on_van(db, van, pump, 3)
    ride_along(db, trip_on_van(db, bobur, other), kamol)
    both = [
        {"driver_id": bobur.id, "name": "Bobur", "vehicle_name": "Labo"},
        {"driver_id": kamol.id, "name": "Kamol", "vehicle_name": "Labo"},
    ]
    assert _get(client, app, aziz, RECIPIENTS) == {"recipients": both, "hint": None}

    db.session.query(DeliveryPerson).filter_by(user_id=kamol.id).one().is_active = False
    db.session.commit()

    assert _get(client, app, aziz, RECIPIENTS) == {"recipients": both[:1], "hint": None}
    transfer_blocked(send(client, app, aziz, kamol, [(pump, 1)]), "receiver_no_vehicle")
    assert StockTransfer.query.count() == 0


# --------------------------------------------------------------------------- #
# Send, and what the receiver sees
# --------------------------------------------------------------------------- #


def test_send_moves_units_into_transit_and_neither_van_can_deliver_them(
    client, app, db, van_stock_clock, enqueued, slack, aziz, bobur, van, other, pump, manager_claim_headers
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    enqueued.clear()

    r = send(client, app, aziz, bobur, [(pump, 2)])

    assert r.status_code == 201, r.get_json()
    transfer_id = r.get_json()["data"]["id"]
    outgoing = {
        "id": transfer_id,
        "receiver_name": "Bobur",
        "lines": [{"product_id": pump.id, "name": "Qo'l nasosi", "quantity": 2}],
        "sent_at": _iso(van_stock_clock.value),
    }
    assert r.get_json()["data"] == outgoing
    row = _transfer(db, transfer_id)
    assert (row.status, row.from_vehicle_id, row.to_vehicle_id, row.sender_user_id, row.receiver_user_id) == (
        "pending",
        van.id,
        None,
        aziz.id,
        bobur.id,
    )
    assert _iso(row.sent_at) == _iso(van_stock_clock.value) and row.alert_sent_at is None
    assert _moves(transfer_id) == [("transfer_send", 2, "vehicle", van.id, "transit", None)]
    movement = StockMovement.query.filter_by(transfer_id=transfer_id).one()
    assert (movement.accountable_driver_id, movement.actor_user_id) == (aziz.id, aziz.id)

    # In transit: off Aziz's van, not yet on Bobur's; still on hand, so still available to sell.
    assert _pump_line(client, app, aziz, pump) == (1, 1)
    assert _pump_line(client, app, bobur, pump) == (0, 0)
    pump_row = product_row(client, manager_claim_headers, pump)
    assert (pump_row["on_vans"], pump_row["in_transit"], pump_row["available"]) == (1, 2, 3)
    assert db.session.get(type(pump), pump.id).stock_quantity == 3

    assert _get(client, app, aziz, PENDING) == {"incoming": [], "outgoing": [outgoing]}
    assert _get(client, app, bobur, HUB)["stock"]["incoming_pending"] == 1
    assert mine(client, app, bobur)["pending_transfers_in"] == 1
    assert enqueued == [
        (
            PUSH,
            (
                B_TG,
                "transfer_incoming",
                {
                    "id": transfer_id,
                    "sender_name": "Aziz",
                    "products": [{"product_id": pump.id, "name": "Qo'l nasosi"}],
                    "sent_at": _iso(van_stock_clock.value),
                },
            ),
            {},
        )
    ]
    assert slack == []


def test_the_receiver_never_sees_the_sent_numbers(
    client, app, db, van_stock_clock, enqueued, aziz, bobur, van, other, pump, handle
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    put_on_van(db, van, handle, 2)
    enqueued.clear()

    transfer_id = sent(client, app, aziz, bobur, [(pump, 2), (handle, 1)])

    incoming = _get(client, app, bobur, PENDING)
    assert incoming == {
        "incoming": [
            {
                "id": transfer_id,
                "sender_name": "Aziz",
                # One box per product, in the screen's order (by name): never a figure.
                "products": [
                    {"product_id": handle.id, "name": "Ko'tarish dastagi"},
                    {"product_id": pump.id, "name": "Qo'l nasosi"},
                ],
                "sent_at": _iso(van_stock_clock.value),
            }
        ],
        "outgoing": [],
    }
    [(_name, (_tg, event, payload), _kw)] = enqueued
    assert event == "transfer_incoming" and payload == incoming["incoming"][0]
    for seen in (incoming, payload):
        assert not _keys(seen) & {"quantity", "sent", "counted", "lines"}


def _outgoing_counts(client, app, driver):
    """B13: the sender's way into the 📥 inbox, as both screens read it: the hub's `stock.outgoing_pending` (My trip)
    and `/staff/stock/mine`'s `pending_transfers_out` (🚚)."""
    return (
        _get(client, app, driver, HUB)["stock"]["outgoing_pending"],
        mine(client, app, driver)["pending_transfers_out"],
    )


@pytest.mark.parametrize("end", ["cancel", "answer", "reject"])
def test_a_sent_transfer_is_counted_for_its_sender_alone_until_it_ends(
    client, app, db, van_stock_clock, enqueued, slack, aziz, bobur, kamol, van, other, pump, end
):
    """B13: the sender's pending transfer is published to him (hub and 🚚), never to its receiver or a third driver,
    and the count drops to 0 once he cancels or the receiver answers, the same rows `GET .../pending` lists."""
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])

    assert _outgoing_counts(client, app, aziz) == (1, 1)
    assert _outgoing_counts(client, app, bobur) == (0, 0)
    assert _outgoing_counts(client, app, kamol) == (0, 0)
    assert [row["id"] for row in _get(client, app, aziz, PENDING)["outgoing"]] == [transfer_id]
    assert _get(client, app, bobur, PENDING)["outgoing"] == []

    r = {
        "cancel": lambda: cancel(client, app, aziz, transfer_id),
        "answer": lambda: answer(client, app, bobur, transfer_id, [(pump, 2)]),
        "reject": lambda: reject(client, app, bobur, transfer_id),
    }[end]()
    assert r.status_code == 200, r.get_json()

    assert _outgoing_counts(client, app, aziz) == (0, 0)
    assert _outgoing_counts(client, app, bobur) == (0, 0)
    assert _get(client, app, aziz, PENDING) == {"incoming": [], "outgoing": []}


# --------------------------------------------------------------------------- #
# The receiver's answer
# --------------------------------------------------------------------------- #


def test_matching_numbers_land_on_the_receivers_van(
    client, app, db, van_stock_clock, enqueued, slack, aziz, bobur, van, other, pump, manager_claim_headers
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    van_stock_clock.advance(minutes=30)
    enqueued.clear()

    r = answer(client, app, bobur, transfer_id, [(pump, 2)])

    assert r.status_code == 200, r.get_json()
    lines = [{"product_id": pump.id, "name": "Qo'l nasosi", "sent": 2, "counted": 2}]
    assert r.get_json()["data"] == _outcome(transfer_id, "received", lines)
    row = _transfer(db, transfer_id)
    assert (row.status, row.to_vehicle_id, _iso(row.answered_at)) == ("received", other.id, _iso(van_stock_clock.value))
    assert _moves(transfer_id)[1:] == [("transfer_receive", 2, "transit", None, "vehicle", other.id)]
    receive = StockMovement.query.filter_by(transfer_id=transfer_id, movement_type="transfer_receive").one()
    assert (receive.accountable_driver_id, receive.actor_user_id) == (bobur.id, bobur.id)
    assert _pump_line(client, app, bobur, pump) == (2, 2)
    assert _pump_line(client, app, aziz, pump) == (1, 1)
    pump_row = product_row(client, manager_claim_headers, pump)
    assert (pump_row["on_vans"], pump_row["in_transit"], pump_row["in_cases"]) == (3, 0, 0)
    assert StockCase.query.count() == 0
    assert _get(client, app, bobur, PENDING) == {"incoming": [], "outgoing": []}
    # Both drivers are told, with both numbers.
    outcome = _outcome(transfer_id, "received", lines)
    assert enqueued == [
        (PUSH, (A_TG, "transfer_outcome", outcome), {}),
        (PUSH, (B_TG, "transfer_outcome", outcome), {}),
    ]
    assert slack == []


def test_a_smaller_number_opens_transfer_short_with_the_rest(
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    slack,
    aziz,
    bobur,
    van,
    other,
    pump,
    manager_claim_headers,
    manager_user,
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 3)])
    enqueued.clear()

    r = answer(client, app, bobur, transfer_id, [(pump, 2)])

    assert r.status_code == 200, r.get_json()
    lines = [{"product_id": pump.id, "name": "Qo'l nasosi", "sent": 3, "counted": 2}]
    assert r.get_json()["data"] == _outcome(transfer_id, "different", lines)
    case = StockCase.query.one()
    assert (
        case.kind,
        case.quantity,
        case.transfer_id,
        case.vehicle_id,
        case.driver_id,
        case.second_driver_id,
        case.opened_by_user_id,
        case.status,
        float(case.unit_price),
        case.charge_deadline,
    ) == ("transfer_short", 1, transfer_id, None, aziz.id, bobur.id, bobur.id, "open", 60000.0, None)
    assert _iso(case.discovered_at) == _iso(van_stock_clock.value)
    # What he counted is on his van; the rest is in the case.
    assert _moves(transfer_id)[1:] == [
        ("transfer_receive", 2, "transit", None, "vehicle", other.id),
        ("to_case", 1, "transit", None, "case", None),
    ]
    assert StockMovement.query.filter_by(movement_type="to_case").one().case_id == case.id
    assert _pump_line(client, app, bobur, pump) == (2, 2)
    pump_row = product_row(client, manager_claim_headers, pump)
    assert (pump_row["on_vans"], pump_row["in_transit"], pump_row["in_cases"], pump_row["available"]) == (2, 0, 1, 2)
    outcome = _outcome(transfer_id, "different", lines)
    assert enqueued == [
        (ZERO, (pump.id,), {}),  # the missing unit left transit for the case
        (ALERT, (case.id,), {}),
        (PUSH, (A_TG, "transfer_outcome", outcome), {}),
        (PUSH, (B_TG, "transfer_outcome", outcome), {}),
    ]
    # The case alert names both vans and both drivers; each driver is asked to explain.
    enqueued.clear()
    alert_case_opened.run(case.id)
    [((text,), _)] = slack
    assert text.split("\n")[:3] == [
        f"🚨 *Van stock case* — #{case.id} Transfer short",
        "Van: Damas 01A123BC → Labo 01B456CD | Driver: Aziz → Bobur",
        "Qo'l nasosi: 1 | Discovered: 2026-11-19 12:00",
    ]
    brief = {
        "case_id": case.id,
        "kind": "transfer_short",
        "vehicle_names": ["Damas", "Labo"],
        "product_name": "Qo'l nasosi",
        "quantity": 1,
        "discovered_at": _iso(van_stock_clock.value),
    }
    assert enqueued == [(PUSH, (A_TG, "case_opened", brief), {}), (PUSH, (B_TG, "case_opened", brief), {})]
    # Both drivers' 🚚 screens list it for their explanation, naming both vans.
    for driver in (aziz, bobur):
        assert mine(client, app, driver)["cases_needing_explanation"] == [brief]
    # The Cases tab names both vans.
    row = case_json(client, manager_claim_headers, case.id)
    assert (row["vehicle"], row["from_vehicle"], row["to_vehicle"]) == (
        None,
        {"id": van.id, "name": "Damas", "plate_number": "01A123BC"},
        {"id": other.id, "name": "Labo", "plate_number": "01B456CD"},
    )
    rules = row["case_rules"]
    assert rules["allowed_decisions"] == ["back_to_sender", "receiver_has_them", "write_off"]
    # The sending van waits for the decision too.
    transfer_blocked(send(client, app, aziz, bobur, [(pump, 1)]), "open_case")

    # The manager decides on the Cases tab: Bobur's van has the third pump after all.
    enqueued.clear()
    r = decide(client, manager_claim_headers, case.id, "receiver_has_them", note="Found under the seat")

    assert r.status_code == 200, r.get_json()
    decided = {
        "case_id": case.id,
        "kind": "transfer_short",
        "decision": "receiver_has_them",
        "reason": None,
        "product_name": "Qo'l nasosi",
        "quantity": 1,
        "vehicle_names": ["Damas", "Labo"],
        "charge_amount": None,
    }
    assert enqueued == [(PUSH, (A_TG, "case_decided", decided), {}), (PUSH, (B_TG, "case_decided", decided), {})]
    assert _pump_line(client, app, bobur, pump) == (3, 3)
    assert _moves(transfer_id)[-1] == ("from_case", 1, "case", None, "vehicle", other.id)
    assert product_row(client, manager_claim_headers, pump)["in_cases"] == 0


def test_a_larger_number_opens_transfer_over_and_lands_what_was_sent(
    client, app, db, van_stock_clock, enqueued, aziz, bobur, van, other, pump, manager_claim_headers
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    enqueued.clear()

    r = answer(client, app, bobur, transfer_id, [(pump, 3)])

    assert r.status_code == 200, r.get_json()
    case = StockCase.query.one()
    assert (case.kind, case.quantity, case.driver_id, case.second_driver_id) == ("transfer_over", 1, aziz.id, bobur.id)
    # Only the two in transit can land; the third is the case's question (Correct to N moves it from Aziz's van).
    assert _moves(transfer_id)[1:] == [("transfer_receive", 2, "transit", None, "vehicle", other.id)]
    assert _pump_line(client, app, bobur, pump) == (2, 2)
    assert product_row(client, manager_claim_headers, pump)["in_cases"] == 0

    assert decide(client, manager_claim_headers, case.id, "corrected", quantity=3).status_code == 200
    assert (_pump_line(client, app, aziz, pump), _pump_line(client, app, bobur, pump)) == ((0, 0), (3, 3))


def test_reject_returns_them_with_one_slack_and_cancel_with_none(
    client, app, db, monkeypatch, van_stock_clock, enqueued, slack, aziz, bobur, van, other, pump, handle
):
    monkeypatch.setenv("FLASK_ENV", "testing")
    _on_two_vans(db, aziz, bobur, van, other, pump)
    put_on_van(db, van, handle, 1)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2), (handle, 1)])
    van_stock_clock.advance(hours=1)
    enqueued.clear()

    r = reject(client, app, bobur, transfer_id)

    assert r.status_code == 200, r.get_json()
    lines = [
        {"product_id": handle.id, "name": "Ko'tarish dastagi", "sent": 1, "counted": None},
        {"product_id": pump.id, "name": "Qo'l nasosi", "sent": 2, "counted": None},
    ]
    outcome = _outcome(transfer_id, "rejected", lines)
    assert r.get_json()["data"] == outcome
    assert (_transfer(db, transfer_id).status, _transfer(db, transfer_id).to_vehicle_id) == ("rejected", other.id)
    # One movement per line, in product-id order (the lock order): the pump was created first.
    assert _moves(transfer_id)[2:] == [
        ("transfer_return", 2, "transit", None, "vehicle", van.id),
        ("transfer_return", 1, "transit", None, "vehicle", van.id),
    ]
    assert _pump_line(client, app, aziz, pump) == (3, 3)
    assert StockCase.query.count() == 0
    # The Slack post goes through Celery after the commit, never inside the driver's request.
    assert slack == []
    assert enqueued == [
        (REJECT_ALERT, (transfer_id,), {}),
        (PUSH, (A_TG, "transfer_outcome", outcome), {}),
        (PUSH, (B_TG, "transfer_outcome", outcome), {}),
    ]
    assert alert_transfer_rejected.run(transfer_id) is True
    assert slack == [
        (
            (
                f"❌ *Van stock transfer rejected* — #{transfer_id}\n"
                "From: Aziz (Damas 01A123BC) → Bobur (Labo 01B456CD)\n"
                "Sent: Ko'tarish dastagi: 1, Qo'l nasosi: 2 | Sent at: 2026-11-19 12:00\n"
                "Bobur rejected it, so every unit is back on the sending van\n"
                "Time: 2026-11-19 13:00:00 +0500 | Env: testing\n"
                f"Action: {ADMIN_SITE}/delivery/van-stock?transfer={transfer_id}",
            ),
            {},
        )
    ]

    # The sender's Cancel while pending: back on his van, no Slack (the digest lists it).
    second = sent(client, app, aziz, bobur, [(pump, 1)])
    enqueued.clear()
    assert cancel(client, app, bobur, second).get_json()["error_code"] == "STOCK_TRANSFER_NOT_FOUND"
    assert answer(client, app, aziz, second, [(pump, 1)]).get_json()["error_code"] == "STOCK_TRANSFER_NOT_FOUND"

    r = cancel(client, app, aziz, second)

    assert r.status_code == 200, r.get_json()
    cancelled = _outcome(
        second,
        "cancelled",
        [{"product_id": pump.id, "name": "Qo'l nasosi", "sent": 1, "counted": None}],
        to_vehicle_name=None,
    )
    assert r.get_json()["data"] == cancelled
    assert _moves(second) == [
        ("transfer_send", 1, "vehicle", van.id, "transit", None),
        ("transfer_return", 1, "transit", None, "vehicle", van.id),
    ]
    assert _transfer(db, second).status == "cancelled"
    assert _pump_line(client, app, aziz, pump) == (3, 3)
    assert len(slack) == 1
    assert enqueued == [
        (PUSH, (A_TG, "transfer_outcome", cancelled), {}),
        (PUSH, (B_TG, "transfer_outcome", cancelled), {}),
    ]


def test_an_unknown_transfer_is_not_found(client, app, db, aziz, bobur, van, other, pump):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    for r in (reject(client, app, bobur, 987654), cancel(client, app, aziz, 987654)):
        assert (r.status_code, r.get_json()["error_code"]) == (404, "STOCK_TRANSFER_NOT_FOUND")


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #


def _not_accountable(ctx):
    """Kamol co-drives Aziz's open trip on the van: he delivers from it but does not answer for it."""
    ride_along(ctx["db"], ctx["aziz_trip"], ctx["kamol"])
    return ctx["kamol"], ctx["bobur"]


def _same_vehicle(ctx):
    ride_along(ctx["db"], ctx["aziz_trip"], ctx["kamol"])
    return ctx["aziz"], ctx["kamol"]


def _receiver_no_vehicle(ctx):
    return ctx["aziz"], ctx["kamol"]


def _open_case(ctx):
    open_case(ctx["db"], ctx["other"], ctx["pump"])
    return ctx["aziz"], ctx["bobur"]


def _recount_pending(ctx):
    """An office count of Bobur's van that he disagreed with: the van waits for its recount."""
    client, app = ctx["client"], ctx["app"]
    r = office_count(client, ctx["manager"], ctx["other"], [(ctx["pump"], 0)])
    assert r.status_code == 201, r.get_json()
    count_id = r.get_json()["data"]["id"]
    body = {"answer": "disagree"}
    assert (
        client.post(COUNT_ANSWER.format(count_id), json=body, headers=driver_headers(app, ctx["bobur"])).status_code
        == 200
    )
    return ctx["aziz"], ctx["bobur"]


def _promised_to_stops(ctx):
    """Aziz is On the way to a stop with 2 of the van's 3 pumps: only 1 is free to give."""
    _on_the_way(ctx["db"], ctx["aziz"], [(ctx["pump"], 2)])
    return ctx["aziz"], ctx["bobur"]


@pytest.mark.parametrize(
    "code, setup",
    [
        ("not_accountable", _not_accountable),
        ("same_vehicle", _same_vehicle),
        ("receiver_no_vehicle", _receiver_no_vehicle),
        ("open_case", _open_case),
        ("recount_pending", _recount_pending),
        ("promised_to_stops", _promised_to_stops),
    ],
)
def test_a_transfer_is_refused(
    code, setup, client, app, db, enqueued, slack, aziz, bobur, kamol, van, other, pump, manager_claim_headers
):
    aziz_trip = trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    trip_on_van(db, bobur, other, status="closed")
    ctx = {
        "client": client,
        "app": app,
        "db": db,
        "manager": manager_claim_headers,
        "aziz": aziz,
        "aziz_trip": aziz_trip,
        "bobur": bobur,
        "kamol": kamol,
        "other": other,
        "pump": pump,
    }
    giver, taker = setup(ctx)
    movements = StockMovement.query.count()
    enqueued.clear()

    transfer_blocked(send(client, app, giver, taker, [(pump, 2)]), code)

    assert (StockTransfer.query.count(), StockTransferLine.query.count()) == (0, 0)
    assert StockMovement.query.count() == movements
    assert enqueued == []


def test_a_line_that_is_no_accessory_is_refused_before_the_ledger(client, app, db, aziz, bobur, van, other, pump, big):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    for product_id in (big.id, 987654):
        body = {"receiver_id": bobur.id, "lines": [{"product_id": product_id, "quantity": 1}]}
        r = client.post(TRANSFERS, json=body, headers=driver_headers(app, aziz))
        assert r.status_code == 400, r.get_json()
    for body in (
        {"receiver_id": bobur.id, "lines": []},
        {"receiver_id": bobur.id, "lines": [{"product_id": pump.id, "quantity": 0}]},
    ):
        assert client.post(TRANSFERS, json=body, headers=driver_headers(app, aziz)).status_code == 400
    assert StockTransfer.query.count() == 0


def test_a_handover_disagree_refuses_transfers_from_and_to_that_van(
    client, app, db, enqueued, aziz, bobur, kamol, van, other, big, pump
):
    """Task 20: after a handover Disagree the van waits for its recount, so no transfer leaves or reaches it."""
    _, count = handover(client, app, db, aziz, bobur, van, big, pump, on_record=3, counted=2)
    assert (
        client.post(
            COUNT_ANSWER.format(count.id), json={"answer": "disagree"}, headers=driver_headers(app, aziz)
        ).status_code
        == 200
    )
    trip_on_van(db, kamol, other, status="closed")
    put_on_van(db, other, pump, 1)

    transfer_blocked(send(client, app, bobur, kamol, [(pump, 1)]), "recount_pending")
    transfer_blocked(send(client, app, kamol, bobur, [(pump, 1)]), "recount_pending")


# --------------------------------------------------------------------------- #
# Where the units land, and stale answers
# --------------------------------------------------------------------------- #


def test_a_receiver_who_joined_another_crew_while_pending_lands_there(
    client, app, db, enqueued, aziz, bobur, kamol, van, other, pump
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    isuzu = make_van(db, "Isuzu", "01C789EF")
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    # While it waits, Bobur joins Kamol's trip on the Isuzu (setup: the join route is a delivery driver's).
    ride_along(db, trip_on_van(db, kamol, isuzu), bobur)
    enqueued.clear()

    r = answer(client, app, bobur, transfer_id, [(pump, 2)])

    assert r.status_code == 200, r.get_json()
    outcome = _outcome(
        transfer_id,
        "received",
        [{"product_id": pump.id, "name": "Qo'l nasosi", "sent": 2, "counted": 2}],
        to_vehicle_name="Isuzu",
    )
    assert r.get_json()["data"] == outcome
    assert _transfer(db, transfer_id).to_vehicle_id == isuzu.id
    assert _moves(transfer_id)[1:] == [("transfer_receive", 2, "transit", None, "vehicle", isuzu.id)]
    assert mine(client, app, bobur)["vehicle"]["id"] == isuzu.id and _pump_line(client, app, bobur, pump) == (2, 2)
    # The Isuzu's accountable driver is told too.
    assert enqueued == [
        (PUSH, (A_TG, "transfer_outcome", outcome), {}),
        (PUSH, (B_TG, "transfer_outcome", outcome), {}),
        (PUSH, (K_TG, "transfer_outcome", outcome), {}),
    ]


def test_a_receiver_on_no_van_cannot_accept_but_can_reject(
    client, app, db, enqueued, slack, aziz, bobur, kamol, van, other, pump
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    # Kamol's trip on Labo (setup): Bobur no longer answers for it and is on no van.
    trip_on_van(db, kamol, other)
    assert mine(client, app, bobur)["vehicle"] is None

    transfer_blocked(answer(client, app, bobur, transfer_id, [(pump, 2)]), "receiver_no_vehicle")
    assert (_transfer(db, transfer_id).status, len(_moves(transfer_id))) == ("pending", 1)

    r = reject(client, app, bobur, transfer_id)

    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"]["to_vehicle_name"] is None
    assert (_transfer(db, transfer_id).status, _transfer(db, transfer_id).to_vehicle_id) == ("rejected", None)
    assert _pump_line(client, app, aziz, pump) == (3, 3)
    assert (REJECT_ALERT, (transfer_id,), {}) in enqueued and slack == []


def test_a_receiver_who_ended_up_on_the_senders_van_cannot_accept_but_can_reject(
    client, app, db, enqueued, aziz, bobur, van, other, pump
):
    """While it waits, Bobur joins Aziz's trip on the sending van: landing there would be no transfer at all."""
    aziz_trip = trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    trip_on_van(db, bobur, other, status="closed")
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    ride_along(db, aziz_trip, bobur)
    assert mine(client, app, bobur)["vehicle"]["id"] == van.id

    transfer_blocked(answer(client, app, bobur, transfer_id, [(pump, 2)]), "same_vehicle")
    assert (_transfer(db, transfer_id).status, len(_moves(transfer_id))) == ("pending", 1)

    r = reject(client, app, bobur, transfer_id)

    assert r.status_code == 200, r.get_json()
    assert (_transfer(db, transfer_id).status, _transfer(db, transfer_id).to_vehicle_id) == ("rejected", van.id)
    assert _pump_line(client, app, aziz, pump) == (3, 3)


def test_an_answer_to_a_cancelled_transfer_is_stale(client, app, db, enqueued, slack, aziz, bobur, van, other, pump):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    assert cancel(client, app, aziz, transfer_id).status_code == 200
    moved = _moves(transfer_id)
    enqueued.clear()

    for r in (
        answer(client, app, bobur, transfer_id, [(pump, 2)]),
        reject(client, app, bobur, transfer_id),
        cancel(client, app, aziz, transfer_id),
    ):
        assert (r.status_code, r.get_json()["error_code"]) == (409, "STOCK_ANSWER_STALE"), r.get_json()

    assert (_transfer(db, transfer_id).status, _moves(transfer_id)) == ("cancelled", moved)
    assert _pump_line(client, app, aziz, pump) == (3, 3)
    assert (enqueued, slack) == ([], [])


def test_an_answer_must_count_exactly_the_products_sent(client, app, db, aziz, bobur, van, other, pump, handle):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    put_on_van(db, van, handle, 1)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])

    for counted in ([], [(pump, 2), (handle, 1)], [(handle, 1)]):
        assert answer(client, app, bobur, transfer_id, counted).status_code == 400
    body = {"lines": [{"product_id": pump.id, "counted": 2}], "reject": True}
    r = client.post(f"{TRANSFERS}/{transfer_id}/answer", json=body, headers=driver_headers(app, bobur))
    assert r.status_code == 400
    assert _transfer(db, transfer_id).status == "pending"


# --------------------------------------------------------------------------- #
# While a transfer waits
# --------------------------------------------------------------------------- #


def test_counts_loads_and_another_drivers_open_wait_while_pending(
    client, app, db, enqueued, aziz, bobur, kamol, van, other, pump, big, manager_claim_headers
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    r = office_count(client, manager_claim_headers, other, [(pump, 0)])
    assert r.status_code == 201, r.get_json()
    count_id = r.get_json()["data"]["id"]
    sent(client, app, aziz, bobur, [(pump, 1)])

    for vehicle in (van, other):
        assert (
            count_dialog(client, manager_claim_headers, vehicle).get_json()["data"]["block_code"] == "transfer_pending"
        )
    assert load_form(client, manager_claim_headers, other.id, count_id)["block_code"] == "transfer_pending"
    rows = {row["id"]: row["block_code"] for row in load_screen(client, app, kamol)["vehicles"]}
    assert rows == {van.id: "transfer_pending", other.id: "transfer_pending"}
    open_blocked(open_trip(client, app, kamol, vehicle_id=van.id, lines=water(big)), "transfer_pending")


# --------------------------------------------------------------------------- #
# The timeout alert
# --------------------------------------------------------------------------- #


def test_the_timeout_alert_is_sent_once(
    client, app, db, monkeypatch, van_stock_clock, slack, enqueued, aziz, bobur, van, other, pump
):
    monkeypatch.setenv("FLASK_ENV", "testing")
    van_stock_clock.set_local(2026, 11, 19, 10, 0)
    _on_two_vans(db, aziz, bobur, van, other, pump)
    enqueued.clear()
    transfer_id = sent(client, app, aziz, bobur, [(pump, 1)])
    incoming = list(enqueued)
    assert [args[1] for _n, args, _k in incoming] == ["transfer_incoming"]

    van_stock_clock.advance(hours=3, minutes=59)
    assert transfer_alerts.run() == 0 and slack == [] and enqueued == incoming

    van_stock_clock.advance(minutes=2)  # 4 h 01 after sending
    assert transfer_alerts.run() == 1

    assert slack == [
        (
            (
                f"⏰ *Van stock transfer not answered* — #{transfer_id}\n"
                "From: Aziz (Damas 01A123BC) → Bobur (Labo 01B456CD)\n"
                "Sent: Qo'l nasosi: 1 | Sent at: 2026-11-19 10:00\n"
                "No answer for 4 h: the units stay in transit until Bobur answers\n"
                "Time: 2026-11-19 14:01:00 +0500 | Env: testing\n"
                f"Action: {ADMIN_SITE}/delivery/van-stock?transfer={transfer_id}",
            ),
            {},
        )
    ]
    reminder = {
        "transfer_id": transfer_id,
        "sender_name": "Aziz",
        "receiver_name": "Bobur",
        "products": [{"product_id": pump.id, "name": "Qo'l nasosi"}],
        "sent_at": _iso(_transfer(db, transfer_id).sent_at),
    }
    assert enqueued[len(incoming) :] == [
        (PUSH, (A_TG, "transfer_reminder", {**reminder, "role": "sender"}), {}),
        (PUSH, (B_TG, "transfer_reminder", {**reminder, "role": "receiver"}), {}),
    ]
    assert _iso(_transfer(db, transfer_id).alert_sent_at) == _iso(van_stock_clock.value)

    assert transfer_alerts.run() == 0  # alert_sent_at set: never twice
    van_stock_clock.advance(hours=5)
    assert transfer_alerts.run() == 0
    assert len(slack) == 1 and len(enqueued) == len(incoming) + 2


def test_a_timeout_alert_slack_refused_is_retried_on_the_next_run(
    client, app, db, monkeypatch, van_stock_clock, enqueued, aziz, bobur, van, other, pump
):
    from business_app.utils import slack_alerts

    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 1)])
    van_stock_clock.advance(hours=4, minutes=1)
    posts, answers = [], [False, RuntimeError("Slack is down"), True]

    def post(text):
        posts.append(text)
        outcome = answers.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(slack_alerts, "send_slack_alert", post)
    enqueued.clear()

    # Refused: the claim is released, so the next run tries again.
    assert transfer_alerts.run() == 1
    assert _transfer(db, transfer_id).alert_sent_at is None
    # Raised: released again.
    van_stock_clock.advance(minutes=15)
    assert transfer_alerts.run() == 1
    assert _transfer(db, transfer_id).alert_sent_at is None
    # Accepted: kept, and never sent again.
    van_stock_clock.advance(minutes=15)
    assert transfer_alerts.run() == 1
    assert _iso(_transfer(db, transfer_id).alert_sent_at) == _iso(van_stock_clock.value)
    assert transfer_alerts.run() == 0
    assert len(posts) == 3
    # Each try reminds both drivers again (accepted: a repeated reminder).
    assert [args[:2] for _n, args, _k in enqueued] == [(A_TG, "transfer_reminder"), (B_TG, "transfer_reminder")] * 3


def test_an_answered_transfer_never_alerts(
    client, app, db, van_stock_clock, slack, enqueued, aziz, bobur, van, other, pump
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 1)])
    assert answer(client, app, bobur, transfer_id, [(pump, 1)]).status_code == 200
    van_stock_clock.advance(hours=5)

    assert transfer_alerts.run() == 0
    assert slack == []


def test_the_transfer_alert_runs_every_quarter_hour_where_workers_look(celery_app_module):
    from celery.schedules import crontab

    entry = celery_app_module.celery.conf.beat_schedule["van-stock-transfer-alerts"]
    assert (entry["task"], entry["schedule"]) == ("van_stock.transfer_alerts", crontab(minute="*/15"))
    assert transfer_alerts.name in celery_app_module.celery.tasks


# --------------------------------------------------------------------------- #
# The admin's list
# --------------------------------------------------------------------------- #


def test_the_admin_lists_transfers_by_status(
    client, app, db, van_stock_clock, enqueued, aziz, bobur, van, other, pump, manager_claim_headers
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    first = sent(client, app, aziz, bobur, [(pump, 2)])
    assert answer(client, app, bobur, first, [(pump, 2)]).status_code == 200
    van_stock_clock.advance(minutes=10)
    second = sent(client, app, aziz, bobur, [(pump, 1)])
    sent_at = van_stock_clock.value
    # How long the pending one has waited is the backend's, from the one clock: whole hours.
    van_stock_clock.advance(hours=3, minutes=20)

    r = client.get(ADMIN_TRANSFERS, query_string={"status": "pending"}, headers=manager_claim_headers)

    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"] == {
        "items": [
            {
                "id": second,
                "status": "pending",
                "from_vehicle": {"id": van.id, "name": "Damas", "plate_number": "01A123BC"},
                "to_vehicle": None,
                "sender_id": aziz.id,
                "sender_name": "Aziz",
                "receiver_id": bobur.id,
                "receiver_name": "Bobur",
                "sent_at": _iso(sent_at),
                "answered_at": None,
                "alert_sent_at": None,
                "cancelled_by_name": None,
                "cancel_reason": None,
                "age_hours": 3,
                "lines": [{"product_id": pump.id, "name": "Qo'l nasosi", "sent": 1, "counted": None}],
            }
        ],
        "page": 1,
        "per_page": 20,
        "total": 1,
    }
    every = client.get(ADMIN_TRANSFERS, headers=manager_claim_headers).get_json()["data"]
    assert [(row["id"], row["status"]) for row in every["items"]] == [(second, "pending"), (first, "received")]
    assert every["items"][1]["to_vehicle"]["id"] == other.id
    assert every["items"][1]["lines"][0]["counted"] == 2
    # An answered transfer waits for nothing.
    assert every["items"][1]["age_hours"] is None
    assert (
        client.get(ADMIN_TRANSFERS, query_string={"status": "lost"}, headers=manager_claim_headers).status_code == 400
    )
    driver_view = client.get(ADMIN_TRANSFERS, headers=driver_headers(app, aziz))
    # A driver's token carries no admin role claim: refused by `validate_admin_action`.
    assert driver_view.status_code == 403
    assert "Administrative access required" in driver_view.get_data(as_text=True)
