"""Settings group `bots` (spec 2026-12-13 §8). See `shared/settings/registry.py` for how to add a def.

A def whose value an env var could set before the Settings page keeps reading it as its default (`_env`): every
service loads the same `.env` (docker-compose `env_file`), so the page shows the value the bots run with today.
"""

from typing import List

# The env reader `shared/business_config.py` uses for bot-imported knobs: unset/blank -> the fallback, an unparsable
# value -> logged and the fallback (never a crash at start).
from shared.business_config import _lenient as _env
from shared.business_config import last_reminder_hold_hours
from shared.settings.types import SettingDef

_BOTS = "bots"
_BOTH_BOTS = ("telegram_bot", "staff_bot")
_CUSTOMER_BOT = ("telegram_bot",)
_LANGUAGES = ("uz", "ru", "en")


def _env_language(raw: str) -> str:
    language = raw.lower()
    if language not in _LANGUAGES:
        raise ValueError(f"not one of {_LANGUAGES}")
    return language


_HOUR = 3600
_DAY = 24 * _HOUR


def _sign_up_backstop_rule(value, effective):
    """The sign-up backstop sits between the reminder ladder's close and the life of the flow's saved answers.

    * At most `USER_DATA_TTL_SECONDS`: a sign-up left open longer than its saved answers would resume with none.
    * At least the latest the bot's reminder ladder closes an untouched sign-up (`reminder_ladder.next_action`):
      `ADDRESS_FORM_CLOSE_HOURS` after the last answer, and never sooner than `ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS`
      after the last reminder was SENT. That reminder falls due at the last of `ADDRESS_REMINDER_OFFSETS_HOURS` but
      can go out up to a day later (held back to the reminder hours) or `REMINDER_LATER_FLOOR_HOURS` later (a "Later"
      tap), whichever is longer (`business_config.last_reminder_hold_hours`), plus one sweep, and the close is acted
      on at the next sweep (`REMINDER_LADDER_SWEEP_INTERVAL_SECONDS`): so the backstop does not cut the ladder short.
      It covers one night hold-back; reminder hours narrowed to an hour or two, with a large minimum gap, can stack a
      second.

    Via `depends_on`, a save of any of those keys alone (on this page or the engagement group's) runs it too.
    """
    data_life = effective["USER_DATA_TTL_SECONDS"]
    if value > data_life:
        return (
            f"Must be at most the life of a customer's saved flow answers ({data_life} seconds), or a sign-up "
            "could resume without its answers"
        )
    offsets = list(effective["ADDRESS_REMINDER_OFFSETS_HOURS"])
    close_hours = effective["ADDRESS_FORM_CLOSE_HOURS"]
    sweeps = 1  # the close is acted on at the next sweep
    if offsets:
        last_sent_hours = offsets[-1] + last_reminder_hold_hours(effective["REMINDER_LATER_FLOOR_HOURS"])
        close_hours = max(close_hours, last_sent_hours + effective["ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS"])
        sweeps = 2  # ...and the last reminder at the sweep after it fell due
    lowest = close_hours * _HOUR + sweeps * effective["REMINDER_LADDER_SWEEP_INTERVAL_SECONDS"]
    if value < lowest:
        return (
            f"Must be at least {lowest} seconds (about {round(lowest / _HOUR)} hours), the latest the bot's reminders "
            "can close an unfinished sign-up (its last reminder held back overnight, plus the reminder checks), or "
            "the sign-up would end before its reminders do"
        )
    return None


def _phone_flow_rule(value, effective):
    """The phone verification flow outlives its code (`OTP_EXPIRY_SECONDS`, what `phone_code_expired` reads). Via
    `depends_on`, a save of the code life alone runs it too."""
    code_life = effective["OTP_EXPIRY_SECONDS"]
    if value < code_life:
        return (
            f"Must be at least the verification code life ({code_life} seconds), so the flow never ends while its "
            "code is still valid"
        )
    return None


def _subscription_creation_rule(value, effective):
    """A new subscription's basket outlives an item flow inside it (flow_exit.SUBSCRIPTION_FLOW_KEYS). Via
    `depends_on`, a save of `ITEM_MANAGEMENT_TIMEOUT_S` alone runs it too."""
    item_flow = effective["ITEM_MANAGEMENT_TIMEOUT_S"]
    if value < item_flow:
        return (
            f"Must be at least the subscription item time ({item_flow} seconds), so the new subscription's basket "
            "outlives the product step inside it"
        )
    return None


# Telegram puts at most 8 buttons in one keyboard row; each quick-pick list below is one row (or two, split 3 + rest).
_MAX_BUTTONS_PER_ROW = 8


def _quick_pick_rule(value, effective):
    """The product quantity screen's quick picks sit in one keyboard row (`ProductKeyboards.quantity_selector`)."""
    if not 1 <= len(value) <= _MAX_BUTTONS_PER_ROW:
        return f"Give 1 to {_MAX_BUTTONS_PER_ROW} numbers: they share one row of buttons"
    if len(set(value)) != len(value):
        return "Each number may appear only once"
    return None


def _subscription_ladder_rule(value, effective):
    """The subscription quantity buttons (`SubscriptionKeyboards.quantity_selector`): the product's minimum first (a
    line below it is one every billing refuses, prod subscription 8), rising, and every button orderable for a product
    whose minimum is 1, since a subscription line above `MAX_QUANTITY_PER_ITEM` is one each billing's order refuses.
    Via `depends_on`, a save of that cap alone runs it too."""
    if not 2 <= len(value) <= _MAX_BUTTONS_PER_ROW:
        return f"Give 2 to {_MAX_BUTTONS_PER_ROW} numbers"
    if value[0] != 0:
        return "The first number must be 0, so the first button is the product's minimum order quantity"
    if any(later <= earlier for earlier, later in zip(value, value[1:])):
        return "The numbers must rise, each one larger than the one before"
    cap = effective["MAX_QUANTITY_PER_ITEM"]
    if value[-1] + 1 > cap:
        return (
            f"The largest step must be below the maximum quantity of one product ({cap}), or a subscription made with "
            "that button would be refused at every delivery"
        )
    return None


_STAFF_BOT = ("staff_bot",)


def _staff_flow_marker_rule(value, effective):
    """A driver's mid-flow marker (`staff_bot.utils.flow_state.mark_active`, which holds pool suggestions back) outlives
    the flow it mirrors: every staff ConversationHandler ends after `STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS` idle. Via
    `depends_on`, a save of that timeout alone runs it too."""
    flow_timeout = effective["STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS"]
    if value < flow_timeout:
        return (
            f"Must be at least the staff bot's flow timeout ({flow_timeout} seconds), or a driver still inside a "
            "flow could get a pool suggestion in the middle of it"
        )
    return None


DEFS: List[SettingDef] = [
    # ── Connection to the backend ───────────────────────────────────────
    SettingDef(
        key="BUSINESS_API_MAX_RETRIES",
        group=_BOTS,
        section="backend_connection",
        type="int",
        default=lambda: _env("BUSINESS_API_MAX_RETRIES", 3, int),
        label="Bot retries of a failed backend call",
        description="How many times the bots try a call to the backend again after the first try fails with a "
        "connection error or a timeout (3: up to 4 tries in all). 0 means no retry. Both bots count the same way. A "
        "call that may already have been applied (an order, a payment) is never repeated.",
        min=0,
        max=5,
        services=_BOTH_BOTS,
    ),
    SettingDef(
        key="BUSINESS_API_RETRY_DELAY_SECONDS",
        group=_BOTS,
        section="backend_connection",
        type="float",
        default=lambda: 1.0,
        label="Pause before a bot retries a backend call",
        description="The pause before the bots try a failed backend call again. It grows with each try: before "
        "the third try it is twice as long, before the fourth three times. A longer pause makes the customer or "
        "driver wait longer for an answer.",
        unit="seconds",
        min=0,
        max=10,
        services=_BOTH_BOTS,
    ),
    SettingDef(
        key="BOT_API_CIRCUIT_BREAKER_FAILURES",
        group=_BOTS,
        section="backend_connection",
        type="int",
        default=lambda: 5,
        label="Failed backend calls before the bots pause calling",
        description="After this many failed backend calls in a row, a bot stops calling the backend for a while "
        "and answers at once that the service is unavailable, instead of making every customer or driver wait for "
        "a timeout.",
        unit="requests",
        min=1,
        max=50,
        services=_BOTH_BOTS,
    ),
    SettingDef(
        key="BOT_API_CIRCUIT_BREAKER_RECOVERY_SECONDS",
        group=_BOTS,
        section="backend_connection",
        type="float",
        default=lambda: 30.0,
        label="Bot pause after repeated backend failures",
        description="How long a bot stops calling the backend after the failures above. Then it tries one call; "
        "if it works, calls resume normally.",
        unit="seconds",
        min=5,
        max=600,
        services=_BOTH_BOTS,
    ),
    SettingDef(
        key="TELEGRAM_USER_CACHE_SECONDS",
        group=_BOTS,
        section="backend_connection",
        type="int",
        default=lambda: 300,
        label="Customer profile reuse time",
        description="How long the customer bot reuses a customer's profile before reading it from the backend "
        "again. A change made elsewhere (on the website or by an admin) can take this long to show in the bot. "
        "0 reads it every time.",
        unit="seconds",
        min=0,
        max=3600,
        services=_CUSTOMER_BOT,
    ),
    # ── Flood limits (customer bot) ─────────────────────────────────────
    # The limits' kill switch (TELEGRAM_RATE_LIMIT_ENABLED) and Redis-down mode (TELEGRAM_RATE_LIMIT_FAIL_MODE) stay
    # in the env (telegram_bot/config.py), like the backend's RATELIMIT_ENABLED: docs/settings_exclusions.md §2.3.
    SettingDef(
        key="TELEGRAM_RATE_LIMIT_REQUESTS",
        group=_BOTS,
        section="rate_limits",
        type="int",
        default=lambda: _env("TELEGRAM_RATE_LIMIT_REQUESTS", 30, int),
        label="Messages allowed per customer per window",
        description="How many messages and taps one customer may send to the customer bot within the window "
        "below before the bot stops answering them for a while.",
        unit="requests",
        min=1,
        max=1000,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="TELEGRAM_RATE_LIMIT_WINDOW",
        group=_BOTS,
        section="rate_limits",
        type="int",
        default=lambda: _env("TELEGRAM_RATE_LIMIT_WINDOW", 60, int),
        label="Message limit window",
        description="The rolling time span the message limit above counts over.",
        unit="seconds",
        min=1,
        max=3600,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="TELEGRAM_OTP_RATE_LIMIT_REQUESTS",
        group=_BOTS,
        section="rate_limits",
        type="int",
        default=lambda: 3,
        label="SMS codes a customer may request in the bot",
        description="How many phone verification codes one customer may ask the customer bot for within the code "
        "window below. More requests are refused until the window has passed.",
        unit="requests",
        min=1,
        max=20,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="TELEGRAM_OTP_RATE_LIMIT_WINDOW",
        group=_BOTS,
        section="rate_limits",
        type="int",
        default=lambda: 300,
        label="SMS code limit window",
        description="The rolling time span the SMS code limit above counts over.",
        unit="seconds",
        min=60,
        max=86400,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="TELEGRAM_RATE_LIMIT_REDIS_RETRY_SECONDS",
        group=_BOTS,
        section="rate_limits",
        type="int",
        default=lambda: _env("TELEGRAM_RATE_LIMIT_REDIS_RETRY_SECONDS", 30, lambda raw: max(5, int(raw))),
        label="Pause between Redis reconnect tries",
        description="After the limits above lose their connection to Redis, how long the customer bot waits "
        "before trying to connect again.",
        unit="seconds",
        min=5,
        max=600,
        services=_CUSTOMER_BOT,
    ),
    # ── Languages ───────────────────────────────────────────────────────
    SettingDef(
        key="FALLBACK_LANGUAGE",
        group=_BOTS,
        section="languages",
        type="enum",
        choices=_LANGUAGES,
        default=lambda: _env("FALLBACK_LANGUAGE", "en", _env_language),
        label="Bot fallback language",
        description="The language both bots show a text in when it has no translation in the customer's or staff "
        "member's own language. A text missing in this language too shows as a "
        "readable form of its key.",
        services=_BOTH_BOTS,
    ),
    # ── Customer bot flows: how long an unfinished step waits ───────────
    SettingDef(
        key="REGISTRATION_BACKSTOP_S",
        group=_BOTS,
        section="customer_bot_flows",
        type="int",
        default=lambda: 7 * _DAY,
        label="Sign-up idle limit",
        description="An unfinished sign-up in the customer bot ends after this long without an answer from the "
        "customer. Its reminders normally close it sooner; this only ends one they never closed. At least the latest "
        "time the reminders can close a sign-up (with a day's margin for a last reminder held back overnight), at "
        "most the life of the saved answers. Takes effect when the customer bot "
        "restarts.",
        unit="seconds",
        min=_DAY,
        max=30 * _DAY,
        apply="restart",
        restart_services=_CUSTOMER_BOT,
        services=_CUSTOMER_BOT,
        validate=_sign_up_backstop_rule,
        depends_on=(
            "USER_DATA_TTL_SECONDS",
            "ADDRESS_REMINDER_OFFSETS_HOURS",
            "ADDRESS_FORM_CLOSE_HOURS",
            "ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS",
            "REMINDER_LADDER_SWEEP_INTERVAL_SECONDS",
            "REMINDER_LATER_FLOOR_HOURS",
        ),
    ),
    SettingDef(
        key="WEB_LINK_CARD_TIMEOUT_S",
        group=_BOTS,
        section="customer_bot_flows",
        type="int",
        default=lambda: 10 * 60,
        label="Website account link confirmation life",
        description="How long the bot's 'Connect this Telegram to your website account?' card (shown after the "
        "customer taps the Telegram button in My account on the website) waits for Yes or Cancel. After that the "
        "link is dropped and the customer must tap the website button again. Takes effect when the customer bot "
        "restarts.",
        unit="seconds",
        min=60,
        max=_DAY,
        apply="restart",
        restart_services=_CUSTOMER_BOT,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="PHONE_VERIFICATION_TIMEOUT_S",
        group=_BOTS,
        section="customer_bot_flows",
        type="int",
        default=lambda: 15 * 60,
        label="Phone verification idle limit",
        description="A customer verifying or changing a phone number in the bot who sends nothing for this long "
        "leaves the step and gets the menu back. At least the verification code life. Takes effect when the "
        "customer bot restarts, while the code life applies at once: when you raise both, restart the customer bot "
        "right after saving.",
        unit="seconds",
        min=300,
        max=_DAY,
        apply="restart",
        restart_services=_CUSTOMER_BOT,
        services=_CUSTOMER_BOT,
        validate=_phone_flow_rule,
        depends_on=("OTP_EXPIRY_SECONDS",),
    ),
    SettingDef(
        key="SUBSCRIPTION_CREATION_TIMEOUT_S",
        group=_BOTS,
        section="customer_bot_flows",
        type="int",
        default=lambda: 60 * 60,
        label="New subscription idle limit",
        description="A customer setting up a subscription in the bot who sends nothing for this long loses the "
        "unfinished subscription and gets the menu back. At least the subscription item time. Takes effect when "
        "the customer bot restarts.",
        unit="seconds",
        min=300,
        max=_DAY,
        apply="restart",
        restart_services=_CUSTOMER_BOT,
        services=_CUSTOMER_BOT,
        validate=_subscription_creation_rule,
        depends_on=("ITEM_MANAGEMENT_TIMEOUT_S",),
    ),
    SettingDef(
        key="ITEM_MANAGEMENT_TIMEOUT_S",
        group=_BOTS,
        section="customer_bot_flows",
        type="int",
        default=lambda: 30 * 60,
        label="Subscription item idle limit",
        description="A customer adding a product to a subscription in the bot who sends nothing for this long "
        "leaves the step and gets the menu back. At most the new subscription time. Takes effect when the customer "
        "bot restarts.",
        unit="seconds",
        min=300,
        max=_DAY,
        apply="restart",
        restart_services=_CUSTOMER_BOT,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="UPDATE_ITEM_TIMEOUT_S",
        group=_BOTS,
        section="customer_bot_flows",
        type="int",
        default=lambda: 30 * 60,
        label="Subscription item change idle limit",
        description="A customer changing the quantity of a product in a subscription in the bot who sends nothing "
        "for this long leaves the step and gets the menu back. Takes effect when the customer bot restarts.",
        unit="seconds",
        min=300,
        max=_DAY,
        apply="restart",
        restart_services=_CUSTOMER_BOT,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="USER_DATA_TTL_SECONDS",
        group=_BOTS,
        section="customer_bot_flows",
        type="int",
        default=lambda: 7 * _DAY,
        label="Life of a customer's saved flow answers",
        description="How long the customer bot keeps the answers of a customer's unfinished steps (sign-up, an "
        "address, a subscription), so they survive a bot restart. Each new answer starts the time again. At least "
        "the sign-up idle limit. Takes effect when the customer bot restarts, together with that limit.",
        unit="seconds",
        min=_DAY,
        max=30 * _DAY,
        apply="restart",
        restart_services=_CUSTOMER_BOT,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="QUANTITY_SCREEN_WINDOW_MINUTES",
        group=_BOTS,
        section="customer_bot_flows",
        type="int",
        default=lambda: 30,
        label="Typed quantity window",
        description="For this long after the bot shows a product's quantity screen, a number the customer types "
        "sets the quantity in the cart. After it, a typed number is treated as a message to support.",
        unit="min",
        min=1,
        max=1440,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="AWAITING_LOCATION_STALE_MINUTES",
        group=_BOTS,
        section="customer_bot_flows",
        type="int",
        default=lambda: 24 * 60,
        label="Location request life",
        description="How long the bot's request to share a location stays open. A location sent within this time "
        "adds or moves the address it was asked for; a later one is told the request expired, or goes to support.",
        unit="min",
        min=10,
        max=7 * 24 * 60,
        services=_CUSTOMER_BOT,
    ),
    # ── Reminder sweep of the customer bot ──────────────────────────────
    SettingDef(
        key="REMINDER_LADDER_SWEEP_INTERVAL_SECONDS",
        group=_BOTS,
        section="bot_reminder_sweep",
        type="int",
        default=lambda: 600,
        label="How often the bot checks unfinished forms",
        description="How often the customer bot looks through unfinished sign-ups and address forms for a reminder "
        "that is due or a form to close. A reminder can go out up to this late. Takes effect when the customer bot "
        "restarts.",
        unit="seconds",
        min=60,
        max=3600,
        apply="restart",
        restart_services=_CUSTOMER_BOT,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="REMINDER_LINE_FAILURES_TO_CLOSE",
        group=_BOTS,
        section="bot_reminder_sweep",
        type="int",
        default=lambda: 3,
        label="Failed reminder sends before the form closes",
        description="When Telegram refuses a reminder this many checks in a row (for a reason other than a blocked "
        "bot), the bot closes the unfinished sign-up or address form quietly, as for a customer who blocked it.",
        min=1,
        max=20,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="REMINDER_LADDER_REPORT_ATTEMPTS",
        group=_BOTS,
        section="bot_reminder_sweep",
        type="int",
        default=lambda: 3,
        label="Tries to report a reminder to the backend",
        description="How many times the customer bot tries to tell the backend that a reminder was sent or a form "
        "closed. A report that fails every try is dropped and logged.",
        min=1,
        max=10,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="REMINDER_LADDER_REPORT_RETRY_DELAY_S",
        group=_BOTS,
        section="bot_reminder_sweep",
        type="float",
        default=lambda: 2.0,
        label="Pause between reminder report tries",
        description="The pause before the customer bot tries a failed reminder report again.",
        unit="seconds",
        min=0,
        max=60,
        services=_CUSTOMER_BOT,
    ),
    # ── Customer bot screens: page sizes and quick-pick buttons ─────────
    SettingDef(
        key="TELEGRAM_ORDERS_PAGE_SIZE",
        group=_BOTS,
        section="customer_screens",
        type="int",
        default=lambda: 10,
        label="Orders per page in My orders",
        description="How many orders the customer bot's My orders screen lists on one page; the customer pages "
        "through the rest. A large number can make the message too long for Telegram.",
        unit="orders",
        min=1,
        max=20,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="TELEGRAM_PRODUCTS_PAGE_SIZE",
        group=_BOTS,
        section="customer_screens",
        type="int",
        default=lambda: 6,
        label="Products per catalogue page",
        description="How many products the customer bot's catalogue shows on one page; the customer pages through "
        "the rest.",
        unit="products",
        min=1,
        max=10,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="TELEGRAM_SUBSCRIPTION_HISTORY_PAGE_SIZE",
        group=_BOTS,
        section="customer_screens",
        type="int",
        default=lambda: 5,
        label="Orders per page in a subscription's history",
        description="How many of a subscription's orders (skipped dates among them) the customer bot lists on one "
        "page of the subscription's history.",
        unit="orders",
        min=1,
        max=20,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="TELEGRAM_LOYALTY_HISTORY_PAGE_SIZE",
        group=_BOTS,
        section="customer_screens",
        type="int",
        default=lambda: 10,
        label="Rows per page in the AquaCoins history",
        description="How many AquaCoins earned or spent the customer bot lists on one page of the Aqua Club "
        "history.",
        min=1,
        max=20,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="TELEGRAM_MAX_DISPLAYED_ADDRESSES",
        group=_BOTS,
        section="customer_screens",
        type="int",
        default=lambda: 5,
        label="Saved addresses shown in My addresses",
        description="How many of a customer's saved addresses the customer bot's My addresses screen lists as "
        "buttons. Addresses beyond this number are not shown there.",
        unit="addresses",
        min=1,
        max=20,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="TELEGRAM_QUANTITY_PRESET_OFFSETS",
        group=_BOTS,
        section="customer_screens",
        type="int_list",
        default=lambda: [3, 6, 10, 13, 18],
        label="Quick-pick quantity buttons",
        description="The quick-pick buttons on the customer bot's quantity screen, as steps above the product's "
        "minimum order quantity: with 3, 6, 10 and a minimum of 2 the buttons read 5, 8, 12. A button above what "
        "the customer may order (stock, the maximum quantity of one product) is not shown. 1 to 8 numbers.",
        min=1,
        max=999,
        validate=_quick_pick_rule,
        services=_CUSTOMER_BOT,
    ),
    SettingDef(
        key="TELEGRAM_SUBSCRIPTION_QUANTITY_OFFSETS",
        group=_BOTS,
        section="customer_screens",
        type="int_list",
        default=lambda: [0, 1, 2, 3, 4, 9],
        label="Subscription quantity buttons",
        description="The quantity buttons when a customer adds a product to a subscription in the bot, as steps "
        "above the product's minimum order quantity: 0, 1, 2 with a minimum of 2 reads 2, 3, 4. Starts with 0 (the "
        "minimum itself), rising, 2 to 8 numbers, the largest below the maximum quantity of one product.",
        min=0,
        max=999,
        validate=_subscription_ladder_rule,
        depends_on=("MAX_QUANTITY_PER_ITEM",),
        services=_CUSTOMER_BOT,
    ),
    # ── Staff bot: flows, retries, slow updates, navigation ─────────────
    SettingDef(
        key="STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS",
        group=_BOTS,
        section="staff_bot",
        type="int",
        default=lambda: 300,
        label="Staff bot flow timeout",
        description="How long a staff bot flow (a bottle collection search, an operator's order, a sales visit "
        "step and every other step-by-step screen) waits for the staff member's next answer. Then the flow "
        "ends, the bot says so and hands back the main menu.",
        unit="seconds",
        min=60,
        max=3600,
        apply="restart",
        restart_services=_STAFF_BOT,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_ACTIVE_FLOW_TTL_SECONDS",
        group=_BOTS,
        section="staff_bot",
        type="int",
        default=lambda: 30 * 60,
        label="How long a driver counts as busy in a flow",
        description="While a driver is inside a flow, new pool suggestions wait and arrive when the flow ends. If a "
        "flow never says it ended (a crash), the driver counts as busy for at most this long. At least the staff bot "
        "flow timeout. Takes effect at once, while the flow timeout waits for the staff bot to restart: when you "
        "lower both, restart the staff bot right after saving.",
        unit="seconds",
        min=300,
        max=7200,
        validate=_staff_flow_marker_rule,
        depends_on=("STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS",),
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_POOL_SUGGESTION_TTL_SECONDS",
        group=_BOTS,
        section="staff_bot",
        type="int",
        default=lambda: 15 * 60,
        label="How long a held pool suggestion stays valid",
        description="A pool suggestion held back while the driver was in a flow is dropped after this long: by then "
        "another driver may already have the order.",
        unit="seconds",
        min=60,
        max=7200,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_POOL_SUGGESTION_QUEUE_MAX",
        group=_BOTS,
        section="staff_bot",
        type="int",
        default=lambda: 5,
        label="Held pool suggestions kept per driver",
        description="How many of the newest pool suggestions are kept for a driver who is inside a flow; older ones "
        "are dropped.",
        min=1,
        max=20,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_TELEGRAM_MAX_RETRIES",
        group=_BOTS,
        section="staff_bot",
        type="int",
        # One retry after the first try: the two tries in all the staff bot always made.
        default=lambda: 1,
        label="Staff bot retries of a message send",
        description="How many times the staff bot tries again to send a message or answer a button tap after the "
        "first try fails because Telegram does not answer (a network error). 0 means no retry.",
        min=0,
        max=4,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_TELEGRAM_RETRY_DELAY_SECONDS",
        group=_BOTS,
        section="staff_bot",
        type="float",
        default=lambda: 0.5,
        label="Pause before the staff bot tries a message again",
        description="The pause before the staff bot tries a failed send again. It grows with each try: before the "
        "third try it is twice as long.",
        unit="seconds",
        min=0,
        max=5,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_SLOW_UPDATE_SECONDS",
        group=_BOTS,
        section="staff_bot",
        type="float",
        default=lambda: _env("STAFF_BOT_SLOW_UPDATE_SECONDS", 3.0, float),
        label="Slow staff bot answer warning",
        description="A tap or message the staff bot takes longer than this to handle is logged as a warning "
        "(slow_update in the logs). Only changes logging, never what staff see.",
        unit="seconds",
        min=0.5,
        max=60,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_NAV_URL_MAX_STOPS",
        group=_BOTS,
        section="staff_bot",
        type="int",
        default=lambda: 5,
        label="Stops in the driver's navigation link",
        description="How many of the driver's next stops the multi-stop Yandex Maps link on the route card goes "
        "through. Stops without a map pin are skipped.",
        min=1,
        max=10,
        services=_STAFF_BOT,
    ),
    # ── Staff bot screens: page sizes and list lengths ──────────────────
    SettingDef(
        key="STAFF_BOT_COD_DEBTORS_PAGE_SIZE",
        group=_BOTS,
        section="staff_screens",
        type="int",
        default=lambda: 10,
        label="Debtors per page on the driver's cash screen",
        description="How many customers who owe cash on delivery the driver's cash screen lists on one page; the "
        "driver pages through the rest.",
        unit="customers",
        min=1,
        max=20,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_ORDER_POOL_PAGE_SIZE",
        group=_BOTS,
        section="staff_screens",
        type="int",
        default=lambda: 10,
        label="Orders per page in the order pool",
        description="How many unassigned orders the order pool lists on one page, for drivers and operators alike.",
        unit="orders",
        min=1,
        max=20,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_HISTORY_PAGE_SIZE",
        group=_BOTS,
        section="staff_screens",
        type="int",
        default=lambda: 10,
        label="Deliveries per page in a driver's history",
        description="How many finished deliveries the driver's history lists on one page.",
        unit="deliveries",
        min=1,
        max=20,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_REDISPATCH_LIST_LIMIT",
        group=_BOTS,
        section="staff_screens",
        type="int",
        default=lambda: 15,
        label="Deliveries shown on the operator's reassign list",
        description="How many deliveries the operator's reassign (redispatch) list shows as cards; the list says how "
        "many more there are. At most 25, the most the backend sends for this list.",
        unit="deliveries",
        min=1,
        max=25,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_CLIENT_LIST_LIMIT",
        group=_BOTS,
        section="staff_screens",
        type="int",
        default=lambda: 10,
        label="Clients shown in an operator's search",
        description="How many client cards an operator's client search shows; a last message says how many more it "
        "found. At most 20, the most the backend's client search returns.",
        unit="customers",
        min=1,
        max=20,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_RECENT_ORDERS_LIMIT",
        group=_BOTS,
        section="staff_screens",
        type="int",
        default=lambda: 15,
        label="Orders on the operator's recent orders screen",
        description="How many of the latest orders the operator's recent orders screen shows. At most 20, the most "
        "the backend sends for this screen.",
        unit="orders",
        min=1,
        max=20,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_BOTTLE_SEARCH_RESULTS_LIMIT",
        group=_BOTS,
        section="staff_screens",
        type="int",
        default=lambda: 10,
        label="Customers found by a bottle collection search",
        description="How many customers a driver's bottle collection search lists as buttons.",
        unit="customers",
        min=1,
        max=20,
        services=_STAFF_BOT,
    ),
    SettingDef(
        key="STAFF_BOT_INBOX_BUTTON_ROWS",
        group=_BOTS,
        section="staff_screens",
        type="int",
        default=lambda: 5,
        label="Transfers with buttons in a driver's inbox",
        description="How many pending bottle and van stock transfers get their answer buttons in a driver's inbox; "
        "one more row says how many others wait.",
        min=1,
        max=20,
        services=_STAFF_BOT,
    ),
]
