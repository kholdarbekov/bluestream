"""No form adds a role back, and the lists publish the real staff roles (spec 2026-12-16 §6.5, rows 1 to 3).

A person's real roles are `staff_roles` plus `users.role` when it is a staff-bot role. A driver or agent profile row
outlives the role: somebody who stopped working keeps one ("left over" below). Saving that profile, or ticking another
role for its owner, used to hand the old role back. Each door is driven with the body its admin page sends
(DeliveryPersons.js, SalesAgents.js, Operators.js, the Roles and Invite tabs of StaffManagement.js)."""

import pytest

from business_app.models.delivery import DeliveryPerson
from business_app.models.sales import SalesAgentProfile
from business_app.models.user import User
from business_app.services.staff_service import StaffService
from business_app.utils.password_security import hash_password
from shared.enums import UserRole, UserStatus

pytestmark = pytest.mark.integration

STAFF = "/api/v1/admin/staff"
PHONE = "+998901239081"


def make_person(db, *, role=UserRole.CUSTOMER, staff_roles=(), driver_profile=False, agent_profile=False):
    """One account; `staff_roles=None` stores no list at all, as accounts older than the column have."""
    user = User(
        phone=PHONE,
        password_hash=hash_password("StaffPassword123!"),
        first_name="Karim",
        last_name="Saidov",
        role=role,
        status=UserStatus.ACTIVE,
        staff_roles=None if staff_roles is None else list(staff_roles),
        is_verified=True,
    )
    db.session.add(user)
    db.session.flush()
    if driver_profile:
        db.session.add(DeliveryPerson(user_id=user.id, full_name="Karim Saidov", phone=PHONE, is_active=True))
    if agent_profile:
        db.session.add(SalesAgentProfile(user_id=user.id, is_active=True, districts=["yunusabad"]))
    db.session.commit()
    return user.id


def stored(db, user_id):
    """The account's role and staff roles as saved."""
    db.session.expire_all()
    user = db.session.get(User, user_id)
    return user.role, list(user.staff_roles or [])


def put_roles(client, headers, user_id, roles, *, status=200):
    response = client.put(f"{STAFF}/users/{user_id}/roles", json={"staff_roles": roles}, headers=headers)
    assert response.status_code == status, response.get_json()
    return response.get_json()["data"]


def needs_removal(*roles):
    """The `data` of a refused drop of `roles` (409)."""
    return {"error_code": "STAFF_ROLE_NEEDS_REMOVAL", "details": {"roles": list(roles)}}


@pytest.mark.parametrize("is_active", [True, False])
def test_saving_a_left_over_driver_profile_does_not_make_the_person_staff(client, db, admin_claim_headers, is_active):
    user_id = make_person(db, driver_profile=True)
    profile_id = DeliveryPerson.query.filter_by(user_id=user_id).one().id

    response = client.put(
        f"{STAFF}/delivery-persons/{profile_id}",
        json={
            "full_name": "Karim Saidov",
            "phone": PHONE,
            "email": None,
            "vehicle_type": "van",
            "vehicle_number": "01A777AA",
            "working_hours_start": "09:00",
            "working_hours_end": "18:00",
            "is_active": is_active,
            "is_available": False,
        },
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()
    assert stored(db, user_id) == (UserRole.CUSTOMER, [])
    assert response.get_json()["data"]["delivery_person"]["staff_roles"] == []
    profile = db.session.get(DeliveryPerson, profile_id)
    assert (profile.vehicle_number, profile.is_active) == ("01A777AA", is_active)


def test_saving_a_left_over_agent_profile_does_not_make_the_person_staff(client, db, admin_claim_headers):
    user_id = make_person(db, agent_profile=True)

    response = client.put(
        f"{STAFF}/sales-agents/{user_id}",
        json={
            "full_name": "Karim Saidov",
            "phone": PHONE,
            "email": None,
            "districts": ["chilanzar"],
            "weekly_new_outlet_target": 4,
            "employment_type": "employee",
            "notes": "Left in November",
        },
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()
    assert stored(db, user_id) == (UserRole.CUSTOMER, [])
    assert response.get_json()["data"]["sales_agent"]["staff_roles"] == []
    profile = SalesAgentProfile.query.filter_by(user_id=user_id).one()
    assert (profile.districts, profile.weekly_new_outlet_target, profile.notes) == (
        ["chilanzar"],
        4,
        "Left in November",
    )


def test_the_roles_tab_does_not_add_a_left_over_profiles_role(client, db, admin_claim_headers):
    user_id = make_person(db, driver_profile=True, agent_profile=True)

    data = put_roles(client, admin_claim_headers, user_id, ["operator"])

    assert set(data) == {"user", "staff_roles", "changed"}
    assert (data["staff_roles"], data["changed"], data["user"]["id"]) == (["operator"], True, user_id)
    assert stored(db, user_id) == (UserRole.CUSTOMER, ["operator"])


def test_dropping_a_held_profile_role_is_refused_and_the_answer_names_it(client, db, admin_claim_headers):
    user_id = make_person(db, staff_roles=["delivery_driver", "operator"], driver_profile=True)

    data = put_roles(client, admin_claim_headers, user_id, ["operator"], status=409)

    assert data == needs_removal("delivery_driver")
    assert stored(db, user_id) == (UserRole.CUSTOMER, ["delivery_driver", "operator"])


def test_dropping_a_role_held_by_the_account_itself_is_refused(client, db, admin_claim_headers):
    user_id = make_person(db, role=UserRole.OPERATOR, staff_roles=["operator"])

    data = put_roles(client, admin_claim_headers, user_id, ["delivery_driver"], status=409)

    assert data == needs_removal("operator")
    assert stored(db, user_id) == (UserRole.OPERATOR, ["operator"])


def test_an_operator_role_ticked_here_can_be_unticked(client, db, admin_claim_headers):
    user_id = make_person(db, staff_roles=["operator", "delivery_driver"])

    data = put_roles(client, admin_claim_headers, user_id, ["delivery_driver"])

    assert (data["staff_roles"], data["changed"]) == (["delivery_driver"], True)
    assert stored(db, user_id) == (UserRole.CUSTOMER, ["delivery_driver"])


@pytest.mark.parametrize(
    "sent, status, answered",
    [({"staff_roles": ["operator"]}, 409, needs_removal("sales_agent")), ({}, 200, [])],
    ids=["roles_box_sent", "no_roles_sent"],
)
def test_the_operator_form_names_the_role_it_will_not_drop(client, db, admin_claim_headers, sent, status, answered):
    """Without the roles box nobody asked to drop anything: the edit is saved, and nothing was "kept"."""
    user_id = make_person(db, staff_roles=["operator", "sales_agent"], agent_profile=True)

    response = client.put(
        f"{STAFF}/operators/{user_id}",
        json={"first_name": "Karim", "last_name": "Saidov", "phone": PHONE, "email": None, **sent},
        headers=admin_claim_headers,
    )

    assert response.status_code == status, response.get_json()
    data = response.get_json()["data"]
    assert (data["kept_roles"] if status == 200 else data) == answered
    assert stored(db, user_id) == (UserRole.CUSTOMER, ["operator", "sales_agent"])


def test_the_three_lists_publish_the_same_real_roles(client, db, admin_claim_headers):
    user_id = make_person(
        db,
        role=UserRole.DELIVERY_DRIVER,
        staff_roles=["operator", "sales_agent"],
        driver_profile=True,
        agent_profile=True,
    )

    published = {}
    for page, id_key in (("delivery-persons", "user_id"), ("operators", "id"), ("sales-agents", "user_id")):
        response = client.get(f"{STAFF}/{page}?page=1&per_page=100", headers=admin_claim_headers)
        assert response.status_code == 200, response.get_json()
        (row,) = [item for item in response.get_json()["data"]["items"] if item[id_key] == user_id]
        published[page] = sorted(row["staff_roles"])

    real_roles = ["delivery_driver", "operator", "sales_agent"]
    assert published == {"delivery-persons": real_roles, "operators": real_roles, "sales-agents": real_roles}


def test_an_invite_reads_the_real_roles(client, db, admin_claim_headers):
    user_id = make_person(db, role=UserRole.OPERATOR, staff_roles=None)

    response = client.post(
        f"{STAFF}/invite-link", json={"user_id": user_id, "role": "operator"}, headers=admin_claim_headers
    )

    assert response.status_code == 200, response.get_json()
    data = response.get_json()["data"]
    assert data["invite_token"]
    assert data["staff_roles"] == ["operator"]
    assert StaffService._consume_invite_payload(data["invite_token"])["staff_roles"] == ["operator"]
