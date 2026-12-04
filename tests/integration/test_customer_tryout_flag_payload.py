"""The try-out flag a customer reads (`is_tryout_eligible`) is the one a customer may use: `Product.tryout_eligible`.

Water publishes its switch; an accessory is never a try-out. Both customer payloads, the product page
(`GET /api/v1/products/<id>`, `serialize_product`) and the model dict (`Product.to_dict`), publish the same answer.
"""

from decimal import Decimal

import pytest

from business_app.models.product import Product
from tests.integration._van_stock_helpers import make_accessory

pytestmark = pytest.mark.integration


def _water(db, category, name, *, tryout):
    product = Product(
        name=name,
        category_id=category.id,
        size="19L",
        base_price=Decimal("15000.00"),
        is_tryout_eligible=tryout,
        is_active=True,
    )
    db.session.add(product)
    db.session.commit()
    return product


@pytest.fixture
def three_products(db, sample_category):
    """(product, the flag a customer must read): water with the flag on, water with it off, an accessory."""
    return [
        (_water(db, sample_category, "Try-out water", tryout=True), True),
        (_water(db, sample_category, "Plain water", tryout=False), False),
        (make_accessory(db, tryout=False), False),
    ]


def test_the_product_page_publishes_the_tryout_flag_a_customer_may_use(client, three_products):
    for product, expected in three_products:
        response = client.get(f"/api/v1/products/{product.id}")

        assert response.status_code == 200, response.get_json()
        assert response.get_json()["data"]["product"]["inventory"]["is_tryout_eligible"] is expected, product.name


def test_the_model_dict_publishes_the_same_flag(three_products):
    for product, expected in three_products:
        assert product.to_dict()["is_tryout_eligible"] is expected, product.name
