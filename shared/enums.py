"""
Shared enum definitions for the Water Business Platform.
Canonical source of truth for enums used across backend, bot, and admin services.

Import directly from this module — never via business_app.utils.constants.
"""
from enum import Enum
from typing import Mapping, Tuple


class OrderStatus(Enum):
    """Order status enumeration"""
    PENDING = 'pending'
    CONFIRMED = 'confirmed'
    PREPARING = 'preparing'
    OUT_FOR_DELIVERY = 'out_for_delivery'
    DELIVERED = 'delivered'
    CANCELLED = 'cancelled'
    RETURNED = 'returned'


class PaymentStatus(Enum):
    """Payment status enumeration"""
    PENDING = 'pending'
    PARTIALLY_PAID = 'partially_paid'
    PROCESSING = 'processing'
    COMPLETED = 'completed'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    REFUNDED = 'refunded'
    PARTIALLY_REFUNDED = 'partially_refunded'


class PaymentMethod(Enum):
    """Payment method enumeration"""
    CASH = 'cash'
    CARD = 'card'
    PAYME = 'payme'
    CLICK = 'click'
    LOYALTY_POINTS = 'loyalty_points'
    BUSINESS_ACCOUNT = 'business_account'


class FiscalizationStatus(Enum):
    """Canonical fiscalization state for payment receipts."""

    NOT_REQUIRED = 'not_required'
    PENDING = 'pending'
    PROCESSING = 'processing'
    COMPLETED = 'completed'
    FAILED = 'failed'


class MarkingCodeStatus(Enum):
    """Current lifecycle state of a product marking code."""

    AVAILABLE = 'available'
    RESERVED = 'reserved'
    USED = 'used'
    ARCHIVED = 'archived'


class MarkingCodeLedgerEventType(Enum):
    """Audit/event history for marking code inventory transitions."""

    CREATED = 'created'
    IMPORTED = 'imported'
    RESERVED = 'reserved'
    RELEASED = 'released'
    USED = 'used'
    UTILISED = 'utilised'
    ARCHIVED = 'archived'
    RESTORED = 'restored'


class CashCollectionSource(Enum):
    """COD cash collection source enumeration."""

    DELIVERY_COMPLETION = 'delivery_completion'
    NEXT_DELIVERY = 'next_delivery'
    STANDALONE_MEETING = 'standalone_meeting'
    ADMIN_ADJUSTMENT = 'admin_adjustment'
    PERSONAL_CARD_TRANSFER = 'personal_card_transfer'
    BACKFILL = 'backfill'


class DriverCashSessionStatus(Enum):
    """Driver cash reconciliation session state."""

    OPEN = 'open'
    PARTIAL = 'partial'
    SUBMITTED = 'submitted'
    VERIFIED = 'verified'
    MISMATCH = 'mismatch'
    OVERDUE = 'overdue'
    RESOLVED = 'resolved'
    FORCE_CLOSED = 'force_closed'  # Admin override closing a stuck active session


class DeliveryStatus(Enum):
    """Delivery status enumeration"""
    SCHEDULED = 'scheduled'
    PENDING = 'pending'
    ASSIGNED = 'assigned'
    PICKED_UP = 'picked_up'
    IN_TRANSIT = 'in_transit'
    ARRIVED = 'arrived'
    DELIVERED = 'delivered'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    RETURNED = 'returned'
    # Released to drivers once, now held for the later day an admin moved it to. Always
    # driverless and never claimable: OrderScheduleService puts a row here and the release task
    # takes it out (R3 of docs/superpowers/specs/2026-09-23-admin-order-reschedule-design.md).
    # Last, because Postgres `ADD VALUE` appends the label (migration d7e8f9a0b1c2).
    RESCHEDULED = 'rescheduled'


class AssignmentSource(Enum):
    """How a driver came to own a delivery — for audit/notes, not behavior gating
    beyond what assign_driver's explicit flags express."""
    BOT_SELF_ACCEPT = "bot_self_accept"
    ADMIN_ASSIGN = "admin_assign"
    ADMIN_BULK = "admin_bulk"
    AUTO = "auto"
    ADMIN_DISPATCH = "admin_dispatch"
    REASSIGN = "reassign"


class SubscriptionStatus(Enum):
    """Subscription status enumeration"""
    ACTIVE = 'active'
    PAUSED = 'paused'
    CANCELLED = 'cancelled'
    EXPIRED = 'expired'
    TRIAL = 'trial'


# A subscription that still supplies the customer: reorder reminders leave them alone (spec
# 2026-10-09 §5 E4). The ~10 older inline `ACTIVE or PAUSED` checks are a §18 follow-up.
LIVE_SUBSCRIPTION_STATUSES = frozenset({SubscriptionStatus.ACTIVE, SubscriptionStatus.PAUSED})


class SubscriptionFrequency(Enum):
    """Subscription frequency enumeration"""
    DAILY = 'daily'
    WEEKLY = 'weekly'
    BIWEEKLY = 'biweekly'
    MONTHLY = 'monthly'


class UserRole(Enum):
    """User role enumeration"""
    CUSTOMER = 'customer'
    ADMIN = 'admin'
    MANAGER = 'manager'
    DELIVERY_DRIVER = 'delivery_driver'
    OPERATOR = 'operator'
    SALES_AGENT = 'sales_agent'


class UserType(Enum):
    """Top-level actor classification for users."""
    INDIVIDUAL = 'individual'
    ENTITY = 'entity'
    STAFF = 'staff'


class EntitySubtype(Enum):
    """Subtype distinguishing real corporate workplaces from grocery-store retail accounts.

    Only meaningful when the parent user has user_type=ENTITY.
    Workplaces use the prepaid bottle-unit ledger (BUSINESS_ACCOUNT payment).
    Grocery stores pay cash/card on or after delivery and track debt in money.
    """
    WORKPLACE = 'workplace'
    GROCERY_STORE = 'grocery_store'


class CorporateContractTrackingMode(Enum):
    """How a corporate contract's prepayment account tracks balances.

    UNITS  -- per-product bottle-unit ledger (workplace, original behavior).
    AMOUNT -- single money-only ledger on the account (grocery store).
    """
    UNITS = 'units'
    AMOUNT = 'amount'


class UserStatus(Enum):
    """User status enumeration"""
    ACTIVE = 'active'
    INACTIVE = 'inactive'
    BANNED = 'banned'
    PENDING_VERIFICATION = 'pending_verification'


class TryoutStatus(Enum):
    """Try-out lifecycle status."""
    DRAFT = 'draft'
    SCHEDULED = 'scheduled'
    ACTIVE = 'active'
    CLOSED = 'closed'
    CANCELLED = 'cancelled'


class TryoutOutcome(Enum):
    """Commercial outcome of a try-out."""
    PENDING = 'pending'
    CONVERTED = 'converted'
    DECLINED = 'declined'


class TryoutTaskType(Enum):
    """Operational task type for try-outs."""
    HANDOFF = 'handoff'
    PICKUP = 'pickup'


class TryoutTaskStatus(Enum):
    """Driver task status for try-outs."""
    OPEN = 'open'
    ASSIGNED = 'assigned'
    COMPLETED = 'completed'
    CANCELLED = 'cancelled'


class TryoutBottleLedgerEventType(Enum):
    """Bottle custody ledger event type."""
    HANDOFF = 'handoff'
    PICKUP = 'pickup'
    ADJUSTMENT = 'adjustment'
    VOID = 'void'
    TRANSFER = 'transfer'


class UserGender(Enum):
    """User gender enumeration"""
    MALE = 'male'
    FEMALE = 'female'
    UNKNOWN = 'unknown'


class BottleLedgerEventType(Enum):
    """Returnable bottle ledger event type."""
    DELIVERY = 'delivery'
    RETURN_ON_DELIVERY = 'return_on_delivery'
    STANDALONE_COLLECTION = 'standalone_collection'
    ADMIN_ADJUSTMENT = 'admin_adjustment'
    FINE_ISSUED = 'fine_issued'
    FINE_REVERSED = 'fine_reversed'
    FINE_PAID = 'fine_paid'
    INITIAL_BALANCE = 'initial_balance'
    TRYOUT_TRANSFER = 'tryout_transfer'


class BottleFineStatus(Enum):
    """Returnable bottle fine status."""
    PENDING = 'pending'
    INVOICED = 'invoiced'
    PAID = 'paid'
    WAIVED = 'waived'


class DriverBottleSessionStatus(Enum):
    """Driver bottle trip session lifecycle states.

    A driver opens a session when loading from the warehouse and closes it
    when returning. Only one OPEN session per driver is allowed at a time.
    """
    OPEN         = 'open'          # Active trip, bottles loaded from WH
    CLOSED       = 'closed'        # Returned to WH, discrepancy computed
    FORCE_CLOSED = 'force_closed'  # Admin override for an abandoned session
    CANCELLED    = 'cancelled'     # Admin: session opened but no bottles loaded


class DriverBottleTransferStatus(Enum):
    """Status of a driver-to-driver mid-route bottle transfer."""
    PENDING   = 'pending'    # Sender submitted; receiver not yet confirmed
    CONFIRMED = 'confirmed'  # Receiver accepted the declared quantity
    DISPUTED  = 'disputed'   # Receiver claims a different quantity
    RESOLVED  = 'resolved'   # Admin arbitrated the dispute
    REJECTED  = 'rejected'   # Receiver refused the hand-over; units go back to the sender's trip


class DriverSessionMembershipStatus(Enum):
    """Lifecycle state for a driver joining another driver's open bottle session.

    A driver who does not have their own OPEN session may join a colleague's
    session (e.g. two drivers sharing the same truck).  While ACTIVE the
    member driver's order acceptances are validated against and tallied to the
    owner's session.  At most ONE active membership is allowed per driver at
    any time (enforced via a partial unique index).
    """
    ACTIVE  = 'active'   # Member is currently using the owner's session
    LEFT    = 'left'     # Member voluntarily left the session
    REVOKED = 'revoked'  # Session was closed/force-closed; membership auto-terminated


class SupportMessageType(Enum):
    """Kind of payload a support message carries.

    Shared because the customer bot produces these values and the backend
    validates them; `shared/` is the only tree mounted into both containers.
    """
    TEXT = 'text'
    PHOTO = 'photo'
    DOCUMENT = 'document'
    LOCATION = 'location'
    VOICE = 'voice'
    VIDEO = 'video'
    VIDEO_NOTE = 'video_note'
    AUDIO = 'audio'
    # A sticker/animation/anything else. Recorded with a type label and NO
    # payload, so the admin sees "the customer sent something" instead of an
    # unexplained silence they will misread.
    UNSUPPORTED = 'unsupported'


class ProductCategoryKind(Enum):
    """What a product category sells. Accessories (pumps, handles) are cash-only van stock, never trip water."""

    WATER = "water"
    ACCESSORY = "accessory"


class StockPlace(Enum):
    """Where a unit of accessory stock can be. `warehouse` and `vehicle` hold a balance; the rest are the other
    end of a movement (units on the way, held by a case, sold, gone)."""

    WAREHOUSE = "warehouse"
    VEHICLE = "vehicle"
    TRANSIT = "transit"
    CASE = "case"
    ORDER = "order"
    OUTSIDE = "outside"
    WRITTEN_OFF = "written_off"
    UNPLACED = "unplaced"


class StockMovementType(Enum):
    RECEIPT = "receipt"
    FOUND = "found"
    LOAD = "load"
    RETURN = "return"
    DELIVERY = "delivery"
    TO_CASE = "to_case"
    FROM_CASE = "from_case"
    WRITE_OFF = "write_off"
    CORRECTION = "correction"
    TRANSFER_SEND = "transfer_send"
    TRANSFER_RECEIVE = "transfer_receive"
    TRANSFER_RETURN = "transfer_return"


class StockWriteOffReason(Enum):
    DAMAGED = "damaged"
    LOST = "lost"
    THEFT_REPORTED = "theft_reported"
    ENTRY_ERROR = "entry_error"
    CHARGED = "charged"


class StockCountKind(Enum):
    OFFICE = "office"
    HANDOVER = "handover"
    RECOUNT = "recount"


class StockCountAnswer(Enum):
    AGREED = "agreed"
    DISAGREED = "disagreed"


class StockLoadKind(Enum):
    LOAD = "load"
    RETURN = "return"
    CORRECTION = "correction"


class StockLoadAnswer(Enum):
    CORRECT = "correct"
    NOT_CORRECT = "not_correct"


class StockCaseKind(Enum):
    VAN_SHORT = "van_short"
    VAN_OVER = "van_over"
    LOAD_DISPUTED = "load_disputed"
    DELIVERED_UNRECORDED = "delivered_unrecorded"
    TRANSFER_SHORT = "transfer_short"
    TRANSFER_OVER = "transfer_over"
    WAREHOUSE_SHORT = "warehouse_short"
    WAREHOUSE_OVER = "warehouse_over"


class StockCaseStatus(Enum):
    OPEN = "open"
    DECIDED = "decided"
    SUPERSEDED = "superseded"


class StockCaseDecision(Enum):
    FOUND = "found"
    COUNTING_ERROR = "counting_error"
    CHARGE = "charge"
    WRITE_OFF = "write_off"
    LOAD_NOT_RECORDED = "load_not_recorded"
    NOT_COMPANY_STOCK = "not_company_stock"
    RECORDED_RIGHT = "recorded_right"
    CORRECTED = "corrected"
    BACK_TO_SENDER = "back_to_sender"
    RECEIVER_HAS_THEM = "receiver_has_them"
    SUPERSEDED = "superseded"


class StockTransferStatus(Enum):
    PENDING = "pending"
    RECEIVED = "received"
    DIFFERENT = "different"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


# Spec 2026-11-18 §6.16: the decisions each case kind allows. THE one table: the model CHECK, the migration's
# frozen copy and VanStockService.case_rules read it, and nothing else lists decisions. `superseded` is the
# system's own closing of a van count's cases when the driver disagrees, so only the van kinds carry it.
STOCK_CASE_DECISIONS: Mapping[str, Tuple[str, ...]] = {
    StockCaseKind.VAN_SHORT.value: (
        StockCaseDecision.FOUND.value,
        StockCaseDecision.COUNTING_ERROR.value,
        StockCaseDecision.CHARGE.value,
        StockCaseDecision.WRITE_OFF.value,
        StockCaseDecision.SUPERSEDED.value,
    ),
    StockCaseKind.VAN_OVER.value: (
        StockCaseDecision.FOUND.value,
        StockCaseDecision.LOAD_NOT_RECORDED.value,
        StockCaseDecision.COUNTING_ERROR.value,
        StockCaseDecision.SUPERSEDED.value,
    ),
    StockCaseKind.LOAD_DISPUTED.value: (
        StockCaseDecision.RECORDED_RIGHT.value,
        StockCaseDecision.CORRECTED.value,
    ),
    StockCaseKind.DELIVERED_UNRECORDED.value: (
        StockCaseDecision.LOAD_NOT_RECORDED.value,
        StockCaseDecision.NOT_COMPANY_STOCK.value,
    ),
    StockCaseKind.TRANSFER_SHORT.value: (
        StockCaseDecision.BACK_TO_SENDER.value,
        StockCaseDecision.RECEIVER_HAS_THEM.value,
        StockCaseDecision.WRITE_OFF.value,
    ),
    StockCaseKind.TRANSFER_OVER.value: (
        StockCaseDecision.CORRECTED.value,
        StockCaseDecision.COUNTING_ERROR.value,
    ),
    StockCaseKind.WAREHOUSE_SHORT.value: (
        StockCaseDecision.FOUND.value,
        StockCaseDecision.COUNTING_ERROR.value,
        StockCaseDecision.WRITE_OFF.value,
    ),
    StockCaseKind.WAREHOUSE_OVER.value: (
        StockCaseDecision.FOUND.value,
        StockCaseDecision.COUNTING_ERROR.value,
    ),
}


class EmailContentState:
    """How much of an incoming email could be read. Plain strings, because the column is a plain string."""
    FULL = "full"
    CUT = "cut"
    HEADERS_ONLY = "headers_only"
    UNREADABLE = "unreadable"
