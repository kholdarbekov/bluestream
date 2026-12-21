"""REAL POSTGRES: two admins take each other out at the same moment (spec 2026-12-16 remove-from-staff §5.1).

Each request alone is fine: the other admin is still active. `check_leaves_an_active_admin` locks every admin row in
one statement, in id order, so the second request waits for the first, reads the rows again and is refused
`LAST_ADMIN`. One active admin is always left.

The first request is held after the guard's lock and before it ends the other admin's logins: held any later, the
second request would be a 401 and never reach the guard.

Run: bash scripts/precommit-backend-tests.sh -n0 tests/integration/test_last_admin_races_pg.py
"""

import pytest

from business_app.models.user import User
from business_app.services.session_revocation_service import SessionRevocationService
from business_app.services.staff_service import StaffService
from shared.enums import UserRole, UserStatus, UserType
from tests.integration.pg_race_harness import admin_bearer, double_tap, make_user, tables_waited_on

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

ADMIN = "/api/v1/admin"
LAST_ADMIN = "LAST_ADMIN"


@pytest.fixture
def two_admins(pg_db):
    """`[(id, headers), (id, headers)]` of the only two active admins."""
    assert User.query.filter_by(role=UserRole.ADMIN).count() == 0
    phones = ("+998901258001", "+998901258002")
    admins = [make_user(pg_db, phone, role=UserRole.ADMIN, user_type=UserType.STAFF) for phone in phones]
    return [(admin.id, admin_bearer(admin)) for admin in admins]


def bulk(headers, action, user_id, **parameters):
    """The Users page's bulk action on one person, as `call(client)`."""
    body = {"action": action, "target_type": "user", "target_ids": [user_id], "parameters": parameters}
    return lambda client: client.post(f"{ADMIN}/bulk-actions", json=body, headers=headers)


def switch_off_on_the_status_route(headers, user_id):
    body = {"status": "inactive", "reason": ""}
    return lambda client: client.put(f"{ADMIN}/users/{user_id}/status", json=body, headers=headers)


def assert_bulk_done(answer):
    status, body = answer
    results = body["data"]["results"]
    assert (status, results["success_count"], results["failed_count"]) == (200, 1, 0), body


def assert_bulk_refused(answer, user_id):
    status, body = answer
    results = body["data"]["results"]
    assert (status, results["success_count"], results["failed_count"]) == (200, 0, 1), body
    assert [(e["user_id"], e["error_code"]) for e in results["errors"]] == [(user_id, LAST_ADMIN)], body


def active_admin_ids(pg_db):
    pg_db.session.expire_all()
    rows = User.query.filter_by(role=UserRole.ADMIN, status=UserStatus.ACTIVE).all()
    return [user.id for user in rows]


def test_two_admins_demoting_each_other_leave_one(pg_app, pg_db, monkeypatch, two_admins):
    (first_id, first_headers), (second_id, second_headers) = two_admins
    waited_on = []

    demoted, refused = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=SessionRevocationService,
        held_method="roles_of",
        first_tap=bulk(first_headers, "assign_role", second_id, role="manager"),
        second_tap=bulk(second_headers, "assign_role", first_id, role="manager"),
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
    )

    assert_bulk_done(demoted)
    assert_bulk_refused(refused, first_id)
    assert active_admin_ids(pg_db) == [first_id]
    assert waited_on == [["users"]]


@pytest.mark.parametrize("door", ["status_route", "bulk_deactivate"])
def test_two_admins_switching_each_other_off_leave_one(pg_app, pg_db, monkeypatch, two_admins, door):
    (first_id, first_headers), (second_id, second_headers) = two_admins
    if door == "status_route":
        first_tap = switch_off_on_the_status_route(first_headers, second_id)
        second_tap = switch_off_on_the_status_route(second_headers, first_id)
    else:
        first_tap = bulk(first_headers, "deactivate", second_id)
        second_tap = bulk(second_headers, "deactivate", first_id)
    waited_on = []

    done, refused = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StaffService,
        held_method="assert_driver_can_be_deactivated",
        first_tap=first_tap,
        second_tap=second_tap,
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
    )

    if door == "status_route":
        assert done[0] == 200, done
        assert (refused[0], refused[1]["data"]["error_code"]) == (409, LAST_ADMIN), refused
    else:
        assert_bulk_done(done)
        assert_bulk_refused(refused, first_id)
    assert active_admin_ids(pg_db) == [first_id]
    assert waited_on == [["users"]]


# --------------------------------------------------------------------------- the account locked before the admins


def switch_off_on_the_operator_form(headers, user_id):
    """The Operators page's Save, with the status set to inactive, as `call(client)`."""
    return lambda client: client.put(f"{ADMIN}/staff/operators/{user_id}", json={"status": "inactive"}, headers=headers)


@pytest.fixture
def two_operator_admins(pg_db, two_admins):
    """The two admins also hold the operator role, so each has an Operators form."""
    for admin_id, _headers in two_admins:
        pg_db.session.get(User, admin_id).staff_roles = ["operator"]
    pg_db.session.commit()
    return two_admins


@pytest.mark.parametrize("first_door", ["operator_form", "bulk_demote"])
def test_a_form_that_locks_the_account_first_never_deadlocks(
    pg_app, pg_db, monkeypatch, two_operator_admins, first_door
):
    """E33, E35: the first request has locked the other admin's account (`lock_account`) and not yet asked whether one
    admin stays; the second does the same the other way round. Each took the admins' rows in id order in that one
    statement, so the second waits for the first, then is refused LAST_ADMIN: never a deadlock and a 500."""
    (first_id, first_headers), (second_id, second_headers) = two_operator_admins
    if first_door == "operator_form":
        first_tap = switch_off_on_the_operator_form(first_headers, second_id)
    else:
        first_tap = bulk(first_headers, "assign_role", second_id, role="manager")
    waited_on = []

    done, refused = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StaffService,
        held_method="lock_account",
        first_tap=first_tap,
        second_tap=switch_off_on_the_operator_form(second_headers, first_id),
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
    )

    if first_door == "operator_form":
        assert done[0] == 200, done
    else:
        assert_bulk_done(done)
    assert (refused[0], refused[1]["data"]["error_code"]) == (409, LAST_ADMIN), refused
    assert active_admin_ids(pg_db) == [first_id]
    assert waited_on == [["users"]]
