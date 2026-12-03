"""Available to sell, on every ordering surface (spec 2026-11-18 §6.20, §6.6).

For an accessory "available" is `VanStockService.sellable`: warehouse + every van + in transit - units on open orders
(future-dated included), units in open cases never. Every customer surface publishes it (the products API's
`inventory.stock_quantity`, the product page's stepper cap, the /shop accessory card; the drinking-water feeds never
list an accessory), and every create path
refuses the last unit with `ORDER_STOCK_UNAVAILABLE`: the bot's `POST /orders/` and its quote, the web cart and
checkout, the operator's phone order and its quote, the admin create and the sales agent's visit order. "Alert at"
(`min_stock_level`) only alerts: it never holds stock back and never reaches a customer. Water phone orders stay
unchecked.

Driven through the routes the clients call, with the bodies they send. Setup-only rows are marked.
"""

import json
from datetime import timedelta

import pytest

from business_app.models.order import Order
from business_app.models.van_stock import StockTransferLine
from business_app.services.inventory_service import InventoryService
from business_app.services.van_stock.ledger import StockLedger
from business_app.utils.local_windows import local_date
from shared.enums import OrderStatus, StockMovementType, StockPlace
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures are used by name)
    aziz,
    bobur,
    make_van,
    office_count,
    pending_transfer,
    pump,
    put_on_van,
    receipt,
)
from tests.integration.price_courtesy_builders import person
from tests.integration.sales_route_builders import approved_outlet, start_visit
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import order_with_lines, trip_customer

pytestmark = pytest.mark.integration

PRODUCTS = "/api/v1/products/"
ORDERS = "/api/v1/orders/"
QUOTE = "/api/v1/orders/cart/estimate"
CART_ITEMS = "/api/v1/cart/items"
CART = "/api/v1/cart/"
PHONE_ORDER = "/api/v1/staff/operator/orders"
PHONE_QUOTE = "/api/v1/staff/operator/users/{}/order-estimate"
ADMIN_ORDERS = "/api/v1/admin/orders"
ADMIN_STATUS = "/api/v1/admin/orders/{}/status"
VISITS = "/api/v1/staff/sales/visits"
FEED = "/feeds/google-products.xml"
SHOP = "/shop"
STOCK_REFUSED = "ORDER_STOCK_UNAVAILABLE"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


# --- The bodies the clients send ------------------------------------------------------------------------------------


def _bot_order(customer, lines):
    """The customer bot's confirm (`telegram_bot/handlers/orders.py`): method, source, the cart's lines."""
    return {
        "delivery_address_id": customer.address.id,
        "payment_method": "cash",
        "source": "telegram",
        "items": [{"product_id": product.id, "quantity": quantity} for product, quantity in lines],
    }


def _bot_quote(customer, lines):
    """The bot's confirm-screen quote (`estimate_cart`)."""
    return {
        "items": [{"product_id": product.id, "quantity": quantity} for product, quantity in lines],
        "delivery_address_id": customer.address.id,
        "payment_method": "cash",
        "reward_id": None,
    }


def _web_order(customer, lines, day=None):
    """checkout.js `orderBody(method)`: the day (today by default) and an open window."""
    return {
        "items": [{"product_id": product.id, "quantity": quantity} for product, quantity in lines],
        "delivery_address_id": customer.address.id,
        "delivery_date": (day or local_date()).isoformat(),
        "delivery_window_start": None,
        "delivery_window_end": None,
        "payment_method": "cash",
        "delivery_notes": None,
        "source": "web",
    }


def _phone_order(customer, lines):
    """The operator bot's confirm (`staff_bot/handlers/operator/create_order.py`)."""
    return {
        "client_id": customer.user.id,
        "items": [{"product_id": product.id, "quantity": quantity} for product, quantity in lines],
        "delivery_address_id": customer.address.id,
        "payment_method": "cash",
        "delivery_notes": None,
    }


def _admin_order(customer, lines):
    """The admin Orders page's create modal: its form fields, the rows reduced to `{product_id, quantity}`."""
    return {
        "user_id": customer.user.id,
        "delivery_address_id": customer.address.id,
        "payment_method": "cash",
        "delivery_notes": "",
        "consume_marking_codes": False,
        "items": [{"product_id": product.id, "quantity": quantity} for product, quantity in lines],
    }


# --- Reads ----------------------------------------------------------------------------------------------------------


def _listed(client, product):
    """The product's entry in `GET /api/v1/products/`, what the bot's catalogue and the web shop read."""
    r = client.get(PRODUCTS, query_string={"per_page": 100})
    assert r.status_code == 200, r.get_json()
    return next(item for item in r.get_json()["data"]["items"] if item["id"] == product.id)


def _shop_card_on_sale(client, product):
    """Whether the product's /shop card can be added (`public_accessory_facts`' `available`): its button is enabled."""
    html = client.get(SHOP, follow_redirects=True).get_data(as_text=True)
    button = html.split(f'data-product-id="{product.id}"', 1)[1].split(">", 1)[0]
    return "disabled" not in button


def _in_the_feed(client, product):
    """Whether the Google feed lists the product: the drinking-water feed never lists an accessory."""
    return f"<g:id>{product.id}</g:id>" in client.get(FEED).get_data(as_text=True)


def _stepper_cap(client, product):
    """The product page's quantity stepper cap (`data-max-qty`), drawn from `Product.to_dict`'s `stock_quantity`."""
    html = client.get(f"/product/{product.id}", follow_redirects=True).get_data(as_text=True)
    return int(html.split('data-max-qty="', 1)[1].split('"', 1)[0])


def _code(response):
    """A refusal's code, wherever its envelope carries it (top level, or `data.error_code`)."""
    body = response.get_json() or {}
    return body.get("error_code") or (body.get("data") or {}).get("error_code")


def _refused(response):
    assert (response.status_code, _code(response)) == (400, STOCK_REFUSED), response.get_json()


def _orders_of(*customers):
    return Order.query.filter(Order.user_id.in_([c.user.id for c in customers])).count()


def _held_open(db, product, quantity=1):
    """SETUP ONLY: another customer's open (confirmed) order holding `quantity` units, written as a row so no Redis
    hold stands behind it: only the order itself holds the units."""
    return order_with_lines(db, trip_customer(db), [(product, quantity)], status=OrderStatus.CONFIRMED)


# --- Published -----------------------------------------------------------------------------------------------------


def test_receipt_shows_available_in_the_public_list(client, db, pump, manager_claim_headers):
    pump.min_stock_level = 5  # "Alert at": internal, and 5 units is exactly at it
    pump.suggest_at_checkout = True
    db.session.commit()
    assert receipt(client, manager_claim_headers, pump.id, 5).status_code == 201

    item = _listed(client, pump)

    inventory = item["inventory"]
    assert (inventory["stock_quantity"], inventory["is_in_stock"], inventory["is_low_stock"]) == (5, True, False)
    # No internal setting rides on the payload, under any key.
    flat = json.dumps(item)
    assert '"cash_only"' not in flat and '"suggest_at_checkout"' not in flat and '"min_stock_level"' not in flat
    assert _shop_card_on_sale(client, pump) is True
    assert _in_the_feed(client, pump) is False
    assert _stepper_cap(client, pump) == 5


def test_units_on_open_orders_are_not_published_as_available(client, db, pump, manager_claim_headers):
    """The stored projection (`stock_quantity` = 5) still counts the units promised; every surface publishes what is
    left to sell."""
    receipt(client, manager_claim_headers, pump.id, 5)
    _held_open(db, pump, 3)

    assert _listed(client, pump)["inventory"]["stock_quantity"] == 2
    assert _stepper_cap(client, pump) == 2

    _held_open(db, pump, 2)

    inventory = _listed(client, pump)["inventory"]
    assert (inventory["stock_quantity"], inventory["is_in_stock"]) == (0, False)
    assert _shop_card_on_sale(client, pump) is False


def test_an_over_promised_accessory_publishes_zero_never_a_negative(client, db, pump, manager_claim_headers):
    receipt(client, manager_claim_headers, pump.id, 1)
    _held_open(db, pump, 3)  # e.g. a returned order moved back to pending

    inventory = _listed(client, pump)["inventory"]
    assert (inventory["stock_quantity"], inventory["is_in_stock"], inventory["is_low_stock"]) == (0, False, False)


# --- Refused on every create path -----------------------------------------------------------------------------------


def test_the_last_unit_is_refused_on_every_create_path(
    client,
    app,
    db,
    pump,
    sample_product,
    manager_claim_headers,
    admin_claim_headers,
    operator_auth_headers,
    sales_agent_auth_headers,
):
    receipt(client, manager_claim_headers, pump.id, 1)
    _held_open(db, pump)  # the only unit is promised: available 0, stored projection still 1
    ali = person(app, db, "+998935550101")
    one = [(pump, 1)]
    before = _orders_of(ali)

    # The customer bot: its confirm-screen quote, then the confirm.
    _refused(client.post(QUOTE, json=_bot_quote(ali, one), headers=ali.headers))
    _refused(client.post(ORDERS, json=_bot_order(ali, one), headers=ali.headers))
    # The web: Add to cart, then the checkout's order.
    _refused(client.post(CART_ITEMS, json={"product_id": pump.id, "quantity": 1}, headers=ali.headers))
    _refused(client.post(ORDERS, json=_web_order(ali, one), headers=ali.headers))
    # The operator's phone order: its quote, then the order.
    _refused(
        client.post(
            PHONE_QUOTE.format(ali.user.id),
            json={"items": [{"product_id": pump.id, "quantity": 1}]},
            headers=operator_auth_headers,
        )
    )
    _refused(client.post(PHONE_ORDER, json=_phone_order(ali, one), headers=operator_auth_headers))
    # The admin create modal.
    _refused(client.post(ADMIN_ORDERS, json=_admin_order(ali, one), headers=admin_claim_headers))
    assert _orders_of(ali) == before

    # The sales agent's visit order, after the three taps that reach the order screen.
    sample_product.in_sales_stock_check = True
    db.session.commit()
    outlet = approved_outlet(client, sales_agent_auth_headers, operator_auth_headers)
    visit_id = start_visit(client, sales_agent_auth_headers, outlet["id"])["id"]
    client.post(f"{VISITS}/{visit_id}/checkin", json={"skipped": True}, headers=sales_agent_auth_headers)
    stock = client.post(
        f"{VISITS}/{visit_id}/stock-check",
        json={"items": [{"product_id": sample_product.id, "on_hand_qty": 3}]},
        headers=sales_agent_auth_headers,
    )
    assert stock.status_code == 200, stock.get_json()
    _refused(
        client.post(
            f"{VISITS}/{visit_id}/order",
            json={"items": [{"product_id": pump.id, "quantity": 1}], "payment_method": "cash"},
            headers=sales_agent_auth_headers,
        )
    )
    assert Order.query.filter_by(visit_id=visit_id).count() == 0


def test_the_last_unit_is_sold_once(client, app, db, pump, manager_claim_headers, operator_auth_headers):
    receipt(client, manager_claim_headers, pump.id, 1)
    ali = person(app, db, "+998935550102")
    vali = person(app, db, "+998935550103")

    first = client.post(ORDERS, json=_bot_order(ali, [(pump, 1)]), headers=ali.headers)
    assert first.status_code == 201, first.get_json()
    # The bot order holds no Redis reservation for an accessory: the order row is the hold.
    InventoryService().release_reservations(first.get_json()["data"]["order"]["id"])

    _refused(client.post(PHONE_ORDER, json=_phone_order(vali, [(pump, 1)]), headers=operator_auth_headers))
    _refused(client.post(ORDERS, json=_bot_order(vali, [(pump, 1)]), headers=vali.headers))
    assert _orders_of(vali) == 0


def test_two_lines_of_the_last_pump_are_refused_together(
    client, app, db, pump, manager_claim_headers, operator_auth_headers
):
    receipt(client, manager_claim_headers, pump.id, 1)
    ali = person(app, db, "+998935550104")
    two_lines = [(pump, 1), (pump, 1)]

    _refused(
        client.post(
            PHONE_QUOTE.format(ali.user.id),
            json={"items": [{"product_id": pump.id, "quantity": 1}] * 2},
            headers=operator_auth_headers,
        )
    )
    _refused(client.post(PHONE_ORDER, json=_phone_order(ali, two_lines), headers=operator_auth_headers))
    assert _orders_of(ali) == 0

    # One line of the same unit is accepted.
    one = client.post(PHONE_ORDER, json=_phone_order(ali, [(pump, 1)]), headers=operator_auth_headers)
    assert one.status_code == 201, one.get_json()


def test_an_inactive_product_is_refused_on_the_phone_order(
    client, app, db, pump, manager_claim_headers, operator_auth_headers
):
    receipt(client, manager_claim_headers, pump.id, 3)
    pump.is_active = False
    db.session.commit()
    ali = person(app, db, "+998935550105")

    quote = client.post(
        PHONE_QUOTE.format(ali.user.id),
        json={"items": [{"product_id": pump.id, "quantity": 1}]},
        headers=operator_auth_headers,
    )
    order = client.post(PHONE_ORDER, json=_phone_order(ali, [(pump, 1)]), headers=operator_auth_headers)

    for response in (quote, order):
        assert (response.status_code, _code(response)) == (400, "ORDER_PRODUCT_UNAVAILABLE"), response.get_json()
    assert _orders_of(ali) == 0


def _unavailable(response, product):
    """A phone order's refusal of a product that is not for sale: the code and the product it names."""
    body = response.get_json() or {}
    assert (response.status_code, _code(response)) == (400, "ORDER_PRODUCT_UNAVAILABLE"), body
    assert (body.get("details") or (body.get("data") or {}).get("details"))["product_id"] == product.id, body


def test_an_inactive_water_is_refused_on_the_phone_order_and_listed_as_not_orderable(
    client, app, db, sample_product, operator_auth_headers
):
    """D12: a switched-off water product is refused by the quote and the order alike, and the operator's price list
    (which never refuses) publishes the same answer on its line."""
    sample_product.is_active = False
    db.session.commit()
    ali = person(app, db, "+998935550106")
    before = Order.query.count()
    items = [{"product_id": sample_product.id, "quantity": 1}]

    quote = client.post(PHONE_QUOTE.format(ali.user.id), json={"items": items}, headers=operator_auth_headers)
    order = client.post(PHONE_ORDER, json=_phone_order(ali, [(sample_product, 1)]), headers=operator_auth_headers)
    listed = client.post(
        PHONE_QUOTE.format(ali.user.id), json={"items": items, "price_list": True}, headers=operator_auth_headers
    )

    _unavailable(quote, sample_product)
    _unavailable(order, sample_product)
    assert Order.query.count() == before
    assert listed.status_code == 200, listed.get_json()
    [line] = listed.get_json()["data"]["items"]
    assert (line["product_id"], line["phone_orderable"]) == (sample_product.id, False)


def test_a_phone_order_below_a_products_minimum_quantity_is_still_placed(
    client, app, db, sample_product, operator_auth_headers
):
    """D12: the operator's phone order keeps no minimum order quantity (water at 15 000 here, under the
    minimum-order amount, ordered at 1 where the product's minimum is 3)."""
    sample_product.min_order_quantity = 3
    db.session.commit()
    ali = person(app, db, "+998935550107")

    placed = client.post(PHONE_ORDER, json=_phone_order(ali, [(sample_product, 1)]), headers=operator_auth_headers)

    assert placed.status_code == 201, placed.get_json()
    order = Order.query.filter_by(user_id=ali.user.id).one()
    assert [(line.product_id, line.quantity) for line in order.order_items] == [(sample_product.id, 1)]


def test_an_inactive_pump_beside_an_active_water_refuses_the_whole_phone_order(
    client, app, db, sample_product, pump, manager_claim_headers, operator_auth_headers
):
    receipt(client, manager_claim_headers, pump.id, 3)
    pump.is_active = False
    db.session.commit()
    ali = person(app, db, "+998935550108")
    before = Order.query.count()

    refused = client.post(
        PHONE_ORDER, json=_phone_order(ali, [(sample_product, 1), (pump, 1)]), headers=operator_auth_headers
    )

    _unavailable(refused, pump)
    assert Order.query.count() == before


# --- What holds a unit, and what does not --------------------------------------------------------------------------


def test_a_future_dated_order_holds_its_unit_and_cancel_frees_it(
    client, app, db, pump, manager_claim_headers, admin_claim_headers
):
    receipt(client, manager_claim_headers, pump.id, 1)
    ali = person(app, db, "+998935550106")
    vali = person(app, db, "+998935550107")

    tomorrow = local_date() + timedelta(days=1)
    placed = client.post(ORDERS, json=_web_order(ali, [(pump, 1)], day=tomorrow), headers=ali.headers)
    assert placed.status_code == 201, placed.get_json()
    order_id = placed.get_json()["data"]["order"]["id"]
    # Half an hour on, a Redis hold would have lapsed; the future-dated order still holds the unit.
    InventoryService().release_reservations(order_id)

    assert _listed(client, pump)["inventory"]["stock_quantity"] == 0
    _refused(client.post(ORDERS, json=_bot_order(vali, [(pump, 1)]), headers=vali.headers))

    cancelled = client.put(
        ADMIN_STATUS.format(order_id),
        json={"status": "cancelled", "reason": "Customer changed his mind"},
        headers=admin_claim_headers,
    )
    assert cancelled.status_code == 200, cancelled.get_json()

    assert _listed(client, pump)["inventory"]["stock_quantity"] == 1
    again = client.post(ORDERS, json=_bot_order(vali, [(pump, 1)]), headers=vali.headers)
    assert again.status_code == 201, again.get_json()


def test_units_in_transit_count_and_units_in_cases_do_not(
    client, app, db, enqueued, pump, aziz, bobur, manager_claim_headers
):
    # The warehouse: 3 received, a count finds 2, and the missing unit goes to a case.
    receipt(client, manager_claim_headers, pump.id, 3)
    counted = office_count(client, manager_claim_headers, None, [(pump, 2)])
    assert counted.status_code == 201, counted.get_json()
    assert _listed(client, pump)["inventory"]["stock_quantity"] == 2

    # A van: 2 loaded, then 1 of them sent to another driver who has not answered yet.
    van = make_van(db)
    put_on_van(db, van, pump, 2)
    transfer = pending_transfer(db, van, aziz, bobur)  # SETUP ONLY (the send route is Task 22's)
    db.session.add(StockTransferLine(transfer_id=transfer.id, product_id=pump.id, sent=1))
    InventoryService.lock_product_rows([pump.id])
    StockLedger.move(
        pump.id,
        1,
        StockMovementType.TRANSFER_SEND,
        from_place=StockPlace.VEHICLE,
        from_vehicle_id=van.id,
        to_place=StockPlace.TRANSIT,
        transfer_id=transfer.id,
        actor_user_id=aziz.id,
    )
    db.session.commit()

    # warehouse 2 + van 1 + in transit 1; the case's unit is not for sale.
    assert _listed(client, pump)["inventory"]["stock_quantity"] == 4
    ali = person(app, db, "+998935550108")
    _refused(client.post(ORDERS, json=_bot_order(ali, [(pump, 5)]), headers=ali.headers))
    placed = client.post(ORDERS, json=_bot_order(ali, [(pump, 4)]), headers=ali.headers)
    assert placed.status_code == 201, placed.get_json()


def test_alert_at_never_holds_stock_back(client, app, db, pump, manager_claim_headers, admin_claim_headers):
    pump.min_stock_level = 3
    db.session.commit()
    receipt(client, manager_claim_headers, pump.id, 1)
    ali = person(app, db, "+998935550109")

    quote = client.post(QUOTE, json=_bot_quote(ali, [(pump, 1)]), headers=ali.headers)
    assert quote.status_code == 200, quote.get_json()
    placed = client.post(ADMIN_ORDERS, json=_admin_order(ali, [(pump, 1)]), headers=admin_claim_headers)
    assert placed.status_code == 201, placed.get_json()


def test_the_web_cart_publishes_what_is_left_to_sell(client, app, db, pump, manager_claim_headers):
    receipt(client, manager_claim_headers, pump.id, 3)
    ali = person(app, db, "+998935550110")
    added = client.post(CART_ITEMS, json={"product_id": pump.id, "quantity": 2}, headers=ali.headers)
    assert added.status_code == 200, added.get_json()
    _held_open(db, pump, 1)

    [line] = client.get(CART, headers=ali.headers).get_json()["data"]["cart"]["cart_items"]
    assert (line["stock_quantity"], line["available_quantity"], line["in_stock"]) == (2, 2, True)

    _held_open(db, pump, 1)
    [line] = client.get(CART, headers=ali.headers).get_json()["data"]["cart"]["cart_items"]
    assert (line["stock_quantity"], line["in_stock"]) == (1, False)
    _refused(client.put(f"{CART_ITEMS}/{pump.id}", json={"quantity": 2}, headers=ali.headers))


# --- Water is untouched ---------------------------------------------------------------------------------------------


def test_a_water_phone_order_with_stale_stock_is_unchanged(client, app, db, sample_product, operator_auth_headers):
    """Spec §6.28 "water untouched": a water phone order is never stock-checked, whatever the column says."""
    sample_product.stock_quantity = 0
    sample_product.min_order_quantity = 1
    db.session.commit()
    ali = person(app, db, "+998935550111")

    placed = client.post(PHONE_ORDER, json=_phone_order(ali, [(sample_product, 2)]), headers=operator_auth_headers)

    assert placed.status_code == 201, placed.get_json()
