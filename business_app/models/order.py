import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Mapping, Optional
from sqlalchemy import (
    CheckConstraint,
    Column,
    Integer,
    String,
    Boolean,
    Date,
    DateTime,
    Text,
    Time,
    ForeignKey,
    Enum,
    JSON,
    Index,
    Numeric,
    Float,
    func,
    text,
)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import relationship
from business_app import db
from business_app.utils.constants import (
    ORDER_SOURCE_PREFIXES,
)
from business_app.utils.delivery_window import format_delivery_window
from business_app.utils.order_totals import compute_order_total
from shared.enums import (
    OrderStatus,
    PaymentMethod,
    MarkingCodeLedgerEventType,
)
from business_app.models import TimestampMixin
from business_app.utils.helpers import generate_random_string

logger = logging.getLogger(__name__)


class Order(db.Model, TimestampMixin):
    __tablename__ = "orders"
    __table_args__ = (
        Index("idx_orders_user_status", "user_id", "status"),
        Index("idx_orders_status_created", "status", "created_at"),
        Index("idx_orders_user_created", "user_id", "created_at"),
        Index("idx_orders_delivery_date", "delivery_date"),
        # Place (address-group) queries join orders on delivery_address_id and
        # filter on status: ring-1 candidates inside the FOR UPDATE window, the
        # COD cap check on every cash order creation, the place debtor list and
        # correction replay. Without this the cap check seq-scans orders while
        # holding a row lock. Created in migration f7c3b9e1d5a2.
        Index("idx_orders_delivery_address_status", "delivery_address_id", "status"),
        # At most one order per sales visit (migration d4e7f9a2b6c1). Mirrored here --
        # `sqlite_where` alongside `postgresql_where`, the same way
        # `uq_visits_one_open_per_agent` is -- because this index is not a backstop: it is
        # THE guard that turns two overlapping "Place order" taps into one order, and the
        # SQLite test schema (db.create_all) has to carry it or that guard is unprovable.
        Index(
            "uq_orders_visit_id",
            "visit_id",
            unique=True,
            postgresql_where=text("visit_id IS NOT NULL"),
            sqlite_where=text("visit_id IS NOT NULL"),
        ),
        # Sales-agent attribution: pay and the agent KPIs select an agent's orders by source and
        # creator, and `created_by_staff_id` had no index. Created in migration b7e3c1a95d42.
        Index("ix_orders_order_source_created_by_staff_id", "order_source", "created_by_staff_id"),
    )

    id = Column(Integer, primary_key=True)
    order_number = Column(String(50), unique=True, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    status = Column(
        Enum(OrderStatus, name="order_status", values_callable=lambda x: [e.value for e in x]),
        default=OrderStatus.PENDING,
        index=True,
    )

    # Pricing
    subtotal = Column(Numeric(precision=10, scale=2), nullable=False, default=Decimal("0.00"))
    discount_amount = Column(Numeric(precision=10, scale=2), default=Decimal("0.00"))
    delivery_fee = Column(Numeric(precision=10, scale=2), default=Decimal("0.00"))
    loyalty_discount = Column(Numeric(precision=10, scale=2), default=Decimal("0.00"))
    # Loyalty TIER discount, granted only on the COD rail and only to the
    # customer's own bot or website order (`LoyaltyService.quote_tier_discount`
    # reads `order_source` and `is_subscription_order` below). Distinct from
    # discount_amount (subscription %) and loyalty_discount (redeemed reward):
    # the reward can sit beside either (a subscription order never carries this
    # one), and this one must never reach a Click fiscal receipt. The
    # ck_orders_tier_discount_nonneg CHECK lives in migration a1b7c3d9e5f2,
    # alongside the five sibling guards from b8e3c9f5d2a4.
    tier_discount = Column(
        Numeric(precision=10, scale=2),
        nullable=False,
        default=Decimal("0.00"),
        server_default="0.00",
    )
    total_amount = Column(Numeric(precision=10, scale=2), nullable=False, default=Decimal("0.00"))

    # Delivery information
    delivery_address_id = Column(Integer, ForeignKey("addresses.id"), nullable=True)
    # The contract that covered the delivery address when the order was placed or last moved, or NULL for a personal
    # order (spec 2026-12-07). Written ONLY at placement and by the address change; everything later in the order's
    # life reads it through `CorporateContractService.contract_for_order`, never the address bindings.
    contract_id = Column(
        Integer, ForeignKey("corporate_contracts.id", name="fk_orders_contract_id"), nullable=True, index=True
    )
    # the address pin at the DELIVERED transition, stored raw; read by the address move cap
    delivered_pin_latitude = Column(Float, nullable=True)
    delivered_pin_longitude = Column(Float, nullable=True)
    delivery_date = Column(Date, nullable=True)
    # Open-ended delivery window; either side may be NULL.
    #   (None, None) anytime · (12:00, 18:00) between
    #   (None, 10:00) until  · (19:00, None) after
    # See business_app/utils/delivery_window.py — the ONLY place these four
    # shapes are named. Advisory: nothing blocks a delivery outside the window.
    delivery_window_start = Column(Time, nullable=True)
    delivery_window_end = Column(Time, nullable=True)
    delivery_notes = Column(Text, nullable=True)
    is_urgent = Column(Boolean, default=False)

    # Payment
    payment_method = Column(
        Enum(PaymentMethod, name="payment_method", values_callable=lambda x: [e.value for e in x]), nullable=True
    )
    is_paid = Column(Boolean, default=False, index=True)
    paid_at = Column(DateTime(timezone=True), nullable=True)
    # When the order became payable on Click (spec 2026-10-27 §4.4, §17 Q3): its payment deadline counts from here.
    # Written only by `PaymentService.open_click_payment_window`; migration 3f8b2d6a9c41 stamped the deploy time on
    # every live unpaid online order. NULL when no window was opened (a cash order, or one an old-code worker placed
    # during the deploy), so it is read through `payment_window_start`, which falls back to `created_at`.
    online_payable_since = Column(DateTime(timezone=True), nullable=True)

    # Special fields
    is_subscription_order = Column(Boolean, default=False)
    subscription_id = Column(Integer, ForeignKey("subscriptions.id"), nullable=True)
    loyalty_points_used = Column(Integer, default=0)
    loyalty_points_earned = Column(Integer, default=0)

    # Order source tracking
    # web, telegram, mobile, phone. Only SELF_SERVICE_ORDER_SOURCES may carry a tier discount.
    order_source = Column(String(20), default="web")

    # Staff tracking (which operator/staff created the order, null for self-service)
    created_by_staff_id = Column(Integer, ForeignKey("users.id"), nullable=True)

    # Sales-agent visit that produced this order (phase 2a). Partial unique
    # uq_orders_visit_id in migration d4e7f9a2b6c1: at most one order per visit.
    visit_id = Column(Integer, ForeignKey("visits.id", name="fk_orders_visit_id"), nullable=True)

    @hybrid_property
    def payment_window_start(self) -> Optional[datetime]:
        """When the order's payment window opened: `online_payable_since`, else `created_at` for an order nothing
        stamped. `OrderService.payment_deadline` counts from this; in SQL it is the same COALESCE, so the sweep's
        candidate query and the deadline agree."""
        return self.online_payable_since or self.created_at

    @payment_window_start.inplace.expression
    @classmethod
    def _payment_window_start_expression(cls):
        return func.coalesce(cls.online_payable_since, cls.created_at)

    # Relationships
    user = relationship("User", foreign_keys=[user_id], back_populates="orders")
    created_by_staff = relationship("User", foreign_keys=[created_by_staff_id])
    delivery_address = relationship("UserAddress", back_populates="orders")
    order_items = relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")
    # `Payment.order_id` is unique, so `Order.payment` remains the canonical one-to-one payment link.
    payment = relationship("Payment", back_populates="order", uselist=False)
    delivery = relationship("Delivery", back_populates="order", uselist=False)
    subscription = relationship("Subscription", back_populates="orders")

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not self.order_number:
            self.order_number = self._generate_order_number()

    def _generate_order_number(self) -> str:
        """
        Generate a unique order number with format: {PREFIX}_{SEQUENCE}_{YY}

        Args:
            order_source: The source of the order (telegram, web, phone, admin, api, mobile)

        Returns:
            Order number string, e.g., "TG_000042_26"

        The sequence resets annually on January 1st for each source prefix.
        """

        # Get prefix for source (default to 'WB' for unknown sources)
        prefix = ORDER_SOURCE_PREFIXES.get(self.order_source, "WB")

        # Get current year
        current_year = datetime.now(timezone.utc).year
        year_suffix = str(current_year)[-2:]  # Last 2 digits

        # Get next sequence number atomically using PostgreSQL UPSERT
        try:
            result = db.session.execute(
                text(
                    """
                    INSERT INTO order_sequences (source_prefix, year, current_sequence, created_at, updated_at)
                    VALUES (:prefix, :year, 1, NOW(), NOW())
                    ON CONFLICT (source_prefix, year)
                    DO UPDATE SET
                        current_sequence = order_sequences.current_sequence + 1,
                        updated_at = NOW()
                    RETURNING current_sequence
                """
                ),
                {"prefix": prefix, "year": current_year},
            )
            sequence = result.scalar()

            # Format: PREFIX + _ + 6-digit sequence + _ + 2-digit year
            return f"{prefix}_{sequence:06d}_{year_suffix}"

        except Exception as e:
            # Fallback to legacy format if sequence generation fails
            logger.error(f"Failed to generate sequential order number: {e}")
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            random_suffix = generate_random_string(4).upper()
            return f"WB{timestamp}{random_suffix}"

    def calculate_total(self):
        """Calculate order total including discounts and delivery fee.

        The ARITHMETIC lives in `business_app.utils.order_totals` — the single
        implementation of the formula. This method's job is to source the
        operands off the row and write the result back.
        """
        self.subtotal = sum(item.total_price for item in self.order_items)

        # loyalty_discount holds the discount from a redeemed loyalty reward
        # (rewards-only; never a points->UZS conversion). Preserve whatever the
        # redemption engine set; defaults to Decimal("0.00") for non-reward orders.
        self.total_amount = compute_order_total(
            subtotal=Decimal(str(self.subtotal or 0)),
            discount_amount=Decimal(str(self.discount_amount or 0)),
            delivery_fee=Decimal(str(self.delivery_fee or 0)),
            loyalty_discount=Decimal(str(self.loyalty_discount or 0)),
            tier_discount=Decimal(str(self.tier_discount or 0)),
        )

        # NOTE: loyalty_points_earned is calculated by LoyaltyService.calculate_points_for_purchase()
        # when the order is confirmed/processed, using LoyaltyProgram configuration and tier multipliers.
        # Do NOT calculate points here to avoid duplication and ensure proper program settings are used.

        return self.total_amount

    def to_dict(self):
        return {
            "id": self.id,
            "order_number": self.order_number,
            "status": self.status.value,
            "subtotal": self.subtotal,
            "discount_amount": self.discount_amount,
            "delivery_fee": self.delivery_fee,
            "loyalty_discount": self.loyalty_discount,
            "tier_discount": self.tier_discount,
            "total_amount": self.total_amount,
            "contract_id": self.contract_id,
            "delivery_date": self.delivery_date.isoformat() if self.delivery_date else None,
            "delivery_window": format_delivery_window(self.delivery_window_start, self.delivery_window_end),
            "is_paid": self.is_paid,
            "is_urgent": self.is_urgent,
            "loyalty_points_used": self.loyalty_points_used,
            "loyalty_points_earned": self.loyalty_points_earned,
            "order_source": self.order_source,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "order_items": [item.to_dict() for item in self.order_items],
            "delivery_address": self.delivery_address.to_dict() if self.delivery_address else None,
            "delivery": self.delivery.to_dict() if self.delivery else None,
        }


class OrderItem(db.Model):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint(
            "(courtesy_quantity IS NULL) = (courtesy_unit_price IS NULL)", name="ck_order_items_courtesy_pair"
        ),
        CheckConstraint(
            "courtesy_quantity IS NULL OR (courtesy_quantity >= 1 AND courtesy_quantity <= quantity)",
            name="ck_order_items_courtesy_quantity",
        ),
    )

    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    contract_id = Column(Integer, ForeignKey("corporate_contracts.id"), nullable=True, index=True)
    contract_product_price_id = Column(
        Integer, ForeignKey("corporate_contract_product_prices.id"), nullable=True, index=True
    )
    quantity = Column(Integer, nullable=False)
    unit_price = Column(Numeric(precision=10, scale=2), nullable=False)
    discount_amount = Column(Numeric(precision=10, scale=2), default=Decimal("0.00"))
    total_price = Column(Numeric(precision=10, scale=2), nullable=False)
    # Loyalty free-product reward lines are flagged here so fiscalization /
    # marking-code accounting can skip them entirely (off the books).
    is_reward_item = Column(Boolean, nullable=False, default=False, server_default="false")
    # Price-change courtesy (spec 2026-11-16): how many of `quantity` were sold at the old price, and that price.
    # NULL in both when the line has no courtesy, never 0.
    courtesy_quantity = Column(Integer, nullable=True)
    courtesy_unit_price = Column(Numeric(precision=10, scale=2), nullable=True)

    order = relationship("Order", back_populates="order_items")
    # Removed back_populates since Product model doesn't have order_items relationship
    product = relationship("Product")
    contract = relationship("CorporateContract")
    contract_product_price = relationship("CorporateContractProductPrice")
    marking_code_allocations = relationship(
        "OrderItemMarkingCodeAllocation",
        back_populates="order_item",
        cascade="all, delete-orphan",
    )

    @classmethod
    def from_priced_line(cls, order_id: int, line: Mapping[str, Any]) -> "OrderItem":
        """Turn a priced line dict into a row: the one place an order constructor does it.

        `create_order` and `create_phone_order` both build their rows here, so a figure a pricing path
        adds to a line (the discount, the courtesy pair) reaches the row without either constructor
        learning about it. Keys other than the ones read below are ignored.
        """
        return cls(
            order_id=order_id,
            product_id=line["product_id"],
            contract_id=line.get("contract_id"),
            contract_product_price_id=line.get("contract_product_price_id"),
            quantity=line["quantity"],
            unit_price=line["unit_price"],
            discount_amount=line.get("discount_amount", Decimal("0.00")),
            total_price=line["total_price"],
            courtesy_quantity=line.get("courtesy_quantity"),
            courtesy_unit_price=line.get("courtesy_unit_price"),
        )

    def to_dict(self):
        return {
            "id": self.id,
            "product_id": self.product_id,
            "contract_id": self.contract_id,
            "contract_product_price_id": self.contract_product_price_id,
            "quantity": self.quantity,
            "unit_price": self.unit_price,
            "discount_amount": self.discount_amount,
            "total_price": self.total_price,
            "courtesy_quantity": self.courtesy_quantity,
            "courtesy_unit_price": self.courtesy_unit_price,
            "product": self.product.to_dict() if self.product else None,
        }


def is_free_reward_item(order_item) -> bool:
    """Whether an order item is a free loyalty-reward line.

    The `order_items.is_reward_item` column is THE rule (spec 2026-10-21 §4, R11), the same one
    fiscalization, rail pricing, pay rules, agent metrics and reorder reminders use. Price says
    nothing about it: a 0 UZS contract line is not a reward. A transient row reads None -> False.
    """
    return bool(order_item.is_reward_item)


class OrderStatusHistory(db.Model, TimestampMixin):
    """Track order status changes"""

    __tablename__ = "order_status_history"
    __table_args__ = (
        # `orders` has no `delivered_at` column, so "when did this land" is the
        # DELIVERED row here: the sales-agent D7 rate windows, the stock-out
        # projection and `last_delivered_qty` all filter `new_status` and read
        # `changed_at` (business_app/services/sales/replenishment_service.py).
        # Created in migration f1a2b3c4d5e6; mirrored here so the SQLite test
        # schema carries it and autogenerate does not propose dropping it.
        Index("idx_order_status_history_new_status_changed_at", "new_status", "changed_at"),
    )

    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False, index=True)
    old_status = Column(
        Enum(OrderStatus, name="order_status", values_callable=lambda x: [e.value for e in x]), nullable=False
    )
    new_status = Column(
        Enum(OrderStatus, name="order_status", values_callable=lambda x: [e.value for e in x]), nullable=False
    )
    changed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    changed_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    notes = Column(Text, nullable=True)

    # Additional context
    reason = Column(String(100), nullable=True)  # cancelled_by_customer, delivery_failed, etc.
    ip_address = Column(String(45), nullable=True)
    user_agent = Column(String(500), nullable=True)

    order = relationship("Order", backref="status_history")
    changed_by_user = relationship("User", foreign_keys=[changed_by])

    def to_dict(self):
        return {
            "id": self.id,
            "order_id": self.order_id,
            "old_status": self.old_status.value if self.old_status else None,
            "new_status": self.new_status.value if self.new_status else None,
            "changed_by": self.changed_by,
            "changed_at": self.changed_at.isoformat() if self.changed_at else None,
            "notes": self.notes,
            "reason": self.reason,
            "changed_by_user": (
                {
                    "id": self.changed_by_user.id,
                    "name": f"{self.changed_by_user.first_name} {self.changed_by_user.last_name}",
                    "role": self.changed_by_user.role.value,
                }
                if self.changed_by_user
                else None
            ),
        }


class OrderItemMarkingCodeAllocation(db.Model, TimestampMixin):
    """Audit/event ledger for marking-code reservations, releases, and usage."""

    __tablename__ = "order_item_marking_code_allocations"
    __table_args__ = (
        Index("idx_order_item_marking_code_allocations_item_created", "order_item_id", "created_at"),
        Index("idx_order_item_marking_code_allocations_code_created", "product_marking_code_id", "created_at"),
        Index("idx_order_item_marking_code_allocations_payment_created", "payment_id", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    order_item_id = Column(Integer, ForeignKey("order_items.id"), nullable=False, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False, index=True)
    payment_id = Column(Integer, ForeignKey("payments.id"), nullable=True, index=True)
    product_marking_code_id = Column(Integer, ForeignKey("product_marking_codes.id"), nullable=False, index=True)
    payment_fiscalization_id = Column(Integer, ForeignKey("payment_fiscalizations.id"), nullable=True, index=True)
    action = Column(
        Enum(
            MarkingCodeLedgerEventType,
            name="marking_code_ledger_event_type",
            values_callable=lambda x: [e.value for e in x],
        ),
        nullable=False,
        index=True,
    )
    actor_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    notes = Column(Text, nullable=True)
    event_metadata = Column(JSON, nullable=False, default=dict)
    occurred_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))

    order_item = relationship("OrderItem", back_populates="marking_code_allocations")
    order = relationship("Order", backref="marking_code_allocations")
    payment = relationship("Payment", back_populates="marking_code_allocations")
    marking_code = relationship("ProductMarkingCode", back_populates="allocation_events")
    payment_fiscalization = relationship("PaymentFiscalization", back_populates="marking_code_allocations")
    actor_user = relationship("User", foreign_keys=[actor_user_id])

    def to_dict(self):
        return {
            "id": self.id,
            "order_item_id": self.order_item_id,
            "order_id": self.order_id,
            "payment_id": self.payment_id,
            "product_marking_code_id": self.product_marking_code_id,
            "payment_fiscalization_id": self.payment_fiscalization_id,
            "action": self.action.value if hasattr(self.action, "value") else self.action,
            "actor_user_id": self.actor_user_id,
            "notes": self.notes,
            "event_metadata": self.event_metadata or {},
            "occurred_at": self.occurred_at.isoformat() if self.occurred_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class OrderEditHistory(db.Model, TimestampMixin):
    """Records each admin edit applied to a placed order.

    One row per edit operation. ``diff`` holds the structured before/after
    snapshot of order items plus the totals delta and a summary of each
    cascade (payment, loyalty, marking codes, sessions, corporate ledger).
    The row is the audit trail surfaced in the admin "Order changes" tab.
    """

    __tablename__ = "order_edit_history"
    __table_args__ = (
        Index("idx_order_edit_history_order_created", "order_id", "created_at"),
        Index("idx_order_edit_history_editor_created", "edited_by_user_id", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False, index=True)
    edited_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    edited_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    reason = Column(Text, nullable=False)
    diff = Column(JSON, nullable=False, default=dict)
    # Denormalised flag so the admin UI / analytics can quickly filter
    # post-delivery edits, which are the riskier ones to review.
    is_post_delivery = Column(Boolean, nullable=False, default=False, index=True)

    order = relationship("Order", backref="edit_history")
    edited_by_user = relationship("User", foreign_keys=[edited_by_user_id])

    def to_dict(self):
        return {
            "id": self.id,
            "order_id": self.order_id,
            "edited_by_user_id": self.edited_by_user_id,
            "edited_at": self.edited_at.isoformat() if self.edited_at else None,
            "reason": self.reason,
            "diff": self.diff or {},
            "is_post_delivery": self.is_post_delivery,
            "edited_by_user": (
                {
                    "id": self.edited_by_user.id,
                    "name": f"{self.edited_by_user.first_name} {self.edited_by_user.last_name}",
                    "role": (
                        self.edited_by_user.role.value
                        if hasattr(self.edited_by_user.role, "value")
                        else self.edited_by_user.role
                    ),
                }
                if self.edited_by_user
                else None
            ),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# Ensure related corporate models are registered before SQLAlchemy configures
# OrderItem relationship targets in app startup paths that import order models first.
from business_app.models.corporate import CorporateContract, CorporateContractProductPrice  # noqa: E402,F401
