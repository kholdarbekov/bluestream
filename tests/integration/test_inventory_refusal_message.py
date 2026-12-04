"""The "Inventory check failed" refusal a client sees, pinned byte for byte on both create paths that raise it.

`OrderService._process_order_items` (every `create_order`: the web checkout, the bots, the admin) and
`StaffService._raise_phone_order_refusal` (the operator's phone order) build the same sentence: the prefix, then every
short product as `<name>: <reason>`, joined by "; ". The reason is `InventoryService.check_product_availability`'s
("Insufficient stock" for tracked water at 0 and for an accessory with nothing left to sell).

Driven through the routes the clients call, with the bodies they send. Setup-only rows are marked.
"""

from decimal import Decimal

import pytest

from business_app.models.order import Order
from business_app.models.product import Product
from business_app.utils.local_windows import local_date
from tests.integration._van_stock_helpers import make_accessory
from tests.integration.price_courtesy_builders import person

pytestmark = pytest.mark.integration

ORDERS = "/api/v1/orders/"
PHONE_ORDER = "/api/v1/staff/operator/orders"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


def _water(db, category, name):
    """SETUP ONLY: a tracked water product with nothing in stock."""
    product = Product(
        name=name,
        category_id=category.id,
        size="19L",
        volume=19.0,
        volume_unit="L",
        base_price=Decimal("15000.00"),
        stock_quantity=0,
        min_stock_level=0,
        track_inventory=True,
        is_active=True,
    )
    db.session.add(product)
    db.session.commit()
    return product


def _lines(*products):
    return [{"product_id": product.id, "quantity": 2} for product in products]


def test_a_web_order_short_of_two_products_names_both(client, app, db, sample_category):
    still = _water(db, sample_category, "Still 19L")
    mineral = _water(db, sample_category, "Mineral 19L")
    ali = person(app, db, "+998935550301")

    # checkout.js `orderBody(method)`: the day, an open window, the cart's lines.
    response = client.post(
        ORDERS,
        json={
            "items": _lines(still, mineral),
            "delivery_address_id": ali.address.id,
            "delivery_date": local_date().isoformat(),
            "delivery_window_start": None,
            "delivery_window_end": None,
            "payment_method": "cash",
            "delivery_notes": None,
            "source": "web",
        },
        headers=ali.headers,
    )

    assert response.status_code == 400, response.get_json()
    body = response.get_json()
    # The customer's order routes carry the code as `data.error_code` (`orders._refusal_response`).
    assert body["data"]["error_code"] == "ORDER_STOCK_UNAVAILABLE"
    assert body["message"] == "Inventory check failed: Still 19L: Insufficient stock; Mineral 19L: Insufficient stock"
    assert Order.query.filter_by(user_id=ali.user.id).count() == 0


def test_an_operator_phone_order_short_of_two_products_names_both(client, app, db, operator_auth_headers):
    # Accessories with nothing received: nothing left to sell. Water is never stock-checked on the phone.
    pump = make_accessory(db, name="Qo'l nasosi")
    handle = make_accessory(db, name="Dastak", price=10000)
    ali = person(app, db, "+998935550302")

    # The operator bot's confirm (`staff_bot/handlers/operator/create_order.py`).
    response = client.post(
        PHONE_ORDER,
        json={
            "client_id": ali.user.id,
            "items": [{"product_id": pump.id, "quantity": 1}, {"product_id": handle.id, "quantity": 2}],
            "delivery_address_id": ali.address.id,
            "payment_method": "cash",
            "delivery_notes": None,
        },
        headers=operator_auth_headers,
    )

    assert response.status_code == 400, response.get_json()
    body = response.get_json()
    assert body["error_code"] == "ORDER_STOCK_UNAVAILABLE"
    assert body["message"] == "Inventory check failed: Qo'l nasosi: Insufficient stock; Dastak: Insufficient stock"
    assert body["details"]["products"] == [
        {"product_id": pump.id, "requested": 1, "available": 0},
        {"product_id": handle.id, "requested": 2, "available": 0},
    ]
    assert Order.query.filter_by(user_id=ali.user.id).count() == 0
