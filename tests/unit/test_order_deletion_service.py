from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from business_app import db
from business_app.models.delivery import Delivery, DeliveryStatusHistory
from business_app.models.loyalty import LoyaltyTransaction
from business_app.models.notification import Notification
from business_app.models.order import Order, OrderItem, OrderStatusHistory
from business_app.models.payment import (
    CashCollectionAllocation,
    CashCollectionEvent,
    CustomerCreditPayout,
    CustomerCreditPayoutDebit,
    Payment,
    PaymentFiscalization,
    PaymentTransaction,
)
from business_app.models.sales_pay import (
    SalesPayLedgerLine,
    SalesPayPeriod,
    SalesPayPlan,
    SalesPayPlanRate,
    SalesPayPlanVersion,
)
from business_app.services.order_deletion_service import (
    PAYOUT_PROTECTED_REFUSAL,
    PROTECTED_REFUSAL,
    PROTECTED_REFUSALS,
    PROTECTED_TABLES,
    STOCK_MOVEMENT_PROTECTED_REFUSAL,
    OrderDeletionService,
)
from business_app.utils.constants import (
    LoyaltyTransactionType,
    NotificationChannel,
)
from shared.enums import (
    CashCollectionSource,
    DeliveryStatus,
    OrderStatus,
    PaymentMethod,
    PaymentStatus,
)
def _create_order(*, user_id: int, order_number: str, amount: Decimal) -> Order:
    order = Order(
        user_id=user_id,
        order_number=order_number,
        status=OrderStatus.PENDING,
        subtotal=amount,
        delivery_fee=Decimal('0.00'),
        total_amount=amount,
        payment_method=PaymentMethod.CASH,
        created_at=datetime.now(UTC),
    )
    db.session.add(order)
    db.session.flush()
    return order


def _create_payment(*, user_id: int, order_id: int, amount: Decimal, payment_id: str) -> Payment:
    payment = Payment(
        payment_id=payment_id,
        user_id=user_id,
        order_id=order_id,
        amount=amount,
        payment_method=PaymentMethod.CASH,
        status=PaymentStatus.COMPLETED,
        collected_by=user_id,  # completed cash requires a collector (ARCH-006)
    )
    db.session.add(payment)
    db.session.flush()
    return payment


def test_delete_order_by_number_removes_dependency_tree_and_keeps_other_orders(
    db, sample_user, sample_product
):
    target_order = _create_order(
        user_id=sample_user.id,
        order_number='ORD-DEL-TARGET',
        amount=Decimal('18000.00'),
    )
    keep_order = _create_order(
        user_id=sample_user.id,
        order_number='ORD-DEL-KEEP',
        amount=Decimal('22000.00'),
    )

    target_item = OrderItem(
        order_id=target_order.id,
        product_id=sample_product.id,
        quantity=1,
        unit_price=Decimal('18000.00'),
        total_price=Decimal('18000.00'),
    )
    keep_item = OrderItem(
        order_id=keep_order.id,
        product_id=sample_product.id,
        quantity=1,
        unit_price=Decimal('22000.00'),
        total_price=Decimal('22000.00'),
    )
    db.session.add_all([target_item, keep_item])
    db.session.flush()

    target_delivery = Delivery(
        order_id=target_order.id,
        status=DeliveryStatus.SCHEDULED,
        scheduled_date=datetime.now(UTC),
        scheduled_time_slot='09:00-12:00',
    )
    keep_delivery = Delivery(
        order_id=keep_order.id,
        status=DeliveryStatus.SCHEDULED,
        scheduled_date=datetime.now(UTC),
        scheduled_time_slot='12:00-15:00',
    )
    db.session.add_all([target_delivery, keep_delivery])
    db.session.flush()

    db.session.add_all(
        [
            DeliveryStatusHistory(
                delivery_id=target_delivery.id,
                old_status=DeliveryStatus.SCHEDULED,
                new_status=DeliveryStatus.ASSIGNED,
                changed_at=datetime.now(UTC),
            ),
            DeliveryStatusHistory(
                delivery_id=keep_delivery.id,
                old_status=DeliveryStatus.SCHEDULED,
                new_status=DeliveryStatus.ASSIGNED,
                changed_at=datetime.now(UTC),
            ),
        ]
    )

    target_payment = _create_payment(
        user_id=sample_user.id,
        order_id=target_order.id,
        amount=Decimal('18000.00'),
        payment_id=f'pay-target-{uuid4().hex[:8]}',
    )
    keep_payment = _create_payment(
        user_id=sample_user.id,
        order_id=keep_order.id,
        amount=Decimal('22000.00'),
        payment_id=f'pay-keep-{uuid4().hex[:8]}',
    )

    db.session.add_all(
        [
            PaymentTransaction(
                payment_id=target_payment.id,
                transaction_type='charge',
                amount=Decimal('18000.00'),
                status='success',
                success=True,
            ),
            PaymentTransaction(
                payment_id=keep_payment.id,
                transaction_type='charge',
                amount=Decimal('22000.00'),
                status='success',
                success=True,
            ),
            PaymentFiscalization(payment_id=target_payment.id),
            PaymentFiscalization(payment_id=keep_payment.id),
        ]
    )

    target_event = CashCollectionEvent(
        customer_id=sample_user.id,
        order_id=target_order.id,
        delivery_id=target_delivery.id,
        amount=Decimal('18000.00'),
        source=CashCollectionSource.DELIVERY_COMPLETION,
        occurred_at=datetime.now(UTC),
    )
    keep_event = CashCollectionEvent(
        customer_id=sample_user.id,
        order_id=keep_order.id,
        delivery_id=keep_delivery.id,
        amount=Decimal('22000.00'),
        source=CashCollectionSource.DELIVERY_COMPLETION,
        occurred_at=datetime.now(UTC),
    )
    db.session.add_all([target_event, keep_event])
    db.session.flush()

    db.session.add_all(
        [
            CashCollectionAllocation(
                cash_collection_event_id=target_event.id,
                payment_id=target_payment.id,
                order_id=target_order.id,
                allocated_amount=Decimal('18000.00'),
            ),
            CashCollectionAllocation(
                cash_collection_event_id=keep_event.id,
                payment_id=keep_payment.id,
                order_id=keep_order.id,
                allocated_amount=Decimal('22000.00'),
            ),
        ]
    )

    db.session.add_all(
        [
            LoyaltyTransaction(
                user_id=sample_user.id,
                points=10,
                transaction_type=LoyaltyTransactionType.EARNED,
                description='Target loyalty transaction',
                order_id=target_order.id,
            ),
            LoyaltyTransaction(
                user_id=sample_user.id,
                points=20,
                transaction_type=LoyaltyTransactionType.EARNED,
                description='Keep loyalty transaction',
                order_id=keep_order.id,
            ),
        ]
    )

    db.session.add_all(
        [
            Notification(
                user_id=sample_user.id,
                notification_type='order_update',
                channel=NotificationChannel.SMS,
                title='Target order notification',
                message='Target message',
                order_id=target_order.id,
                delivery_id=target_delivery.id,
            ),
            Notification(
                user_id=sample_user.id,
                notification_type='order_update',
                channel=NotificationChannel.SMS,
                title='Keep order notification',
                message='Keep message',
                order_id=keep_order.id,
                delivery_id=keep_delivery.id,
            ),
        ]
    )

    db.session.add_all(
        [
            OrderStatusHistory(
                order_id=target_order.id,
                old_status=OrderStatus.PENDING,
                new_status=OrderStatus.CONFIRMED,
                changed_at=datetime.now(UTC),
            ),
            OrderStatusHistory(
                order_id=keep_order.id,
                old_status=OrderStatus.PENDING,
                new_status=OrderStatus.CONFIRMED,
                changed_at=datetime.now(UTC),
            ),
        ]
    )
    db.session.commit()

    target_order_id = target_order.id
    target_order_number = target_order.order_number
    target_delivery_id = target_delivery.id
    target_payment_id = target_payment.id
    keep_order_id = keep_order.id

    service = OrderDeletionService()
    dry_run = service.delete_order_by_number(target_order_number, apply_changes=False)
    assert dry_run['found'] is True
    assert dry_run['applied'] is False
    assert dry_run['rows_by_table']['orders'] == 1
    assert dry_run['rows_by_table']['order_items'] == 1
    assert dry_run['rows_by_table']['payments'] == 1
    assert dry_run['rows_by_table']['deliveries'] == 1

    result = service.delete_order_by_number(target_order_number, apply_changes=True)
    assert result['found'] is True
    assert result['applied'] is True
    assert result['deleted_rows_by_table']['orders'] == 1

    assert Order.query.filter_by(id=target_order_id).first() is None
    assert OrderItem.query.filter_by(order_id=target_order_id).count() == 0
    assert Delivery.query.filter_by(order_id=target_order_id).count() == 0
    assert DeliveryStatusHistory.query.filter_by(delivery_id=target_delivery_id).count() == 0
    assert Payment.query.filter_by(order_id=target_order_id).count() == 0
    assert PaymentTransaction.query.filter_by(payment_id=target_payment_id).count() == 0
    assert PaymentFiscalization.query.filter_by(payment_id=target_payment_id).count() == 0
    assert CashCollectionEvent.query.filter_by(order_id=target_order_id).count() == 0
    assert CashCollectionAllocation.query.filter_by(order_id=target_order_id).count() == 0
    assert LoyaltyTransaction.query.filter_by(order_id=target_order_id).count() == 0
    assert Notification.query.filter_by(order_id=target_order_id).count() == 0
    assert OrderStatusHistory.query.filter_by(order_id=target_order_id).count() == 0

    assert Order.query.filter_by(id=keep_order_id).first() is not None
    assert OrderItem.query.filter_by(order_id=keep_order_id).count() == 1
    assert Delivery.query.filter_by(order_id=keep_order_id).count() == 1
    assert Payment.query.filter_by(order_id=keep_order_id).count() == 1
    assert CashCollectionEvent.query.filter_by(order_id=keep_order_id).count() == 1
    assert LoyaltyTransaction.query.filter_by(order_id=keep_order_id).count() == 1
    assert Notification.query.filter_by(order_id=keep_order_id).count() == 1


def test_delete_order_by_number_returns_not_found_for_unknown_order(db):
    service = OrderDeletionService()

    result = service.delete_order_by_number('ORD-DOES-NOT-EXIST', apply_changes=True)

    assert result['found'] is False
    assert result['applied'] is False
    assert result['total_rows'] == 0


def _post_credit_line(*, order: Order, agent_id: int, admin_id: int) -> SalesPayLedgerLine:
    """The row the ledger sync writes when it credits an agent's order (spec §4.4)."""
    october = date(2026, 10, 1)
    plan = SalesPayPlan(name='Standard', created_by_user_id=admin_id)
    period = SalesPayPeriod(month_start=october, status='open', is_shadow=False, holidays=[])
    db.session.add_all([plan, period])
    db.session.flush()
    version = SalesPayPlanVersion(
        plan_id=plan.id,
        version_no=1,
        effective_month=october,
        gate_bands=[{'min_pct': '0.0', 'multiplier': '1.000'}],
        gate_min_visits_due=20,
        bonus_amount=Decimal('300000'),
        bonus_window_days=60,
        bonus_min_orders_with_total=2,
        bonus_min_combined_total=Decimal('500000'),
        bonus_min_orders_any_amount=5,
        bonus_prior_customer_lookback_days=180,
        created_by_user_id=admin_id,
    )
    db.session.add(version)
    db.session.flush()
    db.session.add(
        SalesPayPlanRate(
            plan_version_id=version.id, product_id=None, from_unit=1, rate_mode='per_unit', rate_value=Decimal('1500')
        )
    )
    line = SalesPayLedgerLine(
        agent_user_id=agent_id,
        period_id=period.id,
        kind='commission_credit',
        order_id=order.id,
        plan_version_id=version.id,
        amount=None,  # v5: a commission line records a level, never money
        earned_month=october,
        occurred_at=datetime(2026, 10, 4, 9, 12, tzinfo=UTC),
        idempotency_key=f'commission:{order.id}:1',
        snapshot={'order_number': order.order_number},
    )
    db.session.add(line)
    db.session.flush()
    return line


def test_the_protected_tables_and_the_refusal_text_are_the_contracts():
    assert PROTECTED_TABLES == ("sales_pay_ledger_lines", "customer_credit_payout_debits", "stock_movements")
    assert PROTECTED_REFUSALS == {
        'sales_pay_ledger_lines': PROTECTED_REFUSAL,
        'customer_credit_payout_debits': PAYOUT_PROTECTED_REFUSAL,
        'stock_movements': STOCK_MOVEMENT_PROTECTED_REFUSAL,
    }
    assert PAYOUT_PROTECTED_REFUSAL == (
        "prepayment returns drew on this order's cash collections; the order cannot be hard-deleted"
    )
    assert PROTECTED_REFUSAL == (
        'sales-agent pay ledger lines reference this order; a credited order cannot be hard-deleted'
    )


def test_a_credited_order_is_refused_not_deleted(db, sample_user, sample_product, monkeypatch):
    """T-DEL-1 (spec §3.6): a pay ledger line makes its order undeletable.

    The walk would otherwise delete the line together with the order. A hard-deleted credited
    order then keeps its commission forever, because the sync can no longer see the order to
    reverse it. The dry run says so, and applying refuses before any write. The bottle-ledger
    reversal is the first write `execute_deletion_plan` makes, so it must never run.

    The operator script calls `build_deletion_plan` and then `execute_deletion_plan` directly,
    so that path is driven too.
    """
    reversal_calls = []

    def _reversal_spy(self, plan):
        reversal_calls.append(plan['order_number'])
        return plan

    monkeypatch.setattr(OrderDeletionService, '_plan_with_bottle_ledger_reversed', _reversal_spy)

    order = _create_order(user_id=sample_user.id, order_number='SA_000777_26', amount=Decimal('120000.00'))
    db.session.add(
        OrderItem(
            order_id=order.id,
            product_id=sample_product.id,
            quantity=6,
            unit_price=Decimal('20000.00'),
            total_price=Decimal('120000.00'),
        )
    )
    line = _post_credit_line(order=order, agent_id=sample_user.id, admin_id=sample_user.id)
    db.session.commit()
    order_id, line_id = order.id, line.id

    service = OrderDeletionService()
    dry_run = service.delete_order_by_number('SA_000777_26', apply_changes=False)
    assert dry_run['found'] is True
    assert dry_run['applied'] is False
    assert dry_run['refused'] == PROTECTED_REFUSAL
    assert dry_run['rows_by_table']['sales_pay_ledger_lines'] == 1

    with pytest.raises(RuntimeError) as exc_info:
        service.delete_order_by_number('SA_000777_26', apply_changes=True)
    assert str(exc_info.value) == PROTECTED_REFUSAL

    plan = service.build_deletion_plan('SA_000777_26')
    assert plan['refused'] == PROTECTED_REFUSAL
    with pytest.raises(RuntimeError) as exc_info:
        service.execute_deletion_plan(plan)
    assert str(exc_info.value) == PROTECTED_REFUSAL

    assert reversal_calls == []
    db.session.expire_all()
    assert Order.query.filter_by(id=order_id).count() == 1
    assert OrderItem.query.filter_by(order_id=order_id).count() == 1
    assert SalesPayLedgerLine.query.filter_by(id=line_id).count() == 1


def test_an_uncredited_order_is_not_refused(db, sample_user):
    """The other half of T-DEL-1: with no pay line, the plan says `refused: None` and deletes."""
    order = _create_order(user_id=sample_user.id, order_number='SA_000778_26', amount=Decimal('60000.00'))
    db.session.commit()
    order_id = order.id

    service = OrderDeletionService()
    dry_run = service.delete_order_by_number('SA_000778_26', apply_changes=False)
    assert dry_run['refused'] is None

    result = service.delete_order_by_number('SA_000778_26', apply_changes=True)
    assert result['applied'] is True
    assert Order.query.filter_by(id=order_id).first() is None


@pytest.mark.parametrize('voided', [False, True])
def test_order_whose_cash_funds_a_payout_is_undeletable(db, sample_user, voided):
    """A debit row, live or undone, makes the order that funded the event undeletable."""
    order = _create_order(user_id=sample_user.id, order_number='PO_000778_26', amount=Decimal('50000.00'))
    event = CashCollectionEvent(
        customer_id=sample_user.id,
        order_id=order.id,
        amount=Decimal('50000.00'),
        currency='UZS',
        source=CashCollectionSource.ADMIN_ADJUSTMENT,
        occurred_at=datetime.now(UTC),
        unapplied_amount=Decimal('20000.00'),
    )
    payout = CustomerCreditPayout(
        customer_id=sample_user.id,
        amount=Decimal('30000.00'),
        paid_by='office',
        reason='paid back in cash',
        paid_at=datetime.now(UTC),
        actor_user_id=sample_user.id,
        idempotency_key=f'del-{voided}',
        voided_at=datetime.now(UTC) if voided else None,
        voided_by_user_id=sample_user.id if voided else None,
        void_reason='entered twice' if voided else None,
    )
    db.session.add_all([event, payout])
    db.session.flush()
    db.session.add(
        CustomerCreditPayoutDebit(
            payout_id=payout.id,
            cash_collection_event_id=event.id,
            amount=Decimal('30000.00'),
            revenue_counted=False,
            card_click=False,
        )
    )
    db.session.commit()
    order_id = order.id

    service = OrderDeletionService()
    dry_run = service.delete_order_by_number('PO_000778_26', apply_changes=False)
    assert dry_run['refused'] == PAYOUT_PROTECTED_REFUSAL
    assert dry_run['rows_by_table']['customer_credit_payout_debits'] == 1

    with pytest.raises(RuntimeError) as exc_info:
        service.delete_order_by_number('PO_000778_26', apply_changes=True)
    assert str(exc_info.value) == PAYOUT_PROTECTED_REFUSAL

    db.session.expire_all()
    assert Order.query.filter_by(id=order_id).count() == 1
    assert CustomerCreditPayoutDebit.query.count() == 1
