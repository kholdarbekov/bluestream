"""The empties belong to the returnable line (spec 2026-11-25 §16.1 R2, §16.2).

A trip's empties ride on its returnable line as `empties` (`{collected, transferred_in, transferred_out, on_board,
transferable}`); every other line carries `empties: null`, and the session payload has no top-level `empties` key.
The old keys (`empties_on_board`, `transferable_empties`, `units`) stay for the old bot. A transfer's `full` line
carries its empties as `empties: {declared, confirmed, resolved, asked}`; the `kind: "empty"` entry stays beside it as
the alias the old bot reads. Slack prints the empties on their product: `5 × 19 Litr suv + 3 empty`.

Driven through the routes the staff bot calls, with the bodies it sends; only the Celery publish (`enqueued`) and the
Slack post (`slack`) are recorded.
"""

from datetime import datetime

import pytest

from business_app.models.bottle import DriverBottleSession, DriverBottleTransfer
from business_app.serializers.bottle_serializers import trip_lines_payload
from business_app.services.bottle_tracking_service import BottleTrackingService
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    TASHKENT,
    big,
    co_driver,
    dispute_alert,
    driver,
    member,
    owner,
    posted_alert,
    pushes,
    receiver,
    sender,
    slack,
    small,
    staff_headers,
    trip,
)

pytestmark = pytest.mark.integration

CURRENT = "/api/v1/staff/bottles/session/current"
MEMBERSHIP = "/api/v1/staff/bottles/session/membership"
JOINABLE = "/api/v1/staff/bottles/sessions/joinable"
LOAD_SCREEN = "/api/v1/staff/bottles/session/load-screen"
TRANSFERS = "/api/v1/staff/bottles/transfers"
PENDING = TRANSFERS + "/pending"
CONFIRM = TRANSFERS + "/{}/confirm"

LINE_KEYS = [
    "product_id",
    "product_name",
    "returnable",
    "loaded",
    "delivered",
    "transferred_in",
    "transferred_out",
    "on_board",
    "transferable",
    "free",
    "asked_at_close",
    "empties",
    "returned",
    "discrepancy",
]


def _ok(response, status=200):
    assert response.status_code == status, response.get_data(as_text=True)
    return response.get_json()["data"]


def _send(client, giver, body):
    return _ok(client.post(TRANSFERS, json=body, headers=staff_headers(giver)), 201)


def _count(client, taker, transfer_id, body):
    return _ok(client.post(CONFIRM.format(transfer_id), json=body, headers=staff_headers(taker)))


# --------------------------------------------------------------------------- #
# The session payloads
# --------------------------------------------------------------------------- #


def test_the_session_nests_empties_in_the_returnable_line(client, db, driver, big, small):
    s = trip(db, driver, bottles=40, units={small.id: 12}, collected=18)

    data = _ok(client.get(CURRENT, headers=staff_headers(driver)))

    assert "empties" not in data
    assert data["lines"][0]["empties"] == {
        "collected": 18,
        "transferred_in": 0,
        "transferred_out": 0,
        "on_board": 18,
        "transferable": 18,
    }
    assert data["lines"][1]["empties"] is None
    # The wire sorts keys (Flask's JSON provider), so the spec's key order is the serializer's own.
    assert [sorted(line) for line in data["lines"]] == [sorted(LINE_KEYS), sorted(LINE_KEYS)]
    assert [list(line) for line in trip_lines_payload(BottleTrackingService().trip_lines(s))["lines"]] == [
        LINE_KEYS,
        LINE_KEYS,
    ]
    assert [line["asked_at_close"] for line in data["lines"]] == [True, True]  # both loaded
    assert (data["empties_on_board"], data["transferable_empties"]) == (18, 18)  # HEAD keys kept
    # The old `units` key keeps its HEAD shape: no `returnable`, `asked_at_close` or `empties`.
    assert sorted(data["units"][0]) == sorted(set(LINE_KEYS) - {"returnable", "asked_at_close", "empties"})


def test_joinable_membership_and_the_load_refusal_nest_the_same_way(client, db, owner, co_driver, driver, big, small):
    s = trip(db, owner, bottles=20, units={small.id: 9}, collected=4)
    expected = _ok(client.get(CURRENT, headers=staff_headers(owner)))["lines"]
    assert [(line["product_id"], line["empties"]) for line in expected] == [
        (big.id, {"collected": 4, "transferred_in": 0, "transferred_out": 0, "on_board": 4, "transferable": 4}),
        (small.id, None),
    ]

    (listed,) = _ok(client.get(JOINABLE, headers=staff_headers(driver)))
    assert listed["session_id"] == s.id
    assert "empties" not in listed
    assert listed["lines"] == expected

    member(db, s, co_driver)
    info = _ok(client.get(MEMBERSHIP, headers=staff_headers(co_driver)))
    assert "empties" not in info
    assert info["lines"] == expected

    refusal = _ok(client.get(LOAD_SCREEN, headers=staff_headers(co_driver)))["refusal"]
    assert (refusal["error_code"], refusal["session_id"]) == ("BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE", s.id)
    assert refusal["lines"] == expected


# --------------------------------------------------------------------------- #
# The transfer lines
# --------------------------------------------------------------------------- #


def test_the_transfer_full_line_carries_its_empties_and_the_alias_stays(
    client, db, enqueued, sender, receiver, big, small
):
    """Aziz (10 x 19 L, 8 x 10 L, 18 empties) sends Bobur 5 x 19 L, 3 empties and 2 x 10 L with the new body. The
    send's answer, Bobur's inbox and the push carry the same lines; Bobur's count fills the empties' `confirmed`."""
    trip(db, sender, bottles=10, units={small.id: 8}, collected=18)
    trip(db, receiver, bottles=2)

    sent = _send(
        client,
        sender,
        {
            "receiver_driver_id": receiver.id,
            "lines": [{"product_id": big.id, "quantity": 5}, {"product_id": small.id, "quantity": 2}],
            "empty_quantity": 3,
        },
    )

    expected = [
        {
            "kind": "full",
            "product_id": big.id,
            "product_name": "19 Litr suv",
            "returnable": True,
            "declared": 5,
            "confirmed": None,
            "resolved": None,
            "asked": True,
            "empties": {"declared": 3, "confirmed": None, "resolved": None, "asked": True},
        },
        {
            "kind": "empty",
            "product_id": None,
            "product_name": None,
            "returnable": True,
            "declared": 3,
            "confirmed": None,
            "resolved": None,
            "asked": True,
        },
        {
            "kind": "product",
            "product_id": small.id,
            "product_name": "10 Litr suv",
            "returnable": False,
            "declared": 2,
            "confirmed": None,
            "resolved": None,
            "asked": True,
            "empties": None,
        },
    ]
    assert sent["lines"] == expected
    [row] = _ok(client.get(PENDING, headers=staff_headers(receiver)))
    assert row["lines"] == expected
    [push] = pushes(enqueued)
    assert (push[1], push[2]["lines"]) == ("transfer_received", expected)

    counted = _count(
        client,
        receiver,
        sent["id"],
        {
            "lines": [{"product_id": big.id, "quantity": 5}, {"product_id": small.id, "quantity": 2}],
            "confirmed_empty": 3,
        },
    )

    assert counted["status"] == "confirmed"
    full, empty = counted["lines"][:2]
    assert full["empties"] == {"declared": 3, "confirmed": 3, "resolved": None, "asked": True}
    assert (empty["kind"], empty["declared"], empty["confirmed"], empty["asked"]) == ("empty", 3, 3, True)


def test_an_empties_only_transfer_asks_only_the_empties_line(client, db, enqueued, sender, receiver, big):
    """Aziz (10 x 19 L, 6 empties) hands Bobur 5 empties and no full bottle (Review Focus 3): only the empties are
    asked, and Bobur's count `{"lines": [], "confirmed_empty": 5}` confirms. Bobur's trip then nests them."""
    trip(db, sender, bottles=10, collected=6)
    trip(db, receiver, bottles=2)

    sent = _send(client, sender, {"receiver_driver_id": receiver.id, "lines": [], "empty_quantity": 5})

    full = sent["lines"][0]
    assert (full["kind"], full["declared"], full["asked"]) == ("full", 0, False)
    assert full["empties"] == {"declared": 5, "confirmed": None, "resolved": None, "asked": True}
    assert [(line["kind"], line["declared"], line["asked"]) for line in sent["lines"]] == [
        ("full", 0, False),
        ("empty", 5, True),
    ]

    counted = _count(client, receiver, sent["id"], {"lines": [], "confirmed_empty": 5})

    assert counted["status"] == "confirmed"
    assert counted["lines"][0]["empties"] == {"declared": 5, "confirmed": 5, "resolved": None, "asked": True}
    landing = _ok(client.get(CURRENT, headers=staff_headers(receiver)))
    assert [(line["product_id"], line["on_board"], line["empties"]) for line in landing["lines"]] == [
        (big.id, 2, {"collected": 0, "transferred_in": 5, "transferred_out": 0, "on_board": 5, "transferable": 5}),
    ]
    db.session.expire_all()
    assert db.session.get(DriverBottleSession, landing["id"]).empties_transferred_in == 5


# --------------------------------------------------------------------------- #
# Slack
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "counted_full, counted_empty, counted, difference",
    [
        (4, 3, "4 × 19 Litr suv + 3 empty + 2 × 10 Litr suv", "19 Litr suv -1, 10 Litr suv 0"),
        (5, 2, "5 × 19 Litr suv + 2 empty + 2 × 10 Litr suv", "19 Litr suv 0, empties -1, 10 Litr suv 0"),
    ],
    ids=["full-short", "empties-short"],
)
def test_slack_puts_the_empties_on_their_product(
    client, db, enqueued, slack, sender, receiver, big, small, counted_full, counted_empty, counted, difference
):
    """Aziz sends 5 x 19 L, 3 empties and 2 x 10 L; Bobur counts one short. The empties print on their product, and a
    difference of 0 empties is left out, as no `empty` entry prints on its own."""
    trip(db, sender, bottles=10, units={small.id: 8}, collected=18)
    trip(db, receiver, bottles=2)
    sent = _send(
        client,
        sender,
        {
            "receiver_driver_id": receiver.id,
            "lines": [{"product_id": big.id, "quantity": 5}, {"product_id": small.id, "quantity": 2}],
            "empty_quantity": 3,
        },
    )

    before = datetime.now(TASHKENT)
    data = _count(
        client,
        receiver,
        sent["id"],
        {
            "lines": [{"product_id": big.id, "quantity": counted_full}, {"product_id": small.id, "quantity": 2}],
            "confirmed_empty": counted_empty,
        },
    )
    after = datetime.now(TASHKENT)

    assert data["status"] == "disputed"
    text, stamp = posted_alert(slack, before, after)
    assert text == dispute_alert(
        db.session.get(DriverBottleTransfer, sent["id"]).transfer_ref,
        sender="Aziz",
        receiver="Bobur",
        declared="5 × 19 Litr suv + 3 empty + 2 × 10 Litr suv",
        counted=counted,
        difference=difference,
        stamp=stamp,
    )


def test_slack_leaves_out_empties_never_sent(client, db, enqueued, slack, sender, receiver, big, small):
    """A 10 L-only send: the returnable line prints at 0 with no empties after it."""
    trip(db, sender, units={small.id: 8})
    trip(db, receiver, bottles=2)
    body = {"receiver_driver_id": receiver.id, "lines": [{"product_id": small.id, "quantity": 3}]}
    sent = _send(client, sender, body)

    before = datetime.now(TASHKENT)
    data = _count(client, receiver, sent["id"], {"lines": [{"product_id": small.id, "quantity": 2}]})
    after = datetime.now(TASHKENT)

    assert data["status"] == "disputed"
    text, stamp = posted_alert(slack, before, after)
    assert text == dispute_alert(
        db.session.get(DriverBottleTransfer, sent["id"]).transfer_ref,
        sender="Aziz",
        receiver="Bobur",
        declared="0 × 19 Litr suv + 3 × 10 Litr suv",
        counted="0 × 19 Litr suv + 2 × 10 Litr suv",
        difference="19 Litr suv 0, 10 Litr suv -1",
        stamp=stamp,
    )
