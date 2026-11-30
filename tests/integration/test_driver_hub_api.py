"""The driver's hub: one read decides which trip buttons the staff bot draws (spec 2026-11-25 §16.5, audit §1).

`GET /api/v1/staff/driver/hub` answers `{trip: {role, session, owner_name, actions: {load, close, hand_over, invite,
join, leave}, incoming_pending}, add_expense}`. `role` comes from the reader the open, the Load screen and the join
already refuse from (`BottleTrackingService._open_trip_conflict`), so `actions.load` is exactly "the Load screen has no
refusal". `add_expense` is `DriverExpenseClaims.can_add_expense`, which mirrors the two refusals of the claim's submit.

Driven through the routes the staff bot calls, with the bodies it sends. Only the outbound calls are recorded: the
Celery publish (`enqueued`) and the Slack post (`slack`).
"""

import pytest

from shared.enums import DriverBottleSessionStatus
from tests.integration._driver_expense_helpers import claim
from tests.integration._prepayment_payout_helpers import collect_on_trip
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    big,
    driver,
    member,
    owner,
    receiver,
    sender,
    slack,
    staff_headers,
    trip,
)

pytestmark = pytest.mark.integration

HUB = "/api/v1/staff/driver/hub"
LOAD_SCREEN = "/api/v1/staff/bottles/session/load-screen"
CURRENT = "/api/v1/staff/bottles/session/current"
CLOSE = "/api/v1/staff/bottles/session/close"
TRANSFERS = "/api/v1/staff/bottles/transfers"

NOTHING = {"load": False, "close": False, "hand_over": False, "invite": False, "join": False, "leave": False}


def _hub(client, driver):
    response = client.get(HUB, headers=staff_headers(driver))
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def _send(client, sender, receiver, big, quantity):
    """The sender's Hand over: `quantity` full bottles to `receiver`, the bot's lines body."""
    r = client.post(
        TRANSFERS,
        json={"receiver_driver_id": receiver.id, "lines": [{"product_id": big.id, "quantity": quantity}]},
        headers=staff_headers(sender),
    )
    assert r.status_code == 201, r.get_data(as_text=True)


# --------------------------------------------------------------------------- #
# The trip's role and actions
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("state", ["none", "owner", "co_driver"])
def test_load_action_equals_the_load_screen(client, db, driver, owner, big, state):
    if state == "owner":
        trip(db, driver, bottles=5)
    elif state == "co_driver":
        member(db, trip(db, owner, bottles=5), driver)

    hub = _hub(client, driver)
    screen = client.get(LOAD_SCREEN, headers=staff_headers(driver)).get_json()["data"]

    assert hub["trip"]["role"] == state
    assert hub["trip"]["actions"]["load"] is (screen["refusal"] is None)


def test_the_no_trip_hub(client, db, driver, big):
    assert _hub(client, driver) == {
        "trip": {
            "role": "none",
            "session": None,
            "owner_name": None,
            "actions": {**NOTHING, "load": True},
            "incoming_pending": 0,
        },
        "add_expense": False,
    }


def test_the_owner_hub(client, db, driver, big):
    s = trip(db, driver, bottles=5)

    hub = _hub(client, driver)

    assert set(hub) == {"trip", "add_expense"}
    t = hub["trip"]
    assert set(t) == {"role", "session", "owner_name", "actions", "incoming_pending"}
    assert (t["role"], t["owner_name"], t["incoming_pending"]) == ("owner", None, 0)
    assert t["actions"] == {
        "load": False,
        "close": True,
        "hand_over": True,
        "invite": True,
        "join": False,
        "leave": False,
    }
    assert t["session"]["id"] == s.id
    assert [(line["product_id"], line["loaded"], line["on_board"]) for line in t["session"]["lines"]] == [
        (big.id, 5, 5)
    ]
    # The session is the very payload the trip screen reads.
    assert t["session"] == client.get(CURRENT, headers=staff_headers(driver)).get_json()["data"]


def test_hand_over_is_off_with_nothing_transferable(client, db, driver, big):
    s = trip(db, driver, bottles=5)
    s.bottles_delivered = 5
    db.session.commit()

    actions = _hub(client, driver)["trip"]["actions"]

    assert actions == {**NOTHING, "close": True, "invite": True}


def test_the_co_driver_hub(client, db, driver, owner, big):
    s = trip(db, owner, bottles=5)
    member(db, s, driver)

    t = _hub(client, driver)["trip"]

    assert (t["role"], t["owner_name"], t["session"]["id"]) == ("co_driver", "Olim", s.id)
    assert t["actions"] == {**NOTHING, "leave": True}


def test_join_needs_an_open_trip_of_another_driver(client, db, driver, owner, big):
    trip(db, owner, bottles=5, status=DriverBottleSessionStatus.CLOSED)
    assert _hub(client, driver)["trip"]["actions"] == {**NOTHING, "load": True}

    trip(db, owner, bottles=5)

    assert _hub(client, driver)["trip"]["actions"] == {**NOTHING, "load": True, "join": True}


def test_incoming_pending_counts_transfers_to_me(client, db, enqueued, driver, owner, sender, receiver, big):
    trip(db, sender, bottles=5)
    trip(db, owner, bottles=5)
    trip(db, receiver, bottles=5)
    _send(client, sender, driver, big, 2)
    _send(client, owner, driver, big, 3)
    _send(client, receiver, owner, big, 1)  # to someone else

    assert _hub(client, driver)["trip"]["incoming_pending"] == 2
    assert _hub(client, owner)["trip"]["incoming_pending"] == 1


def test_the_hub_after_the_owner_closes_reads_none_for_the_co_driver(client, db, enqueued, slack, driver, owner, big):
    s = trip(db, owner, bottles=5)
    member(db, s, driver)
    assert _hub(client, driver)["trip"]["role"] == "co_driver"

    r = client.post(CLOSE, json={"lines": [{"product_id": big.id, "quantity": 5}]}, headers=staff_headers(owner))
    assert r.status_code == 200, r.get_data(as_text=True)

    t = _hub(client, driver)["trip"]
    assert (t["role"], t["session"], t["owner_name"]) == ("none", None, None)
    assert t["actions"] == {**NOTHING, "load": True}


def test_the_hub_is_for_drivers_only(client, db, operator_auth_headers):
    r = client.get(HUB, headers=operator_auth_headers)

    assert (r.status_code, r.get_json()["error_code"]) == (403, "STAFF_NO_ROLE")


# --------------------------------------------------------------------------- #
# add_expense: the two refusals of the claim's submit, read ahead
# --------------------------------------------------------------------------- #


def test_add_expense_is_off_without_a_cash_trip(app, client, db, second_delivery_driver):
    driver = second_delivery_driver

    assert _hub(client, driver)["add_expense"] is False
    status, body = claim(client, app, driver, 1000)
    assert (status, body["error_code"]) == (409, "DRIVER_EXPENSE_NO_ACTIVE_TRIP")


def test_add_expense_follows_trip_cash(client, db, enqueued, admin_claim_headers, sample_user, second_delivery_driver):
    driver = second_delivery_driver
    collect_on_trip(client, admin_claim_headers, sample_user.id, driver.id, 420000)

    assert _hub(client, driver)["add_expense"] is True


def test_add_expense_is_off_once_the_trip_cash_is_claimed(
    app, client, db, enqueued, admin_claim_headers, sample_user, second_delivery_driver
):
    driver = second_delivery_driver
    collect_on_trip(client, admin_claim_headers, sample_user.id, driver.id, 420000)
    assert claim(client, app, driver, 420000)[0] == 201

    assert _hub(client, driver)["add_expense"] is False
    status, body = claim(client, app, driver, 1000)
    assert (status, body["error_code"]) == (409, "DRIVER_EXPENSE_ABOVE_CASH_HELD")
