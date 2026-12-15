"""Audit log retention on the Settings page (group `system`, spec 2026-12-13 §8): ONE key per rule.

The weekly beat entry passes no kwargs; `cleanup_old_audit_logs_task` reads AUDIT_LOG_RETENTION_DAYS,
AUDIT_LOG_BATCH_SIZE and AUDIT_LOG_PRESERVE_CRITICAL from the app config when it runs. So with no override rows it
keeps exactly what it kept before (90 days, critical events kept), and an admin's change made through the real
`PATCH /api/v1/admin/settings` applies to the very next run, with no beat restart.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from business_app.models.audit import AuditEventType, AuditLog, AuditSeverity
from business_app.tasks import audit_tasks
from shared.settings import REGISTRY, get_setting
from tests.integration.test_admin_settings_api import _patch, admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

KEYS = ("AUDIT_LOG_RETENTION_DAYS", "AUDIT_LOG_BATCH_SIZE", "AUDIT_LOG_PRESERVE_CRITICAL")


def _log(db, days_old, severity=AuditSeverity.LOW):
    log = AuditLog(
        event_id=str(uuid.uuid4()),
        event_type=AuditEventType.LOGIN_SUCCESS,
        severity=severity,
        action="login",
    )
    db.session.add(log)
    db.session.flush()
    log.created_at = datetime.now(timezone.utc) - timedelta(days=days_old)
    db.session.commit()
    return log.event_id


def _run_weekly_cleanup():
    """The beat entry's call: the task with no arguments."""
    return audit_tasks.cleanup_old_audit_logs_task.run()


def _left(event_ids):
    return {row.event_id for row in AuditLog.query.filter(AuditLog.event_id.in_(event_ids)).all()}


def test_the_audit_retention_keys_are_registered_once_with_todays_defaults(app):
    for key in KEYS:
        definition = REGISTRY[key]
        assert definition.group == "system" and definition.section == "retention"
        assert definition.services == ("celery_worker",) and not definition.beat_reload
    # Zero rows: the config class's values, which were the beat kwargs' env defaults too.
    assert [get_setting(key) for key in KEYS] == [90, 1000, True]


def test_the_cleanup_reads_the_admins_retention_when_it_runs(app, db, admin):  # noqa: F811
    recent = _log(db, 5)
    month_old = _log(db, 40)
    critical = _log(db, 40, AuditSeverity.CRITICAL)
    ancient = _log(db, 100)
    seeded = [recent, month_old, critical, ancient]

    # No override rows: 90 days, critical kept — what the beat kwargs used to pass.
    result = _run_weekly_cleanup()
    assert result["status"] == "success"
    assert _left(seeded) == {recent, month_old, critical}

    saved = _patch(app, admin, {"AUDIT_LOG_RETENTION_DAYS": 30})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == []
    _run_weekly_cleanup()
    assert _left(seeded) == {recent, critical}, "critical security events stay while the switch is on"

    assert _patch(app, admin, {"AUDIT_LOG_PRESERVE_CRITICAL": False}).status_code == 200
    _run_weekly_cleanup()
    assert _left(seeded) == {recent}


def test_the_cleanup_deletes_in_the_admins_batch_size(app, db, admin):  # noqa: F811
    for _ in range(150):
        _log(db, 200)
    assert _patch(app, admin, {"AUDIT_LOG_BATCH_SIZE": 100}).status_code == 200

    result = _run_weekly_cleanup()

    assert (result["total_deleted"], result["batches_processed"]) == (150, 2)


@pytest.mark.parametrize(("key", "bad"), [("AUDIT_LOG_RETENTION_DAYS", 6), ("AUDIT_LOG_BATCH_SIZE", 99)])
def test_a_retention_below_its_floor_is_refused(app, db, admin, key, bad):  # noqa: F811
    refused = _patch(app, admin, {key: bad})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert set(refused.get_json()["data"]["errors"]) == {key}
