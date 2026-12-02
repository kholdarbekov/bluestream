"""Product categories exactly as the customer endpoints send them, for the customer bot's fake backend.

`GET /api/v1/products/categories` answers one `customer_category_row` per active category
(`serialize_customer_category_row`); a product's `category` is `serialize_product_category` (no
`has_active_products`). tests/integration/test_customer_categories_publish_kind.py holds both key sets to the live
routes, so a renamed or dropped key fails there instead of leaving the bot journeys green against a payload the
backend never sends.
"""

CUSTOMER_CATEGORY_KEYS = frozenset({"id", "name", "slug", "icon_url", "parent_id", "kind", "has_active_products"})
PRODUCT_CATEGORY_KEYS = CUSTOMER_CATEGORY_KEYS - {"has_active_products"}


def product_category(category_id: int, name: str, *, kind: str = "water") -> dict:
    """A product's `category`, as `GET /api/v1/products[/<id>]` sends it."""
    return {"id": category_id, "name": name, "slug": None, "icon_url": None, "parent_id": None, "kind": kind}


def customer_category_row(
    category_id: int, name: str, *, kind: str = "water", has_active_products: bool = True
) -> dict:
    """One row of `GET /api/v1/products/categories`."""
    return {**product_category(category_id, name, kind=kind), "has_active_products": has_active_products}
