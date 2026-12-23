"""The van-stock ledger is the only writer of an accessory's `stock_quantity` (spec 2026-11-18 §3, §6.22).

Every admin writer is driven through the route the Products page or an admin tool calls, with an admin role-claim
token and the body it sends; the cancel runs through the customer's `POST /orders/<id>/cancel`. A refused write
leaves the projection exactly as the receipt put it.
"""

from decimal import Decimal

import pytest

from business_app.models.order import Order, OrderItem
from business_app.models.product import Product, ProductFiscalProfile
from business_app.services.stock_ownership import stock_owner
from shared.enums import OrderStatus, PaymentMethod
from tests.integration._van_stock_helpers import make_accessory, receipt

pytestmark = pytest.mark.integration

PRODUCTS = "/api/v1/admin/products"
CODE = "PRODUCT_STOCK_MANAGED_BY_VAN_STOCK"
RECEIVED = 5


@pytest.fixture
def accessory(db, client, admin_claim_headers):
    """An accessory with RECEIVED units in the warehouse: the Receive button's route writes the projection."""
    product = make_accessory(db)
    assert receipt(client, admin_claim_headers, product.id, RECEIVED).status_code in (200, 201)
    db.session.expire_all()
    assert db.session.get(Product, product.id).stock_quantity == RECEIVED
    return product


def _stock(db, product_id):
    db.session.expire_all()
    return db.session.get(Product, product_id).stock_quantity


def _admin_row(client, headers, product_id):
    listing = client.get(PRODUCTS, headers=headers)
    assert listing.status_code == 200, listing.get_data(as_text=True)
    return next(item for item in listing.get_json()["data"]["items"] if item["id"] == product_id)


def _call(client, headers, name, product_id):
    """The body each writer's caller really sends."""
    if name == "put_product":
        return client.put(f"{PRODUCTS}/{product_id}", json={"stock_quantity": 9}, headers=headers)
    if name == "put_stock":
        return client.put(f"{PRODUCTS}/{product_id}/stock", json={"stock_quantity": 9}, headers=headers)
    if name == "bulk_update_stock":
        return client.post(
            "/api/v1/admin/bulk-actions",
            json={
                "action": "update_stock",
                "target_type": "product",
                "target_ids": [product_id],
                "parameters": {"new_stock": 9},
            },
            headers=headers,
        )
    if name == "bulk_stock_adjustment":
        return client.post(
            "/api/v1/admin/bulk-actions",
            json={
                "action": "update_stock",
                "target_type": "product",
                "target_ids": [product_id],
                "parameters": {"stock_adjustment": 4},
            },
            headers=headers,
        )
    if name == "adjust_inventory":
        return client.post(
            f"/api/v1/admin/inventory/{product_id}/adjust",
            json={"quantity_change": 4, "operation_type": "restock", "reason": "found a box"},
            headers=headers,
        )
    if name == "marking_codes":
        return client.post(
            f"{PRODUCTS}/{product_id}/marking-codes", json={"codes": ["0104600000000001"]}, headers=headers
        )
    if name == "marking_codes_import":
        return client.post(
            f"{PRODUCTS}/{product_id}/marking-codes/import",
            json={"csv_content": "code\n0104600000000002\n"},
            headers=headers,
        )
    if name == "requires_marking_codes":
        return client.put(f"{PRODUCTS}/{product_id}", json={"requires_marking_codes": True}, headers=headers)
    if name == "track_inventory_off":
        return client.put(f"{PRODUCTS}/{product_id}", json={"track_inventory": False}, headers=headers)
    raise AssertionError(name)


@pytest.mark.parametrize(
    "call",
    [
        "put_product",
        "put_stock",
        "bulk_update_stock",
        "bulk_stock_adjustment",
        "adjust_inventory",
        "marking_codes",
        "marking_codes_import",
        "requires_marking_codes",
        "track_inventory_off",
    ],
)
def test_every_writer_refuses_an_accessorys_number(db, client, admin_claim_headers, accessory, call):
    response = _call(client, admin_claim_headers, call, accessory.id)

    assert response.status_code == 409, response.get_data(as_text=True)
    assert response.get_json()["error_code"] == CODE
    assert _stock(db, accessory.id) == RECEIVED
    stored = db.session.get(Product, accessory.id)
    assert stored.track_inventory is True
    assert stored.requires_marking_codes is False


def test_the_put_tolerates_the_echoed_stock(db, client, admin_claim_headers, accessory):
    """The admin form re-sends `stock_quantity` with every save; the value it read is not a change."""
    response = client.put(
        f"{PRODUCTS}/{accessory.id}",
        json={"name": "Qo'l nasosi 2", "stock_quantity": RECEIVED},
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _stock(db, accessory.id) == RECEIVED
    assert db.session.get(Product, accessory.id).name == "Qo'l nasosi 2"


def test_water_stock_is_still_hand_editable_through_every_writer(db, client, admin_claim_headers, sample_product):
    """The boundary: a manual product keeps today's behaviour on all three routes."""
    water = sample_product.id
    assert client.put(f"{PRODUCTS}/{water}", json={"stock_quantity": 7}, headers=admin_claim_headers).status_code == 200
    assert _stock(db, water) == 7
    assert (
        client.put(f"{PRODUCTS}/{water}/stock", json={"stock_quantity": 8}, headers=admin_claim_headers).status_code
        == 200
    )
    assert _stock(db, water) == 8
    assert _call(client, admin_claim_headers, "adjust_inventory", water).status_code == 200
    assert _stock(db, water) == 12
    assert _call(client, admin_claim_headers, "bulk_update_stock", water).status_code == 200
    assert _stock(db, water) == 9


def _confirmed_click_order(db, user, lines):
    """A CONFIRMED card order whose stock was taken at CONFIRMED; `lines` is [(product, quantity)]."""
    subtotal = sum(Decimal(str(p.base_price)) * q for p, q in lines)
    order = Order(
        user_id=user.id,
        order_number="ORD-STOCK-OWNER-1",
        status=OrderStatus.CONFIRMED,
        payment_method=PaymentMethod.CLICK,
        subtotal=subtotal,
        delivery_fee=Decimal("0.00"),
        discount_amount=Decimal("0.00"),
        loyalty_discount=Decimal("0.00"),
        total_amount=subtotal,
    )
    db.session.add(order)
    db.session.flush()
    for product, quantity in lines:
        db.session.add(
            OrderItem(
                order_id=order.id,
                product_id=product.id,
                quantity=quantity,
                unit_price=product.base_price,
                discount_amount=Decimal("0.00"),
                total_price=Decimal(str(product.base_price)) * quantity,
            )
        )
    db.session.commit()
    return order.id


def test_cancel_of_an_accessory_order_restores_nothing(
    db, client, auth_headers, sample_user, accessory, sample_product
):
    water_before = _stock(db, sample_product.id)
    order_id = _confirmed_click_order(db, sample_user, [(accessory, 2), (sample_product, 3)])

    response = client.post(f"/api/v1/orders/{order_id}/cancel", json={"expected_via": "cancel"}, headers=auth_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(Order, order_id).status == OrderStatus.CANCELLED
    assert _stock(db, accessory.id) == RECEIVED  # the ledger gave nothing out, so the cancel gives nothing back
    assert _stock(db, sample_product.id) == water_before + 3  # a water line still restores


def test_the_admin_row_publishes_stock_editable(db, client, admin_claim_headers, accessory, sample_product):
    marked = Product.query.filter_by(id=sample_product.id).one()
    water_two = Product(
        name="Marked water",
        category_id=marked.category_id,
        size="5L",
        base_price=Decimal("9000.00"),
        stock_quantity=0,
        is_active=True,
    )
    db.session.add(water_two)
    db.session.flush()
    db.session.add(
        ProductFiscalProfile(product_id=water_two.id, fiscalization_enabled=True, requires_marking_codes=True)
    )
    db.session.commit()

    assert _admin_row(client, admin_claim_headers, accessory.id)["stock_editable"] is False
    assert _admin_row(client, admin_claim_headers, water_two.id)["stock_editable"] is False
    assert _admin_row(client, admin_claim_headers, sample_product.id)["stock_editable"] is True
    assert stock_owner(db.session.get(Product, accessory.id)) == "van_stock"
    assert stock_owner(db.session.get(Product, water_two.id)) == "marking_codes"
    assert stock_owner(db.session.get(Product, sample_product.id)) == "manual"


# --------------------------------------------------------------------------- #
# Fix round 1
# --------------------------------------------------------------------------- #


def _cash_order(db, user, lines, status):
    from tests.integration.trip_unit_builders import order_with_lines

    return order_with_lines(db, user, lines, status=status, payment_method=PaymentMethod.CASH).id


def _driven_from_a_van(db, order_id, accessory, units):
    """SETUP ONLY: the order's driver is on a van holding `units` of the accessory, loaded from the warehouse, so its
    Delivered can book them off the van (spec §6.14: an accessory order needs a driver and the units on his van)."""
    from business_app.services.inventory_service import InventoryService
    from business_app.services.van_stock.ledger import StockLedger
    from shared.enums import DeliveryStatus, StockMovementType, StockPlace
    from tests.integration._van_stock_helpers import make_van, trip_on_van
    from tests.integration.trip_unit_builders import delivery_for, trip_driver

    driver = trip_driver(db, "Aziz", telegram_id="910000101")
    van = make_van(db)
    trip_on_van(db, driver, van)
    InventoryService.lock_product_rows([accessory.id])
    StockLedger.move(
        accessory.id,
        units,
        StockMovementType.LOAD,
        from_place=StockPlace.WAREHOUSE,
        to_place=StockPlace.VEHICLE,
        to_vehicle_id=van.id,
        actor_user_id=None,
    )
    db.session.commit()
    delivery_for(db, db.session.get(Order, order_id), driver, DeliveryStatus.ARRIVED)


def test_delivering_a_cash_order_leaves_the_accessory_and_takes_the_water(
    db, client, admin_claim_headers, sample_user, accessory, sample_product
):
    """The Orders page's status PUT: the cash Delivered decrement skips an accessory line, a water line still goes.

    The accessory's 2 units leave its projection once, through the van booking (Task 15); the decrement skipping the
    line is what keeps it from going twice (RECEIVED - 4)."""
    water_before = _stock(db, sample_product.id)
    order_id = _cash_order(db, sample_user, [(accessory, 2), (sample_product, 3)], OrderStatus.OUT_FOR_DELIVERY)
    _driven_from_a_van(db, order_id, accessory, 2)

    response = client.put(
        f"/api/v1/admin/orders/{order_id}/status", json={"status": "delivered"}, headers=admin_claim_headers
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(Order, order_id).status == OrderStatus.DELIVERED
    assert _stock(db, accessory.id) == RECEIVED - 2
    assert _stock(db, sample_product.id) == water_before - 3


def test_the_skipped_accessory_line_is_audited_as_a_skip(
    db, client, admin_claim_headers, sample_user, accessory, sample_product, monkeypatch
):
    from business_app.services import inventory_service as module

    events = []
    real = module.audit_logger.log_event
    monkeypatch.setattr(module.audit_logger, "log_event", lambda **kw: (events.append(kw), real(**kw))[1])
    order_id = _cash_order(db, sample_user, [(accessory, 2), (sample_product, 3)], OrderStatus.OUT_FOR_DELIVERY)
    _driven_from_a_van(db, order_id, accessory, 2)

    response = client.put(
        f"/api/v1/admin/orders/{order_id}/status", json={"status": "delivered"}, headers=admin_claim_headers
    )
    assert response.status_code == 200, response.get_data(as_text=True)

    by_product = {e["resource_id"]: e for e in events if e.get("resource_type") == "product_inventory"}
    skipped = by_product[str(accessory.id)]
    assert skipped["action"] == "inventory_skipped_van_stock"
    assert "reduced stock" not in skipped["description"]
    assert by_product[str(sample_product.id)]["action"] == "inventory_confirmed_and_reduced"


def test_an_edit_of_a_delivered_cash_order_never_moves_the_accessory(
    db, client, admin_claim_headers, sample_user, accessory, sample_product
):
    from tests.integration.trip_unit_builders import edit_body

    order_id = _cash_order(db, sample_user, [(accessory, 2), (sample_product, 3)], OrderStatus.DELIVERED)
    order = db.session.get(Order, order_id)
    water_before = _stock(db, sample_product.id)

    # The pump line stays at 2: a delivered accessory line takes no change (spec §6.14, `accessory_after_delivery`).
    response = client.post(
        f"/api/v1/admin/orders/{order_id}/edit",
        json=edit_body(order, {accessory.id: 2, sample_product.id: 4}),
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _stock(db, accessory.id) == RECEIVED
    assert _stock(db, sample_product.id) == water_before - 1


def test_an_accessory_with_the_marking_flag_set_is_van_stock_everywhere(db, client, admin_claim_headers, accessory):
    """Legacy row: the profile says marked, the category says accessory. Van stock wins in every reader and writer."""
    from business_app.services.product_fiscal_service import ProductFiscalService

    db.session.add(
        ProductFiscalProfile(product_id=accessory.id, fiscalization_enabled=True, requires_marking_codes=True)
    )
    db.session.commit()
    product = db.session.get(Product, accessory.id)

    assert stock_owner(product) == "van_stock"
    assert ProductFiscalService.is_stock_derived(product) is False
    row = _admin_row(client, admin_claim_headers, accessory.id)
    assert row["stock_editable"] is False
    assert row["stock_quantity"] == RECEIVED  # the projection, not a marking-code pool count
    assert (
        client.put(
            f"{PRODUCTS}/{accessory.id}/stock", json={"stock_quantity": 9}, headers=admin_claim_headers
        ).get_json()["error_code"]
        == CODE
    )


def test_bulk_update_stock_fails_a_marking_code_product_item_by_item(db, client, admin_claim_headers, sample_product):
    """As the stock PUT does for it: refused, here as one failed item; the manual product in the batch still saves."""
    marked = Product(
        name="Marked water",
        category_id=sample_product.category_id,
        size="5L",
        base_price=Decimal("9000.00"),
        stock_quantity=0,
        is_active=True,
    )
    db.session.add(marked)
    db.session.flush()
    db.session.add(ProductFiscalProfile(product_id=marked.id, fiscalization_enabled=True, requires_marking_codes=True))
    db.session.commit()

    response = client.post(
        "/api/v1/admin/bulk-actions",
        json={
            "action": "update_stock",
            "target_type": "product",
            "target_ids": [marked.id, sample_product.id],
            "parameters": {"new_stock": 9},
        },
        headers=admin_claim_headers,
    )

    results = response.get_json()["data"]["results"]
    assert (results["success_count"], results["failed_count"]) == (1, 1)
    assert results["errors"][0]["product_id"] == marked.id
    assert _stock(db, marked.id) == 0
    assert _stock(db, sample_product.id) == 9


def test_the_admin_row_says_where_an_accessorys_units_are(
    db, client, admin_claim_headers, sample_user, accessory, sample_product
):
    """The Stock tag is what is left to sell, so it falls when the order is placed and stands still at Delivered; the
    split beside it is what moves then."""
    order_id = _cash_order(db, sample_user, [(accessory, 1)], OrderStatus.OUT_FOR_DELIVERY)
    _driven_from_a_van(db, order_id, accessory, 2)

    row = _admin_row(client, admin_claim_headers, accessory.id)
    assert row["available_quantity"] == RECEIVED - 1
    assert row["stock_places"] == {"on_hand": 5, "warehouse": 3, "on_vans": 2, "in_transit": 0}

    delivered = client.put(
        f"/api/v1/admin/orders/{order_id}/status", json={"status": "delivered", "notes": ""}, headers=admin_claim_headers
    )
    assert delivered.status_code == 200, delivered.get_json()

    row = _admin_row(client, admin_claim_headers, accessory.id)
    assert row["available_quantity"] == RECEIVED - 1
    assert row["stock_places"] == {"on_hand": 4, "warehouse": 3, "on_vans": 1, "in_transit": 0}
    # Water is in no van-stock place: the page shows its one number.
    assert _admin_row(client, admin_claim_headers, sample_product.id)["stock_places"] is None
