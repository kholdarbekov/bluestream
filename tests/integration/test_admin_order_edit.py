"""Integration tests for admin order-edit endpoints + cascade.

Covers:
  - POST /admin/orders/<id>/edit-preview (dry-run + impact summary)
  - POST /admin/orders/<id>/edit (apply + cascade)
  - GET  /admin/orders/<id>/edit-history (audit listing)
  - GET  /admin/orders/<id> now returns edit_window_remaining_hours / is_editable

End-to-end paths:
  1. Pre-delivery quantity increase on cash order — totals recomputed, history written.
  2. Pre-delivery quantity decrease on cash order — totals recomputed, history written.
  3. Delivered card order quantity decrease — blocked with card_paid_orders_can_only_grow.
  4. Delivered order > ORDER_EDIT_WINDOW_HOURS — blocked with edit_window_expired.
  5. Concurrent edit produces consistent OrderEditHistory rows.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from business_app import db as _db
from business_app.models.order import Order, OrderEditHistory, OrderItem
from business_app.models.payment import Payment
from business_app.services.loyalty_service import LoyaltyService
from shared.enums import OrderStatus, PaymentMethod, PaymentStatus
from tests.integration.tier_discount_factory import seed_program, seed_tier


# -------------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------------


def _seed_order_with_item(
    sample_user,
    sample_product,
    *,
    status: OrderStatus = OrderStatus.CONFIRMED,
    payment_method: PaymentMethod = PaymentMethod.CASH,
    is_paid: bool = False,
    quantity: int = 4,
    loyalty_discount: Decimal = Decimal("0.00"),
    tier_discount: Decimal = Decimal("0.00"),
) -> Order:
    unit_price = Decimal(str(sample_product.base_price))
    subtotal = unit_price * Decimal(quantity)
    order = Order(
        user_id=sample_user.id,
        status=status,
        subtotal=subtotal,
        discount_amount=Decimal("0.00"),
        delivery_fee=Decimal("3000.00"),
        loyalty_discount=loyalty_discount,
        tier_discount=tier_discount,
        total_amount=subtotal + Decimal("3000.00") - loyalty_discount - tier_discount,
        payment_method=payment_method,
        is_paid=is_paid,
        created_at=datetime.now(UTC),
    )
    _db.session.add(order)
    _db.session.flush()

    item = OrderItem(
        order_id=order.id,
        product_id=sample_product.id,
        quantity=quantity,
        unit_price=unit_price,
        discount_amount=Decimal("0.00"),
        total_price=subtotal,
    )
    _db.session.add(item)
    _db.session.commit()
    return order


def _seed_paid_card_delivered_order(sample_user, sample_product, *, quantity: int = 4) -> Order:
    order = _seed_order_with_item(
        sample_user,
        sample_product,
        status=OrderStatus.DELIVERED,
        payment_method=PaymentMethod.CARD,
        is_paid=True,
        quantity=quantity,
    )
    payment = Payment(
        user_id=sample_user.id,
        order_id=order.id,
        amount=Decimal(str(order.total_amount)),
        amount_collected=Decimal(str(order.total_amount)),
        outstanding_amount=Decimal("0.00"),
        payment_method=PaymentMethod.CARD,
        status=PaymentStatus.COMPLETED,
    )
    _db.session.add(payment)
    _db.session.commit()
    return order


# -------------------------------------------------------------------------
# Preview endpoint
# -------------------------------------------------------------------------


def test_edit_preview_pre_delivery_quantity_increase(
    client, db, admin_auth_headers, sample_user, sample_product
):
    order = _seed_order_with_item(sample_user, sample_product, quantity=4)
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 6,
            }
        ],
        "reason": "customer added 2 bottles",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit-preview",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["blocking_reasons"] == []
    assert data["totals_after"]["subtotal"] > data["totals_before"]["subtotal"]
    assert data["is_post_delivery"] is False


def test_edit_preview_card_paid_decrease_creates_prepayment(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """Card-paid decrease no longer blocks — it creates a prepayment credit.

    Golden rule: we never revert marking codes / fiscalization. The reduced
    amount becomes customer prepayment usable on future cash orders.
    """
    order = _seed_paid_card_delivered_order(sample_user, sample_product, quantity=4)
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 2,
            }
        ],
        "reason": "customer received only 2 of 4 bottles",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit-preview",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["blocking_reasons"] == []
    # Warning surfaces the policy.
    assert any(
        "card_paid_decrease_creates_prepayment" in w for w in data["warnings"]
    )
    # Cascade summary should plan a prepayment credit.
    assert data["cascade_summary"]["payment"]["action"] == "create_prepayment_credit"
    assert data["cascade_summary"]["payment"]["payment_method_original"] == "card"


def test_edit_preview_blocks_outside_window(
    client, db, admin_auth_headers, sample_user, sample_product, app
):
    # Override window for this test
    app.config["ORDER_EDIT_WINDOW_HOURS"] = 72
    order = _seed_order_with_item(
        sample_user,
        sample_product,
        status=OrderStatus.DELIVERED,
        is_paid=True,
        quantity=4,
    )
    # Backdate the order so the window has expired. We backdate paid_at since
    # there's no delivery row in this fixture.
    order.paid_at = datetime.now(UTC) - timedelta(hours=200)
    _db.session.commit()

    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 5,
            }
        ],
        "reason": "too late",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit-preview",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert any("edit_window_expired" in r for r in data["blocking_reasons"])


# -------------------------------------------------------------------------
# Apply endpoint
# -------------------------------------------------------------------------


def test_apply_edit_pre_delivery_increase_writes_history(
    client, db, admin_auth_headers, sample_user, sample_product
):
    order = _seed_order_with_item(sample_user, sample_product, quantity=4)
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 6,
            }
        ],
        "reason": "customer added 2 bottles",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["order_id"] == order.id
    history_id = data["history_id"]

    # Refetch from DB.
    refreshed = Order.query.get(order.id)
    assert refreshed.order_items[0].quantity == 6
    assert Decimal(str(refreshed.subtotal)) == Decimal(str(sample_product.base_price)) * 6

    history = OrderEditHistory.query.get(history_id)
    assert history is not None
    assert history.order_id == order.id
    assert history.reason == "customer added 2 bottles"
    assert history.diff["totals_after"]["subtotal"] > history.diff["totals_before"]["subtotal"]


def test_apply_edit_pre_delivery_decrease_writes_history(
    client, db, admin_auth_headers, sample_user, sample_product
):
    order = _seed_order_with_item(sample_user, sample_product, quantity=4)
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 2,
            }
        ],
        "reason": "customer removed 2 bottles",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200

    refreshed = Order.query.get(order.id)
    assert refreshed.order_items[0].quantity == 2

    entries = OrderEditHistory.query.filter_by(order_id=order.id).all()
    assert len(entries) == 1


def test_apply_edit_rejects_short_reason(
    client, db, admin_auth_headers, sample_user, sample_product
):
    order = _seed_order_with_item(sample_user, sample_product, quantity=4)
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 5,
            }
        ],
        "reason": "x",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code in (400, 422)


def test_apply_edit_no_changes_blocks(
    client, db, admin_auth_headers, sample_user, sample_product
):
    order = _seed_order_with_item(sample_user, sample_product, quantity=4)
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 4,  # same as current
            }
        ],
        "reason": "no real change",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code == 400
    # The refusal's code reaches the client (the envelope's `data.error_code`), as the 409's does.
    assert resp.get_json()["data"]["error_code"] == "ORDER_EDIT_BLOCKED"


# -------------------------------------------------------------------------
# History endpoint
# -------------------------------------------------------------------------


def test_history_endpoint_lists_entries_newest_first(
    client, db, admin_auth_headers, sample_user, sample_product
):
    order = _seed_order_with_item(sample_user, sample_product, quantity=4)

    # Apply two edits.
    for new_qty, reason in [(5, "first edit"), (6, "second edit")]:
        resp = client.post(
            f"/api/v1/admin/orders/{order.id}/edit",
            json={
                "items": [
                    {
                        "orderItemId": order.order_items[0].id,
                        "productId": sample_product.id,
                        "quantity": new_qty,
                    }
                ],
                "reason": reason,
            },
            headers=admin_auth_headers,
        )
        assert resp.status_code == 200
        # Refresh order_items relationship so the next loop sees the latest id.
        _db.session.refresh(order)

    resp = client.get(
        f"/api/v1/admin/orders/{order.id}/edit-history",
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["total"] == 2
    # Newest first.
    assert data["entries"][0]["reason"] == "second edit"
    assert data["entries"][1]["reason"] == "first edit"


def test_order_detail_includes_edit_window_fields(
    client, db, admin_auth_headers, sample_user, sample_product
):
    order = _seed_order_with_item(sample_user, sample_product, quantity=4)
    resp = client.get(
        f"/api/v1/admin/orders/{order.id}",
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200
    order_data = resp.get_json()["data"]["order"]
    assert "is_editable" in order_data
    assert "edit_window_remaining_hours" in order_data
    assert "edit_history_count" in order_data
    # Pre-delivery orders are editable with no window restriction.
    assert order_data["is_editable"] is True
    assert order_data["edit_window_remaining_hours"] is None
    assert order_data["edit_history_count"] == 0


# -------------------------------------------------------------------------
# Full cascade scenarios (plan §9)
# -------------------------------------------------------------------------


def _seed_paid_cash_delivered_order(sample_user, sample_product, *, quantity: int = 4) -> Order:
    order = _seed_order_with_item(
        sample_user,
        sample_product,
        status=OrderStatus.DELIVERED,
        payment_method=PaymentMethod.CASH,
        is_paid=True,
        quantity=quantity,
    )
    payment = Payment(
        user_id=sample_user.id,
        order_id=order.id,
        amount=Decimal(str(order.total_amount)),
        amount_collected=Decimal(str(order.total_amount)),
        outstanding_amount=Decimal("0.00"),
        payment_method=PaymentMethod.CASH,
        status=PaymentStatus.COMPLETED,
        collected_by=sample_user.id,  # completed cash requires a collector (ARCH-006)
    )
    _db.session.add(payment)
    _db.session.commit()
    return order


def test_apply_edit_delivered_cash_decrease_creates_prepayment(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """Delivered cash decrease writes prepayment cash event with
    driver_cash_session_id=None and leaves Payment.amount intact (audit)."""
    from business_app.models.payment import CashCollectionEvent

    order = _seed_paid_cash_delivered_order(sample_user, sample_product, quantity=6)
    original_total = Decimal(str(order.total_amount))
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 4,
            }
        ],
        "reason": "customer accepted 4 instead of 6 bottles",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200
    cascade = resp.get_json()["data"]["cascade_summary"]
    assert cascade["cash"]["action"] == "prepayment_created"
    assert cascade["cash"]["amount"] > 0

    # Customer-credit cash event was written, NOT bound to a driver session.
    refund_event = (
        CashCollectionEvent.query.filter_by(order_id=order.id)
        .filter(CashCollectionEvent.idempotency_key.like("order_edit_refund:%"))
        .first()
    )
    assert refund_event is not None
    assert refund_event.driver_cash_session_id is None
    assert refund_event.unapplied_amount > 0

    # Payment.amount intact for audit (post-delivery cash decrease policy).
    refreshed_order = Order.query.get(order.id)
    assert Decimal(str(refreshed_order.payment.amount)) == original_total


def test_apply_edit_delivered_card_decrease_creates_prepayment(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """Card-paid decrease writes prepayment (cash-only-usable). Card is
    NOT refunded. Marking codes (if any) are preserved per golden rule."""
    from business_app.models.payment import CashCollectionEvent

    order = _seed_paid_card_delivered_order(sample_user, sample_product, quantity=4)
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 2,
            }
        ],
        "reason": "customer kept only 2 of 4 bottles",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["cascade_summary"]["payment"]["action"] == "create_prepayment_credit"
    assert data["cascade_summary"]["cash"]["action"] == "prepayment_created"
    assert data["cascade_summary"]["cash"]["payment_method_original"] == "card"

    refund_event = (
        CashCollectionEvent.query.filter_by(order_id=order.id)
        .filter(CashCollectionEvent.idempotency_key.like("order_edit_refund:%"))
        .first()
    )
    assert refund_event is not None
    # Card payment record left intact (no gateway refund).
    refreshed = Order.query.get(order.id)
    assert refreshed.payment.payment_method == PaymentMethod.CARD


def test_apply_edit_delivered_card_increase_marks_outstanding(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """Card-paid increase: card NOT re-charged; the delta is moved to
    Payment.outstanding_amount so the cash-collection flow can settle it."""
    order = _seed_paid_card_delivered_order(sample_user, sample_product, quantity=2)
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 4,
            }
        ],
        "reason": "customer asked for 2 extra bottles after delivery",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200
    cascade = resp.get_json()["data"]["cascade_summary"]
    assert cascade["payment"]["action"] == "manual_cash_collection_required"
    assert cascade["cash"]["action"] == "additional_cash_collection_required"

    refreshed = Order.query.get(order.id)
    assert Decimal(str(refreshed.payment.outstanding_amount)) > Decimal("0")
    # Card payment_method preserved (no auto re-charge).
    assert refreshed.payment.payment_method == PaymentMethod.CARD


def test_apply_edit_rollback_on_mid_cascade_failure(
    client, db, admin_auth_headers, sample_user, sample_product, monkeypatch
):
    """If a cascade step raises mid-transaction, the whole edit rolls back:
    no OrderEditHistory row, item quantity unchanged."""
    from business_app.services.order_edit_service import OrderEditService

    order = _seed_order_with_item(sample_user, sample_product, quantity=4)
    original_qty = order.order_items[0].quantity

    def _boom(*args, **kwargs):
        raise RuntimeError("synthetic cascade failure")

    monkeypatch.setattr(
        OrderEditService, "_cascade_loyalty", _boom, raising=True
    )

    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 5,
            }
        ],
        "reason": "should roll back entirely",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code in (400, 500)

    # History row should NOT exist.
    history = OrderEditHistory.query.filter_by(order_id=order.id).all()
    assert history == []

    # Item quantity unchanged.
    refreshed = Order.query.get(order.id)
    assert refreshed.order_items[0].quantity == original_qty


def test_apply_edit_of_a_first_timers_delivered_paid_order_creates_his_account_inside_the_edit(
    client, db, admin_claim_headers, sample_user, sample_product, monkeypatch
):
    """A staff-created customer has no loyalty account yet, and his delivered, card-paid order of 4 bottles earned no
    AquaCoins. The office lowers it to 2. The edit awards the order's AquaCoins through the award's own guard, which
    creates his account; that must happen inside the edit's one transaction. It committed there, which released every
    lock the edit held (the order, its products, the bottle and trip rows) before the totals, the payment and the
    history row were written. The transaction the edit's stock step runs in is the one its totals and loyalty steps
    run in, and he ends with one account holding the edited order's 33 000 so'm total / 250 = 132 AquaCoins (the
    award counts the order total, D1)."""
    from business_app.models.loyalty import LoyaltyPoints, LoyaltyProgram
    from business_app.services.order_edit_service import OrderEditService

    db.session.add(LoyaltyProgram(name="Default", is_active=True, is_default=True, uzs_per_point=250))
    db.session.commit()
    order = _seed_paid_card_delivered_order(sample_user, sample_product, quantity=4)
    assert LoyaltyPoints.query.filter_by(user_id=sample_user.id).count() == 0
    assert int(order.loyalty_points_earned or 0) == 0
    transactions = {}
    cascade_inventory, recompute_totals = OrderEditService._cascade_inventory, OrderEditService._recompute_totals
    loyalty_earnings = OrderEditService._cascade_loyalty_earnings

    def stock_step(self, *args, **kwargs):
        transactions["stock"] = _db.session().get_transaction()
        return cascade_inventory(self, *args, **kwargs)

    def totals_step(self, *args, **kwargs):
        transactions["totals"] = _db.session().get_transaction()
        return recompute_totals(self, *args, **kwargs)

    def loyalty_step(self, *args, **kwargs):
        transactions["loyalty"] = _db.session().get_transaction()
        return loyalty_earnings(self, *args, **kwargs)

    monkeypatch.setattr(OrderEditService, "_cascade_inventory", stock_step)
    monkeypatch.setattr(OrderEditService, "_recompute_totals", totals_step)
    monkeypatch.setattr(OrderEditService, "_cascade_loyalty_earnings", loyalty_step)

    # What Orders.js sends for Apply on the Edit items dialog.
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json={
            "items": [{"orderItemId": order.order_items[0].id, "productId": sample_product.id, "quantity": 2}],
            "reason": "customer kept only 2 of 4 bottles",
        },
        headers=admin_claim_headers,
    )

    assert resp.status_code == 200, resp.get_json()
    earnings = resp.get_json()["data"]["cascade_summary"]["loyalty"]["earnings"]
    assert (earnings["old_points_earned"], earnings["new_points_earned"], earnings["award"]) == (0, 132, 132)
    assert transactions["stock"] is not None
    assert transactions["totals"] is transactions["stock"], "the edit committed between its stock and totals steps"
    assert transactions["loyalty"] is transactions["stock"], "the edit committed before its loyalty step"
    accounts = LoyaltyPoints.query.filter_by(user_id=sample_user.id).all()
    assert [(a.current_balance, a.total_earned) for a in accounts] == [(132, 132)]
    refreshed = Order.query.get(order.id)
    assert (refreshed.order_items[0].quantity, refreshed.loyalty_points_earned) == (2, 132)
    assert Decimal(str(refreshed.total_amount)) == Decimal("33000.00")
    assert OrderEditHistory.query.filter_by(order_id=order.id).count() == 1


# -------------------------------------------------------------------------
# Permission gating
# -------------------------------------------------------------------------


def test_apply_edit_rejects_non_admin(
    client, db, auth_headers, sample_user, sample_product
):
    order = _seed_order_with_item(sample_user, sample_product, quantity=4)
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 5,
            }
        ],
        "reason": "should not be allowed",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=auth_headers,
    )
    assert resp.status_code in (401, 403)


# -------------------------------------------------------------------------
# Bottle-balance gating (pre-delivery vs delivered)
# -------------------------------------------------------------------------
#
# Business rule: the customer's returnable-bottle balance only moves when the
# order is actually DELIVERED. The delivery flow credits the *live* (already
# edited) order quantity, so a pre-delivery edit must make ZERO balance change;
# otherwise the reduction is applied twice (once by the edit, once by the
# smaller delivery credit).


def _attach_returnable_address(db, sample_user, sample_product):
    """Make the product track returnable bottles + give the customer an address.

    Returns the created UserAddress.
    """
    from business_app.models.user import UserAddress

    sample_product.tracks_returnable_bottles = True
    sample_product.returnable_bottles_per_unit = Decimal("1.00")
    address = UserAddress(
        user_id=sample_user.id,
        title="Home",
        full_address="123 Test St",
        city="Tashkent",
    )
    db.session.add(address)
    db.session.flush()
    return address


def test_apply_edit_pre_delivery_does_not_touch_bottle_balance(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """Reducing item qty while OUT_FOR_DELIVERY must NOT mutate the bottle balance.

    The delivery flow will later credit the already-reduced quantity, so any
    adjustment here double-counts the reduction.
    """
    from business_app.models.bottle import BottleBalance, BottleLedger
    from shared.enums import BottleLedgerEventType

    address = _attach_returnable_address(db, sample_user, sample_product)
    order = _seed_order_with_item(
        sample_user, sample_product, status=OrderStatus.OUT_FOR_DELIVERY, quantity=4
    )
    order.delivery_address_id = address.id
    db.session.commit()

    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 2,
            }
        ],
        "reason": "customer will receive only 2 bottles",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200

    adjustments = BottleLedger.query.filter_by(
        user_id=sample_user.id,
        address_id=address.id,
        event_type=BottleLedgerEventType.ADMIN_ADJUSTMENT,
    ).all()
    assert adjustments == [], "pre-delivery edit must not write a bottle ADMIN_ADJUSTMENT"

    # Balances are keyed by PLACE now; this address is ungrouped, so its place
    # row is the address-keyed one.
    balance = BottleBalance.query.filter_by(address_id=address.id).first()
    assert balance is None, "pre-delivery edit must not create/modify a bottle balance"


def test_apply_edit_delivered_adjusts_bottle_balance(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """Reducing item qty on a DELIVERED order DOES correct the bottle balance.

    Regression guard for the legitimate post-delivery correction path: the
    balance was already credited at delivery, so the edit must debit the delta.
    """
    from business_app.models.bottle import BottleBalance, BottleLedger
    from shared.enums import BottleLedgerEventType

    address = _attach_returnable_address(db, sample_user, sample_product)
    order = _seed_paid_cash_delivered_order(sample_user, sample_product, quantity=4)
    order.delivery_address_id = address.id
    # Delivery already credited 4 bottles to the place (ungrouped => address-keyed).
    balance = BottleBalance(address_id=address.id, balance=Decimal("4.00"))
    db.session.add(balance)
    db.session.commit()

    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 2,
            }
        ],
        "reason": "customer kept only 2 of 4 bottles after delivery",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert resp.status_code == 200

    adjustments = BottleLedger.query.filter_by(
        user_id=sample_user.id,
        address_id=address.id,
        event_type=BottleLedgerEventType.ADMIN_ADJUSTMENT,
    ).all()
    assert len(adjustments) == 1, "delivered edit must write exactly one bottle adjustment"
    assert Decimal(str(adjustments[0].quantity)) == Decimal("-2")

    db.session.refresh(balance)
    assert Decimal(str(balance.balance)) == Decimal("2.00")


# -------------------------------------------------------------------------
# Delivered cash INCREASE settled from customer over-collection credit
# (prod bug TG_000190_26: driver over-collected at the door, admin edits up)
# -------------------------------------------------------------------------


def _grant_unapplied_cash_credit(customer_id, amount, *, order_id=None, collector_user_id=None):
    """Seed an unapplied (available) customer prepayment credit — the surplus
    a driver leaves when they over-collect cash at delivery."""
    from business_app.models.payment import CashCollectionEvent
    from shared.enums import CashCollectionSource

    event = CashCollectionEvent(
        customer_id=customer_id,
        collector_user_id=collector_user_id,
        recorded_by_user_id=collector_user_id,
        order_id=order_id,
        amount=Decimal(str(amount)),
        currency="UZS",
        source=CashCollectionSource.DELIVERY_COMPLETION,
        unapplied_amount=Decimal(str(amount)),
    )
    _db.session.add(event)
    _db.session.commit()
    return event


def test_apply_edit_delivered_cash_increase_settled_from_overcollection_credit(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """Reported prod bug (TG_000190_26): the driver collected one extra bottle's
    worth at the door (over-collection → customer prepayment credit). When the
    admin edits the order up to match, the increase must be settled from that
    credit so the order ends FULLY PAID, not showing a phantom outstanding."""
    from business_app.services.cash_collection_service import CashCollectionService

    order = _seed_paid_cash_delivered_order(sample_user, sample_product, quantity=4)
    unit_price = Decimal(str(sample_product.base_price))
    # Driver over-collected exactly one extra bottle at delivery, tied to this order.
    _grant_unapplied_cash_credit(
        sample_user.id, unit_price, order_id=order.id, collector_user_id=sample_user.id
    )

    payload = {
        "items": [
            {"orderItemId": order.order_items[0].id, "productId": sample_product.id, "quantity": 5}
        ],
        "reason": "customer took 1 extra bottle at the door; driver collected it",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit", json=payload, headers=admin_auth_headers
    )
    assert resp.status_code == 200
    cascade = resp.get_json()["data"]["cascade_summary"]
    assert cascade["cash"]["action"] == "covered_by_prepayment_credit"

    refreshed = Order.query.get(order.id)
    pay = refreshed.payment
    new_total = Decimal(str(refreshed.total_amount))
    assert Decimal(str(pay.amount)) == new_total
    assert Decimal(str(pay.amount_collected)) == new_total
    assert Decimal(str(pay.outstanding_amount)) == Decimal("0.00")
    assert pay.status == PaymentStatus.COMPLETED
    assert refreshed.is_paid is True
    # The over-collection credit was consumed by the increase.
    assert CashCollectionService().get_customer_prepaid_balance(sample_user.id) == Decimal("0.00")


def test_apply_edit_delivered_cash_increase_partial_credit_leaves_residual(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """When the available credit covers only part of the increase, the residual
    stays outstanding and the order is correctly no longer fully paid."""
    order = _seed_paid_cash_delivered_order(sample_user, sample_product, quantity=4)
    unit_price = Decimal(str(sample_product.base_price))
    # Credit covers one of the two extra bottles.
    _grant_unapplied_cash_credit(
        sample_user.id, unit_price, order_id=order.id, collector_user_id=sample_user.id
    )

    payload = {
        "items": [
            {"orderItemId": order.order_items[0].id, "productId": sample_product.id, "quantity": 6}
        ],
        "reason": "customer took 2 extra bottles; driver collected one bottle's worth",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit", json=payload, headers=admin_auth_headers
    )
    assert resp.status_code == 200
    cascade = resp.get_json()["data"]["cascade_summary"]
    assert cascade["cash"]["action"] == "partially_covered_by_prepayment_credit"

    refreshed = Order.query.get(order.id)
    pay = refreshed.payment
    assert Decimal(str(pay.outstanding_amount)) == unit_price  # one bottle still owed
    assert pay.status == PaymentStatus.PARTIALLY_PAID
    assert refreshed.is_paid is False


def test_apply_edit_delivered_cash_increase_no_credit_marks_unpaid(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """Increase with no available credit: the full delta is outstanding AND the
    order is flagged not-fully-paid (previously is_paid stayed True with a
    positive outstanding — an inconsistency that wrongly counted as COD debt)."""
    order = _seed_paid_cash_delivered_order(sample_user, sample_product, quantity=4)
    unit_price = Decimal(str(sample_product.base_price))

    payload = {
        "items": [
            {"orderItemId": order.order_items[0].id, "productId": sample_product.id, "quantity": 5}
        ],
        "reason": "customer took 1 extra bottle; cash to be collected later",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit", json=payload, headers=admin_auth_headers
    )
    assert resp.status_code == 200
    cascade = resp.get_json()["data"]["cascade_summary"]
    assert cascade["cash"]["action"] == "additional_cash_collection_required"

    refreshed = Order.query.get(order.id)
    pay = refreshed.payment
    assert Decimal(str(pay.outstanding_amount)) == unit_price
    assert pay.status == PaymentStatus.PARTIALLY_PAID
    assert refreshed.is_paid is False


def test_apply_edit_delivered_cash_increase_reclaims_overcollection_reserved_elsewhere(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """Edge case (auto-release-and-reapply): the over-collection captured at
    THIS order's delivery was tentatively reserved against the customer's other
    pending order. Editing this order up reclaims that reservation and settles
    this order fully."""
    from business_app.services.cash_collection_service import CashCollectionService

    cash_service = CashCollectionService()
    order_a = _seed_paid_cash_delivered_order(sample_user, sample_product, quantity=4)
    unit_price = Decimal(str(sample_product.base_price))

    # Over-collection captured at order A's delivery.
    _grant_unapplied_cash_credit(
        sample_user.id, unit_price, order_id=order_a.id, collector_user_id=sample_user.id
    )

    # A pending cash order B with an outstanding balance.
    order_b = _seed_order_with_item(
        sample_user, sample_product, status=OrderStatus.CONFIRMED, is_paid=False, quantity=2
    )
    payment_b = Payment(
        user_id=sample_user.id,
        order_id=order_b.id,
        amount=Decimal(str(order_b.total_amount)),
        amount_collected=Decimal("0.00"),
        outstanding_amount=Decimal(str(order_b.total_amount)),
        payment_method=PaymentMethod.CASH,
        status=PaymentStatus.PENDING,
    )
    _db.session.add(payment_b)
    _db.session.commit()

    # The surplus gets reserved against order B (so it is NOT "available").
    cash_service.reserve_customer_prepaid_credit_for_payment(payment_b)
    _db.session.commit()
    assert cash_service.get_customer_prepaid_balance(sample_user.id) == Decimal("0.00")

    payload = {
        "items": [
            {"orderItemId": order_a.order_items[0].id, "productId": sample_product.id, "quantity": 5}
        ],
        "reason": "reclaim this order's own over-collection to settle the extra bottle",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order_a.id}/edit", json=payload, headers=admin_auth_headers
    )
    assert resp.status_code == 200
    cascade = resp.get_json()["data"]["cascade_summary"]
    assert cascade["cash"]["action"] == "covered_by_prepayment_credit"

    refreshed_a = Order.query.get(order_a.id)
    assert Decimal(str(refreshed_a.payment.outstanding_amount)) == Decimal("0.00")
    assert refreshed_a.is_paid is True
    # The reservation on order B was released as part of the reclaim.
    db.session.refresh(payment_b)
    reserved_b = Decimal(str((payment_b.provider_data or {}).get("cod_prepayment_reserved_amount", 0) or 0))
    assert reserved_b == Decimal("0.00")


# -------------------------------------------------------------------------
# BUG 2: editing an UNPAID cash order's total DOWN below its live reservation
# must trim the reservation to the new outstanding, refunding the excess back
# to the funding event's unapplied_amount. Before the fix, `_recompute_totals`
# re-priced Payment.amount/outstanding_amount for an unpaid order and returned
# without touching `prepaid_reservation` allocations — the oversized
# reservation stayed live, invisible (reserved_prepayment_amount clamps to the
# receivable), and locked real customer cash until the order was delivered or
# cancelled.
# -------------------------------------------------------------------------


def test_apply_edit_pre_delivery_decrease_below_reservation_trims_it(
    client, db, admin_auth_headers, sample_user, sample_product
):
    from business_app.models.payment import CashCollectionAllocation, CashCollectionEvent
    from business_app.services.cash_collection_service import CashCollectionService

    cash_service = CashCollectionService()
    order = _seed_order_with_item(
        sample_user, sample_product, status=OrderStatus.CONFIRMED, is_paid=False, quantity=8
    )
    original_total = Decimal(str(order.total_amount))
    assert original_total == Decimal("123000.00")

    payment = Payment(
        user_id=sample_user.id,
        order_id=order.id,
        amount=original_total,
        amount_collected=Decimal("0.00"),
        outstanding_amount=original_total,
        payment_method=PaymentMethod.CASH,
        status=PaymentStatus.PENDING,
    )
    _db.session.add(payment)
    _db.session.commit()

    event = _grant_unapplied_cash_credit(sample_user.id, Decimal("100000.00"))
    reserved = cash_service.reserve_customer_prepaid_credit_for_payment(payment)
    _db.session.commit()
    assert reserved == Decimal("100000.00")
    db.session.refresh(event)
    assert event.unapplied_amount == Decimal("0.00")

    payload = {
        "items": [
            {"orderItemId": order.order_items[0].id, "productId": sample_product.id, "quantity": 1}
        ],
        "reason": "customer cut the order down to a single bottle",
    }
    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit", json=payload, headers=admin_auth_headers
    )
    assert resp.status_code == 200

    refreshed = Order.query.get(order.id)
    new_total = Decimal(str(refreshed.total_amount))
    assert new_total == Decimal("18000.00")

    db.session.refresh(payment)
    db.session.refresh(event)

    # The excess (100 000 reserved - 18 000 new outstanding) returns to the
    # customer's available (unapplied) balance instead of staying locked.
    assert event.unapplied_amount == Decimal("82000.00")

    # What stays held matches the new total exactly — never more than this
    # order can absorb — and, now covering it in full, settles the order.
    assert CashCollectionAllocation.query.filter_by(
        payment_id=payment.id, allocation_mode="prepaid_reservation", reversed_at=None
    ).count() == 0
    applied = CashCollectionAllocation.query.filter_by(
        payment_id=payment.id, allocation_mode="prepaid_credit", reversed_at=None
    ).one()
    assert applied.allocated_amount == Decimal("18000.00")
    assert applied.allocation_metadata.get("settled_pre_delivery") is True
    assert Decimal(str(payment.amount_collected)) == Decimal("18000.00")
    assert Decimal(str(payment.outstanding_amount)) == Decimal("0.00")
    assert payment.status == PaymentStatus.COMPLETED

    # Conservation law: live allocations + unapplied_amount == event.amount.
    live_total = sum(
        (
            Decimal(str(a.allocated_amount))
            for a in CashCollectionAllocation.query.filter_by(
                cash_collection_event_id=event.id, reversed_at=None
            ).all()
        ),
        Decimal("0.00"),
    )
    assert live_total + event.unapplied_amount == event.amount


# -------------------------------------------------------------------------
# The preview must project the discount the apply is going to write
# -------------------------------------------------------------------------


def test_edit_preview_carries_the_redeemed_reward_discount_the_apply_writes(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """🔴 REGRESSION PIN. `_project_totals_after` hardcoded `loyalty_discount: 0.0`
    while `_recompute_totals` -> `Order.calculate_total()` read the column.

    The admin confirmed a projection that understated the discount by exactly
    the reward, then the apply wrote a different (lower) total. Asserted here
    against the REAL apply rather than against a recomputed expectation: the
    point is not that two numbers match, it is that the preview and the write
    are the same expression.
    """
    reward_discount = Decimal("2500.00")
    order = _seed_order_with_item(
        sample_user, sample_product, quantity=4, loyalty_discount=reward_discount
    )
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 6,
            }
        ],
        "reason": "customer added 2 bottles to a rewarded order",
    }

    preview = client.post(
        f"/api/v1/admin/orders/{order.id}/edit-preview",
        json=payload,
        headers=admin_auth_headers,
    )
    assert preview.status_code == 200, preview.get_data(as_text=True)
    projected = preview.get_json()["data"]
    assert projected["blocking_reasons"] == []

    # The reward is persisted on the row and the edit does not touch it, so the
    # BEFORE and AFTER snapshots must agree on it.
    assert projected["totals_before"]["loyalty_discount"] == float(reward_discount)
    assert projected["totals_after"]["loyalty_discount"] == float(reward_discount)

    applied = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert applied.status_code == 200, applied.get_data(as_text=True)

    refreshed = Order.query.get(order.id)
    assert float(refreshed.loyalty_discount) == float(reward_discount)
    # THE INVARIANT: the number the admin confirmed is the number that was written.
    assert float(refreshed.total_amount) == projected["totals_after"]["total_amount"]


def test_edit_preview_carries_the_tier_discount_the_apply_writes(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """🔴 REGRESSION PIN, ``tier_discount`` edition.

    Mirrors ``test_edit_preview_carries_the_redeemed_reward_discount_the_apply_writes``:
    the preview and the apply must be one figure. Since the decision batch of
    2026-12-02 (B6) that figure is RE-QUOTED for the edited lines, not the
    stored one: this order carries a 1 500 tier discount but its customer holds
    no tier at edit time, so the preview projects 0 and the apply writes 0 (the
    runbook's "legacy discount lost on the next edit" side effect).
    """
    tier_discount = Decimal("1500.00")
    order = _seed_order_with_item(
        sample_user, sample_product, quantity=4, tier_discount=tier_discount
    )
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 6,
            }
        ],
        "reason": "customer added 2 bottles to a tier-discounted order",
    }

    preview = client.post(
        f"/api/v1/admin/orders/{order.id}/edit-preview",
        json=payload,
        headers=admin_auth_headers,
    )
    assert preview.status_code == 200, preview.get_data(as_text=True)
    projected = preview.get_json()["data"]
    assert projected["blocking_reasons"] == []

    applied = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_auth_headers,
    )
    assert applied.status_code == 200, applied.get_data(as_text=True)

    assert projected["totals_before"]["tier_discount"] == float(tier_discount)
    assert projected["totals_after"]["tier_discount"] == 0.0

    refreshed = Order.query.get(order.id)
    # The edit re-quotes the tier discount; the apply writes the projected figure.
    assert Decimal(str(refreshed.tier_discount)) == Decimal("0.00")
    # THE INVARIANT: the number the admin confirmed is the number that was written.
    assert float(refreshed.total_amount) == projected["totals_after"]["total_amount"]


def test_edit_preview_totals_dicts_publish_every_line_the_total_subtracts(
    client, db, admin_auth_headers, sample_user, sample_product
):
    """🔴 REGRESSION PIN for the addendum itself.

    ``_snapshot_totals`` (``totals_before``) and ``_project_totals_after``
    (``totals_after``) both COMPUTE with ``tier_discount`` via
    ``compute_order_total`` — but until this task neither one PUBLISHED it in
    the dict it returns. An admin then saw a breakdown whose visible lines
    could not sum to the total: the same invisible-term defect already fixed
    once for ``loyalty_discount``
    (``test_edit_preview_carries_the_redeemed_reward_discount_the_apply_writes``).

    That earlier fix's own regression test only compares ``total_amount``
    end-to-end; nothing asserts that ``totals_before``/``totals_after``
    actually CONTAIN ``tier_discount``, so a future edit could drop the key
    again and the suite would stay green. Rather than pin ``tier_discount``
    alone, this asserts the stronger, general property the addendum exists to
    protect: every line the formula subtracts is published, and reconstructing
    the total from exactly those published lines reproduces the published
    total_amount. Dropping ANY term — not just tier_discount — fails this.

    The tier rate is DB-backed, seeded here via ``tier_discount_factory``
    (never hardcoded as a UZS figure): the published ``tier_discount`` is
    asserted equal to what ``LoyaltyService.quote_tier_discount`` actually
    quotes for this seeded rate, so a hardcoded-zero regression cannot pass.
    """
    program = seed_program(db)
    seed_tier(db, program, name="Base", rate=Decimal("7"))

    unit_price = Decimal(str(sample_product.base_price))
    quantity = 4
    subtotal = unit_price * Decimal(quantity)
    tier_discount = LoyaltyService().quote_tier_discount(
        sample_user, subtotal, PaymentMethod.CASH, order_source="web", is_subscription_order=False
    ).amount
    assert tier_discount > Decimal("0.00")  # the seeded rate is actually doing something

    order = _seed_order_with_item(
        sample_user,
        sample_product,
        quantity=quantity,
        loyalty_discount=Decimal("800.00"),
        tier_discount=tier_discount,
    )
    payload = {
        "items": [
            {
                "orderItemId": order.order_items[0].id,
                "productId": sample_product.id,
                "quantity": 6,
            }
        ],
        "reason": "regression pin: preview totals must publish every line the total subtracts",
    }

    preview = client.post(
        f"/api/v1/admin/orders/{order.id}/edit-preview",
        json=payload,
        headers=admin_auth_headers,
    )
    assert preview.status_code == 200, preview.get_data(as_text=True)
    projected = preview.get_json()["data"]
    assert projected["blocking_reasons"] == []

    def _assert_lines_sum_to_total(breakdown, label):
        reconstructed = (
            Decimal(str(breakdown["subtotal"]))
            - Decimal(str(breakdown["discount_amount"]))
            + Decimal(str(breakdown["delivery_fee"]))
            - Decimal(str(breakdown["loyalty_discount"]))
            - Decimal(str(breakdown["tier_discount"]))
        )
        assert reconstructed == Decimal(str(breakdown["total_amount"])), (
            f"{label}'s own published lines do not sum to its own published "
            f"total_amount: {breakdown}"
        )

    _assert_lines_sum_to_total(projected["totals_before"], "totals_before")
    _assert_lines_sum_to_total(projected["totals_after"], "totals_after")

    # Not merely present — the published value is the one actually used in
    # the total, so a hardcoded-zero (or any other wrong constant) still fails.
    # AFTER is re-quoted on the edited 6 bottles (decision batch 2026-12-02, B6).
    assert Decimal(str(projected["totals_before"]["tier_discount"])) == tier_discount
    # Worked by hand from the fixture price (15 000 a bottle) at the seeded 7 %: 4 bottles (60 000) take 4 200 off,
    # the edited 6 bottles (90 000) take 6 300 off.
    assert tier_discount == Decimal("4200.00")
    requoted = Decimal("6300.00")
    assert requoted > tier_discount
    assert Decimal(str(projected["totals_after"]["tier_discount"])) == requoted


def test_a_subscription_order_edit_keeps_tier_zero(client, db, admin_auth_headers, sample_user, sample_product):
    """A3-09: a subscription order never carries a tier discount (spec 2026-10-23 §2), and the edit's re-quote
    (`loyalty_service.tier_discount_for_rail`, decision batch 2026-12-02 B6) reads the order's own channel. The same
    customer, tier (7 %) and edit to 6 bottles as the test above, which re-quotes 6 300 on a web order: on a
    subscription order the preview projects 0 and the apply writes 0."""
    program = seed_program(db)
    seed_tier(db, program, name="Base", rate=Decimal("7"))
    order = _seed_order_with_item(sample_user, sample_product, quantity=4, tier_discount=Decimal("0.00"))
    order.is_subscription_order = True
    _db.session.commit()
    payload = {
        "items": [{"orderItemId": order.order_items[0].id, "productId": sample_product.id, "quantity": 6}],
        "reason": "customer added 2 bottles to a subscription delivery",
    }

    preview = client.post(f"/api/v1/admin/orders/{order.id}/edit-preview", json=payload, headers=admin_auth_headers)
    assert preview.status_code == 200, preview.get_data(as_text=True)
    projected = preview.get_json()["data"]
    assert projected["blocking_reasons"] == []
    assert projected["totals_after"]["tier_discount"] == 0

    applied = client.post(f"/api/v1/admin/orders/{order.id}/edit", json=payload, headers=admin_auth_headers)
    assert applied.status_code == 200, applied.get_data(as_text=True)

    refreshed = Order.query.get(order.id)
    assert Decimal(str(refreshed.tier_discount)) == Decimal("0.00")
    assert float(refreshed.total_amount) == projected["totals_after"]["total_amount"]


# -------------------------------------------------------------------------
# Adding a product line (the admin UI's "add product" row: orderItemId None)
# -------------------------------------------------------------------------


def _second_product(sample_category, *, price: str = "8000.00") -> "Product":
    from business_app.models.product import Product

    product = Product(
        name="Lemonade 5L",
        category_id=sample_category.id,
        size="5L",
        base_price=Decimal(price),
        stock_quantity=100,
        min_stock_level=0,
        max_stock_level=1000,
        is_active=True,
    )
    _db.session.add(product)
    _db.session.commit()
    return product


def _returning_customer(user) -> None:
    """Give `user` the loyalty account every returning customer already holds.

    Without one, the edit's points estimate creates it and COMMITS in mid-plan, which expires
    the order and reloads `order.order_items` after the new line is written, so a stale
    collection never shows. A known customer's edit takes no such commit.
    """
    LoyaltyService().get_or_create_loyalty_account(user.id)


def test_apply_edit_added_line_is_in_the_stored_total(
    client, db, admin_claim_headers, sample_user, sample_product, sample_category
):
    """A new line must reach the stored subtotal and total, not only the plan's projection.

    4 × 15,000 + a 3,000 fee = 63,000; the admin adds 3 × 8,000 lemonade: subtotal
    60,000 + 24,000 = 84,000, total 87,000. The history's projected `totals_after`, the
    stored order and the admin order detail the UI re-reads all say 87,000.
    """
    _returning_customer(sample_user)
    order = _seed_order_with_item(sample_user, sample_product, quantity=4)
    lemonade = _second_product(sample_category)
    payload = {
        "items": [
            {"orderItemId": order.order_items[0].id, "productId": sample_product.id, "quantity": 4},
            {"orderItemId": None, "productId": lemonade.id, "quantity": 3},
        ],
        "reason": "customer added 3 lemonades",
    }

    resp = client.post(f"/api/v1/admin/orders/{order.id}/edit", json=payload, headers=admin_claim_headers)

    assert resp.status_code == 200, resp.get_data(as_text=True)
    history = OrderEditHistory.query.get(resp.get_json()["data"]["history_id"])
    assert Decimal(str(history.diff["totals_after"]["total_amount"])) == Decimal("87000.00")
    _db.session.expire_all()
    stored = Order.query.get(order.id)
    assert sorted((item.product_id, item.quantity) for item in stored.order_items) == sorted(
        [(sample_product.id, 4), (lemonade.id, 3)]
    )
    assert (stored.subtotal, stored.total_amount) == (Decimal("84000.00"), Decimal("87000.00"))

    detail = client.get(f"/api/v1/admin/orders/{order.id}", headers=admin_claim_headers)
    assert detail.status_code == 200, detail.get_data(as_text=True)
    shown = detail.get_json()["data"]["order"]
    assert (shown["subtotal"], shown["total_amount"]) == (84000.0, 87000.0)
    assert sorted((item["product_id"], item["quantity"]) for item in shown["items"]) == sorted(
        [(sample_product.id, 4), (lemonade.id, 3)]
    )


def test_apply_edit_added_line_on_a_delivered_cash_order_is_owed(
    client, db, admin_claim_headers, sample_user, sample_product, sample_category
):
    """Delivered and paid 63,000 in cash; the admin adds 1 × 8,000 lemonade. The total is
    71,000, so the payment is re-priced to 71,000 and the 8,000 is owed: the stored figures
    agree with the cash cascade's "additional_cash_collection_required"."""
    _returning_customer(sample_user)
    order = _seed_paid_cash_delivered_order(sample_user, sample_product, quantity=4)
    lemonade = _second_product(sample_category)
    payload = {
        "items": [{"orderItemId": None, "productId": lemonade.id, "quantity": 1}],
        "reason": "customer took a lemonade at the door; cash to be collected later",
    }

    resp = client.post(f"/api/v1/admin/orders/{order.id}/edit", json=payload, headers=admin_claim_headers)

    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["data"]["cascade_summary"]["cash"]["action"] == "additional_cash_collection_required"
    _db.session.expire_all()
    stored = Order.query.get(order.id)
    assert (stored.subtotal, stored.total_amount) == (Decimal("68000.00"), Decimal("71000.00"))
    pay = stored.payment
    assert (pay.amount, pay.amount_collected, pay.outstanding_amount) == (
        Decimal("71000.00"),
        Decimal("63000.00"),
        Decimal("8000.00"),
    )
    assert pay.status == PaymentStatus.PARTIALLY_PAID
    assert stored.is_paid is False


# -------------------------------------------------------------------------
# Removing a product line (the admin UI's quantity 0, or the row's minus button)
# -------------------------------------------------------------------------


def _seed_water_and_lemonade_order(sample_user, sample_product, lemonade, *, delivered_and_paid: bool) -> Order:
    """4 × 15,000 water + 3 × 8,000 lemonade + a 3,000 fee = 87,000, with its Payment row.

    Unpaid: a pending cash payment of 87,000, all of it outstanding. Delivered and paid:
    87,000 collected in cash.
    """
    order = _seed_order_with_item(
        sample_user,
        sample_product,
        status=OrderStatus.DELIVERED if delivered_and_paid else OrderStatus.CONFIRMED,
        is_paid=delivered_and_paid,
        quantity=4,
    )
    _db.session.add(
        OrderItem(
            order_id=order.id,
            product_id=lemonade.id,
            quantity=3,
            unit_price=Decimal("8000.00"),
            discount_amount=Decimal("0.00"),
            total_price=Decimal("24000.00"),
        )
    )
    order.subtotal = Decimal("84000.00")
    order.total_amount = Decimal("87000.00")
    _db.session.add(
        Payment(
            user_id=sample_user.id,
            order_id=order.id,
            amount=Decimal("87000.00"),
            amount_collected=Decimal("87000.00") if delivered_and_paid else Decimal("0.00"),
            outstanding_amount=Decimal("0.00") if delivered_and_paid else Decimal("87000.00"),
            payment_method=PaymentMethod.CASH,
            status=PaymentStatus.COMPLETED if delivered_and_paid else PaymentStatus.PENDING,
            collected_by=sample_user.id if delivered_and_paid else None,
        )
    )
    _db.session.commit()
    return order


def _remove_lemonade_payload(order, sample_product, lemonade) -> dict:
    """The payload the Orders edit modal sends when the lemonade row is set to 0 (or removed)."""
    water_line = next(item for item in order.order_items if item.product_id == sample_product.id)
    lemonade_line = next(item for item in order.order_items if item.product_id == lemonade.id)
    return {
        "items": [
            {"orderItemId": water_line.id, "productId": sample_product.id, "quantity": 4},
            {"orderItemId": lemonade_line.id, "productId": lemonade.id, "quantity": 0},
        ],
        "reason": "customer cancelled the lemonade",
    }


def test_apply_edit_removed_line_leaves_the_stored_total(
    client, db, admin_claim_headers, sample_user, sample_product, sample_category
):
    """A removed line must leave the stored subtotal and total, not only the plan's projection.

    Unpaid COD order: 4 × 15,000 + 3 × 8,000 + 3,000 fee = 87,000. Setting the lemonade to 0:
    subtotal 60,000, total 63,000, and the pending payment is re-priced to 63,000 (all of it
    outstanding), so the driver collects 63,000 at the door, never 87,000.
    """
    _returning_customer(sample_user)
    lemonade = _second_product(sample_category)
    order = _seed_water_and_lemonade_order(sample_user, sample_product, lemonade, delivered_and_paid=False)

    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=_remove_lemonade_payload(order, sample_product, lemonade),
        headers=admin_claim_headers,
    )

    assert resp.status_code == 200, resp.get_data(as_text=True)
    _db.session.expire_all()
    stored = Order.query.get(order.id)
    assert [(item.product_id, item.quantity) for item in stored.order_items] == [(sample_product.id, 4)]
    assert (stored.subtotal, stored.total_amount) == (Decimal("60000.00"), Decimal("63000.00"))
    assert (stored.payment.amount, stored.payment.outstanding_amount) == (Decimal("63000.00"), Decimal("63000.00"))

    detail = client.get(f"/api/v1/admin/orders/{order.id}", headers=admin_claim_headers)
    assert detail.status_code == 200, detail.get_data(as_text=True)
    shown = detail.get_json()["data"]["order"]
    assert (shown["subtotal"], shown["total_amount"]) == (60000.0, 63000.0)
    assert [(item["product_id"], item["quantity"]) for item in shown["items"]] == [(sample_product.id, 4)]


def test_apply_edit_removed_line_on_a_delivered_cash_order_is_credited_once(
    client, db, admin_claim_headers, sample_user, sample_product, sample_category
):
    """Delivered and paid 87,000 in cash; the admin removes the 3 × 8,000 lemonade. The order
    now bills 63,000, the 87,000 collected stays on the payment (audit), and the 24,000
    difference is booked once as the customer's ADMIN_ADJUSTMENT prepayment credit."""
    from business_app.models.payment import CashCollectionEvent
    from shared.enums import CashCollectionSource

    _returning_customer(sample_user)
    lemonade = _second_product(sample_category)
    order = _seed_water_and_lemonade_order(sample_user, sample_product, lemonade, delivered_and_paid=True)

    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=_remove_lemonade_payload(order, sample_product, lemonade),
        headers=admin_claim_headers,
    )

    assert resp.status_code == 200, resp.get_data(as_text=True)
    _db.session.expire_all()
    stored = Order.query.get(order.id)
    assert (stored.subtotal, stored.total_amount) == (Decimal("60000.00"), Decimal("63000.00"))
    assert stored.payment.amount_collected == Decimal("87000.00")
    credits = CashCollectionEvent.query.filter_by(
        order_id=order.id, source=CashCollectionSource.ADMIN_ADJUSTMENT
    ).all()
    assert [event.amount for event in credits] == [Decimal("24000.00")]


def test_two_edits_down_by_the_same_amount_each_credit_the_customer(
    client, db, admin_claim_headers, sample_user, sample_product
):
    """Delivered and paid 63,000 in cash (4 × 15,000 + a 3,000 fee). The admin takes one bottle
    off (4 → 3), and later another (3 → 2): each edit lowers the order by 15,000 and must give
    the customer 15,000 of credit. The credit was keyed by the order and the amount, so the
    second edit found the first one's credit under its key and booked nothing, while the order
    still dropped to 33,000: the customer held 15,000 of credit, not 30,000. Sending the second
    edit again (what Orders.js sends on a second Apply) changes nothing and books nothing."""
    from business_app.models.payment import CashCollectionEvent
    from business_app.services.cash_collection_service import CashCollectionService
    from shared.enums import CashCollectionSource

    _returning_customer(sample_user)
    order = _seed_paid_cash_delivered_order(sample_user, sample_product, quantity=4)
    order_id, line_id = order.id, order.order_items[0].id

    def edit_to(quantity):
        body = {
            "items": [{"orderItemId": line_id, "productId": sample_product.id, "quantity": quantity}],
            "reason": f"customer kept {quantity} bottles",
        }
        return client.post(f"/api/v1/admin/orders/{order_id}/edit", json=body, headers=admin_claim_headers)

    first = edit_to(3)
    assert first.status_code == 200, first.get_data(as_text=True)
    second = edit_to(2)
    assert second.status_code == 200, second.get_data(as_text=True)
    replay = edit_to(2)
    assert replay.status_code == 400, replay.get_data(as_text=True)
    assert replay.get_json()["data"]["error_code"] == "ORDER_EDIT_BLOCKED"

    _db.session.expire_all()
    stored = Order.query.get(order_id)
    assert (stored.total_amount, stored.payment.amount_collected) == (Decimal("33000.00"), Decimal("63000.00"))
    credits = (
        CashCollectionEvent.query.filter_by(order_id=order_id, source=CashCollectionSource.ADMIN_ADJUSTMENT)
        .order_by(CashCollectionEvent.id.asc())
        .all()
    )
    assert [event.amount for event in credits] == [Decimal("15000.00"), Decimal("15000.00")]
    assert [event.id for event in credits] == [
        first.get_json()["data"]["cascade_summary"]["cash"]["event_id"],
        second.get_json()["data"]["cascade_summary"]["cash"]["event_id"],
    ]
    # The report and the cancel netting still recognise each one by its key's prefix.
    assert all(event.idempotency_key.startswith("order_edit_refund:") for event in credits)
    assert CashCollectionService().get_customer_prepaid_balance(sample_user.id) == Decimal("30000.00")


# -------------------------------------------------------------------------
# FR-1: minus an existing line, then re-add the same product as a new row
# (admin_ui/src/pages/Orders.js handleEditPreview appends the minus button's
# quantity-0 removal AFTER the form rows, so the re-add's null-order_item_id
# spec binds to the line by product FIRST, then the appended removal targets
# the same already-claimed line — two specs for one line).
# -------------------------------------------------------------------------


def test_apply_edit_null_id_spec_then_appended_removal_for_same_line_blocks_and_nothing_changes(
    client, db, admin_claim_headers, sample_user, sample_product, sample_category
):
    """The UI payload order from the bug: [lemonade (kept, has id), water re-add (null id,
    new qty), water removal (the original line's id, qty 0)]. The null-id spec binds to the
    water line by product first; the appended id-spec then targets the SAME line. This must
    be refused as a duplicate — not silently set the quantity and then remove the line."""
    _returning_customer(sample_user)
    lemonade = _second_product(sample_category)
    order = _seed_water_and_lemonade_order(sample_user, sample_product, lemonade, delivered_and_paid=False)
    water_line = next(item for item in order.order_items if item.product_id == sample_product.id)
    lemonade_line = next(item for item in order.order_items if item.product_id == lemonade.id)

    before_items = sorted((item.id, item.product_id, item.quantity) for item in order.order_items)
    before_totals = (order.subtotal, order.total_amount)
    before_payment = (order.payment.amount, order.payment.outstanding_amount, order.payment.status)
    before_water_stock = sample_product.stock_quantity
    before_lemonade_stock = lemonade.stock_quantity

    payload = {
        "items": [
            {"orderItemId": lemonade_line.id, "productId": lemonade.id, "quantity": 3},
            {"orderItemId": None, "productId": sample_product.id, "quantity": 6},
            {"orderItemId": water_line.id, "productId": sample_product.id, "quantity": 0},
        ],
        "reason": "re-added water after pressing minus",
    }

    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_claim_headers,
    )

    assert resp.status_code == 400, resp.get_data(as_text=True)
    body = resp.get_json()
    assert any("duplicate_product" in err for err in body.get("errors", [])), body

    _db.session.expire_all()
    stored = Order.query.get(order.id)
    assert sorted((item.id, item.product_id, item.quantity) for item in stored.order_items) == before_items
    assert (stored.subtotal, stored.total_amount) == before_totals
    assert (stored.payment.amount, stored.payment.outstanding_amount, stored.payment.status) == before_payment
    _db.session.refresh(sample_product)
    _db.session.refresh(lemonade)
    assert sample_product.stock_quantity == before_water_stock
    assert lemonade.stock_quantity == before_lemonade_stock


def test_apply_edit_null_id_spec_alone_rebinds_to_existing_line(
    client, db, admin_claim_headers, sample_user, sample_product, sample_category
):
    """Pre-M7 behaviour: re-adding the same product as a new row (null order_item_id, with NO
    appended quantity-0 removal for that line — i.e. the admin UI fix for FR-1) must bind to
    the EXISTING line and set its quantity, not open a second line for the same product."""
    _returning_customer(sample_user)
    lemonade = _second_product(sample_category)
    order = _seed_water_and_lemonade_order(sample_user, sample_product, lemonade, delivered_and_paid=False)
    water_line = next(item for item in order.order_items if item.product_id == sample_product.id)
    lemonade_line = next(item for item in order.order_items if item.product_id == lemonade.id)

    payload = {
        "items": [
            {"orderItemId": lemonade_line.id, "productId": lemonade.id, "quantity": 3},
            {"orderItemId": None, "productId": sample_product.id, "quantity": 6},
        ],
        "reason": "re-added water via Add Item without pressing minus first",
    }

    resp = client.post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json=payload,
        headers=admin_claim_headers,
    )

    assert resp.status_code == 200, resp.get_data(as_text=True)
    _db.session.expire_all()
    stored = Order.query.get(order.id)
    assert len(stored.order_items) == 2
    assert sorted((item.product_id, item.quantity) for item in stored.order_items) == sorted(
        [(sample_product.id, 6), (lemonade.id, 3)]
    )
    water_item = next(item for item in stored.order_items if item.product_id == sample_product.id)
    assert water_item.id == water_line.id
