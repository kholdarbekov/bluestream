"""Settings group `engagement` (spec 2026-12-13 §8). See `shared/settings/registry.py` for how to add a def."""

from typing import List

from shared import business_config
from shared.settings.types import SettingDef
from shared.settings.validators import rate_limit_string

_REORDER_SERVICES = ("business_app", "celery_worker")


def _reorder_rule(key: str):
    """The Settings-page check of a reorder knob: `knob_error`, the same rule `ReminderConfig.from_mapping` applies
    (leniently) to every run, never a copy of it. Imported when it runs: only the backend validates a save."""

    def rule(value, _effective):
        from business_app.services.reorder_reminders.config import knob_error

        return knob_error(key, value)

    rule.__name__ = f"reorder_rule_{key.lower()}"
    return rule


_NUDGE_SERVICES = ("business_app", "celery_worker")


def _nudge_rule(key: str):
    """The Settings-page check of a NUDGE_* knob: `knob_error`, the same rule `NudgeConfig.from_mapping` applies
    (leniently) to every sweep, never a copy of it. Imported when it runs: only the backend validates a save."""

    def rule(value, _effective):
        from business_app.services.onboarding_reminders.config import knob_error

        return knob_error(key, value)

    rule.__name__ = f"nudge_rule_{key.lower()}"
    return rule


def _touch_offsets_rule(value, _effective):
    """`touch_offsets_error`, the rule the backend reminders' ladder has. Imported when it runs: only the backend
    validates a save."""
    from business_app.services.onboarding_reminders.config import touch_offsets_error

    return touch_offsets_error(value)


# The bot's in-conversation reminder ladder (address form and sign-up): its shape is one rule over these keys.
_LADDER_KEYS = ("ADDRESS_REMINDER_OFFSETS_HOURS", "ADDRESS_FORM_CLOSE_HOURS", "ADDRESS_REMINDER_MIN_GAP_HOURS")
_WINDOW_KEYS = ("ADDRESS_REMINDER_WINDOW_START", "ADDRESS_REMINDER_WINDOW_END", "ADDRESS_REMINDER_NIGHT_SEND")


def _ladder_rule(_value, effective):
    """`business_config.address_ladder_error` over the values the ladder will have after the save."""
    return business_config.address_ladder_error(
        effective["ADDRESS_REMINDER_OFFSETS_HOURS"],
        effective["ADDRESS_FORM_CLOSE_HOURS"],
        effective["ADDRESS_REMINDER_MIN_GAP_HOURS"],
    )


def _window_rule(_value, effective):
    """`send_windows.in_conversation_window_error` over the window's post-save bounds. Imported when it runs:
    send_windows reads the settings store, which loads these defs."""
    from shared.send_windows import in_conversation_window_error

    return in_conversation_window_error(*(effective[key] for key in _WINDOW_KEYS))


def _others(keys, key):
    return tuple(other for other in keys if other != key)


# A bulk send's pacing: its pauses must fit in the task's time limit for the largest list a send may hold.
_BULK_KEYS = (
    "BULK_NOTIFICATION_MAX_RECIPIENTS",
    "NOTIFICATION_BULK_BATCH_SIZE",
    "NOTIFICATION_BULK_BATCH_PAUSE_SECONDS",
)


def _bulk_pause_rule(_value, effective):
    """`bulk_send_pause_error` over the post-save recipient cap (security group), batch size and pause. Imported when
    it runs: only the backend validates a save."""
    from business_app.tasks.notification_tasks import bulk_send_pause_error

    return bulk_send_pause_error(*(effective[key] for key in _BULK_KEYS))


def _segment_rule(_value, effective):
    """The high-value threshold sits above the medium one, else the medium segment can never hold anyone."""
    high = effective["CUSTOMER_SEGMENT_HIGH_VALUE_UZS"]
    medium = effective["CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS"]
    if high <= medium:
        return f"The high-value threshold must be greater than the medium-value one ({medium} UZS)"
    return None


DEFS: List[SettingDef] = [
    # ── Reorder reminders: the switch, the daily run and the reminders themselves ──
    SettingDef(
        key="REORDER_REMINDERS_MODE",
        group="engagement",
        section="reorder_reminders",
        type="enum",
        default=lambda: business_config.REORDER_REMINDERS_MODE,
        label="Reorder reminders",
        description="Off sends nothing. Dry run finds lapsed customers and fills the Lapsed customers page "
        "without messaging anyone. On sends the reminders by Telegram or email.",
        choices=business_config.REMINDER_MODES,
        services=_REORDER_SERVICES,
        warning="On sends messages to real customers. The privacy notice text about reminders still awaits "
        "legal review.",
    ),
    SettingDef(
        key="REORDER_REMINDER_LOCAL_TIME",
        group="engagement",
        section="reorder_reminders",
        type="time_hhmm",
        default=lambda: business_config.REORDER_REMINDER_LOCAL_TIME,
        label="Daily reminder run time",
        description="Tashkent time of the daily run that finds lapsed customers and sends reminders. Allowed from "
        "09:00 to 15:59, so every send finishes before 18:00.",
        validate=_reorder_rule("REORDER_REMINDER_LOCAL_TIME"),
        # Beat builds the daily entry from it at start and restarts itself when it changes (DBBackedScheduler).
        beat_reload=True,
        services=("business_app", "celery_beat"),
    ),
    SettingDef(
        key="REORDER_REMINDER_MAX_PER_EPISODE",
        group="engagement",
        section="reorder_reminders",
        type="int",
        default=lambda: business_config.REORDER_REMINDER_MAX_PER_EPISODE,
        label="Reminders per lapse",
        description="How many reminders one lapse gets: 1 or 2. The second one is a short follow-up.",
        unit="reminders",
        validate=_reorder_rule("REORDER_REMINDER_MAX_PER_EPISODE"),
        services=_REORDER_SERVICES,
    ),
    SettingDef(
        key="REORDER_REMINDER_GAP_DAYS",
        group="engagement",
        section="reorder_reminders",
        type="int",
        default=lambda: business_config.REORDER_REMINDER_GAP_DAYS,
        label="Days between reminders",
        description="Days between the first and the second reminder of a lapse.",
        unit="days",
        validate=_reorder_rule("REORDER_REMINDER_GAP_DAYS"),
        services=_REORDER_SERVICES,
    ),
    SettingDef(
        key="REORDER_REMINDER_SNOOZE_DAYS",
        group="engagement",
        section="reorder_reminders",
        type="int",
        default=lambda: business_config.REORDER_REMINDER_SNOOZE_DAYS,
        label="\"Remind me later\" delay",
        description="How many days the \"Remind me later\" button on the first reminder pushes the second one "
        "back. The button tells the customer this number.",
        unit="days",
        validate=_reorder_rule("REORDER_REMINDER_SNOOZE_DAYS"),
        services=_REORDER_SERVICES,
    ),
    SettingDef(
        key="REORDER_REMINDER_MAX_ITEMS",
        group="engagement",
        section="reorder_reminders",
        type="int",
        default=lambda: 2,
        label="Order lines quoted in a reminder",
        description="How many lines of the customer's last order a reminder names (largest first), in Telegram "
        "and in email.",
        unit="lines",
        min=1,
        max=5,
        services=("business_app", "celery_worker", "telegram_bot"),
    ),
    SettingDef(
        key="REORDER_REMINDER_LATER_TAPS_PER_HOUR",
        group="engagement",
        section="reorder_reminders",
        type="int",
        default=lambda: 20,
        label="\"Remind me later\" taps per hour",
        description="How many \"Remind me later\" taps one customer may make in an hour; taps over it are "
        "refused. Only stops a runaway client: a real customer taps once or twice.",
        unit="taps",
        min=1,
        max=1000,
        services=("business_app",),
    ),
    # ── Who counts as lapsed ──
    SettingDef(
        key="REORDER_REMINDER_FALLBACK_DAYS",
        group="engagement",
        section="lapse_detection",
        type="int",
        default=lambda: business_config.REORDER_REMINDER_FALLBACK_DAYS,
        label="Lapse threshold without history",
        description="A customer with too few deliveries to know their usual rhythm counts as lapsed after this "
        "many days without a delivery.",
        unit="days",
        max=365,
        validate=_reorder_rule("REORDER_REMINDER_FALLBACK_DAYS"),
        services=_REORDER_SERVICES,
    ),
    SettingDef(
        key="REORDER_REMINDER_RATIO",
        group="engagement",
        section="lapse_detection",
        type="float",
        default=lambda: business_config.REORDER_REMINDER_RATIO,
        label="Lapse multiplier",
        description="A customer counts as lapsed once the days since their last delivery exceed their usual gap "
        "between deliveries times this number. Must be greater than 1.",
        max=10,
        validate=_reorder_rule("REORDER_REMINDER_RATIO"),
        services=_REORDER_SERVICES,
    ),
    SettingDef(
        key="REORDER_REMINDER_MIN_DELIVERIES",
        group="engagement",
        section="lapse_detection",
        type="int",
        default=lambda: business_config.REORDER_REMINDER_MIN_DELIVERIES,
        label="Deliveries needed for a personal rhythm",
        description="Delivery days a customer needs before their own usual gap replaces the threshold without "
        "history.",
        unit="deliveries",
        max=20,
        validate=_reorder_rule("REORDER_REMINDER_MIN_DELIVERIES"),
        services=_REORDER_SERVICES,
    ),
    SettingDef(
        key="REORDER_REMINDER_FRESH_DAYS",
        group="engagement",
        section="lapse_detection",
        type="int",
        default=lambda: business_config.REORDER_REMINDER_FRESH_DAYS,
        label="Too late to remind after",
        description="A lapse that fell due more than this many days ago gets no message, only a row on the "
        "Lapsed customers page for staff.",
        unit="days",
        max=90,
        validate=_reorder_rule("REORDER_REMINDER_FRESH_DAYS"),
        services=_REORDER_SERVICES,
    ),
    SettingDef(
        key="REORDER_REMINDER_LIVE_ORDER_GRACE_DAYS",
        group="engagement",
        section="lapse_detection",
        type="int",
        default=lambda: business_config.REORDER_REMINDER_LIVE_ORDER_GRACE_DAYS,
        label="Open order counts as on its way for",
        description="An undelivered order younger than this many days (or dated today or later) means the "
        "customer has already reordered, so no reminder is sent. An older one is shown to staff as stuck.",
        unit="days",
        max=60,
        validate=_reorder_rule("REORDER_REMINDER_LIVE_ORDER_GRACE_DAYS"),
        services=_REORDER_SERVICES,
    ),
    SettingDef(
        key="CADENCE_SAMPLE_GAPS",
        group="engagement",
        section="lapse_detection",
        type="int",
        default=lambda: 5,
        label="Recent gaps that make the usual rhythm",
        description="A customer's usual gap between deliveries is the middle value (median) of the gaps between "
        "their newest delivery days, this many gaps. Also used for a sales outlet's usual rhythm.",
        unit="deliveries",
        min=1,
        max=20,
        services=("business_app", "celery_worker"),
    ),
    SettingDef(
        key="CADENCE_MIN_GAP_DAYS",
        group="engagement",
        section="lapse_detection",
        type="int",
        default=lambda: 7,
        label="Shortest usual rhythm",
        description="A usual gap between deliveries is never taken as shorter than this, so a customer who orders "
        "every other day is not counted as lapsed after one quiet weekend. Also used for sales outlets going at risk.",
        unit="days",
        min=1,
        max=60,
        services=("business_app", "celery_worker"),
    ),
    # ── Staff follow-up ──
    SettingDef(
        key="REORDER_REMINDER_ESCALATE_AFTER_DAYS",
        group="engagement",
        section="reorder_follow_up",
        type="int",
        default=lambda: business_config.REORDER_REMINDER_ESCALATE_AFTER_DAYS,
        label="Staff follow-up after",
        description="Days after the last reminder before a customer who has not reordered is handed to staff on "
        "the Lapsed customers page and in the daily digest email.",
        unit="days",
        max=60,
        validate=_reorder_rule("REORDER_REMINDER_ESCALATE_AFTER_DAYS"),
        services=_REORDER_SERVICES,
    ),
    SettingDef(
        key="REORDER_REMINDER_DIGEST_TOP",
        group="engagement",
        section="reorder_follow_up",
        type="int",
        default=lambda: 5,
        label="Customers listed in the digest email",
        description="How many customers the staff follow-up digest email names, most urgent first. The email "
        "always gives the total count.",
        unit="customers",
        min=1,
        max=20,
        services=("celery_worker",),
    ),
    # ── The email's unsubscribe link ──
    SettingDef(
        key="REMINDERS_UNSUBSCRIBE_RATE_LIMIT",
        group="engagement",
        section="reminder_unsubscribe",
        type="str",
        default=lambda: "120/hour",
        label="Unsubscribe page limit",
        description="Requests one internet address may make to each reminder unsubscribe page, for example "
        "\"120/hour\". Keep it generous: mail services open these links for many customers from a few addresses.",
        validate=rate_limit_string,
        services=("business_app",),
    ),
    SettingDef(
        key="REMINDERS_UNSUBSCRIBE_UNDO_HOURS",
        group="engagement",
        section="reminder_unsubscribe",
        type="int",
        default=lambda: 24,
        label="Undo unsubscribe window",
        description="How long the Undo button on the \"you are unsubscribed\" page keeps working.",
        unit="hours",
        min=1,
        max=72,
        services=("business_app",),
    ),
    # ── Unfinished sign-up, address and checkout reminders sent by the backend (Onboarding reminders page) ──
    SettingDef(
        key="NUDGE_REGISTRATION_CLOSED_MODE",
        group="engagement",
        section="onboarding_reminders",
        type="enum",
        default=lambda: business_config.NUDGE_REGISTRATION_CLOSED_MODE,
        label="Closed sign-up reminder",
        description="One message to a customer whose sign-up in the bot closed unfinished, once they have been quiet "
        "for the idle time set below. Off sends nothing. Dry run lists who would get it on the Onboarding reminders "
        "page without messaging anyone. On sends it.",
        choices=business_config.REMINDER_MODES,
        services=_NUDGE_SERVICES,
        warning="On sends messages to real customers. The line about service reminders should be live on the "
        "privacy page first.",
    ),
    SettingDef(
        key="NUDGE_ADDRESS_MODE",
        group="engagement",
        section="onboarding_reminders",
        type="enum",
        default=lambda: business_config.NUDGE_ADDRESS_MODE,
        label="No-address reminder",
        description="Up to two reminders, at the reminder times set below, to a signed-up customer who has not saved "
        "a delivery address. Off sends nothing. Dry run lists who would get them on the Onboarding reminders page "
        "without messaging anyone. On sends them by Telegram or email.",
        choices=business_config.REMINDER_MODES,
        services=_NUDGE_SERVICES,
        warning="On sends messages to real customers. The line about service reminders should be live on the "
        "privacy page first.",
    ),
    SettingDef(
        key="NUDGE_CART_MODE",
        group="engagement",
        section="onboarding_reminders",
        type="enum",
        default=lambda: business_config.NUDGE_CART_MODE,
        label="Unfinished checkout reminder",
        description="Up to two reminders, at the reminder times set below, to a customer who started checkout but "
        "placed no order. Off sends nothing. Dry run lists who would get them on the Onboarding reminders page without "
        "messaging anyone. On sends them by Telegram or email.",
        choices=business_config.REMINDER_MODES,
        services=_NUDGE_SERVICES,
        warning="On sends messages to real customers. The line about service reminders should be live on the "
        "privacy page first.",
    ),
    SettingDef(
        key="NUDGE_CART_MAX_AGE_HOURS",
        group="engagement",
        section="onboarding_reminders",
        type="int",
        default=lambda: business_config.NUDGE_CART_MAX_AGE_HOURS,
        label="Oldest cart to remind about",
        description="A cart left unchanged for longer than this gets no checkout reminder.",
        unit="hours",
        max=720,
        validate=_nudge_rule("NUDGE_CART_MAX_AGE_HOURS"),
        services=_NUDGE_SERVICES,
    ),
    SettingDef(
        key="NUDGE_HOLDOUT_PERCENT",
        group="engagement",
        section="onboarding_reminders",
        type="int",
        default=lambda: business_config.NUDGE_HOLDOUT_PERCENT,
        label="Customers held back",
        description="Share of customers who get no address or checkout reminder, so the Onboarding reminders page "
        "can compare them with those who do. 0 holds nobody back.",
        unit="%",
        validate=_nudge_rule("NUDGE_HOLDOUT_PERCENT"),
        services=_NUDGE_SERVICES,
        warning="Each customer is decided once, at their first address or checkout reminder: a change applies only "
        "to customers not decided yet.",
    ),
    SettingDef(
        key="NUDGE_HOLDOUT_UNTIL",
        group="engagement",
        section="onboarding_reminders",
        type="str",
        default=lambda: business_config.NUDGE_HOLDOUT_UNTIL,
        label="Hold customers back until",
        description="Last day customers are held back, as YYYY-MM-DD (Tashkent date); after it everyone gets the "
        "reminders. Leave empty for no end date.",
        validate=_nudge_rule("NUDGE_HOLDOUT_UNTIL"),
        services=_NUDGE_SERVICES,
    ),
    SettingDef(
        key="REMINDER_LATER_FLOOR_HOURS",
        group="engagement",
        section="onboarding_reminders",
        type="int",
        default=lambda: 24,
        label="\"Later\" waits at least",
        description="After a customer taps \"Later\" on an address or checkout reminder, or on a sign-up reminder in "
        "the bot, the next reminder waits at least this long.",
        unit="hours",
        min=1,
        max=168,
        services=("business_app", "telegram_bot"),
    ),
    SettingDef(
        key="NUDGE_TOUCH_OFFSETS_HOURS",
        group="engagement",
        section="onboarding_reminders",
        type="int_list",
        default=lambda: [24, 72],
        label="Address and checkout reminder times",
        description="Hours after the customer stopped that the first and the second address or checkout reminder "
        "fall due, for example 24, 72. One or two numbers, rising; one number sends a single reminder. A time that "
        "falls outside 09:00-18:00 moves to the next 09:00.",
        unit="hours",
        min=1,
        max=720,
        validate=_touch_offsets_rule,
        services=_NUDGE_SERVICES,
        warning="Applies to reminders not sent yet: a customer's next reminder is timed when the previous one goes.",
    ),
    SettingDef(
        key="NUDGE_REGISTRATION_CLOSED_IDLE_HOURS",
        group="engagement",
        section="onboarding_reminders",
        type="int",
        default=lambda: 72,
        label="Closed sign-up reminder after",
        description="Hours a customer with an unfinished sign-up must have been quiet in the bot before the closed "
        "sign-up reminder goes to them.",
        unit="hours",
        min=1,
        max=720,
        services=_NUDGE_SERVICES,
    ),
    SettingDef(
        key="NUDGE_SPACING_HOURS",
        group="engagement",
        section="onboarding_reminders",
        type="int",
        default=lambda: 24,
        label="Minimum gap between reminders to one customer",
        description="A sign-up, address or checkout reminder never goes to a customer sooner than this after any "
        "other one of them; it waits instead.",
        unit="hours",
        min=1,
        max=168,
        services=_NUDGE_SERVICES,
    ),
    SettingDef(
        key="NUDGE_ACTIVE_NOW_MINUTES",
        group="engagement",
        section="onboarding_reminders",
        type="int",
        default=lambda: 10,
        label="Wait while the customer is in the bot",
        description="A customer who used the bot within this many minutes is in it right now: their reminder waits "
        "until they have been quiet this long. 0 never waits.",
        unit="min",
        min=0,
        max=240,
        services=_NUDGE_SERVICES,
    ),
    SettingDef(
        key="NUDGE_REASON_RETENTION_DAYS",
        group="engagement",
        section="onboarding_reminders",
        type="int",
        default=lambda: 365,
        label="Keep \"What stopped you?\" answers for",
        description="Answers customers give to \"What stopped you?\" are deleted once they are older than this, "
        "by a daily clean-up. The other reminder history is kept.",
        unit="days",
        min=30,
        max=1825,
        services=("celery_worker",),
        warning="A shorter period deletes the older answers at the next daily clean-up; they cannot be restored.",
    ),
    # ── Reminders inside the customer bot: an unfinished sign-up or address form ──
    SettingDef(
        key="REGISTRATION_REMINDER_MODE",
        group="engagement",
        section="reminders_in_the_bot",
        type="enum",
        default=lambda: business_config.REGISTRATION_REMINDER_MODE,
        label="Sign-up reminders in the bot",
        description="Remind a customer who stopped partway through signing up in the bot, at the hours below. Off "
        "sends no reminders; the unfinished sign-up still closes quietly at the form-close time.",
        choices=business_config.ON_OFF_MODES,
        services=("telegram_bot",),
    ),
    SettingDef(
        key="ADDRESS_REMINDER_MODE",
        group="engagement",
        section="reminders_in_the_bot",
        type="enum",
        default=lambda: "on",
        label="Address form reminders in the bot",
        description="Remind a customer who stopped partway through adding an address in the bot, at the hours below. "
        "Off sends no reminders; the unfinished form still closes quietly at the form-close time.",
        choices=business_config.ON_OFF_MODES,
        services=("telegram_bot",),
    ),
    SettingDef(
        key="ADDRESS_REMINDER_OFFSETS_HOURS",
        group="engagement",
        section="reminders_in_the_bot",
        type="int_list",
        default=lambda: business_config.ADDRESS_REMINDER_OFFSETS_HOURS,
        label="Reminder times",
        description="Hours after the customer's last answer that each reminder falls due, in the bot's address form "
        "and sign-up, for example 3, 24, 48. One number per reminder, rising, at most 5; empty sends none.",
        unit="hours",
        min=0,
        max=720,
        validate=_ladder_rule,
        depends_on=_others(_LADDER_KEYS, "ADDRESS_REMINDER_OFFSETS_HOURS"),
        services=("telegram_bot", "business_app", "celery_worker"),
    ),
    SettingDef(
        key="ADDRESS_FORM_CLOSE_HOURS",
        group="engagement",
        section="reminders_in_the_bot",
        type="int",
        default=lambda: business_config.ADDRESS_FORM_CLOSE_HOURS,
        label="Close an unfinished form after",
        description="Hours after the customer's last answer that an unfinished address form or sign-up closes "
        "quietly, once every reminder has gone. Must be later than the last reminder time.",
        unit="hours",
        min=1,
        max=720,
        validate=_ladder_rule,
        depends_on=_others(_LADDER_KEYS, "ADDRESS_FORM_CLOSE_HOURS"),
        services=("telegram_bot", "business_app", "celery_worker"),
    ),
    SettingDef(
        key="ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS",
        group="engagement",
        section="reminders_in_the_bot",
        type="int",
        default=lambda: business_config.ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS,
        label="Time to answer the last reminder",
        description="The form never closes sooner than this after the last reminder was sent, so the customer has "
        "time to answer it.",
        unit="hours",
        min=1,
        max=168,
        services=("telegram_bot", "business_app", "celery_worker"),
    ),
    SettingDef(
        key="ADDRESS_REMINDER_MIN_GAP_HOURS",
        group="engagement",
        section="reminders_in_the_bot",
        type="int",
        default=lambda: business_config.ADDRESS_REMINDER_MIN_GAP_HOURS,
        label="Minimum gap between reminders",
        description="Two reminders are never sent closer together than this, even when one was held back for the "
        "night. At most the smallest step between the reminder times.",
        unit="hours",
        min=0,
        max=72,
        validate=_ladder_rule,
        depends_on=_others(_LADDER_KEYS, "ADDRESS_REMINDER_MIN_GAP_HOURS"),
        services=("telegram_bot",),
    ),
    # ── When the bot may send those reminders (Tashkent time) ──
    SettingDef(
        key="ADDRESS_REMINDER_WINDOW_START",
        group="engagement",
        section="reminder_hours_in_the_bot",
        type="time_hhmm",
        default=lambda: business_config.ADDRESS_REMINDER_WINDOW_START,
        label="Send reminders from",
        description="The bot's sign-up and address reminders go out only from this time (Tashkent).",
        validate=_window_rule,
        depends_on=_others(_WINDOW_KEYS, "ADDRESS_REMINDER_WINDOW_START"),
        services=("telegram_bot",),
    ),
    SettingDef(
        key="ADDRESS_REMINDER_WINDOW_END",
        group="engagement",
        section="reminder_hours_in_the_bot",
        type="time_hhmm",
        default=lambda: business_config.ADDRESS_REMINDER_WINDOW_END,
        label="Send reminders until",
        description="...and only before this time (Tashkent); a reminder is never sent at or after it.",
        validate=_window_rule,
        depends_on=_others(_WINDOW_KEYS, "ADDRESS_REMINDER_WINDOW_END"),
        services=("telegram_bot",),
    ),
    SettingDef(
        key="ADDRESS_REMINDER_NIGHT_SEND",
        group="engagement",
        section="reminder_hours_in_the_bot",
        type="time_hhmm",
        default=lambda: business_config.ADDRESS_REMINDER_NIGHT_SEND,
        label="Night-time reminders go at",
        description="A reminder that falls due outside those hours is sent at this time instead (the next morning "
        "for one due late in the evening). Must fall inside the hours.",
        validate=_window_rule,
        depends_on=_others(_WINDOW_KEYS, "ADDRESS_REMINDER_NIGHT_SEND"),
        services=("telegram_bot",),
    ),
    # ── Customer segments in the analytics reports ──
    SettingDef(
        key="CUSTOMER_SEGMENT_HIGH_VALUE_UZS",
        group="engagement",
        section="customer_segments",
        type="int",
        default=lambda: business_config.CUSTOMER_SEGMENT_HIGH_VALUE_UZS,
        label="High-value customer from",
        description="A customer whose orders within a report's date range add up to at least this much counts as "
        "high-value in the daily and weekly business reports.",
        unit="UZS",
        min=1,
        validate=_segment_rule,
        depends_on=("CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS",),
        services=("business_app", "celery_worker"),
    ),
    SettingDef(
        key="CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS",
        group="engagement",
        section="customer_segments",
        type="int",
        default=lambda: business_config.CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS,
        label="Medium-value customer from",
        description="A customer whose orders within a report's date range add up to at least this much, but less "
        "than the high-value threshold, counts as medium-value; below it, low-value. Must be less than the "
        "high-value threshold.",
        unit="UZS",
        min=0,
        validate=_segment_rule,
        depends_on=("CUSTOMER_SEGMENT_HIGH_VALUE_UZS",),
        services=("business_app", "celery_worker"),
    ),
    # ── Loyalty rules that are not on the Loyalty programs page ──
    SettingDef(
        key="LOYALTY_TIER_QUALIFYING_WINDOW_DAYS",
        group="engagement",
        section="loyalty",
        type="int",
        default=lambda: 365,
        label="Tier window",
        description="AquaCoins earned within this many days count toward a customer's loyalty tier, and a tier "
        "reached is kept for this long. The website's loyalty guide, the customer's loyalty page and the customer "
        "bot's loyalty screen show this period.",
        unit="days",
        min=30,
        max=730,
        services=("business_app", "celery_worker"),
        warning="A change applies at each customer's next tier check: a shorter window can move customers down once "
        "their tier lock ends.",
    ),
    SettingDef(
        key="LOYALTY_REFEREE_BONUS_PERCENT",
        group="engagement",
        section="loyalty",
        type="int",
        default=lambda: 50,
        label="New customer's share of the referral bonus",
        description="A customer who joins through a referral link gets this share of the referral bonus set on the "
        "Loyalty programs page, rounded down; the customer who invited them gets the full bonus. The loyalty guide "
        "shows the result.",
        unit="%",
        min=0,
        max=100,
        services=("business_app", "celery_worker"),
    ),
    SettingDef(
        key="LOYALTY_POINTS_EXPIRING_SOON_DAYS",
        group="engagement",
        section="loyalty",
        type="int",
        default=lambda: 7,
        label="\"AquaCoins expire soon\" notice window",
        description="How many days before AquaCoins expire the customer is told. Each batch of coins (those that "
        "expire on the same day) gets one notice, sent when it enters this window, with the real number of days "
        "left.",
        unit="days",
        min=1,
        max=60,
        services=("celery_worker",),
    ),
    SettingDef(
        key="LOYALTY_GUIDE_EXAMPLE_SPEND_UZS",
        group="engagement",
        section="loyalty",
        type="int",
        default=lambda: 50000,
        label="Loyalty guide example purchase",
        description="The purchase amount the website's loyalty guide uses for its worked example of how many "
        "AquaCoins an order earns.",
        unit="UZS",
        min=1000,
        max=10000000,
        services=("business_app",),
    ),
    # ── Notification campaigns (Notifications page) ──
    SettingDef(
        key="NOTIFICATION_CAMPAIGN_NEW_CUSTOMER_DAYS",
        group="engagement",
        section="notification_campaigns",
        type="int",
        default=lambda: 30,
        label="\"New customers\" audience",
        description="A campaign sent to \"New customers\" reaches customers who signed up within this many days "
        "before it is queued.",
        unit="days",
        min=1,
        max=365,
        services=("business_app", "celery_worker"),
    ),
    # ── Bulk notification sends (the admin bulk-send API) ──
    SettingDef(
        key="NOTIFICATION_BULK_BATCH_SIZE",
        group="engagement",
        section="bulk_notifications",
        type="int",
        default=lambda: 50,
        label="Bulk send batch size",
        description="A bulk notification send goes out in batches of this many customers, with a pause between "
        "batches so the email and Telegram services are not flooded.",
        unit="customers",
        min=10,
        max=1000,
        services=("celery_worker",),
        # Saving the recipient cap (Security) alone re-runs it too.
        validate=_bulk_pause_rule,
        depends_on=_others(_BULK_KEYS, "NOTIFICATION_BULK_BATCH_SIZE"),
    ),
    SettingDef(
        key="NOTIFICATION_BULK_BATCH_PAUSE_SECONDS",
        group="engagement",
        section="bulk_notifications",
        type="float",
        default=lambda: 1.0,
        label="Pause between bulk send batches",
        description="Seconds a bulk notification send waits between two batches. 0 sends without pausing.",
        unit="seconds",
        min=0,
        max=5,
        services=("celery_worker",),
        validate=_bulk_pause_rule,
        depends_on=_others(_BULK_KEYS, "NOTIFICATION_BULK_BATCH_PAUSE_SECONDS"),
    ),
]
