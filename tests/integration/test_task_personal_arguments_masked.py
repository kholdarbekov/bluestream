"""A staff task's personal arguments never reach Celery's logs, Flower or Sentry (spec 2026-11-23 §4.5, Q9).

The staff bot's order info and the "Address changed" payload carry the delivery address, its door details and its
pin. Each parameter that carries them is declared `personal` (`business_app/tasks/secret_arguments.py`): the
worker's "received" and failure lines and the task-sent event show the address hidden and the ids readable, and an
event Sentry raises while the task runs carries none of it. The task itself still receives the real values.

Every flow starts at the endpoint the admin page calls, with Celery's real publish on its hermetic memory:// broker
(`published`), and a message is then executed by Celery's own tracer, as the worker that took it would. Only the
staff bot's webhook and the bot's route refresh are faked.
"""

import inspect
import json

import pytest

from business_app.tasks import staff_tasks
from business_app.utils import bot_webhook
from shared.enums import DeliveryStatus as S
from shared.secret_scrub import REDACTED
from tests.integration.celery_task_harness import only_message_of
from tests.integration.test_admin_order_address_change import CHANGE_URL, _address
from tests.integration.test_admin_order_reschedule import _seed, rostered_driver  # noqa: F401  fixture
from tests.integration.test_task_secrets_kept_out_of_celery_logs import (  # noqa: F401  fixture
    run_as_the_worker,
    sentry_events,
)

pytestmark = pytest.mark.integration

ASSIGN = "/api/v1/admin/staff/delivery/assign/{}"
TYPED = "Chilonzor 9-kvartal, 12-uy"
PIN = (41.3271, 69.2149)


@pytest.fixture
def route_refreshes(monkeypatch):
    """The staff bot's route refresh, recorded against its real signature (it is an HTTP call to the bot)."""
    signature = inspect.signature(bot_webhook.notify_route_updated)
    calls = []

    def _record(*args, **kwargs):
        calls.append(dict(signature.bind(*args, **kwargs).arguments))
        return True

    monkeypatch.setattr(bot_webhook, "notify_route_updated", _record)
    return calls


@pytest.fixture
def staff_bot_unreachable(monkeypatch):
    """The staff bot's webhook raises: `_send_staff_webhook` logs an error and the task fails."""
    posted = []

    def _post(url, json=None, headers=None, timeout=None):
        posted.append(url)
        raise ValueError("the staff bot answered nothing")

    monkeypatch.setattr(staff_tasks, "WEBHOOK_SECRET", "test-webhook-secret")
    monkeypatch.setattr(staff_tasks.requests, "post", _post)
    return posted


def test_task_received_lines_hide_the_delivery_address(
    client, db, admin_claim_headers, published, sample_user, rostered_driver, local_noon
):
    home = _address(db, sample_user, TYPED, pin=PIN, title="Home")
    seeded = _seed(home, rostered_driver, S.SCHEDULED, local_noon.date())

    response = client.post(
        ASSIGN.format(seeded.delivery_id), json={"delivery_person_id": rostered_driver.id}, headers=admin_claim_headers
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    message = only_message_of(published, staff_tasks.notify_staff_order_assigned)
    assert TYPED not in message.shown, message.shown
    assert f"'delivery_address': '{REDACTED}'" in message.headers["argsrepr"]
    assert f"'order_id': {seeded.order_id}" in message.headers["argsrepr"]
    assert message.sent_event["args"] == message.headers["argsrepr"]
    # The worker still gets the real address to show the driver
    (_telegram_id, order_info), _kwargs, _embed = message.body
    assert order_info["delivery_address"] == TYPED


def _change_the_address(client, db, admin_claim_headers, sample_user, user_address, rostered_driver, local_noon):
    """An admin moves an order a driver holds to another saved address (the Change address modal's body)."""
    seeded = _seed(user_address, rostered_driver, S.ASSIGNED, local_noon.date())
    office = _address(db, sample_user, TYPED, pin=PIN, title="Office", district="Chilonzor", apartment_number="12")

    response = client.patch(CHANGE_URL.format(seeded.order_id), headers=admin_claim_headers, json={"address_id": office.id})

    assert response.status_code == 200, response.get_data(as_text=True)
    return seeded


def test_the_address_changed_message_shows_no_address_line_or_pin(
    client, db, admin_claim_headers, published, route_refreshes, sample_user, user_address, rostered_driver, local_noon
):
    seeded = _change_the_address(
        client, db, admin_claim_headers, sample_user, user_address, rostered_driver, local_noon
    )

    message = only_message_of(published, staff_tasks.notify_order_address_changed)
    for shown in (TYPED, user_address.full_address, str(PIN[0]), str(PIN[1])):
        assert shown not in message.shown, message.shown
    assert message.headers["argsrepr"].startswith(f"({seeded.delivery_id}, {rostered_driver.id}, {{"), message.shown
    assert message.sent_event["args"] == message.headers["argsrepr"]
    (_delivery_id, _driver_id, payload), _kwargs, _embed = message.body
    assert (payload["new_address"], payload["lat"], payload["lng"]) == (TYPED, *PIN)


def test_sentry_gets_no_address_from_the_address_changed_task_that_fails(
    client,
    db,
    admin_claim_headers,
    published,
    route_refreshes,
    sentry_events,
    staff_bot_unreachable,
    sample_user,
    user_address,
    rostered_driver,
    local_noon,
):
    """The last retry: the webhook raises, `_send_staff_webhook` logs the error, and the task fails. The logged error
    comes with no thread stack (the task's processor finished), and neither event carries the address."""
    _change_the_address(client, db, admin_claim_headers, sample_user, user_address, rostered_driver, local_noon)
    task = staff_tasks.notify_order_address_changed

    run_as_the_worker(only_message_of(published, task), retries=task.max_retries)

    assert staff_bot_unreachable, "the task reached the staff bot's webhook"
    reported = json.dumps(sentry_events, default=str)
    for shown in (TYPED, user_address.full_address):
        assert shown not in reported, reported
    [logged] = [
        event
        for event in sentry_events
        if (event.get("logentry") or {}).get("message", "").startswith("Error sending staff webhook")
    ]
    assert logged["threads"] == {"values": []}, logged
    [failure] = [event for event in sentry_events if event.get("exception")]
    assert failure["extra"]["celery-job"]["task_name"] == task.name
