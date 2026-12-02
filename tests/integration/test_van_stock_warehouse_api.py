"""The warehouse doors of van stock (spec 2026-11-18 §6.12, §6.19, §6.20), through the routes the stock page calls.

Receipts put units in the warehouse; only admins write them off; the page reads what is where and what is still
available to sell (warehouse + vans + in transit - units on open orders). Every write goes through the one ledger.
"""

from datetime import timedelta

import pytest

from business_app.models.product import Product
from business_app.models.van_stock import StockHolding, StockMovement
from business_app.models.vehicle import Vehicle
from business_app.serializers.van_stock_serializers import NOTE_MAX_LENGTH, RECEIPT_REASONS, WRITE_OFF_REASONS
from business_app.services.inventory_service import InventoryService
from business_app.services.van_stock.ledger import StockLedger
from business_app.services.van_stock_service import VanStockService
from business_app.utils import timezone_utils
from business_app.utils.exceptions import ConflictError
from business_app.utils.local_windows import local_date
from shared.enums import OrderStatus, StockMovementType, StockPlace
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures are used by name)
    make_accessory,
    operator_claim_headers,
    put_on_van,
    receipt,
    stock_page,
)
from tests.integration.trip_unit_builders import nineteen, order_with_lines, trip_category, trip_customer

pytestmark = pytest.mark.integration

RECEIPTS = "/api/v1/admin/van-stock/receipts"
WRITE_OFFS = "/api/v1/admin/van-stock/write-offs"
MOVEMENTS = "/api/v1/admin/van-stock/movements"
ORDER_STATUS = "/api/v1/admin/orders/{}/status"


def _van(db, name="Damas"):
    van = Vehicle(name=name, plate_number=None, is_active=True)
    db.session.add(van)
    db.session.commit()
    return van


def _row(page, product_id):
    return next(row for row in page["products"] if row["product_id"] == product_id)


def _movements(client, headers, **params):
    r = client.get(MOVEMENTS, query_string=params, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def _write_off(client, headers, product_id, quantity, reason="damaged", note="Dropped from the shelf"):
    return client.post(
        WRITE_OFFS,
        json={"product_id": product_id, "quantity": quantity, "reason": reason, "note": note},
        headers=headers,
    )


def test_a_receipt_puts_units_in_the_warehouse(client, db, manager_claim_headers):
    pump = make_accessory(db)
    assert receipt(client, manager_claim_headers, pump.id, 5).status_code == 201
    page = stock_page(client, manager_claim_headers)
    row = _row(page, pump.id)
    assert (row["warehouse"], row["available"], row["over_promised"]) == (5, 5, False)
    assert row == {
        "product_id": pump.id,
        "name": "Qo'l nasosi",
        "warehouse": 5,
        "on_vans": 0,
        "in_transit": 0,
        "in_cases": 0,
        "on_open_orders": 0,
        "available": 5,
        "alert_at": 0,
        "over_promised": False,
    }
    db.session.expire_all()
    assert db.session.get(Product, pump.id).stock_quantity == 5  # the projection
    # One flag: the page reads /auth/permissions can_write_off_stock, never a flag of its own here.
    assert "can_write_off" not in page and "can_write_off_stock" not in page
    assert page["vans"] == [] and page["open_cases_count"] == 0
    assert page["warehouse"] == {"last_count": None}
    # The Receive / Write off dialogs' choices, published from the routes' own rules (van_stock_serializers.py).
    assert page["receipt_reasons"] == list(RECEIPT_REASONS) == ["supplier", "already_in_stock"]
    assert page["write_off_reasons"] == list(WRITE_OFF_REASONS) == ["damaged", "lost", "theft_reported", "entry_error"]
    assert page["note_max_length"] == NOTE_MAX_LENGTH == 1000

    [movement] = _movements(client, manager_claim_headers, product_id=pump.id)["items"]
    assert (movement["type"], movement["quantity"], movement["from_place"], movement["to_place"]) == (
        "receipt",
        5,
        "outside",
        "warehouse",
    )
    assert movement["reason"] == "supplier"


def test_a_receipt_of_water_is_refused(client, db, manager_claim_headers):
    water = nineteen(db, trip_category(db))
    r = receipt(client, manager_claim_headers, water.id, 5)
    assert (r.status_code, r.get_json()["error_code"]) == (400, "STOCK_PRODUCT_NOT_ACCESSORY")
    db.session.expire_all()
    assert StockMovement.query.count() == 0 and StockHolding.query.count() == 0
    assert db.session.get(Product, water.id).stock_quantity == 1000  # water keeps its own number


def test_a_receipt_body_is_checked(client, db, manager_claim_headers, operator_claim_headers):
    pump = make_accessory(db)
    for body in (
        {"product_id": pump.id, "quantity": 0, "reason": "supplier"},
        {"product_id": pump.id, "quantity": 2, "reason": "gift"},
        {"product_id": pump.id, "reason": "supplier"},
    ):
        assert client.post(RECEIPTS, json=body, headers=manager_claim_headers).status_code == 400, body
    r = client.post(
        RECEIPTS,
        json={"product_id": pump.id, "quantity": 1, "reason": "already_in_stock"},
        headers=operator_claim_headers,
    )
    assert r.status_code == 403
    assert StockMovement.query.count() == 0


def test_write_off_is_admin_only(client, db, manager_claim_headers, admin_claim_headers):
    pump = make_accessory(db)
    receipt(client, manager_claim_headers, pump.id, 5)

    assert _write_off(client, manager_claim_headers, pump.id, 2).status_code == 403
    r = _write_off(client, admin_claim_headers, pump.id, 2)
    assert r.status_code == 201, r.get_json()

    assert _row(stock_page(client, admin_claim_headers), pump.id)["warehouse"] == 3
    db.session.expire_all()
    assert db.session.get(Product, pump.id).stock_quantity == 3
    [write_off] = _movements(client, admin_claim_headers, type="write_off")["items"]
    assert (write_off["reason"], write_off["unit_price"], write_off["quantity"]) == ("damaged", 60000.0, 2)
    assert (write_off["from_place"], write_off["to_place"], write_off["notes"]) == (
        "warehouse",
        "written_off",
        "Dropped from the shelf",
    )


def test_write_off_reason_is_one_a_person_picks(client, db, manager_claim_headers, admin_claim_headers):
    pump = make_accessory(db)
    receipt(client, manager_claim_headers, pump.id, 5)
    # "charged" is set only by a charge decision, never typed here.
    assert _write_off(client, admin_claim_headers, pump.id, 1, reason="charged").status_code == 400
    for reason in ("damaged", "lost", "theft_reported", "entry_error"):
        assert _write_off(client, admin_claim_headers, pump.id, 1, reason=reason).status_code == 201, reason
    assert _row(stock_page(client, admin_claim_headers), pump.id)["warehouse"] == 1


def test_writing_off_more_than_the_warehouse_holds_is_refused(client, db, manager_claim_headers, admin_claim_headers):
    pump = make_accessory(db)
    receipt(client, manager_claim_headers, pump.id, 2)
    r = _write_off(client, admin_claim_headers, pump.id, 3)
    assert (r.status_code, r.get_json()["error_code"]) == (409, "STOCK_ACTION_BLOCKED")
    assert r.get_json()["details"] == {"block_code": "balance_below_zero", "product_id": pump.id}
    # Nothing written.
    db.session.expire_all()
    assert StockMovement.query.count() == 1
    assert _row(stock_page(client, admin_claim_headers), pump.id)["warehouse"] == 2
    assert db.session.get(Product, pump.id).stock_quantity == 2


def test_an_open_order_holds_its_units(client, db, manager_claim_headers, admin_claim_headers):
    pump = make_accessory(db)
    receipt(client, manager_claim_headers, pump.id, 5)
    order = order_with_lines(db, trip_customer(db), [(pump, 2)], status=OrderStatus.PENDING)

    row = _row(stock_page(client, manager_claim_headers), pump.id)
    assert (row["warehouse"], row["on_open_orders"], row["available"]) == (5, 2, 3)
    assert VanStockService.sellable(pump.id) == 3
    assert VanStockService.sellable(pump.id, exclude_order_id=order.id) == 5

    r = client.put(
        ORDER_STATUS.format(order.id),
        json={"status": "cancelled", "reason": "Customer changed his mind"},
        headers=admin_claim_headers,
    )
    assert r.status_code == 200, r.get_json()
    row = _row(stock_page(client, manager_claim_headers), pump.id)
    assert (row["on_open_orders"], row["available"]) == (0, 5)


def test_more_promised_than_held_shows_over_promised(client, db, manager_claim_headers):
    pump = make_accessory(db)
    receipt(client, manager_claim_headers, pump.id, 1)
    order_with_lines(db, trip_customer(db), [(pump, 1), (pump, 1)], status=OrderStatus.CONFIRMED)
    row = _row(stock_page(client, manager_claim_headers), pump.id)
    assert (row["on_open_orders"], row["available"], row["over_promised"]) == (2, -1, True)


def test_units_on_a_van_are_on_vans_and_available(client, db, manager_claim_headers):
    pump = make_accessory(db)
    van = _van(db)
    put_on_van(db, van, pump, 3)
    row = _row(stock_page(client, manager_claim_headers), pump.id)
    assert (row["warehouse"], row["on_vans"], row["available"]) == (0, 3, 3)
    assert VanStockService.sellable_many([pump.id]) == {pump.id: 3}
    db.session.expire_all()
    assert db.session.get(Product, pump.id).stock_quantity == 3


def test_the_movements_list_filters(client, db, manager_claim_headers, admin_claim_headers):
    pump = make_accessory(db)
    handle = make_accessory(db, name="Ko'tarish dastagi", price=30000)
    van = _van(db)
    receipt(client, manager_claim_headers, pump.id, 5)
    receipt(client, manager_claim_headers, handle.id, 4)
    put_on_van(db, van, pump, 2)  # a receipt and a load
    _write_off(client, admin_claim_headers, handle.id, 1)

    every = _movements(client, manager_claim_headers)
    assert every["total"] == 5 and len(every["items"]) == 5
    # Newest first.
    assert every["items"][0]["type"] == "write_off"

    by_product = _movements(client, manager_claim_headers, product_id=handle.id)["items"]
    assert [m["type"] for m in by_product] == ["write_off", "receipt"]
    assert {m["product_name"] for m in by_product} == {"Ko'tarish dastagi"}

    [load] = _movements(client, manager_claim_headers, vehicle_id=van.id)["items"]
    assert (load["type"], load["to_vehicle_id"], load["to_vehicle_name"], load["quantity"]) == (
        "load",
        van.id,
        "Damas",
        2,
    )
    assert [m["type"] for m in _movements(client, manager_claim_headers, type="receipt")["items"]] == ["receipt"] * 3

    today = local_date(timezone_utils.get_utc_now())
    yesterday = (today - timedelta(days=1)).isoformat()
    assert (
        _movements(client, manager_claim_headers, start_date=today.isoformat(), end_date=today.isoformat())["total"]
        == 5
    )
    assert _movements(client, manager_claim_headers, start_date=yesterday, end_date=yesterday)["total"] == 0
    # The accountable driver is recorded from Task 5 on; a driver with no movement filters to nothing.
    assert _movements(client, manager_claim_headers, driver_id=999999)["total"] == 0

    paged = _movements(client, manager_claim_headers, per_page=2, page=3)
    assert (paged["page"], paged["per_page"], paged["total"], len(paged["items"])) == (3, 2, 5, 1)

    bad = client.get(MOVEMENTS, query_string={"type": "teleport"}, headers=manager_claim_headers)
    assert bad.status_code == 400


def test_the_page_and_the_movements_are_for_the_office_only(client, db, operator_claim_headers):
    assert client.get("/api/v1/admin/van-stock", headers=operator_claim_headers).status_code == 403
    assert client.get(MOVEMENTS, headers=operator_claim_headers).status_code == 403


# --- The ledger's own contract (the single writer every stock action goes through) ---


def _receive(product, quantity, **kwargs):
    return StockLedger.move(
        product.id,
        quantity,
        StockMovementType.RECEIPT,
        from_place=StockPlace.OUTSIDE,
        to_place=StockPlace.WAREHOUSE,
        actor_user_id=None,
        **kwargs,
    )


def test_a_replayed_key_returns_the_first_movement(db):
    pump = make_accessory(db)
    InventoryService.lock_product_rows([pump.id])
    first = _receive(pump, 2, idempotency_key="receipt:test:1")
    again = _receive(pump, 2, idempotency_key="receipt:test:1")
    db.session.commit()
    assert again.id == first.id
    assert StockMovement.query.count() == 1
    assert StockHolding.query.filter_by(product_id=pump.id, place="warehouse").one().quantity == 2


def test_a_movement_without_a_key_gets_its_own(db):
    pump = make_accessory(db)
    InventoryService.lock_product_rows([pump.id])
    a, b = _receive(pump, 1), _receive(pump, 1)
    db.session.commit()
    assert a.idempotency_key and b.idempotency_key and a.idempotency_key != b.idempotency_key


def test_the_ledger_moves_only_a_product_whose_row_this_transaction_locked(db):
    pump = make_accessory(db)
    handle = make_accessory(db, name="Ko'tarish dastagi")
    # A plain read is not the lock.
    db.session.get(Product, pump.id)
    with pytest.raises(AssertionError):
        _receive(pump, 1)
    db.session.rollback()
    # Another product's lock is not this one's.
    InventoryService.lock_product_rows([handle.id])
    with pytest.raises(AssertionError):
        _receive(pump, 1)
    db.session.rollback()
    # A lock taken in an earlier transaction is gone with it.
    InventoryService.lock_product_rows([pump.id])
    db.session.commit()
    with pytest.raises(AssertionError):
        _receive(pump, 1)
    db.session.rollback()
    assert StockMovement.query.count() == 0


# --- Fix round 1: unknown products, the page's own key, and a key reused for something else ---


def test_an_unknown_product_is_404_on_both_doors(client, db, manager_claim_headers, admin_claim_headers):
    r = receipt(client, manager_claim_headers, 999999, 1)
    assert (r.status_code, r.get_json()["error_code"]) == (404, "STOCK_PRODUCT_NOT_FOUND")
    r = _write_off(client, admin_claim_headers, 999999, 1)
    assert (r.status_code, r.get_json()["error_code"]) == (404, "STOCK_PRODUCT_NOT_FOUND")
    assert StockMovement.query.count() == 0 and StockHolding.query.count() == 0


def _keyed_receipt(client, headers, product_id, quantity, key):
    return client.post(
        RECEIPTS,
        json={"product_id": product_id, "quantity": quantity, "reason": "supplier", "note": "", "idempotency_key": key},
        headers=headers,
    )


def test_a_receipt_posted_twice_with_one_key_is_recorded_once(client, db, manager_claim_headers):
    pump = make_accessory(db)
    first = _keyed_receipt(client, manager_claim_headers, pump.id, 5, "page-click-1")
    again = _keyed_receipt(client, manager_claim_headers, pump.id, 5, "page-click-1")
    assert (first.status_code, again.status_code) == (201, 201)
    assert again.get_json()["data"]["id"] == first.get_json()["data"]["id"]
    assert StockMovement.query.count() == 1
    assert _row(stock_page(client, manager_claim_headers), pump.id)["warehouse"] == 5
    db.session.expire_all()
    assert db.session.get(Product, pump.id).stock_quantity == 5


def test_receipt_and_write_off_keys_do_not_collide(client, db, manager_claim_headers, admin_claim_headers):
    pump = make_accessory(db)
    assert _keyed_receipt(client, manager_claim_headers, pump.id, 5, "k1").status_code == 201
    r = client.post(
        WRITE_OFFS,
        json={"product_id": pump.id, "quantity": 1, "reason": "lost", "idempotency_key": "k1"},
        headers=admin_claim_headers,
    )
    assert r.status_code == 201, r.get_json()
    assert _row(stock_page(client, admin_claim_headers), pump.id)["warehouse"] == 4


def test_a_key_reused_for_another_receipt_is_refused(client, db, manager_claim_headers):
    pump = make_accessory(db)
    assert _keyed_receipt(client, manager_claim_headers, pump.id, 5, "page-click-1").status_code == 201
    r = _keyed_receipt(client, manager_claim_headers, pump.id, 6, "page-click-1")
    assert (r.status_code, r.get_json()["error_code"]) == (409, "STOCK_ACTION_BLOCKED")
    assert r.get_json()["details"] == {"block_code": "idempotency_key_reused"}
    assert StockMovement.query.count() == 1
    assert _row(stock_page(client, manager_claim_headers), pump.id)["warehouse"] == 5


def test_a_page_key_is_at_most_64_characters(client, db, manager_claim_headers):
    pump = make_accessory(db)
    assert _keyed_receipt(client, manager_claim_headers, pump.id, 1, "k" * 65).status_code == 400
    assert _keyed_receipt(client, manager_claim_headers, pump.id, 1, "k" * 64).status_code == 201


def test_the_ledger_refuses_a_key_replayed_for_another_product_or_type(db):
    pump = make_accessory(db)
    handle = make_accessory(db, name="Ko'tarish dastagi")
    InventoryService.lock_product_rows([pump.id, handle.id])
    _receive(pump, 2, idempotency_key="k:1")
    with pytest.raises(ConflictError) as other_product:
        _receive(handle, 2, idempotency_key="k:1")
    assert other_product.value.details == {"block_code": "idempotency_key_reused"}
    with pytest.raises(ConflictError) as other_type:
        StockLedger.move(
            pump.id,
            2,
            StockMovementType.FOUND,
            from_place=StockPlace.OUTSIDE,
            to_place=StockPlace.WAREHOUSE,
            actor_user_id=None,
            idempotency_key="k:1",
        )
    assert other_type.value.error_code == "STOCK_ACTION_BLOCKED"
    db.session.rollback()


def test_the_ledger_refuses_a_key_longer_than_the_column(db):
    pump = make_accessory(db)
    InventoryService.lock_product_rows([pump.id])
    with pytest.raises(ValueError):
        _receive(pump, 1, idempotency_key="k" * 129)
    _receive(pump, 1, idempotency_key="k" * 128)
    db.session.rollback()
