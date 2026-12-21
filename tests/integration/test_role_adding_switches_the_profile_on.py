"""Adding a role to somebody who is staff now gives a role that works (spec 2026-12-16 remove-from-staff §5.9): the old
profile is switched on again or a missing one is created, and a returning agent's pay goes on under the same checks as
Return to staff.

Four doors can add a role: the Roles tab, the Operators form (create and edit), whose roles box offers driver and sales
agent, and the extra roles of the driver form. Each is driven with the body it takes. Everybody who "left" here left and
came back through the real routes.
"""

from datetime import date

import pytest

from business_app.models.delivery import DeliveryPerson
from business_app.models.user import User
from shared.enums import UserRole
from tests.integration.sales_pay_builders import close_and_approve, local_at, move_clock, pay_audit
from tests.integration.staff_departure_builders import every_row, remove_from_staff, return_to_staff
from tests.integration.test_admin_order_reschedule import audit_events  # noqa: F401  (fixture)
from tests.integration.test_promotion_disconnects_telegram import staff_bot_sign_in
from tests.integration.test_return_to_staff_api import TELEGRAM, agent_profile, driver_profile
from tests.integration.test_return_to_staff_pay_api import (  # noqa: F401  (make_world and world are fixtures)
    START,
    come_back,
    dates_of,
    days,
    leave,
    make_world,
    unpaid_dates,
    world,
)

pytestmark = pytest.mark.integration

STAFF = "/api/v1/admin/staff"


def roles_tab(user_id, roles):
    return "PUT", f"{STAFF}/users/{user_id}/roles", {"staff_roles": roles}


def operator_edit_form(user_id, roles):
    return "PUT", f"{STAFF}/operators/{user_id}", {"status": "active", "staff_roles": roles}


def operator_create_form(user_id, roles):
    return "POST", f"{STAFF}/operators", {"user_id": user_id, "staff_roles": roles}


def driver_create_form(user_id, roles):
    return "POST", f"{STAFF}/delivery-persons", {"user_id": user_id, "staff_roles": roles}


def save(client, headers, call):
    method, url, body = call
    return client.open(url, method=method, json=body, headers=headers)


def saved(client, headers, call):
    response = save(client, headers, call)
    assert response.status_code in (200, 201), response.get_json()
    return response.get_json()["data"]


def roles_of(db, user_id):
    db.session.expire_all()
    return db.session.get(User, user_id).staff_roles


def driver_switches(user_id):
    profile = driver_profile(user_id)
    return profile.is_active, profile.is_available, profile.notifications_muted


@pytest.fixture
def former_driver_now_operator(client, db, admin_claim_headers, second_delivery_driver):
    """A driver who muted the bot, left, and came back as an operator: the driver profile stayed off."""
    second_delivery_driver.telegram_id = TELEGRAM
    driver_profile(second_delivery_driver.id).notifications_muted = True
    db.session.commit()
    user_id = second_delivery_driver.id
    remove_from_staff(client, admin_claim_headers, user_id)
    return_to_staff(client, admin_claim_headers, user_id, ["operator"])
    db.session.expire_all()
    assert driver_profile(user_id).is_active is False
    return user_id


def assert_drives_again(app, db, user_id):
    assert roles_of(db, user_id) == ["operator", "delivery_driver"]
    assert driver_switches(user_id) == (True, True, False)
    assert DeliveryPerson.query.filter_by(user_id=user_id).count() == 1
    signed_in = staff_bot_sign_in(app, TELEGRAM)
    assert signed_in.status_code == 200, signed_in.get_json()


def test_adding_driver_on_the_roles_tab_switches_the_old_profile_on(
    app, client, db, admin_claim_headers, former_driver_now_operator
):
    user_id = former_driver_now_operator

    data = saved(client, admin_claim_headers, roles_tab(user_id, ["operator", "delivery_driver"]))

    assert (data["staff_roles"], data["changed"]) == (["operator", "delivery_driver"], True)
    assert_drives_again(app, db, user_id)


@pytest.mark.parametrize("form", [operator_edit_form, operator_create_form])
def test_the_operator_form_does_the_same(app, client, db, admin_claim_headers, former_driver_now_operator, form):
    user_id = former_driver_now_operator

    data = saved(client, admin_claim_headers, form(user_id, ["operator", "delivery_driver"]))

    assert data["operator"]["staff_roles"] == ["operator", "delivery_driver"]
    assert_drives_again(app, db, user_id)


def test_adding_driver_creates_a_missing_profile(client, db, admin_claim_headers, operator_user):
    user_id = operator_user.id
    assert driver_profile(user_id) is None

    saved(client, admin_claim_headers, roles_tab(user_id, ["operator", "delivery_driver"]))

    assert roles_of(db, user_id) == ["operator", "delivery_driver"]
    profile = driver_profile(user_id)
    assert (profile.full_name, profile.phone) == ("Operator User", "+998901234571")
    assert driver_switches(user_id) == (True, True, False)


def test_the_operator_forms_new_phone_is_the_new_drivers_phone(client, db, admin_claim_headers, operator_user):
    """One save changes the phone and adds the role: the profile takes the saved phone."""
    user_id = operator_user.id
    method, url, body = operator_edit_form(user_id, ["operator", "delivery_driver"])

    saved(client, admin_claim_headers, (method, url, {**body, "phone": "+998901239077"}))

    db.session.expire_all()
    assert driver_profile(user_id).phone == "+998901239077"


def test_the_driver_forms_extra_role_gets_its_profile_too(client, db, admin_user, admin_claim_headers, operator_user):
    user_id, admin_id = operator_user.id, admin_user.id

    saved(client, admin_claim_headers, driver_create_form(user_id, ["sales_agent"]))

    assert roles_of(db, user_id) == ["operator", "delivery_driver", "sales_agent"]
    assert DeliveryPerson.query.filter_by(user_id=user_id).count() == 1
    agent = agent_profile(user_id)
    assert (agent.is_active, agent.created_by_user_id) == (True, admin_id)


@pytest.mark.parametrize("door", [roles_tab, operator_edit_form, operator_create_form])
def test_saving_the_same_roles_leaves_a_deactivated_driver_off(
    client, db, admin_claim_headers, second_delivery_driver, door
):
    second_delivery_driver.staff_roles = ["operator", "delivery_driver"]
    driver_profile(second_delivery_driver.id).is_active = False
    db.session.commit()
    user_id = second_delivery_driver.id

    saved(client, admin_claim_headers, door(user_id, ["operator", "delivery_driver"]))

    assert roles_of(db, user_id) == ["operator", "delivery_driver"]
    assert db.session.get(User, user_id).role == UserRole.DELIVERY_DRIVER
    assert driver_profile(user_id).is_active is False


# --------------------------------------------------------------------------- a paid agent gets the role back


def test_adding_sales_agent_with_a_pay_setup_is_an_admins_decision(
    world, db, manager_claim_headers, audit_events  # noqa: F811
):
    agent_id = world.agent.id
    move_clock(world, local_at(2026, 10, 14, 18))
    leave(world, agent_id, "2026-10-14")
    move_clock(world, local_at(2026, 10, 16, 9))
    come_back(world, agent_id, ["operator"])
    move_clock(world, local_at(2026, 10, 20, 9))
    adding = roles_tab(agent_id, ["operator", "sales_agent"])
    before = every_row(db)

    refused = save(world.client, manager_claim_headers, adding)

    assert refused.status_code == 403, refused.get_json()
    assert refused.get_json()["error_code"] == "STAFF_RETURN_REFUSED"
    assert refused.get_json()["details"]["reason"] == "admin_only"
    assert every_row(db) == before
    audit_events.clear()

    saved(world.client, world.headers, adding)

    assert roles_of(db, agent_id) == ["operator", "sales_agent"]
    assert agent_profile(agent_id).is_active is True
    assert dates_of(world, agent_id) == (START, None)
    assert unpaid_dates(world, agent_id) == days(date(2026, 10, 15), date(2026, 10, 19))
    ((_type, resource_id, old, new),) = pay_audit(audit_events, "employment_set")
    assert (resource_id, old["end"], new["end"]) == (str(agent_id), "2026-10-14", None)


@pytest.mark.parametrize("door", [roles_tab, operator_edit_form, operator_create_form, driver_create_form])
def test_adding_sales_agent_after_the_month_was_approved_is_refused(world, db, audit_events, door):  # noqa: F811
    agent_id = world.agent.id
    move_clock(world, local_at(2026, 10, 14, 18))
    leave(world, agent_id, "2026-10-14")
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 3, 12))
    come_back(world, agent_id, ["operator"])
    audit_events.clear()
    before = every_row(db)

    refused = save(world.client, world.headers, door(agent_id, ["operator", "sales_agent"]))

    assert refused.status_code == 409, refused.get_json()
    data = refused.get_json()["data"]
    assert data["error_code"] == "STAFF_RETURN_REFUSED"
    assert data["details"] == {"reason": "pay_month_approved", "months": ["2026-10"]}
    assert every_row(db) == before
    assert roles_of(db, agent_id) == ["operator"]
    assert dates_of(world, agent_id) == (START, date(2026, 10, 14))
    assert pay_audit(audit_events, "employment_set") == []
