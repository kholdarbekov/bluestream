"""Whether a product is on the driver's trip, published and guarded (spec 2026-11-25 §7.2, owner Q1).

Driven through the routes the admin Products page calls (`GET /api/v1/admin/products`, the listing its edit modal is
filled from, and `PUT /api/v1/admin/products/<id>`) with an admin role-claim token. The payload publishes
`on_driver_trip` and `on_driver_trip_locked` so no client re-derives them, and
`ProductService.check_product_save` refuses, while any trip is open, a save that changes the product's trip line kind
(`Product.driver_trip_line_kind`: the returnable line, a one-way line, or off the trip) through either returnability
field or the trip setting (409 TRIP_UNIT_SETTING_BLOCKED, `details.open_trips`). A save that keeps the line kind is
never asked about trips.
"""

from decimal import Decimal

import pytest

from business_app.models.product import Product
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    big,
    driver,
    small,
    ten_litre,
    trip,
)

pytestmark = pytest.mark.integration

PRODUCTS = "/api/v1/admin/products"


def _stored(db, product_id):
    """The product row as committed: (counted_on_bottle_trip, tracks_returnable_bottles, per unit, base price)."""
    db.session.expire_all()
    product = db.session.get(Product, product_id)
    return (
        product.counted_on_bottle_trip,
        product.tracks_returnable_bottles,
        product.returnable_bottles_per_unit,
        product.base_price,
    )


def _row(client, headers, product_id):
    """The product's row from the listing the Products page reads (its edit modal is filled from it)."""
    listing = client.get(PRODUCTS, headers=headers)
    assert listing.status_code == 200, listing.get_data(as_text=True)
    return next(item for item in listing.get_json()["data"]["items"] if item["id"] == product_id)


def _open_trip(db, driver):
    """One open trip and the `details.open_trips` the refusal lists for it."""
    open_trip = trip(db, driver, bottles=5)
    expected = [
        {
            "session_id": open_trip.id,
            "session_ref": open_trip.session_ref,
            "driver_user_id": driver.id,
            "driver_name": "Dilshod",
        }
    ]
    return open_trip, expected


def _assert_blocked(response, expected_open_trips):
    assert response.status_code == 409, response.get_data(as_text=True)
    body = response.get_json()
    assert body["error_code"] == "TRIP_UNIT_SETTING_BLOCKED"
    assert body["details"]["open_trips"] == expected_open_trips


def test_the_returnable_product_is_on_the_trip_and_locked(client, db, admin_claim_headers, big, small, sample_category):
    other = ten_litre(db, sample_category, counted=False)

    p19 = _row(client, admin_claim_headers, big.id)
    p10 = _row(client, admin_claim_headers, small.id)
    off = _row(client, admin_claim_headers, other.id)

    assert (p19["on_driver_trip"], p19["on_driver_trip_locked"]) == (True, "returnable")
    assert (p10["on_driver_trip"], p10["on_driver_trip_locked"]) == (True, None)
    assert (off["on_driver_trip"], off["on_driver_trip_locked"]) == (False, None)
    # Kept beside them: the HEAD admin UI still draws and sends the stored setting.
    assert (p19["counted_on_bottle_trip"], p10["counted_on_bottle_trip"], off["counted_on_bottle_trip"]) == (
        False,
        True,
        False,
    )


@pytest.mark.parametrize(
    "body",
    [
        {"tracks_returnable_bottles": False},
        # The edit modal's switch-off: Products.js zeroes the number with the switch and echoes the setting.
        {"tracks_returnable_bottles": False, "returnable_bottles_per_unit": 0, "counted_on_bottle_trip": False},
    ],
    ids=["tracks-off", "modal-switch-off"],
)
def test_making_the_returnable_product_one_way_is_blocked_while_a_trip_is_open(
    client, db, admin_claim_headers, big, driver, body
):
    """`returnable_bottles_per_unit: 0` alone never reaches the check: the route refuses it 400 for a product that
    still tracks bottles (`_resolve_returnable_bottle_config`), so the number only flips the product with the switch."""
    _, expected = _open_trip(db, driver)

    r = client.put(f"{PRODUCTS}/{big.id}", json=body, headers=admin_claim_headers)

    _assert_blocked(r, expected)
    assert _stored(db, big.id) == (False, True, Decimal("1.00"), Decimal("15000.00"))


def test_making_a_product_returnable_is_blocked_while_a_trip_is_open(
    client, db, admin_claim_headers, sample_category, driver
):
    """The other direction of the flip: an off-trip product made returnable joins the trip's returnable line."""
    other = ten_litre(db, sample_category, counted=False)
    _, expected = _open_trip(db, driver)

    r = client.put(
        f"{PRODUCTS}/{other.id}",
        json={"tracks_returnable_bottles": True, "returnable_bottles_per_unit": 1},
        headers=admin_claim_headers,
    )

    _assert_blocked(r, expected)
    assert _stored(db, other.id) == (False, False, Decimal("0.00"), Decimal("9000.00"))


def test_making_the_counted_one_way_product_returnable_is_blocked_while_a_trip_is_open(
    client, db, admin_claim_headers, small, driver
):
    """The edit modal's body when the admin switches Tracks Returnable Bottles on and unticks the setting: the product
    stays on the trip but moves from its one-way line onto the returnable line, stranding the open trip's unit rows."""
    _, expected = _open_trip(db, driver)
    row = _row(client, admin_claim_headers, small.id)
    row.update(tracks_returnable_bottles=True, returnable_bottles_per_unit=1, counted_on_bottle_trip=False)

    r = client.put(f"{PRODUCTS}/{small.id}", json=row, headers=admin_claim_headers)

    _assert_blocked(r, expected)
    assert _stored(db, small.id) == (True, False, Decimal("0.00"), Decimal("9000.00"))


def test_making_the_returnable_product_a_counted_one_way_unit_is_blocked_while_a_trip_is_open(
    client, db, admin_claim_headers, big, driver
):
    """The other direction of the line-kind switch: still on the trip, but off the bottle columns onto a one-way line."""
    _, expected = _open_trip(db, driver)

    r = client.put(
        f"{PRODUCTS}/{big.id}",
        json={"tracks_returnable_bottles": False, "returnable_bottles_per_unit": 0, "counted_on_bottle_trip": True},
        headers=admin_claim_headers,
    )

    _assert_blocked(r, expected)
    assert _stored(db, big.id) == (False, True, Decimal("1.00"), Decimal("15000.00"))


def test_a_returnability_change_that_keeps_it_on_the_trip_is_allowed(client, db, admin_claim_headers, big, driver):
    _open_trip(db, driver)

    r = client.put(f"{PRODUCTS}/{big.id}", json={"returnable_bottles_per_unit": 2}, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    saved = r.get_json()["data"]["product"]
    assert (saved["on_driver_trip"], saved["on_driver_trip_locked"]) == (True, "returnable")
    assert _stored(db, big.id) == (False, True, Decimal("2.00"), Decimal("15000.00"))


def test_a_price_change_with_a_trip_open_is_allowed(client, db, admin_claim_headers, big, driver):
    _open_trip(db, driver)
    row = _row(client, admin_claim_headers, big.id)
    row["price"] = 15500

    r = client.put(f"{PRODUCTS}/{big.id}", json=row, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    saved = r.get_json()["data"]["product"]
    assert (saved["on_driver_trip"], saved["on_driver_trip_locked"]) == (True, "returnable")
    assert _stored(db, big.id) == (False, True, Decimal("1.00"), Decimal("15500.00"))


def test_the_block_survives_the_routes_autoflush(client, db, admin_claim_headers, big, driver, sample_category):
    """`set_translations` queries after the returnability fields are assigned, so an autoflush has reset their
    attribute history before the check runs: the check reads the snapshot taken when the product was loaded."""
    _, expected = _open_trip(db, driver)
    body = {
        "tracks_returnable_bottles": False,
        "category_id": sample_category.id,
        "translations": {"name": {"ru": "Вода 19 литров"}},
    }

    r = client.put(f"{PRODUCTS}/{big.id}", json=body, headers=admin_claim_headers)

    _assert_blocked(r, expected)
    assert _stored(db, big.id) == (False, True, Decimal("1.00"), Decimal("15000.00"))


@pytest.mark.parametrize("reset", ["expire_all", "expunge_all"])
def test_the_block_holds_whether_the_route_refreshes_or_loads_the_product(
    client, db, admin_claim_headers, big, driver, reset
):
    """expire_all: the route's first read refreshes the product; expunge_all: the route loads it fresh."""
    _, expected = _open_trip(db, driver)
    product_id = big.id
    getattr(db.session, reset)()

    r = client.put(
        f"{PRODUCTS}/{product_id}",
        json={"tracks_returnable_bottles": False, "translations": {"name": {"ru": "Вода 19 литров"}}},
        headers=admin_claim_headers,
    )

    _assert_blocked(r, expected)
    assert _stored(db, product_id) == (False, True, Decimal("1.00"), Decimal("15000.00"))
