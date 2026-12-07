"""The one-tap add-on row (spec 2026-11-18 §6.10): one backend rule, asked only by the bot's confirmation render.

`POST /api/v1/orders/cart/estimate` with `add_on: true` answers `add_on: {product_id, name, unit_price}` when every
condition holds, else `add_on: null`; a body without `add_on` (the website's) always gets `null`. ✕ is
`POST /api/v1/cart/add-on/<product_id>/dismiss`, an upsert that hides the product for `ADD_ON_HIDE_DAYS`.

Driven through the routes with the bodies the clients send (the bot's confirm-screen quote, checkout.js's
`estimatePayload`). The dismissal time is set by pinning the one clock (`van_stock_clock`), never by sleeping.
"""

import logging
from datetime import timedelta
from decimal import Decimal

import pytest

from business_app.models.product import Product, ProductOfferDismissal
from business_app.utils.delivery_window import local_now
from shared.business_config import ADD_ON_HIDE_DAYS
from tests.integration._van_stock_helpers import (  # noqa: F401  (`van_stock_clock` is a fixture)
    delivered_with_lines,
    make_accessory,
    receipt,
    van_stock_clock,
)
from tests.integration.price_courtesy_builders import person
from tests.integration.reorder_reminder_builders import captured_logs

CART_LOG = logging.getLogger("business_app.services.cart_service")

pytestmark = pytest.mark.integration

QUOTE = "/api/v1/orders/cart/estimate"
WEB_TWIN_QUOTE = "/api/v1/cart/estimate"
DISMISS = "/api/v1/cart/add-on/{}/dismiss"

PUMP_PRICE = Decimal("60000.00")
WATER_PRICE = Decimal("20000.00")


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


@pytest.fixture
def ali(app, db):
    return person(app, db, "+998935553201")


@pytest.fixture
def bottle(db, sample_product):
    """The 18.9 L: it leaves a returnable bottle behind (`Product.is_returnable_bottle`, both columns)."""
    sample_product.base_price = WATER_PRICE
    sample_product.tracks_returnable_bottles = True
    sample_product.returnable_bottles_per_unit = Decimal("1")
    db.session.commit()
    return sample_product


def stocked(client, headers, product, n=5):
    """`n` units received into the warehouse through the Van stock page's Receive, so it is available to sell."""
    assert receipt(client, headers, product.id, n).status_code == 201
    return product


@pytest.fixture
def pump(client, db, manager_claim_headers):
    """An active accessory with "Suggest at checkout" on and units to sell: the baseline candidate."""
    return stocked(client, manager_claim_headers, make_accessory(db, price=PUMP_PRICE, suggest=True))


def _lines(lines):
    return [{"product_id": product.id, "quantity": quantity} for product, quantity in lines]


def bot_confirm_quote(customer, lines, method):
    """The bot's confirmation-screen quote (`OrderHandlers._show_order_confirmation`): the cart's lines, the chosen
    method and reward, and `add_on: true`, which only this render sends."""
    return {
        "items": _lines(lines),
        "delivery_address_id": customer.address.id,
        "payment_method": method,
        "reward_id": None,
        "add_on": True,
    }


def offered(client, customer, lines, method="cash"):
    response = client.post(QUOTE, json=bot_confirm_quote(customer, lines, method), headers=customer.headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["add_on"]


def the_offer(product, price=PUMP_PRICE):
    return {"product_id": product.id, "name": product.name, "unit_price": float(price)}


def dismiss(client, customer, product):
    return client.post(DISMISS.format(product.id), headers=customer.headers)


# --- The rule, one condition at a time ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change,shown",
    [
        ("baseline", True),
        ("method_click", False),
        ("no_returnable_bottle", False),
        ("candidate_inactive", False),
        ("not_suggested", False),
        ("smallest_order_above_one", False),
        ("already_in_basket", False),
        ("sellable_zero", False),
        ("delivered_before", False),
        ("dismissed_89_days_ago", False),
        ("dismissed_91_days_ago", True),
    ],
)
def test_the_add_on_rule(change, shown, client, db, ali, bottle, manager_claim_headers, van_stock_clock):
    lines = [(bottle, 2)]
    method = "cash"
    pump = make_accessory(db, price=PUMP_PRICE, suggest=True)
    if change != "sellable_zero":
        stocked(client, manager_claim_headers, pump)

    if change == "method_click":
        method = "click"
    elif change == "no_returnable_bottle":
        bottle.tracks_returnable_bottles = False
        bottle.returnable_bottles_per_unit = Decimal("0")
        db.session.commit()
    elif change == "candidate_inactive":
        pump.is_active = False
        db.session.commit()
    elif change == "not_suggested":
        pump.suggest_at_checkout = False
        db.session.commit()
    elif change == "smallest_order_above_one":
        # A one-tap add-on adds one unit: a product that cannot be ordered singly is never offered.
        pump.min_order_quantity = 2
        db.session.commit()
    elif change == "already_in_basket":
        lines.append((pump, 1))
    elif change == "delivered_before":
        delivered_with_lines(db, ali.user, van_stock_clock.now() - timedelta(days=400), [(pump, 1)], paid=True)
    elif change.startswith("dismissed_"):
        days = int(change.split("_")[1])
        assert dismiss(client, ali, pump).status_code == 200
        van_stock_clock.advance(days=days)

    assert offered(client, ali, lines, method) == (the_offer(pump) if shown else None)


def test_the_hide_window_is_the_business_constant():
    """The 89/91-day cases straddle this number; the rule reads it from `shared/business_config.py`."""
    assert ADD_ON_HIDE_DAYS == 90


def test_an_undelivered_order_holding_it_does_not_hide_it(client, db, ali, bottle, pump):
    """Only a DELIVERED order counts: a pump still on its way is not one the customer has."""
    from tests.integration.reorder_reminder_builders import add_order_lines, live_order
    from business_app.utils.timezone_utils import get_utc_now

    add_order_lines(db, live_order(db, ali.user, get_utc_now(), address=ali.address), [(pump, 1)])

    assert offered(client, ali, [(bottle, 2)]) == the_offer(pump)


def test_another_customers_delivered_pump_does_not_hide_it(app, client, db, ali, bottle, pump, van_stock_clock):
    vali = person(app, db, "+998935553202")
    delivered_with_lines(db, vali.user, van_stock_clock.now() - timedelta(days=3), [(pump, 1)], paid=True)

    assert offered(client, ali, [(bottle, 2)]) == the_offer(pump)


def test_another_customers_dismissal_does_not_hide_it(app, client, db, ali, bottle, pump):
    vali = person(app, db, "+998935553203")
    assert dismiss(client, vali, pump).status_code == 200

    assert offered(client, ali, [(bottle, 2)]) == the_offer(pump)


# --- At most one: the dearest -----------------------------------------------------------------------------------------


def test_two_candidates_offer_the_dearest(client, db, ali, bottle, pump, manager_claim_headers):
    handle = stocked(
        client, manager_claim_headers, make_accessory(db, name="Ko'tarish dastagi", price=30000, suggest=True)
    )
    assert handle.id > pump.id

    assert offered(client, ali, [(bottle, 2)]) == the_offer(pump)


def test_the_dearer_one_wins_whatever_its_id(client, db, ali, bottle, pump, manager_claim_headers):
    dearer = stocked(client, manager_claim_headers, make_accessory(db, name="Elektr nasos", price=90000, suggest=True))
    assert dearer.id > pump.id

    assert offered(client, ali, [(bottle, 2)]) == the_offer(dearer, 90000)


def test_a_price_tie_goes_to_the_lowest_id(client, db, ali, bottle, pump, manager_claim_headers):
    twin = stocked(client, manager_claim_headers, make_accessory(db, name="Nasos 2", price=PUMP_PRICE, suggest=True))
    assert twin.id > pump.id

    assert offered(client, ali, [(bottle, 2)]) == the_offer(pump)


def test_the_dearest_of_the_ones_that_qualify_is_offered(client, db, ali, bottle, pump, manager_claim_headers):
    """Every condition is a filter over the candidates and the dearest that passes them all is offered: with the pump
    hidden, the handle is offered (decision recorded in the task report)."""
    handle = stocked(
        client, manager_claim_headers, make_accessory(db, name="Ko'tarish dastagi", price=30000, suggest=True)
    )
    assert dismiss(client, ali, pump).status_code == 200

    assert offered(client, ali, [(bottle, 2)]) == the_offer(handle, 30000)


def test_a_water_product_marked_suggest_is_never_offered(client, db, ali, bottle, sample_category):
    """ "Accessory" is `Product.is_accessory`: a water product with the flag set is not a candidate."""
    from business_app.models.product import Product

    water = Product(
        name="Suv 10 L",
        category_id=sample_category.id,
        base_price=Decimal("90000"),
        suggest_at_checkout=True,
        is_active=True,
        stock_quantity=50,
    )
    db.session.add(water)
    db.session.commit()

    assert offered(client, ali, [(bottle, 2)]) is None


# --- Who asks ---------------------------------------------------------------------------------------------------------


def test_the_website_never_asks_for_it(client, ali, bottle, pump):
    """checkout.js's `estimatePayload()` carries no `add_on`, so its answer is `add_on: null` on the cash rail too."""
    web_body = {
        "items": _lines([(bottle, 2)]),
        "delivery_address_id": ali.address.id,
        "delivery_date": (local_now().date() + timedelta(days=1)).isoformat(),
        "delivery_window_start": None,
        "delivery_window_end": None,
        "payment_method": "cash",
    }
    response = client.post(QUOTE, json=web_body, headers=ali.headers)
    assert response.status_code == 200, response.get_json()
    data = response.get_json()["data"]
    assert "add_on" in data and data["add_on"] is None

    twin = client.post(
        WEB_TWIN_QUOTE,
        json={"cart_items": _lines([(bottle, 2)]), "delivery_address_id": ali.address.id, "payment_method": "cash"},
        headers=ali.headers,
    )
    assert twin.status_code == 200, twin.get_json()
    assert twin.get_json()["data"]["estimate"]["add_on"] is None


def test_the_picker_quote_without_a_method_gets_none(client, ali, bottle, pump):
    """The payment picker quotes before a method is chosen: no method is not the cash rail."""
    body = bot_confirm_quote(ali, [(bottle, 2)], None)
    response = client.post(QUOTE, json=body, headers=ali.headers)
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"]["add_on"] is None


def test_the_offer_is_logged_as_shown(client, ali, bottle, pump, caplog):
    with captured_logs(caplog, CART_LOG, logging.INFO):
        offered(client, ali, [(bottle, 2)])
    [record] = [r for r in caplog.records if r.getMessage() == "add_on_shown"]
    assert (record.customer_id, record.product_id) == (ali.user.id, pump.id)


# --- ✕: the dismissal -------------------------------------------------------------------------------------------------


def test_dismiss_upserts_one_row_per_customer_and_product(client, db, ali, pump, van_stock_clock, caplog):
    first_at = van_stock_clock.now()
    with captured_logs(caplog, CART_LOG, logging.INFO):
        response = dismiss(client, ali, pump)
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"] == {"product_id": pump.id}
    [record] = [r for r in caplog.records if r.getMessage() == "add_on_dismissed"]
    assert (record.customer_id, record.product_id) == (ali.user.id, pump.id)

    van_stock_clock.advance(days=100)
    assert dismiss(client, ali, pump).status_code == 200

    rows = ProductOfferDismissal.query.filter_by(user_id=ali.user.id, product_id=pump.id).all()
    assert len(rows) == 1
    db.session.refresh(rows[0])
    stamped = rows[0].dismissed_at.replace(tzinfo=None)
    assert stamped == (first_at + timedelta(days=100)).replace(tzinfo=None)


def test_dismiss_refuses_an_unknown_product(client, ali):
    response = client.post(DISMISS.format(987654), headers=ali.headers)
    assert response.status_code == 404, response.get_json()
    assert ProductOfferDismissal.query.count() == 0


def test_dismiss_needs_a_signed_in_customer(client, pump):
    response = client.post(DISMISS.format(pump.id))
    assert response.status_code == 401
    assert ProductOfferDismissal.query.count() == 0


# --- Fix round 1: pricing a candidate never refuses the customer's own quote --------------------------------------


@pytest.fixture
def workplace(app, db):
    """A legal-entity customer (contract pricing applies to it), with its office address and the bot's JWT."""
    from types import SimpleNamespace

    from tests.integration.contract_pricing_factory import customer_headers, make_workplace

    user, address = make_workplace(db)
    return SimpleNamespace(user=user, address=address, headers=customer_headers(app, user))


def test_a_candidate_two_contracts_cover_is_skipped_not_refused(client, db, workplace, bottle, pump):
    """Two active contracts both price the pump (`ambiguous_contract_pricing`): the customer never asked for it, so
    the confirmation quote of their water still answers 200, with no add-on."""
    from tests.integration.contract_pricing_factory import make_contract

    make_contract(db, workplace.user, pump, bank=None, cash=Decimal("50000.00"))
    make_contract(db, workplace.user, pump, bank=None, cash=Decimal("55000.00"))

    assert offered(client, workplace, [(bottle, 2)]) is None


def test_with_the_dearest_unpriceable_the_next_candidate_is_offered(
    client, db, workplace, bottle, pump, manager_claim_headers
):
    from tests.integration.contract_pricing_factory import make_contract

    handle = stocked(
        client, manager_claim_headers, make_accessory(db, name="Ko'tarish dastagi", price=30000, suggest=True)
    )
    make_contract(db, workplace.user, pump, bank=None, cash=Decimal("50000.00"))
    make_contract(db, workplace.user, pump, bank=None, cash=Decimal("55000.00"))

    assert offered(client, workplace, [(bottle, 2)]) == the_offer(handle, 30000)


def test_a_database_error_pricing_a_candidate_is_not_swallowed(client, monkeypatch, ali, bottle, pump):
    """Only a refused price (`ValidationError`, e.g. `ambiguous_contract_pricing`) skips a candidate. A database
    error is not logged away into a session that can no longer run a statement: the quote fails with it."""
    from sqlalchemy.exc import OperationalError

    from business_app.services.corporate_contract_service import CorporateContractService

    real = CorporateContractService.resolve_pricing_for_user_products

    def failing(self, *, product_ids, **kwargs):
        if pump.id in product_ids:
            raise OperationalError("SELECT contract prices", {}, Exception("server closed the connection"))
        return real(self, product_ids=product_ids, **kwargs)

    monkeypatch.setattr(CorporateContractService, "resolve_pricing_for_user_products", failing)

    response = client.post(QUOTE, json=bot_confirm_quote(ali, [(bottle, 2)], "cash"), headers=ali.headers)

    assert response.status_code == 500, response.get_json()


def test_the_offer_carries_the_contract_cash_price_the_cart_would_charge(client, db, workplace, bottle, pump):
    """One contract prices the pump on cash: the published `unit_price` is that price (what `_price_cart_line`, the
    cart and the order charge), not the catalogue's."""
    from tests.integration.contract_pricing_factory import make_contract

    make_contract(db, workplace.user, pump, bank=None, cash=Decimal("50000.00"))

    assert offered(client, workplace, [(bottle, 2)]) == the_offer(pump, 50000)

    response = client.post(
        QUOTE, json=bot_confirm_quote(workplace, [(bottle, 2), (pump, 1)], "cash"), headers=workplace.headers
    )
    assert response.status_code == 200, response.get_json()
    [pump_line] = [line for line in response.get_json()["data"]["items"] if line["product_id"] == pump.id]
    assert pump_line["unit_price"] == 50000.0


def test_the_add_on_costs_the_same_statements_for_one_or_three_candidates(
    client, db, workplace, bottle, pump, manager_claim_headers, count_queries
):
    """No per-candidate query: pricing is one batched call. A legal entity, so the contract lookup really runs."""
    from tests.integration.contract_pricing_factory import make_contract

    make_contract(db, workplace.user, bottle, bank=None, cash=Decimal("19000.00"))
    body = bot_confirm_quote(workplace, [(bottle, 2)], "cash")

    def statements():
        # A product's name translations are cached on its loaded instance, and the test session keeps instances
        # across requests (production starts every request cold). Every loaded product starts this count cold, so
        # each count pays the names the quote really reads: a name looked up per candidate shows up as `three > one`.
        for loaded in list(db.session.identity_map.values()):
            if isinstance(loaded, Product):
                loaded._clear_translation_cache()
        with count_queries() as counter:
            response = client.post(QUOTE, json=body, headers=workplace.headers)
        assert response.status_code == 200, response.get_json()
        return counter.count, response.get_json()["data"]["add_on"]

    statements()  # warm every other cache the quote reads
    one, offer = statements()
    assert offer == the_offer(pump)

    for name, price in (("Ko'tarish dastagi", 30000), ("Elektr nasos", 90000)):
        stocked(client, manager_claim_headers, make_accessory(db, name=name, price=price, suggest=True))
    statements()  # the setup's commits expired the loaded rows: warm again, as before the first count
    three, offer = statements()
    assert offer["unit_price"] == 90000.0

    assert three == one
