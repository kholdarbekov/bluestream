"""A Celery task whose external call never succeeds reaches its "retries exhausted" branch (spec 2026-12-04 §4.1 O1).

`self.retry(exc=exc)` re-raises `exc` itself once retries are spent (Celery 5.5), so an
`except MaxRetriesExceededError` around it never runs. Each task asks `retries_exhausted(task)` before it retries.

Driven with `task.apply()`: Celery's eager path runs every retry inline (`Retry.sig.apply(retries=n + 1)`), so the
final attempt is the real fourth run of the real task. Only the external API is faked: the Click fiscal API and the
Tax Committee pre-utilisation.
"""

from decimal import Decimal

import pytest

from business_app.models.audit import AuditLog, AuditSeverity
from business_app.models.marking_code_task_run import MarkingCodeRunStatus, MarkingCodeTaskRun
from business_app.models.payment import Payment, PaymentFiscalization
from business_app.models.product import ProductFiscalProfile
from business_app.services.click_payment_provider_service import ClickPaymentProviderService
from business_app.services.marking_code_pool_service import MarkingCodePoolService
from business_app.tasks.marking_code_tasks import replenish_marking_codes_for_product
from business_app.tasks.payment_tasks import process_click_fiscalization_task, process_payment_fiscalization
from shared.enums import FiscalizationStatus, OrderStatus, PaymentMethod, PaymentStatus
from tests.integration.trip_unit_builders import order_with_lines, ten_litre, trip_category, trip_customer

pytestmark = pytest.mark.integration

ADMIN_ORDERS = "/api/v1/admin/orders"
MARKING_CODE_STATS = "/api/v1/admin/marking-code-task/stats?days=7"  # adminService.getMarkingCodeTaskStats


@pytest.fixture
def failing_click_fiscal_api(monkeypatch):
    """The Click fiscal API (external I/O), down: every filing raises. Returns the list of filings it received, as
    `(payment id, Click payment id in the payload)`; the Click payment id resolves to 990001."""
    filings = []

    def fiscalize_payment(self, payment, payload):
        filings.append((payment.id, payload["payment_id"]))
        raise RuntimeError("fiscal API down")

    def resolve_click_payment_id(self, payment):
        return 990001

    monkeypatch.setattr(ClickPaymentProviderService, "fiscalize_payment", fiscalize_payment)
    monkeypatch.setattr(ClickPaymentProviderService, "resolve_click_payment_id", resolve_click_payment_id)
    return filings


def _fiscalized_water(db, *, marking_codes):
    product = ten_litre(db, trip_category(db), counted=False)
    db.session.add(
        ProductFiscalProfile(
            product_id=product.id,
            spic="SPIC-O1",
            package_code="PACK-O1",
            units="1",
            vat_percent=Decimal("12.00"),
            fiscalization_enabled=True,
            requires_marking_codes=marking_codes,
        )
    )
    db.session.commit()
    return product


def _paid_click_order_with_a_pending_receipt(db):
    """A Click order of 2 waters, paid by the Click completion, its receipt record PENDING (queued, not filed)."""
    order = order_with_lines(
        db,
        trip_customer(db),
        [(_fiscalized_water(db, marking_codes=False), 2)],
        status=OrderStatus.CONFIRMED,
        payment_method=PaymentMethod.CLICK,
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
        payment_id=f"o1-{order.id}",
        provider_transaction_id=f"click-tx-o1-{order.id}",
    )
    db.session.add(payment)
    db.session.flush()
    payment.paid_at = payment.created_at
    order.is_paid = True
    order.paid_at = payment.created_at
    db.session.add(
        PaymentFiscalization(payment_id=payment.id, provider_name="click", status=FiscalizationStatus.PENDING)
    )
    db.session.commit()
    return order, payment


@pytest.mark.parametrize(
    "task",
    [process_click_fiscalization_task, process_payment_fiscalization],
    ids=["process_click_fiscalization_task", "process_payment_fiscalization"],
)
def test_click_fiscalization_that_never_succeeds_is_flagged_after_its_last_retry(
    client, db, admin_claim_headers, failing_click_fiscal_api, task
):
    order, payment = _paid_click_order_with_a_pending_receipt(db)
    payment_id = payment.id

    result = task.apply(args=(payment_id,)).get()

    assert result == {"success": False, "payment_id": payment_id, "retries_exhausted": True}
    # The first run and its three retries each reached the fiscal API.
    assert failing_click_fiscal_api == [(payment_id, 990001)] * 4

    db.session.expire_all()
    fiscalization = PaymentFiscalization.query.filter_by(payment_id=payment_id).one()
    assert fiscalization.retries_exhausted_at is not None
    exhausted = AuditLog.query.filter_by(action="payment_fiscalization_retries_exhausted").all()
    assert [(row.severity, row.resource_type, row.resource_id, row.error_message) for row in exhausted] == [
        (AuditSeverity.CRITICAL, "payment_fiscalization", str(fiscalization.id), "fiscal API down")
    ]
    assert exhausted[0].additional_data == {
        "payment_id": payment_id,
        "order_number": order.order_number,
        "attempts": fiscalization.attempts,
    }

    # The admin Orders page's "Fiscalization failed only" toggle (Orders.js) and its "Fiscalization Failed" tag.
    response = client.get(f"{ADMIN_ORDERS}?fiscalization_failed=true", headers=admin_claim_headers)
    assert response.status_code == 200, response.get_json()
    rows = response.get_json()["data"]["items"]
    assert [(row["id"], row["fiscalization_retries_exhausted"]) for row in rows] == [(order.id, True)]

    # The order's fiscal receipt on the admin order page shows no "next retry": none will come.
    shown = client.get(f"{ADMIN_ORDERS}/{order.id}", headers=admin_claim_headers)
    assert shown.status_code == 200, shown.get_json()
    receipt = shown.get_json()["data"]["order"]["fiscalization"]
    assert (receipt["status"], receipt["next_retry_at"]) == (FiscalizationStatus.FAILED.value, None)


def test_a_click_fiscalization_whose_retry_succeeds_is_not_flagged(db, monkeypatch, failing_click_fiscal_api):
    """Earlier attempts still retry: a fiscal API that fails once and then files the receipt leaves no flag."""
    order, payment = _paid_click_order_with_a_pending_receipt(db)
    payment_id = payment.id
    calls = []

    def fiscalize_payment(self, payment, payload):
        calls.append(payment.id)
        if len(calls) == 1:
            raise RuntimeError("fiscal API down")
        return {"status": "submitted", "receipt_id": "R-1", "receipt_url": "https://q"}

    monkeypatch.setattr(ClickPaymentProviderService, "fiscalize_payment", fiscalize_payment)

    result = process_click_fiscalization_task.apply(args=(payment_id,)).get()

    assert result == {"success": True, "payment_id": payment_id, "status": FiscalizationStatus.COMPLETED.value}
    assert calls == [payment_id, payment_id]
    db.session.expire_all()
    fiscalization = PaymentFiscalization.query.filter_by(payment_id=payment_id).one()
    assert (fiscalization.status, fiscalization.retries_exhausted_at) == (FiscalizationStatus.COMPLETED, None)
    assert AuditLog.query.filter_by(action="payment_fiscalization_retries_exhausted").count() == 0


def test_a_marking_code_replenish_that_never_succeeds_ends_failed(client, db, admin_claim_headers, monkeypatch):
    """Each attempt writes its own run row. Every one ends FAILED, the retried ones too, so the admin page's "running"
    count holds no attempt that is over."""
    product = _fiscalized_water(db, marking_codes=True)
    product_id = product.id
    calls = []

    def pre_utilise_for_product(self, product, *, run_kind):
        calls.append((product.id, run_kind))
        raise RuntimeError("tax api down")

    monkeypatch.setattr(MarkingCodePoolService, "pre_utilise_for_product", pre_utilise_for_product)

    result = replenish_marking_codes_for_product.apply(args=(product_id,)).get()

    assert result == {"success": False, "error": "tax api down", "product_id": product_id, "run_kind": "on_empty"}
    assert calls == [(product_id, "on_empty")] * 4
    db.session.expire_all()
    runs = (
        MarkingCodeTaskRun.query.filter_by(product_id=product_id, task_name="replenish_marking_codes_for_product")
        .order_by(MarkingCodeTaskRun.id)
        .all()
    )
    assert [(run.status, run.error_message, run.finished_at is not None) for run in runs] == [
        (MarkingCodeRunStatus.FAILED, "tax api down", True)
    ] * 4

    # The admin marking-code task page's stats tiles.
    response = client.get(MARKING_CODE_STATS, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_json()
    stats = response.get_json()["data"]
    assert (stats["total_runs"], stats["failed"], stats["running"]) == (4, 4, 0)


def test_a_marking_code_replenish_that_fails_on_the_database_still_retries_and_ends_failed(
    client, db, admin_claim_headers, monkeypatch
):
    """A database error leaves the session needing a rollback. Each attempt still ends its run row FAILED and still
    retries; the last one returns the failure."""
    from sqlalchemy.exc import IntegrityError

    product = _fiscalized_water(db, marking_codes=True)
    product_id = product.id
    errors = []

    def pre_utilise_for_product(self, product, *, run_kind):
        # A failed flush (started_at is NOT NULL): the session must be rolled back before it is used again.
        db.session.add(MarkingCodeTaskRun(task_name="broken", run_kind=run_kind))
        try:
            db.session.flush()
        except IntegrityError as exc:
            errors.append(str(exc))
            raise

    monkeypatch.setattr(MarkingCodePoolService, "pre_utilise_for_product", pre_utilise_for_product)

    result = replenish_marking_codes_for_product.apply(args=(product_id,)).get()

    assert len(errors) == 4
    assert result == {"success": False, "error": errors[-1], "product_id": product_id, "run_kind": "on_empty"}
    db.session.expire_all()
    runs = MarkingCodeTaskRun.query.order_by(MarkingCodeTaskRun.id).all()
    assert [(run.product_id, run.status, run.error_message, run.finished_at is not None) for run in runs] == [
        (product_id, MarkingCodeRunStatus.FAILED, error, True) for error in errors
    ]
    response = client.get(MARKING_CODE_STATS, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_json()
    stats = response.get_json()["data"]
    assert (stats["total_runs"], stats["failed"], stats["running"]) == (4, 4, 0)
