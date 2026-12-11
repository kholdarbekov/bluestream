"""
Application constants for the Water Business Platform
"""

from enum import Enum

from shared.constants import DISPLAY_TIMEZONE


class PaymentMethodType(Enum):
    """Payment method type enumeration"""

    INSTANT = "instant"  # Cash, immediate payment
    CARD_PAYMENT = "card_payment"  # Credit/debit cards
    DIGITAL_WALLET = "digital_wallet"  # Payme, Click
    POINTS = "points"  # Loyalty points
    ACCOUNT_BALANCE = "account_balance"  # Business account


class NotificationType(Enum):
    """Notification type enumeration"""

    # Order notification types
    ORDER_CONFIRMATION = "order_confirmation"
    ORDER_STATUS_UPDATE = "order_status_update"
    ORDER_UPDATE = "order_update"
    ORDER_EDITED = "order_edited"

    # Delivery notification types
    DELIVERY_UPDATE = "delivery_update"
    DELIVERY_REMINDER = "delivery_reminder"
    # An admin moved the delivery to another date. A type of its own, not
    # DELIVERY_UPDATE: that one is gated to the in_transit/arrived milestones, and
    # OrderScheduleService.customer_already_notified (R13) looks up an earlier
    # notice by this exact value.
    DELIVERY_RESCHEDULED = "delivery_rescheduled"

    # Payment notification types
    PAYMENT_CONFIRMATION = "payment_confirmation"

    # Subscription notification types
    SUBSCRIPTION_REMINDER = "subscription_reminder"
    SUBSCRIPTION_CREATED = "subscription_created"
    SUBSCRIPTION_CANCELLED = "subscription_cancelled"
    # The customer notices of spec 2026-10-23 §9 (business_app/services/customer_notices.py). Telegram goes
    # through the customer bot's /internal/customer-notice route; these types are the EMAIL half (a file
    # template each, EmailTemplateService.TEMPLATE_MAPPING) and name the kind on that route.
    SUBSCRIPTION_ORDER_CREATED = "subscription_order_created"
    SUBSCRIPTION_DELIVERY_SKIPPED = "subscription_delivery_skipped"
    SUBSCRIPTION_PAID_ORDER_KEPT = "subscription_paid_order_kept"
    ORDER_PAYMENT_EXPIRED = "order_payment_expired"
    PREPAYMENT_RETURNED = "prepayment_returned"
    # The price-change announcement and its reminder (spec 2026-11-16 §5.3).
    PRICE_CHANGE_ANNOUNCEMENT = "price_change_announcement"
    PRICE_CHANGE_REMINDER = "price_change_reminder"
    # A slot write changed the subscription's delivery time or day (spec 2026-10-27 §6.5). A VARCHAR(50) column:
    # no migration.
    SUBSCRIPTION_SCHEDULE_CHANGED = "subscription_schedule_changed"
    # The unfinished address / checkout reminders' email half (spec 2026-12-10 §8; customer_notices.send_nudge).
    # The registration-closed reminder is Telegram only and has no type here. A VARCHAR(50) column: no migration.
    NUDGE_ADDRESS = "nudge_address"
    NUDGE_CART = "nudge_cart"

    # Promotional notification types
    PROMOTIONAL = "promotional"

    # System notification types
    SYSTEM = "system"
    SYSTEM_ALERT = "system_alert"

    # Authentication notification types
    EMAIL_VERIFICATION = "email_verification"
    PASSWORD_RESET = "password_reset"

    # Security notification types
    SECURITY = "security"  # Security alerts (password changes, suspicious activity)

    # Loyalty notification types
    LOYALTY_REWARD = "loyalty_reward"
    REWARD_REDEEMED = "reward_redeemed"
    # Distinct types so a tier change / expiry never borrows the "AquaCoins
    # earned" template and leaks its unfilled {points}/{balance} placeholders.
    LOYALTY_TIER_UPGRADE = "loyalty_tier_upgrade"
    LOYALTY_TIER_DOWNGRADE = "loyalty_tier_downgrade"
    LOYALTY_POINTS_EXPIRED = "loyalty_points_expired"

    # Reorder reminders (spec 2026-10-09 §7.4): the email half of a lapsed-customer reminder.
    # Courtesy copy, so placeholder-strict. Deliberately in NO preference group: a group toggle
    # would be a second opt-out that decides nothing (the one opt-out is
    # reorder_reminder_settings).
    REORDER_REMINDER = "reorder_reminder"
    # The morning digest of new Lapsed-customers escalations to admins and managers (spec §9.2).
    # Placeholder-strict like the reminder, and in NO preference group either: staff cannot opt
    # out of it, so a toggle for it would decide nothing.
    REORDER_ESCALATION_DIGEST = "reorder_escalation_digest"


class NotificationChannel(Enum):
    """Notification channel enumeration"""

    EMAIL = "email"
    SMS = "sms"
    TELEGRAM = "telegram"
    PUSH = "push"
    IN_APP = "in_app"


class ProductCategory(Enum):
    """Product category enumeration"""

    DRINKING_WATER = "drinking_water"
    SPARKLING_WATER = "sparkling_water"
    FLAVORED_WATER = "flavored_water"
    ALKALINE_WATER = "alkaline_water"
    DISTILLED_WATER = "distilled_water"
    SPRING_WATER = "spring_water"


class ProductSize(Enum):
    """Product size enumeration"""

    SMALL = "0.5L"
    MEDIUM = "1L"
    LARGE = "1.5L"
    EXTRA_LARGE = "5L"
    BULK = "19L"


class Priority(Enum):
    """Priority enumeration"""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class DeliveryType(Enum):
    """Delivery type enumeration"""

    STANDARD = "standard"
    EXPRESS = "express"
    SCHEDULED = "scheduled"
    EMERGENCY = "emergency"


class DiscountType(Enum):
    """Discount type enumeration"""

    PERCENTAGE = "percentage"
    FIXED_AMOUNT = "fixed_amount"
    FREE_DELIVERY = "free_delivery"
    BUY_ONE_GET_ONE = "bogo"


class LoyaltyActionType(Enum):
    """Loyalty action type enumeration"""

    PURCHASE = "purchase"
    REFERRAL = "referral"
    REVIEW = "review"
    SOCIAL_SHARE = "social_share"
    BIRTHDAY_BONUS = "birthday_bonus"
    WELCOME_BONUS = "welcome_bonus"
    STREAK_BONUS = "streak_bonus"
    CONSECUTIVE_STREAK_BONUS = "consecutive_streak_bonus"
    SURPRICE_REWARD = "surprise_reward"


class LoyaltyTransactionType(Enum):
    """Loyalty transaction type enumeration"""

    EARNED = "earned"
    REDEEMED = "redeemed"
    EXPIRED = "expired"
    BONUS = "bonus"
    ADJUSTMENT = "adjustment"


class RewardStatus(Enum):
    """Reward status enumeration"""

    AVAILABLE = "available"
    CLAIMED = "claimed"
    EXPIRED = "expired"
    USED = "used"
    CANCELLED = "cancelled"


# Free-delivery reward constants removed (loyalty SSOT, Phase 2): the free-delivery
# reward is a LoyaltyReward DB row (is_system_reward), not a hardcoded constant.


# Membership tiers are owned entirely by the LoyaltyTierConfig model (DB, single
# source of truth) — the former MembershipTier enum and MEMBERSHIP_TIERS fallback
# dict were removed (loyalty SSOT, Unit D). Use LoyaltyService.get_tiers() /
# LoyaltyTierConfig.get_all_tiers().


class NotificationStatus(Enum):
    """Notification status enumeration"""

    PENDING = "pending"
    SENT = "sent"
    DELIVERED = "delivered"
    FAILED = "failed"
    READ = "read"


class NotificationChannelType(Enum):
    """Notification channel type enumeration"""

    EMAIL = "email"
    SMS = "sms"
    PUSH = "push"
    IN_APP = "in_app"
    TELEGRAM = "telegram"


class PriceRuleType(Enum):
    BULK_DISCOUNT = "bulk_discount"
    VIP_DISCOUNT = "vip_discount"
    LOYALTY_DISCOUNT = "loyalty_discount"
    SEASONAL_DISCOUNT = "seasonal_discount"
    TIME_BASED = "time_based"


class FileType(Enum):
    """File type enumeration"""

    IMAGE = "image"
    DOCUMENT = "document"
    VIDEO = "video"
    AUDIO = "audio"


class LogLevel(Enum):
    """Log level enumeration"""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


# Payme Integration Constants
class PaymeState(Enum):
    """Payme Transaction States"""

    CREATED = 1
    COMPLETED = 2
    CANCELLED = -1
    REFUNDED = -2


class PaymeErrors:
    """Payme Error Codes"""

    INTERNAL_ERROR = -32400
    INVALID_AMOUNT = -31001
    TRANSACTION_NOT_FOUND = -31003
    UNABLE_TO_CANCEL = -31007
    OPERATION_NOT_ALLOWED = -31008
    ORDER_NOT_FOUND = -31050
    ORDER_ALREADY_PAID = -31051
    ORDER_HAS_PENDING_PAYMENT = -31052
    AUTH_FAILED = -32504
    METHOD_NOT_FOUND = -32601
    NON_POST_REQUEST = -32300
    JSON_PARSE_ERROR = -32700
    JSON_VALIDATION_ERROR = -32600


DELIVERY_ZONES = {
    "CENTRAL": {"name": "Central Tashkent", "fee": 0, "radius": 5},
    "INNER": {"name": "Inner Districts", "fee": 3000, "radius": 10},
    "OUTER": {"name": "Outer Districts", "fee": 5000, "radius": 20},
}


# Pagination Constants
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100

# File Upload Constants
MAX_FILE_SIZE = 16 * 1024 * 1024  # 16MB
ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}

# The order source a sales agent's order carries. One constant for the writer
# (`visit_service.place_order`), the staff-source guard (`STAFF_ORDER_SOURCES`) and pay
# attribution: a second spelling would attribute no order to any agent.
ORDER_SOURCE_SALES_AGENT = "sales_agent"

# Format: {PREFIX}_{SEQUENCE}_{YY} e.g., TG_000042_26
ORDER_SOURCE_PREFIXES = {
    "telegram": "TG",  # Telegram bot orders
    "web": "WB",  # Web application orders
    "phone": "CC",  # Contact center / phone orders
    "admin": "AD",  # Admin-created orders
    "api": "AP",  # Direct API orders
    "mobile": "MB",  # Mobile app orders (future)
    ORDER_SOURCE_SALES_AGENT: "SA",  # Sales-agent orders placed on a store's behalf at a visit
}

# The sources a customer's own checkout can carry: the Telegram bot and the website. Only these
# are tier-discount eligible (`LoyaltyService.quote_tier_discount`, spec 2026-10-23 §2); an order
# staff enter on the customer's behalf never is.
SELF_SERVICE_ORDER_SOURCES = frozenset({"telegram", "web"})

# Regex Patterns
PATTERNS = {
    "PHONE_UZ": r"^\+998[0-9]{9}$",
    "EMAIL": r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$",
    "PASSWORD": r"^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)[a-zA-Z\d@$!%*?&]{8,}$",
    # Keep the alternation in step with ORDER_SOURCE_PREFIXES above.
    "ORDER_NUMBER": r"^(TG|WB|CC|AD|AP|MB|SA)_\d{6}_\d{2}$",  # e.g., TG_000042_26
    "TRACKING_CODE": r"^TR[A-Z0-9]{8}$",
}

# Default Values
DEFAULTS = {
    "LANGUAGE": "en",
    "CURRENCY": "UZS",
    "TIMEZONE": DISPLAY_TIMEZONE,
    "PAGE_SIZE": DEFAULT_PAGE_SIZE,
    # DELIVERY_FEE and LOYALTY_POINTS_RATIO removed — both live in
    # shared/business_config.py (single source of truth).
    "SESSION_DURATION": 3600,
}
