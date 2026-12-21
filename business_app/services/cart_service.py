"""
Cart Service for the Water Business Platform
Handles shopping cart operations, price calculations, and order preparation
"""

import logging
from datetime import datetime, timedelta, UTC
from dataclasses import dataclass
from typing import TYPE_CHECKING, List, Dict, Any, Optional, Tuple
from decimal import Decimal, ROUND_HALF_UP
from flask import current_app
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from business_app.models.product import Product, ProductOfferDismissal
from business_app.models.user import User
from business_app.models.order import Order, OrderItem
from business_app.models.cart import Cart, CartItem
from business_app.models.analytics import PromotionalCampaign
from business_app.models.price_change import PriceCourtesy
from business_app.serializers.price_courtesy_serializers import serialize_price_courtesy
from business_app.serializers.product_serializers import is_product_in_stock
from business_app.services import customer_kind_shadow
from business_app.services.basket_rules import assert_method_allowed_for_basket, paid_products
from business_app.services.stock_ownership import customer_stock_quantity, stock_owner
from business_app.utils import timezone_utils
from business_app.utils.exceptions import ValidationError, NotFoundError
from business_app.utils.line_money import line_money
from business_app.utils.timezone_utils import get_utc_now
from business_app.utils.order_totals import compute_order_total
from shared.settings import get_setting
from shared.enums import OrderStatus, PaymentMethod
from shared.payment_methods import is_cod_rail
from business_app.utils.service_logging import log_service_call, log_database_query
from business_app import db

if TYPE_CHECKING:
    from business_app.models.corporate import CorporateContract


@dataclass(frozen=True)
class ContractScope:
    """Which contract prices a cart quote (`CartService._contract_scope`): `contract` covers the delivery address (None
    at a personal address, or with no address yet); `hint_product_ids` is, with no address yet, the products a contract
    price waits for at checkout on some address of the account."""

    contract: Optional["CorporateContract"]
    hint_product_ids: frozenset


logger = logging.getLogger(__name__)

# GET /orders/quick-reorder: how many suggestions a caller gets when it names no `limit`, and the most it may ask
# for. Code values, not settings (owner decision 33, 2026-12-14): the customer bot always asks for one, so no one sees
# either number today (docs/settings_exclusions.md).
QUICK_REORDER_DEFAULT_COUNT = 5
QUICK_REORDER_MAX_COUNT = 10


def _money(value: Any) -> Decimal:
    """Decimal money, quantized the way order_service.py:168 quantizes.

    ROUND_HALF_UP, not banker's rounding — a quote that rounds differently from
    the order is a quote that disagrees with the charge by one tiyin.
    """
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class CartService:
    """
    Service for managing shopping cart operations

    Responsibilities:
    - Cart item validation
    - Price calculations with discounts
    - Cart totals and estimates
    - Promotional code validation
    - Delivery fee calculations
    - Quick reorder suggestions
    - Cart preparation for checkout
    """

    @property
    def min_order_amount(self):
        """The minimum order, read at each use: an admin's Settings-page change reaches a long-lived instance."""
        return current_app.config["MIN_ORDER_AMOUNT"]

    @property
    def max_cart_items(self):
        """The most lines a cart may hold, read at each use (Settings page)."""
        return current_app.config["MAX_CART_ITEMS"]

    def __init__(self, inventory_service=None):
        self._inventory_service = inventory_service

    @property
    def inventory_service(self):
        """Lazy-initialise inventory service if not injected for testing."""
        if self._inventory_service is None:
            from business_app.services.inventory_service import get_inventory_service

            self._inventory_service = get_inventory_service()
        return self._inventory_service

    # A cart line refused for stock: the code every create path refuses the same basket with.
    STOCK_REFUSAL_CODE = "ORDER_STOCK_UNAVAILABLE"

    def _refuse_invalid_cart(self, errors: List[str], codes: set) -> None:
        """The cart's refusal: every line's sentence, coded `ORDER_STOCK_UNAVAILABLE` when a line was refused for stock
        (the code `create_order` refuses that basket with), otherwise uncoded as before."""
        raise ValidationError(
            f"Cart validation failed: {'; '.join(errors)}",
            error_code=self.STOCK_REFUSAL_CODE if self.STOCK_REFUSAL_CODE in codes else None,
        )

    @staticmethod
    def _contract_scope(user: Optional[User], delivery_address_id: Optional[int]) -> ContractScope:
        """Which contract prices this quote (spec 2026-12-07 §4): the one covering `delivery_address_id`, None at a
        personal address; with no address yet, no contract, only the hint that one waits at checkout somewhere."""
        from business_app.utils.service_factory import get_corporate_contract_service

        user_id = getattr(user, "id", None)
        if not user_id:
            return ContractScope(contract=None, hint_product_ids=frozenset())
        service = get_corporate_contract_service()
        if delivery_address_id is None:
            return ContractScope(
                contract=None, hint_product_ids=frozenset(service.contract_price_hint_product_ids(user_id))
            )
        return ContractScope(
            contract=service.contract_for_delivery(user_id, delivery_address_id), hint_product_ids=frozenset()
        )

    def _validate_cart_lines(
        self,
        items: List[Dict[str, Any]],
        user: Optional[User],
        payment_method: Optional[str],
        scope: ContractScope,
    ) -> Tuple[List[Dict[str, Any]], List[str], set]:
        """Validate the cart's lines and check availability: `(validated_items, error_messages, codes)`, the codes of
        the refusals among the errors. `payment_method` is the rail being quoted; None quotes the catalogue (spec
        2026-10-09 D5); `scope` is `_contract_scope`'s. Raises `ValidationError` on an empty or oversized cart."""
        if not items:
            raise ValidationError("Cart cannot be empty")

        if len(items) > self.max_cart_items:
            raise ValidationError(f"Maximum {self.max_cart_items} items allowed in cart")

        validated_items = []
        errors = []
        codes = set()

        # Track product IDs to detect duplicates
        seen_products = set()

        for idx, item in enumerate(items):
            # Validate item structure
            if "product_id" not in item or "quantity" not in item:
                errors.append(f"Item {idx + 1}: Missing product_id or quantity")
                continue

            product_id = item["product_id"]
            quantity = item["quantity"]

            # Check for duplicates
            if product_id in seen_products:
                errors.append(f"Product {product_id}: Duplicate item in cart")
                continue
            seen_products.add(product_id)

            # Validate quantity
            if not isinstance(quantity, int) or quantity < 1:
                errors.append(f"Product {product_id}: Invalid quantity")
                continue

            # Get product
            product = Product.query.filter_by(id=product_id, is_active=True).first()
            if not product:
                errors.append(f"Product {product_id}: Not found or inactive")
                continue

            # Check inventory against reservation-aware availability (`_product_availability_result` decides whether
            # stock gates the line at all: an untracked or marking-code product's does not, an accessory's always does).
            is_available, error_message = self._check_product_quantity_availability(product, quantity)
            if not is_available:
                errors.append(f"Product {product_id} ({product.name}): {error_message}")
                codes.add(self.STOCK_REFUSAL_CODE)
                continue

            # Per-product purchase minimum.
            min_order_quantity = int(product.min_order_quantity or 1)
            if quantity < min_order_quantity:
                errors.append(
                    f"Product {product_id} ({product.name}): minimum order quantity is "
                    f"{min_order_quantity} (you ordered {quantity})"
                )
                continue

            line = self._price_cart_line(product, quantity, payment_method, scope=scope)
            validated_items.append({**line, "product": product, "subtotal": line["total_price"]})

        return validated_items, errors, codes

    @log_service_call(operation_type="cart_estimate", track_performance=True)
    def calculate_cart_estimate(
        self,
        user_id: int,
        items: List[Dict[str, Any]],
        delivery_address_id: Optional[int] = None,
        delivery_date: Optional[str] = None,
        loyalty_points_used: int = 0,
        promo_code: Optional[str] = None,
        payment_method: Optional[str] = None,
        reward_id: Optional[int] = None,
        add_on: bool = False,
    ) -> Dict[str, Any]:
        """
        Calculate comprehensive cart estimate with all costs and discounts

        Args:
            user_id: User ID
            items: Cart items
            delivery_address_id: Delivery address
            delivery_date: Requested delivery date
            loyalty_points_used: Loyalty points to apply
            promo_code: Promotional code
            add_on: Asked only by the bot's confirmation render: answer `add_on` through `add_on_offer`.
                Every other caller leaves it False and is answered `add_on: None`.

        Returns:
            Dictionary with complete price breakdown

        Raises:
            ValidationError: If calculation fails
            NotFoundError: If user not found
        """
        # A promo code and a redeemed loyalty reward are mutually exclusive on
        # a single order (OrderService.create_order, order_service.py:118-119).
        # Mirrored here so the quote refuses the same combination the write
        # path refuses, rather than returning a stacked total `create_order`
        # would reject outright.
        if reward_id and promo_code:
            raise ValidationError("A promo code and a loyalty reward cannot be used on the same order")

        # Get user
        user = User.query.get(user_id)
        if not user:
            raise NotFoundError(f"User with ID {user_id} not found")

        # Validate and price items
        scope = self._contract_scope(user, delivery_address_id)
        if delivery_address_id is not None:
            customer_kind_shadow.record(
                "tier_allowed",
                site="cart_estimate",
                user_id=user.id,
                old=customer_kind_shadow.PERSON_LOYALTY_RULE,
                address_id=delivery_address_id,
                contract_id=scope.contract.id if scope.contract is not None else None,
            )
        validated_items, errors, codes = self._validate_cart_lines(items, user, payment_method, scope)
        if errors:
            self._refuse_invalid_cart(errors, codes)
        # The quote refuses the method the order would refuse (spec 2026-11-18 §6.5 W3); with no method chosen yet
        # the basket is quoted as today.
        if payment_method:
            assert_method_allowed_for_basket(payment_method, paid_products(validated_items))

        # The courtesy lowers lines after they are priced and before anything is summed (a quote claims nothing).
        price_courtesy = self._apply_courtesy(validated_items, user)
        for item in validated_items:
            item["subtotal"] = item["total_price"]

        # Calculate items subtotal
        items_subtotal = float(sum(item["total_price"] for item in validated_items))

        # Calculate delivery fee
        delivery_fee = self._calculate_delivery_fee(items_subtotal)

        # Calculate promotional discount
        promo_discount = 0.0
        promo_details = None
        if promo_code:
            promo_discount, promo_details = self._apply_promo_code(promo_code, items_subtotal, user_id)

        # Loyalty points are redeemed ONLY via rewards (LoyaltyReward.points_cost),
        # never converted directly to a UZS discount. No cart-level points
        # discount. A reward the customer has ALREADY picked is priced here,
        # through `LoyaltyService._compute_reward_discount` — the same function
        # `apply_reward_to_order` charges with. Nothing below re-derives it: the
        # two conditions are preview gates, and a reward that fails any of
        # `apply_reward_to_order`'s remaining gates makes `create_order` refuse
        # the order outright rather than charge a different number.
        from business_app.models.loyalty import LoyaltyReward
        from business_app.services.loyalty_service import LoyaltyService, clamp_tier_discount
        from business_app.utils.service_factory import get_loyalty_service

        loyalty_service = get_loyalty_service()

        subtotal_dec = _money(items_subtotal)
        delivery_dec = _money(delivery_fee)
        # In the estimate the promo campaign is the ONLY non-reward, non-tier
        # discount bucket, so it is what fills the order-level `discount_amount`
        # slot of the one total formula.
        discount_dec = _money(promo_discount)

        loyalty_dec = Decimal("0.00")
        if reward_id:
            reward = LoyaltyReward.query.get(reward_id)
            if (
                reward is not None
                and reward.reward_type == "discount"
                and (not reward.min_order_value or subtotal_dec >= _money(reward.min_order_value))
            ):
                loyalty_dec = loyalty_service._compute_reward_discount(reward, subtotal_dec)

        # The ONE place that decides whether a tier discount applies. The estimate prices the
        # customer's own checkout (web checkout.js and the bot are its only clients), whose source
        # is always in SELF_SERVICE_ORDER_SOURCES (enforced by the CreateOrderRequest.source
        # validator in order_serializers.py), and a checkout never creates a subscription
        # order; `web` stands for both. The basis is the paid lines that are not accessories, the one
        # `create_order` charges on, so an accessory-only basket quotes no discount and no rate.
        tier_basis = LoyaltyService.tier_discount_basis(validated_items)
        quote = loyalty_service.quote_tier_discount(
            user, tier_basis, payment_method, order_source="web", is_subscription_order=False
        )
        on_cod = is_cod_rail(payment_method)
        cod_quote = (
            quote
            if on_cod
            else loyalty_service.quote_tier_discount(
                user, tier_basis, PaymentMethod.CASH, order_source="web", is_subscription_order=False
            )
        )

        # Clamped LAST (design §4.4) through the SAME function `create_order`
        # clamps with — not a re-derived expression — so the headroom bound
        # (subtotal minus the other two discounts) can never drift between the
        # quote and the charge, and `ck_orders_tier_discount_nonneg` can never
        # be violated. tests/integration/test_cart_estimate_quote_surface.py::
        # test_the_quote_equals_the_charge pins the quoted total against the
        # charged one end to end.
        tier_dec = clamp_tier_discount(
            quote.amount,
            subtotal=subtotal_dec,
            discount_amount=discount_dec,
            loyalty_discount=loyalty_dec,
        )

        total_dec = compute_order_total(
            subtotal=subtotal_dec,
            discount_amount=discount_dec,
            delivery_fee=delivery_dec,
            loyalty_discount=loyalty_dec,
            tier_discount=tier_dec,
        )
        # What switching to COD would save; 0 when the customer is already there.
        cod_savings_dec = Decimal("0.00") if on_cod else cod_quote.amount

        loyalty_discount = float(loyalty_dec)
        tier_discount = float(tier_dec)
        total_discount = promo_discount + loyalty_discount + tier_discount
        total_before_discount = items_subtotal + delivery_fee
        final_total = float(total_dec)

        # Ensure minimum order amount (before delivery and discounts). Same code as
        # `OrderService.create_order`'s floor, plus the server's own figures: a contract price can
        # sink one method's basket below the floor that the catalogue-priced cart cleared, and the
        # bot's confirm screen states that shortfall from these numbers, never its own.
        if items_subtotal < self.min_order_amount:
            raise ValidationError(
                f"Minimum order amount is {self.min_order_amount} UZS. " f"Current cart total: {items_subtotal} UZS",
                error_code="ORDER_MIN_AMOUNT",
                details={"min_amount": float(self.min_order_amount), "items_subtotal": float(items_subtotal)},
            )

        # Calculate potential loyalty points earned
        loyalty_points_earned = self._calculate_loyalty_points_earned(final_total, user)

        return {
            "items": [
                {"product_name": item["product"].localized_name(), **self._published_line(item)}
                for item in validated_items
            ],
            "price_courtesy": serialize_price_courtesy(price_courtesy),
            "pricing": {
                "items_subtotal": items_subtotal,
                "delivery_fee": delivery_fee,
                "promo_discount": promo_discount,
                "discount_amount": promo_discount,
                "loyalty_discount": loyalty_discount,
                "tier_discount": tier_discount,
                "tier_name": cod_quote.tier_name,
                "tier_discount_percentage": float(cod_quote.percentage),
                "cod_savings": float(cod_savings_dec),
                "payment_method": payment_method,
                "total_discount": total_discount,
                "total_before_discount": total_before_discount,
                "final_total": final_total,
            },
            "promotional_code": promo_details,
            "loyalty": {
                "points_used": loyalty_points_used,
                "points_earned": loyalty_points_earned,
                "discount_applied": loyalty_discount,
            },
            "delivery": {
                "fee": delivery_fee,
                "is_free": delivery_fee == 0,
            },
            "validation": {
                "meets_minimum": items_subtotal >= self.min_order_amount,
                "minimum_order_amount": self.min_order_amount,
                "cart_item_count": len(validated_items),
            },
            "cod_prepayment": self._cod_prepayment_quote(user_id, final_total) if on_cod else None,
            "add_on": self.add_on_offer(user, validated_items, payment_method, scope.contract) if add_on else None,
        }

    # --- The one-tap add-on row (spec 2026-11-18 §6.10) ------------------------------------------------------------

    def add_on_offer(
        self,
        user: User,
        validated_items: List[Dict[str, Any]],
        payment_method: Optional[str],
        contract: Optional["CorporateContract"],
    ) -> Optional[Dict[str, Any]]:
        """THE add-on rule, the one place it lives: `{product_id, name, unit_price}` of the one accessory to offer
        under the bot's Confirm, or None. The bot draws exactly this and decides nothing.

        Offered when the method is the cash rail (`is_cod_rail`) and the basket's paid lines hold a returnable-bottle
        product (`Product.is_returnable_bottle`, never the size). The candidates are the active accessories
        (`Product.is_accessory`) with "Suggest at checkout" on, that may be ordered one at a time (`min_order_quantity`
        at most 1: the row adds one unit), that are not among the basket's paid lines, that no
        delivered order of this customer holds, that this customer has not dismissed within `ADD_ON_HIDE_DAYS`, and
        that are available to sell (`VanStockService.sellable` > 0). Of those, the dearest by the unit price this
        customer would pay on this method (`_add_on_prices`, the price `_price_cart_line` charges); a tie goes to the
        lowest id. A candidate that cannot be priced is skipped: pricing never refuses the customer's own quote.
        """
        if not is_cod_rail(payment_method):
            return None
        basket = paid_products(validated_items)
        if not any(product.is_returnable_bottle for product in basket):
            return None

        in_basket = {product.id for product in basket}
        candidates = [
            product
            for product in Product.query.filter(
                Product.is_active.is_(True),
                Product.suggest_at_checkout.is_(True),
                Product.is_accessory,
                or_(Product.min_order_quantity.is_(None), Product.min_order_quantity <= 1),
            ).order_by(Product.id)
            if product.id not in in_basket
        ]
        if candidates:
            ruled_out = self._add_on_held(user.id, [p.id for p in candidates]) | self._add_on_hidden(
                user.id, [p.id for p in candidates]
            )
            candidates = [product for product in candidates if product.id not in ruled_out]
        if candidates:
            from business_app.services.van_stock_service import VanStockService

            sellable = VanStockService.sellable_many([product.id for product in candidates])
            candidates = [product for product in candidates if sellable[product.id] > 0]
        if not candidates:
            return None

        prices = self._add_on_prices(candidates, payment_method, contract)
        priced = [(prices[product.id], product) for product in candidates if product.id in prices]
        if not priced:
            return None
        unit_price, product = max(priced, key=lambda pair: (pair[0], -pair[1].id))
        logger.info("add_on_shown", extra={"event": "add_on_shown", "customer_id": user.id, "product_id": product.id})
        return {"product_id": product.id, "name": product.localized_name(), "unit_price": float(unit_price)}

    @staticmethod
    def _add_on_prices(
        candidates: List[Product], payment_method: Optional[str], contract: Optional["CorporateContract"]
    ) -> Dict[int, Decimal]:
        """`{product id: unit price}` of one unit of each candidate on `payment_method`, the price `_price_cart_line`
        charges (the catalogue price, then the delivery's contract), in ONE resolver call."""
        from business_app.utils.service_factory import get_corporate_contract_service

        catalogue = {product.id: product.catalogue_unit_price for product in candidates}
        resolved = get_corporate_contract_service().resolve_contract_pricing(
            product_ids=list(catalogue),
            fallback_prices=catalogue,
            contract=contract,
            payment_method=payment_method,
        )
        return {product_id: Decimal(str(resolved[product_id]["unit_price"])) for product_id in catalogue}

    @staticmethod
    def _add_on_held(user_id: int, product_ids: List[int]) -> set:
        """The products among `product_ids` that a delivered order of this customer has a line of."""
        rows = (
            db.session.query(OrderItem.product_id)
            .join(Order, Order.id == OrderItem.order_id)
            .filter(
                Order.user_id == user_id,
                Order.status == OrderStatus.DELIVERED,
                OrderItem.product_id.in_(product_ids),
            )
            .distinct()
        )
        return {product_id for (product_id,) in rows}

    @staticmethod
    def _add_on_hidden(user_id: int, product_ids: List[int]) -> set:
        """The products among `product_ids` this customer dismissed less than `ADD_ON_HIDE_DAYS` ago."""
        since = timezone_utils.get_utc_now() - timedelta(days=get_setting("ADD_ON_HIDE_DAYS"))
        rows = ProductOfferDismissal.query.filter(
            ProductOfferDismissal.user_id == user_id, ProductOfferDismissal.product_id.in_(product_ids)
        )
        return {row.product_id for row in rows if timezone_utils.ensure_utc(row.dismissed_at) > since}

    def dismiss_add_on(self, user_id: int, product_id: int) -> ProductOfferDismissal:
        """✕ on the add-on row: this customer's "no thanks" to `product_id`, stamped now (one row per customer and
        product, so a later ✕ restarts the `ADD_ON_HIDE_DAYS` window)."""
        if db.session.get(Product, product_id) is None:
            raise NotFoundError(f"Product {product_id} not found")
        now = timezone_utils.get_utc_now()
        row = ProductOfferDismissal.query.filter_by(user_id=user_id, product_id=product_id).first()
        if row is None:
            row = ProductOfferDismissal(user_id=user_id, product_id=product_id, dismissed_at=now)
            db.session.add(row)
        else:
            row.dismissed_at = now
        try:
            db.session.commit()
        except IntegrityError:
            # A second ✕ committed first (the unique pair): stamp that row instead.
            db.session.rollback()
            row = ProductOfferDismissal.query.filter_by(user_id=user_id, product_id=product_id).one()
            row.dismissed_at = now
            db.session.commit()
        logger.info(
            "add_on_dismissed", extra={"event": "add_on_dismissed", "customer_id": user_id, "product_id": product_id}
        )
        return row

    @staticmethod
    def _prepaid_split(balance: float, payable: float) -> Tuple[float, float]:
        """``(applied, payable_after)``: what a prepaid balance takes off ``payable``.

        Order creation reserves ``min(balance, outstanding)`` on a cash order
        (`CashCollectionService.reserve_customer_prepaid_credit_for_payment`);
        this is that rule, said once for the cart summary and the quote.
        """
        applied = min(balance, payable)
        return applied, max(0.0, payable - applied)

    def _cod_prepayment_quote(self, user_id: int, payable: float) -> Dict[str, float]:
        """What the customer's prepaid balance does to THIS cash quote.

        The bot's confirm screen states it as a deduction under the discounts,
        the amount left to pay at the door, and the balance left after. Only a
        cash quote carries it: the balance is spendable on cash orders only.
        """
        from business_app.services.cash_collection_service import CashCollectionService

        balance = float(CashCollectionService().get_customer_prepaid_balance(user_id))
        applied, payable_after = self._prepaid_split(balance, payable)
        return {
            "available_balance": balance,
            "applied": applied,
            "payable_after": payable_after,
            "balance_after": balance - applied,
        }

    @log_service_call(operation_type="promo_validate", track_performance=True)
    def validate_promo_code(self, promo_code: str, user_id: int, cart_total: float = 0) -> Dict[str, Any]:
        """
        Validate promotional code

        Args:
            promo_code: Promotional code
            user_id: User ID
            cart_total: Current cart total

        Returns:
            Dictionary with promo code details and discount

        Raises:
            ValidationError: If promo code is invalid
        """
        promo_code = promo_code.upper().strip()

        campaign = PromotionalCampaign.query.filter_by(promo_code=promo_code, is_active=True).first()

        if not campaign:
            raise ValidationError("Invalid promotional code")

        # Check validity
        now = datetime.now(UTC)
        if campaign.start_date and campaign.start_date > now:
            raise ValidationError("Promotional code not yet valid")

        if campaign.end_date and campaign.end_date < now:
            raise ValidationError("Promotional code has expired")

        # Check usage limit
        if campaign.max_uses and campaign.times_used >= campaign.max_uses:
            raise ValidationError("Promotional code usage limit reached")

        # Check per-customer limit
        if campaign.max_uses_per_customer:
            user_usage = (
                db.session.query(func.count(Order.id))
                .filter(
                    Order.user_id == user_id,
                    Order.promo_code == promo_code,
                    Order.status.in_([OrderStatus.CONFIRMED, OrderStatus.DELIVERED]),
                )
                .scalar()
            )

            if user_usage >= campaign.max_uses_per_customer:
                raise ValidationError("You have already used this promotional code")

        # Check minimum order value
        if campaign.min_order_value and cart_total < campaign.min_order_value:
            raise ValidationError(f"Minimum order value of {campaign.min_order_value} UZS required for this code")

        # Calculate discount
        discount = self._calculate_campaign_discount(campaign, cart_total)

        return {
            "valid": True,
            "code": promo_code,
            "campaign_name": campaign.name,
            "description": campaign.description,
            "discount_type": campaign.discount_type,
            "discount_value": campaign.discount_value,
            "discount_amount": discount,
            "min_order_value": campaign.min_order_value,
            "max_discount": campaign.max_discount_amount,
        }

    @log_service_call(operation_type="quick_reorder", track_performance=True)
    @log_database_query(query_type="SELECT", entity_type="order")
    def get_quick_reorder_suggestions(
        self, user_id: int, limit: Optional[int] = None, period_days: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Get quick reorder suggestions ("Your usual") based on purchase history: the reorderable lines of
        DELIVERED orders only (`OrderService.reorderable_line_clause`: a free reward line is not something the
        customer buys, and an accessory is never "your usual", spec 2026-11-18 §6.8).

        Args:
            user_id: User ID
            limit: Suggestions wanted; None = QUICK_REORDER_DEFAULT_COUNT. Always capped by
                QUICK_REORDER_MAX_COUNT.
            period_days: Days of history to analyze; None = REORDER_SUGGESTION_HISTORY_DAYS.

        Returns:
            List of product suggestions with frequency data
        """
        from business_app.services.order_service import OrderService

        limit = min(QUICK_REORDER_DEFAULT_COUNT if limit is None else limit, QUICK_REORDER_MAX_COUNT)
        if period_days is None:
            period_days = get_setting("REORDER_SUGGESTION_HISTORY_DAYS")
        cutoff_date = datetime.now(UTC) - timedelta(days=period_days)

        # Query frequently ordered products
        frequent_items = (
            db.session.query(
                OrderItem.product_id,
                func.sum(OrderItem.quantity).label("total_quantity"),
                func.count(OrderItem.id).label("order_count"),
                func.max(Order.created_at).label("last_ordered"),
                func.avg(OrderItem.unit_price).label("avg_price"),
            )
            .join(Order)
            .filter(
                Order.user_id == user_id,
                Order.created_at >= cutoff_date,
                Order.status == OrderStatus.DELIVERED,
                OrderService.reorderable_line_clause(),
            )
            .group_by(OrderItem.product_id)
            .order_by(func.count(OrderItem.id).desc(), func.sum(OrderItem.quantity).desc())
            .limit(limit)
            .all()
        )

        suggestions = []
        most_suggested = get_setting("REORDER_SUGGESTION_MAX_QTY")
        for item in frequent_items:
            product = Product.query.filter_by(id=item.product_id, is_active=True).first()

            if product:
                # The average quantity per order, capped by the admin's REORDER_SUGGESTION_MAX_QTY.
                suggested_quantity = max(1, min(int(item.total_quantity / item.order_count), most_suggested))

                # The one customer-surface rule (`is_product_in_stock`: an accessory's sellable, water's stock, a
                # marking-code product's pool exemption), the same answer the products API publishes.
                in_stock = is_product_in_stock(product)

                suggestions.append(
                    {
                        "product_id": product.id,
                        "product_name": product.name,
                        "current_price": float(product.catalogue_unit_price),
                        "suggested_quantity": suggested_quantity,
                        "order_frequency": item.order_count,
                        "total_ordered": item.total_quantity,
                        "last_ordered": item.last_ordered.isoformat() if item.last_ordered else None,
                        "in_stock": in_stock,
                        "stock_quantity": customer_stock_quantity(product),
                    }
                )

        return suggestions

    @log_service_call(operation_type="cart_prepare", track_performance=True)
    def prepare_cart_for_checkout(self, user_id: int, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Prepare cart for checkout with final validation

        Args:
            user_id: User ID
            items: Cart items

        Returns:
            Prepared cart data ready for order creation

        Raises:
            ValidationError: If cart cannot be checked out
        """
        user = User.query.get(user_id)
        if not user:
            raise NotFoundError(f"User with ID {user_id} not found")

        # Final validation
        validated_items, errors, codes = self._validate_cart_lines(items, user, None, self._contract_scope(user, None))
        if errors:
            self._refuse_invalid_cart(errors, codes)

        self._apply_courtesy(validated_items, user)
        for item in validated_items:
            item["subtotal"] = item["total_price"]

        # Check minimum order amount
        items_subtotal = float(sum(item["total_price"] for item in validated_items))
        if items_subtotal < self.min_order_amount:
            raise ValidationError(f"Minimum order amount is {self.min_order_amount} UZS")

        published_items = [{**item, **self._published_line(item)} for item in validated_items]
        return {"items": published_items, "subtotal": items_subtotal, "ready_for_checkout": True, "warnings": []}

    def get_cart_by_user_id(self, user_id: int) -> Optional["Cart"]:
        """Retrieve cart for a given user"""
        return Cart.query.filter_by(user_id=user_id).first()

    def get_cart_details(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Return cart payload enriched with effective pricing for each line item."""
        cart = self.get_cart_by_user_id(user_id)
        if not cart:
            return None

        cart_payload = cart.to_dict()
        summary = self.get_cart_summary(user_id)
        pricing_by_product_id = {item["product_id"]: item for item in summary.get("items", [])}

        enriched_items = []
        for cart_item in cart_payload.get("cart_items", []):
            product_id = cart_item.get("product_id")
            pricing = pricing_by_product_id.get(product_id)
            if not pricing:
                enriched_items.append(cart_item)
                continue

            product_payload = cart_item.get("product") or {}
            product_payload["current_price"] = float(pricing.get("unit_price", 0) or 0)
            cart_item["product"] = product_payload
            cart_item["unit_price"] = float(pricing.get("unit_price", 0) or 0)
            cart_item["total_price"] = float(pricing.get("total_price", 0) or 0)
            for key in self.PUBLISHED_LINE_KEYS:
                cart_item[key] = self._publishable(key, pricing.get(key))
            cart_item["in_stock"] = bool(pricing.get("in_stock", True))
            cart_item["stock_quantity"] = pricing.get("stock_quantity")
            cart_item["available_quantity"] = pricing.get("available_quantity")
            cart_item["reserved_quantity"] = pricing.get("reserved_quantity")
            enriched_items.append(cart_item)

        cart_payload["cart_items"] = enriched_items
        cart_payload["price_courtesy"] = summary.get("price_courtesy")
        cart_payload["item_count"] = int(summary.get("item_count", 0) or 0)
        cart_payload["subtotal"] = float(summary.get("subtotal", 0) or 0)
        cart_payload["estimated_delivery_fee"] = float(summary.get("estimated_delivery_fee", 0) or 0)
        cart_payload["estimated_total"] = float(summary.get("estimated_total", 0) or 0)
        # D5 (spec 2026-10-09): the cart is drawn before a method exists, so it states the catalogue;
        # this flag lets the bot say a contract price will apply at checkout (§4.4).
        cart_payload["contract_price_at_checkout"] = bool(summary.get("contract_price_at_checkout"))
        from business_app.services.cash_collection_service import CashCollectionService

        prepaid_balance = float(CashCollectionService().get_customer_prepaid_balance(user_id))
        potential_applied_amount, payable_after = self._prepaid_split(
            prepaid_balance, float(cart_payload.get("estimated_total") or 0)
        )
        cart_payload["cod_prepayment"] = {
            "available_balance": prepaid_balance,
            "potential_applied_amount": potential_applied_amount,
            "estimated_payable_after_prepayment": payable_after,
        }
        return cart_payload

    @staticmethod
    def _touch(cart: "Cart", at: Optional[datetime] = None) -> None:
        """Stamp the cart's last activity (`carts.updated_at`): a customer changed a line. An explicit value
        wins over the column's `onupdate`, so a line-only change would otherwise leave the cart's own stamp
        behind. Callers touch only when a line really changed."""
        cart.updated_at = at or get_utc_now()

    @staticmethod
    def merge_into(primary_user_id: int, secondary_user_id: int) -> None:
        """Move the secondary account's cart onto the primary's (account merge): its lines join the primary cart
        and the secondary cart is deleted, or the cart is reassigned when the primary has none. Nothing when the
        secondary has no cart; an empty secondary cart is deleted. The surviving cart's activity is stamped only
        when a line moved (a no-op merge leaves `carts.updated_at` alone, like every other writer). Flushes, never
        commits: the merge owns the transaction."""
        secondary_cart = Cart.query.filter_by(user_id=secondary_user_id).first()
        if not secondary_cart:
            return

        primary_cart = Cart.query.filter_by(user_id=primary_user_id).first()
        survivor = primary_cart
        if primary_cart:
            moved = CartItem.query.filter_by(cart_id=secondary_cart.id).update({"cart_id": primary_cart.id})
            db.session.delete(secondary_cart)
        elif CartItem.query.filter_by(cart_id=secondary_cart.id).count():
            moved = True
            secondary_cart.user_id = primary_user_id
            survivor = secondary_cart
        else:
            # Nothing to move: dropped rather than reassigned, whose UPDATE would stamp it (the column's onupdate).
            moved = False
            db.session.delete(secondary_cart)

        if moved:
            CartService._touch(survivor)
        db.session.flush()
        logger.info(f"Merged cart from user {secondary_user_id} to user {primary_user_id}")

    def add_item_to_cart(self, user_id: int, product_id: int, quantity: int) -> "Cart":
        """Add item to user's cart"""
        user = User.query.get(user_id)
        if not user:
            raise NotFoundError(f"User with ID {user_id} not found")

        if not isinstance(quantity, int) or quantity <= 0:
            raise ValidationError("Quantity must be a positive integer")

        product = Product.query.filter_by(id=product_id, is_active=True).first()
        if not product:
            raise NotFoundError(f"Product {product_id} not found or inactive")

        cart = self.get_cart_by_user_id(user_id)
        cart_item = None
        if cart:
            cart_item = CartItem.query.filter_by(cart_id=cart.id, product_id=product_id).first()
        requested_quantity = quantity + (cart_item.quantity if cart_item else 0)
        self._ensure_product_quantity_available(product, requested_quantity)

        if not cart:
            cart = Cart(user_id=user_id)
            db.session.add(cart)
            db.session.commit()

        # Check if item already in cart
        if cart_item is None:
            cart_item = CartItem.query.filter_by(cart_id=cart.id, product_id=product_id).first()
        if cart_item:
            cart_item.quantity += quantity
        else:
            cart_item = CartItem(cart_id=cart.id, product_id=product_id, quantity=quantity)
            db.session.add(cart_item)

        self._touch(cart)
        db.session.commit()
        return cart

    def update_item_quantity(self, user_id: int, product_id: int, quantity: int) -> "Cart":
        """Update quantity of an item in user's cart"""
        cart = self.get_cart_by_user_id(user_id)
        if not cart:
            raise NotFoundError("Cart not found for user")

        cart_item: CartItem = CartItem.query.filter_by(cart_id=cart.id, product_id=product_id).first()
        if not cart_item:
            raise NotFoundError("Item not found in cart")

        if not isinstance(quantity, int):
            raise ValidationError("Quantity must be an integer")

        if quantity <= 0:
            db.session.delete(cart_item)
            self._touch(cart)
        else:
            product = Product.query.filter_by(id=product_id, is_active=True).first()
            if not product:
                raise NotFoundError(f"Product {product_id} not found or inactive")
            self._ensure_product_quantity_available(product, quantity)
            if quantity != cart_item.quantity:
                self._touch(cart)
            cart_item.quantity = quantity

        db.session.commit()
        return cart

    def remove_item_from_cart(self, user_id: int, product_id: int) -> "Cart":
        """Remove item from user's cart"""
        cart = self.get_cart_by_user_id(user_id)
        if not cart:
            raise NotFoundError("Cart not found for user")

        cart_item: CartItem = CartItem.query.filter_by(cart_id=cart.id, product_id=product_id).first()
        if not cart_item:
            raise NotFoundError("Item not found in cart")

        db.session.delete(cart_item)
        self._touch(cart)
        db.session.commit()
        return cart

    def clear_cart(self, user_id: int) -> None:
        """Clear all items from user's cart"""
        cart = self.get_cart_by_user_id(user_id)
        if cart:
            if CartItem.query.filter_by(cart_id=cart.id).delete():
                self._touch(cart)
            db.session.commit()

    def fill_from_order(self, user_id: int, order_id: int) -> Dict[str, Any]:
        """Replace the user's cart with an order's reorderable lines (`OrderService.reorderable_lines`: paid, and no
        accessory).

        The cart is always emptied first, so the result does not depend on what was in it (a
        double tap gives the same cart). Lines whose product is inactive or cannot be covered by
        stock are reported in `dropped` with a reason instead of failing the whole call.
        Raises NotFoundError for an order that is not the user's, and ConflictError (409, the published
        sentence) for one the reorder rule refuses (`OrderService.can_reorder`, R8: a subscription's
        delivery, or nothing to copy), before the cart is touched. The order screens offer Reorder by the
        same rule (`customer_actions.reorder`), so only a button drawn before this answer changed reaches it.
        """
        from business_app.services.customer_order_actions import reorder_refusal
        from business_app.services.order_service import OrderService

        order = OrderService().get_order(order_id, user_id=int(user_id))
        if not OrderService.can_reorder(order):
            raise reorder_refusal()
        wanted: Dict[int, int] = {}
        for line in OrderService.reorderable_lines(order):
            if line.quantity and line.quantity > 0:
                wanted[line.product_id] = wanted.get(line.product_id, 0) + line.quantity

        cart = self.get_cart_by_user_id(user_id)
        if not cart:
            cart = Cart(user_id=user_id)
            db.session.add(cart)
            db.session.flush()
        emptied = CartItem.query.filter_by(cart_id=cart.id).delete()

        added: List[Dict[str, int]] = []
        dropped: List[Dict[str, Any]] = []
        for product_id, quantity in wanted.items():
            product = db.session.get(Product, product_id)
            if product is None or not product.is_active:
                dropped.append({"product_id": product_id, "quantity": quantity, "reason": "inactive"})
            elif not self._check_product_quantity_availability(product, quantity)[0]:
                dropped.append({"product_id": product_id, "quantity": quantity, "reason": "unavailable"})
            else:
                db.session.add(CartItem(cart_id=cart.id, product_id=product_id, quantity=quantity))
                added.append({"product_id": product_id, "quantity": quantity})
        if emptied or added:
            self._touch(cart)
        db.session.commit()
        return {"added": added, "dropped": dropped}

    @log_service_call(operation_type="cart_sync", track_performance=True)
    def sync_cart_from_local(self, user_id: int, local_cart_items: List[Dict[str, Any]]) -> Optional["Cart"]:
        """
        Sync localStorage cart to database on user login
        Merges local cart with existing database cart

        Args:
            user_id: User ID
            local_cart_items: List of cart items from localStorage
                              Format: [{'product_id': int, 'quantity': int}, ...]

        Returns:
            Updated Cart object
        """
        if not local_cart_items:
            # Just return existing cart if no local items
            return self.get_cart_by_user_id(user_id)

        # Get or create cart
        cart = self.get_cart_by_user_id(user_id)
        if not cart:
            cart = Cart(user_id=user_id)
            db.session.add(cart)
            db.session.flush()

        # Get existing cart items
        existing_items = {item.product_id: item for item in cart.cart_items}

        # Merge local cart items
        changed = False
        for local_item in local_cart_items:
            product_id = local_item.get("product_id")
            quantity = local_item.get("quantity", 1)

            if not product_id or quantity <= 0:
                continue

            # Verify product exists and is active
            product = Product.query.filter_by(id=product_id, is_active=True).first()
            if not product:
                logger.warning(f"Skipping invalid product {product_id} in cart sync")
                continue

            if product_id in existing_items:
                # Update existing item - use max quantity from both sources
                raised = max(existing_items[product_id].quantity, quantity)
                if raised != existing_items[product_id].quantity:
                    changed = True
                existing_items[product_id].quantity = raised
            else:
                # Add new item
                cart_item = CartItem(cart_id=cart.id, product_id=product_id, quantity=quantity)
                db.session.add(cart_item)
                changed = True

        if changed:
            self._touch(cart)
        db.session.commit()

        # Refresh to get updated cart_items relationship
        db.session.refresh(cart)

        logger.info(f"Synced {len(local_cart_items)} local items to cart for user {user_id}")
        return cart

    @log_service_call(operation_type="cart_summary", track_performance=True)
    def get_cart_summary(self, user_id: int) -> Dict[str, Any]:
        """
        Get cart with calculated totals and item details

        Args:
            user_id: User ID

        Returns:
            Dictionary with cart summary including totals
        """
        cart = self.get_cart_by_user_id(user_id)

        if not cart or not cart.cart_items:
            delivery_fee = self._calculate_delivery_fee(0)
            return {
                "cart_id": None,
                "items": [],
                "item_count": 0,
                "subtotal": 0,
                "estimated_delivery_fee": delivery_fee,
                "estimated_total": delivery_fee,
                "contract_price_at_checkout": False,
                "price_courtesy": None,
            }

        user = User.query.get(user_id)
        scope = self._contract_scope(user, None)
        priced_lines = []
        for cart_item in cart.cart_items:
            product = cart_item.product
            if not product or not product.is_active:
                continue
            priced_lines.append(
                (cart_item, product, self._price_cart_line(product, cart_item.quantity, None, scope=scope))
            )

        price_courtesy = self._apply_courtesy([line for _, _, line in priced_lines], user)
        items_with_details = []
        subtotal = float(sum(line["total_price"] for _, _, line in priced_lines))

        for cart_item, product, line in priced_lines:
            product_images = product.images or []
            product_image = product_images[0] if isinstance(product_images, list) and product_images else None
            # Routed through the SAME chokepoint as add/update/checkout
            # (_product_availability_result) instead of calling the inventory
            # service directly -- a direct call skipped the marking-code rule and
            # published in_stock=false for a derived product at an empty pool,
            # contradicting every other surface.
            availability_result = self._product_availability_result(product, cart_item.quantity)
            in_stock = True if availability_result is None else availability_result.is_available
            available_quantity = availability_result.available_quantity if availability_result else None
            reserved_quantity = availability_result.reserved_quantity if availability_result else None

            items_with_details.append(
                {
                    "cart_item_id": cart_item.id,
                    "product_id": product.id,
                    "product_name": product.name,
                    "product_image": product_image,
                    "quantity": cart_item.quantity,
                    **self._published_line(line),
                    "in_stock": in_stock,
                    "stock_quantity": customer_stock_quantity(product),
                    "available_quantity": available_quantity,
                    "reserved_quantity": reserved_quantity,
                    "contract_price_at_checkout": line["contract_price_at_checkout"],
                }
            )

        # Calculate delivery fee
        delivery_fee = self._calculate_delivery_fee(subtotal)
        # No discount applies to a cart summary, but the total goes through the
        # shared formula anyway so this screen cannot drift from checkout.
        estimated_total = float(
            compute_order_total(
                subtotal=Decimal(str(subtotal)),
                discount_amount=Decimal("0.00"),
                delivery_fee=Decimal(str(delivery_fee)),
                loyalty_discount=Decimal("0.00"),
                tier_discount=Decimal("0.00"),
            )
        )

        return {
            "cart_id": cart.id,
            "items": items_with_details,
            "item_count": sum(item["quantity"] for item in items_with_details),
            "subtotal": subtotal,
            "estimated_delivery_fee": delivery_fee,
            "estimated_total": estimated_total,
            "contract_price_at_checkout": any(item["contract_price_at_checkout"] for item in items_with_details),
            "price_courtesy": serialize_price_courtesy(price_courtesy),
        }

    # Private helper methods

    # The line keys the cart screen copies from the summary onto each `cart_items[]` entry.
    # `upcoming_price` is already floats (`upcoming_price_block`), so `_MONEY_KEYS` leaves it as it is.
    PUBLISHED_LINE_KEYS = (
        "discount_amount",
        "courtesy_quantity",
        "courtesy_unit_price",
        "regular_quantity",
        "upcoming_price",
    )
    _MONEY_KEYS = frozenset({"unit_price", "subtotal", "total_price", "discount_amount", "courtesy_unit_price"})
    _PUBLISHED_LINE_FIELDS = (
        "product_id",
        "quantity",
        "unit_price",
        "subtotal",
        "total_price",
        *PUBLISHED_LINE_KEYS,
    )

    @classmethod
    def _publishable(cls, key: str, value: Any) -> Any:
        """One line value as the wire carries it: a money figure is a float (None stays None), the rest is as it is."""
        if key in cls._MONEY_KEYS and value is not None:
            return float(value)
        return value

    @classmethod
    def _published_line(cls, line: Dict[str, Any]) -> Dict[str, Any]:
        """The line's published fields; a key the line does not carry is None when it is a courtesy key, else absent."""
        return {
            key: cls._publishable(key, line.get(key))
            for key in cls._PUBLISHED_LINE_FIELDS
            if key in line or key in cls.PUBLISHED_LINE_KEYS
        }

    def _apply_courtesy(self, lines: List[Dict[str, Any]], user: Optional[User]) -> Optional[PriceCourtesy]:
        """Lower the person's courtesy lines in place (a quote: nothing is claimed). None for no user or no courtesy."""
        if user is None:
            return None
        # Local import: the courtesy module reaches the order and contract services.
        from business_app.services.price_change.courtesy import apply_courtesy

        return apply_courtesy(lines, user_id=user.id, at=get_utc_now(), is_subscription_order=False, claim=False)

    def _price_cart_line(
        self, product: Product, quantity: int, payment_method: Optional[str], *, scope: ContractScope
    ) -> Dict[str, Any]:
        """One cart line as `apply_courtesy` reads it: the catalogue price (what an order is charged), then the contract
        resolver's rule for `payment_method` under `scope.contract` (spec 2026-10-09 §4.1; before a method is chosen
        that is the catalogue). With no address yet, `contract_price_at_checkout` is the scope's hint."""
        from business_app.utils.service_factory import get_corporate_contract_service

        resolution = get_corporate_contract_service().resolve_contract_pricing_for_product(
            product.id,
            Decimal(str(product.calculate_price(quantity=quantity))),
            contract=scope.contract,
            payment_method=payment_method,
        )
        row = resolution["contract_price_row"]
        unit_price = Decimal(str(resolution["unit_price"]))
        contract_product_price_id = row.id if row is not None else None
        pricing_source = resolution["pricing_source"]
        contract_price_at_checkout = (
            bool(resolution["contract_price_at_checkout"]) or product.id in scope.hint_product_ids
        )

        # The coming catalogue price: a line priced on a chosen method reads its pricing source; a neutral quote
        # (the bot's estimate, the cart) reads whether a contract price will apply at checkout.
        from business_app.services.price_change.publication import upcoming_price_block

        if payment_method is not None:
            upcoming_price = upcoming_price_block(product.id, pricing_source=pricing_source)
        else:
            upcoming_price = upcoming_price_block(product.id, contract_price_at_checkout=contract_price_at_checkout)

        return {
            "product_id": product.id,
            "quantity": quantity,
            "unit_price": unit_price,
            "contract_product_price_id": contract_product_price_id,
            "pricing_source": pricing_source,
            "contract_price_at_checkout": contract_price_at_checkout,
            "upcoming_price": upcoming_price,
            "is_reward_item": False,
            **line_money(unit_price, quantity)._asdict(),
        }

    def _product_availability_result(self, product: Product, requested_quantity: int):
        """The reservation-aware availability result, or None when stock does not gate.

        THE cart-side chokepoint for "does stock constrain this line?" -- every
        cart surface must ask through here, including the read-only summary,
        or the marking-code rule below is silently skipped on that surface.

        None means nothing here caps the purchase: either the product is not
        inventory-tracked, or its stock is its marking-code pool, which gates only
        orders that will consume a code. The cart does not know the payment rail,
        so it does not gate; create_order does, once the rail is known.
        """
        # Who owns the number decides (`stock_ownership.stock_owner`): an accessory's availability always gates (its
        # `track_inventory` is never off); a marking-code pool does not gate here; manual stock gates when tracked.
        owner = stock_owner(product)
        if owner == "marking_codes" or (owner == "manual" and not product.track_inventory):
            return None

        return self.inventory_service.check_product_availability(product.id, requested_quantity)

    def _check_product_quantity_availability(
        self,
        product: Product,
        requested_quantity: int,
    ) -> Tuple[bool, str]:
        """Return availability verdict and user-facing error for inventory-tracked products."""
        result = self._product_availability_result(product, requested_quantity)
        if result is None:
            return True, ""

        if result.is_available:
            return True, ""

        if result.reason == "Insufficient stock":
            return (
                False,
                f"Only {result.available_quantity} available (reserved: {result.reserved_quantity}), "
                f"requested {requested_quantity}",
            )
        return False, result.reason or "Unavailable"

    def _ensure_product_quantity_available(self, product: Product, requested_quantity: int) -> None:
        """Raise validation error when requested quantity exceeds reservation-aware availability."""
        is_available, error_message = self._check_product_quantity_availability(product, requested_quantity)
        if not is_available:
            raise ValidationError(
                f"Product {product.id} ({product.name}): {error_message}", error_code=self.STOCK_REFUSAL_CODE
            )

    def _calculate_delivery_fee(self, items_subtotal: float) -> float:
        """The fee the order will be charged: `DeliveryService.order_delivery_fee`, the call `OrderService.price_order`
        charges with, so the quote and the charge cannot disagree. No address is resolved here (the fee is flat and
        reads none), and no customer has a fee rule of their own: the premium override the order never honoured is
        gone."""
        from business_app.services.delivery_service import DeliveryService

        return float(DeliveryService().order_delivery_fee(None, Decimal(str(items_subtotal))))

    def _apply_promo_code(
        self, promo_code: str, cart_total: float, user_id: int
    ) -> Tuple[float, Optional[Dict[str, Any]]]:
        """Apply promotional code and return discount"""
        try:
            promo_details = self.validate_promo_code(promo_code, user_id, cart_total)
            return promo_details["discount_amount"], promo_details
        except ValidationError as e:
            logger.warning(f"Promo code validation failed: {e}")
            return 0.0, None

    def _calculate_campaign_discount(self, campaign: PromotionalCampaign, cart_total: float) -> float:
        """Calculate discount from campaign"""
        if campaign.discount_type == "percentage":
            discount = cart_total * (float(campaign.discount_value) / 100)
        else:  # fixed
            discount = float(campaign.discount_value)

        # Apply max discount limit
        if campaign.max_discount_amount:
            discount = min(discount, float(campaign.max_discount_amount))

        return discount

    def _calculate_loyalty_points_earned(self, final_total: float, user: User) -> int:
        """
        Calculate loyalty points to be earned.

        Uses LoyaltyService.calculate_points_for_purchase() for proper
        program-aware and tier-based point calculation.
        """
        if not user or not user.id:
            return 0

        try:
            from .loyalty_service import LoyaltyService

            loyalty_service = LoyaltyService()
            return loyalty_service.calculate_points_for_purchase(user.id, int(final_total))
        except Exception as e:
            logger.warning(f"Failed to calculate loyalty points for user {user.id}: {e}")
            # Degraded estimate when the service is unavailable: the loyalty model's default
            # earn rate (UZS per point), the same fallback the service uses with no program.
            # Tier multiplier is not applied in the degraded path.
            from business_app.models.loyalty import DEFAULT_UZS_PER_POINT

            return max(0, int(final_total / DEFAULT_UZS_PER_POINT))


# Singleton instance
_cart_service = None


def get_cart_service() -> CartService:
    """Get or create CartService singleton instance"""
    global _cart_service
    if _cart_service is None:
        _cart_service = CartService()
    return _cart_service


# Export
__all__ = ["CartService", "get_cart_service"]
