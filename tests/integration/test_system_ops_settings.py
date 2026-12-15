"""Operations settings on the Settings page (group `system`, spec 2026-12-13 §8): backup and record retention, the
late-release warning, the health-check levels, logging and the language debug headers.

Each test saves the way the admin UI does (`PATCH /api/v1/admin/settings` with an admin token), then drives the real
consumer: the nightly backup task (with pg_dump and rclone stubbed), the weekly notification and payment cleanups, the
scheduled-order release sweep, `/health/detailed`, the logging setup `create_app` runs and an ordinary request. With no
override rows every consumer does what it did before the page existed.
"""

import io
import logging
import logging.handlers
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from business_app.models.notification import Notification
from business_app.models.payment import PaymentTransaction
from business_app.services.order_schedule_service import OrderScheduleService
from business_app.tasks import backup_tasks, notification_tasks, order_tasks, payment_tasks
from business_app.utils import monitoring
from business_app.utils.constants import NotificationChannel
from business_app.utils.local_windows import local_date
from business_app.utils.logging_config import setup_enhanced_logging
from shared.settings import REGISTRY, get_setting
from tests.integration.eta_plan_builders import dated_order, eleven_yesterday
from tests.integration.test_admin_settings_api import _client, _patch, admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

LOG_SERVICES = ["business_app", "celery_beat", "celery_worker"]


def _days_ago(days):
    return datetime.now(timezone.utc) - timedelta(days=days)


def _env_int(key, default):
    return int(os.environ.get(key, default))


def test_zero_rows_keep_todays_values(app):
    assert get_setting("BACKUP_LOCAL_RETENTION_DAYS") == _env_int("BACKUP_LOCAL_RETENTION_DAYS", 14)
    assert get_setting("BACKUP_OFFSITE_RETENTION_DAYS_DB") == _env_int("BACKUP_OFFSITE_RETENTION_DAYS_DB", 90)
    assert get_setting("BACKUP_OFFSITE_RETENTION_DAYS_UPLOADS") == _env_int(
        "BACKUP_OFFSITE_RETENTION_DAYS_UPLOADS", 365
    )
    assert get_setting("LOG_LEVEL") == "ERROR", "TestingConfig's level, as before"
    assert get_setting("LOG_MAX_BYTES") == _env_int("LOG_MAX_BYTES", 10485760)
    assert get_setting("LOG_BACKUP_COUNT") == _env_int("LOG_BACKUP_COUNT", 5)
    assert get_setting("LANGUAGE_DEBUG_HEADERS") is False
    assert get_setting("SLOW_QUERY_THRESHOLD_SECONDS") == 1.0
    assert {
        key: get_setting(key)
        for key in (
            "NOTIFICATION_RETENTION_DAYS",
            "PAYMENT_TRANSACTION_RETENTION_DAYS",
            "SCHEDULED_RELEASE_LATE_WARNING_MINUTES",
            "HEALTH_RESOURCE_WARNING_PERCENT",
            "HEALTH_RESOURCE_CRITICAL_PERCENT",
            "REDIS_FAILURE_ALERT_COOLDOWN_SECONDS",
        )
    } == {
        "NOTIFICATION_RETENTION_DAYS": 180,
        "PAYMENT_TRANSACTION_RETENTION_DAYS": 1825,  # five years (owner decision 9); 365 before
        "SCHEDULED_RELEASE_LATE_WARNING_MINUTES": 15,
        "HEALTH_RESOURCE_WARNING_PERCENT": 85,  # the Prometheus disk alert (owner decision 40c)
        "HEALTH_RESOURCE_CRITICAL_PERCENT": 90,
        "REDIS_FAILURE_ALERT_COOLDOWN_SECONDS": 300,
    }
    assert REGISTRY["REDIS_FAILURE_ALERT_COOLDOWN_SECONDS"].services == ("telegram_bot", "staff_bot")


# ── Backups ───────────────────────────────────────────────────────────


@pytest.fixture
def backup_dir(app, tmp_path, monkeypatch):
    monkeypatch.setitem(app.config, "BACKUP_LOCAL_DIR", str(tmp_path))
    monkeypatch.setitem(app.config, "BACKUP_RCLONE_REMOTE", "gdrive:bluestream-backups")
    return tmp_path


def _old_backup(directory, name, days):
    path = directory / name
    path.write_bytes(b"old")
    stamp = _days_ago(days).timestamp()
    os.utime(path, (stamp, stamp))
    return path


def _run_nightly_backup():
    """`backup.database` as beat runs it, with pg_dump and rclone stubbed; returns the rclone argv lists."""
    dump = MagicMock(returncode=0)
    dump.stdout = io.BytesIO(b"PGDMP-fake")
    with (
        patch.object(backup_tasks, "_build_pg_dump_env", return_value=(["pg_dump"], {})),
        patch.object(backup_tasks.shutil, "which", side_effect=lambda binary: f"/usr/bin/{binary}"),
        patch.object(backup_tasks.subprocess, "Popen", return_value=dump),
        patch.object(backup_tasks.subprocess, "run", return_value=MagicMock(returncode=0, stderr="")) as run,
        patch.object(backup_tasks, "audit_logger"),
    ):
        result = backup_tasks.backup_database_task.run()
    assert result["success"] is True, result
    return [call.args[0] for call in run.call_args_list]


def _offsite_prune_age(argv_lists):
    (prune,) = [argv for argv in argv_lists if argv[:2] == ["rclone", "delete"]]
    return prune[prune.index("--min-age") + 1]


def test_the_nightly_backup_prunes_by_the_admins_retention(app, db, admin, backup_dir):  # noqa: F811
    week_old = _old_backup(backup_dir, "db-week-old.dump.gz", 7)
    month_old = _old_backup(backup_dir, "db-month-old.dump.gz", 30)

    # No override rows: 14 days here, 90 on Google Drive, as compose passed them.
    calls = _run_nightly_backup()
    assert (week_old.exists(), month_old.exists()) == (True, False)
    assert _offsite_prune_age(calls) == f"{get_setting('BACKUP_OFFSITE_RETENTION_DAYS_DB')}d"

    saved = _patch(app, admin, {"BACKUP_LOCAL_RETENTION_DAYS": 3, "BACKUP_OFFSITE_RETENTION_DAYS_DB": 30})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == []

    calls = _run_nightly_backup()
    assert not week_old.exists(), "older than the admin's 3 days"
    assert _offsite_prune_age(calls) == "30d"


def test_a_backup_retention_below_one_day_is_refused(app, db, admin):  # noqa: F811
    refused = _patch(app, admin, {"BACKUP_LOCAL_RETENTION_DAYS": 0, "BACKUP_OFFSITE_RETENTION_DAYS_UPLOADS": 0})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert set(refused.get_json()["data"]["errors"]) == {
        "BACKUP_LOCAL_RETENTION_DAYS",
        "BACKUP_OFFSITE_RETENTION_DAYS_UPLOADS",
    }


RETENTION_KEYS = (
    "AUDIT_LOG_RETENTION_DAYS",
    "NOTIFICATION_RETENTION_DAYS",
    "PAYMENT_TRANSACTION_RETENTION_DAYS",
    "BACKUP_LOCAL_RETENTION_DAYS",
    "BACKUP_OFFSITE_RETENTION_DAYS_DB",
    "BACKUP_OFFSITE_RETENTION_DAYS_UPLOADS",
)


def test_a_retention_past_ten_years_is_refused(app, db, admin):  # noqa: F811
    # A typo such as 800000 would make every weekly cleanup's `now - timedelta(days=N)` overflow.
    before = {key: get_setting(key) for key in RETENTION_KEYS}
    refused = _patch(app, admin, {key: 800000 for key in RETENTION_KEYS})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert set(refused.get_json()["data"]["errors"]) == set(RETENTION_KEYS)
    assert {key: get_setting(key) for key in RETENTION_KEYS} == before

    saved = _patch(app, admin, {key: 3650 for key in RETENTION_KEYS})
    assert saved.status_code == 200, saved.get_data(as_text=True)


# ── Record retention ──────────────────────────────────────────────────


def _notification(db, user, days_old):
    row = Notification(
        user_id=user.id,
        notification_type="system_alert",
        channel=NotificationChannel.TELEGRAM,
        title="t",
        message=f"m-{uuid.uuid4()}",
    )
    db.session.add(row)
    db.session.flush()
    row.created_at = _days_ago(days_old)
    db.session.commit()
    return row.id


def _payment_transaction(db, payment, days_old):
    row = PaymentTransaction(
        payment_id=payment.id, transaction_type="charge", amount=payment.amount, status="success", success=True
    )
    db.session.add(row)
    db.session.flush()
    row.created_at = _days_ago(days_old)
    db.session.commit()
    return row.id


def test_the_weekly_notification_cleanup_keeps_the_admins_period(app, db, admin, sample_user):  # noqa: F811
    seeded = {days: _notification(db, sample_user, days) for days in (60, 120, 200)}

    def left():
        return {days for days, row_id in seeded.items() if db.session.get(Notification, row_id) is not None}

    notification_tasks.cleanup_old_notifications.run()
    assert left() == {60, 120}, "no override: 180 days, as before"

    assert _patch(app, admin, {"NOTIFICATION_RETENTION_DAYS": 90}).status_code == 200
    db.session.expire_all()
    notification_tasks.cleanup_old_notifications.run()
    assert left() == {60}


def test_the_weekly_payment_cleanup_keeps_the_admins_period(app, db, admin, sample_payment):  # noqa: F811
    seeded = {days: _payment_transaction(db, sample_payment, days) for days in (100, 200, 400, 1900)}

    def left():
        return {days for days, row_id in seeded.items() if db.session.get(PaymentTransaction, row_id) is not None}

    payment_tasks.cleanup_old_payment_records.run()
    assert left() == {100, 200, 400}, "no override: five years (owner decision 9), so a year-old entry stays"

    assert _patch(app, admin, {"PAYMENT_TRANSACTION_RETENTION_DAYS": 150}).status_code == 200
    db.session.expire_all()
    payment_tasks.cleanup_old_payment_records.run()
    assert left() == {100}

    refused = _patch(app, admin, {"PAYMENT_TRANSACTION_RETENTION_DAYS": 30})
    assert refused.status_code == 400 and set(refused.get_json()["data"]["errors"]) == {
        "PAYMENT_TRANSACTION_RETENTION_DAYS"
    }


# ── Late scheduled-order release ──────────────────────────────────────


def _release_twenty_minutes_late(db, monkeypatch):
    """The sweep, 20 minutes after a due order's release time; returns the late warnings it logged."""
    order = dated_order(db, local_date() - timedelta(days=1), created_at=eleven_yesterday() - timedelta(days=1))
    now = OrderScheduleService.release_at(order) + timedelta(minutes=20)
    monkeypatch.setattr("business_app.services.order_schedule_service.get_utc_now", lambda: now)
    warnings = []
    monkeypatch.setattr(order_tasks.logger, "warning", lambda message, *args: warnings.append(message % args))
    assert order_tasks.release_due_scheduled_orders()["released"] == 1
    return [text for text in warnings if "late" in text]


def test_a_release_later_than_the_admins_threshold_logs_a_warning(app, db, admin, monkeypatch):  # noqa: F811
    assert len(_release_twenty_minutes_late(db, monkeypatch)) == 1, "no override: 15 min, as before"

    assert _patch(app, admin, {"SCHEDULED_RELEASE_LATE_WARNING_MINUTES": 30}).status_code == 200
    assert _release_twenty_minutes_late(db, monkeypatch) == []


def test_the_late_warning_must_stay_above_the_release_check_interval(app, db, admin):  # noqa: F811
    refused = _patch(app, admin, {"SCHEDULED_RELEASE_LATE_WARNING_MINUTES": 5})
    assert refused.status_code == 400
    assert set(refused.get_json()["data"]["errors"]) == {"SCHEDULED_RELEASE_LATE_WARNING_MINUTES"}

    # Lengthening the check past the warning is refused too: the rule re-runs on a save of either key.
    assert _patch(app, admin, {"SCHEDULED_RELEASE_SWEEP_MINUTES": 20}).status_code == 400


# ── Health check levels ───────────────────────────────────────────────


@pytest.fixture
def usage_at_85_percent(monkeypatch):
    monkeypatch.setattr(
        monitoring.psutil, "disk_usage", lambda path: SimpleNamespace(total=100 * 1024**3, used=85 * 1024**3, free=0)
    )
    monkeypatch.setattr(
        monitoring.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(percent=85.0, total=1024**3, available=0, used=1024**3),
    )


def _resource_statuses(app, monkeypatch):
    monkeypatch.setattr(monitoring.health_checker, "_cache", {})
    checks = _client(app).get("/health/detailed").get_json()["checks"]
    return checks["disk_space"]["status"], checks["memory"]["status"]


def test_the_detailed_health_check_uses_the_admins_levels(
    app, db, admin, usage_at_85_percent, monkeypatch  # noqa: F811
):
    assert _resource_statuses(app, monkeypatch) == ("degraded", "degraded"), "no override: 85% / 90%"

    assert _patch(app, admin, {"HEALTH_RESOURCE_WARNING_PERCENT": 86}).status_code == 200
    assert _resource_statuses(app, monkeypatch) == ("healthy", "healthy")

    both = {"HEALTH_RESOURCE_WARNING_PERCENT": 70, "HEALTH_RESOURCE_CRITICAL_PERCENT": 85}
    assert _patch(app, admin, both).status_code == 200
    assert _resource_statuses(app, monkeypatch) == ("unhealthy", "unhealthy")


def test_with_no_row_the_health_levels_are_the_prometheus_alert_levels(app, db, monkeypatch):
    """Owner decision 40c: degraded from the disk alert's 85%, unhealthy from the memory alert's 90%."""
    for used, expected in ((84, "healthy"), (85, "degraded"), (89, "degraded"), (90, "unhealthy")):
        monkeypatch.setattr(
            monitoring.psutil,
            "disk_usage",
            lambda path, used=used: SimpleNamespace(total=100 * 1024**3, used=used * 1024**3, free=0),
        )
        monkeypatch.setattr(
            monitoring.psutil,
            "virtual_memory",
            lambda used=used: SimpleNamespace(percent=float(used), total=1024**3, available=0, used=1024**3),
        )
        assert _resource_statuses(app, monkeypatch) == (expected, expected), used


def test_the_health_warning_level_must_stay_below_the_critical_one(app, db, admin):  # noqa: F811
    refused = _patch(app, admin, {"HEALTH_RESOURCE_CRITICAL_PERCENT": 75})

    assert refused.status_code == 400
    assert set(refused.get_json()["data"]["errors"]) == {"HEALTH_RESOURCE_WARNING_PERCENT"}


# ── Logging and diagnostics ───────────────────────────────────────────


@pytest.fixture
def fresh_logging_setup(app, tmp_path, monkeypatch):
    """Runs the logging setup `create_app` runs once at start (the restart the page asks for), then puts every
    logger it touches back the way it was."""
    names = ["", "security", "performance", "business", "database", "flask.app", "werkzeug", "celery", "gunicorn"]
    loggers = [logging.getLogger(name) for name in names] + [app.logger]
    saved = [(logger, list(logger.handlers), logger.level, logger.propagate) for logger in loggers]
    monkeypatch.setitem(app.config, "LOG_FILE", str(tmp_path / "app.log"))
    monkeypatch.delattr(app, "_logging_initialized", raising=False)

    def run():
        monkeypatch.delattr(app, "_logging_initialized", raising=False)
        setup_enhanced_logging(app)
        (main,) = [
            handler
            for handler in app.logger.handlers
            if isinstance(handler, logging.handlers.RotatingFileHandler) and handler.baseFilename.endswith("app.log")
        ]
        return main

    yield run
    for logger, handlers, level, propagate in saved:
        for handler in logger.handlers:
            if handler not in handlers:
                handler.close()
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate


def test_the_logging_setup_applies_the_admins_values_after_a_restart(
    app, db, admin, fresh_logging_setup  # noqa: F811
):
    main = fresh_logging_setup()
    assert (app.logger.level, main.level) == (logging.ERROR, logging.ERROR), "no override: TestingConfig's level"
    assert (main.maxBytes, main.backupCount) == (get_setting("LOG_MAX_BYTES"), get_setting("LOG_BACKUP_COUNT"))

    saved = _patch(app, admin, {"LOG_LEVEL": "WARNING", "LOG_MAX_BYTES": 2097152, "LOG_BACKUP_COUNT": 3})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == LOG_SERVICES

    main = fresh_logging_setup()
    assert (app.logger.level, main.level) == (logging.WARNING, logging.WARNING)
    assert (main.maxBytes, main.backupCount) == (2097152, 3)


def test_a_log_level_outside_the_choices_is_refused(app, db, admin):  # noqa: F811
    refused = _patch(app, admin, {"LOG_LEVEL": "VERBOSE", "LOG_MAX_BYTES": 1024})

    assert refused.status_code == 400
    assert set(refused.get_json()["data"]["errors"]) == {"LOG_LEVEL", "LOG_MAX_BYTES"}


def test_the_language_debug_headers_follow_the_switch_with_no_restart(app, db, admin):  # noqa: F811
    assert "X-App-Language" not in _client(app).get("/health").headers

    saved = _patch(app, admin, {"LANGUAGE_DEBUG_HEADERS": True})
    assert saved.status_code == 200 and saved.get_json()["data"]["restart_required"] == []

    headers = _client(app).get("/health").headers
    assert "X-App-Language" in headers and "X-App-Language-Source" in headers


class _HalfSecondClock:
    """`service_logging`'s clock: each read is half a second after the last, so a timed query takes 0.5 s."""

    def __init__(self):
        self.now = 0.0

    def time(self):
        self.now += 0.5
        return self.now


@pytest.fixture
def database_log(monkeypatch):
    """What the 'database' logger writes, and a half-second query clock (only `service_logging` reads it)."""
    from business_app.utils import service_logging

    monkeypatch.setattr(service_logging, "time", _HalfSecondClock())
    records = []
    handler = logging.Handler(level=logging.DEBUG)
    handler.emit = records.append
    logger = logging.getLogger("database")
    previous_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    yield records
    logger.removeHandler(handler)
    logger.setLevel(previous_level)


def _product_list_query_logs(app, records):
    records.clear()
    response = _client(app).get("/api/v1/products/")
    assert response.status_code == 200, response.get_data(as_text=True)
    return [(record.levelname, record.getMessage(), record.is_slow) for record in records]


def test_a_query_slower_than_the_saved_time_is_logged_as_slow_with_no_restart(
    app, db, admin, sample_product, database_log  # noqa: F811
):
    # The product list's timed query takes 0.5 s here: under today's 1 s.
    assert _product_list_query_logs(app, database_log) == [("DEBUG", "Query: query", False)]

    saved = _patch(app, admin, {"SLOW_QUERY_THRESHOLD_SECONDS": 0.25})
    assert saved.status_code == 200 and saved.get_json()["data"]["restart_required"] == []

    assert _product_list_query_logs(app, database_log) == [("WARNING", "SLOW Query: query", True)]
