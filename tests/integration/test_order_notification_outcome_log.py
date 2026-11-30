"""The order notification task logs what its channels really did (plan 2026-11-25 Task 12, B33, B34).

Only the channel senders are replaced, with recorders that return the given result; the task, the
service fan-out and the notification record run for real.
"""

import logging

import pytest

from business_app.services.notification_service import NotificationService
from business_app.tasks import notification_tasks
from business_app.tasks.notification_tasks import send_order_notification_task
from business_app.utils.constants import NotificationChannel


# The suite's autouse guard replaces `send_notification` per test; the real fan-out, captured at import, is what
# these tests drive.
REAL_SEND_NOTIFICATION = NotificationService.send_notification


@pytest.fixture
def channels(monkeypatch):
    """Set the channels the user prefers and the result each sender returns; return the call recorder."""
    calls = []

    def configure(preferred, telegram=None, in_app=None):
        monkeypatch.setattr(NotificationService, "send_notification", REAL_SEND_NOTIFICATION)
        monkeypatch.setattr(
            NotificationService, "_get_user_preferred_channels", lambda self, user_id, notification_type: preferred
        )

        def telegram_sender(self, user, notification_type, template_data, language, template_override=None):
            calls.append("telegram")
            return telegram

        def in_app_sender(self, user, notification_type, template_data, language, template_override=None):
            calls.append("in_app")
            return in_app

        monkeypatch.setattr(NotificationService, "_send_telegram_notification", telegram_sender)
        monkeypatch.setattr(NotificationService, "_send_in_app_notification", in_app_sender)
        return calls

    return configure


@pytest.fixture(autouse=True)
def task_log(caplog):
    """Celery task loggers do not propagate to the root; hand caplog's handler to this module's logger, and give the
    logger back its own level afterwards (it is shared by every test in the worker)."""
    task_logger = notification_tasks.logger
    previous = task_logger.level
    task_logger.addHandler(caplog.handler)
    task_logger.setLevel(logging.INFO)
    yield
    task_logger.removeHandler(caplog.handler)
    task_logger.setLevel(previous)


def _task_records(caplog):
    return [r for r in caplog.records if "rder notification" in r.getMessage()]


def test_a_success_logs_info(app, sample_order, channels, caplog):
    channels([NotificationChannel.TELEGRAM], telegram={"success": True})
    caplog.set_level(logging.INFO)

    result = send_order_notification_task.run(sample_order.id, "order_created")

    assert result == {"telegram": {"success": True}}
    records = _task_records(caplog)
    assert [(r.levelno, r.getMessage()) for r in records if "Sending" not in r.getMessage()] == [
        (logging.INFO, f"Order notification sent for order {sample_order.id}: telegram")
    ]


def test_every_channel_failing_logs_a_warning(app, sample_order, channels, caplog):
    channels(
        [NotificationChannel.TELEGRAM, NotificationChannel.SMS],
        telegram={"success": False, "error": "chat not found"},
    )
    caplog.set_level(logging.INFO)

    result = send_order_notification_task.run(sample_order.id, "order_created")

    assert result["telegram"] == {"success": False, "error": "chat not found"}
    outcome = [r for r in _task_records(caplog) if "Sending" not in r.getMessage()]
    assert [(r.levelno, r.getMessage()) for r in outcome] == [
        (
            logging.WARNING,
            f"Order notification for order {sample_order.id} not delivered: "
            "telegram: chat not found, sms: sms_is_otp_only",
        )
    ]


def test_no_channel_logs_a_warning(app, sample_order, channels, caplog):
    channels([])
    caplog.set_level(logging.INFO)

    result = send_order_notification_task.run(sample_order.id, "order_created")

    assert result == {}
    outcome = [r for r in _task_records(caplog) if "Sending" not in r.getMessage()]
    assert [(r.levelno, r.getMessage()) for r in outcome] == [
        (logging.WARNING, f"Order notification for order {sample_order.id}: no channel to send on")
    ]
