"""Owner decision 27: the cached featured and popular product lists are cleared whenever a product is saved, so a
public price is live there too (owner rule: public prices always live), not up to 30 minutes late.

Each test first reads GET /api/v1/products/featured as a visitor (cached by the real Redis response cache), then saves
the way the admin panel does (the product form's PUT, the delete, a bulk action, the stock edit, an inventory
adjustment), then reads again. Nothing is mocked: the cache is the suite's Redis.
"""

from decimal import Decimal

import pytest
import redis

from business_app.models.product import Product
from tests.integration.price_change_builders import bottles

pytestmark = pytest.mark.integration

FEATURED = "/api/v1/products/featured"
POPULAR = "/api/v1/products/popular"


@pytest.fixture
def product_cache(app):
    """The suite's real response cache, with no cached featured or popular list at the start or the end."""
    cache = redis.from_url(app.config["REDIS_URL"])

    def clear():
        for path in (FEATURED, POPULAR):
            for key in cache.keys(f"response:*:{path}*"):
                cache.delete(key)

    clear()
    yield cache
    clear()


@pytest.fixture
def featured_bottle(db):
    world = bottles(db)
    world.p19.is_featured = True
    db.session.commit()
    return world.p19.id


def _featured(app):
    """`{product id: current price}` of the featured list, as a visitor (the website, the bot) reads it."""
    response = app.test_client().get(FEATURED)
    assert response.status_code == 200, response.get_data(as_text=True)
    return {card["id"]: card["pricing"]["current_price"] for card in response.get_json()["data"]["featured_products"]}


def _cached(app, product_cache, product_id):
    """Read the featured list once so it is cached, and prove it is."""
    first = _featured(app)
    assert product_id in first
    assert product_cache.keys(f"response:*:{FEATURED}*"), "the first read was not cached: this test proves nothing"
    return first


def test_a_price_saved_on_the_product_form_shows_in_the_featured_list_at_once(
    app, db, admin_claim_headers, product_cache, featured_bottle
):
    assert _cached(app, product_cache, featured_bottle)[featured_bottle] == 18000.0

    saved = app.test_client().put(
        f"/api/v1/admin/products/{featured_bottle}", json={"price": 19500}, headers=admin_claim_headers
    )
    assert saved.status_code == 200, saved.get_data(as_text=True)

    assert not product_cache.keys(f"response:*:{FEATURED}*")
    assert _featured(app)[featured_bottle] == 19500.0
    assert Product.query.get(featured_bottle).base_price == Decimal("19500.00")


def test_a_product_taken_off_the_shop_leaves_the_featured_list_at_once(
    app, db, admin_claim_headers, product_cache, featured_bottle
):
    _cached(app, product_cache, featured_bottle)

    deleted = app.test_client().delete(f"/api/v1/admin/products/{featured_bottle}", headers=admin_claim_headers)
    assert deleted.status_code == 200, deleted.get_data(as_text=True)

    assert featured_bottle not in _featured(app)


def test_a_bulk_deactivate_leaves_the_featured_list_at_once(
    app, db, admin_claim_headers, product_cache, featured_bottle
):
    _cached(app, product_cache, featured_bottle)

    done = app.test_client().post(
        "/api/v1/admin/bulk-actions",
        json={"action": "deactivate", "target_type": "product", "target_ids": [featured_bottle], "reason": "test"},
        headers=admin_claim_headers,
    )
    assert done.status_code == 200, done.get_data(as_text=True)

    assert featured_bottle not in _featured(app)


def test_a_stock_edit_clears_both_cached_lists(app, db, admin_claim_headers, product_cache, featured_bottle):
    _cached(app, product_cache, featured_bottle)
    assert app.test_client().get(POPULAR).status_code == 200
    assert product_cache.keys(f"response:*:{POPULAR}*")

    saved = app.test_client().put(
        f"/api/v1/admin/products/{featured_bottle}/stock", json={"stock_quantity": 77}, headers=admin_claim_headers
    )
    assert saved.status_code == 200, saved.get_data(as_text=True)

    assert not product_cache.keys(f"response:*:{FEATURED}*")
    assert not product_cache.keys(f"response:*:{POPULAR}*")


def test_an_inventory_adjustment_clears_both_cached_lists(app, db, admin_claim_headers, product_cache, featured_bottle):
    """The admin's other stock edit (POST /admin/inventory/<id>/adjust) clears the lists the same way."""
    _cached(app, product_cache, featured_bottle)
    assert app.test_client().get(POPULAR).status_code == 200
    assert product_cache.keys(f"response:*:{POPULAR}*")

    adjusted = app.test_client().post(
        f"/api/v1/admin/inventory/{featured_bottle}/adjust",
        json={"quantity_change": 5, "operation_type": "restock", "reason": "delivery from the plant"},
        headers=admin_claim_headers,
    )
    assert adjusted.status_code == 200, adjusted.get_data(as_text=True)
    assert db.session.get(Product, featured_bottle).stock_quantity == adjusted.get_json()["data"]["new_stock"]

    assert not product_cache.keys(f"response:*:{FEATURED}*")
    assert not product_cache.keys(f"response:*:{POPULAR}*")
