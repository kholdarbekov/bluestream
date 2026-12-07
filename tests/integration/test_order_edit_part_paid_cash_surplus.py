"""Owner rule 2026-12-07: a part-paid CASH order edited below what was collected.

The driver collected part of a cash-on-delivery order (its payment PARTIALLY_PAID), and the office then edits the
order to a total below that money. The surplus (collected - new total) becomes the customer's prepaid balance, an
``order_edit_refund`` credit exactly like a fully paid order edited down, and the order counts as paid. An edit that
stays at or above the collected money only re-prices the order (unchanged), and a part-paid business-account order
keeps its own branch (owner Q1, unchanged).

Driven through the admin endpoints the Orders page calls (`adminService.previewOrderEdit` / `submitOrderEdit`) with
the body it sends (`{items: [{orderItemId, productId, quantity}], reason}`).

Money: 15,000 a bottle and a 3,000 delivery fee. 6 bottles = 93,000; the driver collected 60,000.
"""

from datetime import UTC, datetime
from decimal import Decimal

from business_app import db as _db
from business_app.models.order import Order, OrderItem
from business_app.models.payment import CashCollectionEvent, Payment
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.loyalty_service import LoyaltyService
from shared.enums import CashCollectionSource, OrderStatus, PaymentMethod, PaymentStatus

COLLECTED = Decimal("60000.00")


def _delivered_order(user, product, *, quantity: int, payment_method: PaymentMethod) -> Order:
    unit_price = Decimal(str(product.base_price))
    subtotal = unit_price * quantity
    order = Order(
        user_id=user.id,
        status=OrderStatus.DELIVERED,
        subtotal=subtotal,
        discount_amount=Decimal("0.00"),
        delivery_fee=Decimal("3000.00"),
        loyalty_discount=Decimal("0.00"),
        tier_discount=Decimal("0.00"),
        total_amount=subtotal + Decimal("3000.00"),
        payment_method=payment_method,
        is_paid=False,
        created_at=datetime.now(UTC),
    )
    _db.session.add(order)
    _db.session.flush()
    _db.session.add(
        OrderItem(
            order_id=order.id,
            product_id=product.id,
            quantity=quantity,
            unit_price=unit_price,
            discount_amount=Decimal("0.00"),
            total_price=subtotal,
        )
    )
    _db.session.commit()
    # The loyalty account every returning customer holds: without it the edit's points estimate creates it and
    # commits mid-plan.
    LoyaltyService().get_or_create_loyalty_account(user.id)
    return order


def _part_paid_cash_order(user, product, admin, collected: Decimal = COLLECTED) -> Order:
    """A delivered cash order of 6 bottles (93,000) whose collection took `collected` (60,000 unless a test says
    otherwise) through the real collection path."""
    order = _delivered_order(user, product, quantity=6, payment_method=PaymentMethod.CASH)
    total = Decimal(str(order.total_amount))
    _db.session.add(
        Payment(
            user_id=user.id,
            order_id=order.id,
            amount=total,
            amount_collected=Decimal("0.00"),
            outstanding_amount=total,
            payment_method=PaymentMethod.CASH,
            status=PaymentStatus.PENDING,
        )
    )
    _db.session.commit()
    CashCollectionService().post_collection(
        customer_id=user.id,
        amount=collected,
        source=CashCollectionSource.STANDALONE_MEETING,
        recorded_by_user_id=admin.id,
        order_id=order.id,
        notes="part of the order paid at the door",
    )
    _db.session.expire_all()
    order = Order.query.get(order.id)
    assert order.payment.status == PaymentStatus.PARTIALLY_PAID
    assert Decimal(str(order.payment.amount_collected)) == collected
    return order


def _body(order, product, quantity):
    return {
        "items": [{"orderItemId": order.order_items[0].id, "productId": product.id, "quantity": quantity}],
        "reason": f"customer kept {quantity} bottles",
    }


def _refund_events(order_id):
    return (
        CashCollectionEvent.query.filter_by(order_id=order_id)
        .filter(CashCollectionEvent.idempotency_key.like("order_edit_refund:%"))
        .all()
    )


def test_part_paid_cash_order_edited_below_collected_credits_the_surplus_and_counts_paid(
    client, db, admin_user, admin_claim_headers, sample_user, sample_product
):
    """6 -> 2 bottles: the new total is 33,000, the driver holds 60,000, so 27,000 goes to the customer's balance as
    an order-edit refund and the order is paid. The preview names the same 27,000 the apply books."""
    cash = CashCollectionService()
    order = _part_paid_cash_order(sample_user, sample_product, admin_user)
    order_id = order.id
    balance_before = cash.get_customer_prepaid_balance(sample_user.id)
    body = _body(order, sample_product, 2)

    preview = client.post(f"/api/v1/admin/orders/{order_id}/edit-preview", json=body, headers=admin_claim_headers)
    assert preview.status_code == 200, preview.get_data(as_text=True)
    previewed = preview.get_json()["data"]
    assert previewed["blocking_reasons"] == []
    assert previewed["totals_after"]["total_amount"] == 33000.0
    payment_preview = previewed["cascade_summary"]["payment"]
    assert payment_preview["action"] == "create_prepayment_credit"
    assert payment_preview["prepayment_amount"] == 27000.0
    assert payment_preview["additional_charge"] == 0.0
    assert payment_preview["additional_cash_required"] == 0.0

    applied = client.post(f"/api/v1/admin/orders/{order_id}/edit", json=body, headers=admin_claim_headers)
    assert applied.status_code == 200, applied.get_data(as_text=True)
    cash_summary = applied.get_json()["data"]["cascade_summary"]["cash"]
    assert cash_summary["action"] == "prepayment_created"
    # Preview == apply on every money figure the admin sees.
    for key in (
        "prepayment_amount",
        "additional_charge",
        "additional_cash_required",
        "prepayment_credit_applied",
        "balance_spent",
        "balance_gained",
    ):
        assert cash_summary[key] == payment_preview[key], key

    _db.session.expire_all()
    stored = Order.query.get(order_id)
    payment = stored.payment
    assert Decimal(str(stored.total_amount)) == Decimal("33000.00")
    assert stored.is_paid is True
    assert payment.status == PaymentStatus.COMPLETED
    assert Decimal(str(payment.outstanding_amount)) == Decimal("0.00")
    # The money the driver collected stays on the payment (audit); the surplus is booked back as credit.
    assert Decimal(str(payment.amount_collected)) == COLLECTED
    # Who handed over the cash is recorded (a completed cash payment names its collector).
    assert payment.collected_by == admin_user.id

    refunds = _refund_events(order_id)
    assert [event.amount for event in refunds] == [Decimal("27000.00")]
    assert refunds[0].id == cash_summary["event_id"]
    assert refunds[0].driver_cash_session_id is None
    assert cash.get_customer_prepaid_balance(sample_user.id) - balance_before == Decimal("27000.00")


def test_part_paid_cash_order_edited_but_still_above_collected_only_reprices(
    client, db, admin_user, admin_claim_headers, sample_user, sample_product
):
    """6 -> 4 bottles: the new total 63,000 is still above the 60,000 collected, so nothing goes back: the order owes
    3,000 and stays part-paid, as before the rule."""
    cash = CashCollectionService()
    order = _part_paid_cash_order(sample_user, sample_product, admin_user)
    order_id = order.id
    body = _body(order, sample_product, 4)

    preview = client.post(f"/api/v1/admin/orders/{order_id}/edit-preview", json=body, headers=admin_claim_headers)
    assert preview.status_code == 200, preview.get_data(as_text=True)
    assert preview.get_json()["data"]["cascade_summary"]["payment"]["action"] == "totals_only"

    applied = client.post(f"/api/v1/admin/orders/{order_id}/edit", json=body, headers=admin_claim_headers)
    assert applied.status_code == 200, applied.get_data(as_text=True)
    cash_summary = applied.get_json()["data"]["cascade_summary"]["cash"]
    assert cash_summary == {"action": "no_payment_adjustment_needed", "amount": -30000.0}

    _db.session.expire_all()
    stored = Order.query.get(order_id)
    payment = stored.payment
    assert Decimal(str(stored.total_amount)) == Decimal("63000.00")
    assert Decimal(str(payment.amount)) == Decimal("63000.00")
    assert Decimal(str(payment.amount_collected)) == COLLECTED
    assert Decimal(str(payment.outstanding_amount)) == Decimal("3000.00")
    assert payment.status == PaymentStatus.PARTIALLY_PAID
    assert stored.is_paid is False
    assert _refund_events(order_id) == []
    assert cash.get_customer_prepaid_balance(sample_user.id) == Decimal("0.00")


def test_part_paid_cash_order_edited_to_exactly_what_was_collected_counts_paid_with_no_credit(
    client, db, admin_user, admin_claim_headers, sample_user, sample_product
):
    """The driver collected 48,000 of 93,000; 6 -> 3 bottles makes the order exactly 48,000. Nothing goes back and
    nothing is owed, so the order counts as paid (owner rule 2026-12-07), with its collector stamped. Before, the
    payment stayed PARTIALLY_PAID with nothing outstanding and the order unpaid."""
    cash = CashCollectionService()
    collected = Decimal("48000.00")
    order = _part_paid_cash_order(sample_user, sample_product, admin_user, collected=collected)
    order_id = order.id
    balance_before = cash.get_customer_prepaid_balance(sample_user.id)
    body = _body(order, sample_product, 3)

    preview = client.post(f"/api/v1/admin/orders/{order_id}/edit-preview", json=body, headers=admin_claim_headers)
    assert preview.status_code == 200, preview.get_data(as_text=True)
    previewed = preview.get_json()["data"]
    assert previewed["blocking_reasons"] == []
    assert previewed["totals_after"]["total_amount"] == 48000.0
    payment_preview = previewed["cascade_summary"]["payment"]
    assert payment_preview["prepayment_amount"] == 0.0
    assert payment_preview["additional_charge"] == 0.0
    assert payment_preview["additional_cash_required"] == 0.0

    applied = client.post(f"/api/v1/admin/orders/{order_id}/edit", json=body, headers=admin_claim_headers)
    assert applied.status_code == 200, applied.get_data(as_text=True)
    cash_summary = applied.get_json()["data"]["cascade_summary"]["cash"]
    for key in ("prepayment_amount", "additional_charge", "additional_cash_required"):
        assert cash_summary.get(key, 0.0) == payment_preview[key], key

    _db.session.expire_all()
    stored = Order.query.get(order_id)
    payment = stored.payment
    assert Decimal(str(stored.total_amount)) == Decimal("48000.00")
    assert stored.is_paid is True
    assert payment.status == PaymentStatus.COMPLETED
    assert Decimal(str(payment.outstanding_amount)) == Decimal("0.00")
    assert Decimal(str(payment.amount_collected)) == collected
    assert payment.collected_by == admin_user.id
    assert _refund_events(order_id) == []
    assert cash.get_customer_prepaid_balance(sample_user.id) == balance_before


def test_part_paid_business_account_order_edited_below_collected_keeps_its_branch(
    client, db, admin_claim_headers, sample_user, sample_product
):
    """Owner Q1: a part-paid business-account order is not a cash order. Edited 6 -> 2 bottles below the 60,000 it
    holds, it is only re-priced: no credit is booked and the customer's balance does not move."""
    cash = CashCollectionService()
    order = _delivered_order(sample_user, sample_product, quantity=6, payment_method=PaymentMethod.BUSINESS_ACCOUNT)
    order_id = order.id
    total = Decimal(str(order.total_amount))
    _db.session.add(
        Payment(
            user_id=sample_user.id,
            order_id=order_id,
            amount=total,
            amount_collected=COLLECTED,
            outstanding_amount=total - COLLECTED,
            payment_method=PaymentMethod.BUSINESS_ACCOUNT,
            status=PaymentStatus.PARTIALLY_PAID,
        )
    )
    _db.session.commit()
    body = _body(order, sample_product, 2)

    preview = client.post(f"/api/v1/admin/orders/{order_id}/edit-preview", json=body, headers=admin_claim_headers)
    assert preview.status_code == 200, preview.get_data(as_text=True)
    assert preview.get_json()["data"]["cascade_summary"]["payment"]["action"] == "totals_only"

    applied = client.post(f"/api/v1/admin/orders/{order_id}/edit", json=body, headers=admin_claim_headers)
    assert applied.status_code == 200, applied.get_data(as_text=True)
    assert applied.get_json()["data"]["cascade_summary"]["cash"] == {
        "action": "no_payment_adjustment_needed",
        "amount": -60000.0,
    }

    _db.session.expire_all()
    stored = Order.query.get(order_id)
    assert Decimal(str(stored.total_amount)) == Decimal("33000.00")
    assert Decimal(str(stored.payment.amount)) == Decimal("33000.00")
    assert stored.is_paid is False
    assert _refund_events(order_id) == []
    assert cash.get_customer_prepaid_balance(sample_user.id) == Decimal("0.00")


def _edit(client, headers, order_id, lines, reason):
    """The Orders page's preview then Apply for `lines` [(order item id or None, product id, quantity)]. Returns the
    preview's payment summary and the apply's cash summary."""
    body = {
        "items": [
            {"orderItemId": item_id, "productId": product_id, "quantity": quantity}
            for item_id, product_id, quantity in lines
        ],
        "reason": reason,
    }
    preview = client.post(f"/api/v1/admin/orders/{order_id}/edit-preview", json=body, headers=headers)
    assert preview.status_code == 200, preview.get_data(as_text=True)
    assert preview.get_json()["data"]["blocking_reasons"] == []
    applied = client.post(f"/api/v1/admin/orders/{order_id}/edit", json=body, headers=headers)
    assert applied.status_code == 200, applied.get_data(as_text=True)
    previewed = preview.get_json()["data"]["cascade_summary"]["payment"]
    return previewed, applied.get_json()["data"]["cascade_summary"]["cash"]


def _payment_state(order_id):
    _db.session.expire_all()
    order = Order.query.get(order_id)
    payment = order.payment
    return {
        "total": Decimal(str(order.total_amount)),
        "amount": Decimal(str(payment.amount)),
        "collected": Decimal(str(payment.amount_collected)),
        "outstanding": Decimal(str(payment.outstanding_amount)),
        "status": payment.status,
        "is_paid": order.is_paid,
    }


MONEY_KEYS = ("additional_charge", "additional_cash_required", "prepayment_credit_applied", "prepayment_amount")


def test_an_edit_after_an_edit_down_then_up_keeps_the_extra_owed(
    client, db, admin_user, admin_claim_headers, sample_user, sample_product, sample_category
):
    """Paid at the door 63,000 (4 bottles). Edited down to 2 (33,000): 30,000 is booked back as credit, and that
    credit pays the customer's other open debt, so the balance is 0. Edited up to 5 (78,000): the real extra 45,000 is
    owed (payment 108,000 = total + the 30,000 given back). Every later edit that stays above the 33,000 still paying
    for the order must keep the extra owed: 5 -> 4 (63,000) owes 30,000, and a same-total swap (3 water + 1 other at
    15,000) still owes 30,000. Before, those edits took the unpaid branch: the payment became the new total with
    nothing outstanding and the debt vanished."""
    from tests.integration.test_admin_order_edit import _second_product

    cash = CashCollectionService()
    order = _delivered_order(sample_user, sample_product, quantity=4, payment_method=PaymentMethod.CASH)
    order.is_paid = True
    order_id, line_id = order.id, order.order_items[0].id
    _db.session.add(
        Payment(
            user_id=sample_user.id,
            order_id=order_id,
            amount=Decimal("63000.00"),
            amount_collected=Decimal("63000.00"),
            outstanding_amount=Decimal("0.00"),
            payment_method=PaymentMethod.CASH,
            status=PaymentStatus.COMPLETED,
            collected_by=admin_user.id,
        )
    )
    other = _delivered_order(sample_user, sample_product, quantity=2, payment_method=PaymentMethod.CASH)
    _db.session.add(
        Payment(
            user_id=sample_user.id,
            order_id=other.id,
            amount=Decimal("33000.00"),
            amount_collected=Decimal("0.00"),
            outstanding_amount=Decimal("33000.00"),
            payment_method=PaymentMethod.CASH,
            status=PaymentStatus.PENDING,
        )
    )
    _db.session.commit()
    water = sample_product.id

    _edit(client, admin_claim_headers, order_id, [(line_id, water, 2)], "customer kept 2 bottles")
    # The credit paid the other open debt (30,000 of its 33,000), so nothing is left to cover a later extra.
    assert cash.get_customer_prepaid_balance(sample_user.id) == Decimal("0.00")
    assert Decimal(str(Order.query.get(other.id).payment.outstanding_amount)) == Decimal("3000.00")

    _edit(client, admin_claim_headers, order_id, [(line_id, water, 5)], "customer took 3 more")
    assert _payment_state(order_id) == {
        "total": Decimal("78000.00"),
        "amount": Decimal("108000.00"),
        "collected": Decimal("63000.00"),
        "outstanding": Decimal("45000.00"),
        "status": PaymentStatus.PARTIALLY_PAID,
        "is_paid": False,
    }

    previewed, applied = _edit(client, admin_claim_headers, order_id, [(line_id, water, 4)], "one bottle back")
    assert previewed["additional_charge"] == 30000.0
    assert previewed["additional_cash_required"] == 30000.0
    assert previewed["prepayment_amount"] == 0.0
    for key in MONEY_KEYS:
        assert applied[key] == previewed[key], key
    owed_30000 = {
        "total": Decimal("63000.00"),
        "amount": Decimal("93000.00"),
        "collected": Decimal("63000.00"),
        "outstanding": Decimal("30000.00"),
        "status": PaymentStatus.PARTIALLY_PAID,
        "is_paid": False,
    }
    assert _payment_state(order_id) == owed_30000

    lemonade = _second_product(sample_category, price="15000.00")
    previewed, applied = _edit(
        client,
        admin_claim_headers,
        order_id,
        [(line_id, water, 3), (None, lemonade.id, 1)],
        "one water swapped for lemonade",
    )
    assert previewed["additional_charge"] == 30000.0
    assert previewed["additional_cash_required"] == 30000.0
    for key in MONEY_KEYS:
        assert applied[key] == previewed[key], key
    assert _payment_state(order_id) == owed_30000
    assert cash.get_customer_prepaid_balance(sample_user.id) == Decimal("0.00")
    assert [event.amount for event in _refund_events(order_id)] == [Decimal("30000.00")]


def test_a_part_paid_cash_order_edited_below_collected_releases_its_booking_reservation(
    client, db, admin_user, admin_claim_headers, sample_user, sample_product
):
    """Before delivery: a 93,000 cash order (6 bottles) holds 20,000 of the customer's balance reserved at booking,
    and 50,000 arrives by personal card transfer, so the order is part-paid. Edited to 2 bottles (33,000): 17,000 goes
    back as credit and the order is paid, so the 20,000 reservation no longer pays anything and returns to the free
    balance: the free balance rises by 37,000 and no live reservation stays on the paid order."""
    from business_app.models.payment import CashCollectionAllocation

    cash = CashCollectionService()
    order = _delivered_order(sample_user, sample_product, quantity=6, payment_method=PaymentMethod.CASH)
    order.status = OrderStatus.CONFIRMED
    order_id = order.id
    _db.session.add(
        Payment(
            user_id=sample_user.id,
            order_id=order_id,
            amount=Decimal("93000.00"),
            amount_collected=Decimal("0.00"),
            outstanding_amount=Decimal("93000.00"),
            payment_method=PaymentMethod.CASH,
            status=PaymentStatus.PENDING,
        )
    )
    _db.session.add(
        CashCollectionEvent(
            customer_id=sample_user.id,
            recorded_by_user_id=admin_user.id,
            amount=Decimal("20000.00"),
            currency="UZS",
            source=CashCollectionSource.STANDALONE_MEETING,
            unapplied_amount=Decimal("20000.00"),
            notes="earlier over-collection",
        )
    )
    _db.session.commit()
    payment = Order.query.get(order_id).payment
    assert cash.reserve_customer_prepaid_credit_for_payment(payment) == Decimal("20000.00")
    _db.session.commit()
    cash.post_collection(
        customer_id=sample_user.id,
        amount=Decimal("50000.00"),
        source=CashCollectionSource.PERSONAL_CARD_TRANSFER,
        recorded_by_user_id=admin_user.id,
        order_id=order_id,
        notes="paid 50,000 to the owner's card before delivery",
    )
    assert _payment_state(order_id)["status"] == PaymentStatus.PARTIALLY_PAID
    assert _payment_state(order_id)["collected"] == Decimal("50000.00")
    assert cash.get_customer_prepaid_balance(sample_user.id) == Decimal("0.00")

    previewed, applied = _edit(
        client, admin_claim_headers, order_id, [(Order.query.get(order_id).order_items[0].id, sample_product.id, 2)],
        "customer kept 2 bottles",
    )
    assert previewed["prepayment_amount"] == 17000.0
    for key in MONEY_KEYS:
        assert applied[key] == previewed[key], key
    state = _payment_state(order_id)
    assert (state["status"], state["is_paid"], state["outstanding"]) == (PaymentStatus.COMPLETED, True, Decimal("0.00"))
    assert [event.amount for event in _refund_events(order_id)] == [Decimal("17000.00")]
    assert (
        CashCollectionAllocation.query.filter_by(
            payment_id=Order.query.get(order_id).payment.id, allocation_mode="prepaid_reservation", reversed_at=None
        ).count()
        == 0
    )
    assert cash.get_customer_prepaid_balance(sample_user.id) == Decimal("37000.00")
