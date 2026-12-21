"""The only active admin cannot be demoted or switched off (spec 2026-12-16 remove-from-staff §5.1 `last_admin`).

Without an active admin nobody can give a role, block an admin or change a setting, and only a script on the server
brings one back. `admin_account_guard.check_leaves_an_active_admin` refuses every write that would take the last one
out: bulk Assign role, the two staff forms and the two server commands. Bulk Deactivate and the Users page's status
are refused earlier for one's own account, so there the rule matters only in a race: test_last_admin_races_pg.py.
"""

import pytest

from business_app.models.sales import SalesAgentProfile
from business_app.models.user import User
from business_app.services.admin_account_guard import is_last_active_admin
from business_app.utils.password_security import hash_password
from shared.enums import UserRole, UserStatus
from tests.integration.test_admin_account_guard_api import ADMIN, assign_role, error_code, stored_account

pytestmark = pytest.mark.integration

LAST_ADMIN = "LAST_ADMIN"


def second_admin(db, status):
    user = User(
        email="second-admin@example.com",
        phone="+998901239080",
        password_hash=hash_password("SecondAdmin123!"),
        first_name="Barno",
        last_name="Admin",
        role=UserRole.ADMIN,
        status=status,
        is_verified=True,
    )
    db.session.add(user)
    db.session.commit()
    return user


def results_of(response):
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["results"]


def assert_refused(response, user_id, *, error="This is the only active admin", error_code=LAST_ADMIN, details=None):
    results = results_of(response)
    assert (results["success_count"], results["failed_count"]) == (0, 1), results
    published = {"details": details} if details is not None else {}
    assert results["errors"] == [{"user_id": user_id, "error": error, "error_code": error_code, **published}]


NEEDS_REMOVAL = {
    "error": "Admin User is staff. Use Remove from staff",
    "error_code": "STAFF_ROLE_NEEDS_REMOVAL",
    "details": {"roles": ["admin"]},  # C19: every staff role held, admin and manager included
}


@pytest.mark.parametrize(
    "role, refusal",
    [("manager", {}), ("operator", {}), ("customer", NEEDS_REMOVAL)],
    ids=["manager", "operator", "customer"],
)
def test_the_only_admin_cannot_demote_himself(client, db, admin_user, admin_claim_headers, role, refusal):
    """No staff member becomes a customer here, the last admin or not."""
    response = assign_role(client, admin_claim_headers, admin_user.id, role)

    assert_refused(response, admin_user.id, **refusal)
    assert stored_account(db, admin_user.id)[:2] == ("admin", "active")


@pytest.mark.parametrize("status", ["inactive", "banned"])
@pytest.mark.parametrize("form", ["operators", "sales-agents"])
def test_the_only_admin_cannot_switch_himself_off_on_a_staff_form(
    client, db, admin_user, admin_claim_headers, form, status
):
    """The owner also takes phone orders and sells, so both staff pages list him."""
    user_id = admin_user.id
    admin_user.staff_roles = ["operator", "sales_agent"]
    db.session.add(SalesAgentProfile(user_id=user_id, is_active=True, districts=[]))
    db.session.commit()

    response = client.put(f"{ADMIN}/staff/{form}/{user_id}", json={"status": status}, headers=admin_claim_headers)

    assert (response.status_code, error_code(response)) == (409, LAST_ADMIN), response.get_json()
    assert stored_account(db, user_id)[:2] == ("admin", "active")


@pytest.mark.parametrize("status", [UserStatus.INACTIVE, UserStatus.BANNED])
def test_an_inactive_second_admin_does_not_count(client, db, admin_user, admin_claim_headers, status):
    second_admin(db, status)

    response = assign_role(client, admin_claim_headers, admin_user.id, "manager")

    assert_refused(response, admin_user.id)
    assert stored_account(db, admin_user.id)[0] == "admin"


def test_with_a_second_active_admin_the_demotion_works(client, db, admin_user, admin_claim_headers):
    second_admin(db, UserStatus.ACTIVE)

    results = results_of(assign_role(client, admin_claim_headers, admin_user.id, "manager"))

    assert (results["success_count"], results["failed_count"]) == (1, 0), results
    assert stored_account(db, admin_user.id)[0] == "manager"


def test_an_inactive_admin_can_be_demoted_by_the_only_active_one(client, db, admin_user, admin_claim_headers):
    switched_off = second_admin(db, UserStatus.INACTIVE).id

    results = results_of(assign_role(client, admin_claim_headers, switched_off, "manager"))

    assert (results["success_count"], results["failed_count"]) == (1, 0), results
    assert stored_account(db, switched_off)[0] == "manager"


def test_giving_the_only_admin_the_admin_role_again_is_not_refused(client, db, admin_user, admin_claim_headers):
    results = results_of(assign_role(client, admin_claim_headers, admin_user.id, "admin"))

    assert (results["success_count"], results["failed_count"]) == (1, 0), results
    assert stored_account(db, admin_user.id)[:2] == ("admin", "active")


def test_the_command_line_refuses_too(app, db, admin_user, capsys):
    from scripts import admin_cli

    user_id, email = admin_user.id, admin_user.email

    assert admin_cli.change_user_role(app, email, "manager") is False
    assert stored_account(db, user_id)[:2] == ("admin", "active")
    assert admin_cli.deactivate_user(app, email) is False
    assert stored_account(db, user_id)[:2] == ("admin", "active")
    assert capsys.readouterr().out.count("This is the only active admin") == 2


def test_who_is_the_last_active_admin(db, admin_user, manager_user):
    assert is_last_active_admin(admin_user) is True
    assert is_last_active_admin(manager_user) is False

    second = second_admin(db, UserStatus.INACTIVE)
    assert (is_last_active_admin(admin_user), is_last_active_admin(second)) == (True, False)

    second.status = UserStatus.ACTIVE
    db.session.commit()
    assert (is_last_active_admin(admin_user), is_last_active_admin(second)) == (False, False)
