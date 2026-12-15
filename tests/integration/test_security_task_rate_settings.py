"""The background task paces on the Settings page (shared/settings/defs/security.py, section `background_task_rates`):
the Celery `rate_limit` of each family of SMS, email and Telegram sends. The worker reads `task_annotations` once, at
start, so the test saves through the real PATCH /api/v1/admin/settings, then starts the worker the way it starts
(`make_celery(app)`) and lets Celery annotate the real task names. With no saved value every task keeps the pace
`task_annotations` held as a literal before the Settings page.
"""

import pytest

from shared.settings import REGISTRY
from tests.integration.test_admin_settings_api import _patch, admin  # noqa: F401  (fixture)
from tests.integration.test_beat_settings_reload import celery_module  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

RESET = "/api/v1/admin/settings/reset"
NOTIFICATIONS = "business_app.tasks.notification_tasks."

# The task_annotations literals before the Settings page: zero rows must give exactly these.
SHIPPED = {
    NOTIFICATIONS + "send_bulk_notification_task": "10/m",
    NOTIFICATIONS + "send_verification_sms_task": "30/m",
    NOTIFICATIONS + "send_verification_email_task": "30/m",
    NOTIFICATIONS + "send_registration_otp_task": "30/m",
    NOTIFICATIONS + "send_password_reset_email_task": "20/m",
    NOTIFICATIONS + "send_delivery_update_task": "60/m",
    NOTIFICATIONS + "send_delivery_rescheduled_notification_task": "60/m",
    NOTIFICATIONS + "send_order_edited_notification_task": "60/m",
    NOTIFICATIONS + "send_payment_confirmation_task": "60/m",
    "reminders.send_reminder": "10/s",
    "price_change.send_notice": "10/s",
    "onboarding.send_touch": "10/s",
}
TELEGRAM_SENDS = {"reminders.send_reminder", "price_change.send_notice", "onboarding.send_touch"}
KEYS = {
    "BULK_NOTIFICATION_TASK_RATE",
    "VERIFICATION_MESSAGE_TASK_RATE",
    "PASSWORD_RESET_EMAIL_TASK_RATE",
    "TRANSACTIONAL_NOTIFICATION_TASK_RATE",
    "TELEGRAM_BROADCAST_TASK_RATE",
}


def _worker_rate_limits(celery_module, app):  # noqa: F811
    """Start a worker app the way the worker starts, register every annotated task name on it and let Celery apply
    `task_annotations`: the `rate_limit` each task runs with."""
    worker = celery_module.make_celery(app)

    def stand_in():
        """Only its name matters: Celery annotates a task by name."""

    for name in celery_module.TASK_RATE_SETTINGS:
        worker.task(name=name, shared=False)(stand_in)
    worker.finalize()
    return {name: worker.tasks[name].rate_limit for name in celery_module.TASK_RATE_SETTINGS}


def test_every_pace_is_a_worker_restart_setting_of_this_section():
    section = {key for key, definition in REGISTRY.items() if definition.section == "background_task_rates"}
    assert section == KEYS
    for key in KEYS:
        definition = REGISTRY[key]
        assert (definition.apply, definition.restart_services, definition.services) == (
            "restart",
            ("celery_worker",),
            ("celery_worker",),
        )


def test_with_no_saved_value_every_task_keeps_its_shipped_pace(app, db, celery_module):  # noqa: F811
    assert _worker_rate_limits(celery_module, app) == SHIPPED
    # The app every process imports (worker, beat, gunicorn) was built the same way.
    assert celery_module.celery.conf.task_annotations == {name: {"rate_limit": rate} for name, rate in SHIPPED.items()}


def test_every_paced_name_is_a_real_registered_task(celery_module):  # noqa: F811
    """A typo'd name would pace nothing: the worker's own registry must hold every key of TASK_RATE_SETTINGS."""
    celery_module.celery.loader.import_default_modules()
    registry = celery_module.celery.tasks
    missing = [name for name in celery_module.TASK_RATE_SETTINGS if name not in registry]
    assert missing == []


def test_a_saved_pace_is_what_the_restarted_worker_runs_the_tasks_with(app, db, admin, celery_module):  # noqa: F811
    response = _patch(app, admin, {"TELEGRAM_BROADCAST_TASK_RATE": "5/s", "PASSWORD_RESET_EMAIL_TASK_RATE": "40/m"})
    assert response.status_code == 200, response.get_data(as_text=True)

    rates = _worker_rate_limits(celery_module, app)

    expected = dict(SHIPPED)
    expected.update({name: "5/s" for name in TELEGRAM_SENDS})
    expected[NOTIFICATIONS + "send_password_reset_email_task"] = "40/m"
    assert rates == expected

    reset = app.test_client(use_cookies=False).post(
        RESET, json={"keys": ["TELEGRAM_BROADCAST_TASK_RATE", "PASSWORD_RESET_EMAIL_TASK_RATE"]}, headers=admin
    )
    assert reset.status_code == 200, reset.get_data(as_text=True)
    assert _worker_rate_limits(celery_module, app) == SHIPPED


@pytest.mark.parametrize("value", ["fast", "0/s", "10/minute", "1.5/m", "10", "10/d", ""])
def test_a_pace_celery_cannot_read_is_refused_and_nothing_is_saved(app, db, admin, celery_module, value):  # noqa: F811
    response = _patch(app, admin, {"VERIFICATION_MESSAGE_TASK_RATE": value})
    assert response.status_code == 400, response.get_data(as_text=True)
    assert set(response.get_json()["data"]["errors"]) == {"VERIFICATION_MESSAGE_TASK_RATE"}
    assert _worker_rate_limits(celery_module, app) == SHIPPED
