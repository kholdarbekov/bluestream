"""
Celery application configuration for the Water Business Platform
This file should be placed in business_app/tasks/celery_app.py
"""

import logging
from celery import Celery
from celery.schedules import crontab
from celery.signals import before_task_publish, setup_logging, task_prerun, worker_process_init
from flask import g, has_request_context
from shared.constants import DISPLAY_TIMEZONE
from shared.settings.validators import crontab_from_expression

logger = logging.getLogger(__name__)


def _daily(raw):
    """A daily "HH:MM" beat setting (`SALES_DIGEST_LOCAL_TIME`, `SCHEDULE_*_TIME`) as a beat crontab.

    Beat runs in `DISPLAY_TIMEZONE` (`celery.conf.timezone` below), so the LOCAL time the
    owner configured is the crontab, unconverted — the same fact the nightly backup entry
    relies on.

    Deliberately strict. `crontab()` itself refuses an out-of-range hour or minute, and a
    malformed string raises from `make_celery(app)` — at app/worker/beat START-UP, not at
    module import, because that is where `beat_schedule` is built — which is where a
    deploy sees it. A silent fallback would be indistinguishable from a working
    configuration while the digest never fired, and it would put a second copy of the
    shipped default beside the one `shared/business_config.py` owns. The cost is real and
    deliberate: a malformed value stops the whole `beat_schedule` being built, backups
    included.
    """
    parts = str(raw).split(":")
    if len(parts) != 2 or not all(part.strip().isdigit() for part in parts):
        raise ValueError(f"a daily beat time must be 'HH:MM', got {raw!r}")
    return crontab(hour=int(parts[0]), minute=int(parts[1]))


def _every(minutes):
    """Every `minutes` minutes past the hour (an `*_EVERY_MINUTES` beat setting; its def keeps it a divisor of 60)."""
    return crontab(minute=f"*/{minutes}")


def _hourly_at(minute):
    """Once an hour at `minute` past it (a `*_MINUTE` beat setting, 0-59)."""
    return crontab(minute=minute)


# A `*_CRON` beat setting ("minute hour day-of-month month day-of-week"); the parse the Settings page validates with.
_cron = crontab_from_expression


def _reorder_reminder_crontab(config):
    """`REORDER_REMINDER_LOCAL_TIME` as a beat crontab, read LENIENTLY (spec §11).

    The opposite choice from `_daily`, on purpose: `ReminderConfig` validates the value
    (09:00–15:59, so the sends and their retries finish before PP-265's 18:00) and logs and replaces
    a bad one with 10:00, because a typo in a reminder knob must not take the whole beat schedule,
    backups included, down with it.
    """
    from business_app.services.reorder_reminders.config import ReminderConfig

    run_time = ReminderConfig.from_mapping(config).local_time
    return crontab(hour=run_time.hour, minute=run_time.minute)


_flask_app = None
# The `beat_settings(app)` values `beat_schedule` was built from (spec 2026-12-13 §4). `DBBackedScheduler` compares
# them with the current ones on every sync and restarts beat when one differs.
_beat_settings = {}


def beat_settings(app):
    """`{KEY: value}` of every `beat_reload` setting (shared/settings), as `get_setting` reads it now.

    The ONE read of those values: `make_celery` builds the schedule from it and `DBBackedScheduler` re-reads it to
    decide whether beat must restart. Read inside the app context, so a Flask-config default is the config class's.
    """
    from shared.settings import REGISTRY, get_setting

    with app.app_context():
        return {key: get_setting(key) for key, definition in REGISTRY.items() if definition.beat_reload}


# Per-task rate limits: they keep the SMS, email and Telegram providers from being flooded. Each family's pace is a
# Settings-page value (shared/settings/defs/security.py, section `background_task_rates`); the worker reads them once,
# at start (`apply="restart"`), through `task_rate_annotations`.
TASK_RATE_SETTINGS = {
    # Bulk/promotional notifications — strictest limits
    "business_app.tasks.notification_tasks.send_bulk_notification_task": "BULK_NOTIFICATION_TASK_RATE",
    # Individual verification sends
    "business_app.tasks.notification_tasks.send_verification_sms_task": "VERIFICATION_MESSAGE_TASK_RATE",
    "business_app.tasks.notification_tasks.send_verification_email_task": "VERIFICATION_MESSAGE_TASK_RATE",
    "business_app.tasks.notification_tasks.send_registration_otp_task": "VERIFICATION_MESSAGE_TASK_RATE",
    "business_app.tasks.notification_tasks.send_password_reset_email_task": "PASSWORD_RESET_EMAIL_TASK_RATE",
    # Transactional notifications — higher throughput
    "business_app.tasks.notification_tasks.send_delivery_update_task": "TRANSACTIONAL_NOTIFICATION_TASK_RATE",
    "business_app.tasks.notification_tasks.send_delivery_rescheduled_notification_task": (
        "TRANSACTIONAL_NOTIFICATION_TASK_RATE"
    ),
    "business_app.tasks.notification_tasks.send_order_edited_notification_task": "TRANSACTIONAL_NOTIFICATION_TASK_RATE",
    "business_app.tasks.notification_tasks.send_payment_confirmation_task": "TRANSACTIONAL_NOTIFICATION_TASK_RATE",
    # Telegram sends: reorder reminders, price-change announcements, unfinished sign-up/address/checkout reminders.
    "reminders.send_reminder": "TELEGRAM_BROADCAST_TASK_RATE",
    "price_change.send_notice": "TELEGRAM_BROADCAST_TASK_RATE",
    "onboarding.send_touch": "TELEGRAM_BROADCAST_TASK_RATE",
}


def task_rate_annotations(app):
    """`task_annotations` for `TASK_RATE_SETTINGS`: each task's `rate_limit` as `get_setting` reads it now, inside the
    app context so the store serves the admin's saved value."""
    from shared.settings import get_setting

    with app.app_context():
        return {task: {"rate_limit": get_setting(key)} for task, key in TASK_RATE_SETTINGS.items()}


def make_celery(app=None):
    """Create and configure Celery app"""
    global _flask_app, _beat_settings
    if app is None:
        from .. import create_app

        app = create_app()
    _flask_app = app
    beat_values = _beat_settings = beat_settings(app)

    celery = Celery(
        app.import_name,
        backend=app.config["CELERY"]["result_backend"],
        broker=app.config["CELERY"]["broker_url"],
        include=[
            "business_app.tasks.payment_tasks",
            "business_app.tasks.notification_tasks",
            "business_app.tasks.delivery_tasks",
            "business_app.tasks.delivery_monitoring_tasks",
            "business_app.tasks.delivery_eta_tasks",
            "business_app.tasks.analytics_tasks",
            "business_app.tasks.subscription_tasks",
            "business_app.tasks.order_tasks",
            "business_app.tasks.audit_tasks",
            "business_app.tasks.session_tasks",
            "business_app.tasks.loyalty_tasks",
            "business_app.tasks.tryout_tasks",
            "business_app.tasks.backup_tasks",
            "business_app.tasks.marking_code_tasks",
            "business_app.tasks.staff_tasks",
            "business_app.tasks.inventory_tasks",
            "business_app.tasks.customer_link_tasks",
            "business_app.tasks.sales_agent_tasks",
            "business_app.tasks.heartbeat_tasks",
            "business_app.tasks.reorder_reminder_tasks",
            "business_app.tasks.onboarding_reminder_tasks",
            "business_app.tasks.seo_tasks",
            "business_app.tasks.price_change_tasks",
            "business_app.tasks.van_stock_tasks",
        ],
    )

    # Update configuration from Flask config
    celery.conf.update(app.config["CELERY"])
    celery.conf.task_annotations = task_rate_annotations(app)

    # Settings > Payments (1-1440). From 60 up beat fires hourly and the per-session check
    # (`DriverReconciliationService.get_sessions_due_for_reminder`) keeps the longer spacing.
    reminder_interval = beat_values["COD_REMINDER_INTERVAL_MINUTES"]
    if reminder_interval >= 60:
        reminder_schedule = crontab(minute=0)
    else:
        reminder_schedule = _every(reminder_interval)

    # Configure periodic tasks
    celery.conf.beat_schedule = {
        # Every schedule below that names a `beat_values` key is a Settings-page value (shared/settings/defs/system.py,
        # default = the schedule shipped before): beat builds the entry from it here, at start, and restarts itself when
        # it changes (DBBackedScheduler). Times are LOCAL: celery.conf.timezone is DISPLAY_TIMEZONE.
        # Daily list of driver expense claims waiting over 24 h (spec 2026-11-17 §6.7)
        "driver-expense-waiting-digest": {
            "task": "staff.driver_expense_digest",
            "schedule": _daily(beat_values["SCHEDULE_DRIVER_EXPENSE_DIGEST_TIME"]),
        },
        # Create every subscription order due by the lead (spec 2026-10-23 §4.3), daily
        "process-subscription-billing": {
            "task": "business_app.tasks.subscription_tasks.process_daily_subscription_billing",
            "schedule": _daily(beat_values["SCHEDULE_SUBSCRIPTION_BILLING_TIME"]),
        },
        # Expire loyalty points daily
        "expire-loyalty-points": {
            "task": "business_app.tasks.loyalty_tasks.expire_loyalty_points",
            "schedule": _daily(beat_values["SCHEDULE_LOYALTY_POINTS_EXPIRY_TIME"]),
        },
        # Send points expiring soon reminders daily, inside the 09:00-18:00 send window (the setting refuses others)
        "points-expiring-reminders": {
            "task": "business_app.tasks.loyalty_tasks.send_points_expiring_soon_reminders",
            "schedule": _daily(beat_values["SCHEDULE_POINTS_EXPIRING_REMINDER_TIME"]),
        },
        # Update loyalty tiers monthly (default: the 1st at 01:00)
        "update-loyalty-tiers": {
            "task": "business_app.tasks.loyalty_tasks.update_loyalty_tiers",
            "schedule": _cron(beat_values["SCHEDULE_LOYALTY_TIERS_CRON"]),
        },
        # Grant birthday bonuses daily
        "grant-birthday-bonuses": {
            "task": "business_app.tasks.loyalty_tasks.grant_birthday_bonuses",
            "schedule": _daily(beat_values["SCHEDULE_BIRTHDAY_BONUS_TIME"]),
        },
        # Process pending referral rewards daily (grants once the referee's
        # first order is delivered).
        "process-pending-referral-rewards": {
            "task": "business_app.tasks.loyalty_tasks.process_pending_referral_rewards",
            "schedule": _daily(beat_values["SCHEDULE_REFERRAL_REWARDS_TIME"]),
        },
        # Share surprise rewards just after business midnight, over the day that
        # just ended (celery timezone is DISPLAY_TIMEZONE, so the time is local).
        "process-daily-surprise-rewards": {
            "task": "business_app.tasks.loyalty_tasks.process_daily_surprise_rewards",
            "schedule": _daily(beat_values["SCHEDULE_SURPRISE_REWARDS_TIME"]),
        },
        # Alert admins on ETA-overdue in-flight deliveries (>12 hours late)
        # (default: 00:00 and 12:00).
        "monitor-delivery-delays": {
            "task": "business_app.tasks.delivery_tasks.monitor_delivery_delays",
            "schedule": _cron(beat_values["SCHEDULE_DELIVERY_DELAY_MONITOR_CRON"]),
            "options": {"time_limit": 600},
        },
        # Surface "stranded" deliveries (pool status while still assigned to a
        # driver) via metric + warning log (default every 15 minutes).
        "monitor-stranded-deliveries": {
            "task": "business_app.tasks.delivery_monitoring_tasks.monitor_stranded_deliveries",
            "schedule": _every(beat_values["SCHEDULE_STRANDED_DELIVERY_MONITOR_EVERY_MINUTES"]),
        },
        # Re-offer long-unassigned pool deliveries for auto-assignment (default every 10
        # minutes at :05) — the "periodic re-enqueue" auto_assign_delivery_task promises
        # after it exhausts its own retries. Offset from monitor-stranded.
        "reenqueue-stale-pool-deliveries": {
            "task": "business_app.tasks.delivery_monitoring_tasks.reenqueue_stale_pool_deliveries",
            "schedule": _cron(beat_values["SCHEDULE_STALE_POOL_REENQUEUE_CRON"]),
        },
        # Recompute the capacity-aware ETA plan and record its hidden promises (honest-ETA Phase 2), by default every
        # ten minutes at :03, :13 ... :53, offset from the ten-minute jobs at :x0 and :x5. The backstop of the
        # commit-driven requests, and the only trigger where Celery runs tasks eagerly (dev), since those requests
        # publish nothing.
        # Its time limit is the task's own, set on its decorator: the run lock's seconds (Ruling P6).
        "recompute-eta-plan": {
            "task": "business_app.tasks.delivery_eta_tasks.recompute_eta_plan",
            "schedule": _cron(beat_values["SCHEDULE_ETA_PLAN_RECOMPUTE_CRON"]),
        },
        # The weekly fit of the capacity-aware ETA plan's stop curve, depot line and window buckets (honest-ETA Phase 2,
        # R13): by default Monday 05:30 local (celery.conf.timezone is DISPLAY_TIMEZONE), half an hour after the plan
        # day that ends at 05:00 on Monday has closed, over the 28 plan days before it. Insert-only, so a second run
        # does nothing.
        "fit-eta-model": {
            "task": "business_app.tasks.delivery_eta_tasks.fit_eta_model",
            "schedule": _cron(beat_values["SCHEDULE_ETA_MODEL_FIT_CRON"]),
            "options": {"time_limit": 600},
        },
        # Reconcile PENDING payments against the gateway (default every 15 minutes, PAY-007).
        # Polls payments older than PAYMENT_RECONCILE_AFTER_MINUTES (default 10 min)
        # and completes the ones the gateway reports paid. It never cancels.
        "reconcile-pending-payments": {
            "task": "business_app.tasks.payment_tasks.reconcile_pending_payments",
            "schedule": _every(beat_values["SCHEDULE_PENDING_PAYMENT_RECONCILE_EVERY_MINUTES"]),
        },
        # Repair lost post-payment side effects (fiscalization, customer
        # confirmation) on COMPLETED electronic payments (spec 2026-07-08).
        # Offset from reconcile-pending-payments to spread beat load (default every 15 minutes at :07).
        "reconcile-completed-payment-side-effects": {
            "task": "business_app.tasks.payment_tasks.reconcile_completed_payment_side_effects",
            "schedule": _cron(beat_values["SCHEDULE_PAYMENT_SIDE_EFFECTS_CRON"]),
        },
        # Mark active COD reconciliation sessions past the warning window every hour (default at :15).
        "mark-overdue-cod-reconciliation-sessions": {
            "task": "business_app.tasks.payment_tasks.mark_overdue_cod_reconciliation_sessions",
            "schedule": _hourly_at(beat_values["SCHEDULE_OVERDUE_COD_SESSIONS_MINUTE"]),
        },
        # Send COD reconciliation reminders based on configured cadence.
        "send-cod-reconciliation-reminders": {
            "task": "business_app.tasks.payment_tasks.send_cod_reconciliation_reminders",
            "schedule": reminder_schedule,
        },
        # Generate daily analytics report
        "daily-analytics-report": {
            "task": "business_app.tasks.analytics_tasks.generate_daily_analytics_report",
            "schedule": _daily(beat_values["SCHEDULE_DAILY_ANALYTICS_REPORT_TIME"]),
        },
        # Day-over-day order/revenue/delivery-failure anomaly alerts to admins.
        "monitor-business-kpis": {
            "task": "business_app.tasks.analytics_tasks.monitor_business_kpis",
            "schedule": _daily(beat_values["SCHEDULE_BUSINESS_KPI_MONITOR_TIME"]),
            "options": {"time_limit": 3600},
        },
        # Clean up old notifications weekly
        "cleanup-old-notifications": {
            "task": "business_app.tasks.notification_tasks.cleanup_old_notifications",
            "schedule": _cron(beat_values["SCHEDULE_NOTIFICATION_CLEANUP_CRON"]),  # default Monday 02:00
        },
        # Auto-confirm orders pending past ORDER_AUTO_CONFIRM_AFTER_MINUTES; this setting is only how often it looks
        "auto-confirm-orders": {
            "task": "business_app.tasks.order_tasks.auto_confirm_pending_orders",
            "schedule": _every(beat_values["SCHEDULE_AUTO_CONFIRM_ORDERS_EVERY_MINUTES"]),
        },
        # Expire confirmation requests the store never answered and confirm those
        # orders — the driver's delivery is then the acceptance (spec D5). By default the same
        # cadence as auto-confirm-orders, which deliberately leaves these alone.
        "expire-agent-order-confirmations": {
            "task": "sales.expire_agent_order_confirmations",
            "schedule": _every(beat_values["SCHEDULE_AGENT_CONFIRMATION_EXPIRY_EVERY_MINUTES"]),
        },
        # Close sales visits left open past SALES_VISIT_AUTO_ABANDON_HOURS so the
        # agent's next tap can start a fresh one.
        "abandon-stale-sales-visits": {
            "task": "sales.abandon_stale_visits",
            "schedule": _hourly_at(beat_values["SCHEDULE_STALE_SALES_VISITS_MINUTE"]),
        },
        # The nightly sales chain (defaults 01:00 / 01:10 / 01:20 / 01:40 Tashkent; the Settings page refuses a time
        # that is not after the previous link's). celery.conf.timezone is DISPLAY_TIMEZONE, so these hours are
        # LOCAL, exactly like backup-database below. Republishes next_visit_due_at for
        # every non-lost outlet so the agent's due list is current before the morning.
        "recompute-sales-outlets": {
            "task": "sales.recompute_all_outlets",
            "schedule": _daily(beat_values["SCHEDULE_SALES_OUTLET_RECOMPUTE_TIME"]),
        },
        # After the recompute (default 01:10). A stage move republishes the
        # due date itself, so running it second leaves both columns agreeing.
        "update-sales-outlet-stages": {
            "task": "sales.update_outlet_stages",
            "schedule": _daily(beat_values["SCHEDULE_SALES_OUTLET_STAGES_TIME"]),
        },
        # After the stage sweep (default 01:20). Stores each active
        # agent's due/overdue count for the local day as plan-vs-fact's denominator:
        # next_visit_due_at has no history, so a day not snapshotted is a day whose
        # plan can never be reconstructed.
        "snapshot-sales-agent-day-plans": {
            "task": "sales.snapshot_agent_day_plans",
            "schedule": _daily(beat_values["SCHEDULE_SALES_DAY_PLAN_SNAPSHOT_TIME"]),
        },
        # After the day-plan snapshot and so after the stage sweep (which writes the
        # first-activation rows the new-outlet bonus reads); default 01:40.
        # Opens the month if needed and reconciles every agent's commission lines. By default clear of
        # the 01:00 / 01:10 / 01:20 sales jobs and of 02:00 / 02:30. The task carries no
        # limit of its own, so it gets one here.
        "sync-sales-pay-ledger": {
            "task": "sales.sync_pay_ledger",
            "schedule": _daily(beat_values["SCHEDULE_SALES_PAY_LEDGER_SYNC_TIME"]),
            "options": {"time_limit": 900},
        },
        # The agent's day in one message, at the local time the owner configured
        # (SALES_DIGEST_LOCAL_TIME on the Settings page, a `beat_reload` setting: beat restarts
        # itself when it changes). Skipped for any agent with nothing to
        # report — this is the only sales push that arrives with a sound.
        "send-agent-morning-digest": {
            "task": "sales.send_agent_morning_digest",
            "schedule": _daily(beat_values["SALES_DIGEST_LOCAL_TIME"]),
        },
        # Default 08:00 Tashkent — LOCAL, like every sales entry above (celery.conf.timezone is
        # DISPLAY_TIMEZONE). Half an hour ahead of the agents' digest and the morning after
        # the day it reports on: ONE in-app line per admin/manager counting the PREVIOUS
        # local day's DATED exceptions, and nothing at all when there were none.
        "notify-sales-exception-summary": {
            "task": "sales.notify_managers_exception_summary",
            "schedule": _daily(beat_values["SCHEDULE_SALES_EXCEPTION_SUMMARY_TIME"]),
        },
        # Lapsed-customer reorder reminders (spec 2026-10-09 §12), once a day at the owner's LOCAL
        # time (REORDER_REMINDER_LOCAL_TIME, a Settings-page value, default 10:00; celery.conf.timezone is
        # DISPLAY_TIMEZONE). Beat restarts itself when the admin changes it (DBBackedScheduler).
        # WHY: the run sends at most two reminders per lapse and only inside 09:00–18:00, so it must
        # start early enough for the send tasks and their retries to finish before 18:00. It runs in
        # every mode: `off` still closes worklist rows whose customers reordered. The time is read
        # leniently, unlike the agents' digest: a typo falls back to 10:00 instead of aborting
        # every beat entry.
        "reorder-reminders-daily": {
            "task": "reminders.run_daily",
            "schedule": _reorder_reminder_crontab(
                {"REORDER_REMINDER_LOCAL_TIME": beat_values["REORDER_REMINDER_LOCAL_TIME"]}
            ),
            "options": {"time_limit": 1800},
        },
        # Unfinished sign-up/address/checkout reminders (spec 2026-12-10 §10): every hour, by default at :35, LOCAL
        # (celery.conf.timezone is DISPLAY_TIMEZONE). The run may open rows at any hour but sends only inside
        # 09:00-18:00, so the runs from 09:35 to 17:35 carry the sends; a Redis lock keeps two runs apart.
        "nudges-hourly": {
            "task": "onboarding.run_hourly",
            "schedule": _hourly_at(beat_values["SCHEDULE_NUDGES_MINUTE"]),
            "options": {"time_limit": 1800},
        },
        # D21: "What stopped you?" reasons older than NUDGE_REASON_RETENTION_DAYS (default 365) are deleted, once a day
        # (default 03:40 local), far from the hourly sweep. One bulk DELETE; the other nudge events are kept.
        "nudge-reasons-purge-daily": {
            "task": "onboarding.purge_reasons",
            "schedule": _daily(beat_values["SCHEDULE_NUDGE_REASONS_PURGE_TIME"]),
            "options": {"time_limit": 600},
        },
        # Cancel unpaid online orders past their payment deadline: 24h from when they became
        # payable on Click, while pending, confirmed or preparing (spec 2026-10-27 §4.4); never
        # a cash order, one holding money or one the driver has. Hourly (default :15), offset from the :00
        # tasks. See the design spec §5.2 — this task had never run.
        "cancel-abandoned-orders": {
            "task": "business_app.tasks.order_tasks.cancel_abandoned_orders",
            "schedule": _hourly_at(beat_values["SCHEDULE_ABANDONED_ORDERS_MINUTE"]),
            "options": {"time_limit": 600},
        },
        # Scan for unusual order patterns (>3 orders/user/hour, oversized
        # orders, zero-item orders) hourly (default :05) and alert admins on high-severity hits.
        "monitor-order-anomalies": {
            "task": "business_app.tasks.order_tasks.monitor_order_anomalies",
            "schedule": _hourly_at(beat_values["SCHEDULE_ORDER_ANOMALY_MONITOR_MINUTE"]),
            "options": {"time_limit": 600},
        },
        # Release future-dated orders to the driver pool once their delivery
        # day's working hours open. Cheap query; the cadence only bounds how
        # long an order waits past the release moment.
        "release-scheduled-orders": {
            "task": "business_app.tasks.order_tasks.release_due_scheduled_orders",
            # A Settings-page value: beat reads it here, at start, and restarts itself when it changes.
            "schedule": _every(beat_values["SCHEDULED_RELEASE_SWEEP_MINUTES"]),
            "options": {"time_limit": 300},
        },
        # The price-change tick (spec §5.5): applies every announced change whose change instant has passed. Every N
        # minutes (default 5, at most 10: PriceChangeSwitchLate fires past 600 s), so a change lands within N minutes
        # of 00:00 Tashkent. No run lock: the switch locks and re-checks.
        "price-change-tick": {
            "task": "price_change.tick",
            "schedule": _every(beat_values["SCHEDULE_PRICE_CHANGE_TICK_EVERY_MINUTES"]),
            "options": {"expires": 300, "time_limit": 600},
        },
        # Liveness canary: proves beat → broker → a free worker slot end to end.
        # CeleryHeartbeatStale and the worker healthcheck read what it writes (both want it under 900 s old, so the
        # setting is at most 10 minutes; default 5).
        "celery-heartbeat": {
            "task": "ops.celery_heartbeat",
            "schedule": _every(beat_values["SCHEDULE_CELERY_HEARTBEAT_EVERY_MINUTES"]),
            "options": {"expires": 300},
        },
        # Optimize delivery routes daily
        "optimize-delivery-routes": {
            "task": "business_app.tasks.delivery_tasks.optimize_daily_delivery_routes",
            "schedule": _daily(beat_values["SCHEDULE_ROUTE_OPTIMIZATION_TIME"]),  # default 07:00
        },
        # Delete PaymentTransaction rows older than 1 year (growth-prevention).
        # Weekly is enough since these are pure audit-trail rows, not live state.
        "cleanup-old-payment-records": {
            "task": "business_app.tasks.payment_tasks.cleanup_old_payment_records",
            "schedule": _cron(beat_values["SCHEDULE_PAYMENT_RECORDS_CLEANUP_CRON"]),  # default Sunday 03:20
            "options": {"time_limit": 300},
        },
        # Generate weekly business reports
        "weekly-business-report": {
            "task": "business_app.tasks.analytics_tasks.generate_weekly_business_report",
            "schedule": _cron(beat_values["SCHEDULE_WEEKLY_BUSINESS_REPORT_CRON"]),  # default Monday 08:00
        },
        # Weekly sales-agent KPI report emailed to admins/managers: one row per agent of the
        # PREVIOUS local Mon-Sun week (active, or worked in it). The default 08:10 keeps it behind
        # weekly-business-report (08:00) so one slow run cannot delay the other.
        "weekly-agent-performance-report": {
            "task": "business_app.tasks.analytics_tasks.generate_weekly_agent_performance_report",
            "schedule": _cron(beat_values["SCHEDULE_WEEKLY_AGENT_REPORT_CRON"]),  # default Monday 08:10
            "options": {"time_limit": 3600},
        },
        # Weekly demand forecast (sklearn linear-regression over historical
        # order counts) emailed to admins/ops for inventory planning.
        "generate-demand-forecast": {
            "task": "business_app.tasks.analytics_tasks.generate_demand_forecast",
            "schedule": _cron(beat_values["SCHEDULE_DEMAND_FORECAST_CRON"]),  # default Monday 08:30
            "options": {"time_limit": 3600},
        },
        # The weekly churn_alert report and the monthly customer-segments job were retired by the
        # reorder-reminders spec (D9): lapsed customers now reach staff through the Lapsed
        # customers worklist and its morning digest (`reminders.run_daily`).
        # Clean up old audit logs weekly (default Sunday 03:00). No kwargs: the task reads AUDIT_LOG_RETENTION_DAYS,
        # AUDIT_LOG_BATCH_SIZE and AUDIT_LOG_PRESERVE_CRITICAL (Settings page) from the app config when it runs.
        "cleanup-old-audit-logs": {
            "task": "business_app.tasks.audit_tasks.cleanup_old_audit_logs_task",
            "schedule": _cron(beat_values["SCHEDULE_AUDIT_LOG_CLEANUP_CRON"]),
        },
        # Read-only audit-log storage/growth statistics, right after the
        # weekly cleanup so the numbers reflect the just-trimmed table.
        # The task itself carries no time_limit, so set one here.
        "audit-log-statistics": {
            "task": "business_app.tasks.audit_tasks.get_audit_log_statistics_task",
            "schedule": _cron(beat_values["SCHEDULE_AUDIT_LOG_STATS_CRON"]),  # default Sunday 03:30
            "options": {"time_limit": 300},
        },
        # Clean up expired sessions daily (default 04:00); the batch size is the task's own default.
        "cleanup-expired-sessions": {
            "task": "business_app.tasks.session_tasks.cleanup_expired_sessions_task",
            "schedule": _daily(beat_values["SCHEDULE_EXPIRED_SESSIONS_CLEANUP_TIME"]),
        },
        # Mark users inactive after a year of no login + deactivate their
        # sessions (growth-prevention). Weekly is enough since inactivity is
        # judged against a 1-year threshold.
        "cleanup-inactive-users": {
            "task": "business_app.tasks.session_tasks.cleanup_inactive_users_task",
            "schedule": _cron(beat_values["SCHEDULE_INACTIVE_USERS_CLEANUP_CRON"]),  # default Sunday 03:45
            "options": {"time_limit": 600},
        },
        # Remove orphaned sessions/tokens (sessions for deleted users, expired
        # password-reset/verification tokens) daily just before the expired-
        # sessions sweep.
        "cleanup-orphaned-data": {
            "task": "business_app.tasks.session_tasks.cleanup_orphaned_data_task",
            "schedule": _daily(beat_values["SCHEDULE_ORPHANED_DATA_CLEANUP_TIME"]),  # default 03:10
            "options": {"time_limit": 600},
        },
        # Read-only threshold check over session/user cleanup backlog, run
        # shortly after the expired-sessions cleanup so it reports a fresh
        # picture of what that sweep left behind.
        "session-cleanup-health-check": {
            "task": "business_app.tasks.session_tasks.session_cleanup_health_check",
            "schedule": _daily(beat_values["SCHEDULE_SESSION_HEALTH_CHECK_TIME"]),  # default 04:15
            "options": {"time_limit": 120},
        },
        # Scan due-soon and overdue try-out bottle returns daily.
        "process-tryout-reminders": {
            "task": "tryouts.process_due_reminders",
            "schedule": _daily(beat_values["SCHEDULE_TRYOUT_REMINDERS_TIME"]),
        },
        # Safety-net sweep for expired inventory reservations. Redis TTL
        # already expires each reservation key on its own (~30 min default),
        # so this is a daily backstop for any keys that slipped through
        # without a TTL, not the primary expiry mechanism.
        "cleanup-expired-inventory-reservations": {
            "task": "business_app.tasks.inventory_tasks.cleanup_expired_inventory_reservations",
            "schedule": _daily(beat_values["SCHEDULE_INVENTORY_RESERVATION_CLEANUP_TIME"]),  # default 01:10
            "options": {"time_limit": 600},
        },
        # Daily low-stock/out-of-stock/inventory-value report emailed to admins.
        "generate-inventory-report": {
            "task": "business_app.tasks.inventory_tasks.generate_inventory_report_task",
            "schedule": _daily(beat_values["SCHEDULE_INVENTORY_REPORT_TIME"]),  # default 06:00
            "options": {"time_limit": 600},
        },
        # Daily below-min-stock scan emailing reorder SUGGESTIONS to admins
        # (does NOT place any order automatically). Runs just after the
        # inventory report so both reflect the same morning snapshot.
        "auto-reorder-products": {
            "task": "business_app.tasks.inventory_tasks.auto_reorder_products_task",
            "schedule": _daily(beat_values["SCHEDULE_AUTO_REORDER_TIME"]),  # default 06:30
            "options": {"time_limit": 600},
        },
        # INF-008: nightly Postgres backup. celery.conf.timezone is
        # DISPLAY_TIMEZONE (Asia/Tashkent), so the default runs at 02:30 Tashkent =
        # 21:30 UTC — off-peak. pg_dump → gzip → optional rclone offsite copy.
        # Retention: BACKUP_LOCAL_RETENTION_DAYS / BACKUP_OFFSITE_RETENTION_DAYS_DB (Settings page).
        "backup-database": {
            "task": "backup.database",
            "schedule": _daily(beat_values["SCHEDULE_DATABASE_BACKUP_TIME"]),
        },
        # INF-008: weekly uploads backup, by default Sunday 03:00 Tashkent = Sat 22:00 UTC.
        # Larger payload than DB so weekly cadence keeps storage reasonable;
        # uploads are typically immutable (avatars, fiscalization receipts)
        # so daily diffs would be wasteful.
        "backup-uploads": {
            "task": "backup.uploads",
            "schedule": _cron(beat_values["SCHEDULE_UPLOADS_BACKUP_CRON"]),
        },
        # Pre-register marking codes with the Tax Committee (Asl Belgisi)
        # daily at 00:00 Tashkent (celery.conf.timezone is DISPLAY_TIMEZONE); DBBackedScheduler
        # replaces this default with the Marking codes page's schedule. Sizes the per-product pool
        # from the previous 7 days of card+click sales, then fans out a
        # replenish task per fiscalisable product. Card payments during the
        # day allocate from this pool and skip the synchronous TC call.
        "pre-register-marking-codes": {
            "task": "business_app.tasks.marking_code_tasks.pre_register_marking_codes_daily",
            "schedule": crontab(hour=0, minute=0),
        },
        # Nightly invariant sweep over the canonical-customer link layer.
        # Checks negative and orphaned PLACE balances, stranded address-keyed
        # balances, invalid balance scopes, orphaned canonical_customer_id
        # pointers and the money-event invariants — see the module docstring of
        # business_app/tasks/customer_link_tasks.py for the current list.
        # (Cross-customer place groups are SANCTIONED and the per-group union
        # check is gone; do not reinstate either.) Read-only; logs violations
        # via logger.error.
        "reconcile-customer-link-invariants": {
            "task": "business_app.tasks.customer_link_tasks.reconcile_customer_link_invariants_task",
            "schedule": _daily(beat_values["SCHEDULE_CUSTOMER_LINK_INVARIANTS_TIME"]),
        },
        # Van stock (spec 2026-11-18 §6.17): a van-to-van transfer still unanswered STOCK_TRANSFER_ALERT_HOURS after
        # it was sent alerts Slack once and reminds both drivers. Each run claims what it alerts, so overlapping
        # runs never alert a transfer twice.
        "van-stock-transfer-alerts": {
            "task": "van_stock.transfer_alerts",
            "schedule": _every(beat_values["SCHEDULE_VAN_STOCK_TRANSFER_ALERTS_EVERY_MINUTES"]),
        },
        # Van stock (spec §6.21): the previous Tashkent day's digest to Slack (default 09:00), when there is something
        # to list.
        "van-stock-daily-digest": {
            "task": "van_stock.daily_digest",
            "schedule": _daily(beat_values["SCHEDULE_VAN_STOCK_DIGEST_TIME"]),
        },
        # Van stock (spec §6.21): the nightly ledger check (default 03:30). Read-only: it posts the drifting products,
        # fixes nothing.
        "van-stock-integrity-check": {
            "task": "van_stock.integrity_check",
            "schedule": _daily(beat_values["SCHEDULE_VAN_STOCK_INTEGRITY_TIME"]),
        },
    }

    # Set timezone
    celery.conf.timezone = DISPLAY_TIMEZONE

    class ContextTask(celery.Task):
        """Make celery tasks work with Flask app context"""

        def __call__(self, *args, **kwargs):
            with app.app_context():
                return self.run(*args, **kwargs)

    celery.Task = ContextTask
    return celery


# Create default celery app
celery = make_celery()


# =========================================================================
# Distributed tracing: propagate X-Request-ID from Flask → Celery tasks
# =========================================================================


@before_task_publish.connect
def propagate_request_id(headers=None, **kwargs):
    """Inject request_id into Celery task headers when publishing from Flask context."""
    if headers is not None and has_request_context():
        request_id = getattr(g, "request_id", None)
        if request_id:
            headers["request_id"] = request_id


@task_prerun.connect
def set_task_request_id(task=None, **kwargs):
    """Extract request_id from task headers and make it available in task context."""
    request_id = getattr(task.request, "request_id", None)
    if not request_id:
        # Check custom headers
        headers = getattr(task.request, "headers", None) or {}
        request_id = headers.get("request_id")
    if request_id:
        # Store on task request for easy access in task code
        task.request.request_id = request_id
        logger.debug(f"Task {task.name} running with request_id={request_id}")


@setup_logging.connect
def keep_app_logging_config(**kwargs):
    # Connecting any receiver here makes celery skip worker_hijack_root_logger,
    # which would otherwise wipe the handlers our setup_enhanced_logging
    # installed on the `celery` logger and silence beat's scheduler logs.
    pass


@worker_process_init.connect
def reset_db_connections_on_fork(**kwargs):
    # make_celery() calls create_app() in the parent, which opens psycopg2
    # sockets. Prefork children inherit those sockets; concurrent queries on
    # a shared socket corrupt libpq's state — surfacing as "PGRES_TUPLES_OK
    # and no message", "Could not locate column in row", and NotImplementedError.
    # Disposing here forces each child to open its own pool.
    from business_app import db

    if _flask_app is None:
        return
    with _flask_app.app_context():
        db.engine.dispose()


# Task routing configuration
celery.conf.task_routes = {
    "business_app.tasks.payment_tasks.*": {"queue": "payment"},
    "business_app.tasks.notification_tasks.*": {"queue": "notifications"},
    "business_app.tasks.delivery_tasks.*": {"queue": "delivery"},
    "business_app.tasks.delivery_monitoring_tasks.*": {"queue": "delivery"},
    "business_app.tasks.delivery_eta_tasks.*": {"queue": "delivery"},
    "business_app.tasks.analytics_tasks.*": {"queue": "analytics"},
    "business_app.tasks.subscription_tasks.*": {"queue": "subscriptions"},
    "business_app.tasks.order_tasks.*": {"queue": "orders"},
    "business_app.tasks.audit_tasks.*": {"queue": "maintenance"},
    "business_app.tasks.session_tasks.*": {"queue": "maintenance"},
    "business_app.tasks.loyalty_tasks.*": {"queue": "loyalty"},
    "business_app.tasks.tryout_tasks.*": {"queue": "maintenance"},
    "business_app.tasks.backup_tasks.*": {"queue": "maintenance"},
    "business_app.tasks.marking_code_tasks.*": {"queue": "payment"},
}


# Task priority configuration
celery.conf.task_default_priority = 5
celery.conf.worker_prefetch_multiplier = 1
celery.conf.task_acks_late = True
# No task may hold a pool slot forever; tasks that need longer set their own limit.
celery.conf.task_time_limit = 1800
celery.conf.worker_disable_rate_limits = False


# Error handling configuration
celery.conf.task_reject_on_worker_lost = True
celery.conf.task_ignore_result = False
celery.conf.result_expires = 3600  # 1 hour


# Monitoring configuration
celery.conf.worker_send_task_events = True
celery.conf.task_send_sent_event = True


if __name__ == "__main__":
    celery.start()
