"""Staff who order at home are on the customer map and in the inactive-customers list (D13).

Customer type per address, Phase 1 (spec §7, §6.8; plan O3, O4). Both admin screens list every
account that is not staff, and a staff member once they have ordered
(`StaffService.customer_or_ordering_staff_clause`), whatever the stored type or the role column.
A staff member who never ordered is not on a place pin and is not "never ordered" in Inactive
customers. Both payloads publish the type through `infer_non_staff_user_type`, so the retired
`'staff'` value never reaches CustomerMap.js or Analytics.js.

Every request goes through a route the admin panel calls. Promotions use the Delivery persons form
the panel sends. Only the business clock is frozen.
"""

from datetime import datetime, timezone

import pytest

from business_app.models.user import User
from business_app.services.staff_service import StaffService
from shared.enums import EntitySubtype, UserRole, UserType
from shared.staff_constants import STAFF_ROLES
from tests.integration.reorder_reminder_builders import (
    WORKLIST_NOW,
    delivered_order,
    home_address,
    make_customer,
    place,
)
from tests.integration.sales_pay_builders import freeze_local_now
from tests.integration.test_role_change_ends_sessions import _delivery_persons_form
from tests.unit.test_staff_member_parity import sql_null_staff_roles

pytestmark = pytest.mark.integration

MAP_PINS = "/api/v1/admin/customers/map-pins"
INACTIVE = "/api/v1/admin/analytics/inactive-customers"
UTC = timezone.utc
LAPSED_AT = datetime(2026, 8, 1, 7, 0, tzinfo=UTC)  # 75 local days before WORKLIST_NOW (15 Oct)


def _promote_to_driver(app, db, headers, person):
    """The Delivery persons form, sent for a phone that already has an account."""
    method, url, body = _delivery_persons_form(person)
    resp = app.test_client().open(url, method=method, headers=headers, json=body)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    db.session.expire_all()
    return db.session.get(User, person.id)


def _pins(app, headers):
    resp = app.test_client().get(MAP_PINS, headers=headers)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["data"]["pins"]


def _address_pins_of(pins, user):
    return [p for p in pins if p["kind"] == "address" and p["userId"] == user.id]


def _inactive(app, headers, **params):
    resp = app.test_client().get(INACTIVE, query_string={"per_page": 100, **params}, headers=headers)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return {item["user_id"]: item for item in resp.get_json()["data"]["items"]}


# -- the customer map ----------------------------------------------------------------------------


def test_a_promoted_customer_home_pin_shows_on_the_map(app, db, admin_claim_headers):
    person = make_customer(db, first_name="Jasur")
    home = home_address(db, person)
    delivered_order(db, person, LAPSED_AT, address=home)
    person = _promote_to_driver(app, db, admin_claim_headers, person)
    assert StaffService.is_staff(person) and person.role == UserRole.CUSTOMER

    pins = _address_pins_of(_pins(app, admin_claim_headers), person)

    assert [(p["addressId"], p["userType"]) for p in pins] == [(home.id, UserType.INDIVIDUAL.value)]


def test_a_legacy_staff_typed_customer_pin_shows_as_individual(app, db, admin_claim_headers):
    """Dev 32/75: typed `staff` by an earlier promotion, role still customer."""
    legacy = make_customer(db, first_name="Bekzod", user_type=UserType.STAFF, staff_roles=["delivery_driver"])
    home = home_address(db, legacy)
    delivered_order(db, legacy, LAPSED_AT, address=home)

    pins = _address_pins_of(_pins(app, admin_claim_headers), legacy)

    assert [(p["addressId"], p["userType"], p["entitySubtype"]) for p in pins] == [
        (home.id, UserType.INDIVIDUAL.value, None)
    ]


def test_a_legacy_staff_typed_member_is_listed_on_their_place_pin(app, db, admin_claim_headers):
    """Dev 75: their office address is in place group 25. The place pin lists them as a member."""
    legacy = make_customer(
        db, first_name="Sardor", user_type=UserType.STAFF, staff_roles=["sales_agent", "delivery_driver"]
    )
    coworker = make_customer(db, first_name="Kamola")
    addresses = place(db, legacy, coworker)
    for member in (legacy, coworker):
        delivered_order(db, member, LAPSED_AT, address=addresses[member.id])
    group_id = addresses[legacy.id].address_group_id

    place_pins = [p for p in _pins(app, admin_claim_headers) if p["placeGroupId"] == group_id]

    assert len(place_pins) == 1
    assert sorted(m["userId"] for m in place_pins[0]["members"]) == sorted([legacy.id, coworker.id])


@pytest.mark.parametrize("user_type", [UserType.STAFF, UserType.INDIVIDUAL], ids=["staff_type", "individual_type"])
@pytest.mark.parametrize("role", STAFF_ROLES)
def test_a_staff_role_account_that_ordered_at_home_is_on_the_map(app, db, admin_claim_headers, role, user_type):
    """D13, O3: dev admin user 1 (role admin, typed staff, 38 live orders) and a door-created driver
    (typed individual once Task 7 lands) who order at home are drawn, as individuals."""
    worker = make_customer(db, first_name="Ishchi", role=UserRole(role), user_type=user_type)
    home = home_address(db, worker)
    delivered_order(db, worker, LAPSED_AT, address=home)
    assert StaffService.is_staff(worker)

    pins = _address_pins_of(_pins(app, admin_claim_headers), worker)

    assert [(p["addressId"], p["userType"]) for p in pins] == [(home.id, UserType.INDIVIDUAL.value)]


@pytest.mark.parametrize("role", STAFF_ROLES)
def test_a_staff_role_account_that_never_ordered_has_no_pin(app, db, admin_claim_headers, role):
    """A fresh staff account with a geocoded home and no order: the map's INNER join to the last order keeps it off."""
    worker = make_customer(db, first_name="Ishchi", role=UserRole(role))
    home_address(db, worker)

    assert _address_pins_of(_pins(app, admin_claim_headers), worker) == []


@pytest.mark.parametrize(
    "shape",
    [{"staff_roles": ["delivery_driver"]}, {"role": UserRole.DELIVERY_DRIVER}],
    ids=["staff_roles_customer", "staff_role_column"],
)
def test_a_staff_member_who_never_ordered_is_not_listed_on_their_place_pin(app, db, admin_claim_headers, shape):
    """O3 on the place query's OUTER join: a staff member is a member only once they order. A customer
    who never ordered stays listed, as today. `staff_roles_customer` is the dev 66/67 shape."""
    staff = make_customer(db, first_name="Akmal", **shape)
    quiet = make_customer(db, first_name="Malika")
    buyer = make_customer(db, first_name="Kamola")
    addresses = place(db, staff, quiet, buyer)
    delivered_order(db, buyer, LAPSED_AT, address=addresses[buyer.id])
    group_id = addresses[buyer.id].address_group_id
    assert StaffService.is_staff(staff)

    [place_pin] = [p for p in _pins(app, admin_claim_headers) if p["placeGroupId"] == group_id]

    assert sorted(m["userId"] for m in place_pin["members"]) == sorted([quiet.id, buyer.id])


def test_a_null_staff_roles_customer_who_never_ordered_stays_on_the_place_pin(app, db, admin_claim_headers):
    """About half of real customers store SQL NULL `staff_roles`. On the place query's OUTER join a NULL
    from the staff clause would drop them; the clause is two-valued, so they stay listed."""
    quiet = make_customer(db, first_name="Malika")
    buyer = make_customer(db, first_name="Kamola")
    addresses = place(db, quiet, buyer)
    delivered_order(db, buyer, LAPSED_AT, address=addresses[buyer.id])
    sql_null_staff_roles(db, quiet)
    group_id = addresses[buyer.id].address_group_id

    [place_pin] = [p for p in _pins(app, admin_claim_headers) if p["placeGroupId"] == group_id]

    assert sorted(m["userId"] for m in place_pin["members"]) == sorted([quiet.id, buyer.id])


# -- inactive customers (Analytics) --------------------------------------------------------------


def _promoted_through_the_door(app, db, headers):
    person = make_customer(db, first_name="Jasur")
    delivered_order(db, person, LAPSED_AT)
    return _promote_to_driver(app, db, headers, person)


def _legacy_staff_type(app, db, headers):  # dev 32, 75
    person = make_customer(db, first_name="Bekzod", user_type=UserType.STAFF, staff_roles=["delivery_driver"])
    delivered_order(db, person, LAPSED_AT)
    return person


def _staff_roles_individual(app, db, headers):  # dev 66, 67, once they order
    person = make_customer(db, first_name="Akmal", staff_roles=["delivery_driver"])
    delivered_order(db, person, LAPSED_AT)
    return person


def _admin_who_orders_at_home(app, db, headers):  # dev 1: role admin, typed staff
    person = make_customer(db, first_name="Admin", role=UserRole.ADMIN, user_type=UserType.STAFF)
    delivered_order(db, person, LAPSED_AT)
    return person


def _door_created_driver(app, db, headers):  # a new driver once Task 7 lands: role column, typed individual
    person = make_customer(db, first_name="Haydovchi", role=UserRole.DELIVERY_DRIVER)
    delivered_order(db, person, LAPSED_AT)
    return person


@pytest.mark.parametrize(
    "build",
    [_promoted_through_the_door, _legacy_staff_type, _staff_roles_individual, _admin_who_orders_at_home, _door_created_driver],
    ids=["promoted_through_the_door", "legacy_staff_type", "staff_roles_individual", "admin_who_orders_at_home", "door_created_driver"],
)
def test_inactive_customers_lists_a_staff_member_who_ordered_at_home(app, db, monkeypatch, admin_claim_headers, build):
    freeze_local_now(monkeypatch, WORKLIST_NOW)
    person = build(app, db, admin_claim_headers)
    assert StaffService.is_staff(person)

    items = _inactive(app, admin_claim_headers, days_since=30, customer_type="all", include_never_ordered="false")

    assert person.id in items
    row = items[person.id]
    assert (row["customer_type"], row["total_orders"], row["last_order_date"]) == (
        UserType.INDIVIDUAL.value,
        1,
        "2026-08-01T07:00:00+00:00",
    )


@pytest.mark.parametrize("user_type", [UserType.STAFF, UserType.INDIVIDUAL], ids=["staff_type", "individual_type"])
@pytest.mark.parametrize("role", STAFF_ROLES)
def test_inactive_customers_never_lists_a_fresh_staff_account(app, db, monkeypatch, admin_claim_headers, role, user_type):
    """`individual_type` is the shape a bulk `assign_role` leaves, and the shape a door-created account
    takes once Task 7 deletes the `staff` stamp. With no role filter it would be listed as never ordered."""
    freeze_local_now(monkeypatch, WORKLIST_NOW)
    worker = make_customer(db, first_name="Ishchi", role=UserRole(role), user_type=user_type)
    control = make_customer(db, first_name="Mijoz")  # the same sign-up date, role customer, never ordered

    items = _inactive(app, admin_claim_headers, days_since=30, customer_type="all", include_never_ordered="true")

    assert items[control.id]["never_ordered"] is True
    assert worker.id not in items


def test_inactive_customers_never_lists_a_staff_roles_customer_who_never_ordered(app, db, monkeypatch, admin_claim_headers):
    """Dev 66/67: role customer, a driver role on the row, no order. Listed today as "never ordered";
    under D13 and O3 a staff member who never ordered is not a customer on this screen."""
    freeze_local_now(monkeypatch, WORKLIST_NOW)
    staff = make_customer(db, first_name="Akmal", staff_roles=["delivery_driver"])
    control = make_customer(db, first_name="Mijoz")
    assert StaffService.is_staff(staff)

    items = _inactive(app, admin_claim_headers, days_since=30, customer_type="all", include_never_ordered="true")

    assert items[control.id]["never_ordered"] is True
    assert staff.id not in items


def test_a_null_staff_roles_customer_stays_in_inactive_customers(app, db, monkeypatch, admin_claim_headers):
    freeze_local_now(monkeypatch, WORKLIST_NOW)
    customer = make_customer(db, first_name="Mijoz")
    sql_null_staff_roles(db, customer)

    items = _inactive(app, admin_claim_headers, days_since=30, customer_type="all", include_never_ordered="true")

    assert items[customer.id]["never_ordered"] is True


# -- neither payload publishes the retired type --------------------------------------------------


def test_no_analytics_row_or_map_pin_publishes_the_staff_type(app, db, monkeypatch, admin_claim_headers):
    freeze_local_now(monkeypatch, WORKLIST_NOW)
    legacy = make_customer(db, first_name="Bekzod", user_type=UserType.STAFF, staff_roles=["delivery_driver"])
    person = make_customer(db, first_name="Dilnoza")
    office = make_customer(
        db, first_name="Office", user_type=UserType.ENTITY, entity_subtype=EntitySubtype.WORKPLACE, company_name="Office LLC"
    )
    for user in (legacy, person, office):
        delivered_order(db, user, LAPSED_AT)

    items = _inactive(app, admin_claim_headers, days_since=30, customer_type="all", include_never_ordered="false")
    pins = [p for p in _pins(app, admin_claim_headers) if p["kind"] == "address"]

    assert {uid: items[uid]["customer_type"] for uid in (legacy.id, person.id, office.id)} == {
        legacy.id: UserType.INDIVIDUAL.value,
        person.id: UserType.INDIVIDUAL.value,
        office.id: UserType.ENTITY.value,
    }
    assert {p["userId"]: p["userType"] for p in pins if p["userId"] in (legacy.id, person.id, office.id)} == {
        legacy.id: UserType.INDIVIDUAL.value,
        person.id: UserType.INDIVIDUAL.value,
        office.id: UserType.ENTITY.value,
    }
    assert UserType.STAFF.value not in {row["customer_type"] for row in items.values()}
    assert UserType.STAFF.value not in {p["userType"] for p in pins}
