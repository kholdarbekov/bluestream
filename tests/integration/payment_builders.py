"""Payment rows integration tests start from."""

import itertools
from datetime import UTC, datetime
from decimal import Decimal

from business_app.models.order import Order
from business_app.models.payment import Payment
from shared.enums import OrderStatus, PaymentMethod, PaymentStatus

_DEBT_SEQ = itertools.count(1)


def seed_click_payment(
    db,
    order,
    payment_id_str: str = 'PAY_CLICK_TEST',
    *,
    click_paydoc_id: str = '20240101000001',
) -> Payment:
    """Seed a PENDING Click Payment row.

    ``click_paydoc_id`` is required by ``_resolve_click_payment_id`` for the
    refund/status/reconcile paths. Default seeds a deterministic value so
    refund/reconcile cells don't have to set up provider_data themselves.
    """
    payment = Payment(
        order_id=order.id,
        user_id=order.user_id,
        payment_method=PaymentMethod.CLICK,
        amount=order.total_amount,
        currency='UZS',
        status=PaymentStatus.PENDING,
        payment_id=payment_id_str,
        provider_data={'click': {'click_paydoc_id': str(click_paydoc_id)}},
    )
    db.session.add(payment)
    db.session.commit()
    return payment


def delivered_debt(db, user, *, method=PaymentMethod.CASH, amount, collected=0) -> Payment:
    """SETUP ONLY: a DELIVERED order of `user`'s that still owes money: its payment on `method` for `amount`, of which
    `collected` is already paid (PENDING when nothing is, PARTIALLY_PAID otherwise). A non-cash rail that is
    PARTIALLY_PAID is the "edited up after settlement" shape: an open receivable on the gateway's payment."""
    amount = Decimal(str(amount))
    collected = Decimal(str(collected))
    n = next(_DEBT_SEQ)
    order = Order(
        user_id=user.id,
        order_number=f"ORD-DEBT-{n:06d}",
        status=OrderStatus.DELIVERED,
        subtotal=amount,
        delivery_fee=Decimal("0.00"),
        discount_amount=Decimal("0.00"),
        loyalty_discount=Decimal("0.00"),
        total_amount=amount,
        payment_method=method,
        is_paid=False,
        created_at=datetime.now(UTC),
    )
    db.session.add(order)
    db.session.flush()
    payment = Payment(
        order_id=order.id,
        user_id=user.id,
        payment_method=method,
        amount=amount,
        amount_collected=collected,
        outstanding_amount=amount - collected,
        currency="UZS",
        status=PaymentStatus.PARTIALLY_PAID if collected > 0 else PaymentStatus.PENDING,
        payment_id=f"pay_debt_{n}",
        created_at=datetime.now(UTC),
    )
    db.session.add(payment)
    db.session.commit()
    return payment
