"""The `items` query every payment-method menu reads (spec 2026-11-18 §6.4): the basket the client will post to create
the order, as `product_id:quantity` pairs, `"12:2,15:1"`. One parser for the customer, operator, admin and sales-agent
menus."""

import re
from typing import Dict, List, Optional

from business_app.models.product import Product
from business_app.utils.exceptions import ValidationError
from shared.settings import get_setting

_PAIR = re.compile(r"^\s*(\d+)\s*:\s*(\d+)\s*$")


def _invalid(reason: str, raw: str) -> ValidationError:
    # Plain English: every client builds `items` from its own lines, so no screen shows this.
    return ValidationError(f"Invalid basket items: {reason}", details={"items": raw}, error_code="BASKET_ITEMS_INVALID")


def parse_basket_items_query(raw: Optional[str]) -> Optional[List[Dict[str, int]]]:
    """`[{product_id, quantity}]`, a product named twice merged by sum, in first-seen order; None (today's menu)
    for an empty or missing query. More pairs than `BASKET_ITEMS_MAX` (Settings page, group Sales and staff), a pair
    that is not two whole numbers, a quantity of 0 or an unknown product is refused (`BASKET_ITEMS_INVALID`, a 400)."""
    if raw is None or not raw.strip():
        return None
    pairs = raw.split(",")
    max_lines = get_setting("BASKET_ITEMS_MAX")
    if len(pairs) > max_lines:
        raise _invalid(f"at most {max_lines} lines", raw)

    merged: Dict[int, int] = {}
    for pair in pairs:
        match = _PAIR.match(pair)
        if not match:
            raise _invalid("each line is product_id:quantity", raw)
        product_id, quantity = int(match.group(1)), int(match.group(2))
        if quantity <= 0:
            raise _invalid("a quantity must be at least 1", raw)
        merged[product_id] = merged.get(product_id, 0) + quantity

    known = {row.id for row in Product.query.with_entities(Product.id).filter(Product.id.in_(merged)).all()}
    if known != set(merged):
        raise _invalid("unknown product", raw)
    return [{"product_id": product_id, "quantity": quantity} for product_id, quantity in merged.items()]
