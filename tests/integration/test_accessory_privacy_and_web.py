"""Accessories on the customer surfaces (spec 2026-11-18 §6.11, §6.6, §6.28 "Privacy").

- No customer surface carries an internal setting: `cash_only`, `suggest_at_checkout`, "Alert at" (`min_stock_level`,
  for water too), the van or its driver. Checked on the bodies a customer's client reads, with a pump in the cart, on a
  loaded van whose trip is open.
- The public facts stay about drinking water: the offer facts, the price range, the home hero and the ProductGroup,
  `llms.txt` and both feeds are byte-identical with a pump on sale.
- `/shop` lists the water, then the accessories under their own heading (`public_accessory_facts`, the one accessory
  list on public surfaces), each priced live and marked out of stock from the published availability.
- An accessory's own page caps its stepper at the published sellable figure.
- The admin product payload keeps every internal field and gains the published answers its forms read.

Every page is fetched the way a visitor or a client fetches it; setup-only rows are marked.
"""

import json
import re

import pytest
from bs4 import BeautifulSoup

from business_app.models.translation import Translation
from scripts.seed_web_ui_shop_translations import CATEGORY as SHOP_CATEGORY
from scripts.seed_web_ui_shop_translations import TRANSLATIONS as SHOP
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures are used by name)
    held_open,
    make_accessory,
    make_van,
    pump,
    put_on_van,
    receipt,
    trip_on_van,
)
from tests.integration.price_courtesy_builders import person
from tests.integration.public_page_builders import flat, jsonld, offer_skus, seed_copy  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import trip_driver

pytestmark = pytest.mark.integration

LANGS = ("uz", "ru", "en")
DRIVER_NAME = "Zafarbek"
# Field names plus the test van's and driver's own values: a bare "van" already occurs in every page
# (`aria-relevant`, templates/frontend/base.html), so a substring check on "van"/"driver" fails on today's HTML.
INTERNAL = (
    "cash_only",
    "suggest_at_checkout",
    "min_stock_level",
    "max_stock_level",
    "vehicle_id",
    "accountable_driver",
    "Damas",
    "01A123BC",
    DRIVER_NAME,
)
CUSTOMER_SURFACES = (
    "/api/v1/cart/",
    "/api/v1/products/",
    "/shop",
    "/api/public/products.json",
    "/feeds/google-products.xml",
    "/llms.txt",
)


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies and the session language."""
    return app.test_client()


@pytest.fixture
def shop_copy(app, db):
    """The storefront rows the backend seed ships (landing.*, the money labels) plus the shop group's own rows."""
    seed_copy(db, ("landing.", "web.display_labels"))
    for language, rows in SHOP.items():
        for key, value in rows.items():
            db.session.add(Translation(key=key, language=language, value=value, category=SHOP_CATEGORY, is_active=True))
    db.session.commit()
    app.jinja_env.cache.clear()


def _get(client, url, lang="uz", headers=None):
    """`url` as a client reads it; a page in `lang` (`?lang=` stores it in the session and redirects)."""
    separator = "&" if "?" in url else "?"
    response = client.get(f"{url}{separator}lang={lang}", headers=headers or {}, follow_redirects=True)
    assert response.status_code == 200, response.get_data(as_text=True)[:400]
    return response.get_data(as_text=True)


def _soup(client, url, lang="uz"):
    return BeautifulSoup(_get(client, url, lang), "html.parser")


def _on_sale(db, pump, client, manager_claim_headers, n=3):
    """The pump received into the warehouse, `n` units: what is left to sell."""
    assert receipt(client, manager_claim_headers, pump.id, n).status_code == 201


# --- Privacy ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("url", CUSTOMER_SURFACES)
def test_no_customer_surface_carries_internal_settings(url, app, db, client, offer_skus, shop_copy, pump):
    for water in (offer_skus.p19, offer_skus.p10):
        water.min_stock_level = 7  # every water product has an "Alert at" too
    pump.min_stock_level = 5
    pump.suggest_at_checkout = True
    db.session.commit()
    # SETUP ONLY: the pump on a loaded van whose trip is open, with a named driver.
    driver = trip_driver(db, DRIVER_NAME, telegram_id="910000777")
    van = make_van(db)
    trip_on_van(db, driver, van)
    put_on_van(db, van, pump, 3)
    customer = person(app, db, "+998935550301")
    added = client.post("/api/v1/cart/items", json={"product_id": pump.id, "quantity": 1}, headers=customer.headers)
    assert added.status_code == 200, added.get_json()
    cart = client.get("/api/v1/cart/", headers=customer.headers).get_json()["data"]["cart"]
    assert [line["product_id"] for line in cart["cart_items"]] == [pump.id]

    body = _get(client, url, headers=customer.headers)

    assert [word for word in INTERNAL if word in body] == []


def test_the_products_api_publishes_no_alert_at_for_water_either(app, db, client, offer_skus):
    offer_skus.p19.min_stock_level = 7
    db.session.commit()

    items = client.get("/api/v1/products/", query_string={"per_page": 100}).get_json()["data"]["items"]
    item = next(entry for entry in items if entry["id"] == offer_skus.p19.id)

    assert "min_stock_level" not in item["inventory"]
    # The answers a client reads are still there.
    assert (item["inventory"]["is_in_stock"], item["inventory"]["stock_quantity"]) == (True, 100)


def test_customer_product_payloads_carry_no_max_stock_level(app, db, client, offer_skus, pump):
    """The single page and the list, water and an accessory: "Stock up to" is an internal setting (owner-decisions O17)."""
    pump.max_stock_level = 40
    offer_skus.p19.max_stock_level = 800
    db.session.commit()

    listed = client.get("/api/v1/products/", query_string={"per_page": 100}).get_json()["data"]["items"]
    assert {pump.id, offer_skus.p19.id} <= {entry["id"] for entry in listed}
    assert [entry["id"] for entry in listed if "max_stock_level" in entry or "max_stock_level" in entry["inventory"]] == []
    for product in (offer_skus.p19, pump):
        single = client.get(f"/api/v1/products/{product.id}")
        assert single.status_code == 200, single.get_json()
        assert "max_stock_level" not in single.get_data(as_text=True)


# --- The public facts stay about drinking water ---------------------------------------------------------------------


def _water_snapshot(app, client):
    """Every public fact about the water, as published: the offer facts, the price range, the home page's hero and
    JSON-LD, the shop's JSON-LD, `llms.txt` and both feeds."""
    from business_app.services.public_offer_service import get_public_offer_facts, public_price_range

    with app.test_request_context():
        facts = json.dumps(get_public_offer_facts(), default=str, sort_keys=True)
        price_range = public_price_range()
    snapshot = {"facts": facts, "price_range": price_range}
    for lang in LANGS:
        home = _soup(client, "/", lang)
        shop = _soup(client, "/shop", lang)
        snapshot[f"hero:{lang}"] = str(home.select_one(".ae-home-hero"))
        snapshot[f"home-cards:{lang}"] = [b["data-product-id"] for b in home.select("[data-product-id]")]
        snapshot[f"home-jsonld:{lang}"] = [s.string for s in home.select('script[type="application/ld+json"]')]
        snapshot[f"shop-jsonld:{lang}"] = [s.string for s in shop.select('script[type="application/ld+json"]')]
        snapshot[f"product-group:{lang}"] = jsonld(home, "ProductGroup")
    snapshot["llms"] = client.get("/llms.txt").get_data(as_text=True)
    feed = client.get("/api/public/products.json").get_json()
    feed.pop("lastUpdated")  # the instant the feed was served, not a fact
    snapshot["products.json"] = feed
    snapshot["feed"] = client.get("/feeds/google-products.xml").get_data(as_text=True)
    return snapshot


def test_water_facts_hero_and_product_group_are_unchanged_with_a_pump(
    app, db, client, offer_skus, shop_copy, manager_claim_headers
):
    before = _water_snapshot(app, client)
    assert before["product-group:en"], "the ProductGroup must be published for the snapshot to mean anything"

    pump = make_accessory(db, suggest=True)
    pump.is_featured = True  # even a featured accessory stays off the home page
    db.session.commit()
    _on_sale(db, pump, client, manager_claim_headers)

    after = _water_snapshot(app, client)

    assert [name for name in before if after[name] != before[name]] == []
    assert pump.name not in after["llms"] and pump.name not in after["feed"]


def test_llms_txt_says_what_is_sold_is_drinking_water(app, db, client, offer_skus):
    body = client.get("/llms.txt").get_data(as_text=True)

    assert "We sell drinking water in two bottle sizes" in body.splitlines()[2]
    feed_line = next(line for line in body.splitlines() if "/api/public/products.json" in line)
    assert "our drinking-water products" in feed_line


# --- /shop -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("lang", LANGS)
def test_the_shop_lists_accessories_after_water(
    app, db, client, offer_skus, shop_copy, pump, manager_claim_headers, lang
):
    from business_app.services.public_offer_service import public_accessory_facts

    _on_sale(db, pump, client, manager_claim_headers)

    soup = _soup(client, "/shop", lang)

    buttons = soup.select('[data-action="add-to-cart-shop"]')
    assert [int(b["data-product-id"]) for b in buttons] == [offer_skus.p19.id, offer_skus.p10.id, pump.id]
    heading = soup.select_one("#shop-accessories-title")
    assert flat(heading.get_text(" ")) == SHOP[lang]["web.shop.accessories_heading"]
    # Document order: every water card, then the heading, then the accessory cards.
    order = [el for el in soup.find_all(True) if el is heading or el in buttons]
    assert order == [buttons[0], buttons[1], heading, buttons[2]]
    # The accessory card prints the live price the facts publish, and the shop's ItemList stays the water list.
    with app.test_request_context():
        [facts] = public_accessory_facts()
    card = buttons[2].find_parent("article")
    assert flat(facts["price_text"][lang]) in flat(card.get_text(" "))
    assert buttons[2].get("disabled") is None
    (item_list,) = jsonld(soup, "ItemList")
    assert item_list["numberOfItems"] == 2


def test_public_accessory_facts_are_the_accessories_on_sale_and_read_what_is_left_to_sell(
    app, db, client, offer_skus, pump, manager_claim_headers
):
    from business_app.services.public_offer_service import public_accessory_facts

    _on_sale(db, pump, client, manager_claim_headers, n=1)
    with app.test_request_context():
        [facts] = public_accessory_facts()
    assert (facts["product_id"], facts["name"]["uz"], facts["price"], facts["available"]) == (
        pump.id,
        pump.name,
        pump.catalogue_unit_price,
        True,
    )

    held_open(db, pump, 1)  # the last unit is promised: nothing left to sell
    with app.test_request_context():
        [facts] = public_accessory_facts()
    assert facts["available"] is False


def test_a_sold_out_accessory_is_marked_on_the_shop_and_cannot_be_added(
    app, db, client, offer_skus, shop_copy, pump, manager_claim_headers
):
    _on_sale(db, pump, client, manager_claim_headers, n=1)
    held_open(db, pump, 1)

    soup = _soup(client, "/shop", "en")

    button = soup.select_one(f'[data-action="add-to-cart-shop"][data-product-id="{pump.id}"]')
    assert button.has_attr("disabled")
    assert SHOP["en"]["web.shop.stock_out"] in flat(button.find_parent("article").get_text(" "))


def test_the_accessories_category_lists_the_accessories_with_no_empty_state(
    app, db, client, offer_skus, shop_copy, pump, manager_claim_headers
):
    _on_sale(db, pump, client, manager_claim_headers)

    soup = _soup(client, f"/shop?category={pump.category_id}", "en")

    assert [int(b["data-product-id"]) for b in soup.select('[data-action="add-to-cart-shop"]')] == [pump.id]
    assert SHOP["en"]["web.shop.no_products"] not in flat(soup.get_text(" "))


def test_a_search_finds_an_accessory_by_its_name(app, db, client, offer_skus, shop_copy, pump, manager_claim_headers):
    _on_sale(db, pump, client, manager_claim_headers)

    soup = _soup(client, "/shop?search=nasosi", "en")

    assert [int(b["data-product-id"]) for b in soup.select('[data-action="add-to-cart-shop"]')] == [pump.id]
    # "Found: N" counts every hit the page lists, the accessory too (one count, from the route), and the search can
    # be cleared.
    count = soup.select_one(".shop-catalog__search-count").get_text(strip=True)
    assert count == SHOP["en"]["web.shop.search_count"].replace("{n}", "1")
    assert soup.select_one(".shop-catalog__search a.ae-link") is not None


# --- The accessory's own page ----------------------------------------------------------------------------------------


def _max_qty(html):
    return int(re.search(r'data-max-qty="(\d+)"', html).group(1))


def test_the_product_page_caps_at_the_published_sellable(
    app, db, client, offer_skus, shop_copy, pump, manager_claim_headers
):
    _on_sale(db, pump, client, manager_claim_headers, n=3)
    held_open(db, pump, 1)
    listed = client.get(f"/api/v1/products/{pump.id}").get_json()["data"]["product"]["inventory"]["stock_quantity"]

    html = _get(client, f"/product/{pump.id}", "en")

    assert _max_qty(html) == listed == 2
    soup = BeautifulSoup(html, "html.parser")
    (product_schema,) = jsonld(soup, "Product")
    assert product_schema["offers"]["availability"] == "https://schema.org/InStock"
    assert product_schema["offers"]["price"] == int(pump.catalogue_unit_price)
    assert not soup.select_one('[data-action="add-to-cart-qty"]').has_attr("disabled")
    assert [word for word in INTERNAL if word in html] == []

    held_open(db, pump, 2)
    soup = _soup(client, f"/product/{pump.id}", "en")
    assert soup.select_one('[data-action="add-to-cart-qty"]').has_attr("disabled")
    (product_schema,) = jsonld(soup, "Product")
    assert product_schema["offers"]["availability"] == "https://schema.org/OutOfStock"


def test_an_accessory_page_shows_its_offer_facts(app, db, client, offer_skus, shop_copy, pump):
    from business_app.services.public_offer_service import price_sentence, product_offer_facts

    soup = _soup(client, f"/product/{pump.id}", "en")

    (block,) = soup.select("[data-offer-facts]")
    assert [li["data-offer-product"] for li in block.select("[data-offer-product]")] == [str(pump.id)]
    expected = price_sentence(product_offer_facts(pump), "en")
    assert flat(block.select_one("[data-offer-line=price]").get_text()) == flat(expected)

    # A water page keeps the water facts only: no accessory in its block.
    water = _soup(client, f"/product/{offer_skus.p19.id}", "en")
    assert str(pump.id) not in [li["data-offer-product"] for li in water.select("[data-offer-product]")]
    assert str(offer_skus.p19.id) in [li["data-offer-product"] for li in water.select("[data-offer-product]")]


# --- Admin keeps every field -----------------------------------------------------------------------------------------


def test_the_admin_product_payload_keeps_the_internal_fields_and_the_published_answers(
    app, db, client, pump, admin_claim_headers
):
    pump.min_stock_level = 5
    pump.max_stock_level = 40
    pump.suggest_at_checkout = True
    db.session.commit()

    response = client.get("/api/v1/admin/products", query_string={"per_page": 100}, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_json()
    row = next(item for item in response.get_json()["data"]["items"] if item["id"] == pump.id)

    assert {
        key: row[key]
        for key in (
            "cash_only",
            "suggest_at_checkout",
            "min_stock_level",
            "max_stock_level",
            "is_accessory",
            "is_subscribable",
            "price_change_eligible",
            "click_receipt_risk",
            "stock_editable",
        )
    } == {
        "cash_only": True,
        "suggest_at_checkout": True,
        "min_stock_level": 5,
        "max_stock_level": 40,
        "is_accessory": True,
        "is_subscribable": False,
        "price_change_eligible": False,
        "click_receipt_risk": False,
        "stock_editable": False,
    }
