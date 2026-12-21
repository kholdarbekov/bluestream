"""Return to staff (spec 2026-12-16 remove-from-staff §5.9), through the route the Former staff tab posts to,
`POST /admin/staff/users/<id>/return`: the only way back. One transaction that closes the departure, gives the roles and
switches their profiles on, or changes nothing.

Everybody here left through the real removal. A paid agent's return is test_return_to_staff_pay_api.py; two returns at
once need Postgres: test_staff_departure_busy_pg_e2e.py.
"""

from unittest.mock import patch

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.delivery import DeliveryPerson
from business_app.models.reorder_reminder import ReorderReminderEvent, ReorderReminderSetting
from business_app.models.sales import SalesAgentProfile
from business_app.models.staff import StaffActivityLog
from business_app.models.staff_departure import StaffDeparture
from business_app.models.user import User
from business_app.services import session_revocation_service
from business_app.services.session_revocation_service import SessionRevocationService
from business_app.services.staff_service import StaffService
from shared.enums import UserRole, UserStatus
from tests.integration.redis_fakes import DownRedis
from tests.integration.reorder_reminder_builders import link
from tests.integration.staff_departure_builders import RETURN_URL, every_row, remove_from_staff, return_to_staff
from tests.integration.test_admin_order_reschedule import audit_events  # noqa: F401  (fixture)
from tests.integration.test_promotion_disconnects_telegram import staff_bot_sign_in
from tests.integration.test_staff_departure_rules import a_manager, agent_with_a_start_date
from tests.unit.test_staff_member_parity import make_user

pytestmark = pytest.mark.integration

PROFILE = "/api/v1/auth/profile"
TELEGRAM = "700200100"


def set_status(client, headers, user_id, status):
    """The Users page's status switch."""
    response = client.put(
        f"/api/v1/admin/users/{user_id}/status", json={"status": status, "reason": "Asked to"}, headers=headers
    )
    assert response.status_code == 200, response.get_json()


def switch_reminders(client, headers, user_id, enabled, reason):
    """The Users page's reminders switch."""
    response = client.put(
        f"/api/v1/admin/users/{user_id}/notification-settings",
        json={"reorder_reminders_enabled": enabled, "reason": reason},
        headers=headers,
    )
    assert response.status_code == 200, response.get_json()


def refused(body):
    return body["error_code"], body["details"]


def a_driver(db, _by):
    person = make_user(db, role=UserRole.DELIVERY_DRIVER, staff_roles=["delivery_driver"])
    db.session.add(DeliveryPerson(user_id=person.id, full_name="Parity", phone=person.phone, is_active=True))
    db.session.commit()
    return person


def driver_profile(user_id):
    return DeliveryPerson.query.filter_by(user_id=user_id).one_or_none()


def agent_profile(user_id):
    return SalesAgentProfile.query.filter_by(user_id=user_id).one_or_none()


# --------------------------------------------------------------------------- what the person gets back


def test_a_driver_returns_and_can_work_again(
    app, client, db, manager_user, manager_claim_headers, second_delivery_driver
):
    driver = second_delivery_driver
    driver.telegram_id = TELEGRAM
    profile = driver_profile(driver.id)
    profile.notifications_muted, profile.is_available = True, False
    db.session.commit()
    driver_id, manager_id = driver.id, manager_user.id
    remove_from_staff(client, manager_claim_headers, driver_id)
    assert staff_bot_sign_in(app, TELEGRAM).status_code == 403

    user = return_to_staff(client, manager_claim_headers, driver_id, ["delivery_driver"])["data"]["user"]

    assert (user["id"], user["role"], user["staff_roles"]) == (driver_id, "customer", ["delivery_driver"])
    assert (user["status"], user["telegram_id"]) == ("active", TELEGRAM)
    db.session.expire_all()
    assert set(user) == set(driver.to_dict())
    profile = driver_profile(driver_id)
    assert (profile.is_active, profile.is_available, profile.notifications_muted) == (True, True, False)
    departure = StaffDeparture.query.one()
    assert departure.returned_at is not None
    assert departure.returned_by_user_id == manager_id
    (line,) = StaffActivityLog.query.filter_by(action="staff_returned").all()
    assert (line.user_id, line.entity_type, line.entity_id, line.metadata_) == (
        manager_id,
        "user",
        driver_id,
        {"departure_id": departure.id, "roles": ["delivery_driver"]},
    )
    signed_in = staff_bot_sign_in(app, TELEGRAM)
    assert signed_in.status_code == 200, signed_in.get_json()


def test_returning_in_a_different_role_can_use_the_staff_bot(
    app, client, db, admin_claim_headers, second_delivery_driver
):
    second_delivery_driver.telegram_id = TELEGRAM
    db.session.commit()
    driver_id = second_delivery_driver.id
    remove_from_staff(client, admin_claim_headers, driver_id)

    return_to_staff(client, admin_claim_headers, driver_id, ["operator"])

    db.session.expire_all()
    assert driver_profile(driver_id).is_active is False
    signed_in = staff_bot_sign_in(app, TELEGRAM)
    assert signed_in.status_code == 200, signed_in.get_json()
    assert signed_in.get_json()["data"]["user"]["staff_roles"] == ["operator"]


def test_a_missing_profile_is_created(client, db, admin_user, admin_claim_headers, operator_user):
    operator_id, admin_id = operator_user.id, admin_user.id
    remove_from_staff(client, admin_claim_headers, operator_id)
    assert (driver_profile(operator_id), agent_profile(operator_id)) == (None, None)

    body = return_to_staff(client, admin_claim_headers, operator_id, ["delivery_driver", "sales_agent"])

    assert body["data"]["user"]["staff_roles"] == ["delivery_driver", "sales_agent"]
    db.session.expire_all()
    driver, agent = driver_profile(operator_id), agent_profile(operator_id)
    assert (driver.full_name, driver.phone, driver.email) == ("Operator User", "+998901234571", "operator@example.com")
    assert (driver.is_active, driver.is_available, driver.notifications_muted) == (True, True, False)
    assert (agent.is_active, agent.districts, agent.created_by_user_id) == (True, [], admin_id)


def test_an_agents_own_profile_is_switched_on(client, db, admin_claim_headers, sales_agent_user):
    """The one they had, with its districts. A role asked for twice is given once."""
    agent_id = sales_agent_user.id
    remove_from_staff(client, admin_claim_headers, agent_id)
    assert agent_profile(agent_id).is_active is False

    body = return_to_staff(client, admin_claim_headers, agent_id, ["sales_agent", "sales_agent"])

    assert body["data"]["user"]["staff_roles"] == ["sales_agent"]
    db.session.expire_all()
    assert (agent_profile(agent_id).is_active, agent_profile(agent_id).districts) == (True, ["chilanzar"])


def test_return_restores_an_inactive_account_and_refuses_a_banned_one(client, db, admin_claim_headers, operator_user):
    operator_id = operator_user.id
    remove_from_staff(client, admin_claim_headers, operator_id)
    set_status(client, admin_claim_headers, operator_id, "banned")
    before = every_row(db)

    body = return_to_staff(client, admin_claim_headers, operator_id, ["operator"], status=409)

    assert refused(body) == ("STAFF_RETURN_REFUSED", {"reason": "account_banned"})
    assert every_row(db) == before

    set_status(client, admin_claim_headers, operator_id, "inactive")
    body = return_to_staff(client, admin_claim_headers, operator_id, ["operator"])
    assert body["data"]["user"]["status"] == "active"
    db.session.expire_all()
    assert db.session.get(User, operator_id).status == UserStatus.ACTIVE


@pytest.mark.parametrize(
    ("off_before", "stop_reminders", "off_again", "row_after"),
    [
        (False, True, False, (True, "admin", "Returned to staff")),
        (False, False, False, None),
        (True, True, False, (False, "customer", None)),
        (False, True, True, (False, "admin", "Asked us to stop")),
    ],
    ids=["the removal stopped them", "the removal left them on", "the customer's own Stop", "off again by an admin"],
)
def test_reminders_come_back_only_if_the_removal_stopped_them(
    client,
    db,
    admin_user,
    admin_claim_headers,
    operator_user,
    audit_events,  # noqa: F811
    off_before,
    stop_reminders,
    off_again,
    row_after,
):
    operator_id, admin_id = operator_user.id, admin_user.id
    if off_before:
        login = {"Authorization": f"Bearer {create_access_token(identity=str(operator_id))}"}
        stopped = client.put(
            "/api/v1/notifications/preferences", json={"reorder_reminders_enabled": False}, headers=login
        )
        assert stopped.status_code == 200, stopped.get_json()
    remove_from_staff(client, admin_claim_headers, operator_id, stop_reminders=stop_reminders)
    if off_again:
        switch_reminders(client, admin_claim_headers, operator_id, False, "Asked us to stop")
    audit_events.clear()

    return_to_staff(client, admin_claim_headers, operator_id, ["operator"])

    db.session.expire_all()
    row = db.session.get(ReorderReminderSetting, operator_id)
    assert (row and (row.enabled, row.changed_by_kind, row.reason)) == row_after
    audits = [event for event in audit_events if event["action"] == "reorder_reminders_setting_changed"]
    came_back = row is not None and row.enabled
    assert [
        (event["resource_id"], event["old_values"]["enabled"], event["new_values"]["enabled"], event["additional_data"])
        for event in audits
    ] == ([(str(operator_id), False, True, {"actor_user_id": admin_id, "episode_id": None})] if came_back else [])


def test_a_customer_off_before_the_removal_is_never_written_over(client, db, admin_claim_headers, operator_user):
    """C14: they had switched reminders off themselves. The removal leaves that choice as it is (no admin-off "Former
    staff" over it), so it stops nothing of its own, and the return leaves it too."""
    operator_id = operator_user.id
    login = {"Authorization": f"Bearer {create_access_token(identity=str(operator_id))}"}
    stopped = switch_off_on_the_website(client, login)
    assert stopped.status_code == 200, stopped.get_json()

    def setting():
        db.session.expire_all()
        row = db.session.get(ReorderReminderSetting, operator_id)
        return row.enabled, row.changed_by_kind, row.changed_via, row.reason

    customer_off = setting()
    assert customer_off == (False, "customer", "web_settings", None)

    removal = remove_from_staff(client, admin_claim_headers, operator_id, stop_reminders=True)
    assert removal["departure"]["settled"]["reminders_stopped"] is False
    assert setting() == customer_off

    return_to_staff(client, admin_claim_headers, operator_id, ["operator"])
    assert setting() == customer_off


def stop_in_the_bot(client, login):
    """The Stop button of a reorder reminder, as the bot sends it."""
    return client.post("/api/v1/reorder-reminders/stop", json={}, headers=login)


def switch_off_on_the_website(client, login):
    """The customer's own reminders switch."""
    return client.put("/api/v1/notifications/preferences", json={"reorder_reminders_enabled": False}, headers=login)


@pytest.mark.parametrize("stop", [stop_in_the_bot, switch_off_on_the_website], ids=["bot Stop", "website switch"])
@pytest.mark.parametrize("on", ["their own account", "their other account"])
def test_a_stop_pressed_after_the_removal_is_never_undone(
    client, db, admin_claim_headers, operator_user, sample_user, stop, on
):
    """E26: removed, they press Stop themselves. Over the removal's admin-off that changes no setting (D20), but it is
    their choice: the return leaves reminders off and writes no "on"."""
    operator_id, other_id = operator_user.id, sample_user.id
    link(db, operator_user, sample_user)
    remove_from_staff(client, admin_claim_headers, operator_id)
    who = operator_id if on == "their own account" else other_id
    pressed = stop(client, {"Authorization": f"Bearer {create_access_token(identity=str(who))}"})
    assert pressed.status_code == 200, pressed.get_json()
    events_before = ReorderReminderEvent.query.filter_by(kind="setting_changed").count()

    return_to_staff(client, admin_claim_headers, operator_id, ["operator"])

    db.session.expire_all()
    rows = {row.user_id: (row.enabled, row.reason) for row in ReorderReminderSetting.query.all()}
    assert rows == {operator_id: (False, "Former staff")}
    assert ReorderReminderEvent.query.filter_by(kind="setting_changed").count() == events_before


def test_a_later_stop_on_their_other_account_stays(client, db, admin_claim_headers, operator_user, sample_user):
    """The two accounts are one customer, and the office's newer choice is stored on the other one."""
    operator_id, other_id = operator_user.id, sample_user.id
    link(db, operator_user, sample_user)
    remove_from_staff(client, admin_claim_headers, operator_id)
    switch_reminders(client, admin_claim_headers, other_id, False, "Asked us to stop")

    return_to_staff(client, admin_claim_headers, operator_id, ["operator"])

    db.session.expire_all()
    rows = {row.user_id: (row.enabled, row.reason) for row in ReorderReminderSetting.query.all()}
    assert rows == {operator_id: (False, "Former staff"), other_id: (False, "Asked us to stop")}


def test_the_return_ends_every_login(client, db, admin_claim_headers, operator_user):
    operator_id = operator_user.id
    remove_from_staff(client, admin_claim_headers, operator_id)
    login = {"Authorization": f"Bearer {create_access_token(identity=str(operator_id))}"}
    assert client.get(PROFILE, headers=login).status_code == 200

    return_to_staff(client, admin_claim_headers, operator_id, ["operator"])

    assert client.get(PROFILE, headers=login).status_code == 401


@pytest.mark.parametrize("held_in", ["role", "staff_roles"])
@pytest.mark.parametrize("roles", [["admin"], ["admin", "operator"]], ids="+".join)
def test_return_as_admin_disconnects_telegram(client, db, admin_claim_headers, roles, held_in):
    """Whoever opened the operator's old invite would sign in to the staff bot as an admin."""
    role = UserRole.OPERATOR if held_in == "role" else UserRole.CUSTOMER
    operator = make_user(db, role=role, staff_roles=[] if held_in == "role" else ["operator"])
    operator.telegram_id, operator.telegram_username = TELEGRAM, "operator_uz"
    db.session.commit()
    operator_id = operator.id
    remove_from_staff(client, admin_claim_headers, operator_id)

    user = return_to_staff(client, admin_claim_headers, operator_id, roles)["data"]["user"]

    assert (user["role"], user["staff_roles"]) == ("admin", roles[1:])
    assert (user["telegram_id"], user["telegram_username"]) == (None, None)


def test_return_as_manager_keeps_telegram(client, db, admin_claim_headers, operator_user):
    operator_user.telegram_id = TELEGRAM
    db.session.commit()
    operator_id = operator_user.id
    remove_from_staff(client, admin_claim_headers, operator_id)
    login = {"Authorization": f"Bearer {create_access_token(identity=str(operator_id))}"}

    user = return_to_staff(client, admin_claim_headers, operator_id, ["manager", "operator"])["data"]["user"]

    assert (user["role"], user["staff_roles"], user["telegram_id"]) == ("manager", ["operator"], TELEGRAM)
    assert client.get(PROFILE, headers=login).status_code == 401


# --------------------------------------------------------------------------- refused, with nothing changed


@pytest.mark.parametrize(
    ("build", "roles"),
    [
        (a_manager, ["operator"]),
        (agent_with_a_start_date, ["sales_agent"]),
        (a_driver, ["manager"]),
        (a_driver, ["delivery_driver", "admin"]),
    ],
    ids=["a former manager", "a former paid agent", "a driver as a manager", "a driver as an admin too"],
)
def test_who_may_return_whom(client, db, admin_user, admin_claim_headers, manager_claim_headers, build, roles):
    person_id = build(db, admin_user).id
    remove_from_staff(client, admin_claim_headers, person_id)
    before = every_row(db)

    body = return_to_staff(client, manager_claim_headers, person_id, roles, status=403)

    assert refused(body) == ("STAFF_RETURN_REFUSED", {"reason": "admin_only"})
    assert every_row(db) == before
    assert [row.returned_at for row in StaffDeparture.query.all()] == [None]

    return_to_staff(client, admin_claim_headers, person_id, roles)
    db.session.expire_all()
    assert StaffDeparture.query.one().returned_at is not None


@pytest.mark.parametrize(
    "change",
    [{"role": UserRole.CUSTOMER}, {"role": UserRole.OPERATOR}, {"status": UserStatus.INACTIVE}],
    ids=["removed", "demoted", "switched off"],
)
def test_the_actor_is_asked_again_under_the_locks(
    client, db, monkeypatch, manager_user, manager_claim_headers, operator_user, change
):
    """The route read the manager's login before it waited for the account, and he was removed meanwhile."""
    operator_id, manager_id = operator_user.id, manager_user.id
    remove_from_staff(client, manager_claim_headers, operator_id)
    original, after_the_change = StaffService.lock_account, {}

    def lock_after_the_change(user_id):
        db.session.query(User).filter_by(id=manager_id).update(change, synchronize_session=False)
        db.session.commit()
        after_the_change.update(every_row(db))
        return original(user_id)

    monkeypatch.setattr(StaffService, "lock_account", staticmethod(lock_after_the_change))

    body = return_to_staff(client, manager_claim_headers, operator_id, ["operator"], status=403)

    assert refused(body) == ("STAFF_RETURN_REFUSED", {"reason": "admin_only"})
    assert every_row(db) == after_the_change


def test_only_former_staff_can_return(client, db, admin_claim_headers, operator_user, sample_user):
    operator_id, customer_id = operator_user.id, sample_user.id

    def nobody_returns(person_id):
        before = every_row(db)
        body = return_to_staff(client, admin_claim_headers, person_id, ["operator"], status=409)
        assert refused(body) == ("STAFF_RETURN_REFUSED", {"reason": "not_former_staff"})
        assert every_row(db) == before

    nobody_returns(operator_id)
    nobody_returns(customer_id)
    remove_from_staff(client, admin_claim_headers, operator_id)
    return_to_staff(client, admin_claim_headers, operator_id, ["operator"])
    nobody_returns(operator_id)

    body = return_to_staff(client, admin_claim_headers, 999999, ["operator"], status=404)
    assert body["error_code"] == "STAFF_USER_NOT_FOUND"


def test_the_return_is_for_managers_and_admins(
    client, db, admin_claim_headers, operator_user, auth_headers, sales_agent_user
):
    operator_id = operator_user.id
    remove_from_staff(client, admin_claim_headers, operator_id)
    agent = {"Authorization": f"Bearer {create_access_token(identity=str(sales_agent_user.id))}"}
    for headers in (auth_headers, agent):
        return_to_staff(client, headers, operator_id, ["operator"], status=403)
    db.session.expire_all()
    assert StaffDeparture.query.one().returned_at is None


def test_someone_without_a_phone(client, db, admin_claim_headers):
    """Review Focus 5: a driver profile needs a phone, an operator has no profile."""
    person = make_user(db, role=UserRole.OPERATOR, staff_roles=["operator"])
    person.first_name = person.last_name = person.phone = None
    person.telegram_id = TELEGRAM
    db.session.commit()
    person_id = person.id
    remove_from_staff(client, admin_claim_headers, person_id)
    before = every_row(db)

    body = return_to_staff(client, admin_claim_headers, person_id, ["operator", "delivery_driver"], status=400)

    assert body["error_code"] == "STAFF_PHONE_REQUIRED"
    assert every_row(db) == before
    assert StaffDeparture.query.one().returned_at is None

    user = return_to_staff(client, admin_claim_headers, person_id, ["operator"])["data"]["user"]
    assert user["staff_roles"] == ["operator"]


def test_a_driver_without_a_name_is_called_by_the_phone(client, db, admin_claim_headers):
    person = make_user(db, role=UserRole.OPERATOR, staff_roles=["operator"])
    person.first_name = person.last_name = None
    db.session.commit()
    person_id, phone = person.id, person.phone
    remove_from_staff(client, admin_claim_headers, person_id)

    return_to_staff(client, admin_claim_headers, person_id, ["delivery_driver"])

    assert (driver_profile(person_id).full_name, driver_profile(person_id).phone) == (phone, phone)


@pytest.mark.parametrize(
    "sent",
    [
        {"roles": []},
        {"roles": ["customer"]},
        {"roles": ["operator", "customer"]},
        {"roles": ["admin", "manager"]},
        {"roles": "operator"},
        {"roles": None},
        {},
        {"roles": ["operator"], "surprise": 1},
    ],
    ids=["none", "customer", "one unknown", "admin and manager", "not a list", "null", "no roles", "unknown key"],
)
def test_a_bad_roles_list_is_refused(client, db, admin_claim_headers, operator_user, sent):
    operator_id = operator_user.id
    remove_from_staff(client, admin_claim_headers, operator_id)
    before = every_row(db)

    response = client.post(RETURN_URL.format(operator_id), json=sent, headers=admin_claim_headers)

    assert response.status_code == 400, response.get_json()
    assert every_row(db) == before


# --------------------------------------------------------------------------- all or nothing


@pytest.mark.parametrize("roles", [["delivery_driver"], ["manager", "delivery_driver"]], ids="+".join)
def test_redis_down_saves_nothing(client, db, monkeypatch, admin_claim_headers, second_delivery_driver, roles):
    """Their logins could not be ended."""
    driver_id = second_delivery_driver.id
    remove_from_staff(client, admin_claim_headers, driver_id)
    before = every_row(db)
    monkeypatch.setattr(session_revocation_service, "redis_client", DownRedis())

    body = return_to_staff(client, admin_claim_headers, driver_id, roles, status=409)

    assert refused(body) == ("STAFF_DEPARTURE_BUSY", {"reason": "sessions"})
    assert every_row(db) == before
    assert StaffDeparture.query.one().returned_at is None
    assert db.session.get(User, driver_id).staff_roles == []
    assert driver_profile(driver_id).is_active is False


def test_any_other_failure_is_not_called_busy(client, db, admin_claim_headers, second_delivery_driver):
    driver_id = second_delivery_driver.id
    remove_from_staff(client, admin_claim_headers, driver_id)
    before = every_row(db)

    with patch.object(SessionRevocationService, "revoke_all", side_effect=RuntimeError("a bug")) as ended:
        return_to_staff(client, admin_claim_headers, driver_id, ["delivery_driver"], status=500)

    ended.assert_called_once_with(driver_id, reason="role_changed")
    assert every_row(db) == before


def test_remove_return_remove_again(client, db, admin_claim_headers, second_delivery_driver):
    driver_id = second_delivery_driver.id
    remove_from_staff(client, admin_claim_headers, driver_id, reason="Moved away")
    return_to_staff(client, admin_claim_headers, driver_id, ["delivery_driver"])
    remove_from_staff(client, admin_claim_headers, driver_id, reason="Moved away again")

    db.session.expire_all()
    rows = StaffDeparture.query.order_by(StaffDeparture.id).all()
    assert [(row.user_id, row.reason, row.returned_at is None) for row in rows] == [
        (driver_id, "Moved away", False),
        (driver_id, "Moved away again", True),
    ]
    assert (rows[1].role_before, rows[1].staff_roles_before) == ("customer", ["delivery_driver"])
    assert db.session.get(User, driver_id).staff_roles == []
    assert driver_profile(driver_id).is_active is False
