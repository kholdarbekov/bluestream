"""One answer to "is it low, or out of stock?" (spec 2026-11-18 §6.21, §6.22).

`stock_status(product)` and its SQL twin `stock_status_clause(status)` are the only place the rule lives; the
dashboard, the product list filter, the inventory report, the product payloads and the old low-stock / reorder tasks
all read them. Water is judged on `stock_quantity` against "Alert at" (`min_stock_level`), an accessory on
`VanStockService.sellable` and a marking-code product on its live pool of AVAILABLE codes (spec 2026-12-02 §11, B17;
its stored `stock_quantity` is a projection that goes stale) against the same field. Out wins over low: a product at
0 is out, never also low.
"""

import itertools
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.product import Product, ProductFiscalProfile, ProductMarkingCode
from business_app.models.van_stock import StockTransfer, StockTransferLine
from business_app.serializers.product_serializers import is_product_in_stock
from business_app.services.notification_service import NotificationService
from business_app.services.stock_ownership import stock_status, stock_status_clause
from business_app.services.van_stock_service import VanStockService
from business_app.tasks import inventory_tasks
from shared.enums import MarkingCodeStatus, OrderStatus, StockTransferStatus, UserStatus
from tests.integration._van_stock_helpers import make_accessory, make_van, put_on_van
from tests.integration.stock_rule_builders import order_for, water_product
from tests.integration.trip_unit_builders import trip_driver

pytestmark = pytest.mark.integration

_PLATES = itertools.count(100)
STATUSES = ("not_tracked", "out_of_stock", "low_stock", "in_stock")


def _marked(db, category, name, *, stock, alert, available, reserved=0, tracked=True):
    """Water sold with marking codes: its stored `stock_quantity` is `stock` (a projection that may lie), its live pool
    is `available` AVAILABLE codes, and `reserved` more codes are already drawn by orders (not in the pool)."""
    product = water_product(db, category, name, stock=stock, alert=alert, tracked=tracked)
    db.session.add(
        ProductFiscalProfile(
            product_id=product.id, fiscalization_enabled=True, requires_marking_codes=True, spic=f"SPIC-{product.id}"
        )
    )
    slug = name.replace(" ", "-")
    db.session.add_all(
        [
            ProductMarkingCode(product_id=product.id, code=f"{slug}-A{i}", status=MarkingCodeStatus.AVAILABLE)
            for i in range(available)
        ]
        + [
            ProductMarkingCode(product_id=product.id, code=f"{slug}-R{i}", status=MarkingCodeStatus.RESERVED)
            for i in range(reserved)
        ]
    )
    db.session.commit()
    return product


def _accessory(db, name, *, on_van, alert, promised=0, user=None, in_transit=0, transfer=None):
    """An accessory with `on_van` units on a van, `promised` units on an open order, `in_transit` units on a pending
    transfer, and `alert` as its "Alert at"."""
    product = make_accessory(db, name=name)
    product.min_stock_level = alert
    db.session.commit()
    if on_van:
        put_on_van(db, make_van(db, f"V-{name}", f"01{next(_PLATES):03d}AA"), product, on_van)
    if promised:
        order_for(db, user, product, promised)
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
    at 0 sellable / at or below Alert at / above / over-promised / held only by a pending transfer, and marking-code
    water whose stored column lies about its live pool (low pool, full pool, empty pool with codes drawn)."""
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
        "water_out": water_product(db, sample_category, "W out", stock=0, alert=10),
        "water_at_alert": water_product(db, sample_category, "W at", stock=10, alert=10),
        "water_below": water_product(db, sample_category, "W below", stock=3, alert=10),
        "water_above": water_product(db, sample_category, "W above", stock=11, alert=10),
        "water_no_alert_zero": water_product(db, sample_category, "W no alert 0", stock=0, alert=0),
        "water_no_alert_some": water_product(db, sample_category, "W no alert 5", stock=5, alert=0),
        "water_untracked": water_product(db, sample_category, "W untracked", stock=0, alert=10, tracked=False),
        "acc_zero": _accessory(db, "A zero", on_van=0, alert=5),
        "acc_at_alert": _accessory(db, "A at alert", on_van=5, alert=5),
        "acc_above": _accessory(db, "A above", on_van=9, alert=5),
        "acc_promised_to_low": _accessory(db, "A promised low", on_van=9, alert=5, promised=6, user=sample_user),
        "acc_over_promised": _accessory(db, "A over", on_van=2, alert=5, promised=5, user=sample_user),
        "acc_in_transit_only": _accessory(db, "A transit", on_van=0, alert=5, in_transit=8, transfer=transfer),
        "acc_untracked": _untracked(_accessory(db, "A untracked", on_van=0, alert=5), db),
        "mc_pool_low": _marked(db, sample_category, "MC low", stock=50, alert=10, available=3),
        "mc_pool_ok": _marked(db, sample_category, "MC ok", stock=0, alert=10, available=20),
        "mc_pool_empty": _marked(db, sample_category, "MC empty", stock=30, alert=10, available=0, reserved=2),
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
        # A marking-code product is judged on its live pool of AVAILABLE codes, never on the stored column.
        "mc_pool_low": "low_stock",
        "mc_pool_ok": "in_stock",
        "mc_pool_empty": "out_of_stock",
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
    # The marking-code shapes land where their live pool puts them, whatever the stored column says.
    assert mixed_catalogue["mc_pool_low"].id in low_ids and mixed_catalogue["mc_pool_empty"].id in out_ids
    assert mixed_catalogue["mc_pool_ok"].id not in low_ids | out_ids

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


def test_the_inventory_report_counts_an_accessory_at_what_is_left_to_sell(
    client, admin_claim_headers, db, sample_user
):
    """A3-07: the report's `current_stock` of an accessory is its sellable (`VanStockService.sellable`: on the vans
    less what open orders hold), never its stored projection. 4 on a van, 1 held by an open order: 3 left to sell."""
    held = _accessory(db, "A held", on_van=4, alert=0, promised=1, user=sample_user)
    assert held.stock_quantity == 4  # the stored projection: what is on the van

    report = client.post(
        "/api/v1/admin/reports/generate", json={"report_type": "inventory_report"}, headers=admin_claim_headers
    )

    assert report.status_code == 200, report.get_json()
    [row] = [item for item in report.get_json()["data"]["report"]["inventory"] if item["product_id"] == held.id]
    assert row["current_stock"] == 3


def test_a_water_product_at_zero_is_out_not_low(client, admin_claim_headers, db, sample_category):
    zero = water_product(db, sample_category, "Zero water", stock=0, alert=10)

    assert stock_status(zero) == "out_of_stock"
    low = client.get("/api/v1/admin/products?low_stock_only=true&per_page=100", headers=admin_claim_headers)
    assert zero.id not in {r["id"] for r in low.get_json()["data"]["items"]}
    dashboard = _find_products(
        client.get("/api/v1/admin/dashboard?period=month", headers=admin_claim_headers).get_json()
    )
    assert dashboard["out_of_stock"] == 1 and dashboard["low_stock"] == 0


def test_the_old_ten_unit_line_no_longer_decides_the_inventory_report(client, admin_claim_headers, db, sample_category):
    """The report used to call every product under 10 units low whatever its own Alert at said."""
    water_product(db, sample_category, "Few but fine", stock=4, alert=2)

    body = client.post(
        "/api/v1/admin/reports/generate", json={"report_type": "inventory_report"}, headers=admin_claim_headers
    ).get_json()["data"]["report"]

    assert body["low_stock_items"] == [] and body["summary"]["low_stock_count"] == 0


def test_customer_surfaces_publish_only_in_stock_or_low(db, mixed_catalogue):
    from business_app.serializers.product_serializers import is_product_low_stock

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
            "mc_pool_empty",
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
        # A marking-code product's empty pool gates only orders that draw a code: a customer still sees it in stock.
        "mc_pool_empty": (True, False),
    }


def test_the_old_low_stock_tasks_skip_accessories(db, mixed_catalogue, admin_user):
    accessory_ids = {mixed_catalogue[k].id for k in mixed_catalogue if k.startswith("acc_")}
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()

    with patch("business_app.services.notification_service.NotificationService.send_notification") as send:
        report = inventory_tasks.generate_inventory_report_task.run("daily")
        reorder = inventory_tasks.auto_reorder_products_task.run()
        alert = inventory_tasks.send_low_stock_alert_task.run(mixed_catalogue["acc_at_alert"].id)

    water_active = Product.query.filter(Product.is_active.is_(True), Product.id.notin_(accessory_ids)).count()
    assert report["summary"]["total_products"] == water_active
    assert report["summary"]["low_stock_count"] == sum(
        1 for p in Product.query if p.id not in accessory_ids and stock_status(p) == "low_stock"
    )
    # Exactly the water the rule calls low or out (an untracked one is neither; a marking-code one on its live pool);
    # never an accessory. The task returns only the first 5 rows; the admins' mail carries them all.
    mailed = [c.kwargs["template_data"] for c in send.call_args_list if c.args[1:] == ("reorder_suggestions",)]
    assert [admin_user.id] == [c.args[0] for c in send.call_args_list if c.args[1:] == ("reorder_suggestions",)]
    assert {row["product_id"] for row in mailed[0]["products_to_reorder"]} == {
        mixed_catalogue[key].id
        for key in ("water_out", "water_at_alert", "water_below", "water_no_alert_zero", "mc_pool_low", "mc_pool_empty")
    }
    assert reorder["products_to_reorder_count"] == 6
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
    accessory. A marking-code product keeps its customer exemption (`stock_ownership.marking_codes_owned_clause`):
    its empty pool gates only orders that draw a code, so it stays findable."""
    shown = _catalogue_ids(client, in_stock_only="true")
    everything = _catalogue_ids(client)
    out = {p.id for p in Product.query if not is_product_in_stock(p)}

    assert out and out <= everything
    assert shown == everything - out
    for key in ("water_out", "acc_over_promised", "acc_zero"):
        assert mixed_catalogue[key].id not in shown
    for key in ("water_above", "water_untracked", "acc_above", "acc_in_transit_only", "mc_pool_empty", "mc_pool_low"):
        assert mixed_catalogue[key].id in shown


def test_your_usual_suggestions_use_the_one_rule(client, db, app, sample_user, mixed_catalogue):
    """Delivered history of water at 0, an over-promised accessory and two in-stock products: in_stock follows the rule
    for the water. An accessory is never "your usual" (spec §6.8, Task 28: `OrderService.reorderable_line_clause`), so
    neither accessory is suggested, whatever its stock."""
    keys = ("water_out", "acc_over_promised", "water_above", "acc_above")
    for key in keys:
        order_for(db, sample_user, mixed_catalogue[key], 1).status = OrderStatus.DELIVERED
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


def test_a_marking_code_rows_number_and_colour_agree(client, admin_claim_headers, mixed_catalogue):
    """The admin row's Stock tag shows the live pool and colours THAT number (B17): before, the number was the pool
    and the colour the stale stored column."""
    rows = client.get("/api/v1/admin/products?per_page=100", headers=admin_claim_headers).get_json()["data"]["items"]
    by_id = {
        r["id"]: (r["available_quantity"], r["stock_quantity"], r["stock_status"], r.get("days_of_stock")) for r in rows
    }

    # `days_of_stock` divides the same pool (placeholder velocity 1 a day); an empty pool has none, whatever the
    # column says (50 and 30 here).
    assert {key: by_id[mixed_catalogue[key].id] for key in ("mc_pool_low", "mc_pool_ok", "mc_pool_empty")} == {
        "mc_pool_low": (3, 3, "low_stock", 3),
        "mc_pool_ok": (20, 20, "in_stock", 20),
        "mc_pool_empty": (0, 0, "out_of_stock", None),
    }


def test_an_over_promised_accessory_reads_zero_and_names_the_over_promise(client, admin_claim_headers, mixed_catalogue):
    """3 on hand, 5 on open orders: the admin row never prints -2; it reads 0, names the 2 promised beyond stock and
    stays out of stock (judged on the raw number). Every other row promises nothing beyond its stock (owner-decisions
    O17)."""
    from business_app.services.van_stock_service import VanStockService

    over = mixed_catalogue["acc_over_promised"]
    assert VanStockService.sellable(over.id) == -3  # 2 on the van, 5 promised (the reports still read this)

    rows = client.get("/api/v1/admin/products?per_page=100", headers=admin_claim_headers).get_json()["data"]["items"]
    by_id = {r["id"]: r for r in rows}

    row = by_id[over.id]
    assert (row["available_quantity"], row["over_promised"], row["stock_status"]) == (0, 3, "out_of_stock")
    assert row.get("days_of_stock") is None
    assert [r["name"] for r in rows if r["available_quantity"] is not None and r["available_quantity"] < 0] == []
    assert {r["name"]: r["over_promised"] for r in rows if r["over_promised"]} == {"A over": 3}


class _FixedClock(datetime):
    """The report's clock, pinned so its `generated_at` can be asserted exactly."""

    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 2, 6, 0, tzinfo=UTC)


def test_the_daily_inventory_report_counts_the_live_pool(db, sample_category, admin_user):
    """`generate_inventory_report_task` (beat, daily) mails the admins the marking-code products as their live pool
    puts them: low at 3 codes left although the column says 50, out at 0 codes although it says 30."""
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    low = _marked(db, sample_category, "Report low", stock=50, alert=10, available=3)
    _marked(db, sample_category, "Report ok", stock=0, alert=10, available=20)
    empty = _marked(db, sample_category, "Report empty", stock=30, alert=10, available=0, reserved=2)

    with (
        patch.object(NotificationService, "send_notification", autospec=True) as send,
        patch.object(inventory_tasks, "datetime", _FixedClock),
    ):
        result = inventory_tasks.generate_inventory_report_task.run("daily")

    template_data = {
        "report_type": "daily",
        "generated_at": "2026-12-02T06:00:00+00:00",
        "total_products": 3,
        "low_stock_count": 1,
        "out_of_stock_count": 1,
        # 15 000 a unit × (3 + 20 + 0) codes in the pools; the stored columns would say 15 000 × 80.
        "total_inventory_value": 345000.0,
        "low_stock_products": [{"id": low.id, "name": "Report low", "sku": None, "stock": 3, "min_level": 10}],
        "out_of_stock_products": [{"id": empty.id, "name": "Report empty", "sku": None, "stock": 0}],
    }
    assert [(c.args[1:], c.kwargs) for c in send.call_args_list] == [
        ((admin_user.id, "inventory_report"), {"template_data": template_data})
    ]
    assert result["summary"] == {
        "total_products": 3,
        "low_stock_count": 1,
        "out_of_stock_count": 1,
        "total_inventory_value": 345000.0,
    }


def test_an_untracked_marking_code_product_stays_not_tracked(db, sample_category):
    """B17 changes the number judged, not who is tracked: `track_inventory` off is `not_tracked` in Python and SQL,
    even for a marking-code product with an empty pool."""
    untracked = _marked(db, sample_category, "MC untracked", stock=0, alert=10, available=0, tracked=False)

    assert stock_status(untracked) == "not_tracked"
    in_sql = {s for s in STATUSES if Product.query.filter(stock_status_clause(s), Product.id == untracked.id).count()}
    assert in_sql == {"not_tracked"}


def test_the_inventory_status_route_answers_a_marking_code_product_from_its_pool(
    client, admin_claim_headers, db, sample_category, monkeypatch
):
    """`GET /admin/inventory/<id>/status`: a marking-code product's stock is its live pool and no Redis hold is
    subtracted from it (its codes are drawn from the pool itself); a manual product's hold still is."""
    from business_app.services.inventory_service import get_inventory_service
    from shared.redis_keyspace import RedisKeyspace
    from tests.unit.test_inventory_service import _FakeRedis

    marked = _marked(db, sample_category, "Route MC", stock=50, alert=10, available=3)
    manual = water_product(db, sample_category, "Route manual", stock=10, alert=2)
    holds = _FakeRedis()
    holds.setex(RedisKeyspace.inventory_reservation(7001, marked.id), 1800, "2")
    holds.setex(RedisKeyspace.inventory_reservation(7002, manual.id), 1800, "4")
    monkeypatch.setattr(get_inventory_service(), "redis_client", holds)

    def status_of(product):
        resp = client.get(f"/api/v1/admin/inventory/{product.id}/status", headers=admin_claim_headers)
        assert resp.status_code == 200, resp.get_json()
        body = resp.get_json()["data"]
        return (body["current_stock"], body["reserved_quantity"], body["available_quantity"], body["is_low_stock"])

    assert status_of(marked) == (3, 0, 3, True)
    assert status_of(manual) == (10, 4, 6, False)
