"""D1: the purchase AquaCoins an order edit grants are counted on the EDITED order, not the one before it.

An edit can complete a delivered order's payment (a part-paid cash order edited to or below what the driver collected),
which is the moment the order earns its purchase AquaCoins. The award used to fire inside the edit's cash step, before
the order's total was recomputed, so it counted the OLD total and the customer's "you earned N" message named that
number; the edit's own re-quote then took the difference back silently. An order that earned its AquaCoins before the
edit is re-quoted by the same rule the award uses (`get_loyalty_eligible_amount_for_order`: the order total), not its
subtotal, so the delivery fee is not clawed back.

Driven through the admin endpoints the Orders page calls, with the body it sends.

Money: 15,000 a bottle and a 3,000 delivery fee. 6 bottles = 93,000.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from business_app import db as _db
from business_app.models.loyalty import LoyaltyTransaction
from business_app.models.corporate import CorporateContract, CorporateContractStatus
from business_app.models.order import Order, OrderItem
from business_app.models.payment import Payment
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.loyalty_service import LoyaltyService
from business_app.services.order_service import OrderService
from business_app.utils.constants import LoyaltyTransactionType
from shared.enums import CashCollectionSource, PaymentMethod, PaymentStatus
from tests.integration.test_order_edit_part_paid_cash_surplus import _body, _delivered_order, _part_paid_cash_order


@pytest.fixture
def loyalty_pushes(monkeypatch):
    """Every loyalty push the committed requests dispatch, as (user_id, action, data) — the payload, not a count."""
    sent = []
    monkeypatch.setattr(
        "business_app.tasks.notification_tasks.send_loyalty_notification_task.delay",
        lambda user_id, action, data, notification_type_str=None: sent.append((user_id, action, dict(data))),
    )
    return sent


def _points(user_id, amount):
    return LoyaltyService().calculate_points_for_purchase(user_id, int(amount))


def _order_transactions(order_id):
    return LoyaltyTransaction.query.filter_by(order_id=order_id).order_by(LoyaltyTransaction.id).all()


def test_an_edit_that_completes_payment_awards_and_announces_the_edited_total(
    client, db, admin_user, admin_claim_headers, sample_user, sample_product, loyalty_pushes
):
    """6 -> 2 bottles on a delivered order the driver part-collected (60,000 of 93,000): the new total is 33,000 and
    the order is now paid, so it earns its AquaCoins on 33,000, says that number once, and nothing is taken back."""
    order = _part_paid_cash_order(sample_user, sample_product, admin_user)
    order_id = order.id
    body = _body(order, sample_product, 2)
    expected = _points(sample_user.id, Decimal("33000"))
    assert expected > 0
    assert expected != _points(sample_user.id, Decimal("93000"))
    loyalty_pushes.clear()

    preview = client.post(f"/api/v1/admin/orders/{order_id}/edit-preview", json=body, headers=admin_claim_headers)
    assert preview.status_code == 200, preview.get_data(as_text=True)
    assert preview.get_json()["data"]["cascade_summary"]["loyalty"]["new_points_earned"] == expected

    applied = client.post(f"/api/v1/admin/orders/{order_id}/edit", json=body, headers=admin_claim_headers)
    assert applied.status_code == 200, applied.get_data(as_text=True)
    earnings = applied.get_json()["data"]["cascade_summary"]["loyalty"]["earnings"]
    assert earnings["applied"] is True
    assert earnings["new_points_earned"] == expected

    _db.session.expire_all()
    stored = Order.query.get(order_id)
    assert stored.is_paid is True
    assert stored.loyalty_points_earned == expected
    rows = _order_transactions(order_id)
    assert [(row.transaction_type, row.points) for row in rows] == [(LoyaltyTransactionType.EARNED, expected)]
    earned = [push for push in loyalty_pushes if push[1] == "earned"]
    assert [(user_id, data["points"]) for user_id, _, data in earned] == [(sample_user.id, expected)]


def test_an_awarded_order_edited_down_is_requoted_on_its_total_like_the_award(
    client, db, admin_user, admin_claim_headers, sample_user, sample_product, loyalty_pushes
):
    """A delivered order paid in full at the door (93,000) earned its AquaCoins on 93,000. Edited to 5 bottles, its
    total is 78,000: the re-quote counts 78,000 (the award's own rule), takes back only the difference, and sends no
    "you earned" message."""
    order = _part_paid_cash_order(sample_user, sample_product, admin_user)
    order_id = order.id
    CashCollectionService().post_collection(
        customer_id=sample_user.id,
        amount=Decimal("33000.00"),
        source=CashCollectionSource.STANDALONE_MEETING,
        recorded_by_user_id=admin_user.id,
        order_id=order_id,
        notes="the rest paid at the door",
    )
    _db.session.expire_all()
    order = Order.query.get(order_id)
    assert order.payment.status == PaymentStatus.COMPLETED
    awarded = _points(sample_user.id, Decimal("93000"))
    assert order.loyalty_points_earned == awarded
    expected = _points(sample_user.id, Decimal("78000"))
    assert expected != _points(sample_user.id, Decimal("75000"))
    body = _body(order, sample_product, 5)
    loyalty_pushes.clear()

    preview = client.post(f"/api/v1/admin/orders/{order_id}/edit-preview", json=body, headers=admin_claim_headers)
    assert preview.status_code == 200, preview.get_data(as_text=True)
    previewed = preview.get_json()["data"]["cascade_summary"]["loyalty"]
    assert (previewed["old_points_earned"], previewed["new_points_earned"]) == (awarded, expected)

    applied = client.post(f"/api/v1/admin/orders/{order_id}/edit", json=body, headers=admin_claim_headers)
    assert applied.status_code == 200, applied.get_data(as_text=True)
    earnings = applied.get_json()["data"]["cascade_summary"]["loyalty"]["earnings"]
    assert (earnings["old_points_earned"], earnings["new_points_earned"]) == (awarded, expected)
    assert earnings["clawback"] == awarded - expected

    _db.session.expire_all()
    assert Order.query.get(order_id).loyalty_points_earned == expected
    rows = _order_transactions(order_id)
    assert [(row.transaction_type, row.points) for row in rows] == [
        (LoyaltyTransactionType.EARNED, awarded),
        (LoyaltyTransactionType.ADJUSTMENT, -(awarded - expected)),
    ]
    assert [push for push in loyalty_pushes if push[1] == "earned"] == []


def _paid_card_order(user, product, admin, *, quantity=6):
    """A delivered order of `quantity` bottles paid in full by card, with no AquaCoins yet."""
    order = _delivered_order(user, product, quantity=quantity, payment_method=PaymentMethod.CARD)
    total = Decimal(str(order.total_amount))
    _db.session.add(
        Payment(
            user_id=user.id,
            order_id=order.id,
            amount=total,
            amount_collected=total,
            outstanding_amount=Decimal("0.00"),
            payment_method=PaymentMethod.CARD,
            status=PaymentStatus.COMPLETED,
        )
    )
    order.is_paid = True
    _db.session.commit()
    return Order.query.get(order.id)


def test_an_order_an_earlier_edit_already_rewarded_is_requoted_not_awarded_again(
    client, db, admin_user, admin_claim_headers, sample_user, sample_product, loyalty_pushes
):
    """Before D1 an edit of a delivered, paid order that never earned re-quoted it from 0: it granted the AquaCoins as
    an ADJUSTMENT and wrote `loyalty_points_earned`, with no EARNED row. The next edit must re-quote those AquaCoins,
    not award the order again: 6 -> 5 bottles takes back only the difference, and no "you earned" message goes out."""
    order = _paid_card_order(sample_user, sample_product, admin_user)
    order_id = order.id
    granted = _points(sample_user.id, Decimal("93000"))
    # The state that edit left (`reverse_earnings(old=0, new=N)`, then `loyalty_points_earned = N`).
    LoyaltyService().reverse_earnings(
        user_id=sample_user.id, order_id=order_id, old_points_earned=0, new_points_earned=granted, clamp=True
    )
    order = Order.query.get(order_id)
    order.loyalty_points_earned = granted
    _db.session.commit()
    expected = _points(sample_user.id, Decimal("78000"))
    body = _body(order, sample_product, 5)
    loyalty_pushes.clear()

    applied = client.post(f"/api/v1/admin/orders/{order_id}/edit", json=body, headers=admin_claim_headers)
    assert applied.status_code == 200, applied.get_data(as_text=True)
    earnings = applied.get_json()["data"]["cascade_summary"]["loyalty"]["earnings"]
    assert (earnings["old_points_earned"], earnings["new_points_earned"]) == (granted, expected)
    assert earnings["clawback"] == granted - expected

    _db.session.expire_all()
    assert Order.query.get(order_id).loyalty_points_earned == expected
    rows = _order_transactions(order_id)
    assert [(row.transaction_type, row.points) for row in rows] == [
        (LoyaltyTransactionType.ADJUSTMENT, granted),
        (LoyaltyTransactionType.ADJUSTMENT, -(granted - expected)),
    ]
    assert [push for push in loyalty_pushes if push[1] == "earned"] == []


def test_a_line_under_a_contract_that_earns_nothing_is_left_out_by_preview_and_apply_alike(
    client, db, admin_user, admin_claim_headers, sample_user, sample_product, loyalty_pushes
):
    """An order with 2 bottles under a contract that earns no AquaCoins and 4 ordinary bottles earns on the 4 alone.
    It earned 60,000's worth at delivery; edited to 3 ordinary bottles, the preview and the apply both count 45,000."""
    contract = CorporateContract(
        user_id=sample_user.id,
        contract_number=f"C-{uuid4().hex[:10]}",
        name="No loyalty",
        status=CorporateContractStatus.ACTIVE,
        start_date=datetime.now(UTC) - timedelta(days=1),
        currency="UZS",
        is_active=True,
        is_loyalty_points_eligible=False,
    )
    _db.session.add(contract)
    _db.session.commit()
    order = _paid_card_order(sample_user, sample_product, admin_user, quantity=4)
    unit_price = Decimal(str(sample_product.base_price))
    _db.session.add(
        OrderItem(
            order_id=order.id,
            product_id=sample_product.id,
            quantity=2,
            unit_price=unit_price,
            discount_amount=Decimal("0.00"),
            total_price=unit_price * 2,
            contract_id=contract.id,
        )
    )
    order.calculate_total()
    order.payment.amount = order.payment.amount_collected = order.total_amount
    _db.session.commit()
    order_id = order.id
    OrderService().maybe_award_purchase_points(Order.query.get(order_id))
    order = Order.query.get(order_id)
    awarded = _points(sample_user.id, Decimal("60000"))
    assert order.loyalty_points_earned == awarded
    expected = _points(sample_user.id, Decimal("45000"))
    plain = next(item for item in order.order_items if item.contract_id is None)
    body = {
        "items": [{"orderItemId": plain.id, "productId": sample_product.id, "quantity": 3}],
        "reason": "customer kept 3 bottles",
    }
    loyalty_pushes.clear()

    preview = client.post(f"/api/v1/admin/orders/{order_id}/edit-preview", json=body, headers=admin_claim_headers)
    assert preview.status_code == 200, preview.get_data(as_text=True)
    previewed = preview.get_json()["data"]["cascade_summary"]["loyalty"]
    assert (previewed["old_points_earned"], previewed["new_points_earned"]) == (awarded, expected)

    applied = client.post(f"/api/v1/admin/orders/{order_id}/edit", json=body, headers=admin_claim_headers)
    assert applied.status_code == 200, applied.get_data(as_text=True)
    earnings = applied.get_json()["data"]["cascade_summary"]["loyalty"]["earnings"]
    assert (earnings["old_points_earned"], earnings["new_points_earned"]) == (awarded, expected)
    _db.session.expire_all()
    assert Order.query.get(order_id).loyalty_points_earned == expected
