"""
Staff-specific constants for the Water Business Platform.
Used by staff bot, backend, and admin UI.
"""

from enum import Enum

from shared.enums import (
    StockCaseDecision,
    StockCaseKind,
    StockCountKind,
    StockLoadKind,
    StockTransferStatus,
    StockWriteOffReason,
)
from shared.status_transitions import driver_delivery_transitions_as_strings

# Staff activity log action types
STAFF_ACTIONS = {
    'DELIVERY_ACCEPTED': 'delivery_accepted',
    'DELIVERY_STATUS_UPDATED': 'delivery_status_updated',
    'ORDER_CREATED': 'order_created',
    'USER_CREATED': 'user_created',
    'ORDER_PREPARING': 'order_preparing',
    'STAFF_LOGIN': 'staff_login',
    'OUTLET_CREATED': 'outlet_created',
    'OUTLET_ACTIVATION_REQUESTED': 'outlet_activation_requested',
    'OUTLET_APPROVED': 'outlet_approved',
    'OUTLET_REJECTED': 'outlet_rejected',
    'VISIT_STARTED': 'visit_started',
    'VISIT_CLOSED': 'visit_closed',
    'VISIT_ABANDONED': 'visit_abandoned',
    'AGENT_ORDER_CREATED': 'agent_order_created',
    'AGENT_TRYOUT_CREATED': 'agent_tryout_created',
    'VISIT_PHOTO_ADDED': 'visit_photo_added',
    'STAFF_REMOVED': 'staff_removed',
    'STAFF_RETURNED': 'staff_returned',
}

# Delivery status transitions a driver may make. The staff bot draws its status
# buttons from this, and StaffService.update_delivery_status refuses anything else
# with STAFF_INVALID_STATUS_TRANSITION. The admin Delivery page reaches that gate
# too, but only with moves this view keeps. It is the driver view in
# shared.status_transitions (single source of truth), which has no CANCELLED (F4).
# Do not edit this dict directly. Update shared/status_transitions.py instead.
DELIVERY_STATUS_TRANSITIONS = driver_delivery_transitions_as_strings()

# R10 (spec 2026-10-18-admin-order-address-change): the driver steps that answer for
# the address the driver's screen was drawn with. The staff bot sends that address id
# with these steps only, and StaffService.update_delivery_status refuses one the admin
# has since replaced (STAFF_DELIVERY_ADDRESS_CHANGED). Picked up and in transit do not
# depend on the address. The one copy, read by the backend and the bot.
ADDRESS_BOUND_DELIVERY_STATUSES = frozenset({"arrived", "delivered", "failed"})

# Why an operator cannot place a phone order for a client (`StaffService.phone_order_block`, button audit B-36),
# published on the operator search as `phone_order_blocked_reason`. The staff bot reads each as a
# `staff.operator.phone_order_blocked.<reason>` key (registered from this tuple in `staff_bot/i18n.py`); a reason not
# listed here reads `staff.operator.phone_order_blocked_generic`. The one vocabulary of the backend, the bot and the
# seed guard (`tests/unit/test_phone_order_block_reason_copy.py`).
PHONE_ORDER_BLOCK_ENTITY_SUBTYPE_UNASSIGNED = "entity_subtype_unassigned"
PHONE_ORDER_BLOCK_REASONS = (PHONE_ORDER_BLOCK_ENTITY_SUBTYPE_UNASSIGNED,)

# Order status sync when delivery status changes
DELIVERY_TO_ORDER_STATUS_SYNC = {
    'picked_up': 'out_for_delivery',
    'delivered': 'delivered',
}

# Failed delivery reasons
FAILED_DELIVERY_REASONS = [
    'customer_unavailable',
    'wrong_address',
    'customer_refused',
    'product_damaged',
    'other',
]

# Staff roles that can access the staff bot
STAFF_BOT_ROLES = ['delivery_driver', 'operator', 'sales_agent']

# Every role that makes a person staff (spec §5.1 rule 2, D13), read by
# `StaffService.is_staff` and its SQL twin `StaffService.staff_member_clause`.
# `STAFF_BOT_ROLES` above is the subset that may use the staff bot. The stored
# `user_type` never decides staff-ness.
STAFF_ROLES = ('admin', 'manager', 'operator', 'delivery_driver', 'sales_agent')

# The sales-agent event vocabulary: one definition for THREE consumers.
#
# `staff_bot/webhook_server.py::sales_event_handler` refuses anything outside
# this tuple; `staff_bot/i18n.py::_add_dynamic_family_keys` and
# `scripts/seed_staff_translations.py::_add_dynamic_keys` build
# `staff.sales.notify.<event>` from it. The key is an f-string, so the literal
# scraper behind /health cannot see it — a seventh event added in one place and
# forgotten in another either ships a humanised key tail to an agent or is
# refused at the door for a message the backend believes it delivered.
#
# Produced by `business_app/services/sales/notifications.py` (outlet events and
# the store's answer to an agent order) and by
# `business_app/tasks/sales_agent_tasks.py` (the managers' activation ping and
# the agent's morning digest).
#
# Each event is NAMED, and the tuple is built from the names (ruling 66):
# producers pass a member, and a bare-string tuple has no member to pass. A
# literal spelled at a producer is how a message gets minted, delivered and
# then refused at the door by the same tuple.
SALES_EVENT_OUTLET_APPROVED = 'outlet_approved'
SALES_EVENT_OUTLET_REJECTED = 'outlet_rejected'
SALES_EVENT_ACTIVATION_REQUESTED = 'activation_requested'
SALES_EVENT_AGENT_ORDER_CONFIRMED = 'agent_order_confirmed'
SALES_EVENT_AGENT_ORDER_DECLINED = 'agent_order_declined'
SALES_EVENT_MORNING_DIGEST = 'morning_digest'

# ---- SALES PAY ----
# The sales-agent pay vocabulary. One block with many readers: the pay models build their
# CHECKs from these tuples, the pay services and serializers publish them, and the staff bot,
# `staff_bot/i18n.py` and the staff seed build key families from them. Migration b7e3c1a95d42
# keeps frozen literal copies, as every migration must, so a member added here also needs a
# migration that widens its CHECK.
SALES_PAY_PERIOD_STATUSES = ('open', 'closed', 'approved', 'paid')
SALES_PAY_PERIOD_ACTIONS = ('close', 'recalculate', 'approve', 'mark_paid')
SALES_PAY_RATE_MODES = ('per_unit', 'percent')
SALES_PAY_LEDGER_KINDS = ('commission_credit', 'commission_reversal', 'commission_difference', 'new_outlet_bonus')
SALES_PAY_COMMISSION_KINDS = SALES_PAY_LEDGER_KINDS[:3]
# A reversal takes the order's units out of its month's count. A difference moves the order's
# level: the money level fell / rose, or a credited product's counted units fell / rose (OQ-B3,
# I-41); pay_rules.difference_cause picks one. v5 retired 'plan_changed': rates apply at month level.
SALES_PAY_REVERSAL_CAUSES = ('not_delivered', 'nothing_received')
SALES_PAY_DIFFERENCE_CAUSES = ('received_reduced', 'received_restored', 'units_reduced', 'units_restored')
SALES_PAY_PENALTY_STATUSES = ('proposed', 'confirmed', 'rejected', 'cancelled')
SALES_PAY_PENALTY_ORIGINS = ('proposal', 'direct')
SALES_PAY_ADJUSTMENT_SOURCES = ('admin', 'carry_forward')
# Where a statement's carry-in came from: last month's carried shortfall, or an owed balance
# this month nets.
SALES_PAY_CARRY_IN_SOURCES = ('carry_forward', 'owed')
SALES_PAY_OUTLET_CHECK_STATUSES = ('tracking', 'qualified', 'prior_customer', 'not_eligible', 'expired')
SALES_PAY_BONUS_RULES = ('orders_with_total', 'orders_any')
SALES_PAY_GATE_RULES = ('band', 'below_min_due')
# 'non_working' is unreachable under the seven-day default (C2, I-37); it stays for a narrowed week.
SALES_PAY_DAY_STATUSES = ('worked', 'non_working', 'holiday', 'unpaid', 'not_employed')
# 'approval' is an order held for a manager by the same-day approval hold.
SALES_PAY_PIPELINE_WAITING = ('approval', 'delivery', 'payment')
# A self-decision (an admin deciding about their own pay) names the input it touched and
# what was done to it; the statement is tagged with both.
SALES_PAY_SELF_DECISION_INPUTS = ('terms', 'employment', 'unpaid_day', 'adjustment', 'penalty', 'order_approval')
SALES_PAY_SELF_DECISION_ACTIONS = ('added', 'set', 'created', 'proposed', 'confirmed', 'cancelled', 'approved')
SALES_PAY_REASON_MIN_LENGTH = 5
# Named so producers pass a member (ruling 66). Each joins SALES_EVENTS together with its
# producer and its seeded row, never before: a member without its row fails /health.
SALES_EVENT_PAY_PENALTY_CONFIRMED = 'pay_penalty_confirmed'
SALES_EVENT_PAY_STATEMENT_APPROVED = 'pay_statement_approved'

# The states `place_order` reports for an agent's order, which the staff bot's receipt line
# renders. 'awaiting_staff_approval' is the same-day hold: an agent's second order at one
# outlet on one local day waits for a manager or an admin.
SALES_AGENT_ORDER_STATES = ('auto_confirmed', 'pending_confirmation', 'confirmed', 'awaiting_staff_approval')
SALES_EVENT_AGENT_ORDER_APPROVED = 'agent_order_approved'
SALES_EVENT_AGENT_ORDER_REJECTED = 'agent_order_rejected'

# Every sales push the staff bot's `/internal/sales-event` door accepts, in producer order: the six
# phase-2 events, then the same-day hold's two outcomes (C14), then the two pay pushes (§7.5).
# Defined HERE, below the pay block, because the C14 and pay names are defined in it.
SALES_EVENTS = (
    SALES_EVENT_OUTLET_APPROVED,
    SALES_EVENT_OUTLET_REJECTED,
    SALES_EVENT_ACTIVATION_REQUESTED,
    SALES_EVENT_AGENT_ORDER_CONFIRMED,
    SALES_EVENT_AGENT_ORDER_DECLINED,
    SALES_EVENT_MORNING_DIGEST,
    SALES_EVENT_AGENT_ORDER_APPROVED,
    SALES_EVENT_AGENT_ORDER_REJECTED,
    SALES_EVENT_PAY_PENALTY_CONFIRMED,
    SALES_EVENT_PAY_STATEMENT_APPROVED,
)

# Bottle pushes the staff bot's `/internal/bottle-event` door accepts. Produced by
# business_app/services/bottle_notifications.py; rendered by
# staff_bot/webhook_server.py::_render_bottle_event, which reads its copy by literal key.
BOTTLE_EVENT_TRANSFER_RECEIVED = 'transfer_received'
# The sender's answer once the receiver has counted (spec 2026-11-09 T4, T5); payloads documented on
# bottle_notifications.notify_transfer_outcome_to_sender.
BOTTLE_EVENT_TRANSFER_CONFIRMED = 'transfer_confirmed'
BOTTLE_EVENT_TRANSFER_DISPUTED = 'transfer_disputed'
# The sender's answer when the receiver rejected the transfer (spec 2026-11-18 §6.7), or the office cancelled it
# (`cancelled_by_office`, spec 2026-12-16 §5.4); payload documented on
# bottle_notifications.notify_transfer_rejected_to_sender.
BOTTLE_EVENT_TRANSFER_REJECTED = 'transfer_rejected'
BOTTLE_EVENT_JOIN_REQUESTED = 'join_requested'
BOTTLE_EVENT_JOIN_APPROVED = 'join_approved'
BOTTLE_EVENT_JOIN_DECLINED = 'join_declined'
# What the office did without the driver (spec 2026-12-16 §5.4, owner decision 2026-12-17), told to the driver it
# concerns: the co-driver it took off a trip, and the receiver of the transfer it cancelled. Payloads documented on
# bottle_notifications.notify_member_removed and notify_transfer_withdrawn_to_receiver.
BOTTLE_EVENT_MEMBER_REMOVED = 'member_removed'
BOTTLE_EVENT_TRANSFER_WITHDRAWN = 'transfer_withdrawn'
BOTTLE_EVENTS = (
    BOTTLE_EVENT_TRANSFER_RECEIVED,
    BOTTLE_EVENT_TRANSFER_CONFIRMED,
    BOTTLE_EVENT_TRANSFER_DISPUTED,
    BOTTLE_EVENT_TRANSFER_REJECTED,
    BOTTLE_EVENT_JOIN_REQUESTED,
    BOTTLE_EVENT_JOIN_APPROVED,
    BOTTLE_EVENT_JOIN_DECLINED,
    BOTTLE_EVENT_MEMBER_REMOVED,
    BOTTLE_EVENT_TRANSFER_WITHDRAWN,
)

# Van-stock pushes (spec 2026-11-18 §6.24): what the staff bot's stock webhook accepts.
STOCK_EVENTS = (
    "load_recorded",
    "count_recorded",
    "handover_count",
    "handover_result",
    "case_opened",
    "case_decided",
    "transfer_incoming",
    "transfer_outcome",
    "transfer_reminder",
    # The office closed a count its driver had not answered (`StockCounts.close_answer`, spec 2026-12-16 §5.4).
    "count_closed",
)
# The message of each event (`staff_bot/handlers/delivery/van_stock.render_stock_event`): `staff.stock.notify.<event>`,
# except `count_closed`, whose one sentence is its own line. THE one place the keys are named: the renderer, `/health`'s
# required keys (`staff_bot/i18n.py`) and the seed (`scripts/seed_staff_translations.py`) read them here.
STOCK_EVENT_KEYS = {
    event: "staff.stock.count_closed" if event == "count_closed" else f"staff.stock.notify.{event}"
    for event in STOCK_EVENTS
}

# The van-stock words a push, the 🚚 screen or a `STOCK_NOT_ON_BOARD` refusal prints through a key of its own,
# `<prefix>.<value>`: one key family per enum of a value the backend publishes. THE one place the families are named:
# the staff bot (`staff_bot/handlers/delivery/van_stock.py`, `staff_bot/handlers/base.py`) looks a value's enum up
# here, and `/health`'s required keys
# (`staff_bot/i18n.py`) and the seed (`scripts/seed_staff_translations.py`) enumerate the same mapping.
STOCK_LOAD_KIND_KEYS = "staff.stock.load_kind"
STOCK_COUNT_KIND_KEYS = "staff.stock.count_kind"
STOCK_CASE_KIND_KEYS = "staff.stock.case_kind"
STOCK_CASE_DECISION_KEYS = "staff.stock.case_decision"
STOCK_WRITE_OFF_REASON_KEYS = "staff.stock.write_off_reason"
STOCK_TRANSFER_STATUS_KEYS = "staff.stock.transfer_status"
# The family's one line that is no status: `cancelled` when the outcome says the office did it (`cancelled_by_office`).
STOCK_TRANSFER_CANCELLED_BY_OFFICE_KEY = f"{STOCK_TRANSFER_STATUS_KEYS}.cancelled_by_office"


class StockNoVanReason(Enum):
    """Why a driver delivers from no van (`VanStockService.vehicle_for`'s reason, spec 2026-11-18 §6.14): published as
    `reason` by `GET /staff/stock/mine` and by the `STOCK_NOT_ON_BOARD` refusal (`details.reason`). The 🚚 screen and
    the refusal say the same seeded sentence for each (`STOCK_NO_VAN_REASON_KEYS`)."""

    NO_TRIP = "no_trip"
    TRIP_NO_VEHICLE = "trip_no_vehicle"
    TRIP_REOPENED = "trip_reopened"


class VehicleOpenBlock(Enum):
    """Why a trip cannot open on a van now (`VanStockService.open_block`, spec 2026-11-18 §6.18): published as a van
    row's `block_code` on the Load screen and as `details.block_code` of BOTTLE_SESSION_VEHICLE_BLOCKED. The backend
    writes these values and the staff bot says each through its own seeded sentence (`VEHICLE_OPEN_BLOCK_KEYS`). On
    `HANDOVER_COUNT_CHANGED` the bot reads the Load screen again and asks again."""

    VEHICLE_BUSY = "vehicle_busy"
    VEHICLE_INACTIVE = "vehicle_inactive"
    STOP_UNDER_WAY = "stop_under_way"
    TRANSFER_PENDING = "transfer_pending"
    RECOUNT_PENDING = "recount_pending"
    HANDOVER_COUNT_CHANGED = "handover_count_changed"


class StockTransferBlock(Enum):
    """Why a van-stock transfer cannot be made or counted now (`VanStockService.transfer_block` and the receiver's
    answer in `services/van_stock/transfers.py`, spec 2026-11-18 §6.17): published as `details.block_code` of
    STOCK_TRANSFER_BLOCKED. The backend writes these values and the staff bot says each through its own seeded sentence
    (`STOCK_TRANSFER_BLOCK_KEYS`). `RECEIVER_NO_VEHICLE` and `SAME_VEHICLE` refuse the receiver's count but never his
    reject (`RECEIVER_MAY_STILL_REJECT`)."""

    NOT_ACCOUNTABLE = "not_accountable"
    RECEIVER_NO_VEHICLE = "receiver_no_vehicle"
    SAME_VEHICLE = "same_vehicle"
    OPEN_CASE = "open_case"
    RECOUNT_PENDING = "recount_pending"
    PROMISED_TO_STOPS = "promised_to_stops"


# The count refusals after which the receiver may still answer ❌ Olmadim (spec §6.17: on no other van he cannot
# accept, but he can reject). The backend's answer refuses only an accept with these; a reject is never blocked.
RECEIVER_MAY_STILL_REJECT = frozenset(
    {
        StockTransferBlock.RECEIVER_NO_VEHICLE.value,
        StockTransferBlock.SAME_VEHICLE.value,
    }
)


# `STOCK_NOT_ON_BOARD`'s other driver-facing reason: he is on a van, and it does not hold the units the order needs
# (`details.lines`, one per product short).
STOCK_NOT_ON_BOARD_SHORT = "short"
STOCK_NO_VAN_REASON_KEYS = "staff.stock.no_van"
# The 🚚 screen's line for a case waiting for the driver's explanation, one wording per case kind.
STOCK_SCREEN_CASE_KEYS = "staff.stock.screen.case"
# Why the trip cannot open on the van: the Load's van list and the open's refusal (`VehicleOpenBlock`).
VEHICLE_OPEN_BLOCK_KEYS = "staff.trip.van_block"
# Why a van-stock transfer is refused (`StockTransferBlock`): the Give's Send and the receiver's count.
STOCK_TRANSFER_BLOCK_KEYS = "staff.stock.transfer_block"
STOCK_COPY_FAMILIES = {
    STOCK_LOAD_KIND_KEYS: StockLoadKind,
    STOCK_COUNT_KIND_KEYS: StockCountKind,
    STOCK_CASE_KIND_KEYS: StockCaseKind,
    STOCK_CASE_DECISION_KEYS: StockCaseDecision,
    STOCK_WRITE_OFF_REASON_KEYS: StockWriteOffReason,
    STOCK_TRANSFER_STATUS_KEYS: StockTransferStatus,
    STOCK_NO_VAN_REASON_KEYS: StockNoVanReason,
    STOCK_SCREEN_CASE_KEYS: StockCaseKind,
    VEHICLE_OPEN_BLOCK_KEYS: VehicleOpenBlock,
    STOCK_TRANSFER_BLOCK_KEYS: StockTransferBlock,
}
# The families whose staff-bot renderer reads an unknown value (a newer backend's word) as the family's neutral
# `<prefix>.unknown` line, never another member's sentence (O21b; `van_stock._family(or_unknown=True)`). The bot's
# `/health` and the translation seed both require a `<prefix>.unknown` row for each.
STOCK_UNKNOWN_LINE_FAMILIES = (
    STOCK_LOAD_KIND_KEYS,
    STOCK_COUNT_KIND_KEYS,
    STOCK_TRANSFER_STATUS_KEYS,
    STOCK_SCREEN_CASE_KEYS,
)

# Driver cash expenses (spec 2026-11-17). SSOT for the vocabulary: read by the model CHECKs
# (business_app/models/driver_expense.py), the migration's FROZEN copy (pinned equal by
# tests/integration/test_driver_cash_expense_pg_constraints.py), the staff bot keyboards and key families,
# the translation seed, and the staff bot's `/internal/expense-event` webhook allowlist.
DRIVER_EXPENSE_CATEGORIES = (
    'fuel',
    'new_bottles',
    'caps',
    'labels',
    'other_supplies',
    'vehicle',
    'parking_wash',
    'other',
)
# Categories whose claim must carry a note saying what the money bought.
DRIVER_EXPENSE_NOTE_REQUIRED_CATEGORIES = ('other',)
DRIVER_EXPENSE_STATUSES = ('pending', 'approved', 'rejected', 'withdrawn')
# Pushes the office's decision sends to the driver.
DRIVER_EXPENSE_EVENT_APPROVED = 'approved'
DRIVER_EXPENSE_EVENT_APPROVED_LESS = 'approved_less'
DRIVER_EXPENSE_EVENT_REJECTED = 'rejected'
DRIVER_EXPENSE_EVENT_UNDONE = 'approval_undone'
DRIVER_EXPENSE_EVENTS = (
    DRIVER_EXPENSE_EVENT_APPROVED,
    DRIVER_EXPENSE_EVENT_APPROVED_LESS,
    DRIVER_EXPENSE_EVENT_REJECTED,
    DRIVER_EXPENSE_EVENT_UNDONE,
)

# Risk flags a driver cash-reconciliation session can carry.
#
# SSOT for a value with TWO expressions: `DriverReconciliationService.
# _build_risk_flags` PRODUCES them and the staff bot RENDERS them (via
# `staff.delivery.risk_flag.<flag>`). Adding a flag in the service without a
# translation used to print the bare snake_case identifier onto a driver's
# money screen in every language, so the producer, the translation catalog and
# the bot's required-key set all read this list.
RECONCILIATION_RISK_FLAGS = [
    'cash_on_hand_escalation',
    'cash_on_hand_warning',
    'repeated_mismatch_pattern',
    'submission_overdue',
    'reconciliation_warning_due',
]

# Ceiling for a single truck load-out.
#
# SSOT for a value with TWO enforcement points: the staff bot refuses it at the
# keypad, where the driver can still be told what was wrong with what they
# typed, and `DriverBottleSessionOpenRequest` refuses it at the HTTP boundary,
# so a direct API call, a replayed request or any future client is bounded too.
# A bot-only bound is a bound the backend does not have:
# `DriverBottleSession.bottles_loaded` is a 4-byte PostgreSQL integer, so an
# unbounded count -- a phone number typed into the quantity box -- reached the
# depot as a DataError 500 with no hint in it.
#
# 500 x 18.9 l is ~9.5 tonnes, far past any van on this fleet, and ~4 million
# times below the column's own ceiling (2147483647): anything past this number
# is a typo, not a shift, and no keypad slip reaches the column.
MAX_BOTTLES_PER_SESSION = 500

# Ceiling for the end-of-shift RETURN count -- a STORAGE bound, not a business
# rule. It says nothing about how many bottles a driver may hand back, and it
# refuses no return a driver could actually be holding.
#
# Deliberately NOT `MAX_BOTTLES_PER_SESSION`: over-returning is legitimate on
# this side. Everything the truck left with PLUS every empty collected at a
# door comes back through this one field, and a place can be over-returned all
# on its own (tests/unit/test_staff_bot_over_returned.py), so a
# business-plausibility ceiling of any size would eventually turn away a real
# shift. The only thing left to refuse is a number the storage cannot carry:
# `DriverBottleSession.bottles_returned_to_warehouse` is a 4-byte PostgreSQL
# integer, so a keypad slip -- a phone number typed into the quantity box --
# reached the depot as a DataError 500 with no hint in it, exactly as it did on
# the load side before MAX_BOTTLES_PER_SESSION existed.
#
# The number is the column's own ceiling (2147483647) less one full load-out of
# headroom, because `DriverBottleSession.compute_discrepancy` subtracts this
# count from what the session carried and stores the result in another 4-byte
# column: reserving what a session may legally have loaded keeps BOTH writes
# inside the type for every value this bound admits. What it turns away starts
# at ~2.1 BILLION bottles -- over 4 million full truck load-outs handed back at
# one depot in one shift -- so nothing but a typo can reach it.
#
# Enforced twice, like the load-out ceiling: the staff bot refuses it at the
# keypad, where the driver can still be told what was wrong with what they
# typed, and `DriverBottleSessionCloseRequest` / `AdminForceCloseSessionRequest`
# refuse it at the HTTP boundary, so a direct API call, a replayed request or
# any future client is bounded too. The driver-to-driver transfer bodies' count
# fields (send, count, admin resolve) carry it as well, for the same storage
# reason: each count lands in a 4-byte transfer or session column.
BOTTLE_RETURN_COLUMN_CEILING = 2_147_483_647 - MAX_BOTTLES_PER_SESSION
