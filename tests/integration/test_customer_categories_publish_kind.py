"""What the customer's category list publishes (spec 2026-11-18 §6.9; Task 31 amendment).

`GET /api/v1/products/categories` is what the customer bot's Products menu reads. It publishes each category's `kind`
and whether it holds an active product, so the bot draws the accessories row and decides nothing. A product's
`category` carries `kind` too: the quantity screen reads it. The list is cached for five minutes, so a product being
activated, deactivated or moved, and a category being created or changed, clear it at commit.

Driven through the routes the bot and the admin pages call, with the bodies they send.
"""

from decimal import Decimal
from unittest.mock import create_autospec

import pytest
from sqlalchemy import event

from business_app import db as _db
from business_app.models.product import Product, ProductCategory
from shared.enums import ProductCategoryKind
from tests.integration._van_stock_helpers import make_accessory
from tests.integration.category_row_builders import (
    CUSTOMER_CATEGORY_KEYS,
    PRODUCT_CATEGORY_KEYS,
    customer_category_row,
    product_category,
)

pytestmark = pytest.mark.integration

CATEGORIES = "/api/v1/products/categories"
PRODUCT = "/api/v1/products/{}"
ADMIN_PRODUCT = "/api/v1/admin/products/{}"
ADMIN_CATEGORY = "/api/v1/admin/categories/{}"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


def _water_with_product(db, sample_category):
    """Setup-only: an active 18.9 L in the water category."""
    product = Product(
        name="Suv 18.9 L", category_id=sample_category.id, size="19L", base_price=Decimal("20000.00"), is_active=True
    )
    db.session.add(product)
    db.session.commit()
    return product


def _accessory_with_inactive_only(db):
    """Setup-only: an accessory category whose only product is switched off."""
    category = ProductCategory(name="Eski aksessuarlar", kind=ProductCategoryKind.ACCESSORY.value, is_active=True)
    db.session.add(category)
    db.session.flush()
    db.session.add(
        Product(name="Eski dastak", category_id=category.id, base_price=Decimal("15000.00"), is_active=False)
    )
    db.session.commit()
    return category


def _rows(client):
    response = client.get(CATEGORIES)
    assert response.status_code == 200, response.get_data(as_text=True)
    return {row["id"]: row for row in response.get_json()["data"]["categories"]}


def test_each_category_publishes_its_kind_and_whether_it_holds_an_active_product(client, db, sample_category):
    _water_with_product(db, sample_category)
    pump = make_accessory(db)
    retired = _accessory_with_inactive_only(db)

    rows = _rows(client)

    # The bot's fake backend builds its rows with `customer_category_row`: held to the live keys here.
    assert all(set(row) == CUSTOMER_CATEGORY_KEYS for row in rows.values())
    assert rows[sample_category.id] == customer_category_row(sample_category.id, "Water")
    assert rows[pump.category_id] == customer_category_row(pump.category_id, "Aksessuarlar", kind="accessory")
    assert rows[retired.id] == customer_category_row(
        retired.id, "Eski aksessuarlar", kind="accessory", has_active_products=False
    )


def test_a_products_category_publishes_its_kind(client, db, sample_category):
    water = _water_with_product(db, sample_category)
    pump = make_accessory(db)

    def category_of(product):
        response = client.get(PRODUCT.format(product.id))
        assert response.status_code == 200, response.get_data(as_text=True)
        return response.get_json()["data"]["product"]["category"]

    # Only the list says whether a category holds products; a product's own category does not.
    assert set(category_of(pump)) == PRODUCT_CATEGORY_KEYS
    assert category_of(water) == product_category(sample_category.id, "Water")
    assert category_of(pump) == product_category(pump.category_id, "Aksessuarlar", kind="accessory")


def test_the_list_answers_in_one_products_statement_however_many_categories(client, db, sample_category):
    _water_with_product(db, sample_category)
    for number in range(4):
        make_accessory(db, name=f"Nasos {number}")
    _accessory_with_inactive_only(db)

    statements = []

    def record(_conn, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(_db.engine, "before_cursor_execute", record)
    try:
        rows = _rows(client)
    finally:
        event.remove(_db.engine, "before_cursor_execute", record)

    assert len(rows) == 6
    assert len([s for s in statements if "products.is_active" in s]) == 1


def test_switching_the_only_product_off_and_on_reaches_the_cached_list_at_once(client, db, admin_claim_headers):
    pump = make_accessory(db)
    assert _rows(client)[pump.category_id]["has_active_products"] is True  # now cached

    # The Products page's Delete (a soft delete).
    assert client.delete(ADMIN_PRODUCT.format(pump.id), headers=admin_claim_headers).status_code == 200
    assert _rows(client)[pump.category_id]["has_active_products"] is False

    # The Products page's edit form, switching it back on.
    response = client.put(ADMIN_PRODUCT.format(pump.id), json={"status": "active"}, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    assert _rows(client)[pump.category_id]["has_active_products"] is True


def test_a_category_kind_change_reaches_the_cached_list_at_once(client, db, admin_claim_headers):
    empty = ProductCategory(name="Yangi turkum", is_active=True)
    db.session.add(empty)
    db.session.commit()
    assert _rows(client)[empty.id]["kind"] == "water"  # now cached

    response = client.put(ADMIN_CATEGORY.format(empty.id), json={"kind": "accessory"}, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_data(as_text=True)

    assert _rows(client)[empty.id]["kind"] == "accessory"


def test_a_stock_change_leaves_the_cached_list_alone(app, client, db, sample_category, monkeypatch):
    """Only what the list says clears it: a stock write (every order decrements one) is not a reason."""
    product = _water_with_product(db, sample_category)
    _rows(client)

    from business_app.utils import category_cache_dispatch

    clear = create_autospec(category_cache_dispatch.clear_cached_category_lists)
    monkeypatch.setattr(category_cache_dispatch, "clear_cached_category_lists", clear)
    product.stock_quantity = 7
    db.session.commit()
    clear.assert_not_called()

    product.is_active = False
    db.session.commit()
    clear.assert_called_once_with()
