"""The B5 prod repair (decision batch 2026-12-02 §3): `scripts/remediate_ba_click_receipt_provider.py`.

Before the fix a Click receipt filed on a business-account record (an order moved from business account to Click
after its marking codes were consumed) kept `provider_name = "business_account"`, and the filing's USED ledger rows
were stamped the same. The script relabels exactly those to `click`, read-only unless `apply`, and never touches a
genuine business-account consumption.
"""

from decimal import Decimal

import pytest

from business_app.models.order import OrderItem, OrderItemMarkingCodeAllocation
from business_app.models.payment import Payment, PaymentFiscalization
from business_app.models.product import ProductMarkingCode
from scripts.remediate_ba_click_receipt_provider import find_mislabelled, remediate
from shared.enums import (
    FiscalizationStatus,
    MarkingCodeLedgerEventType,
    MarkingCodeStatus,
    OrderStatus,
    PaymentMethod,
    PaymentStatus,
)
from tests.integration.trip_unit_builders import order_with_lines, ten_litre, trip_category, trip_customer

pytestmark = pytest.mark.integration


@pytest.fixture
def water(db):
    return ten_litre(db, trip_category(db), counted=False)


def _click_order_with_record(db, water, *, receipt_id, request_payload, ledger):
    """A Click-paid order (moved there from business account) and its fiscalization record labelled
    `business_account`, COMPLETED, with `receipt_id` and `request_payload`. `ledger` is one USED ledger row per
    `(provider_name, provider_receipt_id)` stamp. Returns `(record id, [ledger row ids])`."""
    order = order_with_lines(
        db, trip_customer(db), [(water, 2)], status=OrderStatus.DELIVERED, payment_method=PaymentMethod.CLICK
    )
    total = Decimal(str(order.total_amount))
    payment = Payment(
        order_id=order.id,
        user_id=order.user_id,
        payment_method=PaymentMethod.CLICK,
        status=PaymentStatus.COMPLETED,
        amount=total,
        amount_collected=total,
        outstanding_amount=Decimal("0.00"),
        currency="UZS",
        payment_id=f"b5-{order.id}",
        provider_transaction_id=f"click-tx-b5-{order.id}",
    )
    db.session.add(payment)
    db.session.flush()
    record = PaymentFiscalization(
        payment_id=payment.id,
        provider_name="business_account",
        status=FiscalizationStatus.COMPLETED,
        provider_receipt_id=receipt_id,
        provider_status="completed",
        request_payload=request_payload,
        attempts=1,
    )
    db.session.add(record)
    db.session.flush()
    item = OrderItem.query.filter_by(order_id=order.id).one()
    row_ids = []
    for n, (provider_name, provider_receipt_id) in enumerate(ledger):
        code = ProductMarkingCode(
            product_id=water.id, order_id=order.id, code=f"B5-{order.id}-{n}", status=MarkingCodeStatus.USED
        )
        db.session.add(code)
        db.session.flush()
        row = OrderItemMarkingCodeAllocation(
            order_item_id=item.id,
            order_id=order.id,
            payment_id=payment.id,
            product_marking_code_id=code.id,
            payment_fiscalization_id=record.id,
            action=MarkingCodeLedgerEventType.USED,
            event_metadata={"provider_name": provider_name, "provider_receipt_id": provider_receipt_id},
        )
        db.session.add(row)
        db.session.flush()
        row_ids.append(row.id)
    db.session.commit()
    return record.id, row_ids


def _state():
    """Every fiscalization record's provider and every ledger row's stamp, as the DB holds them."""
    from business_app import db

    db.session.expire_all()
    return (
        {r.id: r.provider_name for r in PaymentFiscalization.query.all()},
        {r.id: dict(r.event_metadata) for r in OrderItemMarkingCodeAllocation.query.all()},
    )


def test_only_the_filed_click_receipt_and_its_ledger_rows_are_relabelled(db, water):
    # A filed Click receipt R-9, still labelled business account: the business-account consumption's own USED row
    # (no receipt id) and the Click filing's USED row (R-9).
    mislabelled, (consumption_row, click_row) = _click_order_with_record(
        db,
        water,
        receipt_id="R-9",
        request_payload={"payment_id": 990009, "items": []},
        ledger=[("business_account", None), ("business_account", "R-9")],
    )
    # A genuine business-account consumption on an order since moved to Click: it carries a receipt id from an earlier
    # Click filing, so only its `request_payload.mode` tells it apart. It stays.
    genuine, (genuine_row,) = _click_order_with_record(
        db,
        water,
        receipt_id="R-OLD",
        request_payload={"mode": "manual_business_account_consumption"},
        ledger=[("business_account", "R-OLD")],
    )
    before = _state()

    # Dry run: the list, nothing written.
    assert remediate(apply=False) == {
        "fiscalization_ids": [mislabelled],
        "ledger_row_ids": [click_row],
        "earlier_filing_ledger_row_ids": [],
        "applied": False,
    }
    assert _state() == before

    # Apply: the Click receipt and its filing's ledger row read click; everything else as it was.
    assert remediate(apply=True) == {
        "fiscalization_ids": [mislabelled],
        "ledger_row_ids": [click_row],
        "earlier_filing_ledger_row_ids": [],
        "applied": True,
    }
    providers, ledger = _state()
    assert providers == {mislabelled: "click", genuine: "business_account"}
    assert ledger == {
        consumption_row: {"provider_name": "business_account", "provider_receipt_id": None},
        click_row: {"provider_name": "click", "provider_receipt_id": "R-9"},
        genuine_row: {"provider_name": "business_account", "provider_receipt_id": "R-OLD"},
    }

    # Idempotent: nothing left to relabel.
    assert remediate(apply=True) == {
        "fiscalization_ids": [],
        "ledger_row_ids": [],
        "earlier_filing_ledger_row_ids": [],
        "applied": True,
    }
    assert find_mislabelled() == []


def test_a_record_filed_twice_lists_the_earlier_filings_rows_for_review_and_leaves_them(db, water):
    """Filed twice before the fix: the record holds the second receipt R-b, the first filing's USED row carries R-a.
    That row is listed for the owner's review in the dry run and the apply output, and `--apply` never writes it."""
    record, (first_filing_row, second_filing_row) = _click_order_with_record(
        db,
        water,
        receipt_id="R-b",
        request_payload={"payment_id": 990010, "items": []},
        ledger=[("business_account", "R-a"), ("business_account", "R-b")],
    )
    expected = {
        "fiscalization_ids": [record],
        "ledger_row_ids": [second_filing_row],
        "earlier_filing_ledger_row_ids": [first_filing_row],
    }

    assert remediate(apply=False) == {**expected, "applied": False}
    assert remediate(apply=True) == {**expected, "applied": True}

    providers, ledger = _state()
    assert providers == {record: "click"}
    assert ledger == {
        first_filing_row: {"provider_name": "business_account", "provider_receipt_id": "R-a"},
        second_filing_row: {"provider_name": "click", "provider_receipt_id": "R-b"},
    }
