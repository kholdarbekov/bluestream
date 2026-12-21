"""REAL POSTGRES: a removal from staff against somebody else's transaction (spec 2026-12-16 §6.3), through its route.

It never waits for a row: it lets go of everything, pauses and starts again, and gives up with a plain answer after the
fourth attempt. So it can never be part of a deadlock (`no_new_deadlocks`).

A return to staff waits (§5.9): of two at once the second finds the departure closed.
"""

from datetime import UTC, datetime, timedelta

import pytest
from flask_jwt_extended import create_access_token
from sqlalchemy import text

from business_app import redis_client
from business_app.models.audit import AuditLog
from business_app.models.delivery import Delivery
from business_app.models.reorder_reminder import ReorderReminderSetting
from business_app.models.staff_departure import StaffDeparture
from business_app.models.user import User, UserSession
from business_app.services.reorder_reminders import settings as settings_module
from business_app.services.reorder_reminders.settings import ReorderReminderSettingsService
from business_app.services.staff_departure import locks, service
from business_app.services.staff_departure.holdings import SETTLE_CODES
from business_app.services.staff_service import StaffService
from shared.enums import DeliveryStatus, UserRole, UserStatus, UserType
from shared.redis_keyspace import RedisKeyspace
from tests.integration.driver_counter_builders import cash_stop, use_suite_redis
from tests.integration.pg_race_harness import admin_bearer, double_tap, make_user, tables_waited_on
from tests.integration.staff_departure_builders import (
    RETURN_URL,
    ask_to_remove,
    every_row,
    remove_from_staff,
    somebody_with_everything,
)
from tests.integration.trip_unit_builders import nineteen, trip_category, trip_customer, trip_driver

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]


def make_admin(pg_db, phone):
    return make_user(pg_db, phone, role=UserRole.ADMIN, user_type=UserType.STAFF)


def test_it_does_not_stand_in_its_own_way(pg_app, pg_db, monkeypatch):
    """With a leftover of every kind it finishes at the first attempt: every row a settling step asks for again is held
    already, and the audit of ending the logins, written by another connection, does not wait for the account's row."""
    use_suite_redis()
    headers = admin_bearer(make_admin(pg_db, "+998901255204"))
    world, pauses = somebody_with_everything(pg_db), []
    monkeypatch.setattr(service, "_pause", pauses.append)

    response = ask_to_remove(pg_app.test_client(), headers, world.user_id, outlets_to=None)

    assert (response.status_code, pauses) == (200, []), response.get_json()
    codes = [item["code"] for item in response.get_json()["data"]["departure"]["settled"]["items"]]
    assert codes == list(SETTLE_CODES)
    (revoked,) = AuditLog.query.filter_by(action="all_sessions_revoked").all()
    assert revoked.resource_id == str(world.user_id)


@pytest.mark.parametrize("released", [False, True], ids=["never released", "released at the first pause"])
def test_busy_then_free(pg_app, pg_db, monkeypatch, released):
    use_suite_redis()
    headers = admin_bearer(make_admin(pg_db, "+998901255201"))
    driver = trip_driver(pg_db, "Aziz", telegram_id="930000301")
    water = nineteen(pg_db, trip_category(pg_db))
    stop = cash_stop(pg_db, water, trip_customer(pg_db), driver, bottles=2, status=DeliveryStatus.ASSIGNED)
    driver_id, delivery_id, order_id = driver.id, stop.id, stop.order_id
    before, pauses = every_row(pg_db), []
    pg_db.session.remove()

    with pg_db.engine.connect() as another:
        another.execute(text("SELECT 1 FROM orders WHERE id = :id FOR UPDATE"), {"id": order_id})

        def pause(attempt):
            pauses.append(attempt)
            if released:
                another.rollback()

        monkeypatch.setattr(service, "_pause", pause)
        response = ask_to_remove(pg_app.test_client(), headers, driver_id)
        another.rollback()

    body = response.get_json()
    if released:
        assert (response.status_code, pauses) == (200, [0]), body
        pg_db.session.expire_all()
        delivery = pg_db.session.get(Delivery, delivery_id)
        assert (delivery.status, delivery.delivery_person_id) == (DeliveryStatus.SCHEDULED, None)
        assert pg_db.session.get(User, driver_id).role == UserRole.CUSTOMER
        return
    assert (response.status_code, body["error_code"]) == (409, "STAFF_DEPARTURE_BUSY")
    assert (body["details"], pauses) == ({"reason": "rows"}, [0, 1, 2])
    assert every_row(pg_db) == before


def test_a_login_being_written_is_busy_before_any_login_ends(pg_app, pg_db, monkeypatch):
    """E20: a login row of theirs held by somebody else (a refresh stamping its last activity) is busy at the lock
    step, like every other row: the office reads "Nothing was changed" and nothing was, their logins included. Found
    only by the UPDATE that ends the logins, after the cut-off and the blacklist, every attempt would end them."""
    use_suite_redis()
    headers = admin_bearer(make_admin(pg_db, "+998901255205"))
    driver = trip_driver(pg_db, "Aziz", telegram_id="930000303")
    login = UserSession(
        user_id=driver.id, session_token="busy-login-1", expires_at=datetime.now(UTC) + timedelta(hours=1)
    )
    pg_db.session.add(login)
    pg_db.session.commit()
    driver_id, login_id, cutoff = driver.id, login.id, RedisKeyspace.tokens_valid_after(driver.id)
    redis_client.delete(cutoff)
    before, pauses = every_row(pg_db), []
    pg_db.session.remove()
    monkeypatch.setattr(service, "_pause", pauses.append)

    with pg_db.engine.connect() as another:
        another.execute(text("SELECT 1 FROM user_sessions WHERE id = :id FOR NO KEY UPDATE"), {"id": login_id})
        response = ask_to_remove(pg_app.test_client(), headers, driver_id)
        another.rollback()

    body = response.get_json()
    assert (response.status_code, body["error_code"], body["details"]) == (
        409,
        "STAFF_DEPARTURE_BUSY",
        {"reason": "rows"},
    ), body
    assert pauses == [0, 1, 2]
    assert every_row(pg_db) == before
    assert redis_client.get(cutoff) is None, "the logins were ended by a removal that changed nothing"


def test_a_setting_row_inserted_meanwhile_is_a_retry(pg_app, pg_db, monkeypatch):
    """C11: the customer's own switch inserts their first reminder setting while the removal is about to insert it
    too. The removal's insert breaks the setting's primary key (23505): busy, so it starts again, finds the row, holds
    it, and switches reminders off over it."""
    use_suite_redis()
    headers = admin_bearer(make_admin(pg_db, "+998901255206"))
    driver_id = trip_driver(pg_db, "Aziz", telegram_id="930000304").id
    pg_db.session.remove()
    pauses, original = [], settings_module.record_event_at
    monkeypatch.setattr(service, "_pause", pauses.append)

    def the_customer_stops_first(*args, **kwargs):
        if not pauses:  # the first attempt only
            with pg_db.engine.connect() as another:
                another.execute(
                    text(
                        "INSERT INTO reorder_reminder_settings (user_id, enabled, changed_by_kind, changed_via, "
                        "changed_at) VALUES (:id, true, 'customer', 'telegram_button', now())"
                    ),
                    {"id": driver_id},
                )
                another.commit()
        return original(*args, **kwargs)

    monkeypatch.setattr(settings_module, "record_event_at", the_customer_stops_first)

    response = ask_to_remove(pg_app.test_client(), headers, driver_id)

    assert (response.status_code, pauses) == (200, [0]), response.get_json()
    pg_db.session.expire_all()
    setting = pg_db.session.get(ReorderReminderSetting, driver_id)
    assert (setting.enabled, setting.changed_by_kind) == (False, "admin")
    assert StaffDeparture.query.filter_by(user_id=driver_id).count() == 1


def test_two_admins_remove_each_other(pg_app, pg_db, monkeypatch):
    """Each would leave the other as the last admin. One wins, and one active admin is left."""
    use_suite_redis()
    anvar, bekzod = (make_admin(pg_db, phone) for phone in ("+998901255202", "+998901255203"))
    anvar_id, bekzod_id = anvar.id, bekzod.id
    by_anvar, by_bekzod = admin_bearer(anvar), admin_bearer(bekzod)
    monkeypatch.setattr(service, "_pause", lambda attempt: None)

    first, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=locks,
        held_method="lock_for_departure",
        first_tap=lambda client: ask_to_remove(client, by_anvar, bekzod_id),
        second_tap=lambda client: ask_to_remove(client, by_bekzod, anvar_id),
        must_wait=False,
    )

    assert first[0] == 200, first
    assert (second[0], second[1]["error_code"], second[1]["details"]) == (
        409,
        "STAFF_DEPARTURE_BUSY",
        {"reason": "rows"},
    )
    pg_db.session.expire_all()
    admins = User.query.filter_by(role=UserRole.ADMIN, status=UserStatus.ACTIVE).all()
    assert [admin.id for admin in admins] == [anvar_id]
    assert [row.user_id for row in StaffDeparture.query.all()] == [bekzod_id]


def test_two_returns_at_once(pg_app, pg_db, monkeypatch):
    """Two admins press Return to staff for the same driver, each with another role: only the first one's is given."""
    use_suite_redis()
    anvar, bekzod = (make_admin(pg_db, phone) for phone in ("+998901255205", "+998901255206"))
    by_anvar, by_bekzod, anvar_id = admin_bearer(anvar), admin_bearer(bekzod), anvar.id
    driver_id = trip_driver(pg_db, "Aziz", telegram_id="930000302").id
    remove_from_staff(pg_app.test_client(), by_anvar, driver_id)
    waited_on = []

    def returns_as(role, headers):
        return lambda client: client.post(RETURN_URL.format(driver_id), json={"roles": [role]}, headers=headers)

    first, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StaffService,
        held_method="lock_account",
        first_tap=returns_as("delivery_driver", by_anvar),
        second_tap=returns_as("operator", by_bekzod),
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
    )

    assert first[0] == 200, first
    assert (second[0], second[1]["error_code"], second[1]["details"]) == (
        409,
        "STAFF_RETURN_REFUSED",
        {"reason": "not_former_staff"},
    )
    assert waited_on == [["delivery_persons"]]
    pg_db.session.expire_all()
    assert pg_db.session.get(User, driver_id).staff_roles == ["delivery_driver"]
    assert StaffDeparture.query.one().returned_by_user_id == anvar_id


def test_a_stop_pressed_while_the_return_decides_is_never_undone(pg_app, pg_db, monkeypatch):
    """E27: the return holds the customer's reminder setting from before it reads it until it commits. Their own Stop,
    pressed in the bot in between, waits, then reads reminders on and switches them off as their own choice. Read
    without the lock, the Stop changed nothing over the removal's off (D20) and the return then switched reminders on.
    """
    use_suite_redis()
    headers = admin_bearer(make_admin(pg_db, "+998901255207"))
    operator_id = make_user(pg_db, "+998901255208", role=UserRole.OPERATOR, user_type=UserType.STAFF).id
    remove_from_staff(pg_app.test_client(), headers, operator_id)
    pg_db.session.remove()
    login = {"Authorization": f"Bearer {create_access_token(identity=str(operator_id))}"}
    waited_on = []

    returned, stopped = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=ReorderReminderSettingsService,
        held_method="customer_stopped_since",
        first_tap=lambda client: client.post(
            RETURN_URL.format(operator_id), json={"roles": ["operator"]}, headers=headers
        ),
        second_tap=lambda client: client.post("/api/v1/reorder-reminders/stop", json={}, headers=login),
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
        must_wait=False,
    )

    assert (returned[0], stopped[0]) == (200, 200), (returned, stopped)
    assert waited_on == [["reorder_reminder_settings"]]
    pg_db.session.expire_all()
    setting = pg_db.session.get(ReorderReminderSetting, operator_id)
    assert (setting.enabled, setting.changed_by_kind) == (False, "customer")
