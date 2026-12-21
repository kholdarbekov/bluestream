"""The one driver-deactivation guard (spec 2026-11-18 §6.22, Task 23), through every admin route that reaches it, with
the bodies the admin UI sends (`staffService.js`, `adminService.performBulkAction`): a driver who still holds van stock
is refused `STAFF_DRIVER_HOLDS_STOCK` and nothing of his is written; one who holds none is deactivated. Taking his
driver role away in a form is refused before the van is looked at: only Remove from staff does that."""

import pytest

from business_app.models.delivery import DeliveryPerson
from business_app.models.sales import SalesAgentProfile
from business_app.models.user import User
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.van_stock_service import VanStockService
from shared.enums import StockCaseKind, UserStatus
from tests.integration._van_stock_helpers import (  # noqa: F401  (operator_claim_headers is a fixture used by name)
    as_driver,
    make_accessory,
    make_van,
    open_case,
    pending_transfer,
    put_on_van,
    trip_on_van,
)
from tests.integration.trip_unit_builders import trip_driver

pytestmark = pytest.mark.integration

ADMIN = "/api/v1/admin"
HOLDS = "STAFF_DRIVER_HOLDS_STOCK"
NEEDS_REMOVAL = "STAFF_ROLE_NEEDS_REMOVAL"


def bulk(client, headers, action, user_ids, **parameters):
    return client.post(
        f"{ADMIN}/bulk-actions",
        json={"action": action, "target_type": "user", "target_ids": user_ids, "parameters": parameters},
        headers=headers,
    )


def loaded_van_driver(db):
    """A driver who answers for a van with units on it: his closed trip is the van's latest, and a pump is loaded."""
    driver = trip_driver(db, "Aziz", telegram_id="920000001")
    van = make_van(db)
    trip_on_van(db, driver, van, status="closed")
    put_on_van(db, van, make_accessory(db), 3)
    return driver


def empty_van_driver(db, first_name="Bobur", telegram_id="920000002"):
    driver = trip_driver(db, first_name, telegram_id=telegram_id)
    trip_on_van(db, driver, make_van(db, name=f"Van {first_name}", plate=f"01B{telegram_id[-3:]}XX"), status="closed")
    return driver


def staff_roles_driver(db, operator_user):
    """An office person who is a driver only through `staff_roles` (no profile row), answering for a loaded van."""
    as_driver(db, operator_user)
    van = make_van(db)
    trip_on_van(db, operator_user, van, status="closed")
    put_on_van(db, van, make_accessory(db), 2)
    return operator_user


def snapshot(db, user):
    db.session.expire_all()
    row = db.session.get(User, user.id)
    person = DeliveryPerson.query.filter_by(user_id=user.id).first()
    return (
        row.status,
        row.role,
        list(row.staff_roles or []),
        None if person is None else person.is_active,
    )


def refused(response, code=HOLDS):
    body = response.get_json()
    assert (response.status_code, body["data"]["error_code"]) == (409, code), body


def bulk_refused(response, user):
    assert response.status_code == 200, response.get_json()
    results = response.get_json()["data"]["results"]
    assert (results["success_count"], results["failed_count"]) == (0, 1), results
    assert (results["errors"][0]["user_id"], results["errors"][0]["error_code"]) == (user.id, HOLDS), results


@pytest.mark.parametrize(
    "path",
    [
        "drivers_page_inactive",
        "user_status_inactive",
        "user_status_banned",
        "driver_role_removed",
        "operator_role_removed",
        "bulk_deactivate",
        "bulk_assign_role",
    ],
)
def test_a_driver_who_answers_for_a_loaded_van_cannot_be_deactivated(
    path, client, db, admin_claim_headers, operator_user
):
    if path in ("driver_role_removed", "operator_role_removed"):
        driver = staff_roles_driver(db, operator_user)
    else:
        driver = loaded_van_driver(db)
    person = DeliveryPerson.query.filter_by(user_id=driver.id).first()
    before = snapshot(db, driver)

    if path == "drivers_page_inactive":
        response = client.put(
            f"{ADMIN}/staff/delivery-persons/{person.id}", json={"is_active": False}, headers=admin_claim_headers
        )
        refused(response)
    elif path in ("user_status_inactive", "user_status_banned"):
        status = path.removeprefix("user_status_")
        response = client.put(
            f"{ADMIN}/users/{driver.id}/status", json={"status": status, "reason": "x"}, headers=admin_claim_headers
        )
        refused(response)
    elif path == "driver_role_removed":
        response = client.put(
            f"{ADMIN}/staff/users/{driver.id}/roles", json={"staff_roles": ["operator"]}, headers=admin_claim_headers
        )
        refused(response, NEEDS_REMOVAL)
    elif path == "operator_role_removed":
        response = client.put(
            f"{ADMIN}/staff/operators/{driver.id}", json={"staff_roles": ["operator"]}, headers=admin_claim_headers
        )
        refused(response, NEEDS_REMOVAL)
    elif path == "bulk_assign_role":
        bulk_refused(bulk(client, admin_claim_headers, "assign_role", [driver.id], role="operator"), driver)
    else:
        bulk_refused(bulk(client, admin_claim_headers, path.removeprefix("bulk_"), [driver.id]), driver)

    assert snapshot(db, driver) == before
    assert VanStockService.holds_stock(driver.id) is True


def test_bulk_refuses_one_and_writes_the_rest(client, db, admin_claim_headers):
    loaded = loaded_van_driver(db)
    empty = empty_van_driver(db)

    response = bulk(client, admin_claim_headers, "deactivate", [loaded.id, empty.id])

    results = response.get_json()["data"]["results"]
    assert (results["success_count"], results["failed_count"]) == (1, 1), results
    assert [(e["user_id"], e["error_code"]) for e in results["errors"]] == [(loaded.id, HOLDS)]
    db.session.expire_all()
    assert (db.session.get(User, loaded.id).status, db.session.get(User, empty.id).status) == (
        UserStatus.ACTIVE,
        UserStatus.INACTIVE,
    )


@pytest.mark.parametrize("naming", ["driver_id", "second_driver_id"])
def test_a_driver_named_by_an_open_case_cannot_be_deactivated(naming, client, db, admin_claim_headers):
    driver = empty_van_driver(db)
    other = empty_van_driver(db, "Dilshod", "920000003")
    case = open_case(db, make_van(db, name="Labo", plate="01C456CD"), make_accessory(db), kind=StockCaseKind.VAN_SHORT)
    if naming == "driver_id":
        case.driver_id = driver.id
    else:
        case.driver_id, case.second_driver_id = other.id, driver.id
    db.session.commit()

    response = client.put(f"{ADMIN}/users/{driver.id}/status", json={"status": "inactive"}, headers=admin_claim_headers)

    refused(response)
    db.session.expire_all()
    assert db.session.get(User, driver.id).status == UserStatus.ACTIVE


@pytest.mark.parametrize("side", ["sender", "receiver"])
def test_a_driver_with_a_pending_transfer_of_his_own_cannot_be_deactivated(side, client, db, admin_claim_headers):
    sender = empty_van_driver(db)
    receiver = trip_driver(db, "Dilshod", telegram_id="920000003")
    pending_transfer(db, make_van(db, name="Labo", plate="01C456CD"), sender, receiver)

    driver = sender if side == "sender" else receiver
    response = bulk(client, admin_claim_headers, "deactivate", [driver.id])

    bulk_refused(response, driver)


def test_a_driver_of_an_empty_van_can_be_and_the_van_then_has_nobody(client, db, admin_claim_headers):
    driver = trip_driver(db, "Aziz", telegram_id="920000001")
    van = make_van(db)
    trip_on_van(db, driver, van, status="closed")
    assert VanStockService.accountable_driver(van.id) == driver.id
    person = DeliveryPerson.query.filter_by(user_id=driver.id).first()

    response = client.put(
        f"{ADMIN}/staff/delivery-persons/{person.id}", json={"is_active": False}, headers=admin_claim_headers
    )

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert VanStockService.accountable_driver(van.id) is None
    assert BottleTrackingService.active_drivers_query().filter(User.id == driver.id).first() is None


def test_an_unrelated_edit_of_a_loaded_driver_is_not_refused(client, db, admin_claim_headers):
    driver = loaded_van_driver(db)
    person = DeliveryPerson.query.filter_by(user_id=driver.id).first()

    response = client.put(
        f"{ADMIN}/staff/delivery-persons/{person.id}",
        json={"is_active": True, "full_name": "Aziz Karimov"},
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()


def test_operators_put_with_status_inactive_is_refused_for_a_loaded_driver(
    client, db, admin_claim_headers, operator_user
):
    driver = staff_roles_driver(db, operator_user)
    before = snapshot(db, driver)

    response = client.put(
        f"{ADMIN}/staff/operators/{driver.id}", json={"status": "inactive"}, headers=admin_claim_headers
    )

    refused(response)
    assert snapshot(db, driver) == before


def test_operators_put_validates_the_status_before_the_guard(client, db, admin_claim_headers, operator_user):
    driver = staff_roles_driver(db, operator_user)

    response = client.put(
        f"{ADMIN}/staff/operators/{driver.id}", json={"status": "nonsense"}, headers=admin_claim_headers
    )

    assert response.status_code == 400, response.get_json()


@pytest.mark.parametrize("status", ["inactive", "banned"])
def test_attaching_the_operator_role_by_phone_cannot_deactivate_a_loaded_driver(
    status, client, db, admin_claim_headers
):
    driver = loaded_van_driver(db)
    before = snapshot(db, driver)

    response = client.post(
        f"{ADMIN}/staff/operators", json={"phone": driver.phone, "status": status}, headers=admin_claim_headers
    )

    refused(response)
    assert snapshot(db, driver) == before


def test_a_sales_agent_edit_cannot_deactivate_a_loaded_driver(client, db, admin_claim_headers):
    driver = loaded_van_driver(db)
    db.session.add(SalesAgentProfile(user_id=driver.id, is_active=True, districts=[]))
    db.session.commit()
    before = snapshot(db, driver)

    response = client.put(
        f"{ADMIN}/staff/sales-agents/{driver.id}", json={"status": "inactive"}, headers=admin_claim_headers
    )

    body = response.get_json()
    assert (response.status_code, body["error_code"]) == (409, HOLDS), body
    assert snapshot(db, driver) == before


def test_bulk_assign_role_is_not_refused_when_staff_roles_keep_the_driver_role(client, db, admin_claim_headers):
    driver = loaded_van_driver(db)
    driver.staff_roles = ["delivery_driver"]
    db.session.commit()

    response = bulk(client, admin_claim_headers, "assign_role", [driver.id], role="operator")

    assert response.get_json()["data"]["results"]["success_count"] == 1, response.get_json()


def test_bulk_activate_is_not_refused_for_a_loaded_driver(client, db, admin_claim_headers):
    driver = loaded_van_driver(db)

    response = bulk(client, admin_claim_headers, "activate", [driver.id])

    assert response.get_json()["data"]["results"]["success_count"] == 1, response.get_json()
