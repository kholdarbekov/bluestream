"""One hold rule for stock (spec 2026-12-04 §4.2, O2; owner sub-decision Q3: the recommended default).

`create_order` writes a Redis hold for every gated line. For a marking-code product the stock is the live pool of
AVAILABLE codes, and a card order's codes leave that pool as soon as they are drawn (RESERVED: the pre-utilisation the
order route runs, or Click PREPARE). Subtracting the hold as well counted those units twice, so a card order between
its draw and Click COMPLETE kept the last codes from another buyer. The one rule (`InventoryService._held_quantity`):
a Redis hold is subtracted only from a manual product's stock. Both readers, the checkout gate
(`check_product_availability`) and the admin stock row (`get_inventory_status`), ask it, so they publish one number.

Driven through the routes the clients call: the bot's `POST /api/v1/orders/` body and Click's signed webhooks.
Faked: the Celery publishes (the receipt filing COMPLETE queues). The codes are pre-utilised at the Tax Committee (the
proactive pool), so the order route's pre-utilisation takes its fast path and never calls the Tax Committee.
"""

import inspect
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import Mock

import pytest

from business_app.models.order import Order
from business_app.models.payment import Payment
from business_app.models.product import Product, ProductFiscalProfile, ProductMarkingCode
from business_app.services.inventory_service import InventoryService
from shared.enums import MarkingCodeStatus, OrderStatus, PaymentStatus
from shared.redis_keyspace import RedisKeyspace
from tests.integration.fake_gateways import TEST_CLICK_SHOP_SECRET_KEY, make_click_webhook_form
from tests.integration.price_courtesy_builders import person

pytestmark = pytest.mark.integration

ORDERS = "/api/v1/orders/"
WEBHOOK_CLICK = "/api/v1/payments/webhook/click"


@pytest.fixture
def client(matrix_app):
    """A fresh client per test (the session-scoped one carries JWT cookies), on the app with the Click secrets."""
    return matrix_app.test_client()


@pytest.fixture
def enqueued(monkeypatch):
    """Every Celery publish, as `(task name, args, kwargs)`, bound against the task's own signature first."""
    from celery import current_app
    from celery.app.task import Task

    for task in current_app.tasks.values():
        for method in ("delay", "apply_async"):
            monkeypatch.delitem(vars(task), method, raising=False)
    calls = []

    def _record(task, args, kwargs):
        inspect.signature(task.run).bind(*args, **kwargs)
        calls.append((task.name, tuple(args), dict(kwargs)))
        return Mock(id="mock-task-id")

    monkeypatch.setattr(Task, "delay", lambda task, *a, **k: _record(task, a, k))
    monkeypatch.setattr(
        Task, "apply_async", lambda task, args=None, kwargs=None, **_o: _record(task, args or (), kwargs or {})
    )
    return calls


def _water(db, category, name, *, stock, marking_codes=0):
    """SETUP ONLY: a tracked water product. With `marking_codes`, it is sold with marking codes (fiscalized on Click)
    and its pool holds that many AVAILABLE codes, already utilised at the Tax Committee (the proactive pool)."""
    product = Product(
        name=name,
        category_id=category.id,
        size="19L",
        volume=19.0,
        volume_unit="L",
        base_price=Decimal("25000.00"),  # above the 20,000 minimum order
        stock_quantity=stock,
        min_stock_level=0,
        track_inventory=True,
        is_active=True,
    )
    db.session.add(product)
    db.session.flush()
    if marking_codes:
        db.session.add(
            ProductFiscalProfile(
                product_id=product.id,
                spic="SPIC-O2",
                package_code="PACK-O2",
                units="1",
                vat_percent=Decimal("12.00"),
                fiscalization_enabled=True,
                requires_marking_codes=True,
            )
        )
        db.session.add_all(
            ProductMarkingCode(
                product_id=product.id,
                code=f"O2-{product.id}-{index}",
                status=MarkingCodeStatus.AVAILABLE,
                tax_committee_utilised_at=datetime.now(UTC),
            )
            for index in range(marking_codes)
        )
    db.session.commit()
    return product


def _place(client, customer, product, payment_method):
    """The customer bot's order body, one unit."""
    return client.post(
        ORDERS,
        json={
            "items": [{"product_id": product.id, "quantity": 1}],
            "delivery_address_id": customer.address.id,
            "payment_method": payment_method,
            "source": "telegram",
        },
        headers=customer.headers,
    )


def _created(db, response) -> Order:
    assert response.status_code == 201, response.get_json()
    db.session.expire_all()
    return db.session.get(Order, response.get_json()["data"]["order"]["id"])


def _click(client, order, payment, action, merchant_prepare_id=None):
    """Click's signed Prepare (`action` "0") or Complete ("1") for the order's payment; its answer body."""
    form = make_click_webhook_form(
        action=action,
        click_trans_id=f"o2-{payment.id}",
        merchant_trans_id=order.order_number,
        amount=str(int(payment.amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        merchant_prepare_id=merchant_prepare_id,
    )
    response = client.post(WEBHOOK_CLICK, data=form, content_type="application/x-www-form-urlencoded")
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def _readers(db, product_id):
    """What the checkout gate and the admin stock row publish for one unit: (gate available, gate is_available,
    row available, row reserved)."""
    db.session.expire_all()
    service = InventoryService()
    gate = service.check_product_availability(product_id, 1)
    row = service.get_inventory_status(product_id)
    return gate.available_quantity, gate.is_available, row["available_quantity"], row["reserved_quantity"]


def _hold_keys(order_id):
    """The Redis hold keys `create_order` left for the order (the suite's own Redis DB, flushed before each test)."""
    redis_client = InventoryService()._get_redis_client()
    keys = redis_client.keys(RedisKeyspace.inventory_reservation_pattern(order_id))
    return sorted(key.decode("utf-8") if isinstance(key, bytes) else key for key in keys)


def _pool(db, product_id):
    db.session.expire_all()
    return ProductMarkingCode.query.filter_by(product_id=product_id, status=MarkingCodeStatus.AVAILABLE).count()


def test_a_card_order_past_prepare_does_not_hold_its_codes_twice(
    client, matrix_app, db, sample_category, enqueued, monkeypatch
):
    water = _water(db, sample_category, "Marked 19L", stock=50, marking_codes=2)
    aziza = person(matrix_app, db, "+998935550401")
    bobur = person(matrix_app, db, "+998935550402")
    davron = person(matrix_app, db, "+998935550403")
    assert _readers(db, water.id) == (2, True, 2, 0)

    # Customer A orders by Click; the route draws her code from the pool (pre-utilisation, fast path).
    order_a = _created(db, _place(client, aziza, water, "click"))
    payment_a = Payment.query.filter_by(order_id=order_a.id).one()
    assert (order_a.status, _pool(db, water.id)) == (OrderStatus.PENDING, 1)
    assert _readers(db, water.id) == (1, True, 1, 0)
    # The write follows the read rule: a marking-code line takes no Redis hold.
    assert _hold_keys(order_a.id) == []

    # Click PREPARE for A: her code stays drawn (the draw is idempotent), the last code is still on sale.
    prepare = _click(client, order_a, payment_a, "0")
    assert prepare["error"] == 0, prepare
    assert _pool(db, water.id) == 1
    assert InventoryService().check_product_availability(water.id, 1).available_quantity == 1
    assert _readers(db, water.id) == (1, True, 1, 0)

    # Customer B buys the last code while A has not paid yet.
    order_b = _created(db, _place(client, bobur, water, "click"))
    assert (order_b.status, _pool(db, water.id)) == (OrderStatus.PENDING, 0)
    assert _readers(db, water.id) == (0, False, 0, 0)

    # A third buyer finds the pool empty: the gate still refuses.
    refused = _place(client, davron, water, "click")
    assert refused.status_code == 400, refused.get_json()
    assert refused.get_json()["data"]["error_code"] == "ORDER_STOCK_UNAVAILABLE"

    # Click COMPLETE for A: paid and confirmed; her hold is released and nothing is counted back. The completion
    # queues the receipt the way production does (a Celery publish): the TESTING flag's inline filing stands in for
    # that publish, so it is off for the webhook only.
    enqueued.clear()
    monkeypatch.setitem(matrix_app.config, "TESTING", False)
    complete = _click(client, order_a, payment_a, "1", merchant_prepare_id=str(prepare["merchant_prepare_id"]))
    monkeypatch.setitem(matrix_app.config, "TESTING", True)
    assert complete["error"] == 0, complete
    assert [call for call in enqueued if call[0].endswith("process_click_fiscalization_task")] == [
        ("business_app.tasks.payment_tasks.process_click_fiscalization_task", (payment_a.id,), {})
    ]
    db.session.expire_all()
    assert (db.session.get(Order, order_a.id).status, db.session.get(Payment, payment_a.id).status) == (
        OrderStatus.CONFIRMED,
        PaymentStatus.COMPLETED,
    )
    assert _pool(db, water.id) == 0
    assert _readers(db, water.id) == (0, False, 0, 0)


def test_a_manual_product_still_subtracts_its_holds(client, matrix_app, db, sample_category):
    water = _water(db, sample_category, "Manual 19L", stock=2)
    aziza = person(matrix_app, db, "+998935550411")
    assert _readers(db, water.id) == (2, True, 2, 0)

    # An open order holds 1 unit (the Redis hold `create_order` writes).
    order = _created(db, _place(client, aziza, water, "cash"))
    assert order.status == OrderStatus.PENDING
    assert _hold_keys(order.id) == [RedisKeyspace.inventory_reservation(order.id, water.id)]

    assert _readers(db, water.id) == (1, True, 1, 1)
