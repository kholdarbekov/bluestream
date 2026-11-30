"""Every session payload publishes the trip's lines (spec 2026-11-25 §6.2-§6.3, §16), on the routes the apps call.

`lines` is the returnable line first (named by `BottleTrackingService.returnable_line_head`), present when any of its
full or empties tallies, or a closed trip's combined return or discrepancy, is not 0, then one line per one-way unit
row. `empties` rides on the returnable line (null on every other line; no top-level key). Once the trip is closed,
the returnable line's `returned` and `discrepancy` are the one combined count of full bottles and empties and its one
discrepancy. The old keys (`bottles_loaded`, `units`, `current_inventory`, ...) stay beside them for the old bot.
"""

from datetime import datetime, timezone

import pytest

from business_app.models.translation import Translation
from business_app.services.bottle_tracking_service import BottleTrackingService, ReturnableLineHead
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared.enums import DriverBottleSessionStatus
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    big,
    co_driver,
    driver,
    member,
    nineteen,
    owner,
    small,
    staff_headers,
    trip,
)

pytestmark = pytest.mark.integration

CURRENT = "/api/v1/staff/bottles/session/current"
MEMBERSHIP = "/api/v1/staff/bottles/session/membership"
JOINABLE = "/api/v1/staff/bottles/sessions/joinable"
MY_SESSIONS = "/api/v1/staff/bottles/sessions"
ADMIN_SESSIONS = "/api/v1/admin/bottles/sessions"
GENERIC_NAME_KEY = "bottle.trip.returnable_line_name"


def _ok(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def _current(client, driver):
    return _ok(client.get(CURRENT, headers=staff_headers(driver)))


def _close(db, session, *, delivered=0, returned=0):
    """Setup: a closed trip that returned `returned` (the one combined count of full bottles and empties).
    `compute_discrepancy` is the production formula."""
    session.status = DriverBottleSessionStatus.CLOSED
    session.closed_at = datetime.now(timezone.utc)
    session.closed_by_user_id = session.driver_user_id
    session.bottles_delivered = delivered
    session.bottles_returned_to_warehouse = returned
    session.compute_discrepancy()
    for line in session.unit_lines:
        line.returned = line.on_board
        line.compute_discrepancy()
    db.session.commit()


def _returns(data):
    return [(line["product_id"], line["on_board"], line["returned"], line["discrepancy"]) for line in data["lines"]]


def _seed_generic_name(db):
    for language, value in BACKEND_TRANSLATIONS[GENERIC_NAME_KEY].items():
        db.session.add(Translation(key=GENERIC_NAME_KEY, language=language, value=value, category="bottle"))
    db.session.commit()


def test_a_mixed_open_trip_publishes_two_named_lines_and_empties(client, db, driver, big, small):
    trip(db, driver, bottles=40, units={small.id: 12}, collected=18)

    data = _current(client, driver)

    assert data["lines"] == [
        {
            "product_id": big.id,
            "product_name": "19 Litr suv",
            "returnable": True,
            "loaded": 40,
            "delivered": 0,
            "transferred_in": 0,
            "transferred_out": 0,
            "on_board": 40,
            "transferable": 40,
            "free": 40,
            "asked_at_close": True,
            "empties": {"collected": 18, "transferred_in": 0, "transferred_out": 0, "on_board": 18, "transferable": 18},
            "returned": None,
            "discrepancy": None,
        },
        {
            "product_id": small.id,
            "product_name": "10 Litr suv",
            "returnable": False,
            "loaded": 12,
            "delivered": 0,
            "transferred_in": 0,
            "transferred_out": 0,
            "on_board": 12,
            "transferable": 12,
            "free": 12,
            "asked_at_close": True,
            "empties": None,
            "returned": None,
            "discrepancy": None,
        },
    ]
    assert "empties" not in data and "combined_return" not in data
    # The old keys stay for the old bot.
    assert (data["bottles_loaded"], data["units"][0]["loaded"], data["current_inventory"]) == (40, 12, 58)
    assert data["units"] == [
        {
            "product_id": small.id,
            "product_name": "10 Litr suv",
            "loaded": 12,
            "delivered": 0,
            "transferred_in": 0,
            "transferred_out": 0,
            "on_board": 12,
            "transferable": 12,
            "free": 12,
            "returned": None,
            "discrepancy": None,
        }
    ]


def test_a_ten_litre_only_trip_has_no_returnable_line_and_no_empties(client, db, driver, big, small):
    trip(db, driver, units={small.id: 6})

    data = _current(client, driver)

    assert [(line["product_id"], line["returnable"], line["loaded"]) for line in data["lines"]] == [
        (small.id, False, 6)
    ]
    assert [line["empties"] for line in data["lines"]] == [None]
    assert "empties" not in data and "combined_return" not in data


def test_a_ten_litre_only_trip_that_collected_empties_has_the_returnable_line(client, db, driver, big, small):
    """The empties belong to the returnable product (spec §16.1 R2): the line shows with nothing loaded, and the
    empties block rides on it."""
    trip(db, driver, units={small.id: 6}, collected=3)

    data = _current(client, driver)

    assert data["lines"][0] == {
        "product_id": big.id,
        "product_name": "19 Litr suv",
        "returnable": True,
        "loaded": 0,
        "delivered": 0,
        "transferred_in": 0,
        "transferred_out": 0,
        "on_board": 0,
        "transferable": 0,
        "free": 0,
        "asked_at_close": True,
        "empties": {"collected": 3, "transferred_in": 0, "transferred_out": 0, "on_board": 3, "transferable": 3},
        "returned": None,
        "discrepancy": None,
    }
    assert [line["product_id"] for line in data["lines"]] == [big.id, small.id]
    assert "empties" not in data


def test_a_closed_trip_publishes_the_combined_figures_on_the_returnable_line(
    client, db, driver, big, small, admin_claim_headers
):
    s = trip(db, driver, bottles=40, units={small.id: 12}, collected=18)
    _close(db, s, delivered=30, returned=27)

    data = _ok(client.get(f"{ADMIN_SESSIONS}/{s.id}", headers=admin_claim_headers))

    assert _returns(data) == [
        (big.id, 10, 27, 1),  # 10 full and 18 empties on board, 27 back
        (small.id, 12, 12, 0),
    ]
    assert [line["empties"] for line in data["lines"]] == [
        {"collected": 18, "transferred_in": 0, "transferred_out": 0, "on_board": 18, "transferable": 18},
        None,
    ]
    assert "empties" not in data and "combined_return" not in data
    assert (data["bottles_returned_to_warehouse"], data["discrepancy"]) == (27, 1)


def test_a_closed_ten_litre_only_trip_has_no_returnable_line(client, db, driver, big, small, admin_claim_headers):
    s = trip(db, driver, units={small.id: 6})
    _close(db, s, returned=0)

    data = _ok(client.get(f"{ADMIN_SESSIONS}/{s.id}", headers=admin_claim_headers))

    assert [(line["product_id"], line["empties"]) for line in data["lines"]] == [(small.id, None)]
    assert (data["bottles_returned_to_warehouse"], data["discrepancy"]) == (0, 0)


def test_a_closed_ten_litre_only_trip_with_a_lone_combined_loss_shows_the_returnable_line(
    client, db, driver, big, small, admin_claim_headers
):
    """2 typed back on the returnable line of a trip that carried none: the return and its discrepancy say
    something, so the line shows them (one presence rule), with its empties block at 0."""
    s = trip(db, driver, units={small.id: 6})
    _close(db, s, returned=2)

    data = _ok(client.get(f"{ADMIN_SESSIONS}/{s.id}", headers=admin_claim_headers))

    assert _returns(data) == [
        (big.id, 0, 2, -2),
        (small.id, 6, 6, 0),
    ]
    assert data["lines"][0]["empties"]["on_board"] == 0


def test_joinable_and_membership_carry_the_owner_lines(client, db, owner, co_driver, driver, big, small):
    s = trip(db, owner, bottles=20, units={small.id: 9}, collected=4)
    expected = _current(client, owner)
    assert [line["product_id"] for line in expected["lines"]] == [big.id, small.id]

    (listed,) = _ok(client.get(JOINABLE, headers=staff_headers(driver)))
    assert listed["session_id"] == s.id
    assert listed["lines"] == expected["lines"]

    member(db, s, co_driver)
    info = _ok(client.get(MEMBERSHIP, headers=staff_headers(co_driver)))
    assert info["lines"] == expected["lines"]


def test_the_admin_session_detail_carries_the_lines(client, db, driver, big, small, admin_claim_headers):
    s = trip(db, driver, bottles=5, units={small.id: 6})

    data = _ok(client.get(f"{ADMIN_SESSIONS}/{s.id}", headers=admin_claim_headers))

    assert [(line["product_name"], line["returnable"], line["loaded"], line["free"]) for line in data["lines"]] == [
        ("19 Litr suv", True, 5, 5),
        ("10 Litr suv", False, 6, 6),
    ]
    assert [line["empties"] for line in data["lines"]] == [
        {"collected": 0, "transferred_in": 0, "transferred_out": 0, "on_board": 0, "transferable": 0},
        None,
    ]


def test_the_session_lists_carry_the_lines(client, db, driver, big, small, admin_claim_headers):
    s = trip(db, driver, bottles=5, units={small.id: 6})
    expected = [(big.id, "19 Litr suv", 5), (small.id, "10 Litr suv", 6)]

    listing = _ok(client.get(ADMIN_SESSIONS, headers=admin_claim_headers))
    (row,) = [r for r in listing["items"] if r["id"] == s.id]
    assert [(line["product_id"], line["product_name"], line["on_board"]) for line in row["lines"]] == expected

    mine = _ok(client.get(MY_SESSIONS, headers=staff_headers(driver)))
    (row,) = [r for r in mine["items"] if r["id"] == s.id]
    assert [(line["product_id"], line["product_name"], line["on_board"]) for line in row["lines"]] == expected


def test_two_returnable_products_share_one_generic_line(client, db, driver, big, small, sample_category):
    _seed_generic_name(db)
    second = nineteen(db, sample_category)
    trip(db, driver, bottles=7)

    data = _current(client, driver)

    assert [(line["product_id"], line["product_name"], line["returnable"]) for line in data["lines"]] == [
        (big.id, "Idishli suv", True)
    ]
    # The lowest ACTIVE id names the line; with none active, the lowest id.
    big.is_active = False
    db.session.commit()
    assert BottleTrackingService.returnable_line_head() == ReturnableLineHead(second.id, "Idishli suv")
    second.is_active = False
    db.session.commit()
    assert BottleTrackingService.returnable_line_head() == ReturnableLineHead(big.id, "Idishli suv")


def test_an_inactive_lone_returnable_product_still_names_the_line(db, big):
    big.is_active = False
    db.session.commit()

    assert BottleTrackingService.returnable_line_head() == ReturnableLineHead(big.id, "19 Litr suv")


def test_no_returnable_product_gives_a_head_without_an_id(client, db, driver, big):
    _seed_generic_name(db)
    big.tracks_returnable_bottles = False
    big.returnable_bottles_per_unit = 0
    db.session.commit()

    assert BottleTrackingService.returnable_line_head() == ReturnableLineHead(None, "Idishli suv")

    trip(db, driver, bottles=3)
    data = _current(client, driver)
    assert [(line["product_id"], line["product_name"], line["loaded"]) for line in data["lines"]] == [
        (None, "Idishli suv", 3)
    ]


def test_an_unseeded_generic_name_reads_the_seeded_english_not_the_key(client, db, driver, big):
    """The deploy runs the backend before the seeds (spec §8 / B30): until the key's row exists the generic line name
    is its seeded en, never the raw key on a driver's screen."""
    big.tracks_returnable_bottles = False
    big.returnable_bottles_per_unit = 0
    db.session.commit()
    trip(db, driver, bottles=3)

    data = _current(client, driver)

    assert [(line["product_id"], line["product_name"], line["loaded"]) for line in data["lines"]] == [
        (None, "Water in returnable bottles", 3)
    ]
    assert BACKEND_TRANSLATIONS[GENERIC_NAME_KEY]["en"] == "Water in returnable bottles"
