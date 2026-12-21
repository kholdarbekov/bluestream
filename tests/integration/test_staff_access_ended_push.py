"""A removal tells the staff bot, so the person's session there ends at once (spec 2026-12-16 remove-from-staff §6.3
step 5, §6.8).

Reached as the Remove dialog reaches it, `POST /admin/staff/users/<id>/departure`. The push is queued after the commit
and last, and a broker that is down undoes nothing. The task reads the departure when it runs: whoever came back
meanwhile, has no Telegram or never used the staff bot is left alone. What the bot does with the push is
tests/staff_bot/test_webhook_staff_access_ended.py.
"""

import inspect
from datetime import UTC, datetime

import pytest
from celery.exceptions import Retry
from kombu.exceptions import OperationalError
from sqlalchemy.orm import Session

from business_app.models.staff_departure import StaffDeparture
from business_app.models.user import User
from business_app.tasks import staff_tasks
from business_app.tasks.delivery_tasks import evaluate_pool_insertion_suggestions_task
from shared.enums import DeliveryStatus, UserRole
from tests.integration.staff_departure_builders import ask_to_remove, make_departure, remove_from_staff, stop_of
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.unit.test_staff_member_parity import make_user

pytestmark = pytest.mark.integration

TELEGRAM_ID = 930000231


def replace_delay(monkeypatch, fake):
    """`push_staff_access_ended.delay` is `fake`, called only with what the task itself accepts."""
    task = staff_tasks.push_staff_access_ended
    signature = inspect.signature(task.run)

    def delay(*args, **kwargs):
        signature.bind(*args, **kwargs)
        return fake(*args, **kwargs)

    # On the task's own __dict__, which monkeypatch restores to absent (test_delivery_service_business_rules).
    monkeypatch.setitem(vars(task), "delay", delay)


@pytest.fixture
def webhooks(monkeypatch):
    """Every staff-bot webhook the task sends, bound against `_send_staff_webhook`; each answers `result`."""
    signature = inspect.signature(staff_tasks._send_staff_webhook)
    sent, outcome = [], {"result": True}

    def _send(*args, **kwargs):
        sent.append(dict(signature.bind(*args, **kwargs).arguments))
        return outcome["result"]

    monkeypatch.setattr(staff_tasks, "_send_staff_webhook", _send)
    return sent, outcome


@pytest.fixture
def driver(db, second_delivery_driver):
    second_delivery_driver.telegram_id = str(TELEGRAM_ID)
    second_delivery_driver.staff_roles = ["delivery_driver"]
    db.session.commit()
    return second_delivery_driver


def removed(client, headers, user_id) -> int:
    return remove_from_staff(client, headers, user_id, stop_reminders=False)["departure"]["id"]


# --------------------------------------------------------------------------- the removal


def test_a_removal_tells_the_staff_bot_once(client, db, monkeypatch, manager_claim_headers, driver):
    calls, committed = [], []

    def record(*args, **kwargs):
        calls.append((args, kwargs))
        # The test database has one connection, so a departure not committed yet would go with this rollback.
        db.session.rollback()
        with Session(db.engine) as other:
            committed.extend(other.query(StaffDeparture.id, StaffDeparture.user_id).all())

    replace_delay(monkeypatch, record)
    driver_id = driver.id

    departure_id = removed(client, manager_claim_headers, driver_id)

    assert calls == [((departure_id,), {})]
    assert [tuple(row) for row in committed] == [(departure_id, driver_id)]


def test_the_staff_bot_is_told_last(client, db, manager_claim_headers, driver, enqueued):  # noqa: F811
    """After the stops are offered: a route update behind it would draw the card again."""
    delivery_id = stop_of(db, driver).id

    departure_id = removed(client, manager_claim_headers, driver.id)

    names = [name for name, _args, _kwargs in enqueued]
    assert (evaluate_pool_insertion_suggestions_task.name, (delivery_id,)) in [call[:2] for call in enqueued]
    assert names.count("staff.push_staff_access_ended") == 1
    assert enqueued[-1] == ("staff.push_staff_access_ended", (departure_id,), {})


def test_a_dead_broker_does_not_undo_the_removal(client, db, monkeypatch, manager_claim_headers, driver):
    tried, driver_id = [], driver.id

    def refuse(*args):
        tried.append(args)
        raise OperationalError("Error 111 connecting to redis:6379. Connection refused.")

    replace_delay(monkeypatch, refuse)

    response = ask_to_remove(client, manager_claim_headers, driver_id, stop_reminders=False)

    assert response.status_code == 200, response.get_json()
    assert tried == [(response.get_json()["data"]["departure"]["id"],)]
    db.session.expire_all()
    assert db.session.get(User, driver_id).role == UserRole.CUSTOMER


def test_a_blocked_removal_tells_nobody(client, db, monkeypatch, manager_claim_headers, driver):
    calls = []
    replace_delay(monkeypatch, lambda *args: calls.append(args))
    stop_of(db, driver, DeliveryStatus.IN_TRANSIT)

    response = ask_to_remove(client, manager_claim_headers, driver.id, stop_reminders=False)

    assert (response.status_code, response.get_json()["error_code"]) == (409, "STAFF_DEPARTURE_BLOCKED")
    assert calls == []


# --------------------------------------------------------------------------- the task


def test_the_task_posts_the_signed_payload(client, manager_claim_headers, driver, webhooks):
    """A plain `_send_staff_webhook` body: that function signs it."""
    sent, _ = webhooks
    driver_id = driver.id
    departure_id = removed(client, manager_claim_headers, driver_id)

    result = staff_tasks.push_staff_access_ended.run(departure_id)

    assert result == {"success": True, "telegram_id": TELEGRAM_ID}
    assert sent == [
        {
            "endpoint": "/internal/staff-access-ended",
            "data": {
                "telegram_id": TELEGRAM_ID,
                "user_id": driver_id,
                "event_id": f"staff-access-ended:{departure_id}",
            },
        }
    ]


def test_the_role_may_have_been_on_the_account_alone(client, db, manager_claim_headers, driver, webhooks):
    sent, _ = webhooks
    driver.staff_roles = []
    db.session.commit()

    staff_tasks.push_staff_access_ended.run(removed(client, manager_claim_headers, driver.id))

    assert [push["data"]["telegram_id"] for push in sent] == [TELEGRAM_ID]


def who_returned(db, admin):
    person = make_user(db, role=UserRole.OPERATOR, staff_roles=["operator"])
    person.telegram_id = str(TELEGRAM_ID)
    now = datetime.now(UTC)
    return make_departure(db, person, actor=admin, left_at=now, returned_at=now).id


def who_has_no_telegram(db, admin):
    person = make_user(db, role=UserRole.OPERATOR, staff_roles=["operator"])
    assert person.telegram_id is None
    return make_departure(db, person, actor=admin, left_at=datetime.now(UTC)).id


def who_was_a_manager(db, admin):
    person = make_user(db, role=UserRole.MANAGER, staff_roles=["manager"])
    person.telegram_id = str(TELEGRAM_ID)
    return make_departure(db, person, actor=admin, left_at=datetime.now(UTC)).id


def nobody(_db, _admin):
    return 999999


@pytest.mark.parametrize(
    ("build", "why"),
    [
        (nobody, "departure not found"),
        (who_returned, "returned to staff"),
        (who_has_no_telegram, "no telegram"),
        (who_was_a_manager, "never used the staff bot"),
    ],
    ids=lambda value: getattr(value, "__name__", None),
)
def test_the_task_skips(db, admin_user, webhooks, build, why):
    sent, _ = webhooks

    result = staff_tasks.push_staff_access_ended.run(build(db, admin_user))

    assert (result, sent) == ({"success": True, "skipped": why}, [])


def test_a_refused_webhook_is_retried(client, manager_claim_headers, driver, webhooks, monkeypatch):
    sent, outcome = webhooks
    outcome["result"] = False
    task, retries = staff_tasks.push_staff_access_ended, []
    departure_id = removed(client, manager_claim_headers, driver.id)

    def fake_retry(*args, **kwargs):
        inspect.signature(task.retry).bind(*args, **kwargs)
        retries.append(kwargs)
        raise Retry()

    monkeypatch.setattr(task, "retry", fake_retry)
    for attempt in range(task.max_retries + 1):
        task.push_request(retries=attempt)
        try:
            with pytest.raises(Retry):
                task.run(departure_id)
        finally:
            task.pop_request()

    assert len(sent) == len(retries) == 8
    assert all(f"departure {departure_id}" in str(retry["exc"]) for retry in retries)
    # C16: a privacy step (the chat still shows customers' addresses), so it keeps trying for about an hour: doubling
    # from one minute, at most 15 minutes apart. Celery stops at `max_retries`; the last countdown is never used.
    assert task.max_retries == 7
    countdowns = [retry["countdown"] for retry in retries]
    assert countdowns == [60, 120, 240, 480, 900, 900, 900, 900]
    assert sum(countdowns[: task.max_retries]) == 3600
