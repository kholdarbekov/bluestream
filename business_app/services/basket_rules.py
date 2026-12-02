"""The basket payment rule (spec 2026-11-18 §6.1): a basket whose PAID lines include a cash-only product may only
use a method for which `is_cod_rail` is true; free reward lines are ignored.

The one place that rule lives. Every menu narrows through `filter_menu_for_basket` (through `filter_menu_for_items`
when it holds the raw basket) and every write path refuses through `assert_method_allowed_for_basket`. The rail
test is `shared.payment_methods.is_cod_rail`, never restated here. Everything above `filter_menu_for_items` is pure,
except that `paid_products` (and `paid_lines_with_products`) looks up the product of a priced line that names only
`product_id`; `filter_menu_for_items` reads the basket's products. `LoyaltyService.tier_discount_basis` reads the paid
lines through `paid_lines_with_products` too."""

from collections.abc import Mapping
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from business_app.models.order import is_free_reward_item
from business_app.models.product import Product
from business_app.utils.exceptions import ValidationError
from business_app.utils.translations import get_translation
from shared.payment_methods import is_cod_rail

# §6.27 row 1: perk-toned, names no reason. The customer never reads "cash only".
_REFUSAL_KEY = "api.orders.error.payment_method_not_offered_for_items"


def _is_free_reward(line: Any) -> bool:
    """A priced line dict carries `is_reward_item`; an `OrderItem` row answers through `is_free_reward_item`."""
    if isinstance(line, Mapping):
        return bool(line.get("is_reward_item"))
    return is_free_reward_item(line)


def _product_of(line: Any) -> Optional[Product]:
    """A line's product. A priced line dict that names only `product_id` (as `OrderService.price_order` and
    `StaffService.price_phone_order` build them) is looked up the way the pricing looked it up."""
    if isinstance(line, Mapping):
        return line["product"] if "product" in line else Product.query.get(line["product_id"])
    return getattr(line, "product", None)


def paid_lines_with_products(lines: Iterable[Any]) -> List[Tuple[Any, Product]]:
    """`(line, product)` for every line the customer pays for: free reward lines are left out."""
    return [
        (line, product) for line in lines if not _is_free_reward(line) and (product := _product_of(line)) is not None
    ]


def paid_products(lines: Iterable[Any]) -> List[Product]:
    """The products the customer pays for: every line's product except free reward lines."""
    return [product for _line, product in paid_lines_with_products(lines)]


def cash_only_products(products: Iterable[Product]) -> List[Product]:
    """The products that put the basket on the cash rail: the ones the office names when a write is refused."""
    return [product for product in products if product.cash_only]


def basket_requires_cod_rail(products: Iterable[Product]) -> bool:
    """Any cash-only product makes the whole basket cash-rail only (§6.2)."""
    return bool(cash_only_products(products))


def method_allowed_for_basket(method: Any, products: Sequence[Product]) -> bool:
    return is_cod_rail(method) or not basket_requires_cod_rail(products)


def filter_menu_for_basket(
    menu: List[Dict[str, Any]], products: Sequence[Product]
) -> Tuple[List[Dict[str, Any]], bool]:
    """The menu entries (`{"method": ...}`) the basket may use, and `basket_restricted`: True when the basket took
    at least one method off. Staff screens read it to blame an empty menu on the basket (`no_rails_basket`);
    customer surfaces never publish it."""
    allowed = [entry for entry in menu if method_allowed_for_basket(entry["method"], products)]
    return allowed, len(allowed) < len(menu)


def assert_method_allowed_for_basket(method: Any, products: Sequence[Product]) -> None:
    """The write guard: refuse a method the basket's menu would not offer."""
    if not method_allowed_for_basket(method, products):
        raise ValidationError(get_translation(_REFUSAL_KEY), error_code="PAYMENT_METHOD_NOT_OFFERED_FOR_ITEMS")


def filter_menu_for_items(
    menu: List[Dict[str, Any]], items: Optional[List[Dict[str, Any]]]
) -> Tuple[List[Dict[str, Any]], bool]:
    """`filter_menu_for_basket` over a raw basket, `[{product_id, quantity, is_reward_item?}]` as the client posts
    it (`parse_basket_items_query`). No basket (None or empty) is today's menu, unrestricted."""
    if not items:
        return menu, False
    ids = {item["product_id"] for item in items}
    by_id = {product.id: product for product in Product.query.filter(Product.id.in_(ids)).all()}
    lines = [
        {"product": by_id.get(item["product_id"]), "is_reward_item": item.get("is_reward_item", False)}
        for item in items
    ]
    return filter_menu_for_basket(menu, paid_products(lines))
