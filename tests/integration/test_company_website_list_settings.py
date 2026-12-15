"""The website's server-rendered list sizes on the admin Settings page (group `system`, section `website`, beside the
browser-read sizes: owner decision 37; spec 2026-12-13 §8).

Each test saves the way the admin UI does (`PATCH /api/v1/admin/settings` with an admin token), then opens the real
server-rendered page: the shop (WEB_CATALOGUE_PAGE_SIZE), the blog (WEB_BLOG_PAGE_SIZE) and the customer's account
dashboard (WEB_ACCOUNT_RECENT_ORDERS, WEB_ACCOUNT_ACTIVE_SUBSCRIPTIONS). Mocked: only the Celery publish and the
customer notification of a new subscription (external I/O). With no saved rows every page lists what it did before.
"""

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from business_app.models.product import Product
from shared.settings import get_setting
from tests.integration.public_page_builders import get_page, jsonld
from tests.integration.test_admin_settings_api import _client
from tests.integration.test_web_cabinet_frame import _get, _orders, cabinet_copy  # noqa: F401  (fixture)
from tests.integration.test_web_content_blog_loyalty import _post
from tests.integration.test_web_subscription_builder_contract import (  # noqa: F401  (fixtures)
    FIXTURE,
    _body,
    _no_external_io,
    every_day_slot,
)

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"


def _saved(app, admin, changes):
    response = _client(app).patch(SETTINGS, json={"changes": changes}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _reset(app, admin, keys):
    response = _client(app).post(RESET, json={"keys": keys}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def test_zero_rows_keep_todays_list_sizes(app):
    assert {
        key: get_setting(key)
        for key in (
            "WEB_CATALOGUE_PAGE_SIZE",
            "WEB_BLOG_PAGE_SIZE",
            "WEB_ACCOUNT_RECENT_ORDERS",
            "WEB_ACCOUNT_ACTIVE_SUBSCRIPTIONS",
        )
    } == {
        "WEB_CATALOGUE_PAGE_SIZE": 12,
        "WEB_BLOG_PAGE_SIZE": 9,
        "WEB_ACCOUNT_RECENT_ORDERS": 5,
        "WEB_ACCOUNT_ACTIVE_SUBSCRIPTIONS": 3,
    }


SERVER_LIST_KEYS = (
    "WEB_CATALOGUE_PAGE_SIZE",
    "WEB_BLOG_PAGE_SIZE",
    "WEB_ACCOUNT_RECENT_ORDERS",
    "WEB_ACCOUNT_ACTIVE_SUBSCRIPTIONS",
)


def test_the_list_sizes_sit_with_the_other_website_sizes_and_never_reach_the_browser(app, db, admin_claim_headers):
    """Owner decision 37: the page lists them under System > Website; a page's data island (`AE.settings`) still
    carries only the sizes the website's scripts read."""
    response = _client(app).get(SETTINGS, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    rows = {row["key"]: row for row in response.get_json()["data"]["settings"]}
    assert {key: (rows[key]["group"], rows[key]["section"]) for key in SERVER_LIST_KEYS} == {
        key: ("system", "website") for key in SERVER_LIST_KEYS
    }
    assert rows["WEB_ORDERS_PAGE_SIZE"]["section"] == "website"  # the browser-read sizes' section

    page = get_page(app, "/about", "en")
    island = json.loads(page.select_one("script#base-page-data").string)["settings"]
    assert "WEB_ORDERS_PAGE_SIZE" in island
    assert not set(SERVER_LIST_KEYS) & set(island)


def test_a_list_size_past_fifty_is_refused(app, db, admin_claim_headers):
    response = _client(app).patch(SETTINGS, json={"changes": {"WEB_BLOG_PAGE_SIZE": 51}}, headers=admin_claim_headers)
    assert response.status_code == 400, response.get_data(as_text=True)
    assert "WEB_BLOG_PAGE_SIZE" in response.get_json()["data"]["errors"]
    assert get_setting("WEB_BLOG_PAGE_SIZE") == 9


# ── The shop ──────────────────────────────────────────────────────────────


def _shop_ids(app, path="/shop"):
    soup = get_page(app, path, "en")
    return [int(b["data-product-id"]) for b in soup.select('.product-grid [data-action="add-to-cart-shop"]')]


def test_the_shop_pages_by_the_saved_size(app, db, admin_claim_headers, sample_product):
    second = Product(
        name="Pure Water 10L",
        category_id=sample_product.category_id,
        size="10L",
        volume=10.0,
        volume_unit="L",
        base_price=Decimal("12000.00"),
        stock_quantity=100,
        is_active=True,
        created_at=datetime.now(UTC),
    )
    db.session.add(second)
    db.session.commit()
    both = _shop_ids(app)
    assert sorted(both) == sorted([sample_product.id, second.id])  # today's 12 fit both on one page

    _saved(app, admin_claim_headers, {"WEB_CATALOGUE_PAGE_SIZE": 1})
    assert _shop_ids(app) == both[:1]
    assert _shop_ids(app, "/shop?page=2") == both[1:]
    # A search that found nothing shows one page of water under the empty state.
    soup = get_page(app, "/shop?search=zzzz-nothing", "en")
    assert len(soup.select('[data-action="add-to-cart-shop"]')) == 1

    _reset(app, admin_claim_headers, ["WEB_CATALOGUE_PAGE_SIZE"])
    assert _shop_ids(app) == both


# ── The blog ──────────────────────────────────────────────────────────────


def _blog_count(app, path="/blog"):
    (item_list,) = jsonld(get_page(app, path, "en"), "ItemList")
    return item_list["numberOfItems"]


def test_the_blog_pages_by_the_saved_size(app, db, admin_claim_headers):
    for days_ago, title in enumerate(("Office water", "Bottle choice", "Minerals"), start=1):
        _post(db, title, days_ago=days_ago)
    assert _blog_count(app) == 3  # today's 9 fit all three on one page

    _saved(app, admin_claim_headers, {"WEB_BLOG_PAGE_SIZE": 2})
    assert _blog_count(app) == 2
    assert _blog_count(app, "/blog?page=2") == 1
    assert app.test_client().get("/blog?page=3&lang=en", follow_redirects=True).status_code == 404


# ── The account dashboard ─────────────────────────────────────────────────


def test_the_dashboard_lists_the_saved_number_of_newest_orders(app, db, admin_claim_headers, sample_user,
                                                               cabinet_copy):  # noqa: F811
    orders = _orders(db, sample_user, 7)
    newest_first = [order.id for order in reversed(orders)]

    def listed():
        soup, _ = _get(app, db, sample_user, "/my-account", "en")
        rows = soup.select('.recent-orders-section [data-action="show-order"]')
        return [int(row["data-order-id"]) for row in rows], soup.select_one("#totalOrdersCount").get_text(strip=True)

    assert listed() == (newest_first[:5], "7")

    _saved(app, admin_claim_headers, {"WEB_ACCOUNT_RECENT_ORDERS": 2})
    assert listed() == (newest_first[:2], "7")  # the count stays every order


def test_the_dashboard_lists_the_saved_number_of_active_subscriptions(
    app, client, db, admin_claim_headers, auth_headers, user_address, sample_product, every_day_slot,  # noqa: F811
    sample_user, cabinet_copy,  # noqa: F811
):
    for case in FIXTURE["cases"][:2]:
        body = _body(case, address=user_address, slot=every_day_slot, product=sample_product)
        created = client.post("/api/v1/subscriptions/", headers=auth_headers, json=body)
        assert created.status_code == 201, created.get_data(as_text=True)

    def listed():
        soup, _ = _get(app, db, sample_user, "/my-account", "en")
        rows = soup.select(".active-subscriptions-section a.ae-srow")
        tile = soup.select_one('a.ae-dash__stat[href="/my-subscriptions"] .ae-stat__value').get_text(strip=True)
        return len(rows), tile

    assert listed() == (2, "2")

    _saved(app, admin_claim_headers, {"WEB_ACCOUNT_ACTIVE_SUBSCRIPTIONS": 1})
    assert listed() == (1, "2")  # the count stays every active subscription
