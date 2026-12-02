"""The vans list in the admin panel (spec 2026-11-18 §6.12) and the two permission flags, through the real routes."""

import pytest

from business_app.models.vehicle import Vehicle
from business_app.services.bottle_tracking_service import BottleTrackingService
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures are used by name)
    holding,
    make_accessory,
    make_van,
    open_case,
    operator_claim_headers,
    pending_transfer,
    trip_on_van,
)
from tests.integration.trip_unit_builders import trip_driver

pytestmark = pytest.mark.integration

VANS = "/api/v1/admin/vehicles"
VAN = VANS + "/{}"
DEACTIVATE = VANS + "/{}/deactivate"
PERMISSIONS = "/api/v1/auth/permissions"


def test_a_manager_creates_edits_and_lists_vans(client, manager_claim_headers):
    r = client.post(VANS, json={"name": "Damas", "plate_number": "01A123BC"}, headers=manager_claim_headers)
    assert r.status_code == 201
    van_id = r.get_json()["data"]["id"]

    listed = client.get(VANS, headers=manager_claim_headers).get_json()["data"]["items"]
    assert listed == [
        {"id": van_id, "name": "Damas", "plate_number": "01A123BC", "is_active": True, "deactivate_block_code": None}
    ]

    r = client.put(VAN.format(van_id), json={"name": "Damas 2", "plate_number": None}, headers=manager_claim_headers)
    assert r.status_code == 200
    assert r.get_json()["data"] == {
        "id": van_id,
        "name": "Damas 2",
        "plate_number": None,
        "is_active": True,
        "deactivate_block_code": None,
    }


def test_an_admin_lists_vans(client, admin_claim_headers):
    assert client.get(VANS, headers=admin_claim_headers).status_code == 200


def test_an_operator_is_403(client, operator_claim_headers):
    assert client.get(VANS, headers=operator_claim_headers).status_code == 403
    r = client.post(VANS, json={"name": "Damas"}, headers=operator_claim_headers)
    assert r.status_code == 403


def test_a_blank_or_missing_name_is_400(client, manager_claim_headers):
    assert client.post(VANS, json={"name": "  "}, headers=manager_claim_headers).status_code == 400
    assert client.post(VANS, json={}, headers=manager_claim_headers).status_code == 400


def test_duplicate_name_and_plate_are_409(client, db, manager_claim_headers):
    make_van(db, "Damas", "01A123BC")
    other = make_van(db, "Labo", "01B456CD")

    r = client.post(VANS, json={"name": "Damas"}, headers=manager_claim_headers)
    assert (r.status_code, r.get_json()["error_code"]) == (409, "VEHICLE_NAME_TAKEN")
    r = client.post(VANS, json={"name": "Nexia", "plate_number": "01A123BC"}, headers=manager_claim_headers)
    assert (r.status_code, r.get_json()["error_code"]) == (409, "VEHICLE_PLATE_TAKEN")
    r = client.put(VAN.format(other.id), json={"name": "Damas"}, headers=manager_claim_headers)
    assert (r.status_code, r.get_json()["error_code"]) == (409, "VEHICLE_NAME_TAKEN")
    r = client.put(VAN.format(other.id), json={"plate_number": "01A123BC"}, headers=manager_claim_headers)
    assert (r.status_code, r.get_json()["error_code"]) == (409, "VEHICLE_PLATE_TAKEN")
    # Saving a van with its own name and plate is not a clash.
    r = client.put(
        VAN.format(other.id), json={"name": "Labo", "plate_number": "01B456CD"}, headers=manager_claim_headers
    )
    assert r.status_code == 200


def test_two_vans_may_both_have_no_plate(client, manager_claim_headers):
    assert client.post(VANS, json={"name": "A"}, headers=manager_claim_headers).status_code == 201
    assert client.post(VANS, json={"name": "B", "plate_number": ""}, headers=manager_claim_headers).status_code == 201


def test_an_unknown_van_is_404(client, manager_claim_headers):
    r = client.put(VAN.format(999999), json={"name": "X"}, headers=manager_claim_headers)
    assert (r.status_code, r.get_json()["error_code"]) == (404, "VEHICLE_NOT_FOUND")
    r = client.post(DEACTIVATE.format(999999), headers=manager_claim_headers)
    assert (r.status_code, r.get_json()["error_code"]) == (404, "VEHICLE_NOT_FOUND")


def _hold(db, setup, van):
    if setup == "holding":
        holding(db, van, make_accessory(db), 3)
    elif setup == "open_trip":
        trip_on_van(db, trip_driver(db, "Dilshod", telegram_id="900000001"), van)
    elif setup == "pending_transfer":
        sender = trip_driver(db, "Aziz", telegram_id="900000004")
        receiver = trip_driver(db, "Bobur", telegram_id="900000005")
        pending_transfer(db, van, sender, receiver)
    elif setup == "pending_transfer_to":
        sender = trip_driver(db, "Aziz", telegram_id="900000004")
        receiver = trip_driver(db, "Bobur", telegram_id="900000005")
        # A transfer TO this van: its receiver is on it (no open trip, so `open_trip` does not answer first).
        pending_transfer(db, make_van(db, "Labo", "01B456CD"), sender, receiver, receiver_van=van)
    elif setup == "open_case":
        open_case(db, van, make_accessory(db))


@pytest.mark.parametrize(
    "setup,reason",
    [
        ("holding", "holds_units"),
        ("open_trip", "open_trip"),
        ("pending_transfer", "transfer_pending"),
        ("pending_transfer_to", "transfer_pending"),
        ("open_case", "open_case"),
    ],
)
def test_a_van_that_holds_stock_cannot_be_deactivated(client, db, manager_claim_headers, setup, reason):
    van = make_van(db)
    _hold(db, setup, van)

    row = client.get(VANS, headers=manager_claim_headers).get_json()["data"]["items"][0]
    assert row["deactivate_block_code"] == reason

    r = client.post(DEACTIVATE.format(van.id), headers=manager_claim_headers)
    body = r.get_json()
    assert (r.status_code, body["error_code"], body["details"]["reason"]) == (409, "VEHICLE_HOLDS_STOCK", reason)
    # The same guard on the edit route: the page cannot take the van out of service by the back door.
    r = client.put(VAN.format(van.id), json={"is_active": False}, headers=manager_claim_headers)
    assert (r.status_code, r.get_json()["error_code"]) == (409, "VEHICLE_HOLDS_STOCK")
    assert db.session.get(Vehicle, van.id).is_active is True


def test_an_empty_van_with_no_open_trip_deactivates(client, db, manager_claim_headers):
    van = make_van(db)
    # A closed trip and a zero holding are history, not stock business.
    trip_on_van(db, trip_driver(db, "Dilshod", telegram_id="900000001"), van, status="closed")
    holding(db, van, make_accessory(db), 0)

    r = client.post(DEACTIVATE.format(van.id), headers=manager_claim_headers)
    assert r.status_code == 200
    assert r.get_json()["data"]["is_active"] is False
    row = client.get(VANS, headers=manager_claim_headers).get_json()["data"]["items"][0]
    assert (row["is_active"], row["deactivate_block_code"]) == (False, None)

    r = client.put(VAN.format(van.id), json={"is_active": True}, headers=manager_claim_headers)
    assert r.get_json()["data"]["is_active"] is True


def test_a_reopened_trip_on_a_van_does_not_block_its_deactivation(client, db, admin_user, manager_claim_headers):
    """A reopened trip (an old trip an order edit reopened) carries no van for stock: it is never the van's open
    trip, so it does not hold the van in service."""
    van = make_van(db)
    session = trip_on_van(db, trip_driver(db, "Dilshod", telegram_id="900000001"), van, status="closed")
    BottleTrackingService().reopen_session(session.id, admin_user.id, reason="Order edited after delivery")

    row = client.get(VANS, headers=manager_claim_headers).get_json()["data"]["items"][0]
    assert row["deactivate_block_code"] is None
    r = client.post(DEACTIVATE.format(van.id), headers=manager_claim_headers)
    assert (r.status_code, r.get_json()["data"]["is_active"]) == (200, False)


def _flags(client, headers):
    permissions = client.get(PERMISSIONS, headers=headers).get_json()["data"]
    permissions = permissions.get("permissions", permissions)
    return permissions["can_manage_van_stock"], permissions["can_write_off_stock"]


def test_the_flags(client, manager_claim_headers, admin_claim_headers, operator_claim_headers):
    assert _flags(client, manager_claim_headers) == (True, False)
    assert _flags(client, admin_claim_headers) == (True, True)
    assert _flags(client, operator_claim_headers) == (False, False)
