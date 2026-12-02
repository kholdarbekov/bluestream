"""One answer to "is it low, or out of stock?" (spec 2026-11-18 §6.21, §6.22).

`stock_status(product)` and its SQL twin `stock_status_clause(status)` are the only place the rule lives; the
dashboard, the product list filter, the inventory report, the product payloads and the old low-stock / reorder tasks
all read them. Water is judged on `stock_quantity` against "Alert at" (`min_stock_level`), an accessory on
`VanStockService.sellable` against the same field. Out wins over low: a product at 0 is out, never also low.
"""

import itertools
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.order import Order, OrderItem
from business_app.models.product import Product
from business_app.models.van_stock import StockTransfer, StockTransferLine
from business_app.services.stock_ownership import stock_status, stock_status_clause
from business_app.services.van_stock_service import VanStockService
from business_app.tasks import inventory_tasks
from shared.enums import OrderStatus, PaymentMethod, StockTransferStatus
from tests.integration._van_stock_helpers import make_accessory, make_van, put_on_van
from tests.integration.trip_unit_builders import trip_driver

pytestmark = pytest.mark.integration

_PLATES = itertools.count(100)
STATUSES = ("not_tracked", "out_of_stock", "low_stock", "in_stock")


def _water(db, category, name, *, stock, alert, tracked=True):
    product = Product(
        name=name,
        category_id=category.id,
        size="19L",
        base_price=Decimal("15000.00"),
        stock_quantity=stock,
        min_stock_level=alert,
        max_stock_level=500,
        track_inventory=tracked,
        is_active=True,
    )
    db.session.add(product)
    db.session.commit()
    return product


def _order_for(db, user, product, quantity):
    order = Order(
        user_id=user.id,
        status=OrderStatus.CONFIRMED,
        subtotal=Decimal("1.00"),
        discount_amount=Decimal("0.00"),
        delivery_fee=Decimal("0.00"),
        loyalty_discount=Decimal("0.00"),
        tier_discount=Decimal("0.00"),
        total_amount=Decimal("1.00"),
        payment_method=PaymentMethod.CASH,
        is_paid=False,
        created_at=datetime.now(UTC),
    )
    db.session.add(order)
    db.session.flush()
    db.session.add(
        OrderItem.from_priced_line(
            order.id,
            {
                "product_id": product.id,
                "quantity": quantity,
                "unit_price": Decimal("1.00"),
                "discount_amount": Decimal("0.00"),
                "total_price": Decimal("1.00") * quantity,
            },
        )
    )
    db.session.commit()
    return order


def _accessory(db, name, *, on_van, alert, promised=0, user=None, in_transit=0, transfer=None):
    """An accessory with `on_van` units on a van, `promised` units on an open order, `in_transit` units on a pending
    transfer, and `alert` as its "Alert at"."""
    product = make_accessory(db, name=name)
    product.min_stock_level = alert
    db.session.commit()
    if on_van:
        put_on_van(db, make_van(db, f"V-{name}", f"01{next(_PLATES):03d}AA"), product, on_van)
    if promised:
        _order_for(db, user, product, promised)
    if in_transit:
        db.session.add(StockTransferLine(transfer_id=transfer.id, product_id=product.id, sent=in_transit))
        db.session.commit()
    return product


def _untracked(product, db):
    product.track_inventory = False
    db.session.commit()
    return product


@pytest.fixture
def mixed_catalogue(db, sample_category, sample_user):
    """Every shape the rule must place: water at 0 / at Alert at / above / untracked / no Alert at, and accessories
    at 0 sellable / at or below Alert at / above / over-promised / held only by a pending transfer."""
    sender = trip_driver(db, "Sender", telegram_id="9100001")
    receiver = trip_driver(db, "Receiver", telegram_id="9100002")
    transfer = StockTransfer(
        from_vehicle_id=make_van(db, "From", "01F111FF").id,
        to_vehicle_id=make_van(db, "To", "01T222TT").id,
        sender_user_id=sender.id,
        receiver_user_id=receiver.id,
        status=StockTransferStatus.PENDING.value,
    )
    db.session.add(transfer)
    db.session.commit()
    return {
        "water_out": _water(db, sample_category, "W out", stock=0, alert=10),
        "water_at_alert": _water(db, sample_category, "W at", stock=10, alert=10),
        "water_below": _water(db, sample_category, "W below", stock=3, alert=10),
        "water_above": _water(db, sample_category, "W above", stock=11, alert=10),
        "water_no_alert_zero": _water(db, sample_category, "W no alert 0", stock=0, alert=0),
        "water_no_alert_some": _water(db, sample_category, "W no alert 5", stock=5, alert=0),
        "water_untracked": _water(db, sample_category, "W untracked", stock=0, alert=10, tracked=False),
        "acc_zero": _accessory(db, "A zero", on_van=0, alert=5),
        "acc_at_alert": _accessory(db, "A at alert", on_van=5, alert=5),
        "acc_above": _accessory(db, "A above", on_van=9, alert=5),
        "acc_promised_to_low": _accessory(db, "A promised low", on_van=9, alert=5, promised=6, user=sample_user),
        "acc_over_promised": _accessory(db, "A over", on_van=2, alert=5, promised=5, user=sample_user),
        "acc_in_transit_only": _accessory(db, "A transit", on_van=0, alert=5, in_transit=8, transfer=transfer),
        "acc_untracked": _untracked(_accessory(db, "A untracked", on_van=0, alert=5), db),
    }


def test_python_and_sql_agree_on_every_product(db, mixed_catalogue):
    for status in STATUSES:
        in_sql = {p.id for p in Product.query.filter(stock_status_clause(status))}
        in_python = {p.id for p in Product.query if stock_status(p) == status}
        assert in_sql == in_python, status

    # Every product has exactly one answer.
    answers = {
        p.id: [s for s in STATUSES if p.id in {q.id for q in Product.query.filter(stock_status_clause(s))}]
        for p in Product.query
    }
    assert all(len(found) == 1 for found in answers.values())


def test_the_rule_places_each_shape_where_the_spec_says(db, mixed_catalogue):
    expected = {
        "water_out": "out_of_stock",
        "water_at_alert": "low_stock",
        "water_below": "low_stock",
        "water_above": "in_stock",
        "water_no_alert_zero": "out_of_stock",
        "water_no_alert_some": "in_stock",
        "water_untracked": "not_tracked",
        "acc_zero": "out_of_stock",
        "acc_at_alert": "low_stock",
        "acc_above": "in_stock",
        "acc_promised_to_low": "low_stock",
        "acc_over_promised": "out_of_stock",
        "acc_in_transit_only": "in_stock",
        # An accessory is always tracked: `track_inventory` off changes nothing for it.
        "acc_untracked": "out_of_stock",
    }
    assert {key: stock_status(mixed_catalogue[key]) for key in expected} == expected
    # An accessory is judged on what can still be sold, never on its stored projection.
    over = mixed_catalogue["acc_over_promised"]
    assert VanStockService.sellable(over.id) == -3 and over.stock_quantity == 2


def _find_products(payload):
    def walk(node):
        if isinstance(node, dict):
            if {"low_stock", "out_of_stock", "total_active"} <= set(node):
                return node
            for value in node.values():
                found = walk(value)
                if found:
                    return found
        return None

    return walk(payload)


def test_dashboard_report_list_and_field_agree(client, admin_claim_headers, mixed_catalogue, sample_product):
    # `sample_product` (100 in stock, Alert at 10) joins the catalogue: water above its alert.
    active = [p for p in Product.query.filter_by(is_active=True)]
    low_ids = {p.id for p in active if stock_status(p) == "low_stock"}
    out_ids = {p.id for p in active if stock_status(p) == "out_of_stock"}
    assert low_ids and out_ids

    dashboard = _find_products(
        client.get("/api/v1/admin/dashboard?period=month", headers=admin_claim_headers).get_json()
    )
    assert (dashboard["low_stock"], dashboard["out_of_stock"]) == (len(low_ids), len(out_ids))

    listing = client.get("/api/v1/admin/products?low_stock_only=true&per_page=1", headers=admin_claim_headers)
    assert listing.status_code == 200, listing.get_json()
    assert listing.get_json()["meta"]["total"] == len(low_ids)

    rows = []
    page = 1
    while True:
        resp = client.get(
            f"/api/v1/admin/products?low_stock_only=true&per_page=100&page={page}", headers=admin_claim_headers
        )
        batch = resp.get_json()["data"]["items"]
        rows.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    assert {r["id"] for r in rows} == low_ids
    assert {r["stock_status"] for r in rows} == {"low_stock"}

    every = client.get("/api/v1/admin/products?per_page=100", headers=admin_claim_headers).get_json()["data"]["items"]
    by_id = {r["id"]: r["stock_status"] for r in every}
    assert {i for i, s in by_id.items() if s == "low_stock"} == low_ids
    assert {i for i, s in by_id.items() if s == "out_of_stock"} == out_ids

    report = client.post(
        "/api/v1/admin/reports/generate", json={"report_type": "inventory_report"}, headers=admin_claim_headers
    )
    assert report.status_code == 200, report.get_json()
    body = report.get_json()["data"]["report"]
    assert {item["product_id"] for item in body["low_stock_items"]} == low_ids
    assert body["summary"]["low_stock_count"] == len(low_ids)
    assert body["summary"]["out_of_stock_count"] == len(out_ids)


def test_a_water_product_at_zero_is_out_not_low(client, admin_claim_headers, db, sample_category):
    zero = _water(db, sample_category, "Zero water", stock=0, alert=10)

    assert stock_status(zero) == "out_of_stock"
    low = client.get("/api/v1/admin/products?low_stock_only=true&per_page=100", headers=admin_claim_headers)
    assert zero.id not in {r["id"] for r in low.get_json()["data"]["items"]}
    dashboard = _find_products(
        client.get("/api/v1/admin/dashboard?period=month", headers=admin_claim_headers).get_json()
    )
    assert dashboard["out_of_stock"] == 1 and dashboard["low_stock"] == 0


def test_the_old_ten_unit_line_no_longer_decides_the_inventory_report(client, admin_claim_headers, db, sample_category):
    """The report used to call every product under 10 units low whatever its own Alert at said."""
    _water(db, sample_category, "Few but fine", stock=4, alert=2)

    body = client.post(
        "/api/v1/admin/reports/generate", json={"report_type": "inventory_report"}, headers=admin_claim_headers
    ).get_json()["data"]["report"]

    assert body["low_stock_items"] == [] and body["summary"]["low_stock_count"] == 0


def test_customer_surfaces_publish_only_in_stock_or_low(db, mixed_catalogue):
    from business_app.serializers.product_serializers import is_product_in_stock, is_product_low_stock

    seen = {
        key: (is_product_in_stock(mixed_catalogue[key]), is_product_low_stock(mixed_catalogue[key]))
        for key in (
            "water_out",
            "water_at_alert",
            "water_above",
            "water_untracked",
            "acc_zero",
            "acc_at_alert",
            "acc_over_promised",
            "acc_above",
        )
    }
    assert seen == {
        "water_out": (False, False),
        "water_at_alert": (True, True),
        "water_above": (True, False),
        "water_untracked": (True, False),
        "acc_zero": (False, False),
        # Never "low" to a customer: low means at or under "Alert at", an internal setting (spec §6.6). The admin row
        # keeps the true `stock_status` (`low_stock`, test_the_rule_places_each_shape_where_the_spec_says).
        "acc_at_alert": (True, False),
        "acc_over_promised": (False, False),
        "acc_above": (True, False),
    }


def test_the_old_low_stock_tasks_skip_accessories(db, mixed_catalogue, admin_user):
    accessory_ids = {mixed_catalogue[k].id for k in mixed_catalogue if k.startswith("acc_")}

    with patch("business_app.services.notification_service.NotificationService.send_notification") as send:
        report = inventory_tasks.generate_inventory_report_task.run("daily")
        reorder = inventory_tasks.auto_reorder_products_task.run()
        alert = inventory_tasks.send_low_stock_alert_task.run(mixed_catalogue["acc_at_alert"].id)

    water_active = Product.query.filter(Product.is_active.is_(True), Product.id.notin_(accessory_ids)).count()
    assert report["summary"]["total_products"] == water_active
    assert report["summary"]["low_stock_count"] == sum(
        1 for p in Product.query if p.id not in accessory_ids and stock_status(p) == "low_stock"
    )
    # Exactly the water the rule calls low or out (an untracked one is neither); never an accessory.
    assert {row["product_id"] for row in reorder["products_to_reorder"]} == {
        mixed_catalogue[key].id for key in ("water_out", "water_at_alert", "water_below", "water_no_alert_zero")
    }
    assert reorder["products_to_reorder_count"] == 4
    assert alert.get("skipped") == "accessory"
    # The alert for the accessory sent nothing; the other two tasks' mails name no accessory.
    for call in send.call_args_list:
        data = call.kwargs.get("template_data", {})
        assert data.get("product_id") not in accessory_ids
        for key in ("products_to_reorder", "low_stock_products", "out_of_stock_products"):
            named = {row.get("id", row.get("product_id")) for row in data.get(key, [])}
            assert not named & accessory_ids


def test_get_inventory_status_answers_an_accessory_from_van_stock(db, mixed_catalogue):
    from business_app.services.inventory_service import InventoryService

    over = InventoryService().get_inventory_status(mixed_catalogue["acc_over_promised"].id)
    low = InventoryService().get_inventory_status(mixed_catalogue["acc_promised_to_low"].id)

    assert (over["is_out_of_stock"], over["is_low_stock"], over["is_in_stock"], over["available_quantity"]) == (
        True,
        False,
        False,
        0,
    )
    assert (low["is_out_of_stock"], low["is_low_stock"], low["is_in_stock"], low["available_quantity"]) == (
        False,
        True,
        True,
        3,
    )


def _catalogue_ids(client, **params):
    resp = client.get("/api/v1/products/", query_string={"per_page": 100, **params})
    assert resp.status_code == 200, resp.get_json()
    return {row["id"] for row in resp.get_json()["data"]["items"]}


def test_the_web_catalog_in_stock_filter_is_the_one_rule(client, mixed_catalogue):
    """`in_stock_only` hides exactly the products the rule calls out of stock: water at 0 and an over-promised
    accessory."""
    shown = _catalogue_ids(client, in_stock_only="true")
    everything = _catalogue_ids(client)
    out = {p.id for p in Product.query if stock_status(p) == "out_of_stock"}

    assert out and out <= everything
    assert shown == everything - out
    for key in ("water_out", "acc_over_promised", "acc_zero"):
        assert mixed_catalogue[key].id not in shown
    for key in ("water_above", "water_untracked", "acc_above", "acc_in_transit_only"):
        assert mixed_catalogue[key].id in shown


def test_your_usual_suggestions_use_the_one_rule(client, db, app, sample_user, mixed_catalogue):
    """Delivered history of water at 0, an over-promised accessory and two in-stock products: in_stock follows the rule
    for the water. An accessory is never "your usual" (spec §6.8, Task 28: `OrderService.reorderable_line_clause`), so
    neither accessory is suggested, whatever its stock."""
    keys = ("water_out", "acc_over_promised", "water_above", "acc_above")
    for key in keys:
        _order_for(db, sample_user, mixed_catalogue[key], 1).status = OrderStatus.DELIVERED
    db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(sample_user.id))
    resp = client.get("/api/v1/orders/quick-reorder?limit=10", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200, resp.get_json()
    rows = {r["product_id"]: r["in_stock"] for r in resp.get_json()["data"]["quick_reorder_suggestions"]}
    assert rows == {
        mixed_catalogue["water_out"].id: False,
        mixed_catalogue["water_above"].id: True,
    }
