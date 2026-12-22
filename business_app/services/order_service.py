"""
Order service for the Water Business Platform
"""

import logging
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo
from typing import TYPE_CHECKING, List, Dict, Any, Iterator, NamedTuple, Optional, Sequence, Tuple
from flask import current_app
from sqlalchemy import and_, desc, exists, func, or_, select
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from business_app.utils.service_logging import log_service_call, log_business_event

logger = logging.getLogger(__name__)

# `db.session.info` key: the ids of orders whose purchase award `OrderService.purchase_award_deferred` holds off.
_PURCHASE_AWARD_DEFERRED_KEY = "purchase_award_deferred_order_ids"

from business_app.models.order import Order, OrderItem  # noqa: E402
from business_app.models.payment import Payment  # noqa: E402
from business_app.models.price_change import PriceCourtesy  # noqa: E402
from business_app.models.product import Product  # noqa: E402
from business_app.services import customer_kind_shadow  # noqa: E402
from business_app.services.basket_rules import paid_lines_with_products  # noqa: E402
from business_app.utils.order_totals import compute_order_total  # noqa: E402
from business_app.services.stock_ownership import stock_owner  # noqa: E402
from business_app.utils.line_money import line_money  # noqa: E402
from business_app.utils.order_timing import delivered_order_instants_select  # noqa: E402
from business_app.models.subscription import Subscription  # noqa: E402
from business_app.models.user import User, UserAddress  # noqa: E402
from business_app.utils.exceptions import (  # noqa: E402
    ValidationError,
    NotFoundError,
    ConflictError,
    ForbiddenError,
    StateChangedError,
)
from shared.enums import (  # noqa: E402
    CashCollectionSource,
    OrderStatus,
    PaymentStatus,
    DeliveryStatus,
    DriverBottleSessionStatus,
    PaymentMethod,
    SubscriptionStatus,
)
from shared.constants import DISPLAY_TIMEZONE, ORDER_DISPLAY_AWAITING_NEW_DATE  # noqa: E402
from shared.status_transitions import is_valid_order_transition  # noqa: E402
from shared.settings import get_setting  # noqa: E402
from business_app.utils.timezone_utils import ensure_utc, get_utc_now  # noqa: E402
from business_app.utils.payment_projection import (  # noqa: E402
    FISCALIZED_RAILS,
    MONEY_HELD_PAYMENT_STATUSES,
    PAY_REFUSAL_DEADLINE_PASSED,
    pay_refusal,
)
from shared.payment_methods import (  # noqa: E402
    UnknownPaymentMethodError,
    UnsupportedPaymentMethodError,
    assert_customer_selectable,
    normalize_payment_method,
    resolve_repeatable_payment_method,
)
from business_app.utils.translations import get_translation  # noqa: E402
from business_app.utils.geo_validation import ensure_address_in_delivery_zone  # noqa: E402
from business_app.utils.validation_helpers import strip_reason  # noqa: E402
from business_app.models.order import OrderStatusHistory  # noqa: E402
from business_app.models.delivery import DeliveryStatusHistory  # noqa: E402
from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity  # noqa: E402

if TYPE_CHECKING:
    from business_app.services.sales.agent_order_approval_service import StaffApprovalHold

from business_app.utils.state_validators import (  # noqa: E402
    ACTIVE_ORDER_STATUSES,
    DELIVERY_CUSTOMER_CANCELLABLE_STATES,
    DELIVERY_WITH_DRIVER_STATES,
    assert_order_address_for_status,
    assert_order_creator_for_source,
)
from business_app import db  # noqa: E402

# Why a customer may not cancel their own order (F5, spec
# docs/superpowers/specs/2026-09-25-failed-delivery-awaits-new-date-design.md
# §3.3). Published as the `reason_code` of the ORDER_NOT_CUSTOMER_CANCELLABLE
# refusal; each client picks its own copy by it.
CUSTOMER_CANCEL_NOT_CANCELLABLE = "NOT_CANCELLABLE"
CUSTOMER_CANCEL_AWAITING_NEW_DATE = "AWAITING_NEW_DATE"
CUSTOMER_CANCEL_PAID = "PAID"
# Since 2026-10-21: the driver has picked the order up, or it is out for delivery. The code
# keeps its old name, which the customer bot and older builds already map.
CUSTOMER_CANCEL_WITH_DRIVER = "WITH_DRIVER"

# How the customer's own removal of an order goes (spec 2026-10-27 §5.1), published as `customer_actions.cancel.via`
# and sent back as `expected_via` on POST /orders/<id>/cancel: an ACTIVE subscription's order is skipped (one customer
# `delivery_skipped` log), an agent order still awaiting the store's answer is declined (the agent is told), and any
# other order is cancelled.
CUSTOMER_CANCEL_VIA_SKIP = "skip"
CUSTOMER_CANCEL_VIA_CANCEL = "cancel"
CUSTOMER_CANCEL_VIA_DECLINE = "decline"


class CustomerRemoval(NamedTuple):
    """What `OrderService.remove_order_as_customer` did: the order, the `via` it took, the customer's sentence, and
    the notification the route sends as `(kind, template_data)`, or None when nothing else is owed."""

    order: Order
    via: str
    message: str
    notification: Optional[Tuple[str, Dict[str, Any]]]


# The order statuses in which an unpaid online order has a payment deadline (spec 2026-10-27 §4.4): before the
# driver has it. `OrderService.payment_deadline_applies` is the whole rule.
PAYMENT_DEADLINE_STATUSES = frozenset({OrderStatus.PENDING, OrderStatus.CONFIRMED, OrderStatus.PREPARING})

# The `provider_data` key on an Asl belgisi-cancelled order's payment row that says its cash rescue was placed
# (`OrderService.rescue_order_after_psp_failure`): one rescue per cancelled order.
CASH_RESCUE_MARK = "cash_rescue"

# F6: an admin cancel or return names its reason. It is stored on the order's
# history row and, for a Delivery-page return, on the delivery's too. Both
# `reason` columns are String(100). Read from the models, never restated, so a
# migration that widens them widens this with them.
ADMIN_REASON_MAX_LENGTH = min(
    OrderStatusHistory.__table__.c.reason.type.length,
    DeliveryStatusHistory.__table__.c.reason.type.length,
)
# F6: the admin status moves that must name that reason. The admin status route
# enforces it, and GET /orders/statuses publishes it so the Orders page keeps no copy.
ADMIN_REASON_REQUIRED_STATUSES = frozenset({OrderStatus.CANCELLED, OrderStatus.RETURNED})

# A subscription order with no delivery window may be paid until its delivery day is over (spec 2026-10-23
# §4.5): the last minute of that day, local, which reads as the end of the day wherever it is quoted.
_END_OF_DELIVERY_DAY = time(23, 59)


def inventory_check_failed_message(unavailable: Sequence[str]) -> str:
    """THE "Inventory check failed" sentence an `ORDER_STOCK_UNAVAILABLE` refusal carries: every short product as
    `<name>: <reason>`, joined by "; ". `create_order`'s stock gate and the operator's phone order
    (`StaffService._raise_phone_order_refusal`) both refuse with it."""
    return "Inventory check failed: " + "; ".join(unavailable)


@dataclass(frozen=True)
class PricedOrder:
    """An order priced and not yet written: `OrderService.price_order`'s answer, which `create_order` charges and a
    quote shows. Each line carries the `line_money` fields, the courtesy pair when the courtesy lowered it,
    `product_name`, `is_reward_item` and its `pricing_source`."""

    items: List[Dict[str, Any]]
    payment_method: PaymentMethod
    order_source: str
    subtotal: Decimal  # the sum of the NET line totals, after the courtesy
    delivery_fee: Decimal
    discount_amount: Decimal  # order-level: the subscription's percentage
    tier_discount: Decimal  # quoted on the net subtotal
    total_amount: Decimal  # before a redeemed reward, which `create_order` applies inside its transaction
    courtesy_entry: Optional[PriceCourtesy]  # set only when the courtesy lowered a line; locked when claimed
    contract: Optional[Any] = None  # the CorporateContract covering the delivery address (spec 2026-12-07), or None


class OrderService:
    """Service for managing orders"""

    @property
    def min_order_amount(self):
        """The minimum order, read at each use: an admin's Settings-page change reaches a long-lived instance."""
        return current_app.config["MIN_ORDER_AMOUNT"]

    @property
    def max_order_items(self):
        """The most lines one order may hold, read at each use (Settings page)."""
        return current_app.config["MAX_ORDER_ITEMS"]

    def __init__(self, inventory_service=None, delivery_service=None):
        self._inventory_service = inventory_service
        self._delivery_service = delivery_service

    @property
    def inventory_service(self):
        """Lazy-initialise inventory service if not injected via constructor."""
        if self._inventory_service is None:
            from business_app.services.inventory_service import get_inventory_service

            self._inventory_service = get_inventory_service()
        return self._inventory_service

    @property
    def delivery_service(self):
        """Lazy-initialise delivery service if not injected via constructor."""
        if self._delivery_service is None:
            from business_app.services.delivery_service import DeliveryService

            self._delivery_service = DeliveryService()
        return self._delivery_service

    @staticmethod
    def customer_order_refusal(user: User) -> Optional[str]:
        """Why `user` may not place an order at all, or None when they may.

        The ONE expression of the rule. `create_order` raises this message, and the reorder-reminder
        recipient rule asks `customer_can_order` (spec 2026-10-09 §5 E2), so a reminder never
        invites an account this service would refuse. A phone is required; an entity needs its
        subtype (workplace or grocery store) assigned by an admin first, and legacy entity rows
        stay NULL until then.
        """
        if OrderService.missing_phone(user):
            refusal = OrderService._phone_required(user)
        elif OrderService.entity_subtype_unassigned(user):
            refusal = "Entity subtype must be assigned by admin before placing orders"
        else:
            refusal = None
        customer_kind_shadow.record("may_order", site="customer_order_refusal", user_id=user.id, old=refusal is None)
        return refusal

    @staticmethod
    def missing_phone(user: User) -> bool:
        """The ONE "no phone" rule of every order (`customer_order_refusal`: staff-placed and subscription orders
        too). A customer's own order asks more: `self_service_phone_missing`."""
        return not user.phone

    @staticmethod
    def self_service_phone_missing(user: User) -> bool:
        """The ONE rule of the phone a customer's OWN order needs (bot or website, POST /orders): a number they
        verified (`phone_verified_at`, stamped by Telegram sign-up, the website's phone sign-up and the OTP check).
        `ensure_self_service_phone` refuses without it, and `OnboardingService.next_step` publishes it as the phone
        step, so the checkout's phone step, the bot's Continue router and every reminder agree with that guard
        (a typed or admin-saved number that was never verified is sent to /verify-phone, never to a dead end)."""
        return OrderService.missing_phone(user) or not user.phone_verified

    @staticmethod
    def ensure_self_service_phone(user_id) -> None:
        """POST /orders' first refusal: `self_service_phone_missing`, in the customer's language (the sentence
        `customer_order_refusal` uses). Raises `ValidationError`, or `NotFoundError` for an unknown account."""
        user = db.session.get(User, int(user_id))
        if user is None:
            raise NotFoundError("User not found")
        if OrderService.self_service_phone_missing(user):
            raise ValidationError(OrderService._phone_required(user))

    @staticmethod
    def _phone_required(user: User) -> str:
        return get_translation("api.orders.phone_required", user.preferred_language or None)

    @staticmethod
    def entity_subtype_unassigned(user: User) -> bool:
        """An entity customer whose subtype (workplace or grocery store) an admin has not assigned yet: no order may
        be placed for it. The ONE expression of that half of `customer_order_refusal`; the operator search's
        `StaffService.phone_order_block` (B-36) publishes it to hide Create order."""
        return bool(user.is_entity_user and user.normalized_entity_subtype is None)

    @staticmethod
    def customer_can_order(user: User) -> bool:
        """`customer_order_refusal` as a yes/no, for callers that only need the answer."""
        return OrderService.customer_order_refusal(user) is None

    @staticmethod
    def payment_deadline(order: Order) -> datetime:
        """When an unpaid online order is cancelled, as an aware UTC instant (spec 2026-10-23 §2.5, §4.5).

        The ONE rule: `cancel_abandoned_orders` applies it, Pay closes at it where `payment_deadline_applies`
        (`payment_projection.pay_refusal`), and the subscription order notice, the cancellation notice and the
        published "Pay by" quote it. An ordinary order has CLICK_PAYMENT_WINDOW_HOURS (Settings > Payments) from when
        it became payable on Click (`Order.payment_window_start`, spec 2026-10-27 §4.4, §17 Q3: its
        `online_payable_since`, else its creation). A subscription order has the later of that and the end of its
        delivery window, or the end of its delivery day (local) when it has no window: never less than the full
        window, never before its delivery is over.
        """
        start = order.payment_window_start
        opened = ensure_utc(start) if start is not None else get_utc_now()
        deadline = opened + timedelta(hours=get_setting("CLICK_PAYMENT_WINDOW_HOURS"))
        if order.is_subscription_order and order.delivery_date is not None:
            end_of_delivery = datetime.combine(
                order.delivery_date,
                order.delivery_window_end or _END_OF_DELIVERY_DAY,
                tzinfo=ZoneInfo(DISPLAY_TIMEZONE),
            )
            deadline = max(deadline, end_of_delivery.astimezone(timezone.utc))
        return deadline

    @staticmethod
    def payment_deadline_applies(order: Order) -> bool:
        """Does `payment_deadline` bind this order (spec 2026-10-27 §4.4)? Only before the driver has it: the
        order is pending, confirmed or preparing (PAYMENT_DEADLINE_STATUSES), not with the driver
        (`order_is_with_driver`) and not waiting for a new date. An order the driver has, or one already
        delivered, is owed money, and cancelling it would be wrong, so its Pay stays until it is paid.

        Pay's refusal (`payment_projection.pay_refusal`) and the published "Pay by" sentence ask this."""
        from business_app.services.order_schedule_service import OrderScheduleService

        return (
            order.status in PAYMENT_DEADLINE_STATUSES
            and not OrderService.order_is_with_driver(order)
            and not OrderScheduleService.awaiting_new_date(order)
        )

    @log_service_call(operation_type="order", track_performance=True)
    @log_business_event(event_type="created", entity_type="order")
    def create_order(
        self,
        user_id: int,
        order_data: Dict[str, Any],
        *,
        bypass_cod_check: bool = False,
        subscription: Optional["Subscription"] = None,
        staff_approval_hold: Optional["StaffApprovalHold"] = None,
    ) -> Order:
        """
        Create a new order

        Args:
            user_id: ID of the user placing the order
            order_data: Order information including items, delivery address, etc.
            bypass_cod_check: When True, skip the COD active-debt cap. No customer
                path sets it (the PSP-failure rescue, ``rescue_order_after_psp_failure``,
                applies the cap too). Never expose this to the normal
                create_order API path.
            subscription: When set, this order is generated by that subscription.
                The order is stamped with subscription_id / is_subscription_order
                inside the same transaction, and the subscription's
                discount_percentage is applied to Order.discount_amount. Passing
                the row (rather than a discount amount) keeps the discount
                un-forgeable by callers.
            staff_approval_hold: The same-day hold `VisitService.place_order`
                decided under the outlet lock (compensation spec C14). When set,
                a `pending` agent_order_approvals row is written in this
                transaction, before the payment row, and nothing inside creation
                confirms the order. Like `bypass_cod_check`, never taken from an
                API payload: `place_order` is its only caller.

        Returns:
            Created Order object

        Raises:
            ValidationError: If order data is invalid
            NotFoundError: If user or products not found
        """
        # The one cast of the caller's id (owner C1, 2026-12-03): the customer routes pass the JWT identity, a
        # string, and every row this creates stores it as the owner. A string owner on the new payment made the
        # creation-time settle's ownership check (`settle_reserved_prepayment_if_covered`: `1 != "1"`) refuse every
        # credit, so prepayment never settled at booking.
        # A missing id stays missing, so it is refused below as "User not found", as before the cast.
        user_id = int(user_id) if user_id is not None else None
        # Validate order data
        self._validate_order_data(order_data)
        # The delivery zone (owner 2026-12-14, decision 1): an order is never placed for an address the zone refuses
        # (outside TASHKENT_POLYGON, or no map pin). Refused here, before any lock, pricing, courtesy claim, Redis
        # reservation or row, so nothing is written. Every creator meets it: checkout (bot, web), admin create, repeat,
        # the cash rescue, subscription billing, the sales visit, the try-out first order, the operator phone order.
        # A missing id loads nothing and is refused too.
        ensure_address_in_delivery_zone(self._requested_delivery_address(order_data))
        # The basket's accessory rows, before any row this create takes (spec 2026-11-18 §6.20, lock order step 2;
        # the courtesy entries and the order sequence come after). The availability check `reserve_inventory` makes
        # inside the transaction below, without this order's own lines, then runs under them just before the commit,
        # so two people cannot both take the last unit. The unlocked check in `_process_order_items` stays the early
        # answer. A water-only basket locks nothing.
        self.inventory_service.lock_accessory_rows(order_data["items"])
        from business_app.services.price_change.honest_confirm import assert_expected_total, parse_expected_total

        expected_total = parse_expected_total(order_data.get("expected_total"))

        # A subscription order's creation is told by its own notice (subscription_notices, spec 2026-10-23 §9),
        # sent after the subscription engine commits. The generic creation-time messages would say it twice: the
        # "confirmed" status notice (the instant COD confirmation, a business-account order paid at creation)
        # and the business-account payment confirmation. Later status notices are unchanged.
        announce_creation = subscription is None

        # A promo code and a redeemed loyalty reward are mutually exclusive on a
        # single order. Guard up front (before any DB work) so the conflict is
        # reported before points are touched or rows are created.
        reward_id = order_data.get("reward_id")
        if reward_id and order_data.get("promo_code"):
            raise ValidationError("A promo code and a loyalty reward cannot be used on the same order")

        # Get user
        user = User.query.get(user_id)
        if not user:
            raise NotFoundError("User not found")

        # A redeemed loyalty reward may only be applied by a loyalty-eligible
        # user. Reject early — before any reward lookup or DB writes.
        if reward_id:
            from business_app.services.loyalty_service import LoyaltyService

            if not LoyaltyService.is_user_loyalty_eligible(user):
                raise ValidationError("Loyalty rewards are not available for this account")

        # Who may order at all: one rule, shared with the reorder-reminder recipient rule.
        refusal = self.customer_order_refusal(user)
        if refusal is not None:
            raise ValidationError(refusal)

        # The request's lines and whether it asks for cash: the stock reservation below gates on them.
        items_data = order_data["items"]
        is_cash_order = self._requested_method_is_cash(order_data)
        # Priced by the one method a quote uses too. The claim locks the person's courtesy entries here, before
        # `Order(...)` takes the `order_sequences` row (courtesy lock first), and nothing commits before the
        # transaction below marks the entry used.
        priced = self.price_order(
            user, order_data, subscription=subscription, bypass_cod_check=bypass_cod_check, claim=True
        )

        # Create order
        created_by_staff_id = order_data.get("created_by_staff_id")
        # ARCH-006: staff-channel orders must record the creating operator.
        assert_order_creator_for_source(
            order_source=priced.order_source,
            created_by_staff_id=created_by_staff_id,
        )
        order = Order(
            user_id=user_id,
            status=OrderStatus.PENDING,
            subtotal=priced.subtotal,
            discount_amount=priced.discount_amount,
            delivery_fee=priced.delivery_fee,
            tier_discount=priced.tier_discount,
            total_amount=priced.total_amount,
            delivery_address_id=order_data["delivery_address"]["delivery_address_id"],
            payment_method=priced.payment_method,
            # A subscription-generated order is an ordinary order that happens to
            # carry a subscription_id — nothing downstream may branch on origin. Two exceptions:
            # `OrderService.can_reorder` (R8), a subscription order is never repeated by a reorder;
            # and tier pricing, a subscription order never carries a tier discount
            # (`LoyaltyService.quote_tier_discount`'s channel gate, spec 2026-10-23).
            subscription_id=subscription.id if subscription is not None else None,
            is_subscription_order=subscription is not None,
            delivery_date=order_data.get("delivery_date"),
            delivery_window_start=order_data.get("delivery_window_start"),
            delivery_window_end=order_data.get("delivery_window_end"),
            delivery_notes=order_data.get("delivery_notes"),
            is_urgent=bool(order_data.get("is_urgent", False)),
            # Points redeem only via rewards; orders never consume points directly.
            loyalty_points_used=0,
            order_source=priced.order_source,
            created_by_staff_id=created_by_staff_id,
            # The sales visit this order belongs to, when the caller has one. Set HERE and
            # not by the caller afterwards, because `uq_orders_visit_id` is only a real
            # one-order-per-visit guard while the INSERT that trips it happens inside the
            # transaction below: an assignment made after this method returns lands after
            # that commit released the caller's visit lock, and by then the duplicate order
            # is already real (and paid for).
            visit_id=order_data.get("visit_id"),
        )
        from business_app.services.corporate_contract_service import CorporateContractService

        # The contract covering that address when the order is placed (spec 2026-12-07 §3): the order keeps it.
        CorporateContractService.stamp_contract(order, priced.contract)

        # ARCH-008: explicit transaction boundary covering the entire order
        # creation flow. The previous code had three separate db.session.commit()
        # calls scattered through the method, which made partial-failure recovery
        # impossible — a downstream step could fail after an earlier step had
        # already persisted, leaving orphaned rows that needed manual cleanup.
        #
        # Now: ONE transaction covers Order + OrderItems + corporate prepayment +
        # Payment row + cash credit reservation. Any step raising rolls back the
        # whole thing — no orphans.
        #
        # Cross-system compensation:
        #   - Inventory reservation writes to Redis (not DB). It runs INSIDE the
        #     transaction so we know the order.id. If a later DB step fails, the
        #     except handler explicitly calls release_reservations(order.id) to
        #     undo the Redis writes; the DB rollback handles everything else.
        #   - Audit log entries via audit_logger are emitted post-commit (audit
        #     records describe successful events; rolled-back work doesn't fire).
        from business_app.utils.transactions import atomic_transaction

        reservation_result = None
        try:
            with atomic_transaction():
                db.session.add(order)
                db.session.flush()  # Get order ID inside the transaction

                # Add order items
                for item_data in priced.items:
                    order_item = OrderItem.from_priced_line(order.id, item_data)
                    db.session.add(order_item)
                db.session.flush()

                # The courtesy the pricing claimed is this order's now, in the claim's own transaction.
                if priced.courtesy_entry is not None:
                    from business_app.services.price_change.courtesy import mark_used

                    mark_used(priced.courtesy_entry, order)

                # Apply a redeemed loyalty reward (discount or free product) to this
                # order, atomically within the order transaction. Adjusts
                # order.loyalty_discount / order.total_amount or injects a free item,
                # deducts points, and records a RewardRedemption. Done before the
                # payment row is created so order.total_amount is final.
                if reward_id:
                    from business_app.services.loyalty_service import LoyaltyService

                    _redemption = LoyaltyService().apply_reward_to_order(order, reward_id, commit=False)
                    db.session.flush()
                    # A free-product reward injects an OrderItem that confirm_reservations
                    # will decrement at confirmation; include it in the reservation so it
                    # is availability-checked + reserved (prevents oversell). If the free
                    # product is out of stock, reservation fails and the whole order
                    # (incl. the points deduction) rolls back atomically.
                    if _redemption is not None and getattr(_redemption, "free_product_id", None):
                        from business_app.models.loyalty import LoyaltyReward

                        _free_reward = LoyaltyReward.query.get(_redemption.reward_id)
                        _free_qty = (_free_reward.free_product_quantity or 1) if _free_reward else 1
                        items_data = items_data + [{"product_id": _redemption.free_product_id, "quantity": _free_qty}]

                # The honest confirm: the total the customer's screen showed must be the total this order charges,
                # read after the reward and before anything is reserved (a refusal rolls the whole write back).
                assert_expected_total(expected_total, order.total_amount)

                # Reserve inventory (Redis-backed). Surface a failure as
                # ValidationError so the outer transaction rolls back DB state
                # alongside the Redis self-rollback in release_reservations.
                # For an accessory this is the decisive check: it runs under the row locks taken at the top and
                # answers from `VanStockService.sellable` without this order's lines; no Redis key is written for it.
                reservation_result = self.inventory_service.reserve_inventory(
                    order_id=order.id,
                    items=self._stock_gated_items(items_data, is_cash=is_cash_order),
                    user_id=user_id,
                )
                logger.info(f"CREATE ORDER: reservation_result: {reservation_result}")
                if not reservation_result["success"]:
                    # `reserve_inventory` returns this exact reason only for its
                    # own availability check (insufficient stock); any other
                    # reason is the `except Exception` arm around the Redis
                    # writes themselves (a transport/Redis failure) -- that is
                    # an infrastructure problem, not "out of stock", so it
                    # raises code-less exactly as it did before this task.
                    is_stock_shortage = reservation_result.get("reason") == "Insufficient inventory"
                    raise ValidationError(
                        f"Inventory reservation failed: {reservation_result['reason']}",
                        error_code="ORDER_STOCK_UNAVAILABLE" if is_stock_shortage else None,
                    )

                # Reserve corporate prepayment bottle units (DB writes participate
                # in this transaction). CorporateContractService is imported above, at stamp_contract.
                CorporateContractService().reserve_for_order(order.id)

                # C14: the same-day hold is written BEFORE the payment row. A business-account
                # payment completes inside `initialize_order_payment`, and its
                # `_handle_successful_payment` confirms a PENDING order unless a pending hold is
                # already flushed here. The hold commits, or rolls back, with the order.
                if staff_approval_hold is not None:
                    from business_app.services.sales.agent_order_approval_service import AgentOrderApprovalService

                    AgentOrderApprovalService.open_hold(order, staff_approval_hold)

                # Create the canonical payment row in the same transaction.
                # commit=False keeps the outer atomic_transaction in charge.
                from business_app.services.payment_service import PaymentService

                payment = PaymentService().initialize_order_payment(
                    order.id,
                    metadata={
                        "consume_marking_codes": bool(order_data.get("consume_marking_codes", False)),
                    },
                    commit=False,
                    trigger_notifications=announce_creation,
                )

                if priced.payment_method == PaymentMethod.CASH and payment:
                    from business_app.services.cash_collection_service import CashCollectionService

                    cash_collection_service = CashCollectionService()
                    cash_collection_service.reserve_customer_prepaid_credit_for_payment(
                        payment,
                        actor_user_id=user_id,
                    )
                    # Reserved balance that covers the whole order settles it now.
                    cash_collection_service.settle_reserved_prepayment_if_covered(
                        payment,
                        actor_user_id=user_id,
                    )

            # Post-commit side effects:
            logger.info("CREATE ORDER: Order has been inserted successfully")
            db.session.refresh(order)
            audit_logger.log_event(
                event_type=AuditEventType.ORDER_CREATED,
                action="inventory_reserved_for_order",
                severity=AuditSeverity.MEDIUM,
                resource_type="order",
                resource_id=str(order.id),
                description=f"Inventory reserved for order {order.order_number}",
                additional_data={
                    "order_id": order.id,
                    "order_number": order.order_number,
                    "reservation_expires_at": reservation_result.get("expires_at") if reservation_result else None,
                    "items_count": len(items_data),
                    # The charged figures, after the courtesy and the tier discount: the one money record of the order.
                    "subtotal": float(order.subtotal),
                    "total_amount": float(order.total_amount),
                },
            )
            logger.info("CREATE ORDER: FINISHED")

        except StateChangedError:
            # The honest confirm's refusal: the route answers it 409, so the blanket arm below must not rewrap it
            # as a 400. Raised before anything is reserved, and the transaction has rolled back.
            raise
        except (ValidationError, IntegrityError) as exc:
            # DB already rolled back by atomic_transaction. Release Redis
            # reservation if we got past inventory step.
            if reservation_result and reservation_result.get("success"):
                try:
                    self.inventory_service.release_reservations(order.id)
                except Exception:
                    logger.exception("Failed to release inventory after rollback for order %s", order.id)
            if isinstance(exc, IntegrityError) and not order_data.get("visit_id"):
                # An IntegrityError escapes ONLY to a caller that handed us a visit. For that
                # caller (`VisitService.place_order`) the unique index that fired inside this
                # transaction — `uq_orders_visit_id`, the one-order-per-visit guard — is a
                # CONFLICT it answers with 409 and the winning order's number, and a
                # message-only ValidationError leaves it nothing to branch on. Every OTHER
                # caller is written against the historical wrap and must keep it: subscription
                # billing catches ValidationError alone (it would crash the nightly run), and
                # the three order routes would turn a former 400 into a 500.
                raise ValidationError(f"Failed to create order: {str(exc)}")
            raise
        except Exception as e:
            logger.exception("Order creation failed for user %s", user_id)
            if reservation_result and reservation_result.get("success"):
                try:
                    self.inventory_service.release_reservations(order.id)
                except Exception:
                    logger.exception("Failed to release inventory after rollback for order %s", order.id)
            raise ValidationError(f"Failed to create order: {str(e)}")

        # A try-out customer's first order picks up their trial bottles (spec 2026-12-08 §1.2). After the order's
        # commit, in a transaction of its own; it never raises, so the order stands whatever it does.
        from business_app.services.tryout_service import TryoutService

        TryoutService.on_order_placed(order.id)

        # Instant COD confirmation for trusted customers: skip the PENDING
        # verification gate when the customer has a delivery history. First-time
        # COD customers stay PENDING and are confirmed by the
        # auto_confirm_pending_orders celery task. Best-effort: ANY failure here
        # (the trust lookup or the confirmation transition) must never fail order
        # creation, which already committed above. On failure we roll back any
        # uncommitted confirmation work and leave the order for the celery
        # auto-confirm backstop. (A confirmation side-effect that commits before
        # failing — e.g. DeliveryService.create_delivery's own commit — can leave
        # the order legitimately CONFIRMED; that is a correct outcome, so the log
        # below does not assert the order is still PENDING.)
        if priced.payment_method == PaymentMethod.CASH:
            try:
                from business_app.services.sales.agent_order_approval_service import AgentOrderApprovalService

                # C14: a held order is a manager's to confirm (OA2), never this block's. Asked
                # inside the try: a failing lookup must not fail a creation that already committed.
                if not AgentOrderApprovalService.is_awaiting(order.id) and self.customer_has_delivered_order(user_id):
                    self.update_order_status(
                        order.id,
                        OrderStatus.CONFIRMED,
                        notes="Auto-confirmed - returning customer (COD)",
                    )
            except Exception:
                db.session.rollback()
                logger.exception(
                    "Instant COD confirmation failed for order %s; any order still "
                    "PENDING is picked up by the celery auto-confirm backstop",
                    order.id,
                )

        return order

    def quote_order(self, user_id: int, order_data: Dict[str, Any]) -> PricedOrder:
        """READ-ONLY quote of an order for `user_id`: `price_order` with no claim and no COD cap. The cap decides
        whether an order may be PLACED, not what it costs (`StaffService.estimate_phone_order`'s precedent), so a
        quote never refuses a basket the operator is still building. Writes and locks nothing."""
        user = User.query.get(user_id)
        if not user:
            raise NotFoundError("User not found")
        self._validate_order_data(order_data)
        return self.price_order(user, order_data, claim=False, bypass_cod_check=True)

    def price_order(
        self,
        user: User,
        order_data: Dict[str, Any],
        *,
        subscription: Optional[Subscription] = None,
        bypass_cod_check: bool = False,
        claim: bool,
    ) -> PricedOrder:
        """Price `order_data` for `user`: the ONE pricing of an order, which `create_order` charges and a quote shows.

        In order: the lines and their contract coverage, the rail, the rail's price, the price-change courtesy, the
        subtotal (the net line totals), the delivery fee, the minimum, the subscription discount, the channel, the tier
        discount and the total, which must be positive. Raises every refusal `create_order` answers before it writes.

        `claim=True` is order creation: the stock check is audited and `apply_courtesy` locks every courtesy entry of
        the person, so the caller must hand `courtesy_entry` to `mark_used` in the same transaction with no commit in
        between. `claim=False` is a quote: it writes nothing and locks nothing. The lines are priced afresh on every
        call, so a claim never runs on lines a preview already lowered: when the claim finds the courtesy used, every
        line keeps its full price.
        """
        from business_app.services.loyalty_service import LoyaltyService, clamp_tier_discount
        from business_app.services.price_change.courtesy import apply_courtesy

        # Coverage first (spec 2026-10-09 §4.2): each line's covering contract row, priced at the
        # catalogue. The business-account default and its validator read contract_id /
        # contract_product_price_id, which do not depend on the method. The PRICE does.
        # The contract is the one covering THIS delivery address (spec 2026-12-07 §3), and the order records it.
        from business_app.services.corporate_contract_service import CorporateContractService

        delivery_address_id = (order_data.get("delivery_address") or {}).get("delivery_address_id")
        contract = CorporateContractService().contract_for_delivery(user.id, delivery_address_id)
        if delivery_address_id is not None:
            customer_kind_shadow.record(
                "tier_allowed",
                site="price_order",
                user_id=user.id,
                old=customer_kind_shadow.PERSON_LOYALTY_RULE,
                address_id=delivery_address_id,
                contract_id=contract.id if contract is not None else None,
            )
        items, _catalogue_subtotal = self._process_order_items(
            order_data["items"],
            contract=contract,
            is_cash_order=self._requested_method_is_cash(order_data),
            record_audit=claim,
        )

        # THE RAIL MUST BE KNOWN BEFORE THE ORDER CAN BE PRICED: a contract line's price and the
        # loyalty tier discount (`LoyaltyService.quote_tier_discount`) both follow it.
        # `_resolve_payment_method` reads only the payload and the lines' coverage, never a total.
        payment_method = self._resolve_payment_method(
            order_data,
            user=user,
            order_items=items,
            contract=contract,
            bypass_cod_check=bypass_cod_check,
        )
        items = self._price_items_for_method(items, payment_method)

        # The courtesy lowers lines the rail priced (spec 2026-11-16 §5.6); the subtotal and the tier quote read the
        # lowered lines, so they come after it.
        courtesy_entry = apply_courtesy(
            items,
            user_id=user.id,
            at=get_utc_now(),
            is_subscription_order=subscription is not None,
            claim=claim,
        )
        subtotal = sum((item["total_price"] for item in items), Decimal("0.00"))

        # The delivery fee is DeliveryService's one decision; every quote of this order reads the same call.
        delivery_fee = self.delivery_service.order_delivery_fee(order_data["delivery_address"], subtotal)

        # The MIN_ORDER_AMOUNT floor is checked against the GROSS basket. A
        # subscription discount is a merchant concession, not a smaller order —
        # gating on the net would hard-fail billing for any discounted
        # subscription whose basket sits just above the floor.
        gross_amount = subtotal + delivery_fee
        if gross_amount < self.min_order_amount:
            raise ValidationError(
                f"Minimum order amount is {self.min_order_amount}",
                error_code="ORDER_MIN_AMOUNT",
                details={"min_amount": float(self.min_order_amount)},
            )

        discount_amount = Decimal("0.00")
        if subscription is not None and subscription.discount_percentage:
            percentage = Decimal(str(subscription.discount_percentage))
            discount_amount = (subtotal * percentage / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if discount_amount > subtotal:
                raise ValidationError("Subscription discount cannot exceed the order subtotal")

        # The channel is part of the price, so it is read before the quote: the tier discount
        # follows it (spec 2026-10-23).
        order_source = order_data.get("order_source", "web")

        # Loyalty tier discount — the customer's own bot or website order on the
        # COD rail, never a subscription order. LoyaltyService is the ONE
        # place that decides whether it applies and at what live rate; this
        # method never holds a percentage. The basis is the paid lines that are
        # not accessories (`tier_discount_basis`, spec 2026-11-18 §6.7), and the
        # result is clamped LAST against the subtotal so no combination of
        # independently-configurable rates can drive the total negative or
        # violate ck_orders_tier_discount_nonneg. loyalty_discount is zero at
        # this point — a redeemed reward is applied inside `create_order`'s
        # transaction, and re-clamps there.
        tier_discount = clamp_tier_discount(
            LoyaltyService()
            .quote_tier_discount(
                user,
                LoyaltyService.tier_discount_basis(items),
                payment_method,
                order_source=order_source,
                is_subscription_order=subscription is not None,
            )
            .amount,
            subtotal=subtotal,
            discount_amount=discount_amount,
            loyalty_discount=Decimal("0.00"),
        )

        # `Order.calculate_total()` cannot be used here: no Order row exists yet
        # and this total GATES its own creation (the `<= 0` check below). Both
        # call `compute_order_total`, so they cannot disagree.
        total_amount = compute_order_total(
            subtotal=subtotal,
            discount_amount=discount_amount,
            delivery_fee=delivery_fee,
            # Rewards are redeemed against an EXISTING order
            # (LoyaltyService.apply_reward_to_order); none can be attached yet.
            loyalty_discount=Decimal("0.00"),
            tier_discount=tier_discount,
        )

        # A zero-total order is degenerate: there is nothing to charge, nothing
        # for a driver to collect, and initialize_order_payment cannot mint a
        # zero-amount Payment. Reject it rather than persisting the row.
        if total_amount <= 0:
            raise ValidationError("Order total must be positive after discounts")

        return PricedOrder(
            items=items,
            payment_method=payment_method,
            order_source=order_source,
            subtotal=subtotal,
            delivery_fee=delivery_fee,
            discount_amount=discount_amount,
            tier_discount=tier_discount,
            total_amount=total_amount,
            courtesy_entry=courtesy_entry,
            contract=contract,
        )

    def get_order(self, order_id: int, user_id: int = None) -> Order:
        """Get order by ID"""
        query = Order.query.options(
            joinedload(Order.order_items).joinedload(OrderItem.product),
            joinedload(Order.payment),
            joinedload(Order.delivery_address),
            joinedload(Order.delivery),
        ).filter_by(id=order_id)

        if user_id:
            query = query.filter_by(user_id=user_id)

        order = query.first()
        if not order:
            raise NotFoundError("Order not found")

        return order

    # implement order timeline retrieval
    def get_order_timeline(self, order_id: int) -> List[Dict[str, Any]]:
        """
        Get order status history as a timeline.

        Returns a list of timeline entries in chronological order,
        starting with order creation and including all status changes.

        Customer-only (`GET /orders/<id>` and `/orders/<id>/track`), so no entry
        carries the history row's `reason`: that column holds an admin's internal
        cancel/return reason (F6). `notes` IS shown; the customer bot prints it
        on its Track screen.

        While the order awaits a new date (F15), the wait is the current step.
        No entry above it is current, and a final `awaiting_new_date` entry
        carries when the delivery last failed. A failure writes no order
        history, so without this the last row would read as current beside
        the awaiting label. The entry is derived, never stored, so a reschedule
        takes it away.
        """
        from business_app.services.order_schedule_service import OrderScheduleService

        # First, get the order itself for the creation timestamp
        order = Order.query.get(order_id)
        if not order:
            return []

        awaiting = OrderScheduleService.awaiting_new_date(order)
        timeline = []

        # Add order creation as the first entry
        timeline.append(
            {
                "status": "created",
                "timestamp": order.created_at.isoformat() if order.created_at else None,
                "notes": None,
                "is_current": order.status == OrderStatus.PENDING and not awaiting,
            }
        )

        # Get status history from database
        history = (
            OrderStatusHistory.query.filter_by(order_id=order_id).order_by(OrderStatusHistory.changed_at.asc()).all()
        )

        for i, entry in enumerate(history):
            is_last = i == len(history) - 1
            timeline.append(
                {
                    "status": entry.new_status.value,
                    "timestamp": entry.changed_at.isoformat() if entry.changed_at else None,
                    "notes": entry.notes,
                    "is_current": is_last and not awaiting,  # Mark the last entry as current
                }
            )

        if awaiting:
            delivery = order.delivery
            failed_at = OrderScheduleService.failed_at_by_delivery([delivery.id]).get(delivery.id)
            timeline.append(
                {
                    "status": ORDER_DISPLAY_AWAITING_NEW_DATE,
                    # Dated as the operator's failed list dates it (spec §3.5): the latest
                    # FAILED history row, else the row's last update. The removed legacy
                    # issue writer set `failed` with no history row but stamped `updated_at`.
                    "timestamp": (failed_at or delivery.updated_at).isoformat(),
                    "notes": None,
                    "is_current": True,
                }
            )

        return timeline

    @staticmethod
    def closing_reason(order: Order) -> Optional[Dict[str, Any]]:
        """F19: the latest cancel or return that carries a reason, as the admin
        order detail shows it; None when there is none.

        Only an admin cancel or return writes `OrderStatusHistory.reason` (F6).
        A customer's, Payme's or a sweep's cancel has nothing to show. Admin-only:
        the customer timeline never publishes `reason`."""
        row = (
            OrderStatusHistory.query.options(joinedload(OrderStatusHistory.changed_by_user))
            .filter(
                OrderStatusHistory.order_id == order.id,
                OrderStatusHistory.new_status.in_(ADMIN_REASON_REQUIRED_STATUSES),
                OrderStatusHistory.reason.isnot(None),
            )
            .order_by(OrderStatusHistory.changed_at.desc(), OrderStatusHistory.id.desc())
            .first()
        )
        if row is None:
            return None
        return {
            "status": row.new_status.value,
            "reason": row.reason,
            "changed_by_name": row.changed_by_user.full_name if row.changed_by_user else None,
            "changed_at": row.changed_at.isoformat() if row.changed_at else None,
        }

    def get_user_orders(
        self, user_id: int, status: OrderStatus = None, page: int = 1, per_page: int = 20
    ) -> Dict[str, Any]:
        """Get user's orders with pagination"""
        query = Order.query.options(
            joinedload(Order.order_items).joinedload(OrderItem.product),
            joinedload(Order.payment),
            joinedload(Order.delivery_address),
        ).filter_by(user_id=user_id)

        if status:
            query = query.filter_by(status=status)

        query = query.order_by(Order.created_at.desc())

        pagination = query.paginate(page=page, per_page=per_page, error_out=False)

        return {
            "orders": [self._serialize_order(order) for order in pagination.items],
            "total": pagination.total,
            "pages": pagination.pages,
            "current_page": page,
            "per_page": per_page,
            "has_next": pagination.has_next,
            "has_prev": pagination.has_prev,
        }

    def get_user_orders_paginated(
        self,
        user_id: int,
        page: int,
        per_page: int,
        status: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Get paginated user orders with optional status/date filters."""
        query = Order.query.options(
            joinedload(Order.order_items).joinedload(OrderItem.product),
            joinedload(Order.payment),
            joinedload(Order.delivery_address),
            joinedload(Order.delivery),
        ).filter_by(user_id=user_id)

        if status:
            try:
                query = query.filter(Order.status == OrderStatus(status))
            except ValueError as exc:
                raise ValidationError("Invalid status value") from exc

        if start_date:
            query = query.filter(Order.created_at >= start_date)
        if end_date:
            query = query.filter(Order.created_at <= end_date)

        pagination = query.order_by(Order.created_at.desc()).paginate(
            page=page,
            per_page=per_page,
            error_out=False,
        )
        return {
            "items": pagination.items,
            "total": pagination.total,
            "page": page,
            "per_page": per_page,
        }

    def get_order_details_for_user(self, order_id: int, user_id: int) -> Dict[str, Any]:
        """Return full order details for a user-owned order."""
        order = self.get_order(order_id, user_id=user_id)
        return {
            "order": order,
            "delivery": order.delivery,
            "timeline": self.get_order_timeline(order_id),
        }

    def get_user_and_address_for_order(
        self,
        user_id: int,
        delivery_address_id: Optional[int],
    ) -> Tuple[User, Optional[UserAddress]]:
        """Resolve and validate user and optional delivery address ownership."""
        user = User.query.get(user_id)
        if not user:
            raise NotFoundError("User not found")

        if delivery_address_id is None:
            return user, None

        address = UserAddress.query.filter_by(
            id=delivery_address_id,
            user_id=user_id,
        ).first()
        if not address:
            raise ValidationError("Invalid delivery address", error_code="INVALID_DELIVERY_ADDRESS")
        return user, address

    def get_user_or_raise(self, user_id: int) -> User:
        """Return user by id or raise not-found error."""
        user = User.query.get(user_id)
        if not user:
            raise NotFoundError("User not found")
        return user

    def get_user_order_statistics(self, user_id: int, period: str = "year") -> Dict[str, Any]:
        """Get aggregated order statistics for a user."""
        now = datetime.now(timezone.utc)
        start_date: Optional[datetime]
        if period == "month":
            start_date = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        elif period == "quarter":
            quarter_start_month = ((now.month - 1) // 3) * 3 + 1
            start_date = now.replace(
                month=quarter_start_month,
                day=1,
                hour=0,
                minute=0,
                second=0,
                microsecond=0,
            )
        elif period == "year":
            start_date = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        elif period == "all":
            start_date = None
        else:
            raise ValidationError("Invalid period value")

        query = Order.query.filter_by(user_id=user_id)
        if start_date:
            query = query.filter(Order.created_at >= start_date)

        total_orders, total_spent = query.with_entities(
            func.count(Order.id),
            func.coalesce(func.sum(Order.total_amount), 0),
        ).first()
        total_spent_value = float(total_spent or 0)

        status_rows = (
            query.with_entities(
                Order.status,
                func.count(Order.id),
            )
            .group_by(Order.status)
            .all()
        )
        status_counts = {}
        for status_value, count in status_rows:
            key = status_value.value if hasattr(status_value, "value") else str(status_value)
            status_counts[key] = count
        for enum_status in OrderStatus:
            status_counts.setdefault(enum_status.value, 0)

        top_products_query = (
            db.session.query(
                Product.name,
                func.sum(OrderItem.quantity).label("total_qty"),
            )
            .join(OrderItem, OrderItem.product_id == Product.id)
            .join(
                Order,
                Order.id == OrderItem.order_id,
            )
            .filter(Order.user_id == user_id)
        )
        if start_date:
            top_products_query = top_products_query.filter(Order.created_at >= start_date)
        top_products_rows = (
            top_products_query.group_by(
                Product.id,
                Product.name,
            )
            .order_by(desc("total_qty"))
            .limit(5)
            .all()
        )
        top_products = [{"name": name, "quantity": int(qty)} for name, qty in top_products_rows]

        monthly_spending: Dict[str, float] = {}
        monthly_samples = (
            db.session.query(
                Order.created_at,
                Order.total_amount,
            )
            .filter(Order.user_id == user_id)
            .all()
        )
        for created_at, total_amount in monthly_samples:
            if not created_at:
                continue
            month_key = created_at.strftime("%Y-%m")
            monthly_spending[month_key] = monthly_spending.get(month_key, 0.0) + float(total_amount or 0)

        # Keep only most recent 12 months to stabilize payload size.
        monthly_spending = dict(sorted(monthly_spending.items(), reverse=True)[:12])

        return {
            "period": period,
            "statistics": {
                "total_orders": int(total_orders or 0),
                "total_spent": total_spent_value,
                "average_order_value": round(total_spent_value / total_orders, 2) if total_orders else 0,
                "orders_by_status": status_counts,
                "top_products": top_products,
                "monthly_spending_trend": monthly_spending,
            },
        }

    @staticmethod
    def customer_has_delivered_order(user_id: int, *, exclude_order_id: Optional[int] = None) -> bool:
        """True if the customer has at least one DELIVERED order.

        Used to decide whether a new COD order may skip the PENDING
        verification gate and confirm immediately, and (with
        `exclude_order_id`) whether the order just delivered is the customer's
        first. Cheap existence lookup backed by the idx_orders_user_status
        (user_id, status) index.
        """
        query = db.session.query(Order.id).filter(Order.user_id == user_id, Order.status == OrderStatus.DELIVERED)
        if exclude_order_id is not None:
            query = query.filter(Order.id != exclude_order_id)
        return query.first() is not None

    @staticmethod
    def paid_lines(order: Order) -> List[OrderItem]:
        """The lines the customer paid for, in line order (`basket_rules.paid_lines_with_products`): every line but a
        free reward line. The PSP cash rescue re-creates exactly these, accessories included."""
        return sorted((line for line, _product in paid_lines_with_products(order.order_items)), key=lambda i: i.id)

    @staticmethod
    def reorderable_lines(order: Order) -> List[OrderItem]:
        """The lines a reorder copies (spec 2026-11-18 §6.8): the paid lines that are not accessories, in line order.
        A free reward line is never copied (the points that bought it were spent, or refunded, on that order), and
        neither is an accessory: "Order again", "Your usual", the repeat, the reorder label and the reminder's lines
        are water only. SQL twin: `reorderable_line_clause`."""
        return sorted(
            (line for line, product in paid_lines_with_products(order.order_items) if not product.is_accessory),
            key=lambda i: i.id,
        )

    @staticmethod
    def reorderable_line_clause() -> ColumnElement:
        """`reorderable_lines` as a criterion on `OrderItem`, for a query that aggregates lines ("Your usual")."""
        return and_(OrderItem.is_reward_item.is_(False), ~OrderItem.product.has(Product.is_accessory))

    @staticmethod
    def order_holds_water(order: Order) -> bool:
        """THE "holds water" rule (spec 2026-11-18 §6.3): False only for an order whose every line is an accessory.

        A free reward water line is water on the truck, so it counts. An order with no line at all is not
        accessory-only and keeps today's behaviour (none exist in the data; old test rows have none). The reminder
        clock, the price-change courtesy and the referral bonus read it through its SQL twin,
        `order_holds_water_clause`."""
        lines = order.order_items
        return not lines or any(not line.product.is_accessory for line in lines)

    @staticmethod
    def order_holds_water_clause() -> ColumnElement:
        """`order_holds_water` as a criterion on `Order`: a water line, or no line at all."""
        any_line = exists().where(OrderItem.order_id == Order.id)
        water_line = exists().where(OrderItem.order_id == Order.id, ~OrderItem.product.has(Product.is_accessory))
        return or_(water_line, ~any_line)

    @staticmethod
    def can_reorder(order: Order) -> bool:
        """The one reorder rule (R8): a one-off order (never a subscription's) with a line to copy."""
        return order.subscription_id is None and bool(OrderService.reorderable_lines(order))

    @staticmethod
    def reorder_candidate(user_id: int) -> Optional[Order]:
        """The customer's newest delivered order that `can_reorder`, by the shared DELIVERED instant
        (ties: the higher id). An order with no DELIVERED history row is never a candidate."""
        delivered = delivered_order_instants_select().where(Order.user_id == int(user_id)).subquery()
        newest_first = (
            db.session.execute(
                select(delivered.c.order_id).order_by(delivered.c.delivered_at.desc(), delivered.c.order_id.desc())
            )
            .scalars()
            .all()
        )
        for order_id in newest_first:
            order = db.session.get(Order, order_id)
            if OrderService.can_reorder(order):
                return order
        return None

    @staticmethod
    def open_order(user_id: int) -> Optional[Order]:
        """The customer's newest order in an active status (R9), subscription orders included."""
        return (
            Order.query.filter(Order.user_id == int(user_id), Order.status.in_(ACTIVE_ORDER_STATUSES))
            .order_by(Order.created_at.desc(), Order.id.desc())
            .first()
        )

    @staticmethod
    def reorder_address(order: Order) -> Optional[UserAddress]:
        """The order's delivery address when it is one of the customer's own, otherwise None. A
        defensive ownership check: a delivered order cannot lose its address (FK-refused delete,
        ck_orders_address_required_after_pending), so only another account's address can fail it."""
        address = order.delivery_address
        return address if address is not None and address.user_id == order.user_id else None

    def submit_order_feedback_for_user(
        self,
        order_id: int,
        user_id: int,
        rating: int,
        comment: Optional[str] = None,
    ) -> Order:
        """Persist feedback for a delivered user order."""
        order = self.get_order(order_id, user_id=user_id)
        if order.status != OrderStatus.DELIVERED:
            raise ConflictError("Feedback can be submitted only for delivered orders")
        if not order.delivery:
            raise ValidationError("Order has no delivery record")

        order.delivery.customer_rating = rating
        order.delivery.customer_feedback = comment
        db.session.commit()
        return order

    def repeat_order_for_user(self, order_id: int, user_id: int) -> Order:
        """Create a new order from an existing user-owned order: its `reorderable_lines` (spec 2026-11-18 §6.8), the
        paid water and never a free reward line or an accessory. An order the reorder rule refuses
        (`can_reorder`: a subscription's delivery, or nothing to copy) is a ConflictError (409) with the reorder
        refusal the order screens publish, the answer the cart's fill-from-order gives."""
        from business_app.services.customer_order_actions import reorder_refusal

        original_order = self.get_order(order_id, user_id=user_id)
        if not self.can_reorder(original_order):
            raise reorder_refusal()
        lines = self.reorderable_lines(original_order)
        if not original_order.delivery_address:
            raise ValidationError("Original order has no delivery address")

        # The original order's payment method may be a retired provider
        # (payme) or, on legacy rows, NULL — either of which create_order now
        # rejects outright. Resolve to something repeatable up front so the
        # customer-facing Reorder button (offered on every DELIVERED order)
        # doesn't 400 on old orders. See shared/payment_methods.py for the
        # collapsing rules.
        try:
            repeat_payment_method = resolve_repeatable_payment_method(original_order.payment_method)
        except (UnknownPaymentMethodError, UnsupportedPaymentMethodError) as exc:
            raise ValidationError(
                get_translation("api.orders.error.repeat_legacy_order_unsupported"),
                error_code="REPEAT_LEGACY_ORDER_UNSUPPORTED",
            ) from exc

        order_data = {
            "items": [{"product_id": item.product_id, "quantity": item.quantity} for item in lines],
            "delivery_address": {
                "delivery_address_id": original_order.delivery_address.id,
                "street": original_order.delivery_address.street_address,
                "latitude": original_order.delivery_address.latitude,
                "longitude": original_order.delivery_address.longitude,
            },
            "delivery_notes": original_order.delivery_notes,
            "payment_method": repeat_payment_method.value,
            "order_source": "web",
        }
        return self.create_order(user_id, order_data)

    def get_order_tracking_for_user(self, order_id: int, user_id: int) -> Dict[str, Any]:
        """Get tracking payload for a user-owned order."""
        from business_app.services.delivery_eta_service import DeliveryEtaService
        from business_app.services.order_schedule_service import OrderScheduleService

        order = self.get_order(order_id, user_id=user_id)
        timeline = self.get_order_timeline(order_id)

        return {
            "order": order,
            "delivery": order.delivery,
            "timeline": timeline,
            # What the customer is told about the arrival, as finished fields (honest-ETA spec 2026-11-03 §4.8).
            # `track_order` publishes the five `eta_*` keys as they are. The formula ETA on the delivery row is
            # never read here, and F15's "nothing while a failed delivery awaits a new date" is `customer_eta`'s.
            "eta": DeliveryEtaService().customer_eta(order, now=get_utc_now()).as_payload(),
            # F15: what the customer is shown. `track_order` publishes it on its
            # hand-built order dict, so no client works out the wait itself.
            "display_status": OrderScheduleService.customer_display_status(order),
        }

    def perform_bulk_action(self, action: str, order_ids: List[int], actor_user_id: int) -> List[Dict[str, Any]]:
        """Perform bulk actions for admin users on selected orders."""
        actor = User.query.get(actor_user_id)
        if not actor or not actor.is_admin:
            raise ForbiddenError("Admin access required")

        valid_actions = {"confirm", "cancel", "mark_priority", "assign_delivery"}
        if action not in valid_actions:
            raise ValidationError("Invalid action")

        results: List[Dict[str, Any]] = []
        for order_id in order_ids:
            order = Order.query.get(order_id)
            if not order:
                results.append({"order_id": order_id, "success": False, "error": "Order not found"})
                continue

            try:
                if action == "confirm":
                    self.update_order_status(order.id, OrderStatus.CONFIRMED, updated_by=actor_user_id)
                elif action == "cancel":
                    self.cancel_order(order.id, reason="Bulk cancellation", actor_user_id=actor_user_id)
                elif action == "mark_priority":
                    order.is_urgent = True
                    order.updated_at = datetime.now(timezone.utc)
                    db.session.commit()
                elif action == "assign_delivery":
                    from business_app.services.order_schedule_service import OrderScheduleService

                    OrderScheduleService.ensure_delivery_if_due(order)

                results.append({"order_id": order_id, "success": True})
            except Exception as exc:
                db.session.rollback()
                logger.exception("Bulk order action '%s' failed for order_id=%s", action, order_id)
                results.append({"order_id": order_id, "success": False, "error": str(exc)})

        return results

    def export_orders(
        self,
        format_type: str,
        filters: Dict[str, Any],
        start_date: Optional[str],
        end_date: Optional[str],
        user_id: int,
    ) -> Dict[str, Any]:
        """Build order export file and return metadata."""
        if format_type not in {"csv", "excel"}:
            raise ValidationError("Invalid format")

        query = Order.query.options(
            joinedload(Order.order_items).joinedload(OrderItem.product),
            joinedload(Order.delivery_address),
        )
        if filters.get("user_id") is not None:
            query = query.filter(Order.user_id == filters["user_id"])
        if filters.get("status"):
            try:
                query = query.filter(Order.status == OrderStatus(filters["status"]))
            except ValueError as exc:
                raise ValidationError("Invalid status value") from exc

        if start_date:
            try:
                query = query.filter(Order.created_at >= datetime.fromisoformat(start_date))
            except ValueError as exc:
                raise ValidationError("Invalid start_date format") from exc
        if end_date:
            try:
                query = query.filter(Order.created_at <= datetime.fromisoformat(end_date))
            except ValueError as exc:
                raise ValidationError("Invalid end_date format") from exc

        orders = query.order_by(Order.created_at.desc()).all()

        import csv
        import os
        import uuid

        extension = "xlsx" if format_type == "excel" else "csv"
        filename = f"orders_export_{user_id}_{uuid.uuid4().hex[:8]}.{extension}"
        filepath = os.path.join("/tmp", filename)

        with open(filepath, "w", newline="", encoding="utf-8") as csv_file:
            writer = csv.writer(csv_file)
            writer.writerow(["order_id", "order_number", "status", "total_amount", "created_at"])
            for order in orders:
                status_value = order.status.value if hasattr(order.status, "value") else order.status
                writer.writerow(
                    [
                        order.id,
                        order.order_number,
                        status_value,
                        float(order.total_amount),
                        order.created_at.isoformat() if order.created_at else "",
                    ]
                )

        file_size = os.path.getsize(filepath)
        expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
        return {
            "download_url": f"/tmp/{filename}",
            "file_size": file_size,
            "expires_at": expires_at,
        }

    @staticmethod
    def require_admin_reason(reason: Optional[str]) -> str:
        """F6: every admin cancel, and every admin MOVE to returned, names its reason.

        Stripped. A blank reason is refused (ADMIN_REASON_REQUIRED), and so is
        anything the history columns cannot hold (ADMIN_REASON_TOO_LONG); it is
        never cut. The caller stores it on the history row's `reason`, never in
        `notes`, which the customer bot prints on its Track screen.

        `cancel_order` and `update_order_status` do not call this. Their other
        callers (the abandoned-order sweep, the subscription cascade, Payme, the
        customer's own cancel, the agent-order decline) have no admin reason.

        The value comes straight from a JSON body, so a number, list or object
        is possible. It is no usable reason either: refused with
        ADMIN_REASON_REQUIRED before `strip_reason` (which takes text) sees it,
        so neither admin route answers a 500 or Python's own error text."""
        if reason is not None and not isinstance(reason, str):
            raise ValidationError("The reason must be text", error_code="ADMIN_REASON_REQUIRED")
        reason = strip_reason(reason, max_length=ADMIN_REASON_MAX_LENGTH, error_code="ADMIN_REASON_TOO_LONG")
        if reason is None:
            raise ValidationError("A reason is required", error_code="ADMIN_REASON_REQUIRED")
        return reason

    def update_order_status(
        self,
        order_id: int,
        new_status: OrderStatus,
        updated_by: int = None,
        notes: str = None,
        bottles_returned: int = None,
        commit: bool = True,
        *,
        history_reason: Optional[str] = None,
        asked_driver_id: Optional[int] = None,
        actor_role: Optional[str] = None,
        override_missing_units: bool = False,
        cash_collector_user_id: Optional[int] = None,
    ) -> Order:
        """Update order status.

        When ``commit`` is False the caller owns the transaction boundary —
        the status change and any side-effects spawned by
        ``_handle_status_change_actions`` are flushed but not committed,
        so a downstream failure rolls the whole sequence back.

        ``notes`` lands on the history row the customer's Track screen prints.
        ``history_reason`` lands on its staff-only ``reason`` (F6).

        No generic "your order is now <status>" notice is sent (owner 2026-12-07: switched off; it never had a
        template and never reached a customer). Customers hear from the delivery updates, the payment receipt,
        the edit notice and the bot's own screens.

        ``asked_driver_id`` is the driver a DELIVERED transition's shared-place question goes to: the acting
        driver on the driver's door flow, None everywhere else (the admin Orders path sends the case straight to
        admin review). Never inferred from ``updated_by``: an admin may also hold the driver role.

        ``actor_role`` is the office caller's role claim (the Orders page, the Delivery page). A DELIVERED refused for
        accessories the van does not hold (`STOCK_NOT_ON_BOARD`) publishes ``can_override`` from it
        (`VanStockBooking.override_block`); every other caller passes None and never qualifies.

        ``override_missing_units`` is the admin's "Mark delivered anyway" (spec 2026-11-18 §6.14): sent only by the two
        admin routes, never by bulk, the staff bot or the legacy route. It books the units the van lacks as found and
        opens a `delivered_unrecorded` case, announced after the commit (or by the caller that commits).

        ``cash_collector_user_id`` is who the caller records as the cash collector at the door once this DELIVERED
        lands (``StaffService.update_delivery_status``: the acting user, on an order it settles in cash); a refusal for
        accessories offers the override only when the collector rule accepts him (`VanStockBooking.override_block`).
        """
        order = Order.query.get(order_id)
        if not order:
            raise NotFoundError("Order not found")

        # Connect to DB status being potentially a string
        current_status = order.status
        if isinstance(current_status, str):
            try:
                # Try to convert string to Enum
                current_status = OrderStatus(current_status)
            except ValueError:
                # If invalid string, keep as is (validation will likely fail)
                pass

        # Validate status transition
        if not self._is_valid_status_transition(current_status, new_status):
            current_val = current_status.value if hasattr(current_status, "value") else str(current_status)
            new_val = new_status.value if hasattr(new_status, "value") else str(new_status)
            raise ValidationError(
                f"Cannot change status from {current_val} to {new_val}",
                error_code="ORDER_STATUS_TRANSITION_INVALID",
                details={"current_status": current_val, "requested_status": new_val},
            )

        # ARCH-006: required FKs must be present before crossing into states
        # that imply downstream fulfilment (delivery flow needs an address).
        assert_order_address_for_status(order, new_status)

        # F18: an order whose delivery failed is waiting for a new date. Moving
        # it forward would queue the customer "being prepared" / "out for
        # delivery" while nobody is coming. Refused before the claim below, so
        # nothing is written and nothing is queued. `assert_can_advance` is the
        # one rule; the operator's mark-preparing and bulk `process` call it too.
        if new_status in (OrderStatus.PREPARING, OrderStatus.OUT_FOR_DELIVERY):
            from business_app.services.order_schedule_service import OrderScheduleService

            OrderScheduleService.assert_can_advance(order)

        # C14: a held agent order reaches CONFIRMED only through the order-approval queue (OA2),
        # which closes the hold before it calls this. Refused before the claim below, so nothing is
        # written or queued, and an automatic path that forgot to ask `is_awaiting` fails loudly
        # here instead of bypassing the hold (R27).
        if new_status == OrderStatus.CONFIRMED:
            from business_app.services.order_zone_service import OrderZoneService
            from business_app.services.sales.agent_order_approval_service import AgentOrderApprovalService

            AgentOrderApprovalService.assert_not_awaiting(order)
            # The delivery zone (owner 2026-12-14, decisions 2-3): an order that would get a NEW delivery at an address
            # the zone refuses is never confirmed. Refused here, before any lock, the status claim and the inventory
            # confirmation, so nothing is written (no Redis release, no inventory audit rows). An order that already
            # has a Delivery row (return-to-pool, a held row) is not held (decision 4).
            OrderZoneService.assert_confirmable(order)

        # Update order
        old_status = current_status

        # Every Delivered (the Orders page, bulk, the driver's tap) takes the Delivery row, the Order row and the
        # product rows before anything else (`lock_for_delivered`, spec 2026-11-18 §6.20). The checks above take no
        # lock, so this is the first one this method takes; they decide on the pre-image read unlocked, as they
        # always did, and the claim below compares against it: a Delivered of this order that committed while this one
        # waited makes this one an idempotent no-op, not a refused transition.
        if new_status == OrderStatus.DELIVERED:
            self.lock_for_delivered(order_id)
        # Every death (the Orders page's Cancelled and Returned, bulk, Payme, the customer's cancel, the store's
        # decline, the deadline sweep) takes the Delivery row, then its Order row with the Order rows its credit may
        # write, the same way and for the same reason (`lock_for_dead_transition`, lock audit L1): before the claim,
        # so the claim compares against the pre-image and a transition committed while this one waited is answered
        # as a conflict, never a deadlock.
        elif new_status in (OrderStatus.CANCELLED, OrderStatus.RETURNED):
            self.lock_for_dead_transition(order_id)

        # SERIALISE THE TRANSITION ITSELF. Everything below — the delivery
        # completion, the COD settlement, the loyalty award, the bottle write
        # and the driver-session tally — assumes it is running exactly once per
        # transition. Nothing guaranteed that: two callers (an admin using the
        # dropdown while the driver submits at the door) both read the same
        # pre-image, both passed `_is_valid_status_transition`, and both ran the
        # whole branch. The bottle LEDGER survived it on idempotency keys, but
        # the driver-session tally is a bare `+=` and was credited twice, which
        # `compute_discrepancy()` then reads as the driver losing bottles.
        if not self._claim_status_transition(order, old_status, new_status):
            # A concurrent transaction already applied this exact transition.
            # Idempotent no-op: no side-effects, no second notification.
            return order
        self._read_claimed_order(order)

        order.status = new_status
        order.updated_at = datetime.now(timezone.utc)

        if updated_by:
            order.updated_by = updated_by

        # Update status-specific fields
        self._update_status_fields(order, new_status)

        # Create status history
        self.record_status_history(order_id, old_status, new_status, updated_by, notes, history_reason=history_reason)

        db.session.flush()

        # Handle status-specific actions (run before commit so a failure rolls
        # back the status change atomically).
        self._handle_status_change_actions(
            order,
            new_status,
            bottles_returned=bottles_returned,
            updated_by=updated_by,
            commit=commit,
            asked_driver_id=asked_driver_id,
            actor_role=actor_role,
            override_missing_units=override_missing_units,
            cash_collector_user_id=cash_collector_user_id,
        )

        if commit:
            db.session.commit()
            if new_status == OrderStatus.DELIVERED:
                from business_app.services.van_stock.booking import VanStockBooking

                VanStockBooking.announce_opened_cases()

        return order

    @log_service_call(operation_type="order", track_performance=True)
    @log_business_event(event_type="cancelled", entity_type="order")
    def cancel_order(
        self,
        order_id: int,
        user_id: int = None,
        reason: str = None,
        *,
        actor_user_id: int = None,
        process_payment_refund: bool = True,
        history_reason: Optional[str] = None,
    ) -> Order:
        """Cancel an order.

        ``reason`` is the history NOTE, shown to the customer; the tax-committee
        rescue reads its own marker back out of it. ``history_reason`` is an
        admin's internal reason (F6), stored on the history row's ``reason``."""
        from shared.enums import PaymentMethod

        order = self.get_order(order_id, user_id)

        # Ensure status is Enum for logic checks
        current_status = order.status
        if isinstance(current_status, str):
            try:
                current_status = OrderStatus(current_status)
            except ValueError:
                pass

        actor_id = actor_user_id if actor_user_id is not None else user_id

        # An order can be cancelled at any stage *except* once it is delivered
        # (or already cancelled). In-transit / out-for-delivery orders are now
        # cancellable too — the associated delivery is cancelled in cascade by
        # update_order_status -> _handle_status_change_actions, regardless of
        # how far the delivery had progressed.
        if current_status in [OrderStatus.DELIVERED, OrderStatus.CANCELLED]:
            raise ConflictError("Order cannot be cancelled")

        # Determine if stock was already deducted from the database
        # For non-cash orders: stock is deducted on CONFIRMED
        # For cash orders: stock is deducted on DELIVERED (which can't be cancelled anyway)
        is_cash_order = order.payment_method == PaymentMethod.CASH if order.payment_method else False
        stock_was_deducted = not is_cash_order and current_status in [
            OrderStatus.CONFIRMED,
            OrderStatus.PREPARING,
            OrderStatus.OUT_FOR_DELIVERY,
        ]

        # 🔴 THE STATUS TRANSITION RUNS FIRST, AND THE INVENTORY WORK AFTER IT.
        # `InventoryService.adjust_inventory` COMMITS per item, so with the
        # restock ahead of this call a failure inside the cancel cascade —
        # notably the deliberate `raise` when a card prepayment cannot be
        # settled — aborted a transaction that had already made the restock
        # durable, and the operator's retry restocked the same units a second
        # time. In a change series about derived stock that is not a risk worth
        # carrying. Settling the money is the step allowed to fail; nothing
        # irreversible may precede it.
        #
        # `stock_was_deducted` is computed above from the PRE-transition
        # status, so moving the work does not change what it decides.
        # Cancel order
        order = self.update_order_status(
            order_id, OrderStatus.CANCELLED, actor_id, reason, history_reason=history_reason
        )

        if stock_was_deducted:
            # Restore stock quantities for confirmed orders
            self._restore_stock_for_order(order, reason)
        else:
            # Just release Redis reservations for pending orders
            try:
                release_result = self.inventory_service.release_reservations(order_id)
                if release_result["success"]:
                    logger.info(f"Released inventory reservations for cancelled order {order_id}")
                else:
                    logger.warning(
                        f"Failed to release inventory reservations for order {order_id}: {release_result.get('reason')}"
                    )
            except Exception:
                logger.exception("Error releasing inventory reservations for order %s", order_id)

        # Reverse any applied reward redemption: refund spent points (non-tier-
        # qualifying), flip the redemption to cancelled, decrement reward usage.
        # Best-effort: a loyalty failure must not block the cancellation itself.
        from business_app.services.loyalty_service import LoyaltyService

        try:
            LoyaltyService().cancel_redemption_for_order(order_id, commit=True)
        except Exception:
            logger.exception("Failed to refund reward redemption for cancelled order %s", order_id)

        # Release reserved corporate prepayment units (if any).
        from business_app.services.corporate_contract_service import CorporateContractService

        CorporateContractService().release_for_order(
            order_id=order.id,
            reason=reason,
            actor_user_id=actor_id,
        )

        db.session.commit()

        # NO GATEWAY REFUND. Owner ruling 2026-08-24: "we never ever cancel
        # card / click paid payments ... We can cancel the order itself, and in
        # that case the payment will settle as prepaid customer balance." The
        # money is settled as customer credit inside update_order_status's
        # CANCELLED cascade (_handle_status_change_actions) — centralised there
        # for the same reason the marking-code and delivery cascades were, so the
        # admin status dropdown's direct call settles the money too.
        #
        # `process_payment_refund` stays in the signature: Payme's
        # CancelTransaction passes False at payme_provider.py:630 and its
        # protocol response depends on that call shape.
        #
        # Note: reserved marking codes AND the linked delivery are both released
        # in cascade inside update_order_status (_handle_status_change_actions,
        # CANCELLED branch) above, so every order-cancel path — including the
        # admin status dropdown's direct update_order_status call — frees them.

        return order

    @staticmethod
    def order_is_with_driver(order: Order) -> bool:
        """The driver has the order: it is `out_for_delivery` (also when an admin moved it there by hand
        without a pickup), or its delivery is picked up, in transit or arrived (DELIVERY_WITH_DRIVER_STATES),
        whatever the order's own status. A driver who has only accepted the stop (`assigned`) does not have
        it. `customer_cancel_block_code`'s WITH_DRIVER check, and the subscription page's "On the way"."""
        delivery = order.delivery
        return order.status == OrderStatus.OUT_FOR_DELIVERY or (
            delivery is not None and delivery.status in DELIVERY_WITH_DRIVER_STATES
        )

    @staticmethod
    def customer_cancel_block_code(order: Order) -> Optional[str]:
        """Why the customer may not cancel this order themselves, or None when they may (F5).

        The ONE answer. `serialize_order` publishes it in `customer_actions.cancel`, the
        payment refusal routes' advice asks it, and `cancel_order_as_customer` enforces it
        on locked rows, so the Cancel a customer is shown and the write it sends cannot
        disagree. The checks run in this order and the first match wins:

        1. NOT_CANCELLABLE: the order is no longer active.
        2. AWAITING_NEW_DATE: its delivery failed and it waits for a new date. Checked
           before the delivery checks below. Past PENDING, a `failed` delivery would
           otherwise fall to the generic leftover refusal (5). For a PENDING order (for
           example one moved returned -> pending over a still-failed delivery), check 5
           does not apply, so this check is the only thing that refuses it.
        3. PAID: money is in.
        4. WITH_DRIVER: the driver has picked the order up, or it is out for delivery
           (F5, amended 2026-10-21). That is, the order is `out_for_delivery`, including
           one an admin moved there by hand without a pickup, or its delivery is in
           DELIVERY_WITH_DRIVER_STATES (picked up, in transit, arrived), whatever the
           order's own status. A driver who has only accepted the stop (`assigned`) does
           not block, and neither does `preparing`.
        5. NOT_CANCELLABLE: past PENDING, a delivery row outside
           DELIVERY_CUSTOMER_CANCELLABLE_STATES is a leftover final row (returned,
           cancelled, delivered). It fails closed, with the generic refusal, because
           nobody picked it up. A PENDING order keeps its old answer and stays
           cancellable over such a row (controller ruling, 2026-10-21); the cancel
           cascade leaves a final row as it is.

        So there are three outcomes besides the first three checks: WITH_DRIVER, the
        leftover NOT_CANCELLABLE, and None (cancellable).

        Reads `order.status`, `order.is_paid`, `order.payment` and `order.delivery` only.
        The customer order list eager-loads both relationships.
        """
        from business_app.services.order_schedule_service import OrderScheduleService

        if order.status not in ACTIVE_ORDER_STATUSES:
            return CUSTOMER_CANCEL_NOT_CANCELLABLE
        if OrderScheduleService.awaiting_new_date(order):
            return CUSTOMER_CANCEL_AWAITING_NEW_DATE
        payment = order.payment
        # The payment can go through before `order.is_paid` is stamped; the money is in all the same.
        if order.is_paid or (payment is not None and payment.status in MONEY_HELD_PAYMENT_STATUSES):
            return CUSTOMER_CANCEL_PAID
        delivery = order.delivery
        if OrderService.order_is_with_driver(order):
            return CUSTOMER_CANCEL_WITH_DRIVER
        if (
            order.status != OrderStatus.PENDING
            and delivery is not None
            and delivery.status not in DELIVERY_CUSTOMER_CANCELLABLE_STATES
        ):
            # A leftover final row: fail closed, with the generic copy.
            return CUSTOMER_CANCEL_NOT_CANCELLABLE
        return None

    @staticmethod
    def customer_cancel_via(order: Order) -> Optional[str]:
        """How the customer's removal of this order goes, or None when they may not remove it (spec 2026-10-27
        §5.1). The first match wins:

        1. `customer_cancel_block_code` refuses: None.
        2. The store has not answered the Confirm/Decline its sales agent's order asked
           (`AgentOrderConfirmationService.pending_request`): CUSTOMER_CANCEL_VIA_DECLINE (D13).
        3. Its subscription is ACTIVE and the order is dated: CUSTOMER_CANCEL_VIA_SKIP (D10). A skip records the
           date it skips, so an order staff left undated (PATCH /admin/orders/<id>/schedule with no date, possible
           until the order has a delivery) is not a skip.
        4. Otherwise (an ordinary order, a paused or cancelled subscription's leftover (D11), an undated order):
           CUSTOMER_CANCEL_VIA_CANCEL.

        The ONE answer to "which removal does this order offer". `customer_actions.cancel` publishes it and
        POST /orders/<id>/cancel (`remove_order_as_customer`) enforces it on locked rows, against the
        `expected_via` the screen showed. Who may remove the order is still `customer_cancel_block_code`."""
        if OrderService.customer_cancel_block_code(order) is not None:
            return None
        return OrderService.customer_removal_kind(order)

    @staticmethod
    def customer_removal_kind(order: Order) -> str:
        """Steps 2-4 of `customer_cancel_via`: the removal this order's kind gives, whether or not the customer may
        still take it. A refused removal is worded by it (`customer_order_actions.cancel_refusal_copy`): a delivery
        of an ACTIVE subscription that can no longer be removed was a Skip, so it "can no longer be skipped"."""
        from business_app.services.sales.agent_order_confirmation_service import AgentOrderConfirmationService

        if AgentOrderConfirmationService.pending_request(order) is not None:
            return CUSTOMER_CANCEL_VIA_DECLINE
        subscription = order.subscription if order.subscription_id else None
        if (
            subscription is not None
            and subscription.status == SubscriptionStatus.ACTIVE
            and order.delivery_date is not None
        ):
            return CUSTOMER_CANCEL_VIA_SKIP
        return CUSTOMER_CANCEL_VIA_CANCEL

    def remove_order_as_customer(
        self,
        order_id: int,
        user_id: int,
        *,
        expected_via: Optional[str],
        reason_code: Optional[str] = None,
        reason_text: Optional[str] = None,
    ) -> CustomerRemoval:
        """The customer's POST /orders/<id>/cancel (spec 2026-10-27 §5.2): skip, cancel or decline the order, by
        `customer_cancel_via`, decided on locked rows.

        The rows are locked subscription, then Delivery, then Order with the Order rows its credit may write
        (`lock_for_dead_transition`): the order Skip-next and the pause/cancel cascade take them in, so a pause and
        this write queue on the subscription row instead of deadlocking. Then the rule answers first and the screen
        second: a refusal raises ValidationError (ORDER_NOT_CUSTOMER_CANCELLABLE, `_refuse_customer_cancel`), and a
        `via` other than `expected_via` (the screen is out of date, or sent none) raises StateChangedError. Either
        writes nothing.

        - skip: `SubscriptionService.skip_order_for_user` cancels the order and records one customer
          `delivery_skipped` log; the customer is sent the "delivery_skipped" notice.
        - cancel: `cancel_order_as_customer`; the customer is sent the ORDER_UPDATE notice.
        - decline: `AgentOrderConfirmationService.respond`, the bot's Decline, which tells the agent itself.

        Raises NotFoundError for a missing or foreign order. Returns the order, the `via` taken, the
        customer's sentence and the notification for the route to send (None when nothing else is owed)."""
        from business_app.services.sales.agent_order_confirmation_service import AgentOrderConfirmationService
        from business_app.services.subscription_service import SubscriptionService
        from business_app.utils import display_labels
        from business_app.utils.constants import NotificationType
        from business_app.utils.exceptions import StateChangedError

        order = db.session.get(Order, order_id)
        if order is None or order.user_id != user_id:
            raise NotFoundError("Order not found")
        if order.subscription_id is not None:
            SubscriptionService._fetch(Subscription.query.filter_by(id=order.subscription_id), lock=True)
        order = self.lock_for_dead_transition(order_id)
        block_code = self.customer_cancel_block_code(order)
        if block_code is not None:
            self._refuse_customer_cancel(order, block_code)
        via = self.customer_cancel_via(order)
        if via != expected_via:
            db.session.rollback()
            raise StateChangedError()

        if via == CUSTOMER_CANCEL_VIA_SKIP:
            skip = SubscriptionService().skip_order_for_user(
                order_id, user_id, reason_code=reason_code, reason_text=reason_text
            )
            next_day = skip["new_next_delivery_date"]
            message = (
                get_translation("api.orders.actions.skip.done", date=display_labels.date_long(next_day))
                if next_day is not None
                else get_translation("api.orders.actions.skip.done_no_next")
            )
            notice = SubscriptionService.skip_notice_data(
                skip["subscription"],
                skipped_date=skip["original_delivery_date"],
                next_date=next_day,
                reason=skip["reason"],
            )
            return CustomerRemoval(skip["order"], via, message, ("delivery_skipped", notice))
        if via == CUSTOMER_CANCEL_VIA_DECLINE:
            AgentOrderConfirmationService.respond(order_id, user_id, "decline", None, channel="customer_cancel")
            declined = db.session.get(Order, order_id)
            return CustomerRemoval(declined, via, get_translation("api.orders.actions.decline.done"), None)
        cancelled = self.cancel_order_as_customer(order_id, user_id)
        notice = {"order_number": cancelled.order_number, "cancellation_reason": "Customer request"}
        return CustomerRemoval(
            cancelled, via, get_translation("api.orders.cancelled"), (NotificationType.ORDER_UPDATE, notice)
        )

    def _refuse_customer_cancel(self, order: Order, code: str) -> None:
        """Refuse the customer's removal of `order` with `customer_cancel_block_code`'s `code`: roll back what the
        caller locked, then raise ValidationError (ORDER_NOT_CUSTOMER_CANCELLABLE, `details["reason_code"]`, and
        `details["payment_method"]`, which the refusal's words depend on)."""
        message = f"Order {order.order_number} cannot be cancelled by the customer: {code}"
        payment_method = getattr(order.payment_method, "value", order.payment_method)
        db.session.rollback()
        raise ValidationError(
            message,
            details={"reason_code": code, "payment_method": payment_method},
            error_code="ORDER_NOT_CUSTOMER_CANCELLABLE",
        )

    def cancel_order_as_customer(
        self,
        order_id: int,
        user_id: int,
        reason: Optional[str] = None,
        *,
        actor_user_id: Optional[int] = None,
    ) -> Order:
        """The customer's own cancel: refused unless `customer_cancel_block_code` says None (F5).

        `actor_user_id` names who acted when it was not the customer: a subscription paused or cancelled
        by an admin cancels its upcoming orders by this same rule (spec 2026-10-23 §4.6).

        The answer is decided on locked rows, taken in the codebase's documented order,
        Delivery first and then Order, the sequence `OrderScheduleService._apply_reschedule`
        uses. A driver's Picked up tap (`StaffService.update_delivery_status`) locks the
        Delivery and only then writes the order. With an Order-only lock, a pickup could commit
        between this check and the cancel cascade, and the cascade would then cancel an order
        already on its way. The other writers that can act on an accepted order lock before
        they decide: the admin Delivery page on entry and
        `DeliveryService.begin_delivery_in_transit` take the Delivery; "Mark preparing" and
        bulk "process", which only read the delivery, take the Order alone. Whichever commits
        first wins: a pickup that commits first is seen here and refused as WITH_DRIVER, and a
        writer that comes after the cancel re-reads `cancelled` and meets its own refusal.

        The rule cannot live inside `cancel_order`. The store declining an agent order also
        passes the customer's `user_id`, and staff, Payme and the abandoned-order task must
        keep cancelling orders the customer may not.

        Raises NotFoundError for a missing or foreign order. A refusal raises ValidationError
        (ORDER_NOT_CUSTOMER_CANCELLABLE, with `details["reason_code"]` one of the
        CUSTOMER_CANCEL_* codes). Nothing is written when it raises.
        """
        # Delivery, then Order with its credit's batch (`lock_for_dead_transition`). `lock_delivery_then_order`
        # re-reads a Delivery a release created after its first read, and expires `order.delivery`, so the
        # predicate reads the rows locked here.
        order = self.lock_for_dead_transition(order_id)
        if order.user_id != user_id:
            db.session.rollback()
            raise NotFoundError("Order not found")

        block_code = self.customer_cancel_block_code(order)
        if block_code is not None:
            self._refuse_customer_cancel(order, block_code)
        return self.cancel_order(order_id, user_id=user_id, reason=reason, actor_user_id=actor_user_id)

    def cancel_unpaid_order_past_deadline(self, order_id: int, *, now: datetime) -> bool:
        """Cancel one order `cancel_abandoned_orders` picked, if Pay still refuses it as DEADLINE_PASSED at `now`
        (`payment_projection.pay_refusal`, spec 2026-10-27 §4.4). Returns True when it cancelled the order (committed,
        with no status notice: the sweep sends its own), False when it left it (nothing written, its locks released).

        The answer is decided on the order's rows locked and re-read from the database, and the cancel runs in that
        same transaction. They are locked Delivery, then Payment, then Order. The Delivery comes first because the
        customer's own cancel and a driver's Picked up lock it first. Every other writer takes the Order before its
        Payment (THE lock order: Pay, the Click and Payme webhooks, the reconcile, the Delivered, the edit), so this
        sweep, which holds the Payment, takes the Order SKIP LOCKED and never waits for it: an Order another writer
        holds is skipped, the sweep's locks are released, and the next run asks again. So a pickup, a COMPLETE or a Pay
        that committed first is seen here, and the order, now with the driver or paid, is left. One that arrives later
        waits for this cancel and meets a cancelled order and a cancelled payment: Pay refuses it, and a Click COMPLETE
        is answered with an error and books nothing.
        """
        from business_app.services.order_schedule_service import OrderScheduleService

        delivery = OrderScheduleService._lock_delivery(order_id)
        Payment.query.filter_by(order_id=order_id).with_for_update().populate_existing().all()
        order = (
            Order.query.filter(Order.id == order_id).with_for_update(skip_locked=True).populate_existing().one_or_none()
        )
        if order is None:
            db.session.rollback()
            return False
        if delivery is None:
            # A release may have committed after the first read and before the Order lock. With the Order held,
            # nothing else can create the row, so this read is final.
            OrderScheduleService._lock_delivery(order_id)
        # `order.delivery` and `order.payment` may still hold what an earlier read saw. Expire them so the rule
        # reads the rows locked above.
        db.session.expire(order, ["delivery", "payment"])
        if pay_refusal(order, now=now) != PAY_REFUSAL_DEADLINE_PASSED:
            db.session.rollback()
            return False
        self.cancel_order(order_id, reason="Order cancelled - not paid by its payment deadline")
        return True

    def rescue_order_after_psp_failure(self, cancelled_order_id: int, user_id: int) -> Order:
        """Clone a tax-committee-cancelled order into a new PENDING cash order.

        Rescue path for the case where a customer attempted a card/click
        payment, the Tax Committee (Asl belgisi) was unavailable, and the
        order was cancelled by ``business_app/api/orders.create_order``.
        The rescued order is an ordinary cash order: a customer over the COD
        active-debt limit is refused here, as for any cash order (the 503
        that offered the rescue published that state).

        Strategy: rather than mutate the cancelled row back to PENDING (which
        would require bypassing the order state machine + manually resetting
        payment status, delivery status, marking codes, etc.), we treat the
        cancelled order as a "template" and create a brand new order from
        its items + address + delivery slot. The cancelled row stays as
        history. The new order goes through the canonical ``create_order``
        pipeline, so all downstream side-effects (inventory reservation,
        payment record creation, audit logging, etc.) fire normally, and so
        does the COD active-debt cap.

        Security: only orders cancelled with reason="tax_committee_unavailable"
        qualify. User- or admin-cancelled orders cannot use this path.

        Once per cancelled order: the website and the bot both offer the
        rescue, so a second tap, a second tab, a back/forward return to the
        checkout or the other surface would each place a cash order the driver
        then delivers and collects. The rescue marks the cancelled order's
        payment row (`CASH_RESCUE_MARK`; every Asl belgisi cancellation has
        one, written by the checkout before the pre-utilisation that failed),
        reads and writes the mark under that row's lock and the order's, and
        the new order's commit writes the mark with it. A second rescue is a
        `ConflictError` (409) with the translated
        `api.orders.cash_rescue.already_placed`, which the website shows under
        the rescue and the bot as its alert, as they show every refusal here.

        Returns the newly created order. Caller is responsible for creating
        the delivery row + dispatching auto-assign (mirroring the main
        create_order endpoint).
        """
        from business_app.services.cash_collection_service import CashCollectionService

        cancelled = self.get_order(cancelled_order_id, user_id=user_id)
        # The order, then its payment row (THE settlement lock order, `lock_gateway_orders`, as Click PREPARE and
        # COMPLETE take them; lock audit L6), then both re-read under the locks: a second rescue of the same order
        # waits on the order row until the first one's commit, and then reads its mark.
        CashCollectionService().lock_gateway_orders(cancelled.id)
        payment = Payment.query.filter_by(order_id=cancelled.id).with_for_update().populate_existing().first()
        cancelled = Order.query.filter_by(id=cancelled.id).with_for_update(key_share=True).populate_existing().one()

        current_status = cancelled.status
        if isinstance(current_status, str):
            try:
                current_status = OrderStatus(current_status)
            except ValueError:
                pass

        if current_status != OrderStatus.CANCELLED:
            raise ConflictError("Only cancelled orders can be retried with cash")

        # The cancellation reason is stored in OrderStatusHistory.notes (set by
        # cancel_order → update_order_status with notes=reason). We look at the
        # most recent CANCELLED transition for this order.
        last_cancel_history = (
            OrderStatusHistory.query.filter(
                OrderStatusHistory.order_id == cancelled.id,
                OrderStatusHistory.new_status == OrderStatus.CANCELLED,
            )
            .order_by(desc(OrderStatusHistory.changed_at), desc(OrderStatusHistory.id))
            .first()
        )
        cancel_notes = ((last_cancel_history.notes if last_cancel_history else "") or "").strip().lower()
        if "tax_committee_unavailable" not in cancel_notes or payment is None:
            raise ConflictError("This order is not eligible for cash retry")
        if CASH_RESCUE_MARK in (payment.provider_data or {}):
            raise ConflictError(get_translation("api.orders.cash_rescue.already_placed"))

        # The same order again on cash, so every paid line, accessories included (a pump is cash only anyway).
        lines = self.paid_lines(cancelled)
        if not lines:
            raise ValidationError("Cancelled order has no items to retry")
        if not cancelled.delivery_address:
            raise ValidationError("Cancelled order has no delivery address")
        # The delivery zone (owner 2026-12-14): refused BEFORE the mark below, so the one-time rescue is not used up
        # and the customer may rescue again once the address is fixed. `create_order`'s own check would come too late.
        ensure_address_in_delivery_zone(cancelled.delivery_address)

        address = cancelled.delivery_address
        order_data = {
            "items": [{"product_id": item.product_id, "quantity": item.quantity} for item in lines],
            "delivery_address": {
                "delivery_address_id": address.id,
                "street": address.street_address,
                "longitude": address.longitude,
                "latitude": address.latitude,
            },
            "delivery_date": cancelled.delivery_date,
            "delivery_window_start": cancelled.delivery_window_start,
            "delivery_window_end": cancelled.delivery_window_end,
            "delivery_notes": cancelled.delivery_notes,
            "payment_method": "cash",
            "order_source": cancelled.order_source or "telegram",
        }

        # Written under the locks; `create_order`'s commit writes it with the new order, and a refusal there (the
        # cash-debt limit, stock) rolls both back, so the customer may rescue again later.
        payment.provider_data = {**(payment.provider_data or {}), CASH_RESCUE_MARK: {"at": get_utc_now().isoformat()}}
        new_order = self.create_order(user_id, order_data, bypass_cod_check=False)

        audit_logger.log_event(
            event_type=AuditEventType.ORDER_CREATED,
            action="cod_rescue_after_psp_failure",
            severity=AuditSeverity.HIGH,
            resource_type="order",
            resource_id=str(new_order.id),
            description=(
                f"Order {new_order.order_number} created as cash rescue for "
                f"cancelled order {cancelled.order_number} after Asl belgisi "
                f"unavailability. COD active-debt limit was applied."
            ),
            additional_data={
                "rescued_order_id": new_order.id,
                "rescued_order_number": new_order.order_number,
                "source_cancelled_order_id": cancelled.id,
                "source_cancelled_order_number": cancelled.order_number,
                "user_id": user_id,
            },
        )

        return new_order

    def _restore_stock_for_order(self, order: Order, reason: str = None):
        """Restore stock quantities for a cancelled order that had stock deducted"""
        from business_app.services.inventory_service import InventoryOperationType

        inventory_service = self.inventory_service
        cancellation_reason = reason or "Order cancelled"

        for item in order.order_items:
            # A marking-code product's stock is the code pool, and an accessory's is the van-stock ledger's
            # projection; this order never took units out of either, so there is nothing to give back. Restoring
            # here would inflate the number on every cancellation.
            if item.product is not None and stock_owner(item.product) != "manual":
                continue
            try:
                result = inventory_service.adjust_inventory(
                    product_id=item.product_id,
                    quantity_change=item.quantity,  # Positive to restore stock
                    operation_type=InventoryOperationType.RETURN_RESTOCK,
                    reason=f"Stock restored for cancelled order {order.order_number}: {cancellation_reason}",
                    user_id=order.user_id,
                )

                if result["success"]:
                    logger.info(
                        f"Restored stock for product {item.product_id}: "
                        f"+{item.quantity} units (order {order.order_number})"
                    )
                else:
                    logger.error(f"Failed to restore stock for product {item.product_id}: " f"{result.get('reason')}")
            except Exception:
                logger.exception(
                    "Error restoring stock for product %s (order %s)",
                    item.product_id,
                    order.order_number,
                )

    def get_order_summary(
        self, user_id: int = None, start_date: datetime = None, end_date: datetime = None
    ) -> Dict[str, Any]:
        """Get order summary statistics"""
        query = Order.query

        if user_id:
            query = query.filter_by(user_id=user_id)

        if start_date:
            query = query.filter(Order.created_at >= start_date)

        if end_date:
            query = query.filter(Order.created_at <= end_date)

        orders = query.all()

        summary = {
            "total_orders": len(orders),
            "total_amount": sum(order.total_amount for order in orders),
            "status_breakdown": {},
            "average_order_value": 0,
            "most_ordered_products": self._get_most_ordered_products(orders),
        }

        # Status breakdown
        for status in OrderStatus:
            count = len([o for o in orders if o.status == status])
            summary["status_breakdown"][status.value] = count

        # Average order value
        if orders:
            summary["average_order_value"] = summary["total_amount"] / len(orders)

        return summary

    # Private methods
    def _resolve_payment_method(
        self,
        order_data: Dict[str, Any],
        *,
        user: User,
        order_items: List[Dict[str, Any]],
        contract,
        bypass_cod_check: bool,
    ) -> PaymentMethod:
        """Resolve the order's payment method, or raise.

        Never returns None. A NULL ``orders.payment_method`` breaks the
        personal-card transfer validator, the driver's cash prompt, the COD
        debt cap and business-account settlement — all of which switch on it.

        When the caller supplies no method, a workplace entity whose lines are
        all contract-covered defaults to business-account settlement. Everyone
        else must state a method explicitly.

        The checks run in this order. A stated method is first parsed (an unknown one is refused) and must pass
        `assert_customer_selectable`. Then the basket's rule decides whether it may carry that method (spec 2026-11-18
        §6.5 W1): a basket whose paid lines hold a cash-only product takes only the cash rail. The defaulted
        business-account method meets the same basket rule. Every create and quote of an order resolves its method
        here, so this is the one guard for all of them.
        """
        from business_app.services.basket_rules import assert_method_allowed_for_basket, paid_products
        from business_app.services.corporate_contract_service import CorporateContractService

        products = paid_products(order_items)
        raw = order_data.get("payment_method")

        if raw:
            try:
                payment_method = normalize_payment_method(raw)
            except UnknownPaymentMethodError as exc:
                raise ValidationError(f"Unknown payment method: {raw}") from exc
            try:
                assert_customer_selectable(payment_method)
            except UnsupportedPaymentMethodError as exc:
                raise ValidationError(str(exc)) from exc
        else:
            # Requirement: workplace-entity orders whose lines are ALL
            # contract-covered default to business-account settlement.
            try:
                CorporateContractService().validate_business_account_order(
                    user=user, order_items=order_items, contract=contract
                )
            except ValidationError as exc:
                raise ValidationError("payment_method is required") from exc
            assert_method_allowed_for_basket(PaymentMethod.BUSINESS_ACCOUNT, products)
            return PaymentMethod.BUSINESS_ACCOUNT

        assert_method_allowed_for_basket(payment_method, products)

        if payment_method == PaymentMethod.CASH and not bypass_cod_check:
            from business_app.services.cash_collection_service import CashCollectionService

            # The cap has TWO arms (spec 5.5): the orderer's linked cluster AND
            # the destination PLACE group. Pass the address so the place arm can
            # fire; an absent/ungrouped address degrades to the person arm, i.e.
            # byte-identical to the pre-Phase-2b behaviour.
            delivery_address = order_data.get("delivery_address") or {}
            CashCollectionService().validate_customer_can_use_cod(
                user.id,
                delivery_address_id=delivery_address.get("delivery_address_id"),
            )

        if payment_method == PaymentMethod.BUSINESS_ACCOUNT:
            CorporateContractService().validate_business_account_order(
                user=user, order_items=order_items, contract=contract
            )

        return payment_method

    def _validate_order_data(self, order_data: Dict[str, Any]):
        """Validate order data"""
        required_fields = ["items", "delivery_address"]

        for field in required_fields:
            if field not in order_data:
                raise ValidationError(f"Missing required field: {field}")

        # Validate items
        items = order_data["items"]
        if not items or len(items) == 0:
            raise ValidationError("Order must contain at least one item")

        if len(items) > self.max_order_items:
            raise ValidationError(f"Order cannot contain more than {self.max_order_items} items")

        # Validate delivery address
        address = order_data["delivery_address"]
        required_address_fields = ["street", "latitude", "longitude"]

        for field in required_address_fields:
            if field not in address:
                raise ValidationError(f"Missing required address field: {field}")

    @staticmethod
    def _requested_delivery_address(order_data: Dict[str, Any]) -> Optional[UserAddress]:
        """The saved address the payload names (`delivery_address.delivery_address_id`), or None when it names none.
        Loaded only for the delivery-zone check; ownership is the caller's (`get_user_and_address_for_order`)."""
        address_id = (order_data.get("delivery_address") or {}).get("delivery_address_id")
        if address_id is None:
            return None
        return db.session.get(UserAddress, address_id)

    def _requested_method_is_cash(self, order_data: Dict[str, Any]) -> bool:
        """Is the caller explicitly asking for cash?

        Read from the RAW payload because _resolve_payment_method runs after the
        first stock gate and needs order_items to default an omitted method. An
        omitted method resolves to business_account, which is never cash, so the
        raw read agrees with the resolved value and fails toward checking.
        Written as == CASH, never as `not in {...}`: payment_method is nullable,
        and the inverse form would exempt NULL from both the gate and the
        deduction.

        DIVERGENCE RISK -- this deliberately does NOT call
        shared.payment_methods.normalize_payment_method (it must run before
        _resolve_payment_method, and normalize raises on the omitted/NULL values
        this has to answer False for). It agrees with normalize today only
        because PAYMENT_METHOD_ALIASES (shared/payment_methods.py:54) holds a
        single entry, "card" -> CLICK, and no alias for cash. Adding ANY cash
        alias there -- e.g. "cod" -> CASH -- would make normalize() answer CASH
        while this answers False, and a cash order placed under that alias would
        silently be gated by, and deduct from, a marking-code pool it never
        draws from. If a cash alias is ever added, this must alias-map too.
        """
        raw = order_data.get("payment_method")
        if raw is None:
            return False
        value = raw.value if hasattr(raw, "value") else str(raw)
        return value.strip().lower() == PaymentMethod.CASH.value

    def _stock_gated_items(self, items_data: List[Dict[str, Any]], *, is_cash: bool) -> List[Dict[str, Any]]:
        """The subset of lines whose stock actually gates this order.

        A cash order draws no marking code, so a marking-code product's pool
        does not constrain it. Every other combination is gated as before.
        """
        if not is_cash:
            return items_data

        from business_app.services.product_fiscal_service import ProductFiscalService

        gated = []
        for item in items_data:
            product = Product.query.get(item["product_id"])
            if product is not None and ProductFiscalService.is_stock_derived(product):
                continue
            gated.append(item)
        return gated

    def stock_availability(
        self, items_data: List[Dict[str, Any]], *, is_cash: bool, exclude_order_id: Optional[int] = None
    ) -> List[Any]:
        """THE stock gate `create_order` applies to a basket: `check_multiple_products_availability` over the lines
        whose stock gates an order on this rail (`_stock_gated_items`). One `InventoryCheckResult` per gated product;
        a line nothing gates has none. The sales visit publishes each counted product's answer from here
        (`serialize_stock_check.is_in_stock`), so its marks and this refusal are one rule."""
        return self.inventory_service.check_multiple_products_availability(
            self._stock_gated_items(items_data, is_cash=is_cash), exclude_order_id=exclude_order_id
        )

    def _process_order_items(
        self,
        items_data: List[Dict[str, Any]],
        *,
        contract,
        order_id: Optional[int] = None,
        is_cash_order: bool = False,
        record_audit: bool = True,
    ) -> Tuple[List[Dict[str, Any]], Decimal]:
        """Process and validate order items with comprehensive inventory checks. `contract` is the CorporateContract
        covering the delivery address (`contract_for_delivery`), or None. `record_audit=False` (a quote) writes no
        audit row."""
        processed_items = []
        subtotal = Decimal("0.00")

        # Validate basic item structure
        for item in items_data:
            if "product_id" not in item or "quantity" not in item:
                raise ValidationError("Each item must have product_id and quantity")

            quantity = int(item["quantity"])
            if quantity <= 0:
                raise ValidationError("Quantity must be positive")

            max_quantity = current_app.config["MAX_QUANTITY_PER_ITEM"]
            if quantity > max_quantity:  # Reasonable limit to prevent abuse
                raise ValidationError(f"Maximum quantity per item is {max_quantity}")

        # Perform comprehensive inventory availability check
        availability_results = self.stock_availability(items_data, is_cash=is_cash_order, exclude_order_id=order_id)

        # Check for any unavailable items
        unavailable_items = []
        for result in availability_results:
            if not result.is_available:
                product = Product.query.get(result.product_id)
                product_name = product.name if product else f"Product {result.product_id}"
                unavailable_items.append(f"{product_name}: {result.reason}")

        if unavailable_items:
            raise ValidationError(
                inventory_check_failed_message(unavailable_items),
                error_code="ORDER_STOCK_UNAVAILABLE",
            )

        # Process items and calculate pricing
        from business_app.services.corporate_contract_service import CorporateContractService

        corporate_service = CorporateContractService()
        for item in items_data:
            product: Product = Product.query.get(item["product_id"])
            if not product:
                raise NotFoundError(f"Product {item['product_id']} not found", error_code="ORDER_PRODUCT_UNAVAILABLE")

            # Coded so a caller can tell a refusal from a failure: the subscription engine skips the delivery
            # for these and tells the customer why (spec 2026-10-23 §2.8, subscription_notices.REFUSAL_REASONS).
            if not product.is_active:
                raise ValidationError(
                    f"Product {product.name} is not available",
                    details={"product_id": product.id, "product_name": product.name},
                    error_code="ORDER_PRODUCT_UNAVAILABLE",
                )

            quantity = int(item["quantity"])

            # Per-product purchase minimum. Fire before contract pricing to avoid
            # unnecessary DB work on rejected orders.
            min_order_quantity = int(product.min_order_quantity or 1)
            if quantity < min_order_quantity:
                raise ValidationError(
                    f"{product.name}: minimum order quantity is {min_order_quantity} " f"(you ordered {quantity})",
                    details={
                        "product_id": product.id,
                        "product_name": product.name,
                        "min_order_quantity": min_order_quantity,
                        "quantity": quantity,
                    },
                    error_code="ORDER_ITEM_BELOW_MIN_QUANTITY",
                )

            fallback_price = Decimal(str(product.calculate_price(quantity=quantity)))
            resolution = corporate_service.resolve_contract_pricing_for_product(
                product.id, fallback_price, contract=contract
            )
            unit_price = Decimal(str(resolution["unit_price"]))
            total_price = line_money(unit_price, quantity).total_price

            processed_items.append(
                {
                    "product_id": product.id,
                    "product_name": product.name,
                    "contract_id": resolution["contract"].id if resolution["contract"] else None,
                    "contract_product_price_id": (
                        resolution["contract_price_row"].id if resolution["contract_price_row"] else None
                    ),
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "total_price": total_price,
                    "contract_price_row": resolution["contract_price_row"],
                    "catalogue_unit_price": fallback_price,
                    # A free reward line is added by the reward step, never here.
                    "is_reward_item": False,
                }
            )

            subtotal += total_price

        # Log inventory check for audit
        if record_audit:
            audit_logger.log_event(
                event_type=AuditEventType.ORDER_CREATED,
                action="order_inventory_validated",
                severity=AuditSeverity.MEDIUM,
                resource_type="order_inventory",
                description=f"Inventory validated for {len(processed_items)} items",
                additional_data={
                    "items_count": len(processed_items),
                    "total_quantity": sum(item["quantity"] for item in processed_items),
                },
            )

        return processed_items, subtotal

    @staticmethod
    def _price_items_for_method(order_items: List[Dict[str, Any]], payment_method) -> List[Dict[str, Any]]:
        """Price coverage-resolved lines for the order's method, without a second lookup.

        `_process_order_items` already attached each line's covering row and catalogue price;
        `contract_price_for_method` is the one rule that turns them into the charged price and names its
        `pricing_source`. Each line gets the `line_money` fields. No subtotal is returned: the courtesy may still
        lower a line, so the caller sums `total_price` after `apply_courtesy`.
        """
        from business_app.services.corporate_contract_service import contract_price_for_method

        priced: List[Dict[str, Any]] = []
        for item in order_items:
            unit_price, pricing_source = contract_price_for_method(
                item["contract_price_row"], payment_method, item["catalogue_unit_price"]
            )
            money = line_money(unit_price, item["quantity"])
            priced.append({**item, "unit_price": unit_price, "pricing_source": pricing_source, **money._asdict()})
        return priced

    def _is_valid_status_transition(self, current_status: OrderStatus, new_status: OrderStatus) -> bool:
        """Check if status transition is valid (delegates to shared.status_transitions)."""
        return is_valid_order_transition(current_status, new_status)

    @staticmethod
    def _read_claimed_order(order: Order) -> None:
        """Read the order as committed, now that this transaction holds its row (the claim's UPDATE).

        The claim is the first statement that waits for a concurrent writer of the row: an office edit locks it FOR
        UPDATE and rewrites its lines and totals. `synchronize_session=False` leaves this session's copy as it was
        loaded before the claim (the driver's door flow reads the order before it), so without this read a Delivered
        whose edit committed in between booked the old quantities and settled the cash against the old total. Every
        side-effect after the claim decides on the committed order: its row (the totals the COD payment is set to) and
        its lines (the bottles booked, the stock taken). The UPDATE autoflushed this session's own pending changes
        first, so the refresh loses none of them.

        Every column but `status`: the claim wrote the new status, and the caller sets it next. Left as loaded, that
        assignment is a change in the order's attribute history, which the ETA recompute detector reads
        (`eta_recompute_dispatch._touches_the_plan`); refreshed, the assignment changed nothing it could see, and a
        transition whose only plan input is the status (a dated order confirmed and held for its day) asked for no
        recompute.

        The lines are read in two parts, because a column-only refresh leaves the `order_items` collection as loaded:
        expiring it makes the next read load which lines the order holds now (an edit may have added a line or
        removed one), and `populate_existing` re-reads each line's quantity and price, also of a line object this
        session already holds.
        """
        columns = [column.key for column in sa_inspect(Order).column_attrs if column.key != "status"]
        db.session.refresh(order, attribute_names=columns)
        OrderService._reread_lines(order)

    @staticmethod
    def _reread_lines(order: Order) -> None:
        """Read the order's lines as committed: expire the collection, so the next read loads which lines the order
        holds now (an edit may have added or removed one), and `populate_existing`, so each line's quantity and price
        are re-read, also of a line object this session already holds."""
        db.session.expire(order, ["order_items"])
        OrderItem.query.filter_by(order_id=order.id).populate_existing().all()

    @staticmethod
    def lock_for_delivered(order_id: int) -> Order:
        """The one lock pass every Delivered takes first (spec 2026-11-18 §6.20, lock order steps 1-2): the order's
        Delivery row, then its Order row (`OrderScheduleService.lock_delivery_then_order`, both re-read), its lines
        re-read under that lock, then its product rows (`InventoryService.lock_rows_for_delivered`: its accessories, and
        a cash order's water). Returns the locked order.

        The Order row is taken FOR NO KEY UPDATE, the strength the claim's UPDATE takes: it queues behind an edit's,
        a cancel's or another Delivered's lock on the row, but a row another transaction inserts that names the order
        is not held up by its foreign-key check (FOR KEY SHARE).

        With its own Order row, in ONE ascending statement, the Order rows its cash settlement may write (the batch's,
        `CashCollectionService.settlement_order_ids`): the settlement marks an older debt of the customer's cluster
        paid, writing that order's row, so those rows are this path's entry rows too, taken before the product rows and
        before any Payment row (THE settlement lock order, `CashCollectionService.lock_order_rows`). Taken by every
        Delivered, which need not know yet whether cash will be collected. The batch is read unlocked first; a debt
        delivered between that read and the settlement's own read has its row taken at the settlement's payment lock.

        Before any Payment row, credit event, DeliveryPerson write, bottle scope or trip row, so no Delivered takes a
        product row after one of them, and an edit that holds the order (Order -> product -> payment -> trip) is waited
        for before the Delivered locks anything it needs. The driver's tap takes it right after its Delivery lock
        (`StaffService.update_delivery_status`); `update_order_status` takes it again at its top for every Delivered,
        which on the driver's path re-requests rows this transaction already holds.
        """
        from business_app.services.cash_collection_service import CashCollectionService
        from business_app.services.inventory_service import InventoryService
        from business_app.services.order_schedule_service import OrderScheduleService

        unlocked = db.session.get(Order, order_id)
        batch = (
            CashCollectionService().settlement_order_ids(unlocked, source=CashCollectionSource.DELIVERY_COMPLETION)
            if unlocked is not None
            else []
        )
        _delivery, order = OrderScheduleService.lock_delivery_then_order(order_id, key_share=True, also_order_ids=batch)
        OrderService._reread_lines(order)
        InventoryService.lock_rows_for_delivered(order)
        return order

    @staticmethod
    def lock_for_dead_transition(order_id: int) -> Order:
        """The one lock pass every order death takes first, the CANCELLED/RETURNED twin of `lock_for_delivered` (lock
        audit L1/L2; THE lock order, `cash_collection_service.py` "THE settlement lock order"): the order's Delivery
        row, then, in ONE ascending statement, its own Order row and the Order rows its dead-order credit may write
        (`CashCollectionService.dead_order_credit_order_ids`: the customer's BACKFILL batch, only when a Click/card
        payment holds money), both re-read (`OrderScheduleService.lock_delivery_then_order`). Returns the locked order.

        Before its claim, its Payment row, its credit's batch, its delivery cascade and any DeliveryPerson write: a
        cancel that held the Order and then waited for the Delivery deadlocked with the driver's Picked up (Delivery,
        then Order), and one that held the Order and then waited for a lower debt's Order row deadlocked with a Click
        COMPLETE and a Delivered of the same customer (that row first). `update_order_status` takes it at its top for
        CANCELLED and RETURNED, the customer's cancel paths and an agent order's Reject
        (`AgentOrderApprovalService._lock`) take it instead of their own locks, and the Deliveries page's Returned
        takes it right after its Delivery lock: on those, the call in `update_order_status` re-requests rows already
        held. Two callers hold the Delivery and the Order but NOT the batch when they reach it: the store's Decline
        (`AgentOrderConfirmationService.respond`) and the deadline sweep (`cancel_unpaid_order_past_deadline`). Each
        is safe only because its order's batch is empty: each cancels an unpaid order alone (the Decline is refused
        for a paid one by the customer-cancel rule; the sweep cancels only what Pay's rule refuses as
        DEADLINE_PASSED, which an order holding money never is).

        The Order row is taken FOR NO KEY UPDATE, the strength the claim's UPDATE takes. The batch is read unlocked
        first: a debt delivered, or a payment completed, between that read and the credit's own read has its row taken
        at the credit's settlement (the residual `lock_for_delivered` accepts too).
        """
        from business_app.services.cash_collection_service import CashCollectionService
        from business_app.services.order_schedule_service import OrderScheduleService

        unlocked = db.session.get(Order, order_id)
        batch = CashCollectionService().dead_order_credit_order_ids(unlocked) if unlocked is not None else []
        _delivery, order = OrderScheduleService.lock_delivery_then_order(order_id, key_share=True, also_order_ids=batch)
        return order

    def _claim_status_transition(self, order: Order, old_status, new_status: OrderStatus) -> bool:
        """Take the transition with a compare-and-set UPDATE, not a bare write.

        ``UPDATE orders SET status = <new> WHERE id = <id> AND status = <pre-image>``.

        The pre-image predicate is what makes ``_handle_status_change_actions``
        run once per transition instead of once per caller. Postgres takes the
        row lock on the first writer and re-evaluates the WHERE clause for the
        second one against the WINNER's committed row (EvalPlanQual under READ
        COMMITTED), so the loser matches 0 rows and never enters the branch.

        This is the same lock the ``db.session.flush()`` a few lines below
        already took; it is simply taken BEFORE the side-effects are decided
        rather than after, and it carries a predicate.

        Returns
        -------
        True
            This transaction owns the transition and must run its side-effects.
        False
            A concurrent transaction already applied *this same* transition.
            The caller returns the order untouched — idempotent no-op.

        Raises
        ------
        ConflictError
            The row moved to some OTHER status while we were deciding. Reporting
            success would tell the caller a transition happened that did not.
        """
        claimed = (
            db.session.query(Order)
            .filter(Order.id == order.id, Order.status == old_status)
            .update({Order.status: new_status}, synchronize_session=False)
        )
        if claimed:
            return True

        # Lost the race. Re-read the row the winner committed (the UPDATE above
        # already waited on its lock, so this SELECT sees the settled value).
        db.session.expire(order)
        observed = order.status
        if isinstance(observed, str):
            try:
                observed = OrderStatus(observed)
            except ValueError:
                pass

        if observed == new_status:
            logger.info(
                "Order %s was already moved to %s by a concurrent transition; "
                "skipping duplicate status-change actions",
                order.id,
                new_status.value if hasattr(new_status, "value") else new_status,
            )
            return False

        observed_val = observed.value if hasattr(observed, "value") else str(observed)
        new_val = new_status.value if hasattr(new_status, "value") else str(new_status)
        raise ConflictError(
            f"Order status changed concurrently to {observed_val}; " f"the transition to {new_val} was not applied",
            error_code="ORDER_STATUS_CONFLICT",
        )

    def _update_status_fields(self, order: Order, new_status: OrderStatus):
        """Update status-specific fields"""
        now = datetime.now(timezone.utc)

        if new_status == OrderStatus.CONFIRMED:
            order.confirmed_at = now
        elif new_status == OrderStatus.PREPARING:
            order.preparing_at = now
        elif new_status == OrderStatus.OUT_FOR_DELIVERY:
            order.out_for_delivery_at = now
        elif new_status == OrderStatus.DELIVERED:
            order.delivered_at = now
            # The address pin as the driver found it, stored raw, so the customer's 150 m move cap can read where the
            # last delivery really was. No lock: this runs after `lock_for_delivered` and the status claim.
            address = order.delivery_address
            order.delivered_pin_latitude = address.latitude if address else None
            order.delivered_pin_longitude = address.longitude if address else None
        elif new_status == OrderStatus.CANCELLED:
            order.cancelled_at = now

    @staticmethod
    def record_status_history(
        order_id: int,
        old_status: OrderStatus,
        new_status: OrderStatus,
        updated_by: int = None,
        notes: str = None,
        *,
        history_reason: Optional[str] = None,
    ):
        """Create order status history record.

        Public because a writer that sets `order.status` directly records its
        row here too (`AdminDeliveryService._apply_status_update`'s return, the
        pickup sync of `StaffService.update_delivery_status`).
        `notes` is shown to the customer; `history_reason` is staff-only (F6)."""
        history = OrderStatusHistory(
            order_id=order_id,
            old_status=old_status,
            new_status=new_status,
            changed_by=updated_by,
            notes=notes,
            reason=history_reason,
            changed_at=datetime.now(timezone.utc),
        )

        db.session.add(history)

    def _handle_status_change_actions(
        self,
        order: Order,
        new_status: OrderStatus,
        bottles_returned: int = None,
        updated_by: int = None,
        commit: bool = True,
        *,
        asked_driver_id: Optional[int] = None,
        actor_role: Optional[str] = None,
        override_missing_units: bool = False,
        cash_collector_user_id: Optional[int] = None,
    ):
        """Handle actions when order status changes.

        When ``commit`` is False the caller owns the transaction boundary and
        no commit is issued from inside this method or the inner services it
        invokes (delivery completion, cash-collection helpers).

        ``asked_driver_id``: see ``update_order_status``. Read only by the
        shared-place hook in the delivered branch. ``actor_role``: see
        ``update_order_status``. Read only by the accessory booking there, as are ``override_missing_units`` and
        ``cash_collector_user_id``.
        """
        from shared.enums import PaymentMethod

        if new_status == OrderStatus.CONFIRMED:
            # For non-cash orders, confirm inventory reservations - reduce actual stock
            # Cash on delivery orders will have stock deducted on DELIVERED status
            is_cash_order = order.payment_method == PaymentMethod.CASH if order.payment_method else False

            if not is_cash_order:
                self._confirm_inventory_for_order(order)
            else:
                logger.info(f"Skipping inventory confirmation for cash order {order.id} - will deduct on delivery")

            # Create delivery record, unless the order is scheduled for a future
            # day — then the release sweep creates it on the morning.
            from business_app.services.order_schedule_service import OrderScheduleService

            OrderScheduleService.ensure_delivery_if_due(order)

            # NOTE: purchase AquaCoins are NOT awarded at CONFIRMED. They are
            # earned only once the order is delivered AND fully paid (see the
            # DELIVERED branch and the payment-edge hooks), so a confirmed-but-
            # unpaid order — including admin/manual confirmations with no
            # completed payment — never accrues points prematurely.

        elif new_status == OrderStatus.DELIVERED:
            # --- Product rows (spec 2026-11-18 §6.20) ---
            # Already held: `update_order_status` took the Delivery, Order and product rows at its top
            # (`lock_for_delivered`), before the claim, so this branch tallies the trip and takes a cash order's stock
            # under them, and every Delivered goes Delivery -> Order -> product -> trip. The lines and totals below are
            # the committed ones (`_read_claimed_order`, right after the claim).

            # --- The trip check, before the tally (call 20) ---
            # The Orders page marks Delivered without the driver's own tap, so the progress guard has not run for
            # this stop: run it here, so an order never bound (or bound to a trip since closed) late-binds onto the
            # driver's open trip and is counted there, and a driver with no open trip is refused in strict mode.
            # The staff path set the delivery to DELIVERED after its own guard, so it is not checked twice. Admin
            # moves never count capacity.
            if order.delivery and order.delivery.status != DeliveryStatus.DELIVERED:
                from business_app.services.bottle_tracking_service import BottleTrackingService

                BottleTrackingService().assert_driver_can_progress_delivery(
                    order.delivery, to_status=DeliveryStatus.DELIVERED, enforce_capacity=False
                )

            # --- Returnable bottle tracking ---
            # FIRST, and deliberately so: everything below this line COMMITS
            # (delivery completion, the COD prepayment settlement, the loyalty
            # award). A bottle failure must be able to abort the transition
            # while there is still something to abort. See
            # `_record_delivery_bottles` for the full reasoning.
            self._record_delivery_bottles(order, bottles_returned, updated_by)

            # --- Accessories leave the van (spec 2026-11-18 §6.14) ---
            # Right after the trip tally, still before anything below commits, so a van that does not hold the
            # units (or a driver on no van, or no driver) refuses the whole transition with STOCK_NOT_ON_BOARD. The
            # product rows are already held (`lock_for_delivered`); the van is read under them.
            from business_app.services.van_stock.booking import VanStockBooking

            VanStockBooking.book_delivered(
                order,
                updated_by=updated_by,
                actor_role=actor_role,
                override=override_missing_units,
                collector_user_id=cash_collector_user_id,
            )

            # --- Shared-place detection (spec 2026-11-10 §4.1) ---
            # A first-order customer who handed back empties opens a case. HERE
            # and nowhere else: this is the one place both callers that can carry
            # returns pass through (the driver's door flow and the admin Orders
            # dialog), it reads the ledger rows booked just above, and nothing
            # has committed yet. Never inside `_record_delivery_bottles`, whose
            # swallow-all `try` would leave an aborted Postgres transaction.
            # It runs in its own SAVEPOINT and never raises, so a case failure
            # cannot fail, roll back or alter the delivery. It must stay ahead of
            # anything that parks work on the loyalty-award, route-card or
            # reorder-reminder dispatchers: those drain or discard on a
            # savepoint's release / rollback. The savepoint also clears the
            # bottle scope-lock registry, so no explicit-scope bottle write may
            # follow this hook.
            from business_app.services.shared_place.detection import SharedPlaceDetection

            SharedPlaceDetection.open_for_delivery(order, asked_driver_id=asked_driver_id)

            # Mark delivery as completed (sync_order_status=False to prevent circular callback)
            if order.delivery:
                from .delivery_service import DeliveryService

                delivery_service = DeliveryService()
                delivery_status = (
                    order.delivery.status.value if hasattr(order.delivery.status, "value") else order.delivery.status
                )
                if delivery_status != DeliveryStatus.DELIVERED.value:
                    delivery_service.complete_delivery(order.delivery.id, sync_order_status=False, commit=commit)

            # For cash orders, confirm inventory and settle any prepaid COD balance on delivery
            is_cash_order = order.payment_method == PaymentMethod.CASH if order.payment_method else False
            if is_cash_order:
                self._confirm_inventory_for_order(order)
                # Auto-apply any customer COD prepayment balance to this delivered COD order.
                from business_app.services.cash_collection_service import CashCollectionService

                cash_collection_service = CashCollectionService()
                payment = order.payment or cash_collection_service.ensure_cod_payment_for_order(order)
                cash_collection_service.consume_reserved_prepayment_for_payment(
                    payment,
                    collected_at=order.delivered_at,
                    collected_by=updated_by,
                )
                cash_collection_service.apply_customer_prepaid_credit_to_payment(payment)

            # Award purchase AquaCoins now that the order is delivered. The guard
            # self-checks (delivered AND fully paid) and is idempotent, so:
            #   - prepaid orders (is_paid set at payment time) earn here;
            #   - COD orders settled by prepaid credit at delivery (above) earn here;
            #   - COD orders whose cash is collected later earn when the
            #     cash-collection projection flips is_paid (see CashCollectionService).
            self.maybe_award_purchase_points(order, commit=commit)

            # --- LOYALTY OVERHAUL TRIGGERS ---
            # Triggers that must happen only on successful delivery
            try:
                from .loyalty_service import LoyaltyService

                loyalty_service = LoyaltyService()

                # Check/Update Streak
                loyalty_service.update_streak(order.user_id, commit=commit)

                # NOTE: Surprise rewards are no longer evaluated here. They run in a
                # nightly batch (LoyaltyService.process_daily_surprise_rewards via
                # the process-daily-surprise-rewards beat task) over the day's
                # delivered AND fully-paid orders — so a COD order paid later the
                # same day still qualifies, while one paid the next day does not.

            except Exception:
                logger.exception("Failed to process loyalty triggers for delivered order %s", order.id)

            # Corporate prepayment ledger update on successful delivery.
            # - Workplace (UNITS-mode) contracts: consume the units reserved at
            #   order creation, recording per-product CONSUME ledger entries.
            # - Grocery store (AMOUNT-mode) contracts: post a CHARGE ledger
            #   entry for the order total against the contract's money debt.
            from business_app.services.corporate_contract_service import CorporateContractService

            corporate_service = CorporateContractService()
            amount_contract = None
            if order.user and order.user.is_grocery_store:
                # The order's own contract (spec 2026-12-07 §3), never the account's.
                amount_contract = corporate_service.amount_contract_for_order(order)

            if amount_contract:
                corporate_service.charge_on_delivery(
                    order=order,
                    delivery_id=order.delivery.id if order.delivery else None,
                    actor_user_id=updated_by,
                )
            else:
                corporate_service.consume_for_order(
                    order_id=order.id,
                    delivery_id=order.delivery.id if order.delivery else None,
                )

            if commit:
                db.session.commit()
        elif new_status in {OrderStatus.CANCELLED, OrderStatus.RETURNED}:
            # Cascade an order cancellation onto its delivery so a cancelled
            # order never leaves a live/scheduled delivery behind. Centralised
            # here (not only in cancel_order) so EVERY path that moves an order
            # to CANCELLED — including the admin status dropdown's direct
            # update_order_status call — cancels the delivery. One-directional:
            # this never changes the order status.
            #
            # NOT part of `settle_dead_order_side_effects`: that helper is also
            # called BY the admin delivery surface, which is itself the thing
            # setting the delivery status. Cascading back onto the delivery from
            # there would fight the caller.
            #
            # BEFORE the money settles, as the Deliveries page's Returned does: the cascade locks the driver's
            # DeliveryPerson row (and writes his counters), and the settlement writes the customer's credit events (a
            # freed reservation), which a Delivered by the same driver takes in that order (his row, then her credit).
            # The other way round the two deadlocked (40P01). THE lock order: the block above
            # `CashCollectionService.lock_order_rows`.
            delivery_cancelled = False
            hold_closed = False
            if new_status == OrderStatus.CANCELLED:
                delivery_cancelled = self._cancel_delivery_for_cancelled_order(order)
            settled = self.settle_dead_order_side_effects(order, new_status, updated_by=updated_by)
            if new_status == OrderStatus.CANCELLED:
                # C14 (S-28): any cancellation ends a pending same-day hold and records the
                # canceller. Here and not in `cancel_order` for the delivery cascade's reason: the
                # admin dropdown calls `update_order_status(CANCELLED)` directly. A no-op for OA3,
                # whose row is already `rejected`.
                from business_app.services.sales.agent_order_approval_service import AgentOrderApprovalService

                hold_closed = AgentOrderApprovalService.close_on_cancel(order, actor_id=updated_by)

                # The old-price courtesy the order used goes back to the person (spec §6). Here for the
                # reason above: every cancellation reaches this block, and no writer sets CANCELLED
                # directly. A failed delivery never gets here (the order waits for a new date), and the
                # release is a no-op for an order that used nothing. It flushes; `update_order_status`
                # commits (or the caller, when `commit=False`).
                from business_app.services.price_change.courtesy import release_for_order

                release_for_order(order.id)

            if commit and (settled or delivery_cancelled or hold_closed):
                db.session.commit()

    def settle_dead_order_side_effects(
        self,
        order: Order,
        new_status: OrderStatus,
        *,
        updated_by: Optional[int] = None,
    ) -> bool:
        """Settle the MONEY, the MARKING CODES and the FISCAL STATE of an order
        that has just become dead (CANCELLED / RETURNED).

        🔴 ONE EXPRESSION, TWO CALLERS, and that is the whole point of it being a
        method rather than an inline block. `update_order_status` reaches it for
        every ordinary transition; `AdminDeliveryService._apply_status_update`
        reaches it for the admin Deliveries screen, which writes
        `order.status = RETURNED` DIRECTLY because the order transition table
        (shared/status_transitions.py) only permits RETURNED from
        OUT_FOR_DELIVERY — while a delivery may be returned from SCHEDULED,
        PENDING, ASSIGNED, PICKED_UP, IN_TRANSIT or ARRIVED, i.e. from orders
        still CONFIRMED or PREPARING. Routing that surface through
        `update_order_status` would therefore refuse most of its own workflow.

        Before this was extracted, that surface duplicated ONLY the CASH block,
        so a customer who had paid by Click and had their delivery marked
        RETURNED lost the lot: payment left COMPLETED, no credit event, marking
        codes stranded RESERVED forever — and, since B4a deleted the admin refund
        route, no in-app way back.

        Idempotent by construction, because the admin path does not get
        `_claim_status_transition`'s once-only guarantee:
        `credit_customer_for_dead_order_prepayment` short-circuits on its
        idempotency key, `release_reserved_marking_codes` skips anything not
        RESERVED, and both prepayment releases are no-ops when there is nothing
        left to release.

        Never commits — the caller owns the transaction boundary. Returns True
        when anything changed, so the caller knows whether a commit is owed.
        """
        released_reserved_prepayment = False
        refunded_pre_delivery_settlement = False
        if order.payment_method == PaymentMethod.CASH:
            from business_app.services.cash_collection_service import CashCollectionService

            cash_collection_service = CashCollectionService()
            # Refund any prepaid credit that was APPLIED at order creation
            # (full prepaid coverage) FIRST, so the payment rolls back to
            # unpaid and the terminal-state sync below then cancels it.
            # No-op for delivered orders and for reservation-only orders.
            refunded = cash_collection_service.release_pre_delivery_prepaid_settlement_for_order(
                order_id=order.id,
                actor_user_id=updated_by if updated_by is not None else getattr(order, "updated_by", None),
                reason=f"Order moved to {new_status.value}",
            )
            refunded_pre_delivery_settlement = bool(refunded)
            # Release any still-reserved (un-consumed) prepayment.
            cash_collection_service.release_reserved_prepayment_for_order(
                order_id=order.id,
                actor_user_id=updated_by if updated_by is not None else getattr(order, "updated_by", None),
                reason=f"Order moved to {new_status.value}",
            )
            released_reserved_prepayment = True

        payment_synced = self._sync_payment_status_for_terminal_order_state(order, new_status)

        # A card/Click payment on a dead order is NEVER reversed at the
        # gateway — the fiscal receipt cannot be un-submitted, and a
        # cancelled payment row holding real money is the payment-vs-
        # fiscalization divergence the owner's rule exists to prevent
        # (ruling 2026-08-24). The money becomes customer prepaid credit
        # instead. `payment.status`, `order.is_paid` and any filed receipt
        # are deliberately left untouched: a cancelled, PAID order is the
        # honest description of what happened.
        #
        # A SIBLING of the `payment_method == CASH` block above, never inside
        # it. That CASH gate is precisely why a cancelled card order's money
        # vanished before B4.
        prepayment_credited = False
        if order.payment is not None:
            from business_app.services.cash_collection_service import CashCollectionService

            try:
                event = CashCollectionService().credit_customer_for_dead_order_prepayment(
                    order.payment,
                    reason=f"Order moved to {new_status.value}",
                    actor_user_id=updated_by,
                    commit=False,
                )
                prepayment_credited = event is not None
            except Exception:
                # `raise`, not swallow. The loyalty and marking-code cascades
                # are best-effort because losing them costs a reconcilable
                # record. Losing this costs the customer their money, so a
                # cancel that cannot settle the money must not commit.
                logger.exception("Failed to credit card prepayment for dead order %s", order.id)
                raise

        # Return any still-reserved (un-consumed) marking codes to the pool.
        # Centralised here so EVERY path that moves an order to
        # CANCELLED/RETURNED frees the codes, not just cancel_order(). Without
        # this, the admin status-dropdown's direct update_order_status call
        # leaked reserved marking codes into RESERVED forever (codes 2283–2288
        # on prod). Already-USED codes are left untouched by
        # release_reserved_marking_codes, so a fiscalised then RETURNED order
        # keeps its receipts.
        marking_codes_released = False
        if order.payment:
            try:
                from business_app.services.payment_fiscalization_service import PaymentFiscalizationService

                released = PaymentFiscalizationService().release_reserved_marking_codes(
                    order.payment,
                    reason=f"order_{new_status.value}",
                    actor_user_id=updated_by,
                )
                marking_codes_released = bool(released)
            except Exception:
                logger.exception("Failed to release reserved marking codes for order %s", order.id)

        # THE BRAKE. Until B4, `process_refund` writing `status = CANCELLED`
        # was the only thing stopping `reconcile_completed_payment_side_effects`
        # (payment_tasks.py) from re-queueing this payment for up to SEVEN
        # DAYS — at which point `process_click_fiscalization` reserves FRESH
        # marking codes, utilises them with the Tax Committee, and files a
        # tax receipt for a cancelled order. The owner's rule requires the
        # payment to stay COMPLETED, so the brake has to become explicit.
        #
        # RAIL-GATED. `queue_click_fiscalization` calls
        # `ensure_fiscalization_record`, which CREATES a Click fiscalization row
        # — so firing this for every rail gave payme and cash orders a
        # `PaymentFiscalization` they never had, and made "payme is unchanged"
        # false. Only the rails the sweep actually scans need braking.
        #
        # `queue_click_fiscalization` never downgrades a COMPLETED record, so a
        # filed receipt survives this untouched.
        fiscalization_settled = False
        if order.payment is not None and order.payment.payment_method in FISCALIZED_RAILS:
            try:
                from business_app.services.payment_fiscalization_service import PaymentFiscalizationService

                PaymentFiscalizationService().queue_click_fiscalization(order.payment.id, actor_user_id=updated_by)
                fiscalization_settled = True
            except Exception:
                logger.exception("Failed to settle fiscalization state for dead order %s", order.id)

        return bool(
            payment_synced
            or released_reserved_prepayment
            or refunded_pre_delivery_settlement
            or prepayment_credited
            or marking_codes_released
            or fiscalization_settled
        )

    def _cancel_delivery_for_cancelled_order(self, order: Order) -> bool:
        """Cascade an order cancellation onto its delivery.

        Cancels any non-terminal delivery (scheduled → arrived) so a cancelled
        order never leaves a live/scheduled delivery behind, and releases the
        assigned driver's active-workload counter. One-directional: it sets the
        delivery to CANCELLED but never touches the order status (the order is
        already being cancelled by the caller).

        Returns True if a delivery was cancelled (so the caller commits).

        Decides on the delivery as the database has it. Every cancel path
        already holds the Delivery here: `update_order_status` took it at its
        entry, before the Order (`lock_for_dead_transition`, lock audit L1), so
        the re-read below sees a driver's accept or tap that committed before
        this cancel's entry, and none can commit after it. The row is re-read
        fresh, and a final row (delivered, cancelled, failed, returned) is left
        as it is. A row this cancel will write is locked again
        (`OrderScheduleService._lock_delivery`, a re-request of the row this
        transaction holds, or a lock on a row a release created after the
        entry's read) and decided on again, and its driver is read from that
        locked row.
        """
        from business_app.models.delivery import Delivery
        from business_app.services.order_schedule_service import OrderScheduleService

        terminal = {
            DeliveryStatus.DELIVERED,
            DeliveryStatus.CANCELLED,
            DeliveryStatus.FAILED,
            DeliveryStatus.RETURNED,
        }

        def _will_write(row) -> bool:
            if row is None:
                return False
            status = row.status
            if isinstance(status, str):
                try:
                    status = DeliveryStatus(status)
                except ValueError:
                    status = None
            return status not in terminal

        fresh = Delivery.query.filter_by(order_id=order.id).populate_existing().one_or_none()
        if not _will_write(fresh):
            return False
        delivery = OrderScheduleService._lock_delivery(order.id)
        if not _will_write(delivery):
            return False

        now = datetime.now(timezone.utc)
        old_status = delivery.status
        driver_id = delivery.delivery_person_id
        delivery.status = DeliveryStatus.CANCELLED
        delivery.updated_at = now

        db.session.add(
            DeliveryStatusHistory(
                delivery_id=delivery.id,
                old_status=old_status,
                new_status=DeliveryStatus.CANCELLED,
                changed_by=getattr(order, "updated_by", None),
                changed_at=now,
                notes="Delivery cancelled because the order was cancelled",
            )
        )

        if driver_id:
            from business_app.services.route_optimization_service import RouteOptimizationService
            from business_app.services.staff_service import StaffService
            from business_app.utils import route_card_refresh_dispatch

            # Takes his DeliveryPerson row (`StaffService.lock_driver_counter_rows`) before his route row and the
            # customer's credit below.
            StaffService.sync_active_delivery_counters([driver_id])
            # A cancelled stop is out of the driver's active set, so it must
            # also leave their planned sequence — otherwise it keeps a numbered
            # slot on the dispatch panel and a vertex on the drawn polyline
            # until some unrelated re-solve happens to rebuild the list. Same
            # membership rule the assignment SSOTs apply, at the other exit.
            #
            # No re-plan (`replan=None`): the card refresh below re-measures the
            # stops that are left in their order (`refresh_driver_route_card_task`).
            RouteOptimizationService.drop_from_route(driver_id, delivery.id, replan=None)
            # Owner, 2026-10-22: the driver's pinned route card is refreshed
            # silently, published once the commit that persists this cancel
            # lands. Whatever drop_from_route answered: with no route row today
            # it returns False, while the card still lists the stop.
            route_card_refresh_dispatch.queue_route_card_refresh(driver_id, delivery.id)

        logger.info(f"Delivery {delivery.id} cancelled in cascade from order {order.id} cancellation")
        return True

    def _sync_payment_status_for_terminal_order_state(self, order: Order, new_status: OrderStatus) -> bool:
        """Cancel non-settled payments when the order reaches a terminal non-delivered state.

        Decides on the payment row locked and re-read from the database, never on the copy the session holds. A
        caller that holds only the Order (the admin Cancel, a status move) may have read the payment before a gateway
        COMPLETE committed, and writing CANCELLED and amount 0 from that copy would wipe the paid row and leave its
        money nowhere: the prepayment credit after this reads the same row. The session's own writes are flushed
        first, so the re-read keeps them."""
        payment = getattr(order, "payment", None)
        if not payment:
            return False
        db.session.flush()
        payment = Payment.query.filter_by(id=payment.id).with_for_update().populate_existing().one()

        current_status = payment.status
        if isinstance(current_status, str):
            try:
                current_status = PaymentStatus(current_status)
            except ValueError:
                return False

        non_settled_statuses = {
            PaymentStatus.PENDING,
            PaymentStatus.PROCESSING,
        }
        if current_status not in non_settled_statuses:
            return False

        payment.status = PaymentStatus.CANCELLED
        payment.paid_at = None
        payment.failure_reason = (
            payment.failure_reason or f"Payment cancelled because order moved to {new_status.value}"
        )
        # Cancelled/returned-before-delivery owes nothing: reduce amount to what
        # was collected so outstanding stays 0 through any later re-projection.
        collected = payment.amount_collected or Decimal("0.00")
        payment.amount = collected
        payment.outstanding_amount = Decimal("0.00")
        order.is_paid = False
        order.paid_at = None
        return True

    def _record_delivery_bottles(self, order: Order, bottles_returned, updated_by) -> None:
        """Book the delivered/returned bottles and tally the driver session.

        RUNS FIRST IN THE DELIVERED BRANCH, and that ordering is the whole
        point. `update_order_status` flushes `status=DELIVERED` and then calls
        `_handle_status_change_actions` "before commit so a failure rolls back
        the status change atomically". That contract was false while this block
        ran LAST: `consume_reserved_prepayment_for_payment` /
        `apply_customer_prepaid_credit_to_payment` (@transactional),
        `maybe_award_purchase_points(commit=True)` and
        `LoyaltyService.update_streak(commit=True)` each COMMIT, so by the time
        a bottle `ValidationError` was re-raised the DELIVERED status and the
        whole settlement were already durable. The caller saw an exception and
        believed nothing had happened, while a fully-settled delivery sat on the
        books with no bottle record — and the `delivery:{order_id}` idempotency
        key plus `ORDER_STATUS_TRANSITIONS[DELIVERED] == []` meant no retry could
        ever book those bottles.

        Hoisting the block above the first committing call restores the stated
        contract without touching payment or loyalty semantics: a bottle failure
        now aborts before any money has been settled, and the transition rolls
        back whole.
        """
        # --- Returnable bottle tracking ---
        logger.info(
            f"[BOTTLE] Starting bottle tracking for order={order.id} user={order.user_id} address={order.delivery_address_id} updated_by={updated_by} bottles_returned={bottles_returned}"  # noqa: E501
        )
        try:
            from business_app.services.bottle_tracking_service import BottleTrackingService

            bottle_service = BottleTrackingService()
            # What the order puts on the trip, read once from the lines as committed (re-read after the claim).
            trip_units = bottle_service.trip_units_for_order(order)
            bottles_in_order = trip_units.bottles
            logger.info(
                f"[BOTTLE] order={order.id} calculated bottles_in_order={bottles_in_order} units={trip_units.units}"
            )

            if not trip_units.any:
                logger.info(f"[BOTTLE] order={order.id} skipping — nothing for the trip in order items")
            elif not order.delivery_address_id:
                logger.info(f"[BOTTLE] order={order.id} skipping — delivery_address_id is None")
            else:
                # The customer's bottle ledger is returnable-only: an order of one-way units (no bottle comes back)
                # books nothing there and moves no empties.
                bottles_returned_qty = Decimal("0")
                if bottles_in_order > 0:
                    logger.info(
                        f"[BOTTLE] order={order.id} recording delivery: user={order.user_id} address={order.delivery_address_id} qty={bottles_in_order} actor={updated_by}",  # noqa: E501
                    )
                    bottle_service.record_bottles_delivered(
                        order_id=order.id,
                        user_id=order.user_id,
                        address_id=order.delivery_address_id,
                        quantity=bottles_in_order,
                        actor_user_id=updated_by,
                    )
                    logger.info(f"[BOTTLE] order={order.id} record_bottles_delivered OK")

                    bottles_returned_qty = Decimal(str(bottles_returned)) if bottles_returned else Decimal("0")
                    logger.info(f"[BOTTLE] order={order.id} bottles_returned_qty={bottles_returned_qty}")
                    if bottles_returned_qty > 0:
                        logger.info(
                            f"[BOTTLE] order={order.id} recording return: qty={bottles_returned_qty} delivery={order.delivery.id if order.delivery else None}",  # noqa: E501
                        )
                        bottle_service.record_bottles_returned(
                            user_id=order.user_id,
                            address_id=order.delivery_address_id,
                            quantity=bottles_returned_qty,
                            order_id=order.id,
                            delivery_id=order.delivery.id if order.delivery else None,
                            actor_user_id=updated_by,
                        )
                        logger.info(f"[BOTTLE] order={order.id} record_bottles_returned OK", order.id)
                else:
                    logger.info(f"[BOTTLE] order={order.id} no returnable bottles — customer ledger untouched")

                # Credit the trip the order is bound to, and only while it is open (spec 2026-11-18 §6.5, call 19).
                # The progress guard (assert_driver_can_progress_delivery) migrates the binding onto the driver's
                # current open session at pickup, so by delivery time binding.session_id is the session that
                # physically carried the order — even when it was accepted under an earlier, now-closed session
                # (carry-over). A closed trip's figures are sealed by the driver's typed return: its lock is taken
                # first and the binding read again, so a close that committed while this waited (it releases the
                # undelivered bindings) leaves nothing to credit, and a binding still on a closed trip (an order
                # moved RETURNED -> PENDING keeps its historical one) is treated as no binding.
                from business_app.models.bottle import DriverBottleSessionOrder

                binding = DriverBottleSessionOrder.query.filter_by(order_id=order.id).first()
                if binding is None:
                    self._handle_missing_bottle_session_on_delivery(
                        order,
                        "no DriverBottleSessionOrder binding exists " "(should have been created at accept time)",
                    )
                else:
                    session_id = binding.session_id
                    bottle_session = bottle_service._lock_session(session_id)
                    binding = (
                        DriverBottleSessionOrder.query.filter_by(order_id=order.id, session_id=session_id)
                        .populate_existing()
                        .first()
                    )
                    if bottle_session is None:
                        self._handle_missing_bottle_session_on_delivery(
                            order, f"the binding references missing session {session_id}"
                        )
                    elif binding is None:
                        self._handle_missing_bottle_session_on_delivery(
                            order, f"the binding to session {session_id} was released or moved while this waited"
                        )
                    elif bottle_session.status != DriverBottleSessionStatus.OPEN:
                        self._handle_missing_bottle_session_on_delivery(
                            order, f"bound session {session_id} is {bottle_session.status.value}"
                        )
                    else:
                        # Added in SQL: a co-driver's Delivered on the same truck may be adding its own right now.
                        bottle_service.add_to_session_tallies(
                            bottle_session,
                            delivered=int(bottles_in_order),
                            collected=int(bottles_returned_qty),
                            units=trip_units.units,
                        )
                        logger.info(
                            "[BOTTLE] order=%s tallied to bound session=%s delivered+%s=%s collected+%s=%s units+%s",
                            order.id,
                            bottle_session.id,
                            int(bottles_in_order),
                            bottle_session.bottles_delivered,
                            int(bottles_returned_qty),
                            bottle_session.bottles_collected_from_customers,
                            trip_units.units,
                        )

        except ValidationError:
            # Bottle-session invariant violations must abort the
            # delivery transition rather than be swallowed (that's
            # the bug we're fixing). Let the outer transaction
            # roll back.
            raise
        except ConflictError as conflict_exc:
            # The place-scope lock ladder timed out (BOTTLE_SCOPE_LOCK_TIMEOUT):
            # an admin is regrouping this address right now.
            #
            # THIS ONE MUST NOT BE SWALLOWED, and the reason is severe.
            # `resolve_scope_for_write` has already rolled back — Postgres
            # aborted the transaction on 55P03, so there was nothing else it
            # could do. Falling through to the `db.session.commit()` below
            # would report a SUCCESSFUL delivery to the driver while the
            # status transition, the payment sync, the loyalty award and the
            # bottle movement had all been discarded: the driver reads
            # "✅ Delivered" for an order that never moved. That is strictly
            # worse than the bare 500 this change set out to remove.
            #
            # Re-raising is what makes the bounded wait honest — the driver
            # is told nothing was saved, and a retry seconds later performs
            # the whole transition properly.
            #
            # NARROWED TO THAT ONE CODE ON PURPOSE. Other ConflictErrors are
            # reachable here (the `assert_scope_locked` registry refusal,
            # fine- and session-state conflicts) and are swallowed today.
            # Whether that is right is a real question, but answering it
            # would change delivery behaviour well beyond this fix, so those
            # keep their existing handling.
            if getattr(conflict_exc, "error_code", None) == "BOTTLE_SCOPE_LOCK_TIMEOUT":
                raise
            logger.error(
                "[BOTTLE] FAILED for order=%s: %s",
                order.id,
                conflict_exc,
                exc_info=True,
            )
        except Exception as bottle_exc:
            logger.error(
                "[BOTTLE] FAILED for order=%s: %s",
                order.id,
                bottle_exc,
                exc_info=True,
            )

    def _handle_missing_bottle_session_on_delivery(self, order: Order, detail: str) -> None:
        """Handle a delivered order whose bottle-session binding is missing or broken.

        With ``BOTTLE_SESSION_ENFORCEMENT_STRICT`` on, this raises so the
        outer transaction rolls back rather than silently committing a
        desynced truck-side ledger. With the flag off (legacy default for
        PR 1) it logs at WARN so we can measure the at-risk population
        without breaking in-flight deliveries.

        In legacy mode the Delivered then tallies nothing, so the order is left
        bound to no trip (`unbind_order`): a binding on a trip that is not open,
        or one moved while this waited, names a trip that never counted this
        delivery. A post-delivery edit corrects the trip the order is bound to
        (`OrderEditService._trip_effect`), so a binding left behind had it
        reopen and re-tally a trip that never counted the order. With no
        binding there is nothing to remove.
        """
        from flask import current_app

        msg = f"order={order.id} reached DELIVERED but bottle-session binding is " f"unusable: {detail}"
        strict = False
        try:
            strict = bool(current_app.config["BOTTLE_SESSION_ENFORCEMENT_STRICT"])
        except RuntimeError:
            strict = False

        from business_app.services.bottle_tracking_service import BottleTrackingService

        if strict:
            driver_id = order.delivery.delivery_person_id if order.delivery else None
            raise ValidationError(
                msg,
                details=BottleTrackingService().session_required_details(driver_id),
                error_code="BOTTLE_SESSION_REQUIRED",
            )
        logger.warning("[BOTTLE] (legacy) %s — skipping session tally", msg)
        BottleTrackingService().unbind_order(order.id)

    @staticmethod
    @contextmanager
    def purchase_award_deferred(order_id: int) -> Iterator[None]:
        """Hold `maybe_award_purchase_points` off one order for the block (an office order edit: its cash step can
        complete the payment while the order still carries its old total). Kept on the session, so every service the
        block calls sees it; released however the block ends."""
        deferred = db.session.info.setdefault(_PURCHASE_AWARD_DEFERRED_KEY, set())
        deferred.add(order_id)
        try:
            yield
        finally:
            deferred.discard(order_id)

    def maybe_award_purchase_points(self, order: Order, commit: bool = True) -> None:
        """Award purchase AquaCoins for an order, but only once it is BOTH
        delivered AND fully paid.

        This is the single guarded entry point for purchase accrual. The two
        qualifying events — delivery and full payment — fire in different
        services and in either order, so this is invoked from every edge
        (delivery completion, prepaid payment success, COD cash collection).
        It is idempotent: an order that already earned its purchase AquaCoins is
        never credited again, so concurrent edges collapse to a single award.

        Errors are swallowed so loyalty accrual never breaks the order/payment
        flow that triggered it.

        An order inside `purchase_award_deferred` is skipped: an office edit
        completes its payment before it recomputes the total, so the award
        waits for the edit's loyalty step, which counts the edited order.
        """
        try:
            status_value = order.status.value if hasattr(order.status, "value") else order.status
            if status_value != OrderStatus.DELIVERED.value or not order.is_paid:
                return
            if order.id in db.session.info.get(_PURCHASE_AWARD_DEFERRED_KEY, ()):
                return

            from .loyalty_service import LoyaltyService

            if LoyaltyService().has_purchase_award(order.id):
                return

            # Entity-eligibility gate (product-owner decision 2026-06-24): an
            # ineligible entity user (entity with no active loyalty-eligible
            # corporate contract) earns NO purchase AquaCoins. Clean early-return
            # so delivery/payment flow is never blocked.
            eligible = LoyaltyService.is_user_loyalty_eligible(order.user)
            customer_kind_shadow.record(
                "loyalty_earns",
                site="award_purchase_points",
                user_id=order.user_id,
                old=eligible,
                address_id=order.delivery_address_id,
                order_id=order.id,
                contract_id=order.contract_id,
            )
            if not eligible:
                return

            self._process_loyalty_points_for_order(order, commit=commit)
        except Exception:
            logger.exception("Failed to evaluate purchase AquaCoins for order %s", getattr(order, "id", "?"))

    def _process_loyalty_points_for_order(self, order: Order, commit: bool = True):
        """
        Process loyalty points for an order:
        Award points based on the loyalty-eligible amount.
        """
        from .loyalty_service import LoyaltyService
        from business_app.services.corporate_contract_service import CorporateContractService
        from business_app.utils.constants import LoyaltyActionType

        try:
            loyalty_service = LoyaltyService()
            eligible_amount = CorporateContractService().get_loyalty_eligible_amount_for_order(order)
            if eligible_amount <= 0:
                order.loyalty_points_earned = 0
                logger.info(f"Skipping loyalty points for order {order.order_number}: no eligible amount")
                return

            # Contract-linked orders use the eligible line-item subtotal as the points basis.
            points_earned = loyalty_service.calculate_points_for_purchase(order.user_id, int(eligible_amount))
            if points_earned > 0:
                loyalty_service.award_points(
                    order.user_id,
                    points_earned,
                    f"Order #{order.order_number}",
                    LoyaltyActionType.PURCHASE,
                    order.id,
                    commit=commit,
                )
                # Update order with earned points for reference
                order.loyalty_points_earned = points_earned
                logger.info(f"Awarded {points_earned} points for order {order.order_number}")
            else:
                order.loyalty_points_earned = 0

        except Exception:
            # Don't fail the order if loyalty processing fails
            logger.exception("Failed to process loyalty points for order %s", order.order_number)

    def _confirm_inventory_for_order(self, order: Order):
        """Confirm inventory reservations and reduce stock for an order"""
        try:
            confirmation_result = self.inventory_service.confirm_reservations(order.id)
            if confirmation_result["success"]:
                logger.info(f"Confirmed inventory reservations for order {order.id}")

                # Log inventory confirmation
                audit_logger.log_event(
                    event_type=AuditEventType.ORDER_UPDATED,
                    action="inventory_confirmed_for_order",
                    severity=AuditSeverity.HIGH,
                    resource_type="order",
                    resource_id=str(order.id),
                    description=f"Inventory confirmed and stock reduced for order {order.order_number}",
                    additional_data={
                        "order_id": order.id,
                        "order_number": order.order_number,
                        "confirmed_items": confirmation_result.get("confirmed_items", []),
                    },
                )
            else:
                logger.error(f"Failed to confirm inventory for order {order.id}: {confirmation_result.get('reason')}")
                raise ValidationError(f"Inventory confirmation failed: {confirmation_result.get('reason')}")

        except Exception as e:
            logger.exception("Error confirming inventory for order %s", order.id)
            raise ValidationError(f"Failed to confirm inventory: {str(e)}", error_code="INVENTORY_CONFIRMATION_FAILED")

    def _get_most_ordered_products(self, orders: List[Order]) -> List[Dict[str, Any]]:
        """Get most ordered products from order list"""
        product_counts = {}

        for order in orders:
            for item in order.order_items:
                if item.product_id not in product_counts:
                    product_counts[item.product_id] = {
                        "product_id": item.product_id,
                        "product_name": item.product.name if item.product else "Unknown",
                        "total_quantity": 0,
                        "total_orders": 0,
                    }

                product_counts[item.product_id]["total_quantity"] += item.quantity
                product_counts[item.product_id]["total_orders"] += 1

        # Sort by total quantity
        sorted_products = sorted(product_counts.values(), key=lambda x: x["total_quantity"], reverse=True)

        return sorted_products[:10]  # Top 10

    def _serialize_order(self, order: Order) -> Dict[str, Any]:
        """Serialize order to dictionary"""
        return {
            "id": order.id,
            "order_number": order.order_number,
            "status": order.status.value,
            "subtotal": order.subtotal,
            "delivery_fee": order.delivery_fee,
            "discount_amount": order.discount_amount or 0,
            "total_amount": order.total_amount,
            "created_at": order.created_at.isoformat(),
            "confirmed_at": order.confirmed_at.isoformat() if order.confirmed_at else None,
            "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
            "delivery_address": {
                "street": order.delivery_address.street_address if order.delivery_address else None,
                "city": order.delivery_address.city if order.delivery_address else None,
                "latitude": order.delivery_address.latitude if order.delivery_address else None,
                "longitude": order.delivery_address.longitude if order.delivery_address else None,
            },
            "items": [
                {
                    "id": item.id,
                    "product_id": item.product_id,
                    "product_name": item.product.name if item.product else "Unknown",
                    "quantity": item.quantity,
                    "unit_price": item.unit_price,
                    "total_price": item.total_price,
                }
                for item in order.order_items
            ],
            "payment": (
                {
                    "status": order.payment.status.value if order.payment else "pending",
                    "method": order.payment.payment_method.value if order.payment else None,
                }
                if order.payment
                else None
            ),
            "delivery": (
                {
                    "status": order.delivery.status.value if order.delivery else "pending",
                    "tracking_code": order.delivery.tracking_code if order.delivery else None,
                    "estimated_delivery_time": (
                        order.delivery.estimated_delivery_time.isoformat()
                        if order.delivery and order.delivery.estimated_delivery_time
                        else None
                    ),
                }
                if order.delivery
                else None
            ),
        }
