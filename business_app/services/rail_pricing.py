"""THE one expression of "the price follows the payment method" for an EXISTING order.

Spec: docs/superpowers/specs/2026-10-09-corporate-contract-dual-pricing-design.md §5.

`quote_order_for_rail` is read-only: what this order would cost on `payment_method`.
`reprice_order_for_rail` applies that quote (line prices, subtotal, tier discount, total), keeps a
delivered grocery order's AMOUNT-mode charge equal to the new total, and writes one audit event.
Every staff or system move of an order's payment method calls `reprice_order_for_rail`
(the customer's own move of a legacy online order onto Click, in `PaymentService.create_payment`,
is not re-priced: Click is charged the online price the order was shown). Every screen that
previews such a change, or must recognise money an earlier method asked for, calls
`quote_order_for_rail`. Import them; never re-derive a line price.

Which lines move:
  * covered now                -> THE contract rule for the method (`contract_price_for_method`);
  * covered when placed, not now -> the live catalogue price (the contract no longer prices it);
  * never covered              -> unchanged (a regular customer's price never depended on the method);
  * loyalty reward line        -> unchanged (a gift at 0 must never be billed);
  * price-change courtesy line -> unchanged: it was sold at the old price, and a contract never prices
    a courtesy line (the courtesy refuses contract-priced lines), so it keeps its charged price and
    its stored split; a contract price written beside the old courtesy pair would be a line no
    formula agrees with.
The subtotal moves by the changed lines only; `delivery_fee` and `discount_amount` stay as stored.
The tier discount is re-quoted by `loyalty_service.tier_discount_for_rail` on the re-priced paid lines that
are not accessories (`LoyaltyService.tier_discount_basis`) and with the order's own channel: a move onto
cash grants it only to the customer's own bot or website order, never to a staff-entered or subscription
one (spec 2026-10-23).
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional, Tuple, Union

from business_app import db
from business_app.models.order import Order
from business_app.utils.audit_logger import AuditEventType, AuditSeverity, audit_logger
from business_app.utils.order_totals import compute_order_total
from shared.enums import PaymentMethod
from shared.payment_methods import canonical_rail

PaymentMethodLike = Union[str, PaymentMethod, None]


@dataclass(frozen=True)
class RailLine:
    order_item_id: int
    product_id: int
    quantity: int
    old_unit_price: Decimal
    new_unit_price: Decimal
    old_total_price: Decimal
    new_total_price: Decimal
    contract_id: Optional[int]
    contract_product_price_id: Optional[int]
    pricing_source: str

    @property
    def changed(self) -> bool:
        return self.new_unit_price != self.old_unit_price or self.new_total_price != self.old_total_price


@dataclass(frozen=True)
class RailQuote:
    payment_method: Any
    lines: Tuple[RailLine, ...]
    previous_subtotal: Decimal
    previous_tier_discount: Decimal
    previous_total: Decimal
    subtotal: Decimal
    tier_discount: Decimal
    total: Decimal

    @property
    def changed(self) -> bool:
        return (
            self.total != self.previous_total
            or self.tier_discount != self.previous_tier_discount
            or any(line.changed for line in self.lines)
        )


def _method_value(method: Any) -> Optional[str]:
    if method is None:
        return None
    return method.value if hasattr(method, "value") else str(method)


ORDER_CONTRACT = object()
"""The default `contract` of the rail quote: the contract the order recorded (`contract_for_order`). Any other value
(a contract, or None) is a what-if: the contract a move to another address would put the order under
(spec 2026-12-07 §5)."""


def quote_order_for_rail(
    order: Order, payment_method: PaymentMethodLike, *, contract: Any = ORDER_CONTRACT
) -> RailQuote:
    """What `order` would cost on `payment_method` under `contract`. Writes nothing."""
    from business_app.services.corporate_contract_service import (
        PRICING_SOURCE_FALLBACK,
        CorporateContractService,
    )
    from business_app.services.loyalty_service import LoyaltyService, tier_discount_for_rail

    service = CorporateContractService()
    if contract is ORDER_CONTRACT:
        contract = service.contract_for_order(order)
    items = sorted(order.order_items, key=lambda line: line.id or 0)
    lines = []
    for item in items:
        quantity = int(item.quantity)
        old_unit = Decimal(str(item.unit_price))
        old_total = Decimal(str(item.total_price))
        unchanged = RailLine(
            order_item_id=item.id,
            product_id=item.product_id,
            quantity=quantity,
            old_unit_price=old_unit,
            new_unit_price=old_unit,
            old_total_price=old_total,
            new_total_price=old_total,
            contract_id=item.contract_id,
            contract_product_price_id=item.contract_product_price_id,
            pricing_source="reward" if item.is_reward_item else PRICING_SOURCE_FALLBACK,
        )
        if item.is_reward_item or item.courtesy_quantity is not None:
            lines.append(unchanged)
            continue

        resolution = service.resolve_contract_pricing_for_product(
            item.product_id,
            Decimal(str(item.product.calculate_price(quantity=quantity))),
            contract=contract,
            payment_method=payment_method,
        )
        row = resolution["contract_price_row"]
        if row is None and item.contract_product_price_id is None:
            lines.append(unchanged)
            continue

        new_unit = resolution["unit_price"]
        lines.append(
            RailLine(
                order_item_id=item.id,
                product_id=item.product_id,
                quantity=quantity,
                old_unit_price=old_unit,
                new_unit_price=new_unit,
                old_total_price=old_total,
                new_total_price=new_unit * Decimal(quantity),
                contract_id=row.contract_id if row is not None else None,
                contract_product_price_id=row.id if row is not None else None,
                pricing_source=resolution["pricing_source"],
            )
        )

    previous_subtotal = Decimal(str(order.subtotal or 0))
    previous_tier = Decimal(str(order.tier_discount or 0))
    previous_total = Decimal(str(order.total_amount or 0))
    subtotal = previous_subtotal + sum((line.new_total_price - line.old_total_price for line in lines), Decimal("0.00"))
    discount_amount = Decimal(str(order.discount_amount or 0))
    loyalty_discount = Decimal(str(order.loyalty_discount or 0))
    # The tier's basis is the re-priced lines the customer pays for that are not accessories.
    basis = LoyaltyService.tier_discount_basis(
        {"product": item.product, "is_reward_item": item.is_reward_item, "total_price": line.new_total_price}
        for item, line in zip(items, lines)
    )
    tier_discount = tier_discount_for_rail(
        order,
        basis=basis,
        subtotal=subtotal,
        discount_amount=discount_amount,
        loyalty_discount=loyalty_discount,
        payment_method=payment_method,
    )
    if subtotal == previous_subtotal and tier_discount == previous_tier:
        total = previous_total
    else:
        total = compute_order_total(
            subtotal=subtotal,
            discount_amount=discount_amount,
            delivery_fee=Decimal(str(order.delivery_fee or 0)),
            loyalty_discount=loyalty_discount,
            tier_discount=tier_discount,
        )

    return RailQuote(
        payment_method=canonical_rail(payment_method),
        lines=tuple(lines),
        previous_subtotal=previous_subtotal,
        previous_tier_discount=previous_tier,
        previous_total=previous_total,
        subtotal=subtotal,
        tier_discount=tier_discount,
        total=total,
    )


def reprice_order_for_rail(
    order: Order,
    payment_method: PaymentMethodLike,
    *,
    contract: Any = ORDER_CONTRACT,
    actor_user_id: Optional[int] = None,
    reason: Optional[str] = None,
) -> RailQuote:
    """Apply `quote_order_for_rail` to `order`. Flushes; the caller owns the transaction.

    Writes nothing, and logs nothing, when the quote moves nothing. Callers re-price
    `payment.amount` / `outstanding_amount` themselves, off `order.total_amount`, because each
    method change rebuilds the payment differently.
    """
    quote = quote_order_for_rail(order, payment_method, contract=contract)
    if not quote.changed:
        return quote

    items_by_id = {item.id: item for item in order.order_items}
    for line in quote.lines:
        if not line.changed:
            continue
        item = items_by_id[line.order_item_id]
        item.unit_price = line.new_unit_price
        item.total_price = line.new_total_price
        item.contract_id = line.contract_id
        item.contract_product_price_id = line.contract_product_price_id
    order.subtotal = quote.subtotal
    order.tier_discount = quote.tier_discount
    order.total_amount = quote.total
    db.session.flush()

    from business_app.services.corporate_contract_service import CorporateContractService

    CorporateContractService().true_up_order_charge(order, actor_user_id=actor_user_id, reason=reason)

    audit_logger.log_event(
        event_type=AuditEventType.ORDER_UPDATED,
        action="order_repriced_for_payment_method",
        severity=AuditSeverity.MEDIUM,
        resource_type="order",
        resource_id=str(order.id),
        additional_data={
            "payment_method": _method_value(quote.payment_method),
            "actor_user_id": actor_user_id,
            "reason": reason,
            "previous_subtotal": str(quote.previous_subtotal),
            "subtotal": str(quote.subtotal),
            "previous_total": str(quote.previous_total),
            "total": str(quote.total),
            "lines": [
                {
                    "order_item_id": line.order_item_id,
                    "product_id": line.product_id,
                    "old_unit_price": str(line.old_unit_price),
                    "new_unit_price": str(line.new_unit_price),
                    "pricing_source": line.pricing_source,
                }
                for line in quote.lines
                if line.changed
            ],
        },
    )
    return quote
