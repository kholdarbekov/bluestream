"""The delivery-zone order rules (owner decisions 2026-12-14; plan docs/superpowers/plans/
2026-12-14-zone-refusal-build-plan.md §1, Batch A).

- `geo_validation.address_in_delivery_zone`: THE address-level rule (a placed pin inside TASHKENT_POLYGON), and its
  refusal `order_address_outside_zone_error`, a PLAIN coded `ValidationError` (a subclass would answer 500 on every
  `@handle_api_exception` route, because `ExceptionMapper` maps by exact type).
- `OrderZoneService`: `zone_hold` (confirm / release), `card_payment_refused` (the CARD rule), `assert_confirmable`,
  `zone_hold_order_ids` (the Orders filter) and `alert_once` (the Slack push, once per order per week).

Out-of-zone addresses are written with a core UPDATE: the ORM zone listener refuses such a pin, which is why only
legacy rows (or a zone made smaller since) can hold one.
"""

import inspect
import logging
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
import redis

from business_app.models.delivery import Delivery
from business_app.models.order import Order
from business_app.models.payment import Payment
from business_app.models.user import UserAddress
from business_app.services import order_zone_service
from business_app.services.order_zone_service import (
    ZONE_HOLD_ALERT_TTL_SECONDS,
    ZONE_HOLD_STATUSES,
    OrderZoneService,
)
from business_app.utils import slack_alerts
from business_app.utils.error_handlers import ExceptionMapper
from business_app.utils.exceptions import ValidationError
from business_app.utils.geo_validation import (
    ORDER_ADDRESS_OUTSIDE_ZONE_CODE,
    address_in_delivery_zone,
    ensure_address_in_delivery_zone,
    order_address_outside_zone_error,
    order_address_outside_zone_message,
)
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod, PaymentStatus
from shared.redis_keyspace import RedisKeyspace

pytestmark = pytest.mark.unit

IN_ZONE = (41.2995, 69.2401)
SAMARKAND = (39.6542, 66.9597)
LOGGER = "business_app.services.order_zone_service"

# Every key the plan's §2.1 seeds in scripts/seed_backend_translations.py.
ZONE_KEYS = (
    "api.orders.error.address_outside_delivery_zone",
    "api.orders.error.reschedule_outside_delivery_zone",
    "api.orders.actions.pay.refusal.outside_delivery_zone",
    "api.subscriptions.skip_reason.outside_delivery_zone",
    "telegram.orders.address_outside_delivery_zone",
    "telegram.orders.address_outside_zone_tag",
    "cabinet.subs.address.outside_zone",
    "landing.custom_subscription.address.outside_zone",
    "ui.orders.zone_hold_tag",
    "ui.orders.zone_hold_only",
    "ui.orders.zone_hold_alert",
    "ui.orders.reschedule_error.ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE",
    "ui.orders.edit_reason.order_address_outside_delivery_zone",
)


# --------------------------------------------------------------------------- builders


def _address(db, user, *, pin=IN_ZONE, title="Home"):
    """A saved address, written in zone through the ORM, then moved to `pin` with a core UPDATE (a legacy row)."""
    address = UserAddress(
        user_id=user.id,
        title=title,
        full_address="1 Test St, Tashkent",
        city="Tashkent",
        latitude=IN_ZONE[0],
        longitude=IN_ZONE[1],
    )
    db.session.add(address)
    db.session.commit()
    if pin != IN_ZONE:
        latitude, longitude = pin if pin is not None else (None, None)
        db.session.execute(
            UserAddress.__table__.update()
            .where(UserAddress.id == address.id)
            .values(latitude=latitude, longitude=longitude)
        )
        db.session.commit()
        db.session.expire_all()
    return address


_numbers = iter(range(1, 10_000))


def _order(
    db,
    user,
    address,
    status=OrderStatus.PENDING,
    *,
    delivery_status=None,
    method=PaymentMethod.CASH,
    payment_status=PaymentStatus.PENDING,
    delivery_date=date(2026, 12, 20),
):
    order = Order(
        user_id=user.id,
        order_number=f"ZONE-{next(_numbers):04d}",
        status=status,
        subtotal=Decimal("45000.00"),
        total_amount=Decimal("45000.00"),
        payment_method=method,
        delivery_date=delivery_date,
        delivery_address_id=address.id if address is not None else None,
    )
    db.session.add(order)
    db.session.flush()
    db.session.add(
        Payment(
            order_id=order.id,
            user_id=user.id,
            payment_method=method,
            amount=order.total_amount,
            currency="UZS",
            status=payment_status,
        )
    )
    if delivery_status is not None:
        db.session.add(
            Delivery(
                order_id=order.id,
                status=delivery_status,
                scheduled_date=datetime.now(UTC),
                scheduled_time_slot="anytime",
            )
        )
    db.session.commit()
    db.session.expire_all()
    return db.session.get(Order, order.id)


class _Redis:
    """The two calls `alert_once` makes, bound against redis-py's own `Redis.set` signature so a call the real
    client would refuse fails here too. Records every SET as (key, value, kwargs)."""

    _signature = inspect.signature(redis.Redis.set)

    def __init__(self):
        self.store = {}
        self.calls = []

    def set(self, *args, **kwargs):
        bound = self._signature.bind(self, *args, **kwargs)
        name, value = bound.arguments["name"], bound.arguments["value"]
        self.calls.append((name, value, {k: v for k, v in kwargs.items()}))
        if bound.arguments.get("nx") and name in self.store:
            return None
        self.store[name] = value
        return True

    _delete_signature = inspect.signature(redis.Redis.delete)

    def delete(self, *args, **kwargs):
        names = self._delete_signature.bind(self, *args, **kwargs).arguments["names"]
        self.calls.append(("DEL", *names))
        return sum(1 for name in names if self.store.pop(name, None) is not None)


class _DownRedis:
    def set(self, *args, **kwargs):
        raise redis.exceptions.ConnectionError("redis down")


@pytest.fixture
def posts(monkeypatch):
    """Every Slack post `alert_once` sends, as its text. The real `send_slack_alert(text)` signature."""
    sent = []

    def fake_send(text: str) -> bool:
        sent.append(text)
        return True

    assert list(inspect.signature(slack_alerts.send_slack_alert).parameters) == ["text"]
    monkeypatch.setattr(slack_alerts, "send_slack_alert", fake_send)
    return sent


@pytest.fixture
def fake_redis(monkeypatch):
    client = _Redis()
    monkeypatch.setattr(order_zone_service, "redis_client", client)
    return client


@pytest.fixture
def admin_site(app, monkeypatch):
    monkeypatch.setitem(app.config, "ADMIN_UI_BASE_URL", "https://admin.example/")
    monkeypatch.setenv("FLASK_ENV", "testing")
    return "https://admin.example"


# --------------------------------------------------------------------------- the address-level rule


@pytest.mark.parametrize(
    "point, expected",
    [
        (IN_ZONE, True),
        (SAMARKAND, False),
        ((None, None), False),
        ((IN_ZONE[0], None), False),
        ((None, IN_ZONE[1]), False),
        (("abc", "abc"), False),
        (("41.2995", "69.2401"), True),  # a numeric string is a pin, as `is_in_delivery_zone` reads it
    ],
    ids=["inside", "samarkand", "no_pin", "half_pin_lat", "half_pin_lng", "not_numeric", "numeric_strings"],
)
def test_the_address_rule_accepts_only_a_placed_pin_inside_the_polygon(point, expected):
    row = SimpleNamespace(latitude=point[0], longitude=point[1])

    assert address_in_delivery_zone(row) is expected
    assert UserAddress(latitude=point[0], longitude=point[1]).in_delivery_zone is expected


def test_no_address_is_outside(app, db):
    assert address_in_delivery_zone(None) is False
    with pytest.raises(ValidationError):
        ensure_address_in_delivery_zone(None)


def test_the_refusal_is_a_plain_coded_validation_error(app, db):
    with app.app_context():
        error = order_address_outside_zone_error()
        custom = order_address_outside_zone_error("Change the address first.")

        assert type(error) is ValidationError
        assert error.error_code == ORDER_ADDRESS_OUTSIDE_ZONE_CODE == "ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE"
        assert error.message == order_address_outside_zone_message()
        assert (type(custom), custom.message, custom.error_code) == (
            ValidationError,
            "Change the address first.",
            ORDER_ADDRESS_OUTSIDE_ZONE_CODE,
        )


def test_every_api_exception_route_answers_the_refusal_400_not_500(app, db):
    """§1.2's trap: `ExceptionMapper` maps a business exception by EXACT type; a subclass would be 500."""
    with app.app_context():
        error = order_address_outside_zone_error()

        assert ExceptionMapper.get_error_info(error) == (400, "VALIDATION_ERROR", order_address_outside_zone_message())


def test_ensure_refuses_outside_with_the_code_and_passes_inside(app, db):
    with app.app_context():
        with pytest.raises(ValidationError) as refused:
            ensure_address_in_delivery_zone(SimpleNamespace(latitude=SAMARKAND[0], longitude=SAMARKAND[1]))
        assert refused.value.error_code == ORDER_ADDRESS_OUTSIDE_ZONE_CODE

        assert ensure_address_in_delivery_zone(SimpleNamespace(latitude=IN_ZONE[0], longitude=IN_ZONE[1])) is None


def test_the_unseeded_sentence_is_the_seeded_english(app, db):
    """The English fallback in geo_validation is exactly what the seed ships, so an unseeded DB says the same."""
    with app.app_context():
        assert order_address_outside_zone_message() == (
            BACKEND_TRANSLATIONS["api.orders.error.address_outside_delivery_zone"]["en"]
        )


@pytest.mark.parametrize("key", ZONE_KEYS)
def test_every_zone_key_is_seeded_in_three_languages(key):
    row = BACKEND_TRANSLATIONS.get(key)

    assert row is not None, f"{key} is not seeded"
    for language in ("en", "uz", "ru"):
        assert isinstance(row[language], str) and row[language].strip(), (key, language)


@pytest.mark.parametrize("key", ZONE_KEYS)
def test_no_zone_copy_tells_the_customer_to_call(key):
    for text in BACKEND_TRANSLATIONS[key].values():
        lowered = text.lower()
        assert not any(word in lowered for word in ("call us", "qo'ng'iroq", "qo‘ng‘iroq", "позвон")), (key, text)


# --------------------------------------------------------------------------- the order-level rules


def test_the_hold_statuses_are_pending_and_the_release_sweeps_own():
    from business_app.services.order_schedule_service import RELEASABLE_ORDER_STATUSES

    assert ZONE_HOLD_STATUSES == {OrderStatus.PENDING, *RELEASABLE_ORDER_STATUSES}
    assert ZONE_HOLD_STATUSES == {OrderStatus.PENDING, OrderStatus.CONFIRMED, OrderStatus.PREPARING}


STATUSES = [
    OrderStatus.PENDING,
    OrderStatus.CONFIRMED,
    OrderStatus.PREPARING,
    OrderStatus.OUT_FOR_DELIVERY,
    OrderStatus.DELIVERED,
]
DELIVERIES = [None, DeliveryStatus.RESCHEDULED, DeliveryStatus.SCHEDULED]


@pytest.mark.parametrize("delivery_status", DELIVERIES, ids=["no_delivery", "held_row", "scheduled_row"])
@pytest.mark.parametrize("status", STATUSES, ids=[s.value for s in STATUSES])
def test_zone_hold_is_an_open_order_with_no_delivery_at_an_out_of_zone_address(
    app, db, sample_user, status, delivery_status
):
    outside = _order(db, sample_user, _address(db, sample_user, pin=SAMARKAND), status, delivery_status=delivery_status)
    inside = _order(db, sample_user, _address(db, sample_user), status, delivery_status=delivery_status)

    expected = status in (OrderStatus.PENDING, OrderStatus.CONFIRMED, OrderStatus.PREPARING) and delivery_status is None
    assert OrderZoneService.zone_hold(outside) is expected
    assert OrderZoneService.zone_hold(inside) is False


def test_an_order_with_no_address_or_no_pin_is_held(app, db, sample_user):
    addressless = _order(db, sample_user, None)
    unpinned = _order(db, sample_user, _address(db, sample_user, pin=None))

    assert OrderZoneService.zone_hold(addressless) is True
    assert OrderZoneService.zone_hold(unpinned) is True


@pytest.mark.parametrize("delivery_status", DELIVERIES, ids=["no_delivery", "held_row", "scheduled_row"])
def test_the_card_rule_refuses_an_out_of_zone_address_with_or_without_a_delivery(app, db, sample_user, delivery_status):
    outside = _order(
        db,
        sample_user,
        _address(db, sample_user, pin=SAMARKAND),
        OrderStatus.CONFIRMED,
        delivery_status=delivery_status,
        method=PaymentMethod.CLICK,
    )
    unpinned = _order(
        db,
        sample_user,
        _address(db, sample_user, pin=None),
        OrderStatus.CONFIRMED,
        delivery_status=delivery_status,
        method=PaymentMethod.CLICK,
    )
    inside = _order(
        db,
        sample_user,
        _address(db, sample_user),
        OrderStatus.CONFIRMED,
        delivery_status=delivery_status,
        method=PaymentMethod.CLICK,
    )

    assert OrderZoneService.card_payment_refused(outside) is True
    assert OrderZoneService.card_payment_refused(unpinned) is True
    assert OrderZoneService.card_payment_refused(inside) is False


def test_the_card_rule_holds_for_a_delivered_unpaid_order(app, db, sample_user):
    """Policy case B (§12-2 default): delivered, unpaid on Click, at an out-of-zone address: no card payment."""
    delivered = _order(
        db,
        sample_user,
        _address(db, sample_user, pin=SAMARKAND),
        OrderStatus.DELIVERED,
        delivery_status=DeliveryStatus.DELIVERED,
        method=PaymentMethod.CLICK,
    )

    assert OrderZoneService.card_payment_refused(delivered) is True
    assert OrderZoneService.zone_hold(delivered) is False


def test_assert_confirmable_refuses_a_held_order_with_the_code_and_passes_the_rest(app, db, sample_user):
    held = _order(db, sample_user, _address(db, sample_user, pin=SAMARKAND))
    with_row = _order(
        db, sample_user, _address(db, sample_user, pin=SAMARKAND), delivery_status=DeliveryStatus.RESCHEDULED
    )
    inside = _order(db, sample_user, _address(db, sample_user))

    with pytest.raises(ValidationError) as refused:
        OrderZoneService.assert_confirmable(held)
    assert type(refused.value) is ValidationError
    assert refused.value.error_code == ORDER_ADDRESS_OUTSIDE_ZONE_CODE
    assert refused.value.message == order_address_outside_zone_message()
    assert OrderZoneService.assert_confirmable(with_row) is None  # decision 4: an existing row is honoured
    assert OrderZoneService.assert_confirmable(inside) is None


def test_the_filter_lists_exactly_the_held_orders(app, db, sample_user):
    samarkand = _address(db, sample_user, pin=SAMARKAND)
    held = [
        _order(db, sample_user, samarkand, OrderStatus.PENDING),
        _order(db, sample_user, samarkand, OrderStatus.CONFIRMED),
        _order(db, sample_user, samarkand, OrderStatus.PREPARING),
        _order(db, sample_user, None, OrderStatus.PENDING),
        _order(db, sample_user, _address(db, sample_user, pin=None), OrderStatus.CONFIRMED),
    ]
    not_held = [
        _order(db, sample_user, samarkand, OrderStatus.PENDING, delivery_status=DeliveryStatus.RESCHEDULED),
        _order(db, sample_user, samarkand, OrderStatus.CONFIRMED, delivery_status=DeliveryStatus.SCHEDULED),
        _order(db, sample_user, samarkand, OrderStatus.DELIVERED),
        _order(db, sample_user, samarkand, OrderStatus.CANCELLED),
        _order(db, sample_user, samarkand, OrderStatus.OUT_FOR_DELIVERY),
        _order(db, sample_user, _address(db, sample_user), OrderStatus.PENDING),
    ]

    ids = OrderZoneService.zone_hold_order_ids()

    assert ids == sorted(order.id for order in held)
    # The SQL-plus-Python listing and the per-order rule give one answer.
    assert ids == sorted(order.id for order in held + not_held if OrderZoneService.zone_hold(order))


# --------------------------------------------------------------------------- the Slack push


def test_the_alert_posts_once_per_order_with_the_exact_message(app, db, sample_user, posts, fake_redis, admin_site):
    order = _order(db, sample_user, _address(db, sample_user, pin=SAMARKAND, title="Dacha"))

    first = OrderZoneService.alert_once(order, stage="pending")
    again = OrderZoneService.alert_once(order, stage="pending")

    assert (first, again) == (True, False)
    assert len(posts) == 1
    lines = posts[0].split("\n")
    assert lines[:4] == [
        f"⚠️ *Order outside the delivery zone* — {order.order_number}",
        "Status: Pending, payment: cash unpaid, delivery date: 2026-12-20",
        "Address: Dacha — pin outside the zone",
        "It will not be confirmed or sent to drivers. Change the order's address (Orders page, Change address) or "
        "cancel it.",
    ]
    assert lines[4].startswith("Time: ")
    assert lines[4].endswith(
        ' | Env: testing | Orders page, filter "Outside delivery zone": https://admin.example/orders'
    )
    assert len(lines) == 5
    key = RedisKeyspace.order_zone_hold_alert(order.id)
    assert key == f"bs:order:zone_hold_alert:{order.id}"
    assert fake_redis.calls == [
        (key, "1", {"nx": True, "ex": ZONE_HOLD_ALERT_TTL_SECONDS}),
        (key, "1", {"nx": True, "ex": ZONE_HOLD_ALERT_TTL_SECONDS}),
    ]
    assert ZONE_HOLD_ALERT_TTL_SECONDS == 7 * 24 * 3600


def test_a_paid_confirmed_order_and_an_unpinned_one_say_so(app, db, sample_user, posts, fake_redis, admin_site):
    paid = _order(
        db,
        sample_user,
        _address(db, sample_user, pin=SAMARKAND, title="Dacha"),
        OrderStatus.CONFIRMED,
        method=PaymentMethod.CLICK,
        payment_status=PaymentStatus.COMPLETED,
        delivery_date=None,
    )
    unpinned = _order(db, sample_user, _address(db, sample_user, pin=None, title="Ofis"), OrderStatus.PREPARING)

    assert OrderZoneService.alert_once(paid, stage="confirmed") is True
    assert OrderZoneService.alert_once(unpinned, stage="confirmed") is True

    assert [text.split("\n")[1:3] for text in posts] == [
        ["Status: Confirmed, payment: click paid, delivery date: none", "Address: Dacha — pin outside the zone"],
        ["Status: Preparing, payment: cash unpaid, delivery date: 2026-12-20", "Address: Ofis — no map pin"],
    ]


def test_customer_text_is_escaped_for_slack(app, db, sample_user, posts, fake_redis, admin_site):
    order = _order(db, sample_user, _address(db, sample_user, pin=SAMARKAND, title="<!channel> & co"))

    OrderZoneService.alert_once(order, stage="pending")

    assert posts[0].split("\n")[2] == "Address: &lt;!channel&gt; &amp; co — pin outside the zone"


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def zone_log(monkeypatch):
    """Every record the service's own logger emits (attached to it directly: the app's logging config may stop
    propagation to the root handler caplog reads)."""
    logger = logging.getLogger(LOGGER)
    handler = _Records()
    monkeypatch.setattr(logger, "disabled", False)
    monkeypatch.setattr(logger, "level", logging.DEBUG)
    logger.addHandler(handler)
    yield handler.records
    logger.removeHandler(handler)


@pytest.mark.parametrize("client", [_DownRedis(), None], ids=["set_raises", "no_client"])
def test_without_redis_nothing_is_posted_and_one_warning_is_logged(
    app, db, sample_user, posts, monkeypatch, zone_log, client
):
    monkeypatch.setattr(order_zone_service, "redis_client", client)
    order = _order(db, sample_user, _address(db, sample_user, pin=SAMARKAND))

    assert OrderZoneService.alert_once(order, stage="pending") is False

    assert posts == []
    assert [(r.levelno, r.getMessage().split(";")[0]) for r in zone_log] == [
        (logging.WARNING, f"order {order.id} is held outside the delivery zone (pending)"),
    ]


def test_a_slack_failure_never_raises(app, db, sample_user, fake_redis, monkeypatch, admin_site):
    def broken(text: str) -> bool:
        raise RuntimeError("slack exploded")

    monkeypatch.setattr(slack_alerts, "send_slack_alert", broken)
    order = _order(db, sample_user, _address(db, sample_user, pin=SAMARKAND))

    assert OrderZoneService.alert_once(order, stage="confirmed") is False


def test_a_refused_slack_post_returns_false(app, db, sample_user, fake_redis, monkeypatch, admin_site):
    monkeypatch.setattr(slack_alerts, "send_slack_alert", lambda text: False)
    order = _order(db, sample_user, _address(db, sample_user, pin=SAMARKAND))

    assert OrderZoneService.alert_once(order, stage="pending") is False


def _slack_down_then_up(failure):
    """`send_slack_alert` as Slack answers it: the first post fails (`failure` "refused": the helper's False on an HTTP
    5xx, a timeout or no webhook; "raised": an exception), every later one is accepted. Records each text."""
    sent = []

    def send(text: str) -> bool:
        sent.append(text)
        if len(sent) == 1:
            if failure == "raised":
                raise RuntimeError("slack exploded")
            return False
        return True

    return send, sent


@pytest.mark.parametrize("failure", ["refused", "raised"])
def test_a_post_slack_did_not_accept_is_retried_on_the_next_tick(
    app, db, sample_user, fake_redis, monkeypatch, admin_site, failure
):
    send, sent = _slack_down_then_up(failure)
    monkeypatch.setattr(slack_alerts, "send_slack_alert", send)
    order = _order(db, sample_user, _address(db, sample_user, pin=SAMARKAND))
    key = RedisKeyspace.order_zone_hold_alert(order.id)

    first = OrderZoneService.alert_once(order, stage="pending")
    # The failed post gave its marker back: the next tick posts, and the accepted post keeps the week's marker.
    assert key not in fake_redis.store
    second = OrderZoneService.alert_once(order, stage="pending")
    third = OrderZoneService.alert_once(order, stage="pending")

    assert (first, second, third) == (False, True, False)
    assert len(sent) == 2 and sent[0] == sent[1]
    assert fake_redis.store == {key: "1"}
    marker = (key, "1", {"nx": True, "ex": ZONE_HOLD_ALERT_TTL_SECONDS})
    assert fake_redis.calls == [marker, ("DEL", key), marker, marker]


def test_a_marker_that_cannot_be_released_never_raises(app, db, sample_user, fake_redis, monkeypatch, admin_site):
    def delete_fails(*names):
        raise redis.exceptions.ConnectionError("redis down")

    monkeypatch.setattr(fake_redis, "delete", delete_fails)
    monkeypatch.setattr(slack_alerts, "send_slack_alert", lambda text: False)
    order = _order(db, sample_user, _address(db, sample_user, pin=SAMARKAND))

    assert OrderZoneService.alert_once(order, stage="confirmed") is False
