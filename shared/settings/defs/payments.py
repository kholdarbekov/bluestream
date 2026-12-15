"""Settings group `payments` (spec 2026-12-13 §8). See `shared/settings/registry.py` for how to add a def.

Gateway identities (merchant/service ids), endpoints and API paths stay in the environment: a wrong value breaks every
payment, so they are integration credentials, not settings. The marking-code pool lives on the Marking codes page
(`MarkingCodeTaskConfig`), linked from the group header. Payment-time Tax Committee utilisation (on/off and the wait
after it) stays on env TAX_COMMITTEE_UTILISATION_* as before, pending the owner's choice of one source with that page.
"""

from typing import Any, List, Mapping, Optional

from shared import business_config
from shared.settings.types import FLASK_CONFIG, SettingDef
from shared.settings.validators import payment_callback_address_list

_BACKEND = ("business_app", "celery_worker")


def _backoff_within_max(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    if value > effective["CLICK_MERCHANT_API_BACKOFF_MAX_SECONDS"]:
        return "Must not be longer than the longest wait between retries"
    return None


def _nonce_outlives_tolerance(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    # The gap is accepted both ways (`abs(now - timestamp)`), so a callback dated ahead of the server clock stays
    # acceptable for up to twice the gap after it first arrives: the memory must cover all of it.
    if value < 2 * effective["WEBHOOK_TIMESTAMP_TOLERANCE"]:
        return "Must be at least twice the accepted clock gap, or a replayed callback gets through"
    return None


# A Click merchant API call (all tries and the waits between them) must end well inside the payment Celery tasks'
# soft time limit (270 s, business_app/tasks/payment_tasks.py), or a Click slowdown kills the task mid-run.
CLICK_CALL_BUDGET_SECONDS = 240
# The retry wait carries up to 25% random extra (`request_with_retry`).
_RETRY_JITTER = 1.25


def _click_call_within_task_limit(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    retries = effective["CLICK_MERCHANT_API_MAX_RETRIES"]
    longest = value * (retries + 1) + retries * effective["CLICK_MERCHANT_API_BACKOFF_MAX_SECONDS"] * _RETRY_JITTER
    if longest > CLICK_CALL_BUDGET_SECONDS:
        return (
            f"Too long with the retries and waits below: one Click call could take {round(longest)} s, and "
            f"it must end within {CLICK_CALL_BUDGET_SECONDS} s"
        )
    return None


def _stale_after_ofd_retry(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    # A receipt waiting for its scheduled OFD re-ask is untouched until then: a shorter staleness re-sends it early.
    if value * 60 <= effective["CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS"]:
        return "Must be longer than the wait before asking again for the fiscal receipt"
    return None


def _escalation_not_below_warning(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    if value < effective["COD_CASH_WARNING_THRESHOLD_UZS"]:
        return "Must not be lower than the cash-on-hand warning amount"
    return None


_IP_LIST_WARNING = "A wrong address refuses the gateway's real callbacks, so paid orders stay unpaid until it is fixed."

DEFS: List[SettingDef] = [
    # ── Timeouts ──────────────────────────────────────────────────────────
    SettingDef(
        key="PAYMENT_RECONCILE_AFTER_MINUTES",
        group="payments",
        section="timeouts",
        type="int",
        default=FLASK_CONFIG,
        label="Check unconfirmed payments after",
        description="How old a payment still waiting for confirmation must be before the pending payment check "
        "(System > Payment schedules) asks Click for its status and completes it when Click says it was paid. "
        "Younger payments are left to the gateway's own callback.",
        unit="min",
        min=1,
        max=1440,
        services=("celery_worker",),
    ),
    SettingDef(
        key="CLICK_PAYMENT_WINDOW_HOURS",
        group="payments",
        section="timeouts",
        type="int",
        default=lambda: business_config.CLICK_PAYMENT_WINDOW_HOURS,
        label="Time to pay an online order",
        description="How long an unpaid Click or Payme order stays payable from when it became payable online. "
        "The pay-by time the customer sees is counted from it, and the order is cancelled when it passes unpaid. "
        "A subscription order also waits until its delivery window is over. Orders the driver already has are "
        "never cancelled.",
        unit="hours",
        min=1,
        max=168,
        services=_BACKEND,
        warning="A shorter time cancels unpaid orders sooner, including orders already waiting for payment.",
    ),
    # ── Click merchant API ────────────────────────────────────────────────
    SettingDef(
        key="CLICK_MERCHANT_API_TIMEOUT_SECONDS",
        group="payments",
        section="click",
        type="int",
        default=FLASK_CONFIG,
        label="Click API response wait",
        description="How long one call to the Click merchant API (payment status, refund, fiscal receipt) waits for "
        "an answer before it counts as failed and is retried. With the retries and waits below, one call must end "
        "within 240 seconds.",
        unit="seconds",
        min=1,
        # Under the 60 s the web server (nginx) waits for a page: admin actions call Click while the admin waits.
        max=50,
        services=_BACKEND,
        validate=_click_call_within_task_limit,
        depends_on=("CLICK_MERCHANT_API_MAX_RETRIES", "CLICK_MERCHANT_API_BACKOFF_MAX_SECONDS"),
    ),
    SettingDef(
        key="CLICK_MERCHANT_API_MAX_RETRIES",
        group="payments",
        section="click",
        type="int",
        default=lambda: 2,
        label="Click API retries",
        description="How many more times a Click merchant API call is tried after a timeout, a lost connection or a "
        "Click server error. 0 means one try only.",
        min=0,
        max=5,
        services=_BACKEND,
    ),
    SettingDef(
        key="CLICK_MERCHANT_API_BACKOFF_BASE_SECONDS",
        group="payments",
        section="click",
        type="float",
        default=lambda: 0.5,
        label="First wait before a Click retry",
        description="The pause before the first retry of a failed Click merchant API call. Each later pause is "
        "twice the one before, up to the longest wait below.",
        unit="seconds",
        min=0.1,
        max=10,
        services=_BACKEND,
        validate=_backoff_within_max,
        depends_on=("CLICK_MERCHANT_API_BACKOFF_MAX_SECONDS",),
    ),
    SettingDef(
        key="CLICK_MERCHANT_API_BACKOFF_MAX_SECONDS",
        group="payments",
        section="click",
        type="float",
        default=lambda: 8.0,
        label="Longest wait before a Click retry",
        description="The longest pause between two tries of a failed Click merchant API call.",
        unit="seconds",
        min=0.5,
        max=60,
        services=_BACKEND,
    ),
    SettingDef(
        key="CLICK_MERCHANT_API_CIRCUIT_FAILURE_THRESHOLD",
        group="payments",
        section="click",
        type="int",
        default=lambda: 5,
        label="Failures before pausing Click calls",
        description="After this many Click merchant API calls fail in a row, calls stop for the pause below and "
        "fail at once, so a Click outage does not hold up every request.",
        min=1,
        max=50,
        services=_BACKEND,
    ),
    SettingDef(
        key="CLICK_MERCHANT_API_CIRCUIT_RECOVERY_SECONDS",
        group="payments",
        section="click",
        type="int",
        default=lambda: 30,
        label="Click calls pause",
        description="How long Click merchant API calls stay paused after the failures above. Then one call is "
        "tried; if it works, calls resume.",
        unit="seconds",
        min=5,
        max=600,
        services=_BACKEND,
    ),
    SettingDef(
        key="CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED",
        group="payments",
        section="click",
        type="bool",
        default=FLASK_CONFIG,
        label="Refund duplicate Click charges automatically",
        description="When Click confirms a second charge for an order that is already paid, the second charge is "
        "reversed automatically. A high-severity audit alert is written either way.",
        services=_BACKEND,
        warning="This moves money. When it is off, a duplicate charge stays on the customer's card until staff "
        "refund it by hand.",
    ),
    # ── Payme ─────────────────────────────────────────────────────────────
    SettingDef(
        key="PAYME_REQUEST_TIMEOUT_SECONDS",
        group="payments",
        section="payme",
        type="int",
        default=lambda: 30,
        label="Payme API response wait",
        description="How long a call to the Payme API (saving, checking and removing a customer's card) waits "
        "for an answer before it fails.",
        unit="seconds",
        min=1,
        # Under the 60 s the web server (nginx) waits for a page: saving a card calls Payme while the customer waits.
        max=50,
        services=_BACKEND,
    ),
    # ── Gateway callbacks ─────────────────────────────────────────────────
    SettingDef(
        key="CLICK_CALLBACK_ALLOWLIST",
        group="payments",
        section="callbacks",
        type="str_list",
        default=FLASK_CONFIG,
        label="Click callback addresses",
        description="IP addresses Click payment callbacks may come from; a callback from any other address is "
        "refused. Empty means no address check; the live server does not accept an empty list.",
        services=("business_app",),
        validate=payment_callback_address_list,
        warning=_IP_LIST_WARNING,
    ),
    SettingDef(
        key="PAYME_WEBHOOK_IPS",
        group="payments",
        section="callbacks",
        type="str_list",
        default=lambda: [],
        label="Payme callback addresses",
        description="IP addresses Payme payment callbacks may come from; a callback from any other address is "
        "refused. Empty means no address check; the live server does not accept an empty list.",
        services=("business_app",),
        validate=payment_callback_address_list,
        warning=_IP_LIST_WARNING,
    ),
    SettingDef(
        key="WEBHOOK_TIMESTAMP_TOLERANCE",
        group="payments",
        section="callbacks",
        type="int",
        default=lambda: 300,
        label="Accepted callback clock gap",
        description="The largest difference between a payment callback's own time and the server's clock. A "
        "callback further off is refused as a possible replay.",
        unit="seconds",
        min=30,
        max=3600,
        services=("business_app",),
        warning="Too small a gap refuses real Click and Payme callbacks when the clocks drift.",
    ),
    SettingDef(
        key="WEBHOOK_NONCE_TTL",
        group="payments",
        section="callbacks",
        type="int",
        default=lambda: 3600,
        label="Replay memory",
        description="How long a payment callback is remembered, so the same callback sent again in that time is "
        "refused as a replay.",
        unit="seconds",
        min=60,
        max=86400,
        services=("business_app",),
        validate=_nonce_outlives_tolerance,
        depends_on=("WEBHOOK_TIMESTAMP_TOLERANCE",),
    ),
    SettingDef(
        key="PROVIDER_WEBHOOK_GLOBAL_LIMIT",
        group="payments",
        section="callbacks",
        type="int",
        default=lambda: 600,
        label="Callback limit per gateway",
        description="The most callbacks one gateway (Click or Payme) may send in one counting window. Above it the "
        "server answers 'busy, retry later' and the gateway sends them again after the window.",
        unit="requests",
        min=60,
        max=100000,
        services=("business_app",),
        warning="Too low a limit delays real Click and Payme payment confirmations when a gateway retries many "
        "callbacks at once.",
    ),
    SettingDef(
        key="PROVIDER_WEBHOOK_WINDOW_SECONDS",
        group="payments",
        section="callbacks",
        type="int",
        default=lambda: 60,
        label="Callback counting window",
        description="The length of the window the callback limit above counts in.",
        unit="seconds",
        min=10,
        max=3600,
        services=("business_app",),
    ),
    # ── Fiscalization ─────────────────────────────────────────────────────
    SettingDef(
        key="CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS",
        group="payments",
        section="fiscalization",
        type="int",
        default=FLASK_CONFIG,
        label="Wait before asking again for the fiscal receipt",
        description="When Click has accepted a payment's receipt but the tax office's receipt link (QR) is not "
        "ready yet, the receipt is asked for again after this wait.",
        unit="seconds",
        min=30,
        # Below the longest "re-sent after" (1440 min), which must be longer than this wait.
        max=24 * 3600 - 60,
        services=_BACKEND,
    ),
    SettingDef(
        key="CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS",
        group="payments",
        section="fiscalization",
        type="int",
        default=FLASK_CONFIG,
        label="Fiscal receipt tries",
        description="How many times in all one payment's receipt is sent or asked for, the first sending included. "
        "After that the receipt link is no longer asked for automatically; staff can retry it from the payment "
        "page. 1 means it is never asked for again after the first sending.",
        min=1,
        max=50,
        services=_BACKEND,
    ),
    SettingDef(
        key="TAX_COMMITTEE_API_TIMEOUT_SECONDS",
        group="payments",
        section="fiscalization",
        type="int",
        default=FLASK_CONFIG,
        label="Tax Committee API response wait",
        description="How long a call to the Tax Committee marking-code service (Asl Belgisi) waits for an answer "
        "before it fails: checking and utilising a product's marking codes before its receipt is sent.",
        unit="seconds",
        min=1,
        # Under the 60 s the web server (nginx) waits for a page: checkout and the admin's "Retry fiscalization" call
        # the Tax Committee while the customer or admin waits.
        max=50,
        services=_BACKEND,
    ),
    SettingDef(
        key="MARKING_CODE_LOW_STOCK_THRESHOLD",
        group="payments",
        section="fiscalization",
        type="int",
        default=lambda: 10,
        label="Low marking-code warning below",
        description="A product that needs marking codes is flagged 'Low labels' on the admin Products page when "
        "fewer unused codes than this are left. A product's own minimum stock level wins when it is higher.",
        min=0,
        max=10000,
        services=("business_app",),
    ),
    SettingDef(
        key="PRE_PAYMENT_UTILISATION_WAIT_SECONDS",
        group="payments",
        section="fiscalization",
        type="int",
        default=FLASK_CONFIG,
        label="Wait before the payment link after marking codes are used",
        description="When a Click or card order's marking codes have to be marked as used with the Tax Committee at "
        "checkout (the ready pool did not cover the order), the customer gets the payment link after this wait, "
        "so the codes are on record as used before the receipt is filed. The bot and the website show a "
        "'preparing' message meanwhile. 0 means no wait.",
        unit="seconds",
        min=0,
        # The customer bot holds one of its few shared update slots for the whole wait (telegram_bot/bot.py).
        max=120,
        services=("business_app",),
        warning="Too short a wait can get the fiscal receipt refused, because the Tax Committee has not yet "
        "recorded the codes as used when the customer pays. A long wait delays the payment link and ties up the "
        "customer bot while it lasts.",
    ),
    SettingDef(
        key="TAX_COMMITTEE_DEFAULT_EXPIRE_DAYS",
        group="payments",
        section="fiscalization",
        type="int",
        # Moved here from the `else 180` literal in TaxCommitteeService.utilise_marking_codes and the
        # `Product.expire_days` column default.
        default=lambda: 180,
        label="Shelf life reported for marking codes",
        description="The shelf life, in days from today, reported to the Tax Committee when a product's marking "
        "codes are marked as used, for a product with no shelf life of its own. It is also the shelf life a "
        "product gets when it is created outside the admin Products page.",
        unit="days",
        min=1,
        max=3650,
        services=_BACKEND,
    ),
    # ── Recovery: repair of lost payment steps ────────────────────────────
    SettingDef(
        key="PAYMENT_SIDE_EFFECT_SWEEP_DAYS",
        group="payments",
        section="recovery",
        type="int",
        # Moved here from the `timedelta(days=7)` literal in reconcile_completed_payment_side_effects.
        default=lambda: 7,
        label="Repair lost receipts and confirmations for",
        description="The completed payment repair run (System > Payment schedules) re-sends the fiscal receipt and "
        "the customer's 'payment confirmed' message of Click and card payments that lost them (a crash, a broker "
        "hiccup). It looks at payments made within this many days.",
        unit="days",
        min=1,
        max=30,
        services=("celery_worker",),
    ),
    SettingDef(
        key="PAYMENT_FISCALIZATION_STALE_MINUTES",
        group="payments",
        section="recovery",
        type="int",
        # Moved here from the `timedelta(minutes=30)` literal in reconcile_completed_payment_side_effects.
        default=lambda: 30,
        label="Unfinished fiscal receipt is re-sent after",
        description="A payment's fiscal receipt that is still not filed and has not moved for this long is sent "
        "again by the repair check above. Receipts staff must review (all tries used) are left alone.",
        unit="min",
        # Above a fiscalization run's own time limit (5 min) plus its retries, so a running one is never doubled.
        min=10,
        max=1440,
        services=("celery_worker",),
        validate=_stale_after_ofd_retry,
        depends_on=("CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS",),
    ),
    # ── Cash on delivery: when a customer may no longer pay cash ──────────
    SettingDef(
        key="COD_ACTIVE_DEBT_LIMIT",
        group="payments",
        section="cash_on_delivery",
        type="int",
        default=lambda: business_config.COD_ACTIVE_DEBT_LIMIT,
        label="Unpaid cash orders before cash is refused",
        description="Cash on delivery is turned off for a customer (with their linked phones) or a shared address "
        "once it has this many delivered cash orders still not fully paid AND those debts together are above the "
        "amount below. Both must be true. Card payment stays available; customers exempted from the cash limit and "
        "grocery stores are never refused.",
        unit="orders",
        min=1,
        max=50,
        services=_BACKEND,
    ),
    SettingDef(
        key="COD_DEBT_AMOUNT_THRESHOLD",
        group="payments",
        section="cash_on_delivery",
        type="int",
        default=lambda: business_config.COD_DEBT_AMOUNT_THRESHOLD,
        label="Unpaid cash amount before cash is refused",
        description="The unpaid cash-order debt (after any prepayment) that must be exceeded, together with the "
        "number of orders above, for cash on delivery to be refused. The customer bot shows this amount when it "
        "refuses cash.",
        unit="UZS",
        min=0,
        max=10000000,
        services=_BACKEND + ("telegram_bot",),
    ),
    # ── Driver cash ───────────────────────────────────────────────────────
    SettingDef(
        key="COD_CASH_WARNING_THRESHOLD_UZS",
        group="payments",
        section="driver_cash",
        type="int",
        default=lambda: business_config.COD_CASH_WARNING_THRESHOLD_UZS,
        label="Driver cash-on-hand warning at",
        description="When the cash a driver holds reaches this amount, the driver's cash session is flagged 'Cash on "
        "hand above warning limit' on the driver's cash screen and in Delivery reports. The repeated cash mismatch warning on "
        "the same sessions is set under Sales and staff > Drivers.",
        unit="UZS",
        min=0,
        max=100000000,
        services=_BACKEND,
    ),
    SettingDef(
        key="COD_CASH_ESCALATION_THRESHOLD_UZS",
        group="payments",
        section="driver_cash",
        type="int",
        default=lambda: business_config.COD_CASH_ESCALATION_THRESHOLD_UZS,
        label="Driver cash-on-hand escalation at",
        description="When the cash a driver holds reaches this amount, the driver's cash session is flagged 'Cash on "
        "hand above escalation limit' instead of the warning.",
        unit="UZS",
        min=0,
        max=100000000,
        services=_BACKEND,
        validate=_escalation_not_below_warning,
        depends_on=("COD_CASH_WARNING_THRESHOLD_UZS",),
    ),
    SettingDef(
        key="COD_RECONCILIATION_WARNING_DAYS",
        group="payments",
        section="driver_cash",
        type="int",
        default=FLASK_CONFIG,
        label="Days before a driver's cash session is overdue",
        description="How many days after a driver's cash session opens it becomes overdue: it is flagged for "
        "managers and the driver starts getting hand-in reminders. Applies to sessions opened after the change; "
        "an open session keeps the due date it was given.",
        unit="days",
        min=1,
        max=60,
        services=_BACKEND,
    ),
    SettingDef(
        key="COD_REMINDER_INTERVAL_MINUTES",
        group="payments",
        section="driver_cash",
        type="int",
        default=FLASK_CONFIG,
        label="Driver cash reminder every",
        description="How often a driver with an overdue cash session is reminded to hand the cash in. Below 60 "
        "the check runs every this many minutes; at 60 or more it runs once an hour and reminds only when this "
        "much time has passed since the last reminder.",
        unit="min",
        min=1,
        max=1440,
        services=_BACKEND + ("celery_beat",),
        beat_reload=True,
    ),
    SettingDef(
        key="CASH_EDIT_WINDOW_HOURS",
        group="payments",
        section="driver_cash",
        type="int",
        default=lambda: business_config.CASH_EDIT_WINDOW_HOURS,
        label="Correct collected cash within",
        description="How many hours after delivery an admin may still correct the cash a driver collected on a "
        "cash-on-delivery order.",
        unit="hours",
        min=1,
        max=720,
        services=("business_app",),
    ),
    # ── Limits ────────────────────────────────────────────────────────────
    SettingDef(
        key="MAX_PAY_AMOUNT",
        group="payments",
        section="limits",
        type="int",
        default=lambda: business_config.MAX_PAY_AMOUNT,
        label="Largest sales-agent pay amount",
        description="The largest sum one sales-agent pay entry may carry: a pay adjustment (either way), a base "
        "salary, a penalty or a penalty type's default, and a pay plan's bonus amount or threshold. A larger "
        "amount is refused as a typo when it is saved.",
        unit="UZS",
        min=1,
        # The pay columns are Numeric(14,2): a larger sum cannot be stored.
        max=999_999_999_999,
        services=_BACKEND,
        warning="A very high limit lets a mistyped amount through, and one huge entry can stop the month's pay "
        "close for every agent.",
    ),
]
