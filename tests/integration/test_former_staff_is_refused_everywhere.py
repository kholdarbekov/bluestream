"""The older admin doors refuse former staff and point to Return to staff, and refuse to take a role away that only
Remove from staff takes (spec 2026-12-16 remove-from-staff §5.8, §6.5).

Everybody former here left through the real removal. Each door is driven with the body its page sends (Operators.js,
DeliveryPersons.js, SalesAgents.js, the Roles and Invite tabs of StaffManagement.js, the Users page). The Users page
stays open for former staff: that is how their phone number is freed for a new hire.
"""

from types import SimpleNamespace

import pytest

from business_app.models.delivery import DeliveryPerson
from business_app.models.user import User
from business_app.services.staff_service import StaffService
from business_app.utils.timezone_utils import get_utc_now
from shared.enums import UserRole
from tests.integration.staff_departure_builders import every_row, make_departure, remove_from_staff
from tests.integration.test_return_to_staff_api import a_driver, driver_profile
from tests.integration.test_staff_roles_are_real_api import make_person, stored

pytestmark = pytest.mark.integration

ADMIN = "/api/v1/admin"
STAFF = f"{ADMIN}/staff"
NEW_PHONE = "+998901239090"
NEEDS_REMOVAL = "STAFF_ROLE_NEEDS_REMOVAL"


@pytest.fixture
def leaves(request, client, admin_claim_headers):
    """`leaves("driver")`: that conftest person, removed from staff, as plain facts."""
    fixtures = {"driver": "second_delivery_driver", "operator": "operator_user", "agent": "sales_agent_user"}

    def _leaves(kind):
        user = request.getfixturevalue(fixtures[kind])
        person = SimpleNamespace(id=user.id, name=user.full_name, phone=user.phone, email=user.email)
        remove_from_staff(client, admin_claim_headers, person.id)
        return person

    return _leaves


def refusal(response):
    """`(status, code, details)` of a refusal, from either error envelope of the admin API."""
    body = response.get_json()
    facts = body if "error_code" in body else (body.get("data") or {})
    return response.status_code, facts.get("error_code"), facts.get("details")


def former(person):
    return 409, "STAFF_FORMER", {"user_id": person.id, "name": person.name}


def assert_refused(db, send, expected):
    """`send()` is answered with `expected`, and not one row changes: role, staff roles, name, email, profile
    switches and the open departure included."""
    before = every_row(db)
    response = send()
    assert refusal(response) == expected, response.get_json()
    assert every_row(db) == before
    return response


def driver_form(person_id):
    body = {
        "full_name": "Renamed Person",
        "phone": NEW_PHONE,
        "email": "renamed@example.com",
        "employee_id": None,
        "vehicle_type": "van",
        "vehicle_number": "01A777AA",
        "is_active": True,
        "is_available": True,
    }
    return f"{STAFF}/delivery-persons/{driver_profile(person_id).id}", body


def operator_form(person_id, roles=("operator",)):
    body = {
        "first_name": "Renamed",
        "last_name": "Person",
        "phone": NEW_PHONE,
        "email": "renamed@example.com",
        "status": "active",
        "staff_roles": list(roles),
    }
    return f"{STAFF}/operators/{person_id}", body


def agent_form(person_id):
    body = {
        "full_name": "Renamed Person",
        "phone": NEW_PHONE,
        "email": "renamed@example.com",
        "districts": ["yunusabad"],
        "weekly_new_outlet_target": 4,
        "employment_type": "employee",
        "notes": "Back again",
    }
    return f"{STAFF}/sales-agents/{person_id}", body


def roles_tab(person_id, roles=("operator",)):
    return f"{STAFF}/users/{person_id}/roles", {"staff_roles": list(roles)}


def bulk_assign(client, headers, user_ids, role):
    """The Users page's Assign role. Returns its results."""
    body = {"action": "assign_role", "target_type": "user", "target_ids": user_ids, "parameters": {"role": role}}
    response = client.post(f"{ADMIN}/bulk-actions", json=body, headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["results"]


# --------------------------------------------------------------------------- former staff


@pytest.mark.parametrize("kind, form", [("driver", driver_form), ("operator", operator_form), ("agent", agent_form)])
def test_edit_forms_refuse(client, db, admin_claim_headers, leaves, kind, form):
    person = leaves(kind)
    url, body = form(person.id)

    response = assert_refused(db, lambda: client.put(url, json=body, headers=admin_claim_headers), former(person))

    assert response.get_json()["message"] == f"{person.name} is former staff. Use Return to staff"


@pytest.mark.parametrize("kind", ["driver", "operator", "agent"])
def test_roles_tab_refuses(client, db, admin_claim_headers, leaves, kind):
    person = leaves(kind)
    url, body = roles_tab(person.id)

    assert_refused(db, lambda: client.put(url, json=body, headers=admin_claim_headers), former(person))


@pytest.mark.parametrize("by", ["phone", "user_id"])
@pytest.mark.parametrize(
    "kind, form", [("driver", "delivery-persons"), ("operator", "operators"), ("agent", "sales-agents")]
)
def test_create_forms_refuse_by_phone_and_by_id(client, db, admin_claim_headers, leaves, kind, form, by):
    """Not "profile already exists": the office would look for a driver who is not on the list."""
    person = leaves(kind)
    who = {"phone": person.phone} if by == "phone" else {"user_id": person.id}
    body = {**who, "full_name": "New Hire", "email": "new-hire@example.com"}

    assert_refused(db, lambda: client.post(f"{STAFF}/{form}", json=body, headers=admin_claim_headers), former(person))


def test_switch_mute_and_invite_refuse(client, db, admin_claim_headers, leaves):
    agent, driver, operator = leaves("agent"), leaves("driver"), leaves("operator")
    profile_id = driver_profile(driver.id).id

    assert_refused(
        db,
        lambda: client.put(
            f"{STAFF}/sales-agents/{agent.id}/active", json={"is_active": True}, headers=admin_claim_headers
        ),
        former(agent),
    )
    assert_refused(
        db,
        lambda: client.put(
            f"{STAFF}/delivery-persons/{profile_id}/mute", json={"muted": False}, headers=admin_claim_headers
        ),
        former(driver),
    )
    for body in ({"user_id": operator.id, "role": "operator"}, {"user_id": operator.id}):
        invite = assert_refused(
            db,
            lambda: client.post(f"{STAFF}/invite-link", json=body, headers=admin_claim_headers),
            former(operator),
        )
        assert "invite_token" not in invite.get_data(as_text=True)


@pytest.mark.parametrize("role", ["admin", "manager", "operator", "customer"])
def test_bulk_refuses(client, db, admin_claim_headers, leaves, sample_user, role):
    person, customer_id = leaves("operator"), sample_user.id

    results = bulk_assign(client, admin_claim_headers, [person.id, customer_id], role)

    assert (results["success_count"], results["failed_count"]) == (1, 1), results
    assert results["errors"] == [
        {
            "user_id": person.id,
            "error": "Operator User is former staff. Use Return to staff",
            "error_code": "STAFF_FORMER",
            "details": {"user_id": person.id, "name": "Operator User"},
        }
    ]
    assert stored(db, person.id) == (UserRole.CUSTOMER, [])
    assert stored(db, customer_id)[0] == UserRole(role)


@pytest.mark.parametrize("held_in", ["users.role", "staff_roles"])
def test_bulk_does_not_make_a_staff_member_a_customer(client, db, admin_claim_headers, operator_user, held_in):
    role, staff_roles = (UserRole.OPERATOR, []) if held_in == "users.role" else (UserRole.CUSTOMER, ["operator"])
    operator_user.role, operator_user.staff_roles = role, staff_roles
    db.session.commit()
    operator_id = operator_user.id

    results = bulk_assign(client, admin_claim_headers, [operator_id], "customer")

    assert (results["success_count"], results["failed_count"]) == (0, 1), results
    assert results["errors"] == [
        {
            "user_id": operator_id,
            "error": "Operator User is staff. Use Remove from staff",
            "error_code": NEEDS_REMOVAL,
            # C19: what the page words the refusal with ("A role cannot be taken away here (Operator)").
            "details": {"roles": ["operator"]},
        }
    ]
    assert stored(db, operator_id) == (role, staff_roles)


def test_bulk_asks_under_the_lock(client, db, monkeypatch, admin_user, admin_claim_headers, operator_user):
    """The request read the operator while a colleague was removing him: it waits, then reads him again."""
    operator_id, original = operator_user.id, StaffService.lock_account

    def lock_after_the_removal(user_id):
        make_departure(db, operator_user, actor=admin_user, left_at=get_utc_now())
        db.session.query(User).filter_by(id=operator_id).update(
            {"role": UserRole.CUSTOMER, "staff_roles": []}, synchronize_session=False
        )
        db.session.commit()
        return original(user_id)

    monkeypatch.setattr(StaffService, "lock_account", staticmethod(lock_after_the_removal))

    results = bulk_assign(client, admin_claim_headers, [operator_id], "manager")

    assert [(e["user_id"], e["error_code"]) for e in results["errors"]] == [(operator_id, "STAFF_FORMER")], results
    assert stored(db, operator_id) == (UserRole.CUSTOMER, [])


def test_current_staff_still_move_between_roles(client, db, admin_claim_headers, operator_user, manager_user):
    operator_id, manager_id = operator_user.id, manager_user.id

    for user_id, role in ((operator_id, "manager"), (manager_id, "operator")):
        results = bulk_assign(client, admin_claim_headers, [user_id], role)
        assert (results["success_count"], results["failed_count"]) == (1, 0), results
        assert stored(db, user_id)[0] == UserRole(role)


def test_command_line_refuses(app, db, capsys, leaves, manager_user):
    from scripts import admin_cli

    person, manager_email = leaves("operator"), manager_user.email
    before = every_row(db)

    assert admin_cli.change_user_role(app, person.email, "manager") is False
    assert admin_cli.change_user_role(app, manager_email, "customer") is False

    assert every_row(db) == before
    printed = capsys.readouterr().out
    assert "Operator User is former staff. Use Return to staff" in printed
    assert "Malika Menejer is staff. Use Remove from staff" in printed


# --------------------------------------------------------------------------- a role only a removal takes away


@pytest.mark.parametrize(
    "form, role, held, sent, refused",
    [
        (roles_tab, UserRole.CUSTOMER, ["delivery_driver", "operator"], ["operator"], ["delivery_driver"]),
        (roles_tab, UserRole.CUSTOMER, ["operator", "sales_agent"], ["operator"], ["sales_agent"]),
        (roles_tab, UserRole.OPERATOR, ["operator"], ["delivery_driver"], ["operator"]),
        (
            roles_tab,
            UserRole.OPERATOR,
            ["delivery_driver", "operator", "sales_agent"],
            ["sales_agent"],
            ["delivery_driver", "operator"],
        ),
        (operator_form, UserRole.CUSTOMER, ["delivery_driver", "operator"], ["operator"], ["delivery_driver"]),
        (operator_form, UserRole.OPERATOR, ["operator", "sales_agent"], ["operator"], ["sales_agent"]),
    ],
    ids=[
        "roles tab: driver",
        "roles tab: agent",
        "roles tab: the account's own operator role, with another one added",
        "roles tab: two at once",
        "operators form: driver",
        "operators form: agent",
    ],
)
def test_dropping_a_role_is_refused(client, db, admin_claim_headers, form, role, held, sent, refused):
    """With or without a profile row behind it: nobody here has one. Nothing of the request is saved."""
    url, body = form(make_person(db, role=role, staff_roles=held), sent)

    assert_refused(
        db,
        lambda: client.put(url, json=body, headers=admin_claim_headers),
        (409, NEEDS_REMOVAL, {"roles": refused}),
    )


def test_a_ticked_operator_role_can_be_unticked(client, db, admin_claim_headers):
    user_id = make_person(
        db, role=UserRole.DELIVERY_DRIVER, staff_roles=["delivery_driver", "operator"], driver_profile=True
    )
    url, body = roles_tab(user_id, ["delivery_driver"])

    response = client.put(url, json=body, headers=admin_claim_headers)

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"]["staff_roles"] == ["delivery_driver"]
    assert stored(db, user_id) == (UserRole.DELIVERY_DRIVER, ["delivery_driver"])


def test_the_operators_list_round_trips(client, db, admin_claim_headers):
    """The form sends back the roles the list published. `staff_roles` alone does not name the driver role here, so a
    list built from it would make every save of this person a refused drop."""
    user_id = make_person(db, role=UserRole.DELIVERY_DRIVER, staff_roles=["operator"], driver_profile=True)
    listed = client.get(f"{STAFF}/operators?page=1&per_page=100", headers=admin_claim_headers).get_json()
    (row,) = [item for item in listed["data"]["items"] if item["id"] == user_id]
    url, body = operator_form(user_id, row["staff_roles"])

    response = client.put(url, json=body, headers=admin_claim_headers)

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"]["kept_roles"] == []
    assert sorted(stored(db, user_id)[1]) == ["delivery_driver", "operator"]
    assert db.session.get(User, user_id).phone == NEW_PHONE


# --------------------------------------------------------------------------- what a former employee still holds


def test_a_taken_employee_number_names_its_holder(
    client, db, admin_claim_headers, leaves, second_delivery_driver, sample_user
):
    driver_profile(second_delivery_driver.id).employee_id = "D-7"
    db.session.commit()
    holder, customer_phone = leaves("driver"), sample_user.phone
    working_id = driver_profile(a_driver(db, None).id).id

    def create(phone):
        body = {"full_name": "New Hire", "phone": phone, "employee_id": " D-7 "}
        return client.post(f"{STAFF}/delivery-persons", json=body, headers=admin_claim_headers)

    def edit(employee_id):
        body = {"full_name": "Renamed Person", "employee_id": employee_id}
        return client.put(f"{STAFF}/delivery-persons/{working_id}", json=body, headers=admin_claim_headers)

    for send in (lambda: create(NEW_PHONE), lambda: create(customer_phone), lambda: edit("D-7")):
        before = every_row(db)
        response = send()
        assert (response.status_code, response.get_json()["message"]) == (
            400,
            "Employee ID already exists: Second Driver",
        )
        assert every_row(db) == before

    assert_refused(db, lambda: create(holder.phone), former(holder))

    for _ in range(2):  # his own number is not "taken" when his form is saved again
        assert edit("D-8").status_code == 200
    assert db.session.get(DeliveryPerson, working_id).employee_id == "D-8"


def test_the_number_can_be_freed_for_a_new_hire(client, db, admin_claim_headers, leaves):
    person = leaves("operator")
    users_page = {"phone": NEW_PHONE, "first_name": "Operator", "last_name": "User", "email": person.email}

    freed = client.put(f"{ADMIN}/users/{person.id}", json=users_page, headers=admin_claim_headers)
    assert freed.status_code == 200, freed.get_json()
    hired = client.post(
        f"{STAFF}/operators",
        json={"first_name": "New", "last_name": "Hire", "phone": person.phone, "staff_roles": ["operator"]},
        headers=admin_claim_headers,
    )

    assert hired.status_code == 201, hired.get_json()
    hired_id = hired.get_json()["data"]["operator"]["id"]
    assert hired_id != person.id
    assert stored(db, hired_id) == (UserRole.OPERATOR, ["operator"])
    assert stored(db, person.id) == (UserRole.CUSTOMER, [])
    assert db.session.get(User, person.id).phone == NEW_PHONE
