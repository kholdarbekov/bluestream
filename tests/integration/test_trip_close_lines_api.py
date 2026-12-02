"""Closing a trip: one number per product, the returnable one counting full bottles and empties together (spec
2026-11-25 §16.1, R1; §16.3, R4).

The new close body answers the trip's published `lines` (one `{product_id, quantity}` each, the returnable line
included). The returnable line's quantity is the one combined count of full bottles and empties, written to
`bottles_returned_to_warehouse` exactly as the old body's count is, with the one combined `discrepancy`
(`full_bottles_on_board + empties_on_board - bottles_returned_to_warehouse`). The old body
(`bottles_returned_to_warehouse`, `units_returned`), which the running staff bot and admin page send, writes the same
columns. The returnable line is
shown (and so asked) when one of its full tallies, its empties tallies or, on a closed trip, its return or discrepancy
is not 0 (`DriverBottleSession.carries_returnable_line`), and the empties block rides on it.

Driven through the routes the staff bot and the admin page call, with the bodies they send. Only the outbound calls
are recorded: the Celery publish (`enqueued`), the Slack post (`slack`) and the driver's Telegram message.
"""

import pytest

from business_app.models.bottle import DriverBottleSession, DriverBottleSessionUnit
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.notification_service import NotificationService
from shared.enums import DriverBottleSessionStatus
from tests.call_spy import spy
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    CLOSE,
    CONFIRM,
    REJECT,
    big,
    bot_body,
    delivered_order,
    driver,
    edit_body,
    receiver,
    sender,
    sent_transfer,
    slack,
    small,
    staff_headers,
    ten_litre,
    trip,
)

pytestmark = pytest.mark.integration

CURRENT = "/api/v1/staff/bottles/session/current"
FORCE = "/api/v1/admin/bottles/sessions/{}/force-close"
SESSIONS = "/api/v1/admin/bottles/sessions"
SESSION = SESSIONS + "/{}"
EDIT = "/api/v1/admin/orders/{}/edit"

OPEN = DriverBottleSessionStatus.OPEN
CLOSED = DriverBottleSessionStatus.CLOSED
FORCE_CLOSED = DriverBottleSessionStatus.FORCE_CLOSED


@pytest.fixture
def driver_told(monkeypatch):
    """Every staff Telegram message sent (the reopened trip's driver), as `[(user id, text, kwargs)]`."""
    calls = spy(monkeypatch, NotificationService, "send_staff_telegram_message", result={"success": True})
    return lambda: [(args[1].id, args[2], kwargs) for args, kwargs in calls]


def _forty_and_twelve(db, driver, small):
    """Setup: 40 x 18.9 L and 12 x 10 L loaded, 18 empties collected; 30 and 5 handed to customers. On board: 10 full
    and 18 empties (28 to come back on the returnable line), and 7 x 10 L."""
    s = trip(db, driver, bottles=40, units={small.id: 12}, collected=18)
    s.bottles_delivered = 30
    s.unit_lines[0].delivered = 5
    db.session.commit()
    return s


def _stored(db, session_id):
    """The trip as committed: `(status, bottles_returned_to_warehouse, discrepancy, has_discrepancy)`."""
    db.session.expire_all()
    s = db.session.get(DriverBottleSession, session_id)
    return s.status, s.bottles_returned_to_warehouse, s.discrepancy, s.has_discrepancy


def _unit_returns(db, session_id):
    db.session.expire_all()
    lines = DriverBottleSessionUnit.query.filter_by(session_id=session_id).order_by(DriverBottleSessionUnit.product_id)
    return [(line.product_id, line.returned, line.discrepancy) for line in lines]


def _returns(data):
    return [(line["product_id"], line["returned"], line["discrepancy"]) for line in data["lines"]]


def _refusal(r):
    body = r.get_json()
    return r.status_code, body.get("error_code"), body.get("details")


# --------------------------------------------------------------------------- #
# The driver's close: one number per product, either body
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("body", ["new", "old"])
def test_the_old_and_new_bodies_close_identically(client, db, driver, big, small, body):
    s = _forty_and_twelve(db, driver, small)
    json = (
        {"lines": [{"product_id": big.id, "quantity": 27}, {"product_id": small.id, "quantity": 6}]}
        if body == "new"
        else {"bottles_returned_to_warehouse": 27, "units_returned": [{"product_id": small.id, "quantity": 6}]}
    )

    r = client.post(CLOSE, json=json, headers=staff_headers(driver))

    assert r.status_code == 200, r.get_data(as_text=True)
    data = r.get_json()["data"]
    assert (data["bottles_returned_to_warehouse"], data["discrepancy"]) == (27, 1)  # 10 full + 18 empties - 27
    assert _returns(data) == [(big.id, 27, 1), (small.id, 6, 1)]
    assert "combined_return" not in data and "full_returned_to_warehouse" not in data
    assert [line["empties"] for line in data["lines"]] == [
        {"collected": 18, "transferred_in": 0, "transferred_out": 0, "on_board": 18, "transferable": 18},
        None,
    ]
    assert (data["status"], data["has_discrepancy"]) == ("closed", True)
    assert _stored(db, s.id) == (CLOSED, 27, 1, True)
    assert _unit_returns(db, s.id) == [(small.id, 6, 1)]


def test_the_running_bots_own_close_body_still_closes(client, db, driver, big, small, monkeypatch):
    """The HEAD staff bot's body, captured at its HTTP seam: the old body, the same columns."""
    s = _forty_and_twelve(db, driver, small)
    endpoint, body = bot_body(
        monkeypatch, "close_bottle_session", 28, units_returned=[{"product_id": small.id, "quantity": 7}]
    )

    r = client.post(endpoint, json=body, headers=staff_headers(driver))

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _returns(r.get_json()["data"]) == [(big.id, 28, 0), (small.id, 7, 0)]
    assert _stored(db, s.id) == (CLOSED, 28, 0, False)


def test_a_swap_reads_no_discrepancy_again(client, db, admin_claim_headers, driver, receiver, big):
    """Two full bottles missing and two empties too many: the one combined count matches, so the trip is clean and
    the admin's "only discrepancies" filter leaves it out (a trip that is short is listed)."""
    s = trip(db, driver, bottles=10, collected=5)
    short = trip(db, receiver, bottles=4, status=CLOSED)
    short.bottles_returned_to_warehouse, short.discrepancy = 2, 2
    db.session.commit()

    r = client.post(CLOSE, json={"lines": [{"product_id": big.id, "quantity": 15}]}, headers=staff_headers(driver))

    assert r.status_code == 200, r.get_data(as_text=True)
    data = r.get_json()["data"]
    assert (data["discrepancy"], data["has_discrepancy"]) == (0, False)
    assert _stored(db, s.id) == (CLOSED, 15, 0, False)
    listed = client.get(SESSIONS + "?only_discrepancies=true", headers=admin_claim_headers)
    assert listed.status_code == 200, listed.get_data(as_text=True)
    assert [(i["id"], i["has_discrepancy"]) for i in listed.get_json()["data"]["items"]] == [(short.id, True)]


def test_empties_returned_is_not_a_close_field_any_more(client, db, driver, big, small):
    """The first revision's `empties_returned` is ignored like any unknown key: the returnable line's count is the
    whole return of full bottles and empties."""
    s = _forty_and_twelve(db, driver, small)

    r = client.post(
        CLOSE,
        json={
            "lines": [{"product_id": big.id, "quantity": 27}, {"product_id": small.id, "quantity": 6}],
            "empties_returned": 3,
        },
        headers=staff_headers(driver),
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    assert (r.get_json()["data"]["bottles_returned_to_warehouse"], r.get_json()["data"]["discrepancy"]) == (27, 1)
    assert _stored(db, s.id) == (CLOSED, 27, 1, True)


def test_every_line_left_out_is_named_returnable_first(client, db, driver, big, small):
    s = trip(db, driver, bottles=10, units={small.id: 4})

    r = client.post(CLOSE, json={"lines": []}, headers=staff_headers(driver))

    assert _refusal(r) == (
        400,
        "BOTTLE_SESSION_RETURN_INCOMPLETE",
        {"missing_product_ids": [big.id, small.id], "validation_errors": []},
    )
    assert _stored(db, s.id) == (OPEN, None, None, False)
    assert _unit_returns(db, s.id) == [(small.id, None, None)]


def test_a_ten_litre_only_trip_that_collected_empties_shows_the_returnable_line(client, db, driver, big, small):
    """Collect-empties tallied 3 empties on a trip that loaded only 10 L: the empties belong to the returnable
    product, so its line shows (loaded 0) with them, and Close asks it."""
    s = trip(db, driver, units={small.id: 12}, collected=3)
    s.unit_lines[0].delivered = 5
    db.session.commit()

    current = client.get(CURRENT, headers=staff_headers(driver)).get_json()["data"]
    shown = [(line["product_id"], line["returnable"], line["loaded"], line["on_board"]) for line in current["lines"]]
    assert shown == [(big.id, True, 0, 0), (small.id, False, 12, 7)]
    assert current["lines"][0]["empties"]["collected"] == 3

    refused = client.post(
        CLOSE, json={"lines": [{"product_id": small.id, "quantity": 7}]}, headers=staff_headers(driver)
    )
    assert _refusal(refused) == (
        400,
        "BOTTLE_SESSION_RETURN_INCOMPLETE",
        {"missing_product_ids": [big.id], "validation_errors": []},
    )

    r = client.post(
        CLOSE,
        json={"lines": [{"product_id": small.id, "quantity": 7}, {"product_id": big.id, "quantity": 3}]},
        headers=staff_headers(driver),
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _returns(r.get_json()["data"]) == [(big.id, 3, 0), (small.id, 7, 0)]
    assert _stored(db, s.id) == (CLOSED, 3, 0, False)


def test_a_ten_litre_only_trip_without_empties_has_no_returnable_line(client, db, driver, big, small):
    """No full bottle and no empty ever on the trip: no returnable line, no empties block. Full bottles typed for it
    are refused; a 0 is tolerated."""
    s = trip(db, driver, units={small.id: 12})
    s.unit_lines[0].delivered = 5
    db.session.commit()

    current = client.get(CURRENT, headers=staff_headers(driver)).get_json()["data"]
    assert [(line["product_id"], line["empties"]) for line in current["lines"]] == [(small.id, None)]

    refused = client.post(
        CLOSE,
        json={"lines": [{"product_id": small.id, "quantity": 7}, {"product_id": big.id, "quantity": 2}]},
        headers=staff_headers(driver),
    )
    assert _refusal(refused) == (400, "TRIP_UNIT_NOT_COUNTED", {"product_id": big.id, "validation_errors": []})
    assert _stored(db, s.id)[0] == OPEN

    r = client.post(
        CLOSE,
        json={"lines": [{"product_id": small.id, "quantity": 7}, {"product_id": big.id, "quantity": 0}]},
        headers=staff_headers(driver),
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    data = r.get_json()["data"]
    assert _returns(data) == [(small.id, 7, 0)]
    assert [line["empties"] for line in data["lines"]] == [None]
    assert _stored(db, s.id) == (CLOSED, 0, 0, False)


def test_a_product_the_trip_lacks_is_ignored_at_0_and_refused_above(client, db, driver, big, small, sample_category):
    other = ten_litre(db, sample_category)
    s = trip(db, driver, bottles=5, units={small.id: 4})
    answered = [{"product_id": big.id, "quantity": 5}, {"product_id": small.id, "quantity": 4}]

    refused = client.post(
        CLOSE, json={"lines": [*answered, {"product_id": other.id, "quantity": 1}]}, headers=staff_headers(driver)
    )
    assert _refusal(refused) == (400, "TRIP_UNIT_NOT_COUNTED", {"product_id": other.id, "validation_errors": []})
    assert _stored(db, s.id)[0] == OPEN

    r = client.post(
        CLOSE, json={"lines": [*answered, {"product_id": other.id, "quantity": 0}]}, headers=staff_headers(driver)
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _stored(db, s.id) == (CLOSED, 5, 0, False)
    assert _unit_returns(db, s.id) == [(small.id, 4, 0)]


def test_bottles_of_a_trip_with_no_returnable_product_left_close_as_lost(client, db, driver):
    """No product is returnable any more, yet the trip carries 18.9 L tallies. Its returnable line has no product id
    the bot could answer, so the close does not ask it and writes 0 returned: the discrepancy shows the loss."""
    s = trip(db, driver, bottles=10, collected=2)
    current = client.get(CURRENT, headers=staff_headers(driver)).get_json()["data"]
    assert [(line["product_id"], line["returnable"]) for line in current["lines"]] == [(None, True)]

    r = client.post(CLOSE, json={"lines": []}, headers=staff_headers(driver))

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _returns(r.get_json()["data"]) == [(None, 0, 12)]
    assert _stored(db, s.id) == (CLOSED, 0, 12, True)


def test_a_close_given_both_shapes_is_a_programming_error(db, driver, big, small):
    """No route sends both (`_one_trip_shape` refuses the body first), so a caller that does is a bug, not a 400."""
    s = trip(db, driver, bottles=10, units={small.id: 2})

    with pytest.raises(ValueError, match="never both"):
        BottleTrackingService().close_bottle_session(
            driver.id, 10, returned_lines={big.id: 10}, anchor_at_warehouse=False
        )
    with pytest.raises(ValueError, match="never both"):
        BottleTrackingService().close_bottle_session(
            driver.id, units_returned={small.id: 2}, returned_lines={big.id: 10}, anchor_at_warehouse=False
        )

    assert _stored(db, s.id)[0] == OPEN


@pytest.mark.parametrize(
    "body, error",
    [
        ({"lines": [], "bottles_returned_to_warehouse": 10}, "Send lines, or the old fields, never both"),
        ({}, "Send lines, or the old fields"),
        ({"units_returned": [{"product_id": 0, "quantity": 1}]}, "bottlesReturnedToWarehouse goes with unitsReturned"),
    ],
    ids=["mixed", "neither", "units-without-a-count"],
)
def test_a_close_body_of_no_one_shape_is_refused(client, db, driver, big, body, error):
    s = trip(db, driver, bottles=10)

    r = client.post(CLOSE, json=body, headers=staff_headers(driver))

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["errors"] == [error]
    assert _stored(db, s.id)[0] == OPEN


# --------------------------------------------------------------------------- #
# The office's force-close
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "lines, stored, small_returned",
    [
        (None, (FORCE_CLOSED, 0, 28, True), (0, 7)),
        ([("big", 27)], (FORCE_CLOSED, 27, 1, True), (0, 7)),
        ([("big", 28), ("small", 7)], (FORCE_CLOSED, 28, 0, False), (7, 0)),
    ],
    ids=["reason-only", "a-line-left-out-is-0", "every-line"],
)
def test_force_close_lines_and_old_body(
    client, db, admin_claim_headers, driver, big, small, lines, stored, small_returned
):
    """`lines` is what the office typed ({fixture name: quantity}); None sends the reason alone."""
    s = _forty_and_twelve(db, driver, small)
    body = {"reason": "Driver left"}
    if lines is not None:
        products = {"big": big, "small": small}
        body["lines"] = [{"product_id": products[name].id, "quantity": quantity} for name, quantity in lines]

    r = client.post(FORCE.format(s.id), json=body, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    data = r.get_json()["data"]
    assert _returns(data) == [(big.id, stored[1], stored[2]), (small.id, *small_returned)]
    assert "combined_return" not in data
    assert _stored(db, s.id) == stored
    assert _unit_returns(db, s.id) == [(small.id, *small_returned)]


def test_force_close_old_body_writes_the_same_columns(client, db, admin_claim_headers, driver, big, small):
    s = _forty_and_twelve(db, driver, small)

    r = client.post(
        FORCE.format(s.id),
        json={"reason": "Driver left", "bottles_returned_to_warehouse": 27},
        headers=admin_claim_headers,
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _returns(r.get_json()["data"]) == [(big.id, 27, 1), (small.id, 0, 7)]
    assert _stored(db, s.id) == (FORCE_CLOSED, 27, 1, True)


def test_a_cleared_returned_box_from_the_running_admin_page_writes_zeros(client, db, admin_claim_headers, driver, big):
    """The running admin page sends `null` when the office clears the box, on a trip with no 10 L line
    `units_returned: []`. That reads as the new body with nothing typed: 0 returned."""
    s = trip(db, driver, bottles=10, collected=3)

    r = client.post(
        FORCE.format(s.id),
        json={"reason": "Driver left", "bottles_returned_to_warehouse": None, "units_returned": []},
        headers=admin_claim_headers,
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _stored(db, s.id) == (FORCE_CLOSED, 0, 13, True)


def test_a_mixed_force_close_body_is_refused(client, db, admin_claim_headers, driver, big):
    s = trip(db, driver, bottles=10)

    r = client.post(
        FORCE.format(s.id),
        json={"reason": "Driver left", "lines": [], "bottles_returned_to_warehouse": 3},
        headers=admin_claim_headers,
    )

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["errors"] == ["Send lines, or the old fields, never both"]
    assert _stored(db, s.id)[0] == OPEN


# --------------------------------------------------------------------------- #
# Transfers: the auto-close and the reject
# --------------------------------------------------------------------------- #


def test_auto_close_of_an_emptied_sender_writes_zeros(
    client, db, enqueued, slack, sender, receiver, big, small  # noqa: F811
):
    s = trip(db, sender, bottles=10, units={small.id: 6}, collected=4)
    transfer_id = sent_transfer(client, sender, receiver, full=10, empty=4, units={small.id: 6})

    r = client.post(CONFIRM.format(transfer_id), json={"confirm_as_declared": True}, headers=staff_headers(receiver))

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _stored(db, s.id) == (CLOSED, 0, 0, False)
    assert _unit_returns(db, s.id) == [(small.id, 0, 0)]


def test_a_reject_onto_a_closed_sender_recomputes_the_combined_figure(
    client, db, admin_claim_headers, enqueued, slack, sender, receiver, big, small  # noqa: F811
):
    """Aziz sent everything to Bobur, then closed returning all of it (10 full and 4 empties: 14), since Bobur never
    took it: 14 too many. Bobur rejects: everything is back on the closed trip, and the one combined figure is 0."""
    s = trip(db, sender, bottles=10, units={small.id: 6}, collected=4)
    transfer_id = sent_transfer(client, sender, receiver, full=10, empty=4, units={small.id: 6})
    closed = client.post(
        CLOSE,
        json={"lines": [{"product_id": big.id, "quantity": 14}, {"product_id": small.id, "quantity": 6}]},
        headers=staff_headers(sender),
    )
    assert closed.status_code == 200, closed.get_data(as_text=True)
    assert _stored(db, s.id) == (CLOSED, 14, -14, True)

    r = client.post(REJECT.format(transfer_id), headers=staff_headers(receiver))

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _stored(db, s.id) == (CLOSED, 14, 0, False)
    assert _unit_returns(db, s.id) == [(small.id, 6, 0)]
    data = client.get(SESSION.format(s.id), headers=admin_claim_headers).get_json()["data"]
    assert (_returns(data), data["has_discrepancy"]) == ([(big.id, 14, 0), (small.id, 6, 0)], False)


# --------------------------------------------------------------------------- #
# A closed trip reopened by an order edit
# --------------------------------------------------------------------------- #


def test_a_closed_trip_reopened_by_an_edit_closes_again_on_the_same_columns(
    client, db, admin_claim_headers, driver_told, driver, big, sample_user
):
    """Dilshod closed with the running bot's old body. The office then adds one 18.9 L to a delivered order: the
    reopen clears the return and the discrepancy, and the new body's close writes them again from the new tallies."""
    s = trip(db, driver, bottles=10)
    s.bottles_delivered = 2
    db.session.commit()
    order = delivered_order(db, sample_user, [(big, 2)], driver, s)
    legacy = client.post(CLOSE, json={"bottles_returned_to_warehouse": 8}, headers=staff_headers(driver))
    assert legacy.status_code == 200, legacy.get_data(as_text=True)
    assert _stored(db, s.id) == (CLOSED, 8, 0, False)

    edited = client.post(EDIT.format(order.id), json=edit_body(order, {big.id: 3}), headers=admin_claim_headers)

    assert edited.status_code == 200, edited.get_data(as_text=True)
    assert _stored(db, s.id) == (OPEN, None, None, False)
    assert db.session.get(DriverBottleSession, s.id).bottles_delivered == 3

    r = client.post(CLOSE, json={"lines": [{"product_id": big.id, "quantity": 7}]}, headers=staff_headers(driver))

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _returns(r.get_json()["data"]) == [(big.id, 7, 0)]
    assert _stored(db, s.id) == (CLOSED, 7, 0, False)


# --------------------------------------------------------------------------- #
# Close asks only what was loaded or received (spec §16.3, R4, B-27)
# --------------------------------------------------------------------------- #

BIG, SMALL = "big", "small"


def _asked_setup(db, driver, small, setup):
    """The trips the close asks about. Tallies the routes write are set on the rows after `trip(...)`."""
    if setup == "ten_only":
        return trip(db, driver, units={small.id: 12})
    if setup == "nineteen_only":
        return trip(db, driver, bottles=10)
    if setup == "ten_with_empties":  # Q1 default: empties collected, no 18.9 L loaded
        return trip(db, driver, units={small.id: 12}, collected=3)
    if setup == "delivered_only":  # 2 x 18.9 L delivered from a trip that loaded none (an office move)
        s = trip(db, driver, units={small.id: 10})
        s.bottles_delivered = 2
        s.unit_lines[0].delivered = 2
        db.session.commit()
        return s
    if setup == "received_only":  # full bottles and 10 L received from another driver, nothing loaded
        s = trip(db, driver, units={small.id: 0})
        s.bottles_transferred_in = 4
        s.unit_lines[0].transferred_in = 3
        db.session.commit()
        return s
    if setup == "empties_received_only":  # only empties received from another driver
        s = trip(db, driver)
        s.empties_transferred_in = 5
        db.session.commit()
        return s
    raise AssertionError(setup)


@pytest.mark.parametrize(
    "setup,asked",
    [
        ("ten_only", [(SMALL, True)]),  # loaded 10 L only
        ("nineteen_only", [(BIG, True)]),
        ("ten_with_empties", [(BIG, True), (SMALL, True)]),  # Q1 default: collected 3, no 19 L loaded
        ("delivered_only", [(BIG, False), (SMALL, True)]),  # 19 L delivered 2 with loaded 0 (office move)
        ("received_only", [(BIG, True), (SMALL, True)]),
        ("empties_received_only", [(BIG, True)]),
    ],
)
def test_close_asks_exactly_the_loaded_or_received_lines(client, db, driver, big, small, setup, asked):
    _asked_setup(db, driver, small, setup)
    products = {BIG: big.id, SMALL: small.id}

    lines = client.get(CURRENT, headers=staff_headers(driver)).get_json()["data"]["lines"]

    assert [(line["product_id"], line["asked_at_close"]) for line in lines] == [
        (products[name], flag) for name, flag in asked
    ]


def test_an_asked_line_left_out_is_return_incomplete(client, db, driver, big, small):
    s = trip(db, driver, bottles=10, units={small.id: 5})

    r = client.post(CLOSE, json={"lines": [{"product_id": small.id, "quantity": 5}]}, headers=staff_headers(driver))

    assert _refusal(r) == (
        400,
        "BOTTLE_SESSION_RETURN_INCOMPLETE",
        {"missing_product_ids": [big.id], "validation_errors": []},
    )
    assert _stored(db, s.id) == (OPEN, None, None, False)
    assert _unit_returns(db, s.id) == [(small.id, None, None)]


@pytest.mark.parametrize("big_sent", [None, 0], ids=["left-out", "sent-at-0"])
def test_a_delivered_only_line_closes_without_being_asked(client, db, driver, big, small, big_sent):
    """The 18.9 L line shows (2 delivered) but nothing came in: the close does not ask it and writes 0 returned, so
    its discrepancy shows the 2 bottles the trip never had."""
    s = _asked_setup(db, driver, small, "delivered_only")
    lines = [{"product_id": small.id, "quantity": 8}]
    if big_sent is not None:
        lines.insert(0, {"product_id": big.id, "quantity": big_sent})

    r = client.post(CLOSE, json={"lines": lines}, headers=staff_headers(driver))

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _returns(r.get_json()["data"]) == [(big.id, 0, -2), (small.id, 8, 0)]
    assert _stored(db, s.id) == (CLOSED, 0, -2, True)
    assert _unit_returns(db, s.id) == [(small.id, 8, 0)]


def test_a_shown_but_not_asked_line_above_zero_is_refused(client, db, driver, big, small):
    s = _asked_setup(db, driver, small, "delivered_only")

    r = client.post(
        CLOSE,
        json={"lines": [{"product_id": big.id, "quantity": 1}, {"product_id": small.id, "quantity": 8}]},
        headers=staff_headers(driver),
    )

    assert _refusal(r) == (400, "TRIP_LINE_NOT_ASKED", {"product_id": big.id, "validation_errors": []})
    assert r.get_json()["message"] == f"Product {big.id} was not loaded or received on this trip"
    assert _stored(db, s.id) == (OPEN, None, None, False)
    assert _unit_returns(db, s.id) == [(small.id, None, None)]


def test_a_shown_but_not_asked_unit_line_above_zero_is_refused(client, db, driver, big, small):
    """A 10 L line that only went out (delivered from a trip that loaded none) is shown, not asked."""
    s = trip(db, driver, bottles=6, units={small.id: 0})
    s.unit_lines[0].delivered = 1
    db.session.commit()
    current = client.get(CURRENT, headers=staff_headers(driver)).get_json()["data"]
    assert [(line["product_id"], line["asked_at_close"]) for line in current["lines"]] == [
        (big.id, True),
        (small.id, False),
    ]

    r = client.post(
        CLOSE,
        json={"lines": [{"product_id": big.id, "quantity": 6}, {"product_id": small.id, "quantity": 1}]},
        headers=staff_headers(driver),
    )
    assert _refusal(r) == (400, "TRIP_LINE_NOT_ASKED", {"product_id": small.id, "validation_errors": []})
    assert _stored(db, s.id)[0] == OPEN

    closed = client.post(CLOSE, json={"lines": [{"product_id": big.id, "quantity": 6}]}, headers=staff_headers(driver))

    assert closed.status_code == 200, closed.get_data(as_text=True)
    assert _returns(closed.get_json()["data"]) == [(big.id, 6, 0), (small.id, 0, -1)]
    assert _unit_returns(db, s.id) == [(small.id, 0, -1)]


def test_force_close_uses_the_same_rule(client, db, admin_claim_headers, driver, big, small):
    """The office's force-close refuses a not-asked line above 0 the same way; an asked line it leaves out is 0
    (spec §16.1, "omitted = 0")."""
    s = _asked_setup(db, driver, small, "delivered_only")

    refused = client.post(
        FORCE.format(s.id),
        json={"reason": "Driver left", "lines": [{"product_id": big.id, "quantity": 1}]},
        headers=admin_claim_headers,
    )
    assert _refusal(refused) == (400, "TRIP_LINE_NOT_ASKED", {"product_id": big.id, "validation_errors": []})
    assert _stored(db, s.id)[0] == OPEN

    r = client.post(FORCE.format(s.id), json={"reason": "Driver left"}, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _returns(r.get_json()["data"]) == [(big.id, 0, -2), (small.id, 0, 8)]
    assert _stored(db, s.id) == (FORCE_CLOSED, 0, -2, True)
    assert _unit_returns(db, s.id) == [(small.id, 0, 8)]


def test_the_old_body_keeps_head_acceptance(client, db, driver, big, small):
    """The running bot's old body is not checked against `asked_at_close`: a count for the not-asked 18.9 L line is
    written as before."""
    s = _asked_setup(db, driver, small, "delivered_only")

    r = client.post(
        CLOSE,
        json={"bottles_returned_to_warehouse": 1, "units_returned": [{"product_id": small.id, "quantity": 8}]},
        headers=staff_headers(driver),
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _returns(r.get_json()["data"]) == [(big.id, 1, -3), (small.id, 8, 0)]
    assert _stored(db, s.id) == (CLOSED, 1, -3, True)


def test_a_reopened_trip_closes_again_with_the_asked_lines(
    client, db, admin_claim_headers, driver_told, driver, big, small, sample_user
):
    """Review Focus 5. Dilshod closed a trip of 10 x 18.9 L and 6 x 10 L. The office adds one 18.9 L to a delivered
    order (the Orders.js body): the trip reopens, `asked_at_close` is read from the reopened tallies, and the new bot's
    lines close writes the combined column as on any close."""
    s = trip(db, driver, bottles=10, units={small.id: 6})
    s.bottles_delivered = 2
    db.session.commit()
    order = delivered_order(db, sample_user, [(big, 2)], driver, s)
    first = client.post(
        CLOSE,
        json={"lines": [{"product_id": big.id, "quantity": 8}, {"product_id": small.id, "quantity": 6}]},
        headers=staff_headers(driver),
    )
    assert first.status_code == 200, first.get_data(as_text=True)
    assert _stored(db, s.id) == (CLOSED, 8, 0, False)

    edited = client.post(EDIT.format(order.id), json=edit_body(order, {big.id: 3}), headers=admin_claim_headers)

    assert edited.status_code == 200, edited.get_data(as_text=True)
    assert _stored(db, s.id) == (OPEN, None, None, False)
    assert [driver_id for driver_id, _text, _kwargs in driver_told()] == [driver.id]
    lines = client.get(CURRENT, headers=staff_headers(driver)).get_json()["data"]["lines"]
    assert [(line["product_id"], line["on_board"], line["asked_at_close"], line["returned"]) for line in lines] == [
        (big.id, 7, True, None),
        (small.id, 6, True, None),
    ]
    incomplete = client.post(
        CLOSE, json={"lines": [{"product_id": small.id, "quantity": 6}]}, headers=staff_headers(driver)
    )
    assert _refusal(incomplete) == (
        400,
        "BOTTLE_SESSION_RETURN_INCOMPLETE",
        {"missing_product_ids": [big.id], "validation_errors": []},
    )

    r = client.post(
        CLOSE,
        json={"lines": [{"product_id": big.id, "quantity": 7}, {"product_id": small.id, "quantity": 6}]},
        headers=staff_headers(driver),
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _returns(r.get_json()["data"]) == [(big.id, 7, 0), (small.id, 6, 0)]
    assert _stored(db, s.id) == (CLOSED, 7, 0, False)
    assert _unit_returns(db, s.id) == [(small.id, 6, 0)]


# --------------------------------------------------------------------------- #
# The migration chain
# --------------------------------------------------------------------------- #


def test_the_ten_litre_revision_stays_in_a_single_head_chain(app):
    """The uniform-trip build added no migration of its own: the ten-litre revision (`9c4e2a7d1b58`) is still in the
    chain, the only revision built on it is the accessories one (`4e7a1c9b2d63`), and the chain has exactly one head.
    The split migration (`715c39fea621`) stays gone.

    History: this pinned the exact head (`4e7a1c9b2d63`) and so broke on the next migration (the address-guard
    follow-ups' `8c2d6f4a1b97`, 2026-12-02). It now checks "one head", which every later migration keeps true."""
    from alembic.script import ScriptDirectory

    with app.app_context():
        alembic_cfg = app.extensions["migrate"].migrate.get_config()
        script = ScriptDirectory.from_config(alembic_cfg)
        ten_litre = script.get_revision("9c4e2a7d1b58")
        assert ten_litre is not None
        children = [r.revision for r in script.walk_revisions() if r.down_revision == "9c4e2a7d1b58"]
        assert children == ["4e7a1c9b2d63"]
        assert len(script.get_heads()) == 1
        assert "715c39fea621" not in {r.revision for r in script.walk_revisions()}
