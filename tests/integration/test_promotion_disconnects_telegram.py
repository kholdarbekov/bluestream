"""Making a staff-bot member an admin disconnects their Telegram (owner, 2026-12-16).

A staff-bot invite signs in whoever opens it. A manager could open an operator's invite on their own phone, wait for
the operator to be promoted, and then sign in to the staff bot as an admin. After a promotion the account links again
with an invite, which only an admin can make for an admin's account.

An account with no staff-bot role never had an invite, and none can be made for it, so it keeps its Telegram.
"""

import inspect
import json
from unittest.mock import patch

import pytest
from celery.exceptions import Retry
from kombu.exceptions import OperationalError
from sqlalchemy.orm import Session

from business_app.models.user import User
from business_app.tasks import staff_tasks
from business_app.utils.bot_webhook import _get_webhook_signature
from shared.enums import UserRole
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

ADMIN = "/api/v1/admin"
OPENED_BY = "700200300"


@pytest.fixture
def operator(db, sample_user):
    sample_user.role = UserRole.OPERATOR
    sample_user.staff_roles = ["operator"]
    sample_user.telegram_id = "700200100"
    sample_user.telegram_username = "operator_uz"
    db.session.commit()
    return sample_user.id


def staff_bot_sign_in(app, telegram_id, invite_token=None):
    """The staff bot's signed sign-in: a plain /start, or the one from an invite link."""
    body = json.dumps({"telegram_id": telegram_id, "invite_token": invite_token}).encode()
    signature = _get_webhook_signature(body, app.config["WEBHOOK_SECRET"])
    return app.test_client().post(
        "/api/v1/staff/auth/login",
        data=body,
        headers={"Content-Type": "application/json", "X-Bot-Webhook-Signature": signature},
    )


def invite(client, headers, user_id):
    response = client.post(f"{ADMIN}/staff/invite-link", json={"user_id": user_id}, headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["invite_token"]


def assign(client, headers, user_id, role):
    response = client.post(
        f"{ADMIN}/bulk-actions",
        json={"action": "assign_role", "target_type": "user", "target_ids": [user_id], "parameters": {"role": role}},
        headers=headers,
    )
    assert response.status_code == 200, response.get_json()


def telegram_of(db, user_id):
    db.session.expire_all()
    user = db.session.get(User, user_id)
    return user.telegram_id, user.telegram_username


def unlink(db, user_id):
    db.session.get(User, user_id).telegram_id = None
    db.session.commit()


def test_whoever_opened_the_invite_before_the_promotion_is_not_signed_in_as_the_admin(
    app, client, db, manager_claim_headers, admin_claim_headers, operator
):
    unlink(db, operator)
    opened = staff_bot_sign_in(app, OPENED_BY, invite(client, manager_claim_headers, operator))
    assert opened.status_code == 200, opened.get_json()

    assign(client, admin_claim_headers, operator, "admin")

    assert telegram_of(db, operator) == (None, None)
    refused = staff_bot_sign_in(app, OPENED_BY)
    assert refused.status_code == 403, refused.get_json()
    assert "access_token" not in refused.get_data(as_text=True)


def test_the_new_admin_links_again_with_an_admins_invite(app, client, db, admin_claim_headers, operator):
    assign(client, admin_claim_headers, operator, "admin")

    again = staff_bot_sign_in(app, "700200100", invite(client, admin_claim_headers, operator))

    assert again.status_code == 200, again.get_json()
    assert telegram_of(db, operator)[0] == "700200100"


def test_a_customer_who_never_had_a_staff_role_keeps_their_telegram(client, db, admin_claim_headers, sample_user):
    sample_user.telegram_id = "700200100"
    sample_user.telegram_username = "mijoz"
    db.session.commit()

    assign(client, admin_claim_headers, sample_user.id, "admin")

    assert telegram_of(db, sample_user.id) == ("700200100", "mijoz")


def test_any_other_role_change_keeps_the_telegram(client, db, admin_claim_headers, operator):
    assign(client, admin_claim_headers, operator, "manager")

    assert db.session.get(User, operator).role == UserRole.MANAGER
    assert telegram_of(db, operator) == ("700200100", "operator_uz")


def test_giving_an_admin_the_admin_role_again_changes_nothing(client, db, admin_claim_headers, operator):
    db.session.get(User, operator).role = UserRole.ADMIN
    db.session.commit()

    assign(client, admin_claim_headers, operator, "admin")

    assert telegram_of(db, operator) == ("700200100", "operator_uz")


def test_the_command_line_does_the_same_and_ends_the_logins(app, client, db, operator):
    from scripts import admin_cli

    signed_in = staff_bot_sign_in(app, "700200100").get_json()["data"]
    email = db.session.get(User, operator).email

    assert admin_cli.change_user_role(app, email, "admin") is True

    assert telegram_of(db, operator) == (None, None)
    refreshed = app.test_client().post(
        "/api/v1/staff/auth/refresh", headers={"Authorization": f"Bearer {signed_in['refresh_token']}"}
    )
    assert refreshed.status_code == 401, refreshed.get_json()


def test_a_promotion_that_cannot_end_the_logins_saves_nothing(client, db, admin_claim_headers, operator):
    with patch(
        "business_app.services.session_revocation_service.SessionRevocationService.revoke_all",
        side_effect=RuntimeError("redis down"),
    ):
        client.post(
            f"{ADMIN}/bulk-actions",
            json={
                "action": "assign_role",
                "target_type": "user",
                "target_ids": [operator],
                "parameters": {"role": "admin"},
            },
            headers=admin_claim_headers,
        )

    assert telegram_of(db, operator) == ("700200100", "operator_uz")
    assert db.session.get(User, operator).role == UserRole.OPERATOR


# --------------------------------------------------------------------------- the staff bot chat (owner, 2026-12-17)
#
# The Telegram is disconnected, but the last route card, with customers' addresses, would stay in the chat. After the
# commit, the promotion queues `staff.push_staff_telegram_disconnected` with the Telegram id it took away, and the
# staff bot clears the chat as for a removal (tests/staff_bot/test_webhook_staff_access_ended.py).

DRIVER_TELEGRAM = 930000477
PROMOTION_TASK = "staff.push_staff_telegram_disconnected"


def replace_push(monkeypatch, fake):
    """`push_staff_telegram_disconnected.delay` is `fake`, called only with what the task itself accepts."""
    task = staff_tasks.push_staff_telegram_disconnected
    signature = inspect.signature(task.run)

    def delay(*args, **kwargs):
        signature.bind(*args, **kwargs)
        return fake(*args, **kwargs)

    # On the task's own __dict__, which monkeypatch restores to absent (test_delivery_service_business_rules).
    monkeypatch.setitem(vars(task), "delay", delay)


@pytest.fixture
def driver(db, second_delivery_driver):
    second_delivery_driver.staff_roles = ["delivery_driver"]
    second_delivery_driver.telegram_id = str(DRIVER_TELEGRAM)
    second_delivery_driver.telegram_username = "haydovchi"
    db.session.commit()
    return second_delivery_driver.id


def pushes(enqueued):  # noqa: F811
    return [(args, kwargs) for name, args, kwargs in enqueued if name == PROMOTION_TASK]


def test_a_promoted_driver_s_chat_is_cleared_once_after_the_commit(
    client, db, monkeypatch, admin_claim_headers, driver
):
    calls, committed = [], []

    def record(*args, **kwargs):
        calls.append((args, kwargs))
        # The test database has one connection, so a promotion not committed yet would go with this rollback.
        db.session.rollback()
        with Session(db.engine) as other:
            committed.append(other.query(User.role, User.telegram_id).filter(User.id == driver).one())

    replace_push(monkeypatch, record)

    assign(client, admin_claim_headers, driver, "admin")

    assert calls == [((DRIVER_TELEGRAM, driver), {})]
    assert [tuple(row) for row in committed] == [(UserRole.ADMIN, None)]


def test_the_command_line_clears_the_chat_too(app, db, driver, enqueued):  # noqa: F811
    from scripts import admin_cli

    email = db.session.get(User, driver).email

    assert admin_cli.change_user_role(app, email, "admin") is True

    assert pushes(enqueued) == [((DRIVER_TELEGRAM, driver), {})]


def test_a_driver_without_telegram_queues_nothing(client, db, admin_claim_headers, driver, enqueued):  # noqa: F811
    unlink(db, driver)

    assign(client, admin_claim_headers, driver, "admin")

    assert db.session.get(User, driver).role == UserRole.ADMIN
    assert pushes(enqueued) == []


def test_a_customer_made_admin_queues_nothing(client, db, admin_claim_headers, sample_user, enqueued):  # noqa: F811
    sample_user.telegram_id = "700200100"
    db.session.commit()

    assign(client, admin_claim_headers, sample_user.id, "admin")

    assert pushes(enqueued) == []


@pytest.mark.parametrize("role", ["manager", "operator"])
def test_any_other_role_queues_nothing(client, db, admin_claim_headers, driver, enqueued, role):  # noqa: F811
    assign(client, admin_claim_headers, driver, role)

    assert telegram_of(db, driver) == (str(DRIVER_TELEGRAM), "haydovchi")
    assert pushes(enqueued) == []


def test_a_promotion_a_manager_may_not_make_queues_nothing(
    client, db, manager_claim_headers, driver, enqueued  # noqa: F811
):
    response = client.post(
        f"{ADMIN}/bulk-actions",
        json={"action": "assign_role", "target_type": "user", "target_ids": [driver], "parameters": {"role": "admin"}},
        headers=manager_claim_headers,
    )

    assert response.status_code == 403, response.get_json()
    assert telegram_of(db, driver) == (str(DRIVER_TELEGRAM), "haydovchi")
    assert pushes(enqueued) == []


def test_a_promotion_rolled_back_queues_nothing(client, db, admin_claim_headers, driver, enqueued):  # noqa: F811
    with patch(
        "business_app.services.session_revocation_service.SessionRevocationService.revoke_all",
        side_effect=RuntimeError("redis down"),
    ):
        response = client.post(
            f"{ADMIN}/bulk-actions",
            json={
                "action": "assign_role",
                "target_type": "user",
                "target_ids": [driver],
                "parameters": {"role": "admin"},
            },
            headers=admin_claim_headers,
        )

    assert response.get_json()["data"]["results"]["failed_count"] == 1, response.get_json()
    assert telegram_of(db, driver) == (str(DRIVER_TELEGRAM), "haydovchi")
    assert pushes(enqueued) == []


def test_a_dead_broker_leaves_the_promotion_standing(client, db, monkeypatch, admin_claim_headers, driver):
    tried = []

    def refuse(*args):
        tried.append(args)
        raise OperationalError("Error 111 connecting to redis:6379. Connection refused.")

    replace_push(monkeypatch, refuse)

    response = client.post(
        f"{ADMIN}/bulk-actions",
        json={"action": "assign_role", "target_type": "user", "target_ids": [driver], "parameters": {"role": "admin"}},
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()
    results = response.get_json()["data"]["results"]
    assert (results["success_count"], results["failed_count"]) == (1, 0), results
    assert tried == [(DRIVER_TELEGRAM, driver)]
    db.session.expire_all()
    assert db.session.get(User, driver).role == UserRole.ADMIN
    assert telegram_of(db, driver) == (None, None)


def test_the_command_line_survives_a_dead_broker(app, db, monkeypatch, driver):
    from scripts import admin_cli

    def refuse(*_args):
        raise OperationalError("Error 111 connecting to redis:6379. Connection refused.")

    replace_push(monkeypatch, refuse)

    assert admin_cli.change_user_role(app, db.session.get(User, driver).email, "admin") is True

    assert telegram_of(db, driver) == (None, None)
    assert db.session.get(User, driver).role == UserRole.ADMIN


# --------------------------------------------------------------------------- the task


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


def test_the_task_posts_the_promoted_reason(webhooks):
    sent, _ = webhooks

    result = staff_tasks.push_staff_telegram_disconnected.run(DRIVER_TELEGRAM, 55)

    # Readable, as the removal's own push returns it (Q9-a).
    assert result == {"success": True, "telegram_id": DRIVER_TELEGRAM}
    assert sent == [
        {
            "endpoint": "/internal/staff-access-ended",
            "data": {"telegram_id": DRIVER_TELEGRAM, "user_id": 55, "reason": "promoted"},
        }
    ]


def test_a_retry_keeps_one_event_id(webhooks):
    """Keyed on the Celery request, which a retry keeps: the bot's dedup sends the message once."""
    sent, _ = webhooks
    task = staff_tasks.push_staff_telegram_disconnected

    task.push_request(id="promotion-request-1")
    try:
        task.run(DRIVER_TELEGRAM, 55)
    finally:
        task.pop_request()

    assert [push["data"]["event_id"] for push in sent] == ["staff-access-ended:promotion-request-1"]


def test_a_refused_webhook_is_retried(webhooks, monkeypatch):
    sent, outcome = webhooks
    outcome["result"] = False
    task, retries = staff_tasks.push_staff_telegram_disconnected, []

    def fake_retry(*args, **kwargs):
        inspect.signature(task.retry).bind(*args, **kwargs)
        retries.append(kwargs)
        raise Retry()

    monkeypatch.setattr(task, "retry", fake_retry)
    task.push_request(retries=4)
    try:
        with pytest.raises(Retry):
            task.run(DRIVER_TELEGRAM, 55)
    finally:
        task.pop_request()

    assert len(sent) == 1
    assert len(retries) == 1 and "user 55" in str(retries[0]["exc"])
    # It clears the same chat as a removal does, so it retries as long (C16): the fifth try waits 15 minutes.
    assert (task.max_retries, retries[0]["countdown"]) == (7, 900)


def test_the_telegram_id_stays_readable_wherever_celery_prints_it():
    """E66: a Telegram id is readable in logs on purpose (owner answer Q9-a, shared/personal_data.py)."""
    task = staff_tasks.push_staff_telegram_disconnected

    # No argument of it is declared secret or personal, so Celery prints its arguments as they are.
    assert getattr(task, "secret_arguments", {}) == {}
