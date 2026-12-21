"""Settings group `system` (spec 2026-12-13 §8). See `shared/settings/registry.py` for how to add a def.

Celery beat schedules
---------------------
Every beat entry's schedule is one `beat_reload` def (beat builds `beat_schedule` from them in `make_celery` and
restarts itself when one changes, `DBBackedScheduler`). Celery's timezone is `DISPLAY_TIMEZONE`, so every time here is
Tashkent wall time. Four shapes, one helper each:

* `_daily_time`: "HH:MM", once a day;
* `_every_minutes`: every N minutes past the hour (`crontab(minute="*/N")`);
* `_minute_past_hour`: once an hour at minute M;
* `_cron_schedule`: a 5-field cron string, for weekly/monthly runs and offsets such as "5-55/10".

The defaults are the schedules the code shipped with; options such as `time_limit` stay in celery_app.py.
"""

import os
from typing import List

from shared import business_config
from shared.i18n_rendering import SUPPORTED_LANGUAGES, env_default_language
from shared.settings.types import FLASK_CONFIG, SettingDef
from shared.settings.validators import crontab_expression, crontab_from_expression, customer_send_time

_BEAT = ("celery_beat",)


def _beat_def(key, section, type_, default, label, description, **extra) -> SettingDef:
    return SettingDef(
        key=key,
        group="system",
        section=section,
        type=type_,
        default=lambda: default,
        label=label,
        description=description,
        beat_reload=True,
        services=_BEAT,
        **extra,
    )


def _daily_time(key, section, default, label, description, **extra) -> SettingDef:
    return _beat_def(key, section, "time_hhmm", default, label, description, **extra)


def _divides_the_hour(value, _effective):
    """`crontab(minute="*/N")` restarts at every full hour, so only an N that divides 60 runs evenly every N minutes
    (N=45 would run at :00 and :45, gaps of 45 then 15 minutes)."""
    if 60 % int(value):
        return "Must divide 60 evenly (1, 2, 3, 4, 5, 6, 10, 12, 15, 20 or 30): the runs restart at every full hour"
    return None


def _every_minutes(key, section, default, label, description, max=59, **extra) -> SettingDef:
    return _beat_def(
        key, section, "int", default, label, description, unit="min", min=1, max=max, validate=_divides_the_hour,
        **extra,
    )


def _minute_past_hour(key, section, default, label, description) -> SettingDef:
    return _beat_def(key, section, "int", default, label, description, min=0, max=59)


def _cron_schedule(key, section, default, label, description, validate=crontab_expression, **extra) -> SettingDef:
    return _beat_def(key, section, "str", default, label, description, validate=validate, **extra)


def _at_least_weekly(value, effective):
    """`crontab_expression`, and the schedule runs every week: day of month and month left as "*", so no gap between
    two runs is longer than 7 days (a monthly run would leave a weekly freshness alert firing every month)."""
    error = crontab_expression(value, effective)
    if error:
        return error
    entry = crontab_from_expression(value)
    if len(entry.day_of_month) < 31 or len(entry.month_of_year) < 12:
        return 'Must run at least once a week: leave day of month and month as "*"'
    return None


def _later_than(earlier_key: str):
    """The rule of a nightly run that must start after `earlier_key`'s run, the same night (both "HH:MM")."""

    def rule(value, effective):
        from shared.settings import REGISTRY

        earlier = effective[earlier_key]
        if str(value) <= str(earlier):
            return f"Must be later than {REGISTRY[earlier_key].label} ({earlier})"
        return None

    rule.__name__ = f"later_than_{earlier_key.lower()}"
    return rule


def _number_beyond(other_key: str, *, above: bool):
    """The rule of a number that must stay strictly above (`above=True`) or below `other_key`'s number."""

    def rule(value, effective):
        from shared.settings import REGISTRY

        other = effective[other_key]
        if (value <= other) if above else (value >= other):
            side = "above" if above else "below"
            return f"Must be {side} {REGISTRY[other_key].label} ({other})"
        return None

    rule.__name__ = f"{'above' if above else 'below'}_{other_key.lower()}"
    return rule


def _number_at_most(other_key: str):
    """The rule of a number that may equal `other_key`'s number but never exceed it."""

    def rule(value, effective):
        from shared.settings import REGISTRY

        other = effective[other_key]
        if value > other:
            return f"Must be at most {REGISTRY[other_key].label} ({other})"
        return None

    rule.__name__ = f"at_most_{other_key.lower()}"
    return rule


def _analytics(key, default, label, description, type_="int", services=("celery_worker",), **extra) -> SettingDef:
    """A report, forecast or KPI threshold (section 'analytics'), read each time the report or check runs."""
    return SettingDef(
        key=key,
        group="system",
        section="analytics",
        type=type_,
        default=lambda: default,
        label=label,
        description=description,
        services=services,
        **extra,
    )


def _cache_seconds(key, default, label, description, *, min, max, services) -> SettingDef:
    """A cache lifetime in seconds (section 'caches'), read each time an entry is cached or a response is sent."""
    return SettingDef(
        key=key,
        group="system",
        section="caches",
        type="int",
        default=lambda: default,
        label=label,
        description=description,
        unit="seconds",
        min=min,
        max=max,
        services=services,
    )


def _translation_cache(key, default, label, description) -> SettingDef:
    """The Redis lifetime of one translation category (`TranslationService._get_cache_timeout`); at most 30 days."""
    return _cache_seconds(
        key, default, label, description, min=60, max=2592000, services=("business_app", "celery_worker")
    )


def _response_cache(key, default, label, description) -> SettingDef:
    """An API response cache lifetime (`@cache_response("KEY")`); 0 turns that route's cache off; at most a day."""
    return _cache_seconds(key, default, label, description, min=0, max=86400, services=("business_app",))


def _browser_cache(key, default, label, description) -> SettingDef:
    """A public page's `Cache-Control: max-age` (browsers, crawlers, AI agents); 0 = revalidate every time."""
    return _cache_seconds(key, default, label, description, min=0, max=86400, services=("business_app",))


def _admin_panel(key, default, label, description, type_="int", services=("admin_ui",), **extra) -> SettingDef:
    """A value the admin UI itself reads (section 'admin_panel'): published on `GET /admin/settings/client`, read with
    `useAdminUiSetting` (admin_ui/src/hooks/useAdminUiSettings.js), whose fallback map `CLIENT_SETTING_FALLBACKS`
    (admin_ui/src/utils/constants.js) repeats `default` (tests/unit/test_admin_ui_client_setting_fallbacks.py).
    The admin UI loads them when it opens, so a change applies after the admin panel is reloaded."""
    return SettingDef(
        key=key,
        group="system",
        section="admin_panel",
        type=type_,
        default=lambda: default,
        label=label,
        description=description,
        client=True,
        services=services,
        **extra,
    )


def _admin_poll(key, default, label, description, *, min, max=3600) -> SettingDef:
    """How often an admin UI screen asks the server again, in seconds.

    Every poll counts against the per-address default request limit (RATELIMIT_DEFAULT, 1000/hour in production), the
    menu counters (5 requests a round) on every page. `min` keeps the busiest page within it: the support inbox at its
    minimums (list every 15 s, open conversation every 8 s, counters every 60 s) already makes about 990 requests an
    hour, so a shorter interval would answer the admin panel's own requests with 429."""
    return _admin_panel(key, default, label, description, unit="seconds", min=min, max=max)


def _website(key, default, label, description, **extra) -> SettingDef:
    """A value the customer website's scripts read (section 'website'): rendered into each page's data."""
    return SettingDef(
        key=key,
        group="system",
        section="website",
        type="int",
        default=lambda: default,
        label=label,
        description=description,
        services=("business_app",),
        **extra,
    )


def _outbound_timeout(key, default, label, description, *, max=120) -> SettingDef:
    """How long a call to an outside service may take (section 'outbound_requests'), in seconds."""
    return SettingDef(
        key=key,
        group="system",
        section="outbound_requests",
        type="int",
        default=lambda: default,
        label=label,
        description=description,
        unit="seconds",
        min=1,
        max=max,
        services=("business_app", "celery_worker"),
    )


def _server_page_list(key, default, label, description, *, unit) -> SettingDef:
    """A list size of a server-rendered website page (section 'website'), read when the page is opened
    (business_app/frontend/routes.py). Never sent to the browser: `WEBSITE_SETTING_KEYS` leaves it out."""
    return _website(key, default, label, description, unit=unit, min=1, max=50)


# The server-rendered pages' list sizes: on the page beside the browser-read sizes, so every website list size is in
# one place (owner decision 37), but not part of `website_settings()`.
_SERVER_PAGE_LISTS = (
    _server_page_list(
        "WEB_CATALOGUE_PAGE_SIZE",
        12,
        "Shop: products per page",
        "How many water products the shop page shows per page (accessories follow the last page), and how many it "
        "shows under a search that found nothing.",
        unit="products",
    ),
    _server_page_list(
        "WEB_BLOG_PAGE_SIZE",
        9,
        "Blog: posts per page",
        "How many articles the blog page shows per page.",
        unit="posts",
    ),
    _server_page_list(
        "WEB_ACCOUNT_RECENT_ORDERS",
        5,
        "Account page: newest orders shown",
        "How many of the customer's newest orders the website's account page lists. The order count at the top of "
        "the page is always the full number.",
        unit="orders",
    ),
    _server_page_list(
        "WEB_ACCOUNT_ACTIVE_SUBSCRIPTIONS",
        3,
        "Account page: active subscriptions shown",
        "How many of the customer's active subscriptions the website's account page lists. The subscription count at "
        "the top of the page is always the full number.",
        unit="subscriptions",
    ),
)


# The longest any record or backup is kept: the cleanups compute `now - timedelta(days=N)`, which overflows past year 1.
_RETENTION_MAX_DAYS = 3650

_LOG_SERVICES = ("business_app", "celery_worker", "celery_beat")
_BOT_SERVICES = ("telegram_bot", "staff_bot")
_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


DEFS: List[SettingDef] = [
    # ── Orders ────────────────────────────────────────────────────────────
    SettingDef(
        key="SCHEDULED_RELEASE_SWEEP_MINUTES",
        group="system",
        section="order_schedules",
        type="int",
        default=lambda: business_config.SCHEDULED_RELEASE_SWEEP_MINUTES,
        label="Scheduled-order release check",
        description="How often the scheduler looks for future-dated orders whose delivery day has opened and "
        "releases them to drivers.",
        unit="min",
        min=1,
        max=59,
        validate=_divides_the_hour,
        # Beat builds the release entry from it at start and restarts itself when it changes (DBBackedScheduler).
        beat_reload=True,
        services=_BEAT,
    ),
    _daily_time(
        "SCHEDULE_SUBSCRIPTION_BILLING_TIME",
        "order_schedules",
        "09:00",
        "Subscription orders run time",
        "Tashkent time of the daily run that creates every subscription order whose delivery is due.",
    ),
    _every_minutes(
        "SCHEDULE_AUTO_CONFIRM_ORDERS_EVERY_MINUTES",
        "order_schedules",
        10,
        "Auto-confirm check",
        "How often the scheduler confirms orders left in Pending past the auto-confirm cutoff. Orders a sales "
        "agent placed for a store wait for the store's own confirmation instead.",
    ),
    _minute_past_hour(
        "SCHEDULE_ABANDONED_ORDERS_MINUTE",
        "order_schedules",
        15,
        "Unpaid online order cancel check (minute past the hour)",
        "The minute past each hour at which unpaid online orders past their payment deadline are cancelled. Cash "
        "orders, orders holding money and orders a driver already has are never cancelled.",
    ),
    _minute_past_hour(
        "SCHEDULE_ORDER_ANOMALY_MONITOR_MINUTE",
        "order_schedules",
        5,
        "Unusual order check (minute past the hour)",
        "The minute past each hour at which the last hour's orders are scanned for unusual patterns (many orders "
        "from one customer, oversized or empty orders); admins are alerted on serious ones.",
    ),
    # ── Customer reminders ────────────────────────────────────────────────
    _minute_past_hour(
        "SCHEDULE_NUDGES_MINUTE",
        "reminder_schedules",
        35,
        "Unfinished sign-up and checkout reminders (minute past the hour)",
        "The minute past each hour at which reminders about an unfinished sign-up, address or checkout are "
        "prepared and sent. Messages go out only from 09:00 to 18:00 Tashkent time; the runs outside that window "
        "only prepare them.",
    ),
    # ── Payments ──────────────────────────────────────────────────────────
    _every_minutes(
        "SCHEDULE_PENDING_PAYMENT_RECONCILE_EVERY_MINUTES",
        "payment_schedules",
        15,
        "Pending payment check",
        "How often the scheduler asks the payment gateway about online payments still pending and completes the "
        "ones it reports paid. It never cancels a payment.",
    ),
    _cron_schedule(
        "SCHEDULE_PAYMENT_SIDE_EFFECTS_CRON",
        "payment_schedules",
        "7-59/15 * * * *",
        "Completed payment repair schedule",
        "Cron schedule (Tashkent time) of the run that redoes a lost receipt or customer confirmation of a "
        "completed online payment. The default runs every 15 minutes at :07, :22, :37 and :52, apart from the "
        "pending payment check.",
    ),
    _minute_past_hour(
        "SCHEDULE_OVERDUE_COD_SESSIONS_MINUTE",
        "payment_schedules",
        15,
        "Overdue cash session check (minute past the hour)",
        "The minute past each hour at which drivers' cash-on-delivery sessions past their warning window are "
        "marked overdue and managers are told.",
    ),
    # ── Delivery ──────────────────────────────────────────────────────────
    _cron_schedule(
        "SCHEDULE_DELIVERY_DELAY_MONITOR_CRON",
        "delivery_schedules",
        "0 */12 * * *",
        "Late delivery alert schedule",
        "Cron schedule (Tashkent time) of the check that alerts admins about deliveries in progress far past "
        "their estimate. The default runs at 00:00 and 12:00.",
    ),
    _every_minutes(
        "SCHEDULE_STRANDED_DELIVERY_MONITOR_EVERY_MINUTES",
        "delivery_schedules",
        15,
        "Stranded delivery check",
        "How often the scheduler looks for deliveries back in the pool while still assigned to a driver, and logs "
        "a warning for each.",
    ),
    _cron_schedule(
        "SCHEDULE_STALE_POOL_REENQUEUE_CRON",
        "delivery_schedules",
        "5-55/10 * * * *",
        "Unassigned delivery re-offer schedule",
        "Cron schedule (Tashkent time) of the run that offers deliveries left unassigned in the pool for automatic "
        "assignment again. The default runs every 10 minutes at :05, :15 … :55, apart from the other 10-minute "
        "runs.",
    ),
    _cron_schedule(
        "SCHEDULE_ETA_PLAN_RECOMPUTE_CRON",
        "delivery_schedules",
        "3-53/10 * * * *",
        "Delivery-time plan recompute schedule",
        "Cron schedule (Tashkent time) of the backstop run that recomputes the delivery-time plan between the "
        "recomputes order changes trigger. The default runs every 10 minutes at :03, :13 … :53. In development, "
        "where tasks run inline, it is the only trigger.",
        warning="Each run can call Google Routes, which is billed per request: running it more often raises the "
        "maps bill.",
    ),
    _cron_schedule(
        "SCHEDULE_ETA_MODEL_FIT_CRON",
        "delivery_schedules",
        "30 5 * * 1",
        "Delivery-time model fit schedule",
        "Cron schedule (Tashkent time) of the weekly fit of the delivery-time model over the plan days set in "
        "Delivery > Days the weekly fit reads. It must run after the plan day ends at 05:00 on Monday; the default is "
        "Monday 05:30.",
    ),
    _daily_time(
        "SCHEDULE_ROUTE_OPTIMIZATION_TIME",
        "delivery_schedules",
        "07:00",
        "Morning route optimisation time",
        "Tashkent time of the daily run that re-orders every driver's stops for the day and clears the stored "
        "route of a driver left with no stops.",
    ),
    _daily_time(
        "SCHEDULE_TRYOUT_REMINDERS_TIME",
        "delivery_schedules",
        "09:30",
        "Try-out bottle return check time",
        "Tashkent time of the daily check that counts try-out bottles due back soon or overdue and writes the "
        "count to the logs. It sends nothing to customers.",
    ),
    # ── Loyalty ───────────────────────────────────────────────────────────
    _daily_time(
        "SCHEDULE_LOYALTY_POINTS_EXPIRY_TIME",
        "loyalty_schedules",
        "00:00",
        "Points expiry run time",
        "Tashkent time of the daily run that expires loyalty points past their expiry date.",
    ),
    _daily_time(
        "SCHEDULE_POINTS_EXPIRING_REMINDER_TIME",
        "loyalty_schedules",
        "10:00",
        "Points expiring reminder time",
        "Tashkent time of the daily run that tells customers their points expire soon. It messages customers, so "
        "it must start from 09:00 to 17:59.",
        validate=customer_send_time,
    ),
    _cron_schedule(
        "SCHEDULE_LOYALTY_TIERS_CRON",
        "loyalty_schedules",
        "0 1 1 * *",
        "Loyalty tier update schedule",
        "Cron schedule (Tashkent time) of the run that recalculates customers' loyalty tiers. The default is "
        "01:00 on the 1st of each month.",
    ),
    _daily_time(
        "SCHEDULE_BIRTHDAY_BONUS_TIME",
        "loyalty_schedules",
        "06:00",
        "Birthday bonus run time",
        "Tashkent time of the daily run that grants birthday bonus points.",
    ),
    _daily_time(
        "SCHEDULE_REFERRAL_REWARDS_TIME",
        "loyalty_schedules",
        "02:00",
        "Referral rewards run time",
        "Tashkent time of the daily run that grants referral rewards once the invited customer's first order is "
        "delivered.",
    ),
    _daily_time(
        "SCHEDULE_SURPRISE_REWARDS_TIME",
        "loyalty_schedules",
        "00:20",
        "Surprise rewards run time",
        "Tashkent time of the daily run that shares surprise rewards over the business day that has just ended. "
        "Keep it shortly after midnight.",
    ),
    # ── Sales agents and staff ────────────────────────────────────────────
    _daily_time(
        "SCHEDULE_DRIVER_EXPENSE_DIGEST_TIME",
        "sales_and_staff_schedules",
        "09:30",
        "Driver expense digest time",
        "Tashkent time of the daily Slack list of driver expense claims still waiting for a decision.",
    ),
    _every_minutes(
        "SCHEDULE_AGENT_CONFIRMATION_EXPIRY_EVERY_MINUTES",
        "sales_and_staff_schedules",
        10,
        "Store confirmation expiry check",
        "How often the scheduler closes the confirmation requests a store never answered for orders a sales agent "
        "placed, and confirms those orders.",
    ),
    _minute_past_hour(
        "SCHEDULE_STALE_SALES_VISITS_MINUTE",
        "sales_and_staff_schedules",
        25,
        "Stale sales visit check (minute past the hour)",
        "The minute past each hour at which sales visits left open too long are closed, so the agent's next tap "
        "starts a new visit.",
    ),
    # The nightly sales chain: each run reads what the one before it wrote, so each must start after it.
    _daily_time(
        "SCHEDULE_SALES_OUTLET_RECOMPUTE_TIME",
        "sales_and_staff_schedules",
        "01:00",
        "Outlet due-date recompute time",
        "Tashkent time of the nightly run that recalculates when each outlet is next due for a visit. It starts "
        "the nightly sales runs: the outlet stage update, the day plan snapshot and the sales pay sync follow it, "
        "in that order.",
    ),
    _daily_time(
        "SCHEDULE_SALES_OUTLET_STAGES_TIME",
        "sales_and_staff_schedules",
        "01:10",
        "Outlet stage update time",
        "Tashkent time of the nightly run that moves outlets between stages. It must run after the outlet "
        "due-date recompute, so both leave the same due dates.",
        validate=_later_than("SCHEDULE_SALES_OUTLET_RECOMPUTE_TIME"),
        depends_on=("SCHEDULE_SALES_OUTLET_RECOMPUTE_TIME",),
    ),
    _daily_time(
        "SCHEDULE_SALES_DAY_PLAN_SNAPSHOT_TIME",
        "sales_and_staff_schedules",
        "01:20",
        "Agents' day plan snapshot time",
        "Tashkent time of the nightly run that stores each agent's due and overdue outlet count for the day, the "
        "plan that plan-vs-fact compares with. It must run after the outlet stage update.",
        validate=_later_than("SCHEDULE_SALES_OUTLET_STAGES_TIME"),
        depends_on=("SCHEDULE_SALES_OUTLET_STAGES_TIME",),
    ),
    _daily_time(
        "SCHEDULE_SALES_PAY_LEDGER_SYNC_TIME",
        "sales_and_staff_schedules",
        "01:40",
        "Sales pay sync time",
        "Tashkent time of the nightly run that opens the pay month when needed and reconciles every agent's "
        "commission lines. It must run after the day plan snapshot: it reads the first-activation records the "
        "outlet stage update writes.",
        validate=_later_than("SCHEDULE_SALES_DAY_PLAN_SNAPSHOT_TIME"),
        depends_on=("SCHEDULE_SALES_DAY_PLAN_SNAPSHOT_TIME",),
    ),
    _daily_time(
        "SCHEDULE_SALES_EXCEPTION_SUMMARY_TIME",
        "sales_and_staff_schedules",
        "08:00",
        "Sales exceptions summary time",
        "Tashkent time of the morning in-app message that tells each admin and manager how many sales exceptions "
        "the previous day had. Nothing is sent when there were none.",
    ),
    # ── Reports ───────────────────────────────────────────────────────────
    _daily_time(
        "SCHEDULE_DAILY_ANALYTICS_REPORT_TIME",
        "report_schedules",
        "23:00",
        "Daily analytics report time",
        "Tashkent time of the daily analytics report. It covers the 24 hours before the run.",
    ),
    _daily_time(
        "SCHEDULE_BUSINESS_KPI_MONITOR_TIME",
        "report_schedules",
        "23:30",
        "Business KPI check time",
        "Tashkent time of the daily check that compares today's orders, revenue and delivery failures so far with "
        "yesterday's and alerts admins on a sharp drop. Keep it late in the evening, so today is nearly complete.",
    ),
    _cron_schedule(
        "SCHEDULE_WEEKLY_BUSINESS_REPORT_CRON",
        "report_schedules",
        "0 8 * * 1",
        "Weekly business report schedule",
        "Cron schedule (Tashkent time) of the weekly business report emailed to admins. The default is Monday "
        "08:00.",
    ),
    _cron_schedule(
        "SCHEDULE_WEEKLY_AGENT_REPORT_CRON",
        "report_schedules",
        "10 8 * * 1",
        "Weekly sales agent report schedule",
        "Cron schedule (Tashkent time) of the weekly sales agent report emailed to admins and managers. It always "
        "covers the previous Monday-to-Sunday week. The default is Monday 08:10, apart from the business report.",
    ),
    _cron_schedule(
        "SCHEDULE_DEMAND_FORECAST_CRON",
        "report_schedules",
        "30 8 * * 1",
        "Weekly demand forecast schedule",
        "Cron schedule (Tashkent time) of the weekly order demand forecast emailed to admins for stock planning. "
        "The default is Monday 08:30.",
    ),
    # ── Stock ─────────────────────────────────────────────────────────────
    _daily_time(
        "SCHEDULE_INVENTORY_REPORT_TIME",
        "inventory_schedules",
        "06:00",
        "Daily stock report time",
        "Tashkent time of the daily report of low, out-of-stock and total stock value emailed to admins.",
    ),
    _daily_time(
        "SCHEDULE_AUTO_REORDER_TIME",
        "inventory_schedules",
        "06:30",
        "Reorder suggestions time",
        "Tashkent time of the daily email that suggests reorders for products below their minimum stock. It "
        "places no order. Keep it just after the daily stock report, so both describe the same morning stock.",
        validate=_later_than("SCHEDULE_INVENTORY_REPORT_TIME"),
        depends_on=("SCHEDULE_INVENTORY_REPORT_TIME",),
    ),
    _every_minutes(
        "SCHEDULE_VAN_STOCK_TRANSFER_ALERTS_EVERY_MINUTES",
        "inventory_schedules",
        15,
        "Unanswered van transfer check",
        "How often the scheduler looks for van-to-van transfers left unanswered too long, alerts Slack once and "
        "reminds both drivers.",
    ),
    _daily_time(
        "SCHEDULE_VAN_STOCK_DIGEST_TIME",
        "inventory_schedules",
        "09:00",
        "Van stock daily digest time",
        "Tashkent time of the daily Slack digest of the previous day's van stock events. Nothing is posted when "
        "there is nothing to list.",
    ),
    _daily_time(
        "SCHEDULE_VAN_STOCK_INTEGRITY_TIME",
        "inventory_schedules",
        "03:30",
        "Van stock ledger check time",
        "Tashkent time of the nightly check that posts to Slack the products whose van stock ledger does not add "
        "up. It changes nothing.",
    ),
    # ── Backups ───────────────────────────────────────────────────────────
    _daily_time(
        "SCHEDULE_DATABASE_BACKUP_TIME",
        "backups",
        "02:30",
        "Database backup time",
        "Tashkent time of the nightly database backup (and its off-site copy). Keep it daily and off-peak: the "
        "DatabaseBackupStale alert fires when the last good backup is over 26 hours old.",
    ),
    _cron_schedule(
        "SCHEDULE_UPLOADS_BACKUP_CRON",
        "backups",
        "0 3 * * 0",
        "Uploaded files backup schedule",
        "Cron schedule (Tashkent time) of the backup of uploaded files (photos, receipts). The default is Sunday "
        "03:00. The UploadsBackupStale alert fires when the last good one is over 8 days old, so run it at least "
        "weekly.",
        validate=_at_least_weekly,
    ),
    # ── System health ─────────────────────────────────────────────────────
    _every_minutes(
        "SCHEDULE_CELERY_HEARTBEAT_EVERY_MINUTES",
        "system_schedules",
        5,
        "Background task heartbeat",
        "How often the scheduler sends the heartbeat task that proves background tasks are running end to end.",
        max=10,
        warning="The worker health check and the CeleryHeartbeatStale alert expect a heartbeat less than 15 "
        "minutes old: a longer interval makes the worker look unhealthy.",
    ),
    _every_minutes(
        "SCHEDULE_PRICE_CHANGE_TICK_EVERY_MINUTES",
        "system_schedules",
        5,
        "Price change check",
        "How often the scheduler applies announced price changes whose start time has passed, so a change lands "
        "within this many minutes of 00:00 Tashkent. At most 10: the PriceChangeSwitchLate alert fires when a due "
        "change is still unapplied after 10 minutes.",
        max=10,
    ),
    _daily_time(
        "SCHEDULE_CUSTOMER_LINK_INVARIANTS_TIME",
        "system_schedules",
        "03:30",
        "Customer link check time",
        "Tashkent time of the nightly read-only check of linked customers' balances and links. It logs what it "
        "finds and changes nothing.",
    ),
    # ── Cleanup ───────────────────────────────────────────────────────────
    _cron_schedule(
        "SCHEDULE_NOTIFICATION_CLEANUP_CRON",
        "cleanup_schedules",
        "0 2 * * 1",
        "Old notification cleanup schedule",
        "Cron schedule (Tashkent time) of the run that deletes old notifications. The default is Monday 02:00.",
    ),
    _cron_schedule(
        "SCHEDULE_PAYMENT_RECORDS_CLEANUP_CRON",
        "cleanup_schedules",
        "20 3 * * 0",
        "Old payment records cleanup schedule",
        "Cron schedule (Tashkent time) of the run that deletes old payment transaction records. The default is "
        "Sunday 03:20.",
    ),
    _cron_schedule(
        "SCHEDULE_AUDIT_LOG_CLEANUP_CRON",
        "cleanup_schedules",
        "0 3 * * 0",
        "Audit log cleanup schedule",
        "Cron schedule (Tashkent time) of the run that deletes audit log entries older than the audit log "
        "retention. The default is Sunday 03:00.",
    ),
    _cron_schedule(
        "SCHEDULE_AUDIT_LOG_STATS_CRON",
        "cleanup_schedules",
        "30 3 * * 0",
        "Audit log statistics schedule",
        "Cron schedule (Tashkent time) of the read-only audit log size report. Run it after the audit log "
        "cleanup, so it reports the trimmed table. The default is Sunday 03:30.",
    ),
    _daily_time(
        "SCHEDULE_ORPHANED_DATA_CLEANUP_TIME",
        "cleanup_schedules",
        "03:10",
        "Orphaned data cleanup time",
        "Tashkent time of the daily run that deletes sessions of deleted users and expired password-reset and "
        "verification tokens.",
    ),
    _cron_schedule(
        "SCHEDULE_INACTIVE_USERS_CLEANUP_CRON",
        "cleanup_schedules",
        "45 3 * * 0",
        "Inactive users cleanup schedule",
        "Cron schedule (Tashkent time) of the run that marks users who have not logged in for the period set in "
        "Security > Set accounts inactive after inactive and ends their sessions. The default is Sunday 03:45.",
    ),
    _daily_time(
        "SCHEDULE_EXPIRED_SESSIONS_CLEANUP_TIME",
        "cleanup_schedules",
        "04:00",
        "Expired sessions cleanup time",
        "Tashkent time of the daily run that deletes expired login sessions.",
    ),
    _daily_time(
        "SCHEDULE_SESSION_HEALTH_CHECK_TIME",
        "cleanup_schedules",
        "04:15",
        "Session cleanup health check time",
        "Tashkent time of the daily read-only check of what the session cleanups left behind. Keep it after the "
        "expired sessions cleanup, so it reports a fresh picture.",
        validate=_later_than("SCHEDULE_EXPIRED_SESSIONS_CLEANUP_TIME"),
        depends_on=("SCHEDULE_EXPIRED_SESSIONS_CLEANUP_TIME",),
    ),
    _daily_time(
        "SCHEDULE_INVENTORY_RESERVATION_CLEANUP_TIME",
        "cleanup_schedules",
        "01:10",
        "Expired stock reservations cleanup time",
        "Tashkent time of the daily backstop run that clears stock reservations which never expired on their own.",
    ),
    _daily_time(
        "SCHEDULE_NUDGE_REASONS_PURGE_TIME",
        "cleanup_schedules",
        "03:40",
        "Old 'What stopped you?' answers cleanup time",
        "Tashkent time of the daily run that deletes customers' answers to 'What stopped you?' once they "
        "are older than their retention period.",
    ),
    # ── Retention ─────────────────────────────────────────────────────────
    # One key per rule: the beat entry passes no kwargs, the task reads these from the app config when it runs
    # (`cleanup_old_audit_logs_task`), so a change applies to the next weekly run with no restart.
    SettingDef(
        key="AUDIT_LOG_RETENTION_DAYS",
        group="system",
        section="retention",
        type="int",
        default=FLASK_CONFIG,
        label="Audit log retention",
        description="How long audit log entries are kept. The weekly audit log cleanup deletes older ones.",
        unit="days",
        min=7,
        max=_RETENTION_MAX_DAYS,
        services=("celery_worker",),
    ),
    SettingDef(
        key="AUDIT_LOG_BATCH_SIZE",
        group="system",
        section="retention",
        type="int",
        default=FLASK_CONFIG,
        label="Audit log cleanup batch size",
        description="How many audit log entries the weekly cleanup deletes per database transaction.",
        unit="entries",
        min=100,
        max=50000,
        services=("celery_worker",),
    ),
    SettingDef(
        key="AUDIT_LOG_PRESERVE_CRITICAL",
        group="system",
        section="retention",
        type="bool",
        default=FLASK_CONFIG,
        label="Keep critical audit events",
        description="When on, the audit log cleanup keeps critical security events whatever their age.",
        warning="Turning it off makes the cleanup delete critical security events along with the rest.",
        services=("celery_worker",),
    ),
    # The weekly cleanups read these when they run (notification_tasks, payment_tasks): no restart.
    SettingDef(
        key="NOTIFICATION_RETENTION_DAYS",
        group="system",
        section="retention",
        type="int",
        default=lambda: 180,
        label="Notification history retention",
        description="How long notification records (the messages sent to customers and staff) are kept. The weekly "
        "notification cleanup deletes older ones.",
        unit="days",
        min=7,
        max=_RETENTION_MAX_DAYS,
        services=("celery_worker",),
    ),
    SettingDef(
        key="PAYMENT_TRANSACTION_RETENTION_DAYS",
        group="system",
        section="retention",
        type="int",
        # Five years, kept as finance and tax records (owner decision 9, 2026-12-14; was 365).
        default=lambda: 1825,
        label="Payment transaction log retention",
        description="How long the payment transaction log (each charge, refund and payment gateway reply) is kept. "
        "The weekly payment records cleanup deletes older entries; the payments themselves are never deleted.",
        unit="days",
        min=90,
        max=_RETENTION_MAX_DAYS,
        warning="A shorter period deletes the payment audit trail that refunds and disputes are checked against. "
        "Check the finance and tax record-keeping rules first.",
        services=("celery_worker",),
    ),
    # ── Backups ───────────────────────────────────────────────────────────
    # Each backup run reads these from the app config (backup_tasks): the next backup applies a change. The defaults
    # are the env values compose passes the worker (BaseConfig).
    SettingDef(
        key="BACKUP_LOCAL_RETENTION_DAYS",
        group="system",
        section="backups",
        type="int",
        default=FLASK_CONFIG,
        label="Local backup retention",
        description="How long database and uploads backups are kept on the server's own disk. Each backup run deletes "
        "older local copies. The 'backup stale' alerts watch how fresh the newest backup is, not how long old ones "
        "are kept.",
        unit="days",
        min=1,
        max=_RETENTION_MAX_DAYS,
        services=("celery_worker",),
    ),
    SettingDef(
        key="BACKUP_OFFSITE_RETENTION_DAYS_DB",
        group="system",
        section="backups",
        type="int",
        default=FLASK_CONFIG,
        label="Off-site database backup retention",
        description="How long database backups are kept on Google Drive. Each nightly backup deletes older off-site "
        "copies; Google Drive deletes nothing by itself, so this is the only clean-up there.",
        unit="days",
        min=1,
        max=_RETENTION_MAX_DAYS,
        services=("celery_worker",),
    ),
    SettingDef(
        key="BACKUP_OFFSITE_RETENTION_DAYS_UPLOADS",
        group="system",
        section="backups",
        type="int",
        default=FLASK_CONFIG,
        label="Off-site uploads backup retention",
        description="How long backups of uploaded files (product images, visit photos, attachments) are kept on "
        "Google Drive. Each weekly uploads backup deletes older off-site copies.",
        unit="days",
        min=1,
        max=_RETENTION_MAX_DAYS,
        services=("celery_worker",),
    ),
    # ── Monitoring ────────────────────────────────────────────────────────
    SettingDef(
        key="SCHEDULED_RELEASE_LATE_WARNING_MINUTES",
        group="system",
        section="monitoring",
        type="int",
        default=lambda: 15,
        label="Late scheduled-order release warning",
        description="When the release check hands a future-dated order to drivers more than this long after its "
        "delivery day opened, it logs a warning to check Celery beat. Keep it above the scheduled-order release "
        "check interval, or orders released on time are logged as late.",
        unit="min",
        min=1,
        max=1440,
        validate=_number_beyond("SCHEDULED_RELEASE_SWEEP_MINUTES", above=True),
        depends_on=("SCHEDULED_RELEASE_SWEEP_MINUTES",),
        services=("celery_worker",),
    ),
    SettingDef(
        key="HEALTH_RESOURCE_WARNING_PERCENT",
        group="system",
        section="monitoring",
        type="int",
        default=lambda: 85,
        label="Health check disk and memory warning level",
        description="Disk or memory use at or above this level makes the detailed health check (/health/detailed) "
        "report the server as degraded (the endpoint then answers 503). The default, 85%, is the Prometheus disk "
        "alert's level (monitoring/alert_rules.yml).",
        unit="%",
        min=1,
        max=99,
        validate=_number_beyond("HEALTH_RESOURCE_CRITICAL_PERCENT", above=False),
        depends_on=("HEALTH_RESOURCE_CRITICAL_PERCENT",),
        services=("business_app",),
    ),
    SettingDef(
        key="HEALTH_RESOURCE_CRITICAL_PERCENT",
        group="system",
        section="monitoring",
        type="int",
        default=lambda: 90,
        label="Health check disk and memory critical level",
        description="Disk or memory use at or above this level makes the detailed health check (/health/detailed) "
        "report the server as unhealthy. Keep it above the warning level. The default, 90%, is the Prometheus "
        "memory alert's level (monitoring/alert_rules.yml).",
        unit="%",
        min=2,
        max=100,
        services=("business_app",),
    ),
    SettingDef(
        key="REDIS_FAILURE_ALERT_COOLDOWN_SECONDS",
        group="system",
        section="monitoring",
        type="int",
        default=lambda: 300,
        label="Bot Redis failure alert interval",
        description="While a bot cannot reach Redis, the same failure is reported to Sentry and the error logs at "
        "most once per this many seconds, so an outage does not flood the alerts. Applies to both bots, their rate "
        "limiters included.",
        unit="seconds",
        min=30,
        max=86400,
        services=_BOT_SERVICES,
    ),
    # ── Logging ───────────────────────────────────────────────────────────
    # The backend and Celery set up their log handlers once, in create_app (logging_config.setup_enhanced_logging).
    SettingDef(
        key="LOG_LEVEL",
        group="system",
        section="logging",
        type="enum",
        default=FLASK_CONFIG,
        choices=_LOG_LEVELS,
        label="Log level",
        description="The least serious messages the backend and Celery write to their logs: DEBUG writes the most, "
        "CRITICAL the least. A development server always writes everything to the console. The two Telegram bots "
        "have their own setting, Bot log level.",
        apply="restart",
        restart_services=_LOG_SERVICES,
        services=_LOG_SERVICES,
    ),
    SettingDef(
        key="LOG_MAX_BYTES",
        group="system",
        section="logging",
        type="int",
        default=FLASK_CONFIG,
        label="Log file size limit",
        description="How large each backend and Celery log file (app, security, performance, business, database, "
        "errors) grows before it is rotated. 10485760 bytes is 10 MB.",
        unit="bytes",
        min=1048576,
        max=104857600,
        apply="restart",
        restart_services=_LOG_SERVICES,
        services=_LOG_SERVICES,
    ),
    SettingDef(
        key="LOG_BACKUP_COUNT",
        group="system",
        section="logging",
        type="int",
        default=FLASK_CONFIG,
        label="Rotated log files kept",
        description="How many rotated copies of each log file are kept; older ones are deleted. Each log then takes "
        "up to (this number + 1) times the log file size limit on disk.",
        unit="files",
        min=1,
        max=50,
        apply="restart",
        restart_services=_LOG_SERVICES,
        services=_LOG_SERVICES,
    ),
    # Read each time a timed query is logged (DatabaseQueryLogger.slow_query_threshold): no restart.
    SettingDef(
        key="SLOW_QUERY_THRESHOLD_SECONDS",
        group="system",
        section="logging",
        type="float",
        default=lambda: 1.0,
        label="Slow query time",
        description="A timed database query (product lists, product reviews, reorder suggestions) that takes "
        "longer than this is written to the database log as a SLOW warning; faster ones only at DEBUG.",
        unit="seconds",
        min=0.05,
        max=60,
        services=("business_app", "celery_worker"),
    ),
    # The bots set up logging at import with this default (the environment's LOG_LEVEL), then again with the saved
    # value once they have read the overrides at start (telegram_bot/bot.py, staff_bot/bot.py initialize()).
    SettingDef(
        key="BOT_LOG_LEVEL",
        group="system",
        section="logging",
        type="enum",
        default=lambda: os.getenv("LOG_LEVEL", "INFO"),
        choices=_LOG_LEVELS,
        label="Bot log level",
        description="The least serious messages the customer bot and the staff bot write to their logs: DEBUG "
        "writes the most, CRITICAL the least. The Telegram library itself stays at WARNING.",
        apply="restart",
        restart_services=_BOT_SERVICES,
        services=_BOT_SERVICES,
    ),
    # ── Localisation ──────────────────────────────────────────────────────
    # Read per request / per message (backend `current_app.config["DEFAULT_LANGUAGE"]`, everyone else
    # `shared.i18n_rendering.system_default_language()`), so a change is live everywhere; the staff bot re-sets its `/`
    # menu after the settings refresh that sees the change (`StaffBot._follow_default_language`).
    SettingDef(
        key="DEFAULT_LANGUAGE",
        group="system",
        section="localisation",
        type="enum",
        choices=SUPPORTED_LANGUAGES,
        default=env_default_language,
        label="Default language",
        description="The language used when a person's own language is not known: the website for a visitor who "
        "chose none (its plain page addresses, without ?lang=, are in this language), the bots for a customer or "
        "staff member with no saved language, reorder reminders, and emails to someone whose language is not one we "
        "write in. A product's or other item's main name field "
        "is taken to be written in this language.",
        warning="Changing it changes which language the website's plain page addresses show, so search engines "
        "re-index the site, and treats every main name field as written in the new language.",
        services=("business_app", "celery_worker", "telegram_bot", "staff_bot"),
    ),
    # ── Diagnostics ───────────────────────────────────────────────────────
    SettingDef(
        key="LANGUAGE_DEBUG_HEADERS",
        group="system",
        section="diagnostics",
        type="bool",
        default=FLASK_CONFIG,
        label="Language debug headers",
        description="When on, every website and API response carries X-App-Language and X-App-Language-Source headers "
        "saying which language was chosen and why. For looking into a wrong-language report; leave it off otherwise.",
        services=("business_app",),
    ),
    SettingDef(
        key="CUSTOMER_KIND_SHADOW_ENABLED",
        group="system",
        section="diagnostics",
        type="bool",
        default=FLASK_CONFIG,
        label="Customer-kind shadow log",
        description="When on, every Bank Transfer, contract, cash-on-delivery exemption, tier discount, AquaCoins, "
        "order refusal and account-link decision is also worked out by the per-address rule a later release switches "
        "to, and one customer_kind_shadow line per decision is logged. Customers and staff see no change. Removed "
        "once the per-address rule is live.",
        services=("business_app", "celery_worker"),
    ),
    # ── Analytics ─────────────────────────────────────────────────────────
    # Read when a report, forecast or KPI check runs (analytics_tasks, AnalyticsService): no restart.
    _analytics(
        "KPI_DROP_ALERT_PERCENT",
        50,
        "Order and revenue drop alert",
        "The daily KPI check alerts admins and managers when today's order count or revenue is below this share of "
        "yesterday's. 50% alerts when today is below half of yesterday.",
        unit="%",
        min=1,
        max=99,
    ),
    _analytics(
        "KPI_DELIVERY_FAILURE_ALERT_PERCENT",
        10,
        "Failed delivery alert",
        "The daily KPI check alerts admins and managers when more than this share of today's deliveries failed.",
        unit="%",
        min=1,
        max=100,
    ),
    _analytics(
        "REPORT_REVENUE_GROWTH_STRONG_PERCENT",
        10,
        "Report: strong revenue growth",
        "The weekly business report notes strong growth when revenue grew by more than this against the previous "
        "period.",
        unit="%",
        min=1,
        max=1000,
    ),
    _analytics(
        "REPORT_REVENUE_DECLINE_PERCENT",
        5,
        "Report: revenue decline",
        "The weekly business report flags a decline when revenue fell by more than this against the previous period.",
        unit="%",
        min=1,
        max=100,
    ),
    _analytics(
        "REPORT_COMPLETION_TARGET_PERCENT",
        85,
        "Report: order completion target",
        "The weekly business report flags the order completion rate when it is below this target.",
        unit="%",
        min=0,
        max=100,
    ),
    _analytics(
        "REPORT_REPEAT_LOW_PERCENT",
        20,
        "Report: low repeat customer rate",
        "The weekly business report suggests retention work when the share of repeat customers is below this.",
        unit="%",
        min=0,
        max=100,
    ),
    _analytics(
        "REPORT_REPEAT_HIGH_PERCENT",
        40,
        "Report: high repeat customer rate",
        "The weekly business report notes strong loyalty when the share of repeat customers is above this. Keep it "
        "above the low repeat customer rate.",
        unit="%",
        min=0,
        max=100,
        validate=_number_beyond("REPORT_REPEAT_LOW_PERCENT", above=True),
        depends_on=("REPORT_REPEAT_LOW_PERCENT",),
    ),
    _analytics(
        "REPORT_DELIVERY_SUCCESS_TARGET_PERCENT",
        95,
        "Report: delivery success target",
        "The weekly business report flags the delivery success rate when it is below this target.",
        unit="%",
        min=0,
        max=100,
    ),
    _analytics(
        "REPORT_AVG_DELIVERY_HOURS_LIMIT",
        4.0,
        "Report: average delivery time limit",
        "The weekly business report flags the average delivery time when it is longer than this.",
        type_="float",
        unit="hours",
        min=0.5,
        max=72,
    ),
    _analytics(
        "DEMAND_FORECAST_DAYS",
        30,
        "Demand forecast length",
        "How many days ahead the demand forecast predicts orders: the weekly forecast job, the monthly report and the "
        "Analytics page when it asks for no length of its own.",
        unit="days",
        min=7,
        max=365,
        services=("business_app", "celery_worker"),
    ),
    _analytics(
        "REVENUE_FORECAST_DAYS",
        90,
        "Revenue forecast length",
        "The fewest days ahead the Analytics page's revenue forecast covers. At least 90, so the next-quarter total "
        "is a full quarter.",
        unit="days",
        min=90,
        max=365,
        services=("business_app",),
    ),
    _analytics(
        "FORECAST_HISTORY_DAYS",
        business_config.FORECAST_HISTORY_DAYS,
        "Forecast history",
        "How many days of order history, up to today, the demand and revenue forecasts read. At least the forecast "
        "minimum history, or the forecasts never have enough to predict anything.",
        unit="days",
        min=7,
        max=730,
        services=("business_app", "celery_worker"),
    ),
    _analytics(
        "FORECAST_MIN_HISTORY_DAYS",
        30,
        "Forecast minimum history",
        "How many days of order history the demand and revenue forecasts need before they predict anything. At most "
        "the forecast history, the days they read. Only days with at least one order count, so leave a margin below "
        "the forecast history.",
        unit="days",
        min=7,
        max=730,
        # One rule, run on a save of either key (depends_on): a minimum above the history read is never met.
        validate=_number_at_most("FORECAST_HISTORY_DAYS"),
        depends_on=("FORECAST_HISTORY_DAYS",),
        services=("business_app", "celery_worker"),
    ),
    _analytics(
        "ANALYTICS_INACTIVE_CUSTOMER_DAYS",
        30,
        "Inactive customer period",
        "In the customer analytics and the weekly and monthly reports, an active customer with no order in this many "
        "days counts as churned. Also the starting threshold of the Analytics page's Inactive customers list. The "
        "lapsed-customer reminders have their own periods (Engagement).",
        unit="days",
        min=1,
        max=365,
        client=True,
        services=("business_app", "celery_worker", "admin_ui"),
    ),
    _analytics(
        "ANALYTICS_OCCASIONAL_MAX_ORDERS",
        5,
        "Report: occasional customer, most orders",
        "Customer analytics bands customers by their order count in the period: one order is single, from 2 up to "
        "this many is occasional.",
        unit="orders",
        min=2,
        max=1000,
        services=("business_app", "celery_worker"),
    ),
    _analytics(
        "ANALYTICS_REGULAR_MAX_ORDERS",
        15,
        "Report: regular customer, most orders",
        "Above the occasional band and up to this many orders in the period a customer is regular; more is frequent. "
        "Keep it above the occasional band's limit.",
        unit="orders",
        min=3,
        max=1000,
        validate=_number_beyond("ANALYTICS_OCCASIONAL_MAX_ORDERS", above=True),
        depends_on=("ANALYTICS_OCCASIONAL_MAX_ORDERS",),
        services=("business_app", "celery_worker"),
    ),
    # ── Caches ────────────────────────────────────────────────────────────
    # Read each time an entry is cached or a response is sent: a change applies to entries cached after it; ones
    # already cached keep the time they were cached with.
    _translation_cache(
        "TRANSLATION_CACHE_TTL_LANDING_SECONDS",
        259200,
        "Website page translations cache time",
        "How long the server keeps a cached copy of a website page translation (keys starting with 'landing.'). "
        "Editing a translation clears the cache at once, so this only limits how long a stale copy can survive. "
        "259200 seconds is 3 days.",
    ),
    _translation_cache(
        "TRANSLATION_CACHE_TTL_UI_SECONDS",
        86400,
        "Admin panel translations cache time",
        "How long the server keeps a cached copy of an admin panel translation (keys starting with 'ui.'). Editing a "
        "translation clears the cache at once. 86400 seconds is 1 day.",
    ),
    _translation_cache(
        "TRANSLATION_CACHE_TTL_TELEGRAM_SECONDS",
        3600,
        "Bot message translations cache time",
        "How long the server keeps a cached copy of a bot message translation (keys starting with 'telegram.'). The "
        "bots keep their own copy, reloaded when translations are edited. 3600 seconds is 1 hour.",
    ),
    _translation_cache(
        "TRANSLATION_CACHE_TTL_EMAIL_SECONDS",
        86400,
        "Email translations cache time",
        "How long the server keeps a cached copy of an email translation (keys starting with 'email.'). Editing a "
        "translation clears the cache at once. 86400 seconds is 1 day.",
    ),
    _translation_cache(
        "TRANSLATION_CACHE_TTL_SMS_SECONDS",
        86400,
        "SMS translations cache time",
        "How long the server keeps a cached copy of an SMS translation (keys starting with 'sms.'). Editing a "
        "translation clears the cache at once. 86400 seconds is 1 day.",
    ),
    _translation_cache(
        "TRANSLATION_CACHE_TTL_GENERAL_SECONDS",
        3600,
        "Other translations cache time",
        "How long the server keeps a cached copy of every other translation (keys of any other kind). Editing a "
        "translation clears the cache at once. 3600 seconds is 1 hour.",
    ),
    _response_cache(
        "API_CACHE_CATEGORIES_SECONDS",
        300,
        "Product categories cache time",
        "How long the product category list and each category's page are served from the cache to the bot, the "
        "website and the apps. Saving a product or category clears the list at once. 0 turns the cache off.",
    ),
    _response_cache(
        "API_CACHE_FEATURED_PRODUCTS_SECONDS",
        600,
        "Featured products cache time",
        "How long the featured products list is served from the cache. It carries prices: a scheduled price change "
        "clears it at once, other product edits can show there this much later. 0 turns the cache off.",
    ),
    _response_cache(
        "API_CACHE_POPULAR_PRODUCTS_SECONDS",
        1800,
        "Popular products cache time",
        "How long the popular products list is served from the cache. It carries prices: a scheduled price change "
        "clears it at once, other product edits can show there this much later. 0 turns the cache off.",
    ),
    _response_cache(
        "API_CACHE_BLOG_LIST_SECONDS",
        300,
        "Blog post lists cache time",
        "How long the blog post list and the featured posts are served from the cache, so a new post can take this "
        "long to appear. 0 turns the cache off.",
    ),
    _response_cache(
        "API_CACHE_BLOG_POST_SECONDS",
        600,
        "Blog post cache time",
        "How long a single blog post is served from the cache, so an edit can take this long to appear. 0 turns the "
        "cache off.",
    ),
    _response_cache(
        "API_CACHE_LOYALTY_SECONDS",
        3600,
        "Loyalty tiers and programs cache time",
        "How long the loyalty tiers and loyalty programs lists are served from the cache. Saving a tier clears the "
        "tiers list at once. 0 turns the cache off.",
    ),
    _response_cache(
        "API_CACHE_NOTIFICATION_TEMPLATES_SECONDS",
        3600,
        "Notification templates list cache time",
        "How long the list of notification templates is served from the cache. 0 turns the cache off.",
    ),
    _browser_cache(
        "WEB_API_CATALOG_CACHE_SECONDS",
        3600,
        "API catalog browser cache time",
        "How long browsers, crawlers and AI agents may keep the website's API catalog (/.well-known/api-catalog) "
        "before asking again. 0 makes them ask every time.",
    ),
    _browser_cache(
        "WEB_CHECK_DELIVERY_CACHE_SECONDS",
        300,
        "Delivery area check browser cache time",
        "How long browsers and AI agents may keep an answer of the public 'Do you deliver here?' check "
        "(/api/public/check-delivery) before asking again. 0 makes them ask every time.",
    ),
    _browser_cache(
        "WEB_LOYALTY_FEED_CACHE_SECONDS",
        900,
        "Loyalty feed browser cache time",
        "How long browsers, crawlers and AI agents may keep the public loyalty programme feed "
        "(/api/public/loyalty.json) before asking again. 0 makes them ask every time.",
    ),
    _cache_seconds(
        "ATTACHMENT_BROWSER_CACHE_SECONDS",
        3600,
        "Support file and visit photo browser cache time",
        "How long an admin's browser may keep a support conversation file or a sales visit photo it has opened "
        "before fetching it from Telegram again. Only that browser keeps it, never a shared cache. 0 makes it "
        "fetch every time.",
        min=0,
        max=86400,
        services=("business_app",),
    ),
    # ── Admin panel ───────────────────────────────────────────────────────
    # Read by the admin UI (client=True); it loads them when it opens, so a change shows after a reload.
    _admin_panel(
        "ADMIN_DEFAULT_PAGE_SIZE",
        20,
        "Rows per page",
        "How many rows every list in the admin panel shows per page when it opens (orders, users, products, "
        "deliveries, bottles, van stock and the rest). Where a list lets you pick another page size, your pick "
        "still applies until you leave the page.",
        unit="rows",
        min=5,
        max=100,
    ),
    _admin_poll(
        "ADMIN_NAV_BADGE_POLL_SECONDS",
        60,
        "Menu counters refresh",
        "How often the counters next to the menu items (orders waiting for approval, driver expenses, open van "
        "stock cases, lapsed customers to follow up, open shared-place reports) are refreshed.",
        min=60,
    ),
    _admin_poll(
        "ADMIN_BACKGROUND_REFRESH_SECONDS",
        30,
        "Background list refresh",
        "While the live connection to the server is down, how often the open lists (dashboard, orders, users, "
        "products, deliveries, loyalty, sales) are reloaded so they do not go stale.",
        min=30,
    ),
    _admin_panel(
        "ADMIN_DASHBOARD_POLL_SECONDS",
        30,
        "Dashboard refresh",
        "How often the dashboard reloads its figures when it opens: every 10, 30 or 60 seconds, or 0 for never. The "
        "dashboard's own refresh selector can still change it while it is open.",
        type_="enum",
        choices=(0, 10, 30, 60),
        unit="seconds",
    ),
    _admin_panel(
        "ADMIN_DASHBOARD_DEFAULT_DAYS",
        30,
        "Dashboard period",
        "How many days, up to today, the dashboard covers when it opens. Also the default range of the admin "
        "analytics API (routes, payments, reviews, loyalty, reports) when a request sends no dates. The Analytics "
        "page opens on its own 30-day range.",
        unit="days",
        min=1,
        max=365,
        # Also read by the backend at request time (business_app.services.analytics_service.default_period_start).
        services=("admin_ui", "business_app"),
    ),
    _admin_poll(
        "ADMIN_DISPATCH_POLL_SECONDS",
        30,
        "Dispatch board refresh",
        "How often the dispatch board reloads the day's orders, drivers and routes. It pauses while a route has "
        "unsaved changes.",
        min=15,
    ),
    _admin_poll(
        "ADMIN_DELIVERY_MAP_POLL_SECONDS",
        30,
        "Delivery map refresh",
        "How often the delivery map reloads where the active drivers are.",
        min=15,
    ),
    _admin_poll(
        "ADMIN_SUPPORT_INBOX_POLL_SECONDS",
        15,
        "Support inbox refresh",
        "How often the support inbox reloads its list of conversations.",
        min=15,
    ),
    _admin_poll(
        "ADMIN_SUPPORT_THREAD_POLL_SECONDS",
        8,
        "Open conversation refresh",
        "How often the conversation open in the support inbox checks for new customer messages.",
        min=8,
    ),
    _admin_poll(
        "ADMIN_MARKING_CODE_STATS_POLL_SECONDS",
        15,
        "Marking codes summary refresh",
        "How often the marking codes page reloads its summary figures.",
        min=15,
    ),
    _admin_poll(
        "ADMIN_MARKING_CODE_RUNS_POLL_SECONDS",
        10,
        "Marking code requests refresh",
        "How often the marking codes page reloads its list of code request runs and their status.",
        min=10,
    ),
    _admin_poll(
        "ADMIN_MARKING_CODE_POOL_POLL_SECONDS",
        30,
        "Marking code stock refresh",
        "How often the marking codes page reloads the stock of unused codes per product.",
        min=15,
    ),
    _admin_poll(
        "ADMIN_TRANSLATION_STATS_POLL_SECONDS",
        3600,
        "Translation progress refresh",
        "How often the translations page reloads how complete each language is. 3600 seconds is 1 hour.",
        min=60,
        max=86400,
    ),
    _admin_panel(
        "ADMIN_CUSTOMER_MAP_GREEN_DAYS",
        14,
        "Customer map: recent order",
        "On the customer map, a customer whose last order is at most this many days old is green; the colour turns "
        "towards red as the order gets older. Each admin can still set their own on the map; this is the starting "
        "value for anyone who has not.",
        unit="days",
        min=1,
        max=365,
    ),
    _admin_panel(
        "ADMIN_CUSTOMER_MAP_RED_DAYS",
        30,
        "Customer map: no recent order",
        "On the customer map, a customer whose last order is at least this many days old is red. Keep it above the "
        "recent order days. Each admin can still set their own on the map; this is the starting value for anyone "
        "who has not.",
        unit="days",
        min=2,
        max=730,
        validate=_number_beyond("ADMIN_CUSTOMER_MAP_GREEN_DAYS", above=True),
        depends_on=("ADMIN_CUSTOMER_MAP_GREEN_DAYS",),
    ),
    # ── Website ───────────────────────────────────────────────────────────
    # Rendered into every website page's data (`website_settings()`, business_app/frontend/routes.py) and read by its
    # scripts through `AE.settings`, so a change applies when a page is next opened; then the server-rendered pages'
    # list sizes (`_SERVER_PAGE_LISTS`), read by the server only. Page sizes stop at 50, the most the customer list
    # APIs return per page.
    _website(
        "WEB_PAYMENT_PENDING_POLL_SECONDS",
        6,
        "Payment check interval",
        "After a customer pays online, the waiting page asks the server every this many seconds whether the payment "
        "went through, then moves on to the order or the failed payment page.",
        unit="seconds",
        min=2,
        max=60,
    ),
    _website(
        "WEB_PAYMENT_PENDING_POLL_ATTEMPTS",
        20,
        "Payment checks before giving up",
        "How many times the payment waiting page asks before it stops and tells the customer the answer will come "
        "by message. With the check interval this is how long the page waits (20 x 6 seconds = 2 minutes).",
        unit="requests",
        min=1,
        max=100,
    ),
    _website(
        "WEB_ORDER_TRACKING_REFRESH_SECONDS",
        30,
        "Order tracking refresh",
        "While an order is on its way, its tracking page reloads every this many seconds so the status and the "
        "driver's position stay current. It waits while the customer is in the middle of an action.",
        unit="seconds",
        min=10,
        max=600,
    ),
    _website(
        "WEB_ORDERS_PAGE_SIZE",
        10,
        "My orders: rows per page",
        "How many orders the customer's My orders page shows per page.",
        unit="rows",
        min=1,
        max=50,
    ),
    _website(
        "WEB_LOYALTY_HISTORY_PAGE_SIZE",
        20,
        "AquaCoins history: rows per load",
        "How many AquaCoins history rows the customer's loyalty page loads at first and with each Show more.",
        unit="rows",
        min=1,
        max=50,
    ),
    _website(
        "WEB_SUBSCRIPTION_HISTORY_PAGE_SIZE",
        5,
        "Subscription orders: rows shown first",
        "How many of a subscription's past orders and skipped deliveries the customer's subscriptions page shows at "
        "first. Show more adds twice as many.",
        unit="rows",
        min=1,
        max=50,
    ),
    *_SERVER_PAGE_LISTS,
    # ── Outside services ──────────────────────────────────────────────────
    # How long the backend and Celery wait for an outside service's answer, read on each request.
    _outbound_timeout(
        "EMAIL_API_TIMEOUT_SECONDS",
        30,
        "Email sending wait",
        "How long the server waits for the email service (Brevo) to accept an email before it counts the send as "
        "failed.",
    ),
    _outbound_timeout(
        "TELEGRAM_API_TIMEOUT_SECONDS",
        15,
        "Telegram message wait",
        "How long the server waits for Telegram when it sends a customer a message or a map pin, or looks up a "
        "support file or visit photo, before it counts the call as failed.",
    ),
    _outbound_timeout(
        "TELEGRAM_MEDIA_UPLOAD_TIMEOUT_SECONDS",
        60,
        "Telegram photo and file upload wait",
        "How long the server waits for Telegram to take a photo, video or file an admin sends a customer from the "
        "support inbox before it counts the send as failed.",
        max=300,
    ),
    _outbound_timeout(
        "TELEGRAM_FILE_DOWNLOAD_TIMEOUT_SECONDS",
        30,
        "Telegram file download wait",
        "How long the server waits for Telegram to start sending a support file or visit photo an admin opens.",
    ),
    _outbound_timeout(
        "INDEXNOW_TIMEOUT_SECONDS",
        10,
        "IndexNow submission wait",
        "How long the server waits for IndexNow (Bing, Yandex) to accept a list of changed website pages. A "
        "submission that times out is not retried.",
    ),
    _outbound_timeout(
        "SLACK_ALERT_TIMEOUT_SECONDS",
        5,
        "Slack alert wait",
        "How long the server waits for Slack to accept an alert message. Alerts never hold up the work that sends "
        "them for longer than this.",
        max=60,
    ),
]

# The website's settings the browser reads, in the order the page data lists them (`website_settings()`): the
# server-rendered list sizes share the section but never leave the server.
_SERVER_ONLY_WEBSITE_KEYS = frozenset(definition.key for definition in _SERVER_PAGE_LISTS)
WEBSITE_SETTING_KEYS = tuple(
    definition.key
    for definition in DEFS
    if definition.section == "website" and definition.key not in _SERVER_ONLY_WEBSITE_KEYS
)
