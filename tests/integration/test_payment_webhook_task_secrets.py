"""The payment-webhook task never prints what a gateway sent to prove itself.

`handle_payment_webhook(webhook_metadata, webhook_source)` carries the request's headers (Payme's `Authorization:
Basic <merchant key>`) with its payload. Celery prints a task's arguments wherever it reports one (the worker's
"received" and failure lines from the message's `argsrepr`/`kwargsrepr`, Flower's task-sent event), so it declares
that parameter secret (`business_app/tasks/secret_arguments.py`) and any publish shows it masked.

The task is published through Celery's real `.delay` / `.apply_async` on the test app's hermetic broker (the conftest
otherwise turns them into no-ops; `published`, tests/integration/celery_task_harness.py, lifts that) and the message is
read as the worker would log it, or run as the worker would run it, with Sentry recording what it would send.
"""

import copy
import json

import pytest

from business_app.tasks import payment_tasks
from business_app.tasks.secret_arguments import HIDDEN
from tests.integration import test_task_secrets_kept_out_of_celery_logs as task_secrets_tests
from tests.integration.celery_task_harness import only_message_of

pytestmark = pytest.mark.integration

# What Sentry would send, with production's options (a fixture, shared)
sentry_events = task_secrets_tests.sentry_events

MERCHANT_KEY_HEADER = "Basic UGF5Y29tOnNlY3JldC1tZXJjaGFudC1rZXk="

PAYME_METADATA = {
    "provider": "payme",
    "webhook_data": {"id": 7, "method": "CheckPerformTransaction", "params": {"amount": 1500000}},
    "headers": {"Authorization": MERCHANT_KEY_HEADER, "Content-Type": "application/json"},
    "remote_addr": "185.234.113.1",
}


@pytest.mark.parametrize("how", ["delay", "apply_async_kwargs"])
def test_a_published_payme_webhook_shows_no_merchant_key(published, how):
    task = payment_tasks.handle_payment_webhook
    if how == "delay":
        task.delay(PAYME_METADATA, "payme")
    else:
        task.apply_async(kwargs={"webhook_metadata": PAYME_METADATA, "webhook_source": "payme"})

    message = only_message_of(published, task)
    shown = message.shown
    assert MERCHANT_KEY_HEADER not in shown and "UGF5Y29t" not in shown, shown
    assert HIDDEN in shown and "'payme'" in shown, shown  # masked, and the provider still readable
    # The worker still gets the real arguments
    args, kwargs, _embed = message.body
    assert (list(args), kwargs) in (
        ([PAYME_METADATA, "payme"], {}),
        ([], {"webhook_metadata": PAYME_METADATA, "webhook_source": "payme"}),
    )


# ------------------------------------------------------------------------------------------------------- Sentry


@pytest.fixture
def events_as_the_task_leaves_them(monkeypatch):
    """Each event as Sentry's event processors hand it to `before_send`, the task's own scrubber
    (`business_app/tasks/secret_arguments.py`) the last of them. A secret argument's values must be gone there already,
    whatever name they sit under, before the by-name rule of `business_app/utils/sentry.py` runs; `sentry_events`
    still records what that rule then sends."""
    raw = []
    send = task_secrets_tests.production_before_send

    def _keep_and_send(event, hint):
        raw.append(copy.deepcopy(event))
        return send(event, hint)

    monkeypatch.setattr(task_secrets_tests, "production_before_send", _keep_and_send)
    return raw


def test_sentry_gets_no_merchant_key_from_a_payme_webhook_task_that_fails(
    app, db, published, sentry_events, events_as_the_task_leaves_them
):
    """A malformed Payme request (CheckTransaction with a list for params) fails inside the handler: the error reaches
    Sentry with neither the merchant key nor its base64, while the task and the provider, a short word of the payload
    too, stay readable."""
    task = payment_tasks.handle_payment_webhook
    request = {"id": 7, "method": "CheckTransaction", "params": ["not", "an", "object"]}
    task.delay({**PAYME_METADATA, "webhook_data": request}, "payme")

    task_secrets_tests.run_as_the_worker(only_message_of(published, task))

    for events in (events_as_the_task_leaves_them, sentry_events):
        reported = json.dumps(events, default=str)
        assert MERCHANT_KEY_HEADER not in reported and "UGF5Y29t" not in reported, reported
    [failure] = [event for event in sentry_events if event.get("exception")]
    assert failure["logentry"]["message"] == "Payme webhook error", failure
    assert failure["exception"]["values"][-1]["type"] == "AttributeError", failure
    job = failure["extra"]["celery-job"]
    assert job["task_name"] == task.name and job["args"][1] == "payme", job
