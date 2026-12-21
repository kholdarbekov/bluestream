"""REAL POSTGRES: a staff-bot login while the account's roles change (spec 2026-12-16 remove-from-staff §6.4).

The login writes `users.staff_roles` back whenever the stored list lacks the role `users.role` gives. It read both
before it waited for anything, so a login that landed after a removal made the person staff again. It now takes the
users row FOR NO KEY UPDATE as soon as it knows whose it is, and decides on what it reads there:

* Behind a removal it answers STAFF_NO_ROLE, gives no token and writes
  nothing, for a linked Telegram and for an invite.
* A removal behind a login gives way to it, and has the last word on the roles when pressed again.
* Behind a promotion to admin the Telegram is no longer linked (STAFF_TELEGRAM_NOT_APPROVED), and the invite a manager
  made is no longer good (STAFF_INVALID_INVITE_TOKEN).
* A promotion behind a login waits for it, then disconnects the Telegram that login linked and ends the login
  (`StaffService.set_account_role` reads the users row again under the same lock).

Run: bash scripts/precommit-backend-tests.sh -n0 tests/integration/test_staff_departure_login_race_pg_e2e.py
"""

import pytest

from business_app.models.user import User
from business_app.services.staff_service import StaffService
from shared.enums import UserRole
from tests.integration.pg_race_harness import double_tap, tables_waited_on
from tests.integration.staff_departure_races import ahead_of_a_removal, behind_a_removal, office, removes
from tests.integration.test_promotion_disconnects_telegram import invite, staff_bot_sign_in
from tests.integration.test_van_stock_races_pg_e2e import _office
from tests.integration.trip_unit_builders import trip_driver

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

BULK_ACTIONS = "/api/v1/admin/bulk-actions"
TELEGRAM = "900005701"


def _kamol_signs_in(pg_app, pg_db, door):
    """Kamol, a driver by `users.role` alone (`staff_roles` is empty), and what the staff bot sends when he opens it:
    from his linked Telegram, or from a manager's invite with no Telegram linked yet. `(his id, call)`."""
    kamol = trip_driver(pg_db, "Kamol", telegram_id=TELEGRAM)
    kamol_id, invite_token = kamol.id, None
    if door == "invite":
        # The page makes an invite only for an account whose list holds a role; the list is emptied below.
        kamol.telegram_id, kamol.staff_roles = None, ["delivery_driver"]
        pg_db.session.commit()
        _manager, headers = _office(pg_db, "+998901257001", UserRole.MANAGER)
        invite_token = invite(pg_app.test_client(), headers, kamol_id)
    kamol = pg_db.session.get(User, kamol_id)
    kamol.staff_roles = []
    pg_db.session.commit()
    assert (kamol.role, kamol.staff_roles) == (UserRole.DELIVERY_DRIVER, [])
    return kamol_id, lambda _client: staff_bot_sign_in(pg_app, TELEGRAM, invite_token)


def _promotes(user_id, headers):
    """What the Users page sends for Assign role, Admin, as `call(client)`."""
    body = {"action": "assign_role", "target_type": "user", "target_ids": [user_id], "parameters": {"role": "admin"}}
    return lambda client: client.post(BULK_ACTIONS, json=body, headers=headers)


def _account(pg_db, user_id):
    """`(role, staff_roles, telegram_id)` as committed."""
    pg_db.session.expire_all()
    user = pg_db.session.get(User, user_id)
    return user.role, user.staff_roles, user.telegram_id


def _assert_refused(status, body, code):
    assert (status, body.get("error_code")) == (403, code), body
    assert "access_token" not in str(body), body


@pytest.mark.parametrize("door", ["telegram", "invite"])
def test_a_login_behind_a_removal_gets_no_token_and_writes_no_role(pg_app, pg_db, monkeypatch, door):
    """Kamol opens the staff bot while the office removes him."""
    admin = office(pg_db)
    kamol_id, signs_in = _kamol_signs_in(pg_app, pg_db, door)

    (status, body), waited_on = behind_a_removal(pg_app, pg_db, monkeypatch, admin, kamol_id, signs_in)

    # A removal keeps the Telegram (it is also his customer login); a refused invite links none.
    assert _account(pg_db, kamol_id) == (UserRole.CUSTOMER, [], TELEGRAM if door == "telegram" else None)
    _assert_refused(status, body, "STAFF_NO_ROLE")
    assert waited_on == ["users"]


def test_a_removal_behind_a_login_gives_way_to_it(pg_app, pg_db, monkeypatch):
    """Kamol's login came first, held once it has read his roles: the removal gives way, the login writes the list.
    Pressed again, the removal takes that list away."""
    admin = office(pg_db)
    kamol_id, signs_in = _kamol_signs_in(pg_app, pg_db, "telegram")

    status, body = ahead_of_a_removal(
        pg_app, pg_db, monkeypatch, admin, kamol_id, signs_in, owner=StaffService, held_method="_extract_staff_roles"
    )

    assert status == 200, body
    assert body["data"]["user"]["staff_roles"] == ["delivery_driver"]
    assert _account(pg_db, kamol_id) == (UserRole.DELIVERY_DRIVER, ["delivery_driver"], TELEGRAM)
    assert removes(admin, kamol_id)(pg_app.test_client()).status_code == 200
    assert _account(pg_db, kamol_id) == (UserRole.CUSTOMER, [], TELEGRAM)


@pytest.mark.parametrize(
    "door, code", [("telegram", "STAFF_TELEGRAM_NOT_APPROVED"), ("invite", "STAFF_INVALID_INVITE_TOKEN")]
)
def test_a_login_behind_a_promotion_is_not_approved(pg_app, pg_db, monkeypatch, door, code):
    """The Users page makes Kamol an admin while someone signs in as him. The promotion disconnects the Telegram, so
    whoever holds it must not get an admin's login; nor must whoever holds an invite a manager made."""
    _admin, headers = _office(pg_db, "+998901257002", UserRole.ADMIN)
    kamol_id, signs_in = _kamol_signs_in(pg_app, pg_db, door)
    waited_on = []

    promoted, (status, body) = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StaffService,
        held_method="set_account_role",
        first_tap=_promotes(kamol_id, headers),
        second_tap=signs_in,
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
        must_wait=False,
    )

    assert (promoted[0], promoted[1]["data"]["results"]["success_count"]) == (200, 1), promoted
    assert _account(pg_db, kamol_id) == (UserRole.ADMIN, [], None)
    _assert_refused(status, body, code)
    assert waited_on == [["users"]]


@pytest.mark.parametrize("door", ["telegram", "invite"])
def test_a_promotion_behind_a_login_disconnects_it(pg_app, pg_db, monkeypatch, door):
    """Someone signs in as Kamol a moment before the Users page makes him an admin. The promotion read the account
    before the login was saved, so it must read it again: whoever signed in (with a manager's invite, maybe not Kamol)
    keeps neither the Telegram link nor the login."""
    _admin, headers = _office(pg_db, "+998901257003", UserRole.ADMIN)
    kamol_id, signs_in = _kamol_signs_in(pg_app, pg_db, door)
    waited_on = []

    (status, body), promoted = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StaffService,
        held_method="_extract_staff_roles",
        first_tap=signs_in,
        second_tap=_promotes(kamol_id, headers),
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
    )

    assert status == 200, body
    assert (promoted[0], promoted[1]["data"]["results"]["success_count"]) == (200, 1), promoted
    refreshed = pg_app.test_client().post(
        "/api/v1/staff/auth/refresh", headers={"Authorization": f"Bearer {body['data']['refresh_token']}"}
    )
    assert (_account(pg_db, kamol_id), refreshed.status_code) == ((UserRole.ADMIN, ["delivery_driver"], None), 401)
    assert waited_on == [["users"]]
