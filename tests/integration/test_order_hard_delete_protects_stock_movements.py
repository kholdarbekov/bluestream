"""An order a van's stock left for cannot be hard-deleted (spec 2026-11-18 §6.12).

No HTTP route hard-deletes an order: the one entry is `OrderDeletionService.delete_order_by_number`, as
`scripts/delete_order_by_number.py` calls it. The real service runs against the real tables.
"""

from decimal import Decimal

import pytest

from business_app.models.order import Order
from business_app.models.van_stock import StockMovement
from business_app.models.vehicle import Vehicle
from business_app.services.order_deletion_service import (
    PROTECTED_REFUSALS,
    STOCK_MOVEMENT_PROTECTED_REFUSAL,
    OrderDeletionService,
)
from shared.enums import StockMovementType, StockPlace
from tests.integration._van_stock_helpers import make_accessory
from tests.unit.test_order_deletion_service import _create_order

pytestmark = pytest.mark.integration


def _deliver_one_pump(db, user, order_number):
    order = _create_order(user_id=user.id, order_number=order_number, amount=Decimal("60000.00"))
    pump = make_accessory(db)
    van = Vehicle(name=f"Damas {order_number}")
    db.session.add(van)
    db.session.flush()
    db.session.add(
        StockMovement(
            product_id=pump.id,
            quantity=1,
            movement_type=StockMovementType.DELIVERY.value,
            from_place=StockPlace.VEHICLE.value,
            from_vehicle_id=van.id,
            to_place=StockPlace.ORDER.value,
            order_id=order.id,
            idempotency_key=f"deliver:{order.id}:{pump.id}",
        )
    )
    db.session.commit()
    return order.id


def test_an_order_with_stock_movements_cannot_be_hard_deleted(db, sample_user):
    order_id = _deliver_one_pump(db, sample_user, "SM_000901_26")
    service = OrderDeletionService()

    dry_run = service.delete_order_by_number("SM_000901_26", apply_changes=False)
    assert dry_run["refused"] == STOCK_MOVEMENT_PROTECTED_REFUSAL == PROTECTED_REFUSALS["stock_movements"]
    assert dry_run["rows_by_table"]["stock_movements"] == 1

    with pytest.raises(RuntimeError) as refused:
        service.delete_order_by_number("SM_000901_26", apply_changes=True)
    assert str(refused.value) == STOCK_MOVEMENT_PROTECTED_REFUSAL

    db.session.expire_all()
    assert Order.query.filter_by(id=order_id).count() == 1
    assert StockMovement.query.filter_by(order_id=order_id).count() == 1


def test_an_order_without_stock_movements_is_still_deleted(db, sample_user):
    order = _create_order(user_id=sample_user.id, order_number="SM_000902_26", amount=Decimal("60000.00"))
    db.session.commit()
    order_id = order.id

    result = OrderDeletionService().delete_order_by_number("SM_000902_26", apply_changes=True)

    assert result["applied"] is True
    assert Order.query.filter_by(id=order_id).first() is None
