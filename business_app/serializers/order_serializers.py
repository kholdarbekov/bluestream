"""
Order Serializers for the Water Business Platform using Pydantic v2
This file contains Pydantic models for order-related data serialization
"""

import copy
from datetime import datetime, date
from decimal import Decimal
from typing import Dict, Any, Literal, Optional, List

from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator
from pydantic.alias_generators import to_camel
from pydantic_core import PydanticCustomError

from business_app.services.customer_links import PAY_CHANNELS
from business_app.utils.address_helpers import address_display_label
from business_app.utils.delivery_window import format_delivery_window
from business_app.utils.helpers import get_current_language
from business_app.utils.payment_projection import (
    get_payment_projection,
    net_open_receivable_amount,
    order_is_payable_online,
    paid_amount,
)
from business_app.models.order import Order, OrderItem, is_free_reward_item
from business_app.utils.constants import SELF_SERVICE_ORDER_SOURCES
from business_app.serializers.subscription_serializers import SkipReasonFields
from business_app.serializers.types import ExpectedTotal, MoneyFloat


class OrderItemSchema(BaseModel):
    """Order item schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    product_id: int
    product_name: str
    product_sku: str
    quantity: int
    unit_price: MoneyFloat
    total_price: MoneyFloat
    special_instructions: Optional[str] = None

    # Product details
    product_image_url: Optional[str] = None
    product_weight: Optional[float] = None
    product_volume: Optional[float] = None


class OrderDeliverySchema(BaseModel):
    """Order delivery information schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    tracking_number: str
    status: str
    actual_delivery_time: Optional[datetime] = None
    delivery_attempts: int = Field(default=0)
    failed_delivery_reason: Optional[str] = None
    customer_rating: Optional[int] = None
    customer_feedback: Optional[str] = None

    # Location tracking
    current_location_lat: Optional[float] = None
    current_location_lng: Optional[float] = None
    last_location_update: Optional[datetime] = None

    # Delivery person info
    delivery_person_name: Optional[str] = None
    delivery_person_phone: Optional[str] = None
    delivery_person_vehicle: Optional[str] = None


class OrderAddressSchema(BaseModel):
    """Order delivery address schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    title: str
    full_address: str
    city: str
    district: Optional[str] = None
    postal_code: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    delivery_notes: Optional[str] = None


class OrderPaymentSchema(BaseModel):
    """Order payment information schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    payment_method: str
    payment_status: str
    amount: MoneyFloat
    currency: str = Field(default="UZS")
    transaction_id: Optional[str] = None
    payment_provider: Optional[str] = None
    paid_at: Optional[datetime] = None
    amount_collected: MoneyFloat = Field(default=0)
    outstanding_amount: MoneyFloat = Field(default=0)
    last_collected_at: Optional[datetime] = None
    collection_events_count: int = Field(default=0)


class OrderSchema(BaseModel):
    """Main order schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    order_number: str
    user_id: int
    status: str

    # Amounts
    subtotal_amount: MoneyFloat
    tax_amount: MoneyFloat = Field(default=0)
    delivery_fee: MoneyFloat = Field(default=0)
    discount_amount: MoneyFloat = Field(default=0)  # subscription %
    loyalty_discount: MoneyFloat = Field(default=0)  # redeemed reward
    tier_discount: MoneyFloat = Field(default=0)  # loyalty tier: customer's own bot/web order, COD rail
    total_amount: MoneyFloat

    # Order details
    is_urgent: bool = Field(default=False)
    order_source: str = Field(default="web")
    special_instructions: Optional[str] = None

    # Delivery information
    delivery_date: Optional[date] = None
    delivery_window: Optional[Dict[str, Any]] = None
    delivery_notes: Optional[str] = None

    # Promotional info
    promo_code_used: Optional[str] = None
    loyalty_points_used: int = Field(default=0)

    # Timestamps
    created_at: datetime
    updated_at: Optional[datetime] = None
    confirmed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None

    # Relationships (optional, loaded when needed)
    order_items: List[OrderItemSchema] = Field(default_factory=list)
    delivery_info: Optional[OrderDeliverySchema] = None
    delivery_address: Optional[OrderAddressSchema] = None
    payment_info: Optional[OrderPaymentSchema] = None


class CreateOrderRequest(BaseModel):
    """Create order request schema"""

    items: List[Dict[str, Any]] = Field(..., min_length=1)
    delivery_address_id: Optional[int] = None
    delivery_date: Optional[date] = None
    # "HH:MM" or null on either side — the four window shapes live in
    # business_app/utils/delivery_window.py. Kept as raw strings so a malformed
    # time is reported by the one schedule validator (with its sibling date and
    # window checks) rather than as a bare Pydantic type error.
    delivery_window_start: Optional[str] = None
    delivery_window_end: Optional[str] = None
    delivery_notes: Optional[str] = None
    is_urgent: bool = Field(default=False)
    payment_method: Optional[str] = None
    loyalty_points_used: int = Field(default=0, ge=0)
    promo_code: Optional[str] = None
    reward_id: Optional[int] = Field(default=None, ge=1)
    # `pricing.final_total` of the estimate the screen showed; a different total is refused 409 `price_changed`.
    expected_total: Optional[ExpectedTotal] = None
    source: str = Field(default="web")
    special_instructions: Optional[str] = None

    @field_validator("source")
    @classmethod
    def source_is_a_self_service_channel(cls, value: str) -> str:
        """The customer endpoints serve only the bot and the website; staff entry has its own routes."""
        if value not in SELF_SERVICE_ORDER_SOURCES:
            raise ValueError(f"source must be one of {sorted(SELF_SERVICE_ORDER_SOURCES)}")
        return value


class UpdateOrderRequest(BaseModel):
    """Update order request schema"""

    delivery_notes: Optional[str] = None
    special_instructions: Optional[str] = None
    # "HH:MM" or null on either side — see CreateOrderRequest.
    delivery_window_start: Optional[str] = None
    delivery_window_end: Optional[str] = None


class RetryPaymentRequest(BaseModel):
    """`POST /orders/<id>/retry-payment`: where Pay was tapped, and the amount that screen showed (the order's
    published `customer_actions.pay.expected_amount`, spec 2026-10-27 §4.2). A stray key is a 400, and so is an
    amount no order total can hold (`orders.total_amount` is NUMERIC(10, 2))."""

    model_config = ConfigDict(extra="forbid")

    channel: Literal[PAY_CHANNELS]
    expected_amount: Decimal = Field(ge=0, max_digits=10, decimal_places=2)


class CustomerCancelOrderRequest(SkipReasonFields):
    """`POST /orders/<id>/cancel`: the removal the screen showed (`customer_actions.cancel.via`, spec 2026-10-27
    §5.2), and for a skip only, its optional reason. A missing `expected_via` is accepted here and answered 409 by
    the write, like a stale one. A stray key (a free-text `reason` included) is a 400."""

    expected_via: Optional[Literal["skip", "cancel", "decline"]] = None

    @model_validator(mode="after")
    def _reasons_only_for_a_skip(self):
        if self.expected_via != "skip" and (self.reason_code is not None or self.reason_text is not None):
            # A custom error carries no exception object, so the 400 body stays JSON.
            raise PydanticCustomError("reason_needs_skip", "a reason goes with expected_via 'skip' only")
        return self


class OrderFeedbackRequest(BaseModel):
    """Order feedback request schema"""

    rating: int = Field(..., ge=1, le=5)
    comment: Optional[str] = Field(None, max_length=500)
    would_recommend: Optional[bool] = None
    delivery_rating: Optional[int] = Field(None, ge=1, le=5)
    product_quality_rating: Optional[int] = Field(None, ge=1, le=5)


class OrderStatisticsSchema(BaseModel):
    """Order statistics schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    period: str
    total_orders: int
    total_spent: MoneyFloat
    average_order_value: MoneyFloat
    orders_by_status: Dict[str, int]
    top_products: List[Dict[str, Any]]
    monthly_spending_trend: Dict[str, MoneyFloat]


class CartEstimateRequest(BaseModel):
    """Cart estimate request schema"""

    items: List[Dict[str, Any]] = Field(..., min_length=1)
    delivery_address_id: Optional[int] = None
    delivery_date: Optional[date] = None
    delivery_window: Optional[Dict[str, Any]] = None
    # The window the web checkout will order with, raw "HH:MM" as CreateOrderRequest takes it: the quote judges the
    # day and window by the rule the order applies (api/orders.py `_judge_checkout_schedule`).
    delivery_window_start: Optional[str] = None
    delivery_window_end: Optional[str] = None
    loyalty_points_used: int = Field(default=0, ge=0)
    # promo_code deliberately NOT accepted here (F3, 2026-08-27): this route is
    # @jwt_required only, so any authenticated customer could set it, and
    # OrderService.create_order never applies a promo code -- it only reads
    # one for a reward/promo mutual-exclusion guard. A quote surface that
    # priced a discount the charge path will not honour quoted lower than it
    # charges. CreateOrderRequest.promo_code (below) is unaffected: it is not
    # priced there either, so it carries no such risk.
    # The RAIL is priced, not just recorded: the tier discount attaches to COD
    # only, so a quote taken without one cannot answer "what will I pay".
    payment_method: Optional[str] = None
    reward_id: Optional[int] = None
    # Sent only by the bot's confirmation render (spec 2026-11-18 §6.10): answer the one-tap add-on
    # (`CartService.add_on_offer`). The website never sends it and is answered `add_on: null`.
    add_on: bool = False


class CartEstimateResponse(BaseModel):
    """Cart estimate response schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    subtotal: MoneyFloat
    tax_amount: MoneyFloat = Field(default=0)
    delivery_fee: MoneyFloat = Field(default=0)
    discount_amount: MoneyFloat = Field(default=0)
    loyalty_discount: MoneyFloat = Field(default=0)
    total: MoneyFloat

    # Breakdown details
    items_total: MoneyFloat
    promo_discount: MoneyFloat = Field(default=0)
    loyalty_points_discount: MoneyFloat = Field(default=0)

    # Applied promotions
    applied_promo_code: Optional[str] = None
    loyalty_points_used: int = Field(default=0)


class DeliverySlotSchema(BaseModel):
    """Delivery slot schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    name: str
    time_range: str
    delivery_fee: MoneyFloat
    premium_fee: MoneyFloat = Field(default=0)
    is_premium: bool = Field(default=False)
    available_capacity: int
    is_available: bool = Field(default=True)


class PromoCodeValidationResponse(BaseModel):
    """Promo code validation response schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    valid: bool
    campaign_name: Optional[str] = None
    campaign_description: Optional[str] = None
    discount_type: Optional[str] = None
    discount_value: Optional[MoneyFloat] = None
    discount_amount: MoneyFloat = Field(default=0)
    max_discount: Optional[MoneyFloat] = None
    min_order_value: Optional[MoneyFloat] = None
    error_message: Optional[str] = None


class OrderTimelineEvent(BaseModel):
    """Order timeline event schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    timestamp: datetime
    event_type: str
    description: str
    details: Optional[Dict[str, Any]] = None
    actor: Optional[str] = None  # user, system, admin


class OrderResponseSchema(BaseModel):
    """Standard order response schema"""

    success: bool
    message: str
    order: Optional[OrderSchema] = None
    errors: Optional[List[str]] = None


# Export all schemas for easy importing
__all__ = [
    "OrderSchema",
    "OrderItemSchema",
    "OrderDeliverySchema",
    "OrderAddressSchema",
    "OrderPaymentSchema",
    "CreateOrderRequest",
    "UpdateOrderRequest",
    "RetryPaymentRequest",
    "CustomerCancelOrderRequest",
    "OrderFeedbackRequest",
    "OrderStatisticsSchema",
    "CartEstimateRequest",
    "CartEstimateResponse",
    "DeliverySlotSchema",
    "PromoCodeValidationResponse",
    "OrderTimelineEvent",
    "OrderResponseSchema",
]


def serialize_order(order: Order, include_items=False, include_delivery=False, include_payment=False) -> Dict[str, Any]:
    """
    Serialize order object to dictionary

    Args:
        order: Order model instance
        include_items: Include order items in serialization
        include_delivery: Include delivery information
        include_payment: Include payment information

    Returns:
        Serialized order data
    """
    # Lazy, like the service imports in admin_serializers: keeps this module
    # importable before the service layer is wired up.
    from business_app.services.customer_order_actions import CLOSED_CUSTOMER_ACTIONS, customer_actions
    from business_app.services.order_schedule_service import OrderScheduleService

    try:
        order_data = {
            "id": order.id,
            "order_number": order.order_number,
            "user_id": order.user_id,
            "status": order.status.value,
            # F15: what the customer is shown, either the wait for a new date or the
            # status itself. The bot and the web label this and never work the wait out.
            "display_status": OrderScheduleService.customer_display_status(order),
            # Whether the bot's order-placed screen appends the delivery statement. The bot never works it out.
            "show_delivery_statement": OrderScheduleService.bot_message_shows_delivery_statement(
                order, rail=order.payment_method, payment_confirmed=False
            ),
            "tax_amount": float(getattr(order, "tax_amount", 0)),
            "delivery_fee": float(getattr(order, "delivery_fee", 0)),
            "discount_amount": float(getattr(order, "discount_amount", 0)),
            "loyalty_discount": float(getattr(order, "loyalty_discount", 0)),
            "tier_discount": float(getattr(order, "tier_discount", 0) or 0),
            "total_amount": float(order.total_amount),
            "is_urgent": getattr(order, "is_urgent", False),
            "order_source": getattr(order, "order_source", "web"),
            "special_instructions": getattr(order, "special_instructions", None),
            "delivery_date": order.delivery_date.isoformat() if order.delivery_date else None,
            "delivery_window": format_delivery_window(order.delivery_window_start, order.delivery_window_end),
            "delivery_notes": getattr(order, "delivery_notes", None),
            "promo_code_used": getattr(order, "promo_code_used", None),
            "loyalty_points_used": getattr(order, "loyalty_points_used", 0),
            "payment_method": order.payment_method.value if getattr(order, "payment_method", None) else None,
            "is_paid": getattr(order, "is_paid", False),
            "paid_at": order.paid_at.isoformat() if getattr(order, "paid_at", None) else None,
            "created_at": order.created_at.isoformat(),
            "updated_at": order.updated_at.isoformat() if order.updated_at else None,
            "confirmed_at": order.confirmed_at.isoformat() if getattr(order, "confirmed_at", None) else None,
            "delivered_at": order.delivered_at.isoformat() if getattr(order, "delivered_at", None) else None,
            # What the customer may do with the order, by its one rule, with the finished words (spec
            # 2026-10-27 §4.2, §5.1): `pay`, which POST /orders/<id>/retry-payment enforces, and `cancel`
            # and `confirm`, which POST /orders/<id>/cancel and /agent-confirmation enforce. Clients render it.
            "customer_actions": customer_actions(order, language=get_current_language()),
            "subscription_id": getattr(order, "subscription_id", None),
        }

        if include_items and hasattr(order, "order_items"):
            order_data["order_items"] = [serialize_order_item(item) for item in order.order_items]

        if include_delivery and hasattr(order, "delivery") and order.delivery:
            order_data["delivery_info"] = serialize_order_delivery(order.delivery)

        if include_payment and hasattr(order, "payment") and order.payment:
            order_data["payment_info"] = serialize_order_payment(order.payment)

        # Always include delivery address if available
        if hasattr(order, "delivery_address") and order.delivery_address:
            addr = order.delivery_address
            order_data["delivery_address"] = addr.to_dict()
            # The address as the customer names it (its title, else its street line): the one rule every address
            # payload publishes as `display_label`, so the website's order cards print it instead of picking fields.
            order_data["delivery_address_label"] = address_display_label(addr)
            # The district by its name in the request's language (shared.constants, as /addresses names it); a
            # free-text district from an older row stays as it was typed. The website never prints the stored key.
            from shared.constants import get_district_name

            order_data["delivery_address_district_label"] = (
                get_district_name(addr.district, get_current_language()) if addr.district else None
            )

        return order_data

    except Exception as e:
        # Fallback serialization
        return {
            "id": order.id,
            "order_number": order.order_number,
            "user_id": order.user_id,
            "status": str(order.status),
            # The order's own status. A NULL status is one way to land here, so this
            # read must not raise either.
            "display_status": order.status.value if order.status is not None else None,
            "total_amount": float(order.total_amount),
            "created_at": order.created_at.isoformat(),
            # Fail closed. Never re-run the rules here: they read relationships, and a
            # second raise would turn this degraded answer into a 500.
            "customer_actions": copy.deepcopy(CLOSED_CUSTOMER_ACTIONS),
            "error": f"Partial serialization due to: {str(e)}",
        }


# How many lines a COMPACT items summary shows before collapsing the rest
# into "+N more". This used to be decided independently by each caller (3 in
# the delivery rows, 5 in the admin order serializer, unlimited elsewhere), so
# the same order truncated differently depending on which screen you opened.
# One number, one place: change it here or not at all.
ORDER_ITEMS_SUMMARY_LIMIT = 3


def summarize_order_items(
    order: Optional[Order],
    limit: int = ORDER_ITEMS_SUMMARY_LIMIT,
    *,
    with_prices: bool = False,
) -> Dict[str, Any]:
    """The compact "what's in this order" summary, for cards and list rows.

    Returns the first `limit` lines plus the counts needed to say "+N more"
    honestly — `total_count` is always the true number of lines, so a caller
    can never mistake a truncated list for a complete one.

    `with_prices` exists for the admin order serializer, which shows money on
    the same rows. It widens each item; it must not change WHICH items appear
    or how many, because that is the rule this function exists to own.

    Degrades rather than raises: this feeds read models (the dispatch board,
    delivery rows) where a missing order or a dangling product must not blank
    the surrounding card. A product whose row is gone is still identified by
    id, so whoever has to fix the data can find it.
    """
    items = list(getattr(order, "order_items", None) or []) if order is not None else []

    shown: List[Dict[str, Any]] = []
    for item in items[:limit]:
        entry: Dict[str, Any] = {
            "product_id": item.product_id,
            "product_name": item.product.name if item.product else f"Product #{item.product_id}",
            "quantity": item.quantity,
            "is_reward": is_free_reward_item(item),
        }
        if with_prices:
            entry["unit_price"] = float(item.unit_price or 0)
            entry["total_price"] = float(item.total_price or 0)
        shown.append(entry)

    return {
        "items": shown,
        "total_count": len(items),
        "hidden_count": max(0, len(items) - limit),
    }


def format_order_items_summary(order: Optional[Order], limit: int = ORDER_ITEMS_SUMMARY_LIMIT) -> str:
    """The same summary as a single line, for surfaces that have no room for a list.

    Deliberately a thin render over `summarize_order_items` rather than its own
    traversal — the truncation and the "+N more" wording have to agree with the
    structured form, because the two are shown for the same orders on adjacent
    screens.
    """
    summary = summarize_order_items(order, limit)
    if not summary["items"]:
        return ""

    rendered = ", ".join(f"{item['product_name']} x{item['quantity']}" for item in summary["items"])
    if summary["hidden_count"]:
        rendered += f" +{summary['hidden_count']} more"
    return rendered


def order_item_split(order_item: OrderItem) -> Dict[str, Any]:
    """THE publisher of a stored order line's money (spec 2026-11-16 §5.7): `unit_price`, `discount_amount`,
    `courtesy_quantity`, `courtesy_unit_price`, `regular_quantity` and `total_price`, as floats (or None).

    Every surface that shows a stored line reads it (the order API, the order-edit history; an admin order detail that
    shows the split must read it too), so a new or renamed field moves everywhere at once. It reads the STORED columns
    and never recomputes them: a stored row is a fact, so a read publishes it even when `line_money` would refuse it,
    and never fails. On a courtesy line `unit_price` x `quantity` is not `total_price`, so a client prints these and
    never subtracts: `regular_quantity` is published for that reason.
    """
    courtesy_quantity = order_item.courtesy_quantity
    return {
        "unit_price": float(order_item.unit_price or 0),
        "discount_amount": float(order_item.discount_amount or 0),
        "courtesy_quantity": courtesy_quantity,
        "courtesy_unit_price": (
            float(order_item.courtesy_unit_price) if order_item.courtesy_unit_price is not None else None
        ),
        "regular_quantity": int(order_item.quantity) - courtesy_quantity if courtesy_quantity is not None else None,
        "total_price": float(order_item.total_price or 0),
    }


def serialize_order_item(order_item: OrderItem) -> Dict[str, Any]:
    """Serialize order item object"""
    try:
        product = order_item.product
        images = product.images or []
        return {
            "id": order_item.id,
            "product_id": order_item.product_id,
            "product_name": product.name,
            # The name the customer reads, in the request's language (the product's own translation, as the
            # subscription page and the product card name it); `product_name` stays the stored name for the bots.
            "product_display_name": product.get_translated("name", get_current_language()) or product.name,
            # The product's first image (the one the shop shows), or None: the website's order lines draw it.
            "product_image": images[0] if images else None,
            "product_sku": product.sku,
            "quantity": order_item.quantity,
            **order_item_split(order_item),
            "is_reward": is_free_reward_item(order_item),
        }
    except Exception:
        return {
            "id": order_item.id,
            "product_id": order_item.product_id,
            "quantity": order_item.quantity,
            **order_item_split(order_item),
            "is_reward": is_free_reward_item(order_item),
        }


def serialize_reorder_info(candidate: Optional[Order], open_order: Optional[Order]) -> Dict[str, Any]:
    """The `data` of GET /orders/reorder-info: the order a reorder would repeat and the order
    already open. `open_order.status` is the customer-facing `display_status`."""
    from business_app.services.order_schedule_service import OrderScheduleService
    from business_app.services.order_service import OrderService

    candidate_data = None
    if candidate is not None:
        address = OrderService.reorder_address(candidate)
        candidate_data = {
            "order_id": candidate.id,
            "order_number": candidate.order_number,
            "items": [
                {"product_id": line.product_id, "product_name": line.product.name, "quantity": line.quantity}
                for line in OrderService.reorderable_lines(candidate)
            ],
            "address": (
                {"id": address.id, "title": address.title, "full_address": address.full_address}
                if address is not None
                else None
            ),
        }
    open_data = None
    if open_order is not None:
        open_data = {
            "id": open_order.id,
            "order_number": open_order.order_number,
            "status": OrderScheduleService.customer_display_status(open_order),
        }
    return {"candidate": candidate_data, "open_order": open_data}


def serialize_order_delivery(delivery) -> Dict[str, Any]:
    """Serialize delivery information for the customer's order reads.

    It does not carry `estimated_delivery_time`: that is the dispatcher's formula, which the customer is no longer
    shown (honest-ETA spec 2026-11-03 §4.8). The arrival time is Track's `eta_*` fields.
    """
    try:
        return {
            "id": delivery.id,
            "tracking_number": delivery.tracking_number,
            "status": delivery.status.value if hasattr(delivery.status, "value") else str(delivery.status),
            "actual_delivery_time": (
                delivery.actual_delivery_time.isoformat() if delivery.actual_delivery_time else None
            ),
            "delivery_attempts": getattr(delivery, "delivery_attempts", 0),
            "failed_delivery_reason": getattr(delivery, "failed_delivery_reason", None),
            "customer_rating": getattr(delivery, "customer_rating", None),
            "customer_feedback": getattr(delivery, "customer_feedback", None),
            "current_location_lat": getattr(delivery, "current_location_lat", None),
            "current_location_lng": getattr(delivery, "current_location_lng", None),
            "last_location_update": (
                delivery.last_location_update.isoformat() if getattr(delivery, "last_location_update", None) else None
            ),
            "delivery_person_name": (
                getattr(delivery.delivery_person, "full_name", None)
                if hasattr(delivery, "delivery_person") and delivery.delivery_person
                else None
            ),
            "delivery_person_phone": (
                getattr(delivery.delivery_person, "phone", None)
                if hasattr(delivery, "delivery_person") and delivery.delivery_person
                else None
            ),
        }
    except Exception:
        return {"id": delivery.id, "tracking_number": delivery.tracking_number, "status": str(delivery.status)}


def payability_fields(order, payment) -> Dict[str, Any]:
    """THE admin answer to "may money still be taken for this order online", for the admin Orders payloads only.

    `order_is_payable_online` (payment_projection.py) is the single authority —
    the same function the Click PREPARE guard refuses on, derived from
    `order_is_resolved`, so reconcile, PREPARE and the admin drawer agree by
    construction. Before B3 the admin Orders page re-derived it from "we stored
    a payment_link once", which is wrong for policy case B (DELIVERED, unpaid,
    Click rail, payment PENDING): payable BY DESIGN — the money can still
    arrive and the receipt still has to be issued.

    The customer payloads do not carry these fields: the customer's Pay is the
    published `customer_actions.pay` (spec 2026-10-27 §4.2), which
    `retry-payment` enforces.

    * ``payable_payment_link`` is the STORED link, non-null ONLY when following
      it would work. The admin's two buttons open THAT link, so they need a
      URL. Publishing a boolean and the raw URL separately would leave every
      call site to pair them by hand (`payment_link && is_payable`, href from
      the other one) — which is exactly the two-values-out-of-step shape that
      let `Orders.js` ship the same wrong test twice. Collapsed into one value,
      the truthiness test and the href are the same expression and a button
      aimed at a dead link is not writable.
    * ``is_payable`` is the authority's answer verbatim.

    ``payment_link`` stays published RAW alongside this. The admin audit row has
    to distinguish "a link was issued and is now dead" from "no link was ever
    issued", and that needs both values.
    """
    payable = order_is_payable_online(order, payment)
    return {
        "is_payable": payable,
        "payable_payment_link": (getattr(payment, "payment_link", None) if payable else None),
    }


def serialize_order_payment(payment) -> Dict[str, Any]:
    """Serialize payment information for the customer payloads. Whether the customer may pay is the order's
    published `customer_actions.pay`, not a field here."""
    projection = get_payment_projection(payment)
    fiscalization = getattr(payment, "fiscalization", None)

    try:
        return {
            "id": payment.id,
            "payment_method": (
                payment.payment_method.value
                if hasattr(payment.payment_method, "value")
                else str(payment.payment_method)
            ),
            "payment_status": payment.status.value if hasattr(payment.status, "value") else str(payment.status),
            "amount": float(projection["amount"]),
            "amount_collected": float(projection["amount_collected"]),
            "outstanding_amount": float(projection["outstanding_amount"]),
            "net_outstanding_amount": float(net_open_receivable_amount(payment)),
            "amount_paid": float(paid_amount(payment)),
            "currency": getattr(payment, "currency", "UZS"),
            "transaction_id": getattr(payment, "provider_transaction_id", None),
            "provider_transaction_id": getattr(payment, "provider_transaction_id", None),
            "payment_provider": getattr(payment, "payment_provider", None),
            "payment_link": getattr(payment, "payment_link", None),
            "paid_at": payment.paid_at.isoformat() if getattr(payment, "paid_at", None) else None,
            "last_collected_at": (
                payment.last_collected_at.isoformat() if getattr(payment, "last_collected_at", None) else None
            ),
            "collection_events_count": len(getattr(payment, "cash_collection_allocations", []) or []),
            "fiscalization_status": (
                fiscalization.status.value if fiscalization and hasattr(fiscalization.status, "value") else None
            ),
            "fiscalization": fiscalization.to_dict() if fiscalization else None,
        }
    except Exception:
        return {
            "id": payment.id,
            "payment_method": str(payment.payment_method),
            "payment_status": str(payment.status),
            "amount": float(projection["amount"]),
            "amount_collected": float(projection["amount_collected"]),
            "outstanding_amount": float(projection["outstanding_amount"]),
            "net_outstanding_amount": float(net_open_receivable_amount(payment)),
            "amount_paid": float(paid_amount(payment)),
            "payment_link": getattr(payment, "payment_link", None),
        }


def serialize_order_statistics(stats_data: Dict[str, Any], period: str) -> Dict[str, Any]:
    """Serialize order statistics"""
    return {
        "period": period,
        "total_orders": stats_data.get("total_orders", 0),
        "total_spent": float(stats_data.get("total_spent", 0)),
        "average_order_value": float(stats_data.get("average_order_value", 0)),
        "orders_by_status": stats_data.get("orders_by_status", {}),
        "top_products": stats_data.get("top_products", []),
        "monthly_spending_trend": {k: float(v) for k, v in stats_data.get("monthly_spending_trend", {}).items()},
    }


def serialize_order_quote(priced, *, courtesy_status) -> Dict[str, Any]:
    """The admin basket quote: the priced lines with the courtesy split, the totals, the courtesy block and the
    person's courtesy status. Every figure is the server's (a client prints, never subtracts)."""
    from business_app.serializers.price_courtesy_serializers import serialize_courtesy_status, serialize_price_courtesy
    from business_app.services.corporate_contract_service import PRICING_SOURCE_FALLBACK
    from business_app.services.price_change.publication import upcoming_price_block

    def _money(value):
        return None if value is None else float(value)

    return {
        "items": [
            {
                "product_id": line["product_id"],
                "product_name": line["product_name"],
                "quantity": line["quantity"],
                "unit_price": _money(line["unit_price"]),
                "discount_amount": _money(line.get("discount_amount")),
                "courtesy_quantity": line.get("courtesy_quantity"),
                "courtesy_unit_price": _money(line.get("courtesy_unit_price")),
                "regular_quantity": line.get("regular_quantity"),
                "total_price": _money(line["total_price"]),
                "is_contract_price": line["pricing_source"] != PRICING_SOURCE_FALLBACK,
                # `PricedOrder.payment_method` is always resolved, so the line's own source decides.
                "upcoming_price": upcoming_price_block(line["product_id"], pricing_source=line["pricing_source"]),
            }
            for line in priced.items
        ],
        "payment_method": priced.payment_method.value if priced.payment_method is not None else None,
        "subtotal": _money(priced.subtotal),
        "delivery_fee": _money(priced.delivery_fee),
        "discount_amount": _money(priced.discount_amount),
        "tier_discount": _money(priced.tier_discount),
        "total_amount": _money(priced.total_amount),
        "price_courtesy": serialize_price_courtesy(priced.courtesy_entry),
        "courtesy_status": serialize_courtesy_status(courtesy_status),
    }


def serialize_cart_estimate(estimate_data: Dict[str, Any]) -> Dict[str, Any]:
    """Serialize cart estimate data"""
    return {
        "subtotal": float(estimate_data.get("subtotal", 0)),
        "tax_amount": float(estimate_data.get("tax_amount", 0)),
        "delivery_fee": float(estimate_data.get("delivery_fee", 0)),
        "discount_amount": float(estimate_data.get("discount_amount", 0)),
        "loyalty_discount": float(estimate_data.get("loyalty_discount", 0)),
        "total": float(estimate_data.get("total", 0)),
        "items_total": float(estimate_data.get("items_total", 0)),
        "promo_discount": float(estimate_data.get("promo_discount", 0)),
        "loyalty_points_discount": float(estimate_data.get("loyalty_points_discount", 0)),
        "applied_promo_code": estimate_data.get("applied_promo_code"),
        "loyalty_points_used": estimate_data.get("loyalty_points_used", 0),
    }


# ============================================================================
# Order Edit (admin) request / response schemas
# ============================================================================


class OrderEditItemSpec(BaseModel):
    """One desired final-state line in an admin order-edit payload."""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel, populate_by_name=True)

    # None means "insert a new line item for this product". For an existing
    # line, pass the OrderItem id explicitly so the server can detect mismatches.
    order_item_id: Optional[int] = None
    product_id: int
    # Final desired quantity. 0 ⇒ remove the existing line item. Negative is rejected.
    quantity: int = Field(ge=0)


class OrderEditRequest(BaseModel):
    """Request body for POST /admin/orders/<id>/edit and /edit-preview."""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel, populate_by_name=True)

    items: List[OrderEditItemSpec] = Field(min_length=1)
    reason: str = Field(min_length=3, max_length=1000)


class OrderAddressChangeRequest(BaseModel):
    """Request body for PATCH /admin/orders/<id>/delivery-address."""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel, populate_by_name=True)

    # One of the order owner's saved addresses; the service judges whether it may take the order.
    address_id: int
    # Optional, for the order's history (R8). Stripped by the service.
    note: Optional[str] = Field(default=None, max_length=500)


class OrderEditPreviewResponse(BaseModel):
    """Response body for the preview endpoint."""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel, populate_by_name=True)

    blocking_reasons: List[str]
    warnings: List[str]
    items_before: List[Dict[str, Any]]
    items_after: List[Dict[str, Any]]
    totals_before: Dict[str, Any]
    totals_after: Dict[str, Any]
    cascade_summary: Dict[str, Any]
    is_post_delivery: bool


def serialize_order_edit_history(entry) -> Dict[str, Any]:
    """Serialize an OrderEditHistory row for the admin UI."""
    return entry.to_dict()


def serialize_delivery_slot(slot, target_date=None) -> Dict[str, Any]:
    """Serialize delivery slot"""
    try:
        return {
            "id": slot.id,
            "name": slot.name,
            "time_range": f"{slot.start_time}-{slot.end_time}",
            "delivery_fee": float(slot.delivery_fee),
            "premium_fee": float(getattr(slot, "premium_fee", 0)),
            "is_premium": getattr(slot, "is_premium", False),
            "available_capacity": getattr(slot, "max_orders", 0)
            - (
                slot.get_current_orders_count(target_date)
                if target_date and hasattr(slot, "get_current_orders_count")
                else 0
            ),
            "is_available": True,
        }
    except Exception:
        return {"id": slot.id, "name": slot.name, "delivery_fee": float(slot.delivery_fee), "is_available": True}
