"""The Load screen publishes the trip's lines, and the open takes them (spec 2026-11-25 §6.4, §7.1 Load).

Driven through the routes the staff bot calls: `GET /staff/bottles/session/load-screen` gives `lines` (the returnable
line first, named by `BottleTrackingService.returnable_line_head`, then each product the trip counts), and
`POST /staff/bottles/session/open` takes `{"lines": [{product_id, quantity}]}`. The returnable product's line maps onto
the bottle columns, every other line onto its unit row. The old body (`bottles_loaded` plus `units`) still opens, and a
body that mixes the two shapes is refused. Only the Celery publish is recorded (`enqueued`).
"""

import pytest
from pydantic import ValidationError as PydanticValidationError

from business_app.models.bottle import DriverBottleSession
from business_app.serializers.bottle_serializers import DriverBottleSessionOpenRequest
from shared.staff_constants import MAX_BOTTLES_PER_SESSION
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    big,
    co_driver,
    driver,
    member,
    nineteen,
    owner,
    reoffers,
    small,
    staff_headers,
    ten_litre,
    trip,
)

pytestmark = pytest.mark.integration

OPEN = "/api/v1/staff/bottles/session/open"
LOAD_SCREEN = "/api/v1/staff/bottles/session/load-screen"
MIXED = "Send lines, or the old fields, never both"


def _trips_of(driver):
    return DriverBottleSession.query.filter_by(driver_user_id=driver.id).count()


def _open(client, driver, body):
    return client.post(OPEN, json=body, headers=staff_headers(driver))


def _loaded(data):
    """Each line of the session payload as (product_id, returnable, loaded)."""
    return [(line["product_id"], line["returnable"], line["loaded"]) for line in data["lines"]]


# --------------------------------------------------------------------------- #
# The Load screen
# --------------------------------------------------------------------------- #


def test_the_load_screen_lists_the_returnable_line_first(client, db, driver, big, small):
    data = client.get(LOAD_SCREEN, headers=staff_headers(driver)).get_json()["data"]

    assert data["lines"] == [
        {"product_id": big.id, "product_name": "19 Litr suv", "returnable": True},
        {"product_id": small.id, "product_name": "10 Litr suv", "returnable": False},
    ]
    assert data["products"] == [{"product_id": small.id, "product_name": "10 Litr suv"}]  # kept for the old bot
    assert (data["refusal"], data["open_session"]) == (None, None)


def test_no_returnable_product_hides_the_line_on_the_load_screen(client, db, driver, small):
    data = client.get(LOAD_SCREEN, headers=staff_headers(driver)).get_json()["data"]

    assert data["lines"] == [{"product_id": small.id, "product_name": "10 Litr suv", "returnable": False}]


def test_a_co_drivers_refusal_carries_the_owner_lines(client, db, owner, co_driver, big, small):
    s = trip(db, owner, bottles=40, units={small.id: 12})
    member(db, s, co_driver)

    refusal = client.get(LOAD_SCREEN, headers=staff_headers(co_driver)).get_json()["data"]["refusal"]

    assert (refusal["error_code"], refusal["session_id"]) == ("BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE", s.id)
    assert refusal["lines"] == [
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
            "empties": {"collected": 0, "transferred_in": 0, "transferred_out": 0, "on_board": 0, "transferable": 0},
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
    assert (refusal["bottles_on_board"], [u["product_id"] for u in refusal["units"]]) == (40, [small.id])  # kept


# --------------------------------------------------------------------------- #
# The open with `lines`
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "lines,bottles,ten",
    [("nineteen", 40, 0), ("ten", 0, 12), ("both", 40, 12)],
)
def test_lines_open_any_mix(client, db, driver, big, small, enqueued, lines, bottles, ten):  # noqa: F811
    body_lines = {
        "nineteen": [{"product_id": big.id, "quantity": 40}],
        "ten": [{"product_id": small.id, "quantity": 12}],
        "both": [{"product_id": big.id, "quantity": 40}, {"product_id": small.id, "quantity": 12}],
    }[lines]

    r = _open(client, driver, {"lines": body_lines})

    assert r.status_code == 201, r.get_data(as_text=True)
    data = r.get_json()["data"]
    assert (data["bottles_loaded"], [(u["product_id"], u["loaded"]) for u in data["units"]]) == (
        bottles,
        [(small.id, ten)],
    )
    expected = {
        "nineteen": [(big.id, True, 40)],  # a product the trip never carried has no line (spec §13 #2)
        "ten": [(small.id, False, 12)],
        "both": [(big.id, True, 40), (small.id, False, 12)],
    }[lines]
    assert _loaded(data) == expected
    assert reoffers(enqueued) == 1


CLOSE = "/api/v1/staff/bottles/session/close"
CURRENT = "/api/v1/staff/bottles/session/current"


@pytest.mark.parametrize(
    "body_lines",
    ["nineteen-only", "ten-at-zero"],
)
def test_a_nineteen_only_load_shows_no_ten_litre_line_and_closes_without_it(
    client, db, driver, big, small, enqueued, body_lines  # noqa: F811
):
    """Spec §13 #2: an only-18.9 L load has no 10 L line anywhere, and Close asks the 18.9 L line alone. The old
    `units` key still lists every counted product, so the running bot's close (every unit row) keeps working."""
    lines = [{"product_id": big.id, "quantity": 40}]
    if body_lines == "ten-at-zero":
        lines.append({"product_id": small.id, "quantity": 0})

    opened = _open(client, driver, {"lines": lines})
    assert opened.status_code == 201, opened.get_data(as_text=True)
    current = client.get(CURRENT, headers=staff_headers(driver)).get_json()["data"]
    assert _loaded(current) == [(big.id, True, 40)]
    assert [(u["product_id"], u["loaded"]) for u in current["units"]] == [(small.id, 0)]  # the old bot's key

    closed = client.post(
        CLOSE, json={"lines": [{"product_id": big.id, "quantity": 40}]}, headers=staff_headers(driver)
    )

    assert closed.status_code == 200, closed.get_data(as_text=True)
    data = closed.get_json()["data"]
    assert [(line["product_id"], line["returned"], line["discrepancy"]) for line in data["lines"]] == [
        (big.id, 40, 0)
    ]
    assert (data["bottles_returned_to_warehouse"], data["discrepancy"]) == (40, 0)


def test_a_return_for_a_product_the_trip_never_carried_is_refused_above_zero(client, db, driver, big, small):
    """The write guard matches the read side: a product with no published line takes a 0 and refuses anything more."""
    assert _open(client, driver, {"lines": [{"product_id": big.id, "quantity": 40}]}).status_code == 201

    r = client.post(
        CLOSE,
        json={"lines": [{"product_id": big.id, "quantity": 40}, {"product_id": small.id, "quantity": 3}]},
        headers=staff_headers(driver),
    )

    assert r.status_code == 400, r.get_data(as_text=True)
    assert (r.get_json()["error_code"], r.get_json()["details"]["product_id"]) == ("TRIP_UNIT_NOT_COUNTED", small.id)


def test_the_old_bots_close_of_a_nineteen_only_trip_still_answers_every_unit_row(client, db, driver, big, small):
    """The running bot reads `units` and sends a number for each: its legacy close is unchanged."""
    assert _open(client, driver, {"bottles_loaded": 40, "units": []}).status_code == 201

    r = client.post(
        CLOSE,
        json={"bottles_returned_to_warehouse": 40, "units_returned": [{"product_id": small.id, "quantity": 0}]},
        headers=staff_headers(driver),
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _loaded(r.get_json()["data"]) == [(big.id, True, 40)]


@pytest.mark.parametrize(
    "zeros",
    [[("big", 0), ("small", 0)], []],
    ids=["every-line-0", "no-lines"],
)
def test_an_all_zero_lines_load_is_refused(client, db, driver, big, small, zeros):
    products = {"big": big, "small": small}
    body = {"lines": [{"product_id": products[name].id, "quantity": quantity} for name, quantity in zeros]}

    r = _open(client, driver, body)

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["error_code"] == "BOTTLE_SESSION_EMPTY_LOAD"
    assert _trips_of(driver) == 0


@pytest.mark.parametrize("old_field", ["bottles_loaded", "units"])
def test_lines_and_bottles_loaded_together_are_refused(client, db, driver, big, small, old_field):
    old = {"bottles_loaded": 5, "units": [{"product_id": small.id, "quantity": 3}]}[old_field]
    body = {"lines": [{"product_id": big.id, "quantity": 40}], old_field: old}

    r = _open(client, driver, body)

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["errors"] == [MIXED]
    with pytest.raises(PydanticValidationError) as refused:
        DriverBottleSessionOpenRequest(**body)
    assert [(e["type"], e["msg"]) for e in refused.value.errors()] == [("trip_lines_mixed", MIXED)]
    assert _trips_of(driver) == 0


def test_lines_beside_an_empty_units_list_open(client, db, driver, big, small):
    """An old list field counts as sent only when it is not empty: `units: []` beside `lines` is the new shape."""
    r = _open(client, driver, {"lines": [{"product_id": big.id, "quantity": 40}], "units": []})

    assert r.status_code == 201, r.get_data(as_text=True)
    assert _loaded(r.get_json()["data"]) == [(big.id, True, 40)]


def test_two_returnable_ids_in_one_load_are_refused(client, db, driver, big, small, sample_category):
    other = nineteen(db, sample_category)

    r = _open(
        client,
        driver,
        {"lines": [{"product_id": big.id, "quantity": 10}, {"product_id": other.id, "quantity": 5}]},
    )

    assert r.status_code == 400, r.get_data(as_text=True)
    body = r.get_json()
    assert (body["error_code"], body["details"]) == (
        "TRIP_LINE_DUPLICATE",
        {"product_ids": [big.id, other.id], "validation_errors": []},
    )
    assert _trips_of(driver) == 0


def test_either_returnable_id_alone_books_the_bottle_columns(client, db, driver, big, small, sample_category):
    other = nineteen(db, sample_category)

    r = _open(client, driver, {"lines": [{"product_id": other.id, "quantity": 7}]})

    assert r.status_code == 201, r.get_data(as_text=True)
    assert r.get_json()["data"]["bottles_loaded"] == 7


def test_a_lines_product_the_trip_does_not_count_is_refused(client, db, driver, big, small, sample_category):
    unticked = ten_litre(db, sample_category, counted=False)

    r = _open(
        client,
        driver,
        {"lines": [{"product_id": big.id, "quantity": 10}, {"product_id": unticked.id, "quantity": 3}]},
    )

    assert r.status_code == 400, r.get_data(as_text=True)
    body = r.get_json()
    assert (body["error_code"], body["details"]) == (
        "TRIP_UNIT_NOT_COUNTED",
        {"product_id": unticked.id, "validation_errors": []},
    )
    assert _trips_of(driver) == 0


@pytest.mark.parametrize("which", ["big", "small"])
def test_a_line_over_the_load_ceiling_is_refused(client, db, driver, big, small, which):
    product = {"big": big, "small": small}[which]

    r = _open(client, driver, {"lines": [{"product_id": product.id, "quantity": MAX_BOTTLES_PER_SESSION + 1}]})

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["errors"] == [
        f"lines -> 0 -> quantity: Input should be less than or equal to {MAX_BOTTLES_PER_SESSION}"
    ]
    assert _trips_of(driver) == 0


def test_a_product_named_twice_in_lines_is_refused(client, db, driver, small):
    r = _open(
        client,
        driver,
        {"lines": [{"product_id": small.id, "quantity": 2}, {"product_id": small.id, "quantity": 3}]},
    )

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["errors"] == [f"lines: Product {small.id} is listed twice; give each product once."]
    assert _trips_of(driver) == 0


# --------------------------------------------------------------------------- #
# The old body
# --------------------------------------------------------------------------- #


def test_the_old_body_still_opens(client, db, driver, big, small):
    r = _open(client, driver, {"bottles_loaded": 40, "units": [{"product_id": small.id, "quantity": 12}]})

    assert r.status_code == 201, r.get_data(as_text=True)
    data = r.get_json()["data"]
    assert (data["bottles_loaded"], _loaded(data)) == (40, [(big.id, True, 40), (small.id, False, 12)])


@pytest.mark.parametrize(
    "case,error",
    [
        ("empty-body", "Send lines, or the old fields"),
        ("null-bottles_loaded", "Send lines, or the old fields"),
        ("null-lines", "Send lines, or the old fields"),
        ("units-without-bottles_loaded", "bottlesLoaded goes with units"),
    ],
)
def test_a_body_with_no_load_is_refused(client, db, driver, small, case, error):
    """A `null` is not a sent field: `{"bottles_loaded": null}` and `{"lines": null}` name no shape."""
    body = {
        "empty-body": {},
        "null-bottles_loaded": {"bottles_loaded": None},
        "null-lines": {"lines": None},
        "units-without-bottles_loaded": {"units": [{"product_id": small.id, "quantity": 12}]},
    }[case]

    r = _open(client, driver, body)

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["errors"] == [error]
    assert _trips_of(driver) == 0
