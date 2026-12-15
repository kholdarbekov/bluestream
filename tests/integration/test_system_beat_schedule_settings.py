"""The Celery beat schedules on the Settings page (group `system`, spec 2026-12-13 §4): every converted beat entry is
built from its `SCHEDULE_*` setting, a deploy with no override rows builds exactly the schedule that shipped, and an
admin's change made through the real `PATCH /api/v1/admin/settings` restarts beat (DBBackedScheduler), which then
builds the admin's schedule. The save refuses what beat could not build (a malformed cron) and what would break a rule
(a customer message outside 09:00-18:00, a nightly sales run before the one it reads).
"""

import pytest
from celery.schedules import crontab

from shared.settings import REGISTRY, get_setting
from shared.settings.validators import crontab_from_expression
from tests.integration.test_admin_settings_api import _patch, admin  # noqa: F401  (fixture)
from tests.integration.test_beat_settings_reload import BeatExited, celery_module, scheduler  # noqa: F401  (fixtures)

pytestmark = pytest.mark.integration

# Beat entry -> (its setting, the schedule that shipped before the Settings page). Zero rows must build exactly these.
SHIPPED = {
    "driver-expense-waiting-digest": ("SCHEDULE_DRIVER_EXPENSE_DIGEST_TIME", crontab(hour=9, minute=30)),
    "process-subscription-billing": ("SCHEDULE_SUBSCRIPTION_BILLING_TIME", crontab(hour=9, minute=0)),
    "expire-loyalty-points": ("SCHEDULE_LOYALTY_POINTS_EXPIRY_TIME", crontab(hour=0, minute=0)),
    "points-expiring-reminders": ("SCHEDULE_POINTS_EXPIRING_REMINDER_TIME", crontab(hour=10, minute=0)),
    "update-loyalty-tiers": ("SCHEDULE_LOYALTY_TIERS_CRON", crontab(hour=1, minute=0, day_of_month=1)),
    "grant-birthday-bonuses": ("SCHEDULE_BIRTHDAY_BONUS_TIME", crontab(hour=6, minute=0)),
    "process-pending-referral-rewards": ("SCHEDULE_REFERRAL_REWARDS_TIME", crontab(hour=2, minute=0)),
    "process-daily-surprise-rewards": ("SCHEDULE_SURPRISE_REWARDS_TIME", crontab(hour=0, minute=20)),
    "monitor-delivery-delays": ("SCHEDULE_DELIVERY_DELAY_MONITOR_CRON", crontab(hour="*/12", minute=0)),
    "monitor-stranded-deliveries": ("SCHEDULE_STRANDED_DELIVERY_MONITOR_EVERY_MINUTES", crontab(minute="*/15")),
    "reenqueue-stale-pool-deliveries": ("SCHEDULE_STALE_POOL_REENQUEUE_CRON", crontab(minute="5-55/10")),
    "recompute-eta-plan": ("SCHEDULE_ETA_PLAN_RECOMPUTE_CRON", crontab(minute="3-53/10")),
    "fit-eta-model": ("SCHEDULE_ETA_MODEL_FIT_CRON", crontab(hour=5, minute=30, day_of_week=1)),
    "reconcile-pending-payments": ("SCHEDULE_PENDING_PAYMENT_RECONCILE_EVERY_MINUTES", crontab(minute="*/15")),
    "reconcile-completed-payment-side-effects": ("SCHEDULE_PAYMENT_SIDE_EFFECTS_CRON", crontab(minute="7-59/15")),
    "mark-overdue-cod-reconciliation-sessions": ("SCHEDULE_OVERDUE_COD_SESSIONS_MINUTE", crontab(minute=15)),
    "daily-analytics-report": ("SCHEDULE_DAILY_ANALYTICS_REPORT_TIME", crontab(hour=23, minute=0)),
    "monitor-business-kpis": ("SCHEDULE_BUSINESS_KPI_MONITOR_TIME", crontab(hour=23, minute=30)),
    "cleanup-old-notifications": ("SCHEDULE_NOTIFICATION_CLEANUP_CRON", crontab(hour=2, minute=0, day_of_week=1)),
    "auto-confirm-orders": ("SCHEDULE_AUTO_CONFIRM_ORDERS_EVERY_MINUTES", crontab(minute="*/10")),
    "expire-agent-order-confirmations": ("SCHEDULE_AGENT_CONFIRMATION_EXPIRY_EVERY_MINUTES", crontab(minute="*/10")),
    "abandon-stale-sales-visits": ("SCHEDULE_STALE_SALES_VISITS_MINUTE", crontab(minute=25)),
    "recompute-sales-outlets": ("SCHEDULE_SALES_OUTLET_RECOMPUTE_TIME", crontab(hour=1, minute=0)),
    "update-sales-outlet-stages": ("SCHEDULE_SALES_OUTLET_STAGES_TIME", crontab(hour=1, minute=10)),
    "snapshot-sales-agent-day-plans": ("SCHEDULE_SALES_DAY_PLAN_SNAPSHOT_TIME", crontab(hour=1, minute=20)),
    "sync-sales-pay-ledger": ("SCHEDULE_SALES_PAY_LEDGER_SYNC_TIME", crontab(hour=1, minute=40)),
    "notify-sales-exception-summary": ("SCHEDULE_SALES_EXCEPTION_SUMMARY_TIME", crontab(hour=8, minute=0)),
    "nudges-hourly": ("SCHEDULE_NUDGES_MINUTE", crontab(minute=35)),
    "nudge-reasons-purge-daily": ("SCHEDULE_NUDGE_REASONS_PURGE_TIME", crontab(hour=3, minute=40)),
    "cancel-abandoned-orders": ("SCHEDULE_ABANDONED_ORDERS_MINUTE", crontab(minute=15)),
    "monitor-order-anomalies": ("SCHEDULE_ORDER_ANOMALY_MONITOR_MINUTE", crontab(minute=5)),
    "price-change-tick": ("SCHEDULE_PRICE_CHANGE_TICK_EVERY_MINUTES", crontab(minute="*/5")),
    "celery-heartbeat": ("SCHEDULE_CELERY_HEARTBEAT_EVERY_MINUTES", crontab(minute="*/5")),
    "optimize-delivery-routes": ("SCHEDULE_ROUTE_OPTIMIZATION_TIME", crontab(hour=7, minute=0)),
    "cleanup-old-payment-records": (
        "SCHEDULE_PAYMENT_RECORDS_CLEANUP_CRON",
        crontab(hour=3, minute=20, day_of_week=0),
    ),
    "weekly-business-report": ("SCHEDULE_WEEKLY_BUSINESS_REPORT_CRON", crontab(hour=8, minute=0, day_of_week=1)),
    "weekly-agent-performance-report": (
        "SCHEDULE_WEEKLY_AGENT_REPORT_CRON",
        crontab(hour=8, minute=10, day_of_week=1),
    ),
    "generate-demand-forecast": ("SCHEDULE_DEMAND_FORECAST_CRON", crontab(hour=8, minute=30, day_of_week=1)),
    "cleanup-old-audit-logs": ("SCHEDULE_AUDIT_LOG_CLEANUP_CRON", crontab(hour=3, minute=0, day_of_week=0)),
    "audit-log-statistics": ("SCHEDULE_AUDIT_LOG_STATS_CRON", crontab(hour=3, minute=30, day_of_week=0)),
    "cleanup-expired-sessions": ("SCHEDULE_EXPIRED_SESSIONS_CLEANUP_TIME", crontab(hour=4, minute=0)),
    "cleanup-inactive-users": ("SCHEDULE_INACTIVE_USERS_CLEANUP_CRON", crontab(hour=3, minute=45, day_of_week=0)),
    "cleanup-orphaned-data": ("SCHEDULE_ORPHANED_DATA_CLEANUP_TIME", crontab(hour=3, minute=10)),
    "session-cleanup-health-check": ("SCHEDULE_SESSION_HEALTH_CHECK_TIME", crontab(hour=4, minute=15)),
    "process-tryout-reminders": ("SCHEDULE_TRYOUT_REMINDERS_TIME", crontab(hour=9, minute=30)),
    "cleanup-expired-inventory-reservations": (
        "SCHEDULE_INVENTORY_RESERVATION_CLEANUP_TIME",
        crontab(hour=1, minute=10),
    ),
    "generate-inventory-report": ("SCHEDULE_INVENTORY_REPORT_TIME", crontab(hour=6, minute=0)),
    "auto-reorder-products": ("SCHEDULE_AUTO_REORDER_TIME", crontab(hour=6, minute=30)),
    "backup-database": ("SCHEDULE_DATABASE_BACKUP_TIME", crontab(hour=2, minute=30)),
    "backup-uploads": ("SCHEDULE_UPLOADS_BACKUP_CRON", crontab(hour=3, minute=0, day_of_week=0)),
    "reconcile-customer-link-invariants": ("SCHEDULE_CUSTOMER_LINK_INVARIANTS_TIME", crontab(hour=3, minute=30)),
    "van-stock-transfer-alerts": ("SCHEDULE_VAN_STOCK_TRANSFER_ALERTS_EVERY_MINUTES", crontab(minute="*/15")),
    "van-stock-daily-digest": ("SCHEDULE_VAN_STOCK_DIGEST_TIME", crontab(hour=9, minute=0)),
    "van-stock-integrity-check": ("SCHEDULE_VAN_STOCK_INTEGRITY_TIME", crontab(hour=3, minute=30)),
}


def _schedule(celery_module, app, entry):  # noqa: F811
    return celery_module.make_celery(app).conf.beat_schedule[entry]["schedule"]


@pytest.mark.parametrize("entry", sorted(SHIPPED))
def test_every_schedule_setting_is_beat_bound_and_zero_rows_build_the_shipped_schedule(
    app, db, celery_module, entry  # noqa: F811
):
    key, shipped = SHIPPED[entry]
    definition = REGISTRY[key]
    assert definition.group == "system" and definition.beat_reload and definition.services == ("celery_beat",)

    assert _schedule(celery_module, app, entry) == shipped


def test_an_admins_schedules_restart_beat_which_builds_them(app, db, admin, celery_module, scheduler):  # noqa: F811
    changes = {
        "SCHEDULE_SUBSCRIPTION_BILLING_TIME": "7:15",  # a daily time, as the time picker may send it
        "SCHEDULE_NOTIFICATION_CLEANUP_CRON": " 30 4 * * 2 ",  # a cron string
        "SCHEDULE_AUTO_CONFIRM_ORDERS_EVERY_MINUTES": 5,  # every N minutes
        "SCHEDULE_OVERDUE_COD_SESSIONS_MINUTE": 45,  # a minute past each hour
    }
    saved = _patch(app, admin, changes)
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == [], "beat restarts itself; the admin restarts nothing"

    with pytest.raises(BeatExited):
        scheduler.sync()
    assert scheduler.exits == [0]

    # The respawned beat builds each entry from the admin's value.
    schedule = celery_module.make_celery(app).conf.beat_schedule
    assert schedule["process-subscription-billing"]["schedule"] == crontab(hour=7, minute=15)
    assert schedule["cleanup-old-notifications"]["schedule"] == crontab(hour=4, minute=30, day_of_week=2)
    assert schedule["auto-confirm-orders"]["schedule"] == crontab(minute="*/5")
    assert schedule["mark-overdue-cod-reconciliation-sessions"]["schedule"] == crontab(minute=45)
    # The options that stay in code are untouched; an entry nobody changed keeps its schedule.
    assert schedule["monitor-business-kpis"]["options"] == {"time_limit": 3600}
    assert schedule["expire-agent-order-confirmations"]["schedule"] == crontab(minute="*/10")

    scheduler.exits.clear()
    scheduler.sync()
    assert scheduler.exits == [], "built from the current values: no restart loop"


@pytest.mark.parametrize("bad", ["0 3 * *", "61 3 * * 0", "0 3 * * funday", "every sunday", ""])
def test_a_cron_beat_cannot_build_is_refused_and_nothing_changes(app, db, admin, bad):  # noqa: F811
    key = "SCHEDULE_LOYALTY_TIERS_CRON"

    refused = _patch(app, admin, {key: bad})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert set(refused.get_json()["data"]["errors"]) == {key}
    assert get_setting(key) == "0 1 1 * *"


@pytest.mark.parametrize(("value", "accepted"), [("08:59", False), ("09:00", True), ("17:59", True), ("18:00", False)])
def test_the_points_reminder_starts_inside_the_customer_send_window(app, db, admin, value, accepted):  # noqa: F811
    key = "SCHEDULE_POINTS_EXPIRING_REMINDER_TIME"

    response = _patch(app, admin, {key: value})

    if accepted:
        assert response.status_code == 200, response.get_data(as_text=True)
        assert get_setting(key) == value
    else:
        assert response.status_code == 400, response.get_data(as_text=True)
        assert response.get_json()["data"]["errors"] == {
            key: "Must be from 09:00 to before 18:00: customers may be messaged only in that window"
        }
        assert get_setting(key) == "10:00"


def test_each_nightly_sales_run_must_start_after_the_one_it_reads(app, db, admin):  # noqa: F811
    recompute, stages = "SCHEDULE_SALES_OUTLET_RECOMPUTE_TIME", "SCHEDULE_SALES_OUTLET_STAGES_TIME"

    before = _patch(app, admin, {stages: "00:50"})
    assert before.status_code == 400
    assert before.get_json()["data"]["errors"] == {stages: "Must be later than Outlet due-date recompute time (01:00)"}

    # Moving the earlier run past the later one re-checks the later one (depends_on).
    past = _patch(app, admin, {recompute: "01:15"})
    assert past.status_code == 400
    assert past.get_json()["data"]["errors"] == {stages: "Must be later than Outlet due-date recompute time (01:15)"}
    assert get_setting(recompute) == "01:00"

    # Both moved together in one save keep the order, and the save goes through.
    together = _patch(app, admin, {recompute: "00:30", stages: "00:50"})
    assert together.status_code == 200, together.get_data(as_text=True)
    assert (get_setting(recompute), get_setting(stages)) == ("00:30", "00:50")


def test_admin_moves_backups_reminders_and_stock_runs_and_beat_rebuilds_them(
    app, db, admin, celery_module, scheduler  # noqa: F811
):
    changes = {
        "SCHEDULE_DATABASE_BACKUP_TIME": "01:45",
        "SCHEDULE_UPLOADS_BACKUP_CRON": "0 4 * * 6",
        "SCHEDULE_NUDGES_MINUTE": 50,
        "SCHEDULE_VAN_STOCK_TRANSFER_ALERTS_EVERY_MINUTES": 20,
        "SCHEDULE_WEEKLY_AGENT_REPORT_CRON": "15 9 * * 2",
    }
    saved = _patch(app, admin, changes)
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == []

    with pytest.raises(BeatExited):
        scheduler.sync()

    schedule = celery_module.make_celery(app).conf.beat_schedule
    assert schedule["backup-database"]["schedule"] == crontab(hour=1, minute=45)
    assert schedule["backup-uploads"]["schedule"] == crontab(hour=4, minute=0, day_of_week=6)
    assert schedule["nudges-hourly"] == {
        "task": "onboarding.run_hourly",
        "schedule": crontab(minute=50),
        "options": {"time_limit": 1800},  # the option stays in code
    }
    assert schedule["van-stock-transfer-alerts"]["schedule"] == crontab(minute="*/20")
    assert schedule["weekly-agent-performance-report"]["schedule"] == crontab(hour=9, minute=15, day_of_week=2)
    assert schedule["weekly-business-report"]["schedule"] == crontab(hour=8, minute=0, day_of_week=1)


@pytest.mark.parametrize("key", ["SCHEDULE_CELERY_HEARTBEAT_EVERY_MINUTES", "SCHEDULE_PRICE_CHANGE_TICK_EVERY_MINUTES"])
def test_heartbeat_and_price_tick_stay_within_their_alerts_ten_minutes(
    app, db, admin, celery_module, key  # noqa: F811
):
    # The worker healthcheck / CeleryHeartbeatStale (900 s) and PriceChangeSwitchLate (600 s) bound these.
    refused = _patch(app, admin, {key: 11})
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert set(refused.get_json()["data"]["errors"]) == {key}
    assert get_setting(key) == 5

    accepted = _patch(app, admin, {key: 10})
    assert accepted.status_code == 200, accepted.get_data(as_text=True)
    entry = {v[0]: k for k, v in SHIPPED.items()}[key]
    assert _schedule(celery_module, app, entry) == crontab(minute="*/10")


@pytest.mark.parametrize(
    "key", ["SCHEDULE_AUTO_CONFIRM_ORDERS_EVERY_MINUTES", "SCHEDULED_RELEASE_SWEEP_MINUTES"]
)
def test_an_every_n_minutes_that_does_not_divide_the_hour_is_refused(app, db, admin, key):  # noqa: F811
    # crontab(minute="*/7") runs at :00, :07 … :56 and :00 again: the last gap is 4 minutes, not 7.
    before = get_setting(key)
    refused = _patch(app, admin, {key: 7})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert set(refused.get_json()["data"]["errors"]) == {key}
    assert get_setting(key) == before

    assert _patch(app, admin, {key: 12}).status_code == 200


@pytest.mark.parametrize("cron", ["0 3 1 * *", "0 3 * 1-11 0", "0 3 1-28 * *"])
def test_an_uploads_backup_less_often_than_weekly_is_refused(app, db, admin, cron):  # noqa: F811
    # The UploadsBackupStale alert fires when the last good one is over 8 days old.
    key = "SCHEDULE_UPLOADS_BACKUP_CRON"

    refused = _patch(app, admin, {key: cron})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["errors"] == {
        key: 'Must run at least once a week: leave day of month and month as "*"'
    }
    assert get_setting(key) == "0 3 * * 0"
    assert set(_patch(app, admin, {key: "every sunday"}).get_json()["data"]["errors"]) == {key}
    assert _patch(app, admin, {key: "0 4 * * 3,6"}).status_code == 200


@pytest.mark.parametrize(
    ("later", "earlier", "label"),
    [
        ("SCHEDULE_AUTO_REORDER_TIME", "SCHEDULE_INVENTORY_REPORT_TIME", "Daily stock report time"),
        (
            "SCHEDULE_SESSION_HEALTH_CHECK_TIME",
            "SCHEDULE_EXPIRED_SESSIONS_CLEANUP_TIME",
            "Expired sessions cleanup time",
        ),
    ],
)
def test_a_run_that_reads_another_runs_result_must_start_after_it(app, db, admin, later, earlier, label):  # noqa: F811
    earlier_at = get_setting(earlier)
    before = _patch(app, admin, {later: earlier_at})
    assert before.status_code == 400
    assert before.get_json()["data"]["errors"] == {later: f"Must be later than {label} ({earlier_at})"}

    # Moving the earlier run past the later one re-checks the later one (depends_on).
    past = _patch(app, admin, {earlier: "23:00"})
    assert past.status_code == 400
    assert set(past.get_json()["data"]["errors"]) == {later}

    together = _patch(app, admin, {earlier: "05:00", later: "05:20"})
    assert together.status_code == 200, together.get_data(as_text=True)


def test_the_audit_and_session_cleanups_pass_no_kwargs(app, db, celery_module):  # noqa: F811
    """The audit cleanup reads its retention from the Settings page when it runs (one key, not a beat-time copy);
    the session cleanup's batch size is the task's own default."""
    schedule = celery_module.make_celery(app).conf.beat_schedule
    assert "kwargs" not in schedule["cleanup-old-audit-logs"]
    assert "kwargs" not in schedule["cleanup-expired-sessions"]


def test_a_cron_setting_is_parsed_into_exactly_the_crontab_its_fields_name():
    assert crontab_from_expression("30 5 * * 1") == crontab(minute=30, hour=5, day_of_week=1)
    assert crontab_from_expression("5-55/10 * * * *") == crontab(minute="5-55/10")
    with pytest.raises(ValueError):
        crontab_from_expression("*/0 * * * *")
