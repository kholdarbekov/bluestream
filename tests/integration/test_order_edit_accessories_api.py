"""Admin Edit items with accessories (spec 2026-11-18 §6.14 and §6.20), driven through the real preview and apply
routes with the payload the admin UI sends. A delivered order takes no accessory change; before delivery an addition
beyond what is sellable is refused, by the preview and again by the apply."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from business_app import db as _db
from business_app.models.order import Order, OrderItem
from business_app.services.inventory_service import InventoryService
from shared.enums import OrderStatus, PaymentMethod
from tests.integration._van_stock_helpers import make_accessory, pump, receipt  # noqa: F401  (`pump` is a fixture)

PREVIEW = "/api/v1/admin/orders/{}/edit-preview"
APPLY = "/api/v1/admin/orders/{}/edit"


def _order(user, lines, *, status):
    """An order with `lines` = [(product, quantity)], cash, priced as the catalogue prices it."""
    subtotal = sum(Decimal(str(p.base_price)) * q for p, q in lines)
    order = Order(
        user_id=user.id,
        status=status,
        subtotal=subtotal,
        discount_amount=Decimal("0.00"),
        delivery_fee=Decimal("0.00"),
        total_amount=subtotal,
        payment_method=PaymentMethod.CASH,
        is_paid=False,
        created_at=datetime.now(UTC),
        paid_at=datetime.now(UTC) if status == OrderStatus.DELIVERED else None,
    )
    _db.session.add(order)
    _db.session.flush()
    for product, quantity in lines:
        price = Decimal(str(product.base_price))
        _db.session.add(
            OrderItem(
                order_id=order.id,
                product_id=product.id,
                quantity=quantity,
                unit_price=price,
                discount_amount=Decimal("0.00"),
                total_price=price * quantity,
            )
        )
    _db.session.commit()
    return order


def _body(*lines):
    return {"items": [{"product_id": p.id, "quantity": q} for p, q in lines], "reason": "Customer asked"}


def _preview(client, headers, order, body):
    r = client.post(PREVIEW.format(order.id), json=body, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def _apply(client, headers, order, body):
    return client.post(APPLY.format(order.id), json=body, headers=headers)


def _quantities(order_id):
    return {i.product_id: i.quantity for i in OrderItem.query.filter_by(order_id=order_id)}


def test_adding_a_pump_to_a_delivered_order_is_refused(
    client, db, admin_claim_headers, sample_user, sample_product, pump
):
    order = _order(sample_user, [(sample_product, 2)], status=OrderStatus.DELIVERED)
    body = _body((sample_product, 2), (pump, 1))
    assert "accessory_after_delivery" in _preview(client, admin_claim_headers, order, body)["blocking_reasons"]
    assert _apply(client, admin_claim_headers, order, body).status_code == 400
    assert _quantities(order.id) == {sample_product.id: 2}


@pytest.mark.parametrize("new_quantity", [1, 3, 0])
def test_changing_a_delivered_pump_line_is_refused(
    client, db, admin_claim_headers, sample_user, sample_product, pump, new_quantity
):
    order = _order(sample_user, [(sample_product, 2), (pump, 2)], status=OrderStatus.DELIVERED)
    body = _body((sample_product, 2), (pump, new_quantity))
    assert "accessory_after_delivery" in _preview(client, admin_claim_headers, order, body)["blocking_reasons"]
    assert _apply(client, admin_claim_headers, order, body).status_code == 400
    assert _quantities(order.id) == {sample_product.id: 2, pump.id: 2}


def test_water_edits_after_delivery_are_unchanged(client, db, admin_claim_headers, sample_user, sample_product, pump):
    """The pump line stays as it is: only the water changes, and that is allowed as before."""
    order = _order(sample_user, [(sample_product, 2), (pump, 1)], status=OrderStatus.DELIVERED)
    body = _body((sample_product, 3), (pump, 1))
    preview = _preview(client, admin_claim_headers, order, body)
    assert preview["blocking_reasons"] == []
    assert _apply(client, admin_claim_headers, order, body).status_code == 200
    assert _quantities(order.id) == {sample_product.id: 3, pump.id: 1}


def test_adding_an_unavailable_pump_before_delivery_is_refused(
    client, db, admin_claim_headers, sample_user, sample_product, pump
):
    order = _order(sample_user, [(sample_product, 2)], status=OrderStatus.CONFIRMED)
    body = _body((sample_product, 2), (pump, 1))  # nothing received: sellable is 0
    reasons = _preview(client, admin_claim_headers, order, body)["blocking_reasons"]
    assert reasons == [f"stock_unavailable: {pump.name}"]
    assert _apply(client, admin_claim_headers, order, body).status_code == 400
    assert _quantities(order.id) == {sample_product.id: 2}


def test_an_addition_is_checked_against_what_is_sellable_to_this_order(
    client, db, admin_claim_headers, sample_user, sample_product, pump
):
    """2 in the warehouse, 1 promised to another order and 1 to this one: raising this line to 2 fits (its own unit
    is left out of the count), raising it to 3 does not."""
    assert receipt(client, admin_claim_headers, pump.id, 3).status_code == 201
    _order(sample_user, [(pump, 1)], status=OrderStatus.CONFIRMED)
    order = _order(sample_user, [(pump, 1)], status=OrderStatus.CONFIRMED)
    too_many = _body((pump, 3))
    assert _preview(client, admin_claim_headers, order, too_many)["blocking_reasons"] == [
        f"stock_unavailable: {pump.name}"
    ]
    assert _apply(client, admin_claim_headers, order, too_many).status_code == 400
    fits = _body((pump, 2))
    assert _preview(client, admin_claim_headers, order, fits)["blocking_reasons"] == []
    assert _apply(client, admin_claim_headers, order, fits).status_code == 200
    assert _quantities(order.id) == {pump.id: 2}


def test_lowering_a_pump_line_before_delivery_is_never_refused(
    client, db, admin_claim_headers, sample_user, sample_product, pump
):
    """Nothing is on the shelves, yet taking a unit off an order needs none."""
    order = _order(sample_user, [(sample_product, 2), (pump, 2)], status=OrderStatus.CONFIRMED)
    body = _body((sample_product, 2), (pump, 1))
    assert _preview(client, admin_claim_headers, order, body)["blocking_reasons"] == []
    assert _apply(client, admin_claim_headers, order, body).status_code == 200


def test_the_apply_asks_again_under_the_product_lock(
    client, db, admin_claim_headers, sample_user, sample_product, pump, monkeypatch
):
    """The units run out between the plan and the lock: the apply must refuse with the same reason, writing nothing."""
    assert receipt(client, admin_claim_headers, pump.id, 1).status_code == 201
    order = _order(sample_user, [(sample_product, 2)], status=OrderStatus.CONFIRMED)
    body = _body((sample_product, 2), (pump, 1))
    assert _preview(client, admin_claim_headers, order, body)["blocking_reasons"] == []

    real_lock = InventoryService.lock_product_rows

    def lock_then_another_order_takes_the_unit(product_ids):
        real_lock(product_ids)
        if pump.id in set(product_ids):
            _order(sample_user, [(pump, 1)], status=OrderStatus.CONFIRMED)

    monkeypatch.setattr(InventoryService, "lock_product_rows", staticmethod(lock_then_another_order_takes_the_unit))
    response = _apply(client, admin_claim_headers, order, body)
    assert response.status_code == 400
    assert f"stock_unavailable: {pump.name}" in response.get_data(as_text=True)
    assert _quantities(order.id) == {sample_product.id: 2}
