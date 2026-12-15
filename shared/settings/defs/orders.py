"""Settings group `orders` (spec 2026-12-13 §8). See `shared/settings/registry.py` for how to add a def."""

from typing import Any, List, Mapping, Optional

from shared import business_config
from shared.settings.types import FLASK_CONFIG, SettingDef


def _cart_fits_an_order(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """A cart larger than an order may be could never be checked out."""
    if value > effective["MAX_ORDER_ITEMS"]:
        return f"Must not exceed the maximum products in one order ({effective['MAX_ORDER_ITEMS']})"
    return None


def _suggestion_fits_a_line(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """A suggested quantity above the per-product cap would be refused at checkout."""
    if value > effective["MAX_QUANTITY_PER_ITEM"]:
        return f"Must not exceed the maximum quantity of one product ({effective['MAX_QUANTITY_PER_ITEM']})"
    return None


def _hold_outlasts_auto_confirm(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """A new order's stock hold lasts until the auto-confirm check can have confirmed it: the wait plus one check
    interval (owner decision 8, 2026-12-14). A shorter hold frees the bottles while the order still waits."""
    wait = effective["ORDER_AUTO_CONFIRM_AFTER_MINUTES"]
    every = effective["SCHEDULE_AUTO_CONFIRM_ORDERS_EVERY_MINUTES"]
    least = 60 * (wait + every)
    if value < least:
        return (
            f"Must be at least {least} seconds: the auto-confirm wait ({wait} min) plus how often the auto-confirm "
            f"check runs ({every} min)"
        )
    return None


def _subscription_fits_an_order(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """Each billing run turns a subscription's lines into one order: more lines than an order may hold would fail."""
    if value > effective["MAX_ORDER_ITEMS"]:
        return f"Must not exceed the maximum products in one order ({effective['MAX_ORDER_ITEMS']})"
    return None


# The window names the website checkout and the admin order forms have words for (`web.checkout.window_*`,
# `api.subscriptions.time.any_time`, admin `ui.orders.window_*`). "anytime" is the no-preference choice: no bounds.
CHECKOUT_WINDOW_KEYS = ("anytime", "morning", "afternoon", "evening")
_ANYTIME = "anytime"


def _strict_hhmm(raw: Any) -> Optional[str]:
    """`raw` if it is exactly "HH:MM" (what `delivery_window.parse_window_time` and the admin UI read), else None."""
    if not isinstance(raw, str):
        return None
    try:
        return raw if business_config.hhmm_clock(raw) == raw else None
    except ValueError:
        return None


def _checkout_windows_rule(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """The windows list: `{key, start, end}` objects, keys unique and among the named four, "anytime" present with no
    bounds, every other window with both bounds as HH:MM and the start before the end."""
    if not isinstance(value, list) or not value:
        return "Must be a list of windows, each {\"key\", \"start\", \"end\"}"
    seen = set()
    for window in value:
        if not isinstance(window, dict) or set(window) != {"key", "start", "end"}:
            return "Each window must be an object with exactly \"key\", \"start\" and \"end\""
        key = window["key"]
        if key not in CHECKOUT_WINDOW_KEYS:
            return f"A window key must be one of {list(CHECKOUT_WINDOW_KEYS)} (the names the pages have words for)"
        if key in seen:
            return f"The window \"{key}\" is listed twice"
        seen.add(key)
        if key == _ANYTIME:
            if window["start"] is not None or window["end"] is not None:
                return "\"anytime\" has no start or end (both null)"
            continue
        start, end = _strict_hhmm(window["start"]), _strict_hhmm(window["end"])
        if start is None or end is None:
            return f"The window \"{key}\" needs a start and an end as HH:MM"
        if start >= end:
            return f"The window \"{key}\" must start before it ends"
    if _ANYTIME not in seen:
        return "The \"anytime\" window (no preference) must stay in the list"
    return None


DEFS: List[SettingDef] = [
    SettingDef(
        key="MIN_ORDER_AMOUNT",
        group="orders",
        section="limits",
        type="int",
        default=lambda: business_config.MIN_ORDER_AMOUNT,
        label="Minimum order amount",
        description="The smallest items subtotal an order may have. The website cart, the bot cart and checkout "
        "show how much is missing, and the order is refused below it.",
        unit="UZS",
        min=0,
        max=10_000_000,
        services=("business_app", "celery_worker", "telegram_bot"),
    ),
    SettingDef(
        key="MAX_ORDER_ITEMS",
        group="orders",
        section="limits",
        type="int",
        default=lambda: business_config.MAX_ORDER_ITEMS,
        label="Maximum products in one order",
        description="How many different products one order may hold. An order with more is refused, whoever "
        "places it (customer, staff or a subscription). A value below the products an active or paused subscription "
        "holds is refused, and the refusal lists those subscriptions.",
        unit="products",
        min=1,
        max=500,
        services=("business_app", "celery_worker"),
    ),
    SettingDef(
        key="MAX_CART_ITEMS",
        group="orders",
        section="limits",
        type="int",
        default=lambda: business_config.MAX_CART_ITEMS,
        label="Maximum products in a cart",
        description="How many different products a customer's cart may hold when it is priced or checked out; a "
        "bigger cart is refused there (adding products is not stopped). Cannot be above the maximum products in one "
        "order.",
        unit="products",
        min=1,
        max=500,
        services=("business_app",),
        validate=_cart_fits_an_order,
        depends_on=("MAX_ORDER_ITEMS",),
    ),
    SettingDef(
        key="MAX_QUANTITY_PER_ITEM",
        group="orders",
        section="limits",
        type="int",
        default=lambda: business_config.MAX_QUANTITY_PER_ITEM,
        label="Maximum quantity of one product",
        description="The most units of one product a single order line may have. The bot's quantity screen and "
        "the website's quantity buttons stop here, sales-agent suggestions are capped at it, and an order above it "
        "is refused. A value below the quantity of one product in an active or paused subscription is refused, and the "
        "refusal lists those subscriptions.",
        unit="units",
        min=1,
        max=10_000,
        services=("business_app", "celery_worker", "telegram_bot"),
    ),
    SettingDef(
        key="REORDER_SUGGESTION_MAX_QTY",
        group="orders",
        section="limits",
        type="int",
        default=lambda: 10,
        label="Highest quantity in the \"Your usual\" button",
        description="The customer bot's \"⭐ Your usual\" quick-order button offers the customer's most ordered "
        "product at their average quantity per order, but never more than this. Cannot be above the maximum "
        "quantity of one product.",
        unit="units",
        min=1,
        max=1_000,
        services=("business_app",),
        validate=_suggestion_fits_a_line,
        depends_on=("MAX_QUANTITY_PER_ITEM",),
    ),
    SettingDef(
        key="REORDER_SUGGESTION_HISTORY_DAYS",
        group="orders",
        section="limits",
        type="int",
        # Was the literal `period_days=90` in GET /orders/quick-reorder (and the bot's API client sent 90 too).
        default=lambda: 90,
        label="\"Your usual\": order history it looks at",
        description="The customer bot's \"⭐ Your usual\" quick-order button picks the product the customer ordered "
        "most often among their delivered orders placed in this many past days. A customer with no delivered order "
        "placed in that time gets no \"Your usual\" button.",
        unit="days",
        min=7,
        max=730,
        services=("business_app",),
    ),
    SettingDef(
        key="DEFAULT_DELIVERY_FEE",
        group="orders",
        section="delivery_fees",
        type="int",
        default=lambda: business_config.DEFAULT_DELIVERY_FEE,
        label="Delivery fee",
        description="The flat delivery fee added to every new order (website, bot, staff and subscription orders) "
        "and stated on the public offer, the delivery page and the price feeds. 0 means free delivery. Orders "
        "already placed keep their fee.",
        unit="UZS",
        min=0,
        max=1_000_000,
        services=("business_app", "celery_worker"),
        warning="Every new order and the public offer change at once.",
    ),
    SettingDef(
        key="ADD_ON_HIDE_DAYS",
        group="orders",
        section="accessory_offers",
        type="int",
        default=lambda: business_config.ADD_ON_HIDE_DAYS,
        label="Hide a dismissed accessory offer for",
        description="When a customer taps ✕ on the accessory offer of the bot's order confirmation, that product "
        "is not offered to them again for this many days.",
        unit="days",
        min=1,
        max=3650,
        services=("business_app",),
    ),
    SettingDef(
        key="MAX_SCHEDULE_HORIZON_DAYS",
        group="orders",
        section="scheduling",
        type="int",
        default=lambda: business_config.MAX_SCHEDULE_HORIZON_DAYS,
        label="Book delivery up to",
        description="How many days ahead a delivery date may be chosen: the website checkout's calendar, the admin "
        "Create Order and Reschedule date pickers and the delivery page offer today up to today plus this, and a "
        "later date is refused. Orders already booked further ahead keep their date; only new dates are checked.",
        unit="days",
        min=1,
        max=90,
        services=("business_app",),
    ),
    SettingDef(
        key="CHECKOUT_WINDOWS",
        group="orders",
        section="scheduling",
        type="json",
        default=lambda: [
            {"key": "anytime", "start": None, "end": None},
            {"key": "morning", "start": "09:00", "end": "12:00"},
            {"key": "afternoon", "start": "12:00", "end": "18:00"},
            {"key": "evening", "start": "18:00", "end": "21:00"},
        ],
        label="Delivery time choices",
        description="The delivery time choices the website checkout offers (the first one is pre-selected) and the "
        "admin Create Order and Reschedule forms offer as presets, in this order. A list of "
        "{\"key\", \"start\", \"end\"}: key is one of anytime, morning, afternoon, evening (the names the pages "
        "translate); \"anytime\" must stay and has null start and end; the others give HH:MM local times, start before "
        "end. Orders already placed keep their window. Subscription delivery slots are set on the Delivery time "
        "slots page.",
        services=("business_app", "admin_ui"),
        validate=_checkout_windows_rule,
        client=True,
    ),
    SettingDef(
        key="ORDER_EDIT_WINDOW_HOURS",
        group="orders",
        section="order_editing",
        type="int",
        default=lambda: business_config.ORDER_EDIT_WINDOW_HOURS,
        label="Edit a delivered order's items within",
        description="How many hours after delivery an admin may still change a delivered order's items (Edit Items "
        "on the order page); after that the edit is refused. Orders not yet delivered can be edited at any time. "
        "The cash a driver collected has its own window under Payments.",
        unit="hours",
        min=1,
        max=720,
        services=("business_app",),
    ),
    SettingDef(
        key="LARGE_ORDER_THRESHOLD_UZS",
        group="orders",
        section="anomaly_checks",
        type="int",
        default=lambda: business_config.LARGE_ORDER_THRESHOLD_UZS,
        label="Large order above",
        description="The hourly order check flags every order of the last hour whose total is above this amount as "
        "a large order. The flag only shows in the check's result and its count in the server log; no one is "
        "notified and the order is not held.",
        unit="UZS",
        min=0,
        max=1_000_000_000,
        services=("celery_worker",),
    ),
    SettingDef(
        key="ORDER_ANOMALY_MAX_ORDERS_PER_HOUR",
        group="orders",
        section="anomaly_checks",
        type="int",
        default=lambda: 3,
        label="Too many orders from one customer in an hour",
        description="The hourly order check flags a customer who placed more than this many orders in the last "
        "hour. The flag only shows in the check's result and its count in the server log; no one is notified and "
        "the orders are not held.",
        unit="orders",
        min=1,
        max=100,
        services=("celery_worker",),
    ),
    SettingDef(
        key="MAX_SUBSCRIPTION_ITEMS",
        group="orders",
        section="subscriptions",
        type="int",
        default=FLASK_CONFIG,
        label="Maximum products in a subscription",
        description="How many different products one subscription may hold. Creating a subscription, saving its "
        "items or adding one more (website, bot and admin) is refused above it. Subscriptions that already hold "
        "more keep their products. Cannot be above the maximum products in one order.",
        unit="products",
        min=1,
        max=100,
        services=("business_app", "celery_worker"),
        validate=_subscription_fits_an_order,
        depends_on=("MAX_ORDER_ITEMS",),
    ),
    SettingDef(
        key="SUBSCRIPTION_ORDER_LEAD_DAYS",
        group="orders",
        section="subscriptions",
        type="int",
        default=lambda: business_config.SUBSCRIPTION_ORDER_LEAD_DAYS,
        label="Create a subscription order ahead by",
        description="How many days before its delivery a subscription's order is created (the website's \"We'll "
        "place this order on ...\"). A new subscription's first delivery, the first after a resume or a schedule "
        "change, and an admin's \"Set next delivery date\" are never sooner than today plus this.",
        unit="days",
        min=1,
        max=7,
        services=("business_app", "celery_worker"),
        warning="Raising it makes the next daily billing run create the orders of several days at once.",
    ),
    SettingDef(
        key="SUBSCRIPTION_UPCOMING_DATES_SHOWN",
        group="orders",
        section="subscriptions",
        type="int",
        default=lambda: 4,
        label="Upcoming deliveries shown on a subscription",
        description="How many next delivery dates a subscription card lists, on the website's My subscriptions "
        "page and in the customer bot.",
        unit="deliveries",
        min=1,
        max=12,
        services=("business_app",),
    ),
    SettingDef(
        key="ORDER_AUTO_CONFIRM_AFTER_MINUTES",
        group="orders",
        section="new_orders",
        type="int",
        default=lambda: 15,
        label="Confirm a waiting order after",
        description="An order still Pending this many minutes after it was placed is confirmed automatically when "
        "it is paid or is a cash order. A sales agent's order waiting for the store's answer is left alone. How "
        "often the check runs is a System setting.",
        unit="min",
        min=1,
        # The stock hold (INVENTORY_RESERVATION_TTL, at most 24 h) must outlast this wait plus the auto-confirm check
        # interval (at most 30 min): 1440 - 30, so every wait the field offers can be saved.
        max=1_410,
        services=("celery_worker",),
    ),
    SettingDef(
        key="INVENTORY_RESERVATION_TTL",
        group="orders",
        section="new_orders",
        type="int",
        default=lambda: 1800,
        label="Hold a new order's stock for",
        description="When an order is placed, the water it takes is held in stock for this long so another order "
        "cannot take the same bottles; after that the hold lapses and the units count as free again. A sales "
        "agent's order waiting for the store's answer is held for its own, longer time. Cannot be shorter than the "
        "wait before a waiting order is confirmed plus how often that check runs (System).",
        unit="seconds",
        min=60,
        max=86_400,
        services=("business_app", "celery_worker"),
        validate=_hold_outlasts_auto_confirm,
        depends_on=("ORDER_AUTO_CONFIRM_AFTER_MINUTES", "SCHEDULE_AUTO_CONFIRM_ORDERS_EVERY_MINUTES"),
    ),
    SettingDef(
        key="ORDER_ITEMS_SUMMARY_LIMIT",
        group="orders",
        section="order_lists",
        type="int",
        default=lambda: 3,
        label="Products listed on an order row",
        description="How many of an order's products the admin order list, the deliveries list and the dispatch "
        "cards show before collapsing the rest into \"+N more\".",
        unit="lines",
        min=1,
        max=50,
        services=("business_app",),
    ),
    SettingDef(
        key="PRICE_CHANGE_DEFAULT_REMINDER_LEAD_DAYS",
        group="orders",
        section="price_changes",
        type="int",
        default=lambda: 7,
        label="Reminder before a price change (starting value)",
        description="The \"Reminder days before the change\" a new price change starts with on the Price changes "
        "form, and what a change saved without one gets. Each change keeps its own number; the reminder must "
        "still fall after the announcement day.",
        unit="days",
        min=1,
        max=90,
        services=("business_app", "admin_ui"),
        client=True,
    ),
    SettingDef(
        key="PRICE_CHANGE_DEFAULT_COURTESY_DAYS",
        group="orders",
        section="price_changes",
        type="int",
        default=lambda: 14,
        label="Old-price days after a price change (starting value)",
        description="The \"Old-price days after the change\" a new price change starts with on the Price changes "
        "form, and what a change saved without one gets. Each change keeps its own number.",
        unit="days",
        min=1,
        max=business_config.PRICE_CHANGE_MAX_COURTESY_DAYS,
        services=("business_app", "admin_ui"),
        client=True,
    ),
]
