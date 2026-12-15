"""The two sweeps hold an order the delivery zone refuses instead of failing on it every tick (zone refusal, owner
decisions 2 and 3 of 2026-12-14; plan docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §6, Batch B2).

- `auto_confirm_pending_orders`: a paid or cash Pending order whose address is outside the zone and that has no
  Delivery row (`OrderZoneService.zone_hold`) is not confirmed. It is counted in `zone_held_count`, posted to the
  admins' Slack once (`OrderZoneService.alert_once`), and no ERROR or traceback is logged. An unpaid Click order is
  not the sweep's business (Pay is refused, the deadline sweep cancels it): it is neither counted nor posted. Once an
  admin moves the order's address into the zone (the Orders page's Change address, its real route), the next run
  confirms it.
- `release_due_scheduled_orders`: a Confirmed or Preparing order with no Delivery row due today whose address is
  outside the zone is not released (`zone_held`), posted once, statuses unchanged and no delivery row. A held
  `rescheduled` row at an out-of-zone address is released in the same run (decision 4).
- The unused `process_bulk_order_updates` task is gone from the Celery registry (decision 7).

Driven through the real task functions. Only external I/O is replaced: the Slack post (bound against the real
`send_slack_alert(text)`), the Redis dedupe key (the fake bound against redis-py's own `Redis.set`, as the rule's unit
test binds it) and the broker (`_task_spy`, bound against each task's signature). Legacy out-of-zone pins are written
with a core UPDATE: the ORM zone listener refuses such a write.
"""

import inspect
import logging
import sys
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from unittest import mock
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import update

from business_app.models.delivery import Delivery, DeliveryStatusHistory
from business_app.models.order import Order, OrderStatusHistory
from business_app.models.payment import Payment
from business_app.models.user import UserAddress
from business_app.services import order_zone_service
from business_app.tasks import order_tasks
from business_app.tasks.order_tasks import auto_confirm_pending_orders, release_due_scheduled_orders
from business_app.utils import slack_alerts
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod, PaymentStatus
from tests.integration.test_scheduled_order_release_e2e import _hold, driver_on_shift  # noqa: F401  fixture
from tests.unit.test_delivery_service_business_rules import _task_spy  # plain helper, safe to import
from tests.unit.test_order_zone_rule import _DownRedis, _Redis  # plain fakes, safe to import

pytestmark = pytest.mark.integration

TZ = ZoneInfo("Asia/Tashkent")
IN_ZONE = (41.2995, 69.2401)
SAMARKAND = (39.6542, 66.9597)
TOTAL = Decimal("30000.00")
CHANGE_ADDRESS = "/api/v1/admin/orders/{}/delivery-address"


# --------------------------------------------------------------------------- builders (plain helpers, importable)


def move_pin(db, address, pin):
    """Move a saved address to `pin` (None: no pin) with a core UPDATE, as a legacy row or a polygon change leaves it:
    the ORM zone listener refuses an out-of-zone pin on save."""
    latitude, longitude = pin if pin is not None else (None, None)
    db.session.execute(
        update(UserAddress).where(UserAddress.id == address.id).values(latitude=latitude, longitude=longitude)
    )
    db.session.commit()
    db.session.expire_all()


def address_at(db, user, pin, *, title="Dacha"):
    """A saved address of `user` at `pin`: written in zone, then moved with `move_pin` when `pin` is elsewhere."""
    address = UserAddress(
        user_id=user.id,
        title=title,
        full_address=f"{title} ko'chasi 1",
        street_address=f"{title} ko'chasi 1",
        city="Toshkent",
        latitude=IN_ZONE[0],
        longitude=IN_ZONE[1],
    )
    db.session.add(address)
    db.session.commit()
    if pin != IN_ZONE:
        move_pin(db, address, pin)
    return address


def open_order(
    db,
    user,
    address,
    *,
    status=OrderStatus.PENDING,
    method=PaymentMethod.CASH,
    paid=False,
    delivery_date=None,
    created=None,
    delivery=None,
    payment_link=None,
):
    """An order of `user` at `address` with its payment, as the real flows leave one: `paid` means its payment
    COMPLETED (an online rail). Its payment window opened an hour ago (inside its deadline) unless `created` says
    otherwise. `delivery` is the kwargs of its Delivery row (none when None)."""
    created = created or datetime.now(UTC) - timedelta(hours=1)
    order = Order(
        user_id=user.id,
        status=status,
        subtotal=TOTAL,
        delivery_fee=Decimal("0.00"),
        discount_amount=Decimal("0.00"),
        loyalty_discount=Decimal("0.00"),
        total_amount=TOTAL,
        payment_method=method,
        is_paid=paid,
        delivery_address_id=address.id if address is not None else None,
        delivery_date=delivery_date,
        order_source="telegram",
    )
    db.session.add(order)
    db.session.flush()
    order.created_at = created
    if method != PaymentMethod.CASH:
        order.online_payable_since = created
    db.session.add(
        Payment(
            order_id=order.id,
            user_id=user.id,
            payment_method=method,
            amount=TOTAL,
            amount_collected=TOTAL if paid else Decimal("0.00"),
            outstanding_amount=Decimal("0.00") if paid else TOTAL,
            currency="UZS",
            status=PaymentStatus.COMPLETED if paid else PaymentStatus.PENDING,
            paid_at=created if paid else None,
            payment_id=f"PAY-ZONE-{order.id}",
            payment_link=payment_link,
        )
    )
    if delivery is not None:
        db.session.add(Delivery(order_id=order.id, scheduled_date=created, scheduled_time_slot="anytime", **delivery))
    db.session.commit()
    return order


def fresh(db, model, row_id):
    db.session.expire_all()
    return db.session.get(model, row_id)


# --------------------------------------------------------------------------- external I/O


@pytest.fixture
def posts(monkeypatch):
    """Every Slack post the sweeps send, as its text; bound against the real `send_slack_alert(text)`."""
    sent = []
    signature = inspect.signature(slack_alerts.send_slack_alert)

    def fake_send(*args, **kwargs):
        sent.append(signature.bind(*args, **kwargs).arguments["text"])
        return True

    monkeypatch.setattr(slack_alerts, "send_slack_alert", fake_send)
    return sent


@pytest.fixture
def dedupe(monkeypatch):
    """The Redis dedupe key `alert_once` sets (SET NX EX), on a fake bound against redis-py's `Redis.set`."""
    client = _Redis()
    monkeypatch.setattr(order_zone_service, "redis_client", client)
    return client


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def _capture(monkeypatch, logger):
    handler = _Records()
    monkeypatch.setattr(logger, "disabled", False)
    monkeypatch.setattr(logger, "level", logging.DEBUG)
    logger.addHandler(handler)
    return handler


@pytest.fixture
def task_log(monkeypatch):
    """Every record the sweeps' own Celery task logger emits (attached directly: a task logger does not reach the
    root handler caplog reads)."""
    handler = _capture(monkeypatch, order_tasks.logger)
    yield handler.records
    order_tasks.logger.removeHandler(handler)


@pytest.fixture
def zone_log(monkeypatch):
    handler = _capture(monkeypatch, order_zone_service.logger)
    yield handler.records
    order_zone_service.logger.removeHandler(handler)


def _errors(records):
    return [(r.levelname, r.getMessage()) for r in records if r.levelno >= logging.ERROR]


# --------------------------------------------------------------------------- auto-confirm (decision 2)


@pytest.fixture
def aged(app, db, sample_user):
    """Four Pending orders past ORDER_AUTO_CONFIRM_AFTER_MINUTES: cash, paid Click and unpaid Click at a legacy
    Samarkand address, and a cash order in zone. Future-dated, so a confirm creates no delivery row yet."""
    outside = address_at(db, sample_user, SAMARKAND, title="Dacha")
    inside = address_at(db, sample_user, IN_ZONE, title="Uy")
    placed = datetime.now(UTC) - timedelta(hours=3)
    later = date.today() + timedelta(days=3)
    return {
        "cash_out": open_order(db, sample_user, outside, created=placed, delivery_date=later),
        "paid_click_out": open_order(
            db, sample_user, outside, method=PaymentMethod.CLICK, paid=True, created=placed, delivery_date=later
        ),
        "unpaid_click_out": open_order(
            db, sample_user, outside, method=PaymentMethod.CLICK, created=placed, delivery_date=later
        ),
        "cash_in": open_order(db, sample_user, inside, created=placed, delivery_date=later),
        "inside": inside,
    }


def _history(order_id):
    return OrderStatusHistory.query.filter_by(order_id=order_id).count()


def test_auto_confirm_holds_the_paid_and_cash_orders_outside_the_zone_and_posts_each_once(
    app, db, aged, posts, dedupe, task_log
):
    first = auto_confirm_pending_orders()
    second = auto_confirm_pending_orders()
    later = aged["cash_out"].delivery_date.isoformat()

    assert first == {"confirmed_count": 1, "failed_count": 0, "zone_held_count": 2}
    assert second == {"confirmed_count": 0, "failed_count": 0, "zone_held_count": 2}
    assert _errors(task_log) == []
    # Exactly one post per counted order over both runs, naming the order and whether it is paid.
    assert sorted(text.split("\n")[:2] for text in posts) == sorted(
        [
            [
                f"⚠️ *Order outside the delivery zone* — {aged['cash_out'].order_number}",
                f"Status: Pending, payment: cash unpaid, delivery date: {later}",
            ],
            [
                f"⚠️ *Order outside the delivery zone* — {aged['paid_click_out'].order_number}",
                f"Status: Pending, payment: click paid, delivery date: {later}",
            ],
        ]
    )
    for key in ("cash_out", "paid_click_out", "unpaid_click_out"):
        held = fresh(db, Order, aged[key].id)
        assert held.status is OrderStatus.PENDING, key
        assert _history(held.id) == 0, key
        assert Delivery.query.filter_by(order_id=held.id).count() == 0, key
    # The unpaid Click order is not the sweep's business: not counted above, never posted.
    assert aged["unpaid_click_out"].order_number not in "\n".join(posts)
    assert fresh(db, Order, aged["cash_in"].id).status is OrderStatus.CONFIRMED


def test_auto_confirm_confirms_a_held_order_once_an_admin_moves_its_address_into_the_zone(
    app, db, client, aged, posts, dedupe, admin_claim_headers
):
    assert auto_confirm_pending_orders()["zone_held_count"] == 2
    held = aged["cash_out"]

    # The Orders page's Change address, as its modal sends it.
    resp = client.patch(
        CHANGE_ADDRESS.format(held.id), headers=admin_claim_headers, json={"address_id": aged["inside"].id}
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)

    assert auto_confirm_pending_orders() == {"confirmed_count": 1, "failed_count": 0, "zone_held_count": 1}
    assert fresh(db, Order, held.id).status is OrderStatus.CONFIRMED


@pytest.mark.parametrize("redis", [_DownRedis(), None], ids=["set_raises", "no_client"])
def test_without_redis_the_sweep_posts_nothing_and_warns_once(
    app, db, sample_user, posts, monkeypatch, task_log, zone_log, redis
):
    monkeypatch.setattr(order_zone_service, "redis_client", redis)
    held = open_order(
        db, sample_user, address_at(db, sample_user, SAMARKAND), created=datetime.now(UTC) - timedelta(hours=3)
    )

    assert auto_confirm_pending_orders() == {"confirmed_count": 0, "failed_count": 0, "zone_held_count": 1}

    assert posts == []
    assert [(r.levelno, r.getMessage().split(";")[0]) for r in zone_log if r.levelno >= logging.WARNING] == [
        (logging.WARNING, f"order {held.id} is held outside the delivery zone (pending)"),
    ]
    assert _errors(task_log) == []
    assert fresh(db, Order, held.id).status is OrderStatus.PENDING


# --------------------------------------------------------------------------- the release sweep (decision 3)


def test_the_release_sweep_holds_a_no_delivery_order_outside_the_zone_and_still_releases_a_held_row(
    app, db, sample_user, driver_on_shift, posts, dedupe, task_log, monkeypatch  # noqa: F811
):
    from business_app.tasks import delivery_tasks

    today = datetime.now(TZ).date()
    outside = address_at(db, sample_user, SAMARKAND)
    confirmed = open_order(db, sample_user, outside, status=OrderStatus.CONFIRMED, delivery_date=today)
    preparing = open_order(db, sample_user, outside, status=OrderStatus.PREPARING, delivery_date=today)
    with_row = open_order(db, sample_user, outside, status=OrderStatus.CONFIRMED, delivery_date=today)
    held_row_id = _hold(app, with_row.id)
    auto_assign = _task_spy(monkeypatch, delivery_tasks.auto_assign_delivery_task, "apply_async")
    evaluator = _task_spy(monkeypatch, delivery_tasks.evaluate_pool_insertion_suggestions_task, "delay")
    # `driver_on_shift` opens at 08:00 Tashkent.
    after_open = datetime.combine(today, time(8, 30), tzinfo=TZ).astimezone(timezone.utc)

    with patch("business_app.services.order_schedule_service.get_utc_now", return_value=after_open):
        first = release_due_scheduled_orders()
        second = release_due_scheduled_orders()

    assert first == {"released": 1, "failed": 0, "awaiting": 0, "zone_held": 2}
    assert second == {"released": 0, "failed": 0, "awaiting": 0, "zone_held": 2}
    assert _errors(task_log) == []
    assert "scheduled_order_release released=1 failed=0 awaiting=0 zone_held=2" in [r.getMessage() for r in task_log]
    assert sorted(text.split("\n")[:2] for text in posts) == sorted(
        [
            [
                f"⚠️ *Order outside the delivery zone* — {confirmed.order_number}",
                f"Status: Confirmed, payment: cash unpaid, delivery date: {today.isoformat()}",
            ],
            [
                f"⚠️ *Order outside the delivery zone* — {preparing.order_number}",
                f"Status: Preparing, payment: cash unpaid, delivery date: {today.isoformat()}",
            ],
        ]
    )
    assert fresh(db, Order, confirmed.id).status is OrderStatus.CONFIRMED
    assert fresh(db, Order, preparing.id).status is OrderStatus.PREPARING
    assert Delivery.query.filter(Delivery.order_id.in_([confirmed.id, preparing.id])).count() == 0
    # Decision 4: the existing held row at the same out-of-zone address is released and offered, once.
    released = fresh(db, Delivery, held_row_id)
    assert released.status == DeliveryStatus.SCHEDULED
    assert DeliveryStatusHistory.query.filter_by(delivery_id=held_row_id).count() == 2
    assert auto_assign == [((held_row_id,), {}, {"countdown": 300})]
    assert evaluator == [((held_row_id,), {})]


# --------------------------------------------------------------------------- decision 7


@pytest.fixture(scope="module")
def celery_app_module(app):
    """Import `business_app.tasks.celery_app` once, handing `make_celery()` the pytest app (the workaround of
    test_delivery_reminders_retired.py)."""
    module_name = "business_app.tasks.celery_app"
    if module_name not in sys.modules:
        with mock.patch("business_app.create_app", return_value=app):
            import business_app.tasks.celery_app  # noqa: F401
    return sys.modules[module_name]


def test_the_unused_bulk_order_update_task_is_gone(celery_app_module):
    registry = celery_app_module.celery.tasks

    assert not hasattr(order_tasks, "process_bulk_order_updates")
    assert "business_app.tasks.order_tasks.process_bulk_order_updates" not in registry
    # The module's live tasks are still registered: the deletion took only the dead one.
    assert "business_app.tasks.order_tasks.auto_confirm_pending_orders" in registry
    assert "business_app.tasks.order_tasks.release_due_scheduled_orders" in registry
