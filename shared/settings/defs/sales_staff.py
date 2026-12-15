"""Settings group `sales_staff` (spec 2026-12-13 §8). See `shared/settings/registry.py` for how to add a def.

The SALES_* defaults are the env-backed constants of `shared/business_config.py` (mirrored into the Flask config by
`business_app/config/base.py`); every backend reader is a call-time `current_app.config[...]` read, which the settings
overlay serves. `SALES_CADENCE_DAYS_{A,B,C}` are read through the dynamic key
`current_app.config.get(f"SALES_CADENCE_DAYS_{class}")` (ReplenishmentService.cadence_days): all three are registered,
so the overlay answers that read too.

The van stock keys (STOCK_*, VAN_COUNT_STALE_DAYS, WAREHOUSE_COUNT_STALE_DAYS) default to their env-backed
`shared/business_config.py` constants and are read with `get_setting` at the point of use (business_app/models/
van_stock.py, business_app/services/van_stock/*), never imported by name.

The driver, driver-expense and bottle keys were code literals (class attributes, `shared/business_config.py`
constants); each literal moved into its def's default and the readers call `get_setting` at the point of use. BOTTLE_SESSION_ENFORCEMENT_STRICT keeps its per-environment Flask config value
(`FLASK_CONFIG`).

The staff bot's sales screens (quick-pick grids, the activation requests list, the statement's adjustment lines) read
their keys with `get_setting` when they draw, from the snapshot `shared/settings/bot_sync.py` keeps; the admin UI's
sales windows are `client=True` and read through `useClientSetting`.
"""

from typing import List

from shared import business_config
from shared.settings.types import FLASK_CONFIG, SettingDef

_BACKEND = ("business_app", "celery_worker")

# Today's quick-pick grids of the staff bot's sales flows (they were the tuples STOCK_QTY_CHOICES, EMPTIES_CHOICES and
# TRYOUT_QTY_CHOICES in staff_bot/keyboards/sales.py). Coarse on purpose: an agent standing in a shop taps once.
_STOCK_QTY_GRID = (0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30, 50)
_EMPTIES_QTY_GRID = (0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20)
_TRYOUT_QTY_GRID = (0, 1, 2, 3, 4, 5, 6)
# One Telegram keyboard holds at most 100 buttons, and the stock screen draws the shelf and the empties grids together.
_GRID_MAX_BUTTONS = 30


def _count_ceiling(effective):
    """A shelf or empties count: the backend refuses one above SALES_STOCK_QTY_MAX (SALES_STOCK_QTY_INVALID)."""
    cap = effective["SALES_STOCK_QTY_MAX"]
    return cap, f"the largest stock count ({cap})"


def _order_line_ceiling(effective):
    """An agent order or try-out line: the backend refuses one above `business_config.line_qty_max` (the lower of
    SALES_STOCK_QTY_MAX and MAX_QUANTITY_PER_ITEM), so the grid that offers it is held to the same number."""
    stock_max, item_max = effective["SALES_STOCK_QTY_MAX"], effective["MAX_QUANTITY_PER_ITEM"]
    cap = business_config.line_qty_max(stock_max, item_max)
    if cap == stock_max:
        return cap, f"the largest stock count ({cap})"
    return cap, f"the maximum quantity of one product ({cap}), the most an order line may carry"


# The keys each ceiling reads, for the grid defs' `depends_on`: a save of any of them re-runs the grid's rule.
_COUNT_CEILING_KEYS = ("SALES_STOCK_QTY_MAX",)
_ORDER_LINE_CEILING_KEYS = ("SALES_STOCK_QTY_MAX", "MAX_QUANTITY_PER_ITEM")

# `date.weekday()` numbers, Monday 0 ... Sunday 6: every one a working day by default (C2 v5, D-DAYS).
_ALL_WEEKDAYS = tuple(range(7))


def _basket_holds_an_order(value, effective):
    """A basket the order would accept is never refused by the payment menus (owner decision 17, 2026-12-14)."""
    if value < effective["MAX_ORDER_ITEMS"]:
        return f"Must not be below the maximum products in one order ({effective['MAX_ORDER_ITEMS']})"
    return None


def _working_week_rule(value, _effective):
    """WORKING_WEEKDAYS: at least one day, each listed once (the choices keep every number within 0-6)."""
    if not value:
        return "Pick at least one working day"
    if len(set(value)) != len(value):
        return "List each weekday once"
    return None


def _quick_pick_grid(ceiling):
    """The rule of a quick-pick grid: starts at 0 (zero is a real count, and how a line comes back off), rises, holds
    at most `_GRID_MAX_BUTTONS` numbers and none above `ceiling(effective)`, the largest quantity the backend accepts
    from the screens that draw the grid."""

    def rule(value, effective):
        if not value or value[0] != 0:
            return "The list must start with 0"
        if any(later <= earlier for earlier, later in zip(value, value[1:])):
            return "Each number must be larger than the one before it"
        if len(value) > _GRID_MAX_BUTTONS:
            return f"At most {_GRID_MAX_BUTTONS} numbers"
        cap, named = ceiling(effective)
        if value[-1] > cap:
            return f"The largest number cannot be above {named}"
        return None

    return rule


DEFS: List[SettingDef] = [
    # ── Sales outlets ─────────────────────────────────────────────────────
    SettingDef(
        key="SALES_DEDUPE_RADIUS_M",
        group="sales_staff",
        section="sales_outlets",
        type="int",
        default=lambda: business_config.SALES_DEDUPE_RADIUS_M,
        label="Duplicate outlet radius",
        description="Two outlets with a similar name closer than this are shown to the agent as a possible "
        "duplicate. A new outlet also takes over the customer's saved address within this distance of its pin.",
        unit="meters",
        min=10,
        max=1000,
        services=_BACKEND,
        warning="It also decides which new outlets earn the new-outlet bonus: an outlet whose account already took "
        "deliveries within this distance of its pin does not count as new.",
    ),
    SettingDef(
        key="SALES_CADENCE_DAYS_A",
        group="sales_staff",
        section="sales_outlets",
        type="int",
        default=lambda: business_config.SALES_CADENCE_DAYS_A,
        label="Visit interval for class A outlets",
        description="How often an agent should visit a class A outlet. The next visit falls due this many days "
        "after the last one, and suggested orders cover this many days. An outlet's own interval, when set, wins. "
        "Due dates are recalculated overnight.",
        unit="days",
        min=1,
        max=365,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_CADENCE_DAYS_B",
        group="sales_staff",
        section="sales_outlets",
        type="int",
        default=lambda: business_config.SALES_CADENCE_DAYS_B,
        label="Visit interval for class B outlets",
        description="How often an agent should visit a class B outlet. The next visit falls due this many days "
        "after the last one, and suggested orders cover this many days. An outlet's own interval, when set, wins. "
        "Due dates are recalculated overnight.",
        unit="days",
        min=1,
        max=365,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_CADENCE_DAYS_C",
        group="sales_staff",
        section="sales_outlets",
        type="int",
        default=lambda: business_config.SALES_CADENCE_DAYS_C,
        label="Visit interval for class C and unclassified outlets",
        description="How often an agent should visit a class C outlet, and any outlet with no class. The next visit "
        "falls due this many days after the last one, and suggested orders cover this many days. An outlet's own "
        "interval, when set, wins. Due dates are recalculated overnight.",
        unit="days",
        min=1,
        max=365,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_AT_RISK_RATIO",
        group="sales_staff",
        section="sales_outlets",
        type="float",
        default=lambda: business_config.SALES_AT_RISK_RATIO,
        label="At-risk outlet ratio",
        description="An active outlet is marked at risk when the time since its last delivery is longer than this "
        "many times its usual gap between deliveries. Checked every night.",
        min=1.0,
        max=10.0,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_DORMANT_DAYS",
        group="sales_staff",
        section="sales_outlets",
        type="int",
        default=lambda: business_config.SALES_DORMANT_DAYS,
        label="Days at risk before an outlet goes dormant",
        description="An at-risk outlet with no delivery for this many days, counted from the day it became at "
        "risk, is marked dormant. Checked every night.",
        unit="days",
        min=1,
        max=365,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_NEARBY_LIMIT",
        group="sales_staff",
        section="sales_outlets",
        type="int",
        default=lambda: business_config.SALES_NEARBY_LIMIT,
        label="Nearby outlets shown to an agent",
        description="How many of the closest outlets the staff bot lists when an agent shares a location. Each one "
        "is a button in a single Telegram message.",
        unit="outlets",
        min=1,
        max=50,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_APPROVALS_SHOWN",
        group="sales_staff",
        section="sales_outlets",
        type="int",
        # Moved here from the module constant APPROVALS_SHOWN (staff_bot/keyboards/sales.py), a code literal.
        default=lambda: 20,
        label="Activation requests listed in the staff bot",
        description="How many outlets waiting for activation the staff bot's Activation requests screen lists, one "
        "button each. When more are waiting, the screen says how many it shows out of the total.",
        unit="outlets",
        min=1,
        max=50,
        services=("staff_bot",),
    ),
    # ── Sales visits ──────────────────────────────────────────────────────
    SettingDef(
        key="SALES_GEOFENCE_RADIUS_M",
        group="sales_staff",
        section="sales_visits",
        type="int",
        default=lambda: business_config.SALES_GEOFENCE_RADIUS_M,
        label="Check-in radius",
        description="A visit check-in counts as at the outlet when the agent's location is within this distance of "
        "the outlet's pin. Farther check-ins are listed as out of range. Applies to new check-ins.",
        unit="meters",
        min=20,
        max=2000,
        services=_BACKEND,
        warning="Only a check-in inside this radius can count as a verified visit, and verified visits make up the "
        "agent's plan compliance, which sets the multiplier on the agent's commission.",
    ),
    SettingDef(
        key="SALES_SHORT_VISIT_SECONDS",
        group="sales_staff",
        section="sales_visits",
        type="int",
        default=lambda: business_config.SALES_SHORT_VISIT_SECONDS,
        label="Shortest real visit",
        description="A visit that ended sooner than this after check-in is not counted as a verified visit and is "
        "listed as a short visit in the sales exceptions.",
        unit="seconds",
        min=0,
        max=3600,
        services=_BACKEND,
        warning="Only a verified visit counts toward the agent's plan compliance, which sets the multiplier on the "
        "agent's commission. A change also re-grades the visits already made in the open pay month.",
    ),
    SettingDef(
        key="SALES_VISIT_AUTO_ABANDON_HOURS",
        group="sales_staff",
        section="sales_visits",
        type="int",
        default=lambda: business_config.SALES_VISIT_AUTO_ABANDON_HOURS,
        label="Close forgotten visits after",
        description="A visit still open this long after it started is closed as abandoned by the hourly check. A "
        "pay month can be closed one hour after this time has passed the month's end.",
        unit="hours",
        min=1,
        max=48,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_STOCK_QTY_MAX",
        group="sales_staff",
        section="sales_visits",
        type="int",
        default=lambda: business_config.SALES_STOCK_QTY_MAX,
        label="Largest stock count",
        description="The largest number an agent may enter when counting an outlet's stock. Agent order lines are "
        "also capped by it, or by the per-item order limit when that is lower.",
        unit="units",
        min=1,
        max=100_000,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_STOCK_QTY_CHOICES",
        group="sales_staff",
        section="sales_visits",
        type="int_list",
        default=lambda: list(_STOCK_QTY_GRID),
        label="Stock count and order quantity buttons",
        description="The numbers the staff bot offers as buttons when an agent counts a product on the shelf, and "
        "when the agent sets a quantity in an agent order (that screen also offers the product's minimum order). Starts at "
        "0, each number larger than the one before.",
        unit="units",
        min=0,
        max=100_000,
        # The order screen draws this grid too, so it is held to the order line's ceiling, which is never above the
        # shelf count's.
        validate=_quick_pick_grid(_order_line_ceiling),
        depends_on=_ORDER_LINE_CEILING_KEYS,
        services=("staff_bot",),
    ),
    SettingDef(
        key="SALES_EMPTIES_QTY_CHOICES",
        group="sales_staff",
        section="sales_visits",
        type="int_list",
        default=lambda: list(_EMPTIES_QTY_GRID),
        label="Empty bottle count buttons",
        description="The numbers the staff bot offers as buttons when an agent counts an outlet's empty returnable "
        "bottles at a visit. Starts at 0, each number larger than the one before.",
        unit="bottles",
        min=0,
        max=100_000,
        validate=_quick_pick_grid(_count_ceiling),
        depends_on=_COUNT_CEILING_KEYS,
        services=("staff_bot",),
    ),
    SettingDef(
        key="SALES_TRYOUT_QTY_CHOICES",
        group="sales_staff",
        section="sales_visits",
        type="int_list",
        default=lambda: list(_TRYOUT_QTY_GRID),
        label="Try-out quantity buttons",
        description="The numbers the staff bot offers as buttons when an agent sets how many of a product go into "
        "a try-out. Starts at 0, which takes the product back off the try-out.",
        unit="units",
        min=0,
        max=1000,
        # The backend refuses a try-out line above the order line's ceiling (TryoutService), so the grid is held to it.
        validate=_quick_pick_grid(_order_line_ceiling),
        depends_on=_ORDER_LINE_CEILING_KEYS,
        services=("staff_bot",),
    ),
    SettingDef(
        key="SALES_AGENT_VISIT_LOCAL_HOUR",
        group="sales_staff",
        section="sales_visits",
        type="int",
        # Moved here from the module constant AGENT_VISIT_LOCAL_HOUR (business_app/services/sales/
        # replenishment_service.py), where it was a code literal.
        default=lambda: 9,
        label="Hour a planned visit day starts",
        description="When an agent picks the next visit date, the visit falls due at this local hour (0-23) of that "
        "day.",
        min=0,
        max=23,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_UNVISITED_ALERT_DAYS",
        group="sales_staff",
        section="sales_visits",
        type="int",
        default=lambda: business_config.SALES_UNVISITED_ALERT_DAYS,
        label="Unvisited outlet alert",
        description="An active outlet nobody has visited for this many days appears in the agent's morning digest "
        "and in the sales exceptions.",
        unit="days",
        min=1,
        max=365,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_DIGEST_LOCAL_TIME",
        group="sales_staff",
        section="sales_visits",
        type="time_hhmm",
        default=lambda: business_config.SALES_DIGEST_LOCAL_TIME,
        label="Agents' morning digest time",
        description="The local time each sales agent receives the day's digest in the staff bot. The scheduler "
        "picks up a change within a few minutes.",
        # Beat builds the digest entry from it at start and restarts itself when it changes (DBBackedScheduler).
        beat_reload=True,
        services=("celery_beat",),
    ),
    # ── Sales replenishment ───────────────────────────────────────────────
    SettingDef(
        key="SALES_SUGGEST_SAFETY_FACTOR",
        group="sales_staff",
        section="sales_replenishment",
        type="float",
        default=lambda: business_config.SALES_SUGGEST_SAFETY_FACTOR,
        label="Suggested order safety factor",
        description="The suggested order covers the outlet's daily sales over the visit interval plus the delivery "
        "lead time, multiplied by this factor, minus the stock on hand.",
        min=1.0,
        max=5.0,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_DELIVERY_LEAD_DAYS",
        group="sales_staff",
        section="sales_replenishment",
        type="int",
        default=lambda: business_config.SALES_DELIVERY_LEAD_DAYS,
        label="Delivery lead time",
        description="Days from an agent's order to its delivery. Suggested orders cover these extra days, and the "
        "next visit falls due this many days before the outlet is expected to run out.",
        unit="days",
        min=0,
        max=14,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_RATE_HISTORY_DAYS",
        group="sales_staff",
        section="sales_replenishment",
        type="int",
        default=lambda: business_config.SALES_RATE_HISTORY_DAYS,
        label="Sales history used for the daily rate",
        description="How many days of delivered orders are used to work out an outlet's daily sales. An order still "
        "not delivered after this many days no longer counts as on its way.",
        unit="days",
        min=7,
        max=365,
        services=_BACKEND,
    ),
    # ── Sales orders ──────────────────────────────────────────────────────
    SettingDef(
        key="SALES_CONFIRMATION_TTL_HOURS",
        group="sales_staff",
        section="sales_orders",
        type="int",
        default=lambda: business_config.SALES_CONFIRMATION_TTL_HOURS,
        label="Time a shop has to confirm an agent's order",
        description="How long the shop has to answer the customer bot's question about an order an agent placed for "
        "it. The stock stays reserved meanwhile, and the order is confirmed when the time runs out. A change applies "
        "to new orders only.",
        unit="hours",
        min=1,
        max=48,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_STAFF_APPROVAL_HOLD_HOURS",
        group="sales_staff",
        section="sales_orders",
        type="int",
        default=lambda: business_config.SALES_STAFF_APPROVAL_HOLD_HOURS,
        label="Stock hold for orders awaiting a manager",
        description="How long the stock of an agent's order that needs a manager's approval stays reserved. It is a "
        "stock reservation, not a decision deadline: the order still waits for the manager after it ends.",
        unit="hours",
        min=1,
        max=72,
        services=_BACKEND,
    ),
    # ── Sales reports ─────────────────────────────────────────────────────
    SettingDef(
        key="SALES_METRICS_MAX_RANGE_DAYS",
        group="sales_staff",
        section="sales_reports",
        type="int",
        default=lambda: business_config.SALES_METRICS_MAX_RANGE_DAYS,
        label="Longest sales report period",
        description="The longest date range the sales visit, agent and exception reports and the delivery-time "
        "accuracy report accept. A longer range is refused, never cut short. At least 90, because the outlet page "
        "asks for its last 90 days of visits.",
        unit="days",
        min=90,
        max=366,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_REPORT_DEFAULT_DAYS",
        group="sales_staff",
        section="sales_reports",
        type="int",
        # Moved here from two copies of 7: the Visits page's DEFAULT_WINDOW_DAYS (admin_ui/src/pages/Visits.js) and
        # the sales report routes' parse_date_range default (DateRangeQuery.window).
        default=lambda: 7,
        label="Default sales report period",
        description="The Visits page opens on this many days, ending today. A sales visit, agent or exception report "
        "asked for with no dates covers the same days.",
        unit="days",
        min=1,
        max=90,
        services=("business_app", "admin_ui"),
        client=True,
    ),
    SettingDef(
        key="SALES_OUTLET_VISITS_WINDOW_DAYS",
        group="sales_staff",
        section="sales_reports",
        type="int",
        # Moved here from the literal 90 days of the outlet drawer's Visits tab (admin_ui/src/pages/Outlets.js). At
        # most 90, the lowest longest sales report period, so the tab never asks for a refused range.
        default=lambda: 90,
        label="Outlet visit history period",
        description="The Visits tab of an outlet on the Outlets page lists the outlet's latest visits from this "
        "many days, ending today.",
        unit="days",
        min=1,
        max=90,
        services=("admin_ui",),
        client=True,
    ),
    # ── Sales pay ─────────────────────────────────────────────────────────
    SettingDef(
        key="WORKING_WEEKDAYS",
        group="sales_staff",
        section="sales_pay",
        type="int_list",
        # Moved here from the constant WORKING_WEEKDAYS = frozenset(range(7)) (business_app/services/sales/
        # work_calendar.py); `work_calendar.is_working_weekday` is its one reader. `date.weekday()` numbers.
        default=lambda: list(_ALL_WEEKDAYS),
        label="Sales agents' working days",
        description="The weekdays that count as working days for sales agents' pay and plan compliance, as numbers: "
        "0 Monday, 1 Tuesday, 2 Wednesday, 3 Thursday, 4 Friday, 5 Saturday, 6 Sunday. An agent's base salary is "
        "paid for the share of the month's working days they worked, and plan compliance counts only working days. "
        "Holidays are set per month on the pay page and can only fall on a working day.",
        choices=_ALL_WEEKDAYS,
        validate=_working_week_rule,
        services=_BACKEND,
        warning="Applies at once to the open pay month: its estimated base salary and plan compliance (on every "
        "report, past dates included) are worked out again with the new week. Statements of approved or paid months "
        "keep the calendar they were frozen with. A closed month not yet approved takes the new week if it is "
        "re-frozen: Sync now, or a change to its holidays, unpaid days, employment dates, adjustments or penalties. "
        "A holiday or unpaid day already set on a removed weekday no longer counts, and such a holiday must be "
        "unticked before that month's holidays can be saved again.",
    ),
    SettingDef(
        key="SALES_PAY_SYNC_LOOKBACK_DAYS",
        group="sales_staff",
        section="sales_pay",
        type="int",
        default=lambda: business_config.SALES_PAY_SYNC_LOOKBACK_DAYS,
        label="Agent order age the commission sync checks",
        description="Agent orders placed within this many days are re-checked by the commission sync, and are shown "
        "as waiting in the pay statement until they settle.",
        unit="days",
        min=30,
        max=730,
        services=_BACKEND,
        warning="It changes which orders earn or lose commission on the next sync. Too short a window leaves late "
        "deliveries and refunds out of agents' pay.",
    ),
    SettingDef(
        key="SALES_PAY_SYNC_TOUCH_DAYS",
        group="sales_staff",
        section="sales_pay",
        type="int",
        default=lambda: business_config.SALES_PAY_SYNC_TOUCH_DAYS,
        label="Recently changed orders the commission sync checks",
        description="Older agent orders that changed within this many days are re-checked by the commission sync "
        "too.",
        unit="days",
        min=1,
        max=90,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_PAY_ONDEMAND_SYNC_SECONDS",
        group="sales_staff",
        section="sales_pay",
        type="int",
        default=lambda: business_config.SALES_PAY_ONDEMAND_SYNC_SECONDS,
        label="Earnings refresh interval",
        description="Opening an agent's earnings refreshes the commission figures at most once in this many "
        "seconds per agent.",
        unit="seconds",
        min=10,
        max=3600,
        services=_BACKEND,
    ),
    SettingDef(
        key="SALES_PAY_LIST_SHOWN",
        group="sales_staff",
        section="sales_pay",
        type="int",
        # Moved here from three copies of 20: PIPELINE_SIZE and AGENT_PENALTIES_SIZE
        # (business_app/services/sales/pay_statement_service.py) and the staff bot's LIST_CAP.
        default=lambda: 20,
        label="Orders and penalties listed in an agent's earnings",
        description="How many of the newest orders still waiting to earn commission, and of the newest penalties, an "
        "agent's earnings in the staff bot list. The waiting total still counts every waiting order.",
        unit="entries",
        min=1,
        max=50,
        # The backend lists that many; the staff bot cuts to the same number when it draws the lists.
        services=("business_app", "celery_worker", "staff_bot"),
    ),
    SettingDef(
        key="SALES_PAY_ADJUSTMENTS_SHOWN",
        group="sales_staff",
        section="sales_pay",
        type="int",
        # Moved here from the module constant ADJUSTMENTS_SHOWN (staff_bot/handlers/sales/earnings.py).
        default=lambda: 3,
        label="Adjustment reasons shown in an agent's statement",
        description="How many pay adjustment reasons an agent's statement in the staff bot spells out; the rest are "
        "counted in one 'and N more' line.",
        unit="entries",
        min=1,
        max=10,
        services=("staff_bot",),
    ),
    # ── Van stock (accessories) ───────────────────────────────────────────
    SettingDef(
        key="STOCK_TRANSFER_ALERT_HOURS",
        group="sales_staff",
        section="van_stock",
        type="int",
        default=lambda: business_config.STOCK_TRANSFER_ALERT_HOURS,
        label="Unanswered van-to-van transfer alert",
        description="A transfer between two vans that the receiving driver has not answered this long after it was "
        "sent is posted to Slack once, and both drivers get a reminder in the staff bot. How often the check runs is a "
        "System setting.",
        unit="hours",
        min=1,
        max=72,
        services=_BACKEND,
    ),
    SettingDef(
        key="STOCK_UNANSWERED_DIGEST_HOURS",
        group="sales_staff",
        section="van_stock",
        type="int",
        default=lambda: business_config.STOCK_UNANSWERED_DIGEST_HOURS,
        label="Time a driver has to answer a stock count or load",
        description="A count, load, return or transfer the driver has not answered this long after it was recorded "
        "is listed in the daily van stock digest. From then on a manager may also decide the cases of an unanswered "
        "count without the driver's answer.",
        unit="hours",
        min=1,
        max=168,
        services=_BACKEND,
        warning="A shorter time lets a manager charge a driver for a count shortage before the driver has had a fair "
        "chance to agree or disagree with the count.",
    ),
    SettingDef(
        key="VAN_COUNT_STALE_DAYS",
        group="sales_staff",
        section="van_stock",
        type="int",
        default=lambda: business_config.VAN_COUNT_STALE_DAYS,
        label="Van count overdue after",
        description="A van holding accessories that nobody has counted for this many days is listed in the daily "
        "van stock digest.",
        unit="days",
        min=1,
        max=90,
        services=_BACKEND,
    ),
    SettingDef(
        key="WAREHOUSE_COUNT_STALE_DAYS",
        group="sales_staff",
        section="van_stock",
        type="int",
        default=lambda: business_config.WAREHOUSE_COUNT_STALE_DAYS,
        label="Warehouse count overdue after",
        description="When the warehouse holds accessories and nobody has counted it for this many days, the daily "
        "van stock digest says so.",
        unit="days",
        min=1,
        max=365,
        services=_BACKEND,
    ),
    SettingDef(
        key="STOCK_CHARGE_DEADLINE_MONTHS",
        group="sales_staff",
        section="van_stock",
        type="int",
        default=lambda: business_config.STOCK_CHARGE_DEADLINE_MONTHS,
        label="Time to charge a driver for a van shortage",
        description="A shortage found in a van count can be charged to the driver until this many calendar months "
        "after the day it was found. The deadline is fixed on the case when it opens, so a change applies to new "
        "cases only.",
        unit="months",
        min=1,
        max=24,
        services=_BACKEND,
        warning="It decides how long a driver can still be charged for missing stock; after the deadline the case "
        "can no longer be charged. Check the legal limit for recovering a shortage from an employee before raising "
        "it.",
    ),
    SettingDef(
        key="BASKET_ITEMS_MAX",
        group="sales_staff",
        section="van_stock",
        type="int",
        # Its own value, as before the Settings page (an env-backed constant): it is not the order's MAX_ORDER_ITEMS.
        default=lambda: business_config.BASKET_ITEMS_MAX,
        label="Most lines in a basket sent to the payment menu",
        description="Every payment-method menu (customer, operator, admin and sales agent) can be asked with the "
        "basket about to be ordered, so a basket holding a cash-only product offers only the methods that product "
        "allows. A basket of more lines than this is refused. A product named twice counts as two lines. Cannot be "
        "below the maximum products in one order.",
        unit="lines",
        min=1,
        max=500,
        services=("business_app",),
        validate=_basket_holds_an_order,
        depends_on=("MAX_ORDER_ITEMS",),
    ),
    # ── Drivers ───────────────────────────────────────────────────────────
    SettingDef(
        key="DRIVER_CASH_MISMATCH_WINDOW_DAYS",
        group="sales_staff",
        section="drivers",
        type="int",
        # Moved here from the literal `timedelta(days=7)` in DriverReconciliationService._build_risk_flags.
        default=lambda: 7,
        label="Repeated cash mismatch window",
        description="A driver's trip gets the 'repeated mismatches' warning when enough of that driver's trips that started "
        "within this many days ended with cash that did not match. The warning is worked out again each time the "
        "trip's cash figures are updated. The cash-on-hand warning and escalation amounts on the same trips are set "
        "under Payments > Driver cash.",
        unit="days",
        min=1,
        max=90,
        services=_BACKEND,
    ),
    SettingDef(
        key="DRIVER_CASH_MISMATCH_MIN_SESSIONS",
        group="sales_staff",
        section="drivers",
        type="int",
        # Moved here from the literal `mismatch_count >= 2` in DriverReconciliationService._build_risk_flags.
        default=lambda: 2,
        label="Cash mismatches that count as repeated",
        description="How many trips with a cash mismatch, within the repeated cash mismatch window, give a driver's "
        "trip the 'repeated mismatches' warning.",
        unit="trips",
        min=1,
        max=20,
        services=_BACKEND,
    ),
    # ── Driver expenses ───────────────────────────────────────────────────
    SettingDef(
        key="DRIVER_EXPENSE_DIGEST_AFTER_HOURS",
        group="sales_staff",
        section="driver_expenses",
        type="int",
        # Moved here from the shared/business_config.py constant of the same name, a code literal.
        default=lambda: 24,
        label="Waiting expense claims in the daily Slack list",
        description="A driver's expense claim still waiting for a decision this long after it was sent is listed in "
        "the daily Slack message of waiting claims.",
        unit="hours",
        min=1,
        max=168,
        services=_BACKEND,
    ),
    SettingDef(
        key="DRIVER_EXPENSE_DECIDED_SHOWN",
        group="sales_staff",
        section="driver_expenses",
        type="int",
        # Moved here from the shared/business_config.py constant of the same name, a code literal.
        default=lambda: 10,
        label="Finished claims on the driver's My expenses screen",
        description="How many of a driver's latest approved, rejected or withdrawn expense claims the driver sees on the "
        "staff bot's My expenses screen, below every claim still waiting.",
        unit="claims",
        min=1,
        max=30,
        services=_BACKEND,
    ),
    SettingDef(
        key="DRIVER_EXPENSE_RECENT_CLOSED_TRIPS",
        group="sales_staff",
        section="driver_expenses",
        type="int",
        # Moved here from the module constant RECENT_CLOSED_TRIPS (business_app/services/driver_expense/review.py).
        default=lambda: 2,
        label="Past trips shown when deciding a claim",
        description="How many of the driver's last finished trips, with their cash check result, the Driver "
        "expenses page shows when a manager decides a claim.",
        unit="trips",
        min=1,
        max=10,
        services=_BACKEND,
    ),
    # ── Bottles and try-outs ──────────────────────────────────────────────
    SettingDef(
        key="BOTTLE_SESSION_ENFORCEMENT_STRICT",
        group="sales_staff",
        section="bottles",
        type="bool",
        # The env-read Flask config value (business_app/config/base.py), so each environment keeps what it runs.
        default=FLASK_CONFIG,
        label="Enforce bottle trips strictly",
        description="On: a driver with no open bottle trip cannot move a delivery that carries returnable bottles "
        "or counted water past Assigned (Picked up, On the way, Arrived, Delivered); the staff bot tells the driver to "
        "load the van first. Off: the move goes ahead and the missing trip is only logged.",
        services=_BACKEND,
        warning="Turning it on can stop drivers in the middle of a route: each such stop is refused until the driver "
        "loads bottles and opens a trip.",
    ),
    SettingDef(
        key="TRYOUT_RETURN_DUE_DAYS",
        group="sales_staff",
        section="bottles",
        type="int",
        # Moved here from the class attribute TryoutService.DEFAULT_RETURN_DUE_DAYS, a code literal.
        default=lambda: 14,
        label="Try-out bottle return due",
        description="When a try-out without its own return date is handed to the customer, its bottles are due back "
        "this many days later. The date is fixed at hand-off, so a change applies to new hand-offs only.",
        unit="days",
        min=1,
        max=90,
        services=_BACKEND,
    ),
    SettingDef(
        key="TRYOUT_DUE_SOON_DAYS",
        group="sales_staff",
        section="bottles",
        type="int",
        # Moved here from the class attribute TryoutService.DUE_SOON_DAYS, a code literal.
        default=lambda: 2,
        label="Try-out return shown as due soon",
        description="A try-out whose bottles are due back within this many days is shown as due soon on the "
        "Try-outs page and counted in its Due soon total.",
        unit="days",
        min=0,
        max=30,
        services=_BACKEND,
    ),
    # ── Warehouse stock ───────────────────────────────────────────────────
    SettingDef(
        key="PRODUCT_DEFAULT_MAX_STOCK_LEVEL",
        group="sales_staff",
        section="warehouse_stock",
        type="int",
        # Moved here from two copies of 1000: the Product.max_stock_level column default and ProductService's
        # new-product defaults.
        default=lambda: 1000,
        label="Stock to reorder up to, for a new product",
        description="Filled in as a new product's full stock level. When a water product runs low, the daily "
        "reorder suggestion to managers proposes enough to bring its stock back up to its level. Products already "
        "added keep their own level.",
        unit="units",
        min=1,
        max=1_000_000,
        services=_BACKEND,
    ),
]
