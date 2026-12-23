"""
Admin Serializers for the Water Business Platform using Pydantic v2
This file contains Pydantic models for admin-related data serialization
"""

import logging
from datetime import datetime, date, UTC
from typing import Dict, Any, Optional, List, Union, Literal
from enum import Enum
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator, ConfigDict
from pydantic.alias_generators import to_camel
from business_app.models.product import Product, ProductCategory
from business_app.models.order import Order
from business_app.models.user import User
from business_app.services.stock_ownership import available_stock, stock_owner, stock_status
from business_app.utils.user_types import normalize_user_type
from business_app.utils.constants import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from business_app.utils.delivery_window import format_delivery_window
from business_app.serializers.types import MoneyFloat


class UserRole(str, Enum):
    CUSTOMER = "customer"
    ADMIN = "admin"
    SUPER_ADMIN = "super_admin"
    MANAGER = "manager"
    SUPPORT = "support"
    DELIVERY_PERSON = "delivery_person"


class UserStatus(str, Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"
    BANNED = "banned"
    PENDING = "pending"


class OrderStatus(str, Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    PROCESSING = "processing"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class AdminActionType(str, Enum):
    USER_STATUS_CHANGE = "user_status_change"
    ORDER_STATUS_CHANGE = "order_status_change"
    PRODUCT_UPDATE = "product_update"
    STOCK_ADJUSTMENT = "stock_adjustment"
    BULK_ACTION = "bulk_action"
    SYSTEM_CONFIG = "system_config"
    REPORT_GENERATION = "report_generation"
    PROMOTION_MANAGEMENT = "promotion_management"


class ReportType(str, Enum):
    SALES_SUMMARY = "sales_summary"
    CUSTOMER_REPORT = "customer_report"
    PRODUCT_PERFORMANCE = "product_performance"
    DELIVERY_REPORT = "delivery_report"
    FINANCIAL_SUMMARY = "financial_summary"
    USER_ACTIVITY = "user_activity"
    INVENTORY_REPORT = "inventory_report"
    ANALYTICS_REPORT = "analytics_report"


class UserAdminSchema(BaseModel):
    """User admin schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    email: str
    phone: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    role: UserRole
    status: UserStatus
    email_verified: bool = Field(default=False)
    phone_verified: bool = Field(default=False)
    created_at: Optional[datetime] = None
    last_login: Optional[datetime] = None
    last_activity_at: Optional[datetime] = None

    # Admin-specific fields
    login_attempts: int = Field(default=0)
    is_locked: bool = Field(default=False)
    locked_until: Optional[datetime] = None
    two_factor_enabled: bool = Field(default=False)
    cod_debt_check_exempt: bool = Field(default=False)

    # Statistics
    total_orders: int = Field(default=0)
    total_spent: MoneyFloat = Field(default=0)
    average_order_value: MoneyFloat = Field(default=0)
    lifetime_value: MoneyFloat = Field(default=0)
    loyalty_points: int = Field(default=0)
    referral_count: int = Field(default=0)


class UserListAdminSchema(BaseModel):
    """User list admin schema"""

    users: List[UserAdminSchema]
    total: int
    page: int
    per_page: int
    pages: int
    filters_applied: Dict[str, Any] = Field(default_factory=dict)


class OrderAdminSchema(BaseModel):
    """Order admin schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    order_number: str
    user_id: int
    customer_name: Optional[str] = None
    customer_email: Optional[str] = None
    customer_phone: Optional[str] = None
    status: OrderStatus
    total_amount: MoneyFloat
    tax_amount: MoneyFloat = Field(default=0)
    discount_amount: MoneyFloat = Field(default=0)
    delivery_fee: MoneyFloat = Field(default=0)
    payment_method: Optional[str] = None
    payment_status: Optional[str] = None
    is_subscription_order: bool = Field(default=False)
    subscription_id: Optional[int] = None
    delivery_date: Optional[date] = None
    delivery_window: Optional[Dict[str, Any]] = None
    awaiting_release: bool = Field(default=False)
    release_at: Optional[datetime] = None
    delivery_address: Optional[str] = None
    special_instructions: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    # Order items summary
    item_count: int = Field(default=0)
    items_summary: List[Dict[str, Any]] = Field(default_factory=list)

    # Delivery information
    delivery_person_name: Optional[str] = None
    tracking_number: Optional[str] = None

    # Admin notes
    admin_notes: Optional[str] = None
    priority_level: str = Field(default="normal")


class OrderListAdminSchema(BaseModel):
    """Order list admin schema"""

    orders: List[OrderAdminSchema]
    total: int
    page: int
    per_page: int
    pages: int
    total_revenue: MoneyFloat = Field(default=0)
    filters_applied: Dict[str, Any] = Field(default_factory=dict)


class DeliveryPersonAdminSchema(BaseModel):
    """Delivery person admin schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    user_id: int
    full_name: str
    phone: str
    email: Optional[str] = None
    vehicle_type: str
    vehicle_number: Optional[str] = None
    license_number: Optional[str] = None
    is_active: bool = Field(default=True)
    is_available: bool = Field(default=True)
    current_location_lat: Optional[float] = None
    current_location_lng: Optional[float] = None
    last_location_update: Optional[datetime] = None

    # Performance metrics
    total_deliveries: int = Field(default=0)
    successful_deliveries: int = Field(default=0)
    failed_deliveries: int = Field(default=0)
    success_rate: float = Field(default=0.0)
    average_rating: float = Field(default=0.0)
    rating_count: int = Field(default=0)
    average_delivery_time: Optional[float] = None  # in minutes
    on_time_percentage: float = Field(default=0.0)

    # Current workload
    active_deliveries: int = Field(default=0)
    pending_deliveries: int = Field(default=0)

    # Admin fields
    hire_date: Optional[date] = None
    employee_id: Optional[str] = None
    emergency_contact: Optional[str] = None
    monthly_earnings: MoneyFloat = Field(default=0)

    # Status
    verification_status: str = Field(default="verified")
    background_check_status: str = Field(default="passed")


class AuditLogSchema(BaseModel):
    """Audit log schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    admin_id: int
    admin_name: Optional[str] = None
    action: AdminActionType
    target_type: Optional[str] = None  # user, order, product, etc.
    target_id: Optional[int] = None
    details: Optional[str] = None
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    created_at: datetime

    # Additional context
    before_data: Optional[Dict[str, Any]] = None
    after_data: Optional[Dict[str, Any]] = None
    risk_level: str = Field(default="low")  # low, medium, high


class AuditLogListSchema(BaseModel):
    """Audit log list schema"""

    logs: List[AuditLogSchema]
    total: int
    page: int
    per_page: int
    pages: int
    filters_applied: Dict[str, Any] = Field(default_factory=dict)


class AdminDashboardSchema(BaseModel):
    """Admin dashboard schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    # User metrics
    users: Dict[str, int] = Field(default_factory=dict)

    # Order metrics
    orders: Dict[str, Union[int, Decimal]] = Field(default_factory=dict)

    # Product metrics
    products: Dict[str, int] = Field(default_factory=dict)

    # Delivery metrics
    delivery: Dict[str, int] = Field(default_factory=dict)

    # Subscription metrics
    subscriptions: Dict[str, Union[int, Decimal]] = Field(default_factory=dict)

    # System health
    system_health: Dict[str, Any] = Field(default_factory=dict)

    # Recent activity
    recent_orders: List[Dict[str, Any]] = Field(default_factory=list)
    recent_users: List[Dict[str, Any]] = Field(default_factory=list)
    low_stock_alerts: List[Dict[str, Any]] = Field(default_factory=list)
    pending_deliveries: List[Dict[str, Any]] = Field(default_factory=list)

    # Timestamp
    generated_at: datetime


class BulkActionResultSchema(BaseModel):
    """Bulk action result schema"""

    action: str
    target_type: str
    total_items: int
    successful_items: int
    failed_items: int
    success_rate: float
    execution_time: float  # in seconds
    results: List[Dict[str, Any]] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)
    started_at: datetime
    completed_at: datetime


class ReportConfigSchema(BaseModel):
    """Report configuration schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: Optional[int] = None
    name: str = Field(..., min_length=3, max_length=100)
    report_type: ReportType
    description: Optional[str] = Field(None, max_length=500)
    parameters: Dict[str, Any] = Field(default_factory=dict)
    filters: Dict[str, Any] = Field(default_factory=dict)
    format_type: str = Field(default="pdf", pattern=r"^(pdf|excel|csv|json)$")
    is_scheduled: bool = Field(default=False)
    schedule_frequency: Optional[str] = Field(None, pattern=r"^(daily|weekly|monthly|quarterly)$")
    schedule_time: Optional[str] = None  # HH:MM format
    recipients: List[str] = Field(default_factory=list)
    is_active: bool = Field(default=True)
    created_by: Optional[int] = None
    created_at: Optional[datetime] = None
    last_generated_at: Optional[datetime] = None


class GeneratedReportSchema(BaseModel):
    """Generated report schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    report_config_id: Optional[int] = None
    name: str
    report_type: ReportType
    file_path: Optional[str] = None
    file_url: Optional[str] = None
    file_size: Optional[int] = None  # in bytes
    format_type: str
    status: str = Field(default="generating")  # generating, completed, failed
    parameters: Dict[str, Any] = Field(default_factory=dict)
    generated_by: int
    generated_at: datetime
    expires_at: Optional[datetime] = None
    download_count: int = Field(default=0)

    # Error information
    error_message: Optional[str] = None
    execution_time: Optional[float] = None  # in seconds


class BackupConfigSchema(BaseModel):
    """Backup configuration schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    name: str
    backup_type: str = Field(default="full", pattern=r"^(full|incremental|differential)$")
    frequency: str = Field(default="daily", pattern=r"^(hourly|daily|weekly|monthly)$")
    retention_days: int = Field(default=30, ge=1, le=365)
    include_files: bool = Field(default=True)
    include_database: bool = Field(default=True)
    compression_enabled: bool = Field(default=True)
    encryption_enabled: bool = Field(default=True)
    storage_location: str = Field(default="local")
    is_active: bool = Field(default=True)
    last_backup_at: Optional[datetime] = None
    next_backup_at: Optional[datetime] = None
    created_at: Optional[datetime] = None


class NotificationTemplateAdminSchema(BaseModel):
    """Notification template admin schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    name: str
    category: str
    notification_type: str
    subject_template: Optional[str] = None
    body_template: str
    variables: List[str] = Field(default_factory=list)
    is_active: bool = Field(default=True)
    language: str = Field(default="uz")
    usage_count: int = Field(default=0)
    last_used_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    created_by: Optional[int] = None


# Request schemas for admin actions
class UpdateUserStatusRequest(BaseModel):
    """Update user status request"""

    user_id: int
    status: UserStatus
    reason: Optional[str] = Field(None, max_length=500)
    notify_user: bool = Field(default=True)


class UpdateOrderStatusRequest(BaseModel):
    """Update order status request"""

    order_id: int
    status: OrderStatus
    notes: Optional[str] = Field(None, max_length=1000)
    notify_customer: bool = Field(default=True)


class StockAdjustmentRequest(BaseModel):
    """Stock adjustment request"""

    product_id: int
    new_stock_quantity: int = Field(..., ge=0)
    adjustment_type: str = Field(default="manual", pattern=r"^(manual|received|sold|damaged|returned)$")
    reason: Optional[str] = Field(None, max_length=500)


class SystemMaintenanceRequest(BaseModel):
    """System maintenance request"""

    maintenance_type: str = Field(..., pattern=r"^(scheduled|emergency|update)$")
    start_time: datetime
    estimated_duration: int = Field(..., ge=1, le=1440)  # minutes
    description: str = Field(..., min_length=10, max_length=1000)
    affected_services: List[str] = Field(default_factory=list)
    notify_users: bool = Field(default=True)


class AdminResponseSchema(BaseModel):
    """Standard admin response schema"""

    success: bool
    message: str
    data: Optional[Dict[str, Any]] = None
    action_id: Optional[str] = None
    errors: Optional[List[str]] = None


class InactiveCustomersQuerySchema(BaseModel):
    """Query params for GET /admin/analytics/inactive-customers"""

    model_config = ConfigDict(extra="ignore")

    # None: the service applies ANALYTICS_INACTIVE_CUSTOMER_DAYS (Settings > System)
    days_since: Optional[int] = Field(default=None, ge=0, le=3650)
    customer_type: Literal["all", "individual", "workplace", "grocery"] = "all"
    include_never_ordered: bool = True
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)

    @field_validator("include_never_ordered", mode="before")
    @classmethod
    def _parse_bool(cls, v):
        if isinstance(v, str):
            return v.lower() in ("1", "true", "yes", "on")
        return v


# Export all schemas for easy importing
__all__ = [
    "UserAdminSchema",
    "UserListAdminSchema",
    "OrderAdminSchema",
    "OrderListAdminSchema",
    "DeliveryPersonAdminSchema",
    "AuditLogSchema",
    "AuditLogListSchema",
    "AdminDashboardSchema",
    "BulkActionResultSchema",
    "ReportConfigSchema",
    "GeneratedReportSchema",
    "BackupConfigSchema",
    "NotificationTemplateAdminSchema",
    "UpdateUserStatusRequest",
    "UpdateOrderStatusRequest",
    "StockAdjustmentRequest",
    "SystemMaintenanceRequest",
    "AdminResponseSchema",
    "InactiveCustomersQuerySchema",
    "CustomerMapPlaceMemberSchema",
    "CustomerMapPinSchema",
    "UserRole",
    "UserStatus",
    "OrderStatus",
    "AdminActionType",
    "ReportType",
]


def serialize_user_admin(user, include_statistics: bool = False) -> Dict[str, Any]:
    """
    Serialize user for admin view

    Args:
        user: User model instance
        include_statistics: Whether to include detailed statistics

    Returns:
        Serialized user data for admin. `is_staff` is StaffService.is_staff, the one staff rule; `user_type` is the
        stored customer type and never answers staff-ness.
    """
    from business_app.services.staff_service import StaffService  # lazy, like this module's other service imports

    try:
        data = {
            "id": user.id,
            "email": user.email,
            "phone": user.phone,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "role": user.role.value if hasattr(user.role, "value") else (user.role if user.role else "customer"),
            "is_staff": StaffService.is_staff(user),
            "status": (
                user.status.value if hasattr(user.status, "value") else (user.status if user.status else "active")
            ),
            "email_verified": user.email_verified_at is not None,
            "phone_verified": user.phone_verified_at is not None,
            "created_at": user.created_at.isoformat() if user.created_at else None,
            "updated_at": user.updated_at.isoformat() if user.updated_at else None,
            "last_login": user.last_login.isoformat() if user.last_login else None,
            "last_activity_at": getattr(user, "last_activity_at", None),
            "login_attempts": getattr(user, "failed_login_attempts", 0),
            "account_locked_until": user.account_locked_until.isoformat() if user.account_locked_until else None,
            "two_factor_enabled": getattr(user, "two_factor_enabled", False),
            "cod_debt_check_exempt": bool(getattr(user, "cod_debt_check_exempt", False)),
            "registration_source": user.registration_source,
            "registration_method": getattr(user, "registration_method", None),
            "preferred_language": getattr(user, "preferred_language", None),
            "is_verified": getattr(user, "is_verified", False),
            "user_type": normalize_user_type(
                getattr(user, "user_type", None),
                role=getattr(user, "role", None),
                staff_roles=getattr(user, "staff_roles", None),
            ),
            "company_name": getattr(user, "company_name", None),
            "tax_id": getattr(user, "tax_id", None),
            "date_of_birth": user.date_of_birth.isoformat() if getattr(user, "date_of_birth", None) else None,
            "entity_subtype": (
                getattr(user, "entity_subtype", None).value
                if getattr(user, "entity_subtype", None) is not None
                and hasattr(getattr(user, "entity_subtype", None), "value")
                else getattr(user, "entity_subtype", None)
            ),
            # Telegram fields
            "telegram_id": user.telegram_id,
            "telegram_username": getattr(user, "telegram_username", None),
            "is_bot_active": getattr(user, "is_bot_active", False),
            "last_bot_interaction": (
                user.last_bot_interaction.isoformat() if getattr(user, "last_bot_interaction", None) else None
            ),
        }

        if include_statistics:
            # Add user statistics (would typically come from database queries)
            data.update(
                {
                    "total_orders": get_user_order_count(user.id),
                    "total_spent": get_user_total_spent(user.id),
                    "average_order_value": get_user_average_order_value(user.id),
                    "lifetime_value": get_user_lifetime_value(user.id),
                    "loyalty_points": get_user_loyalty_points(user.id),
                    "referral_count": get_user_referral_count(user.id),
                }
            )

        return data

    except Exception:
        # Fallback to basic serialization
        return {
            "id": user.id,
            "email": user.email,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "role": getattr(user, "role", "customer"),
            "is_staff": StaffService.is_staff(user),
            "status": getattr(user, "status", "active"),
            "created_at": user.created_at.isoformat() if user.created_at else None,
        }


def order_schedule_fields(order: Order, *, detail: bool) -> Dict[str, Any]:
    """The delivery schedule and the reschedule answer, for BOTH admin order payloads.

    `serialize_order_admin` (the list row, `detail=False`) and
    `GET /admin/orders/<id>` (`detail=True`) publish this one dict. The detail
    payload REPLACES the list row in Orders.js's `selectedOrder` while the
    modal opens, so a field the two computed separately would change meaning
    under the admin's cursor. The detail used to omit the window and the
    release fields outright. `detail=False` adds no query per row; see
    `OrderScheduleService.get_reschedule_metadata`.
    """
    # Lazy, like every cross-module import in `serialize_order_admin`: keeps
    # this module importable before the service layer is wired up.
    from business_app.services.order_schedule_service import OrderScheduleService

    awaiting_release = OrderScheduleService.is_awaiting_release(order)
    release_at = OrderScheduleService.published_release_at(order)
    return {
        "delivery_date": order.delivery_date.isoformat() if order.delivery_date else None,
        "delivery_window": format_delivery_window(order.delivery_window_start, order.delivery_window_end),
        "awaiting_release": awaiting_release,
        "release_at": release_at.isoformat() if release_at else None,
        # The delivery failed and the order waits for a staff-picked date (F8). The
        # Orders tag, the rows behind the "Delivery failed" filter and the Reschedule
        # modal's same-date save (F11) all read this one answer. It reads the delivery
        # the list already eager-loads, so it adds no query per row.
        "awaiting_new_date": OrderScheduleService.awaiting_new_date(order),
        **OrderScheduleService.get_reschedule_metadata(order, detail=detail),
    }


def order_zone_fields(order: Order) -> Dict[str, Any]:
    """The delivery-zone flag of BOTH admin order payloads (zone refusal, owner 2026-12-14, decisions 2-3).

    `delivery_zone_hold` is `OrderZoneService.zone_hold(order)` itself: an open order with no delivery row whose
    address the zone refuses is never confirmed or sent to drivers, and an admin must change its address or cancel
    it. Orders.js draws the status-cell tag, the drawer alert and the missing Confirmed option from this one field;
    `GET /admin/orders?zone_hold=true` lists the same set. It reads the status, the delivery and the address, which
    every caller already loads (the list's `order_admin_detail` strategy, the detail's joinedloads)."""
    from business_app.services.order_zone_service import OrderZoneService

    return {"delivery_zone_hold": OrderZoneService.zone_hold(order)}


def order_address_change_fields(order: Order, *, actor: Optional[User]) -> Dict[str, Any]:
    """The address-change block of `GET /admin/orders/<id>`: whether `actor` may change the address,
    the code that says why not, and the driver the change would notify."""
    from business_app.services.order_address_change_service import OrderAddressChangeService

    return OrderAddressChangeService.metadata(order, actor=actor)


def serialize_order_admin(order: Order, *, awaiting_staff_approval: Optional[bool] = None) -> Dict[str, Any]:
    """
    Serialize order for admin view

    Args:
        order: Order model instance
        awaiting_staff_approval: Whether a same-day hold (C14) is pending on this order. A list
            caller passes its batched answer (`AgentOrderApprovalService.awaiting_ids`); with
            None the serializer asks `is_awaiting` for this one order.

    Returns:
        Serialized order data for admin
    """
    try:
        # Local import: every other cross-module import in this function is
        # already lazy -- matching that keeps this module importable before the
        # service layer is fully wired up.
        from business_app.serializers.order_serializers import payability_fields

        data = {
            "id": order.id,
            "order_number": order.order_number,
            "user_id": order.user_id,
            "status": order.status.value if order.status else None,
            "total_amount": float(order.total_amount),
            # The full money breakdown. Orders.js renders each line separately and
            # must never derive one from the others: subtotal, all three discounts
            # and the fee are independent columns, and the total is computed once
            # by compute_order_total.
            "subtotal": float(getattr(order, "subtotal", 0) or 0),
            "tax_amount": float(getattr(order, "tax_amount", 0)),
            "discount_amount": float(getattr(order, "discount_amount", 0)),
            "loyalty_discount": float(getattr(order, "loyalty_discount", 0) or 0),
            "tier_discount": float(getattr(order, "tier_discount", 0) or 0),
            "delivery_fee": float(getattr(order, "delivery_fee", 0)),
            "payment_method": order.payment_method.value if order.payment_method else None,
            "contract_id": getattr(order, "contract_id", None),
            "is_subscription_order": bool(order.is_subscription_order),
            "subscription_id": order.subscription_id,
            "delivery_address": order.delivery_address.to_dict() if getattr(order, "delivery_address", None) else None,
            "special_instructions": getattr(order, "special_instructions", None),
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "updated_at": order.updated_at.isoformat() if order.updated_at else None,
        }
        data.update(order_schedule_fields(order, detail=False))
        data.update(order_zone_fields(order))

        # Add customer information
        if order.user:
            data["customer_name"] = f"{order.user.first_name} {order.user.last_name}".strip()
            data["customer_email"] = order.user.email
            data["customer_phone"] = order.user.phone

        # Add order items summary.
        #
        # Truncation is NOT decided here: `summarize_order_items` owns how many
        # lines a compact summary shows, so this screen and the dispatch/
        # delivery rows can't disagree about the same order (they used to —
        # 5 here, 3 there). `with_prices` widens each row for the money columns
        # the Orders page renders; it does not change which rows appear.
        # `item_count` stays the TRUE line count so "+N more" is honest.
        if hasattr(order, "order_items") and order.order_items:
            from business_app.serializers.order_serializers import is_free_reward_item, summarize_order_items

            summary = summarize_order_items(order, with_prices=True)
            data["item_count"] = summary["total_count"]
            data["items_summary"] = summary["items"]
            data["has_loyalty_reward"] = float(getattr(order, "loyalty_discount", 0) or 0) > 0 or any(
                is_free_reward_item(it) for it in order.order_items
            )
        else:
            data["item_count"] = 0
            data["items_summary"] = []
            data["has_loyalty_reward"] = float(getattr(order, "loyalty_discount", 0) or 0) > 0

        # Add delivery information
        if hasattr(order, "delivery") and order.delivery:
            delivery = order.delivery
            data["tracking_number"] = delivery.tracking_number
            if delivery.delivery_person:
                data["delivery_person_name"] = delivery.delivery_person.full_name

        # Add admin-specific fields
        data["admin_notes"] = getattr(order, "admin_notes", None)
        data["priority_level"] = getattr(order, "priority_level", "normal")

        # Add payment status from related Payment model
        if hasattr(order, "payment") and order.payment:
            data["payment_id"] = order.payment.id
            data["payment_status"] = (
                order.payment.status.value if hasattr(order.payment.status, "value") else str(order.payment.status)
            )
            data["payment_provider"] = getattr(order.payment, "payment_provider", None)
            data["payment_link"] = getattr(order.payment, "payment_link", None)
            data["provider_transaction_id"] = getattr(order.payment, "provider_transaction_id", None)
            data["consume_marking_codes"] = bool(getattr(order.payment, "consume_marking_codes", False))
            fiscalization = getattr(order.payment, "fiscalization", None)
            data["fiscalization_status"] = (
                fiscalization.status.value if fiscalization and hasattr(fiscalization.status, "value") else None
            )
            data["fiscalization_retries_exhausted"] = bool(
                fiscalization and getattr(fiscalization, "retries_exhausted_at", None)
            )
            data["fiscalization"] = fiscalization.to_dict() if fiscalization else None
            # B3 -- the backend answers payability instead of letting the two
            # "Open Payment Link" buttons in Orders.js infer it from "we stored
            # a link once". See `payability_fields`.
            data.update(payability_fields(order, order.payment))
        else:
            data["payment_id"] = None
            data["payment_status"] = "pending"
            data["payment_provider"] = None
            data["payment_link"] = None
            data["provider_transaction_id"] = None
            data["consume_marking_codes"] = False
            data["fiscalization_status"] = None
            data["fiscalization_retries_exhausted"] = False
            # DEFAULTED, never omitted: an absent key reaches JS as `undefined`
            # and silently flips every truthiness test that reads it.
            data["is_payable"] = False
            data["payable_payment_link"] = None

        if getattr(order, "payment", None):
            from business_app.services.payment_fiscalization_service import PaymentFiscalizationService

            data["marking_code_summary"] = PaymentFiscalizationService().marking_code_allocation_summary(order)
        else:
            data["marking_code_summary"] = {"events": {}, "codes_by_order_item": {}}

        # C14: published, never re-derived by Orders.js. It drives the tag, the missing
        # "confirmed" option and the link to the order-approval queue.
        if awaiting_staff_approval is None:
            from business_app.services.sales.agent_order_approval_service import AgentOrderApprovalService

            awaiting_staff_approval = AgentOrderApprovalService.is_awaiting(order.id)
        data["awaiting_staff_approval"] = bool(awaiting_staff_approval)

        return data

    except Exception as e:
        logging.error(f"Exception in serialize_order_admin: {e}")
        # Fallback to basic serialization
        status = getattr(order, "status", None)
        return {
            "id": order.id,
            "order_number": order.order_number,
            "user_id": order.user_id,
            "status": status.value if status else "pending",
            "total_amount": float(order.total_amount),
            "created_at": order.created_at.isoformat() if order.created_at else None,
        }


def _price_change_pending(product: Product) -> Optional[Dict[str, Any]]:
    """`{"price_change_id", "change_on"}` of the pending price change holding the product, else None."""
    from business_app.services.price_change.schedule import PriceChangeService

    price_change = PriceChangeService().pending_for_product(product.id)
    if price_change is None:
        return None
    return {"price_change_id": price_change.id, "change_on": price_change.change_on.isoformat()}


def _admin_available_quantity(product: Product, owner: str, published_stock: Optional[int]) -> Optional[int]:
    """The stock number the admin list shows in its Stock tag, the number its `stock_status` judges (spec 2026-11-18
    §6.22, 2026-12-02 §11): `stock_ownership.available_stock`. A marking-code product's live pool is the row's own
    published `stock_quantity` (`_admin_stock_quantity`, counted once from the fiscal snapshot), reused, not re-queried.
    An accessory's is what can still be sold (below 0 when over-promised); a tracked manual product's is its
    `stock_quantity`; None when untracked."""
    return available_stock(product, pool=published_stock if owner == "marking_codes" else None)


def _admin_stock_places(product: Product, owner: str) -> Optional[Dict[str, int]]:
    """Where an accessory's units are (`StockBalances.places`: on_hand, warehouse, on_vans, in_transit), shown beside
    the Stock tag: the tag is what is left to sell, which falls when an order is placed and stands still when it is
    delivered, so these are the numbers a load or a Delivered moves. None for a product van stock does not own."""
    if owner != "van_stock":
        return None
    from business_app.services.van_stock.ledger import StockBalances

    return StockBalances.places([product.id])[product.id]


def _admin_stock_quantity(product: Product, marking_code_counts: Dict[str, int]) -> Optional[int]:
    """The stock value to publish for the admin listing/edit views.

    ``marking_code_counts`` is the SAME dict serialize_product_admin already
    computed via ProductFiscalService.build_product_fiscal_snapshot -- reused
    here rather than re-querying, so the AVAILABLE count is computed once per
    product, not once per consumer.
    """
    from business_app.services.product_fiscal_service import ProductFiscalService

    if ProductFiscalService.is_stock_derived(product):
        # SSOT: the same call the admin write guard makes, so what we publish
        # here is exactly what an echoed payload is measured against.
        return ProductFiscalService.published_stock_quantity(product, marking_code_counts=marking_code_counts)
    return product.stock_quantity if product.track_inventory else None


def serialize_product_admin(product: Product) -> Dict[str, Any]:
    """
    Serialize product for admin view

    Args:
        product: Product model instance

    Returns:
        Serialized product data for admin
    """
    try:
        # Get images array and extract first image URL for convenience
        images = product.images or []
        image_url = images[0] if images else None

        # Computed once, up front: both the derived stock_quantity below and
        # the marking_code_counts merged in later read from this SAME dict,
        # so the AVAILABLE count is one query, not two.
        from business_app.services.product_fiscal_service import ProductFiscalService
        from business_app.services.sales.replenishment_service import ReplenishmentService

        fiscal_snapshot = ProductFiscalService().build_product_fiscal_snapshot(product)
        owner = stock_owner(product)

        data = {
            "id": product.id,
            "name": product.name,
            "description": product.description,
            "short_description": product.short_description,
            "sku": product.sku,
            "barcode": product.barcode,
            "base_price": float(product.base_price),
            "price": float(product.base_price),  # Frontend expects 'price'
            "discount_price": float(product.discount_price) if product.discount_price else None,
            # The price a customer is charged for one unit (discount price when set), the one SSOT
            # `catalogue_unit_price`; `price` above stays the stored base price the modal PUTs back.
            "current_price": float(product.catalogue_unit_price),
            # The pending price change holding this product, or None: the edit modal locks the price on it.
            "price_change_pending": _price_change_pending(product),
            "catalogue_unit_price": float(product.catalogue_unit_price),
            "category_id": product.category_id,
            "volume": product.volume,
            "volume_unit": product.volume_unit,
            # For a marking-code product the pool IS the stock; the column is a
            # projection that goes stale between marking-code events and that no
            # admin can correct by hand. Publish the fact instead.
            "stock_quantity": _admin_stock_quantity(product, fiscal_snapshot["marking_code_counts"]),
            # The one answer to "may an admin type this number": only a manual product's stock is theirs
            # (`stock_ownership`); the form never re-derives it from the category or the marking-code flag.
            "stock_editable": owner == "manual",
            # Who owns the number (`van_stock`, `marking_codes`, `manual`): the form locks a van-stock number for good
            # and a marking-code one only while the form's own switch is on (`_stock_is_derived` reads the payload).
            "stock_owner": owner,
            "min_stock_level": product.min_stock_level,
            "max_stock_level": product.max_stock_level,  # staff-only: `Product.to_dict` strips it (owner-decisions O17)
            # The settings no customer payload carries (`Product.to_dict` strips them), and the model's answers the
            # admin screens read instead of re-deriving them from the category or the flags.
            "cash_only": bool(product.cash_only),
            "suggest_at_checkout": bool(product.suggest_at_checkout),
            "is_accessory": product.is_accessory,
            "is_subscribable": product.is_subscribable,
            "price_change_eligible": product.price_change_eligible,
            "click_receipt_risk": product.click_receipt_risk,
            "min_order_quantity": int(getattr(product, "min_order_quantity", 1) or 1),
            "is_active": product.is_active,
            "status": "active" if product.is_active else "inactive",  # Frontend expects 'status'
            "is_featured": product.is_featured,
            "track_inventory": product.track_inventory,
            "is_tryout_eligible": bool(getattr(product, "is_tryout_eligible", True)),
            "tracks_returnable_bottles": bool(getattr(product, "tracks_returnable_bottles", False)),
            "returnable_bottles_per_unit": float(getattr(product, "returnable_bottles_per_unit", 0) or 0),
            # The SSOT answer, so no client re-derives it from the pair above.
            "is_returnable_bottle": bool(getattr(product, "is_returnable_bottle", False)),
            # The bottle-trip setting the edit modal shows and sends back (ProductService.check_product_save rules it).
            "counted_on_bottle_trip": bool(product.counted_on_bottle_trip),
            # The SSOT answers the switch draws: on the driver's trip at all, and "returnable" when the admin cannot
            # take it off (a returnable bottle is always on the trip), so no client re-derives either.
            "on_driver_trip": product.is_on_driver_trip,
            "on_driver_trip_locked": product.on_driver_trip_locked,
            # D22: whether an agent counts this SKU at a sales visit.
            "in_sales_stock_check": bool(getattr(product, "in_sales_stock_check", False)),
            # ...and whether it is actually ON that list, which is the flag AND `is_active`
            # (`ReplenishmentService.stock_check_products`). Published rather than left to
            # the client: the admin table used to read the column alone and tagged a
            # switched-off SKU as one the agent counts (M13). Same shape as
            # `is_returnable_bottle` above — the SSOT answer, so nothing re-derives it.
            "in_agent_stock_list": ReplenishmentService.in_stock_check_list(product),
            "images": images,
            "image_url": image_url,  # First image for display convenience
            "created_at": product.created_at.isoformat() if product.created_at else None,
            "updated_at": product.updated_at.isoformat() if product.updated_at else None,
            # Translations
            "name_translations": product.get_all_translations("name"),
            "description_translations": product.get_all_translations("description"),
            "short_description_translations": product.get_all_translations("short_description"),
            "ingredients_translations": product.get_all_translations("ingredients"),
            "meta_title_translations": product.get_all_translations("meta_title"),
            "meta_description_translations": product.get_all_translations("meta_description"),
            "expire_days": product.expire_days,
        }

        # Add category information
        if product.category:
            data["category_name"] = product.category.name

        data.update(fiscal_snapshot)

        # Add performance metrics
        data["total_sold"] = getattr(product, "total_sold", 0)
        data["total_revenue"] = float(getattr(product, "total_revenue", 0))
        data["view_count"] = getattr(product, "view_count", 0)
        data["average_rating"] = float(getattr(product, "average_rating", 0))
        data["review_count"] = getattr(product, "review_count", 0)

        # The Stock tag's number, read ONCE and handed to `stock_status`, so the colour judges exactly the number shown.
        # `stock_status` judges the RAW number (below 0 when an accessory is over-promised); the row publishes it
        # clamped at 0 plus the units promised beyond stock (owner-decisions O17). Reports and alerts read
        # `available_stock` directly and keep the true number.
        raw = _admin_available_quantity(product, owner, data["stock_quantity"])
        available = None if raw is None else max(0, raw)
        data["available_quantity"] = available
        data["over_promised"] = max(0, -raw) if owner == "van_stock" and raw is not None else 0
        data["stock_status"] = stock_status(product, available=raw)
        data["stock_places"] = _admin_stock_places(product, owner)

        # Calculate days of stock (placeholder calculation) from the same number the Stock tag shows (B17): a
        # marking-code product's live pool, never its stale column.
        if product.track_inventory and available and available > 0:
            # This would typically use sales velocity data
            average_daily_sales = getattr(product, "average_daily_sales", 1) or 1
            data["days_of_stock"] = int(available / average_daily_sales)

        data["last_sold_at"] = getattr(product, "last_sold_at", None)

        return data

    except Exception:
        # Fallback to basic serialization
        return {
            "id": product.id,
            "name": product.name,
            "sku": product.sku,
            "base_price": float(product.base_price),
            "stock_quantity": getattr(product, "stock_quantity", None),
            "is_active": product.is_active,
            "created_at": product.created_at.isoformat() if product.created_at else None,
        }


def serialize_delivery_person_admin(person, current_active_deliveries: Optional[int] = None) -> Dict[str, Any]:
    """
    Serialize delivery person for admin view

    Args:
        person: DeliveryPerson model instance

    Returns:
        Serialized delivery person data for admin
    """
    try:
        vehicle_type = person.vehicle_type.value if hasattr(person.vehicle_type, "value") else person.vehicle_type
        data = {
            "id": person.id,
            # `user_id` is what every *_user_id column FKs to. Clients must assign by
            # this, never by `id` (the delivery_persons PK) — the two id spaces overlap
            # numerically, so confusing them silently targets an unrelated account.
            "user_id": person.user_id,
            "full_name": person.full_name,
            "phone": person.phone,
            "email": getattr(person, "email", None),
            "vehicle_type": vehicle_type,
            "vehicle_number": person.vehicle_number,
            "license_number": getattr(person, "license_number", None),
            "is_active": person.is_active,
            "is_available": getattr(person, "is_available", True),
            "current_location_lat": person.current_location_lat,
            "current_location_lng": person.current_location_lng,
            "last_location_update": person.last_location_update.isoformat() if person.last_location_update else None,
        }

        # Add performance metrics
        data["total_deliveries"] = getattr(person, "total_deliveries", 0)
        data["successful_deliveries"] = getattr(person, "successful_deliveries", 0)
        data["success_rate"] = float(getattr(person, "success_rate", 0))
        data["average_rating"] = float(getattr(person, "average_rating", 0))
        data["current_active_deliveries"] = (
            current_active_deliveries
            if current_active_deliveries is not None
            else getattr(person, "current_active_deliveries", 0)
        )

        return data

    except Exception:
        # Fallback to basic serialization
        vehicle_type = person.vehicle_type.value if hasattr(person.vehicle_type, "value") else person.vehicle_type
        return {
            "id": person.id,
            "user_id": person.user_id,
            "full_name": person.full_name,
            "phone": person.phone,
            "vehicle_type": vehicle_type,
            "is_active": person.is_active,
            "current_active_deliveries": (
                current_active_deliveries
                if current_active_deliveries is not None
                else getattr(person, "current_active_deliveries", 0)
            ),
        }


def serialize_category_admin(category: ProductCategory) -> Dict[str, Any]:
    """
    Serialize product category for admin view

    Args:
        category: ProductCategory model instance

    Returns:
        Serialized category data for admin
    """
    from business_app.services.product_service import ProductService

    try:
        data = {
            "id": category.id,
            "name": category.name,  # Raw name (default language)
            "description": category.description,  # Raw description
            "is_active": category.is_active,
            "sort_order": category.sort_order,
            "icon_url": category.icon_url,
            "kind": category.kind,
            # Fixed once the category holds any product (`ProductService.category_kind_locked`, the rule
            # `apply_category_kind` refuses on): the page locks its kind select from this, never from a count.
            "kind_locked": ProductService.category_kind_locked(category),
            "created_at": category.created_at.isoformat() if category.created_at else None,
            "updated_at": category.updated_at.isoformat() if category.updated_at else None,
            # Translations
            "name_translations": category.get_all_translations("name"),
            "description_translations": category.get_all_translations("description"),
        }

        # Add computed fields if available (added by query)
        if hasattr(category, "product_count"):
            data["product_count"] = category.product_count

        return data

    except Exception as e:
        logging.error(f"Exception in serialize_category_admin: {e}")
        # Fallback to basic serialization
        return {"id": category.id, "name": category.name, "is_active": category.is_active}


def generate_admin_dashboard_data() -> Dict[str, Any]:
    """
    Generate admin dashboard data

    Returns:
        Admin dashboard data
    """
    # This would typically fetch real data from the database
    # For now, return placeholder data structure
    dashboard = AdminDashboardSchema(
        users={"total": 0, "new_today": 0, "new_this_week": 0, "active": 0},
        orders={"total": 0, "today": 0, "pending": 0, "revenue_today": 0, "revenue_month": 0},
        products={"total": 0, "low_stock": 0},
        delivery={"active_deliveries": 0, "failed_today": 0},
        subscriptions={"active": 0, "monthly_revenue": 0},
        system_health={"status": "healthy", "uptime": "99.9%", "response_time": "120ms", "error_rate": "0.01%"},
        recent_orders=[],
        recent_users=[],
        low_stock_alerts=[],
        pending_deliveries=[],
        generated_at=datetime.now(UTC),
    )

    return dashboard.model_dump()


class CustomerMapPlaceMemberSchema(BaseModel):
    """One owner of an address in a shared place, listed on that place's map pin."""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel, populate_by_name=True)

    user_id: int
    full_name: str
    phone: Optional[str] = None
    # That owner's newest counted order to any of the place's addresses.
    last_order_date: Optional[datetime] = None
    outstanding_debt: MoneyFloat = Field(default=0)
    active_cod_debt_count: int = 0
    cod_restricted: bool = False


class CustomerMapPinSchema(BaseModel):
    """One admin-map pin: an ungrouped address (`kind="address"`) or a shared place (`kind="place"`).

    Both kinds carry every key; a place pin has no single owner (`user_id` None)
    and lists its owners under `members`.
    """

    # populate_by_name=True lets model_validate accept the snake_case dicts the
    # service produces (without it, alias_generator=to_camel forces camelCase input).
    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel, populate_by_name=True)

    kind: Literal["address", "place"] = "address"
    address_id: int
    user_id: Optional[int] = None
    full_name: str
    phone: Optional[str] = None
    user_type: str
    entity_subtype: Optional[str] = None
    lat: float
    lng: float
    is_default: bool = False
    address_label: str = ""
    address_index: int = 1
    address_count: int = 1
    last_order_date: Optional[datetime] = None
    order_count: int = 0
    bottle_balance: MoneyFloat = Field(default=0)
    outstanding_debt: MoneyFloat = Field(default=0)
    active_cod_debt_count: int = 0
    cod_restricted: bool = False
    is_shared_place: bool = False
    # Place pins: place debt > 0 OR any member's own debt > 0. Published so the
    # UI's "Has debt" filter never re-derives the rule.
    has_debt: bool = False
    place_group_id: Optional[int] = None
    place_label: Optional[str] = None
    last_order_by: Optional[str] = None
    members: List[CustomerMapPlaceMemberSchema] = Field(default_factory=list)


# Helper functions (would typically query the database)
def get_user_order_count(user_id: int) -> int:
    """Get total order count for user"""
    return 0


def get_user_total_spent(user_id: int) -> float:
    """Get total amount spent by user"""
    return 0.0


def get_user_average_order_value(user_id: int) -> float:
    """Get average order value for user"""
    return 0.0


def get_user_lifetime_value(user_id: int) -> float:
    """Get lifetime value of user"""
    return 0.0


def get_user_loyalty_points(user_id: int) -> int:
    """Get user's current loyalty points"""
    return 0


def get_user_referral_count(user_id: int) -> int:
    """Get count of successful referrals by user"""
    return 0


def get_active_deliveries_count(delivery_person_id: int) -> int:
    """Get count of active deliveries for delivery person"""
    return 0


def get_pending_deliveries_count(delivery_person_id: int) -> int:
    """Get count of pending deliveries for delivery person"""
    return 0
