"""Accessories and availability on the staff order screens (spec 2026-11-18 §6.20, §6.24, §6.26): the operator's
product list and the sales agent's basket.

Both facts are published by the backend and only drawn here: `is_accessory` is the product row's
(`serialize_product`, `serialize_stock_check`), and whether a product can be ordered now is the row's own published
answer (`phone_orderable` on the operator's price list, `is_in_stock` on the agent's stock-check rows).
"""

from typing import Any

from shared.constants import ACCESSORIES_ICON

# The key a handler stamps on a row it hands a keyboard: the backend published this product as not orderable now.
OUT_OF_STOCK_KEY = "out_of_stock"


def accessory_name(name: str, is_accessory: Any) -> str:
    """The product's name as a button shows it: `ACCESSORIES_ICON` before an accessory's, any other unchanged."""
    return f"{ACCESSORIES_ICON} {name}" if is_accessory else name
