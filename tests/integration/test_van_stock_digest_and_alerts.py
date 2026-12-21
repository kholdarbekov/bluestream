"""Van stock alerts, the daily digest and the nightly integrity check (spec 2026-11-18 §6.21).

* The "sold out" alert: every commit that lowers an accessory's availability publishes `van_stock.alert_sellable_zero`
  after the commit (the one publisher, `utils/van_stock_zero_dispatch.py`), driven here through the routes that write
  it (the bot's order, the phone order, the admin order edit, the write-off, a short count, a short transfer); its run
  posts at most once per product per Tashkent day.
* The digest (`van_stock.daily_digest`, 09:00 Tashkent) of the previous Tashkent day, scripted through the real routes
  on the one clock (`van_stock_clock`), asserted line by line; nothing posted on an empty day; a bounded statement
  count.
* The integrity check (`van_stock.integrity_check`, 03:30): reports drift, changes no row.

Celery publishes are read from the `enqueued` recorder, Slack posts from the `slack` recorder.
"""

from datetime import date

import pytest
from sqlalchemy import event

from business_app import db as _db
from business_app import redis_client
from business_app.models.order import Order, OrderItem
from business_app.models.product import Product
from business_app.models.van_stock import (
    StockCase,
    StockCount,
    StockHolding,
    StockLoad,
    StockMovement,
    StockTransfer,
)
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.tasks.van_stock_tasks import alert_case_opened, alert_sellable_zero, daily_digest, integrity_check
from shared.enums import OrderStatus, StockPlace
from shared.redis_keyspace import RedisKeyspace
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `slack`, `van_stock_clock`, ...)
    COUNTS,
    PUSH,
    VAN_STOCK,
    ZERO,
    answer_load,
    aziz,
    bobur,
    decide,
    load,
    make_accessory,
    make_van,
    office_count,
    open_case,
    open_trip,
    pending_transfer,
    pump,
    put_on_van,
    receipt,
    slack,
    take_back,
    trip_on_van,
    van,
    van_stock_clock,
    water,
)
from tests.integration.price_courtesy_builders import person
from tests.integration.staff_departure_builders import remove_from_staff, return_to_staff
from tests.integration.test_accessory_delivered_paths_api import _claim_headers, _stop, orders_page
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import (  # noqa: F401  (`big` is a fixture)
    ADMIN_SITE,
    big,
    order_with_lines,
    trip_customer,
    trip_driver,
)
from tests.unit.test_celery_task_wiring_cleanup import celery_app_module  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

ORDERS = "/api/v1/orders/"
PHONE_ORDER = "/api/v1/staff/operator/orders"
EDIT = "/api/v1/admin/orders/{}/edit"
WRITE_OFFS = VAN_STOCK + "/write-offs"
TRANSFERS = "/api/v1/staff/stock/transfers"
COUNT_ANSWER = "/api/v1/staff/stock/counts/{}/answer"
K_TG = 910000003


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


@pytest.fixture
def kamol(db):
    return trip_driver(db, "Kamol", telegram_id=str(K_TG))


@pytest.fixture
def other(db):
    return make_van(db, "Labo", "01B456CD")


@pytest.fixture
def handle(db):
    return make_accessory(db, name="Ko'tarish dastagi", price=40000)


@pytest.fixture
def admin_headers(app, admin_user, db):
    admin_user.status = "active"
    db.session.commit()
    return _claim_headers(app, admin_user, "admin")


@pytest.fixture
def manager_headers(app, manager_user):
    return _claim_headers(app, manager_user, "manager")


def _zero_checks(enqueued):
    return [args for name, args, _kwargs in enqueued if name == ZERO]


def _bot_order(customer, lines):
    """The customer bot's confirm (`telegram_bot/handlers/orders.py`)."""
    return {
        "delivery_address_id": customer.address.id,
        "payment_method": "cash",
        "source": "telegram",
        "items": [{"product_id": product.id, "quantity": quantity} for product, quantity in lines],
    }


def _phone_order(customer, lines):
    """The operator bot's confirm (`staff_bot/handlers/operator/create_order.py`)."""
    return {
        "client_id": customer.user.id,
        "items": [{"product_id": product.id, "quantity": quantity} for product, quantity in lines],
        "delivery_address_id": customer.address.id,
        "payment_method": "cash",
        "delivery_notes": None,
    }


def _edit(*lines):
    """The admin order editor's Apply body."""
    return {"items": [{"product_id": p.id, "quantity": q} for p, q in lines], "reason": "Customer asked"}


def _send(client, app, sender, receiver, lines):
    body = {"receiver_id": receiver.id, "lines": [{"product_id": p.id, "quantity": n} for p, n in lines]}
    return client.post(TRANSFERS, json=body, headers=driver_headers(app, sender))


def _answer_transfer(client, app, receiver, transfer_id, counted=None, reject=False):
    body = {"reject": True} if reject else {"lines": [{"product_id": p.id, "counted": n} for p, n in counted]}
    return client.post(f"{TRANSFERS}/{transfer_id}/answer", json=body, headers=driver_headers(app, receiver))


def _answer_count(client, app, driver, count_id, value):
    return client.post(COUNT_ANSWER.format(count_id), json={"answer": value}, headers=driver_headers(app, driver))


def _created(response):
    assert response.status_code == 201, response.get_json()
    return response.get_json()["data"]


# --------------------------------------------------------------------------- #
# The "sold out" alert
# --------------------------------------------------------------------------- #


def test_the_zero_alert_posts_once_per_tashkent_day(app, db, monkeypatch, van_stock_clock, slack, pump):
    """Review Focus 4: the day is Tashkent's, on the one clock."""
    monkeypatch.setenv("FLASK_ENV", "testing")
    van_stock_clock.set_utc(2026, 11, 19, 18, 59)  # 23:59 Tashkent, the 19th -> posts
    assert alert_sellable_zero.run(pump.id) is True
    van_stock_clock.set_utc(2026, 11, 19, 19, 1)  # 00:01 Tashkent, the 20th -> posts (new key)
    assert alert_sellable_zero.run(pump.id) is True
    van_stock_clock.set_local(2026, 11, 20, 10, 0)  # same Tashkent day -> nothing
    assert alert_sellable_zero.run(pump.id) is False
    van_stock_clock.set_local(2026, 11, 20, 11, 0)  # -> nothing
    assert alert_sellable_zero.run(pump.id) is False

    assert len(slack) == 2
    assert slack[0] == (
        (
            "🚫 *Accessory sold out* — Qo'l nasosi\n"
            "Available: 0 | Warehouse: 0 | On vans: 0 | In transit: 0 | On open orders: 0\n"
            "Time: 2026-11-19 23:59:00 +0500 | Env: testing\n"
            f"Action: {ADMIN_SITE}/delivery/van-stock",
        ),
        {},
    )
    for day in (date(2026, 11, 19), date(2026, 11, 20)):
        key = RedisKeyspace.van_stock_zero_alert(pump.id, day)
        assert key == f"van_stock:zero:{pump.id}:{day.isoformat()}"
        assert 25 * 3600 < redis_client.ttl(key) <= 26 * 3600


def test_the_zero_alert_posts_nothing_while_a_unit_is_left(client, db, van_stock_clock, slack, pump, manager_headers):
    _created(receipt(client, manager_headers, pump.id, 1))
    assert alert_sellable_zero.run(pump.id) is False
    order_with_lines(db, trip_customer(db), [(pump, 1)])  # SETUP ONLY: the last unit promised
    assert alert_sellable_zero.run(pump.id) is True
    assert len(slack) == 1


def test_an_over_promised_accessory_is_out_and_alerts(db, van_stock_clock, slack, pump):
    """The one rule (`stock_status`): out of stock is "nothing left to sell", over-promised included."""
    order_with_lines(db, trip_customer(db), [(pump, 2)])  # SETUP ONLY: a Returned order moved back, say
    assert alert_sellable_zero.run(pump.id) is True
    assert "Available: -2 | Warehouse: 0 | On vans: 0 | In transit: 0 | On open orders: 2" in slack[0][0][0]


def test_a_water_product_or_a_retired_accessory_never_alerts(db, van_stock_clock, slack, pump, sample_product):
    assert alert_sellable_zero.run(sample_product.id) is False
    pump.is_active = False
    db.session.commit()
    assert alert_sellable_zero.run(pump.id) is False
    assert alert_sellable_zero.run(999999) is False
    assert slack == []


def test_a_post_slack_refused_gives_the_day_back(app, db, monkeypatch, van_stock_clock, pump):
    from business_app.utils import slack_alerts

    answers = [False, True]
    posts = []

    def post(text):
        posts.append(text)
        return answers.pop(0)

    monkeypatch.setattr(slack_alerts, "send_slack_alert", post)
    assert alert_sellable_zero.run(pump.id) is False
    assert redis_client.get(RedisKeyspace.van_stock_zero_alert(pump.id, date(2026, 11, 19))) is None
    assert alert_sellable_zero.run(pump.id) is True
    assert alert_sellable_zero.run(pump.id) is False
    assert len(posts) == 2


# --------------------------------------------------------------------------- #
# The one publisher: after the commit of every write that lowers availability
# --------------------------------------------------------------------------- #


def test_the_bot_order_of_the_last_pump_alerts_once_after_its_commit(
    client, app, db, van_stock_clock, enqueued, slack, pump, sample_product, manager_headers
):
    _created(receipt(client, manager_headers, pump.id, 1))
    ali = person(app, db, "+998935550101")
    enqueued.clear()

    water_only = client.post(ORDERS, json=_bot_order(ali, [(sample_product, 2)]), headers=ali.headers)
    assert water_only.status_code == 201, water_only.get_json()
    assert _zero_checks(enqueued) == []

    placed = client.post(ORDERS, json=_bot_order(ali, [(sample_product, 1), (pump, 1)]), headers=ali.headers)
    assert placed.status_code == 201, placed.get_json()
    assert _zero_checks(enqueued) == [(pump.id,)]

    # The worker runs what was published: the pump is sold out, one post.
    for (product_id,) in _zero_checks(enqueued):
        alert_sellable_zero.run(product_id)
    assert [post[0][0].splitlines()[0] for post in slack] == ["🚫 *Accessory sold out* — Qo'l nasosi"]


def test_the_phone_order_alerts(
    client, app, db, van_stock_clock, enqueued, pump, manager_headers, operator_auth_headers
):
    _created(receipt(client, manager_headers, pump.id, 3))
    ali = person(app, db, "+998935550102")
    enqueued.clear()

    placed = client.post(PHONE_ORDER, json=_phone_order(ali, [(pump, 1)]), headers=operator_auth_headers)

    assert placed.status_code == 201, placed.get_json()
    assert _zero_checks(enqueued) == [(pump.id,)]


def test_the_order_edit_alerts_on_a_raise_only(
    client, app, db, van_stock_clock, enqueued, pump, sample_product, manager_headers, admin_headers
):
    _created(receipt(client, manager_headers, pump.id, 3))
    order = order_with_lines(db, trip_customer(db), [(sample_product, 2), (pump, 1)])
    enqueued.clear()

    raised = client.post(EDIT.format(order.id), json=_edit((sample_product, 2), (pump, 2)), headers=admin_headers)
    assert raised.status_code == 200, raised.get_json()
    assert _zero_checks(enqueued) == [(pump.id,)]

    enqueued.clear()
    water = client.post(EDIT.format(order.id), json=_edit((sample_product, 3), (pump, 2)), headers=admin_headers)
    assert water.status_code == 200, water.get_json()
    lowered = client.post(EDIT.format(order.id), json=_edit((sample_product, 3), (pump, 1)), headers=admin_headers)
    assert lowered.status_code == 200, lowered.get_json()
    assert _zero_checks(enqueued) == []


def test_a_write_off_alerts_and_a_receipt_or_a_load_does_not(
    client, app, db, van_stock_clock, enqueued, aziz, van, pump, manager_headers, admin_headers
):
    trip_on_van(db, aziz, van, status="closed")
    enqueued.clear()
    _created(receipt(client, manager_headers, pump.id, 5))
    count = _created(office_count(client, manager_headers, van, [(pump, 0)]))
    _created(load(client, manager_headers, van.id, count["id"], [(pump, 2)]))
    assert _zero_checks(enqueued) == []

    body = {"product_id": pump.id, "quantity": 1, "reason": "damaged", "note": ""}
    _created(client.post(WRITE_OFFS, json=body, headers=admin_headers))
    assert _zero_checks(enqueued) == [(pump.id,)]


def test_a_refused_write_off_rolls_back_and_publishes_nothing(
    client, db, van_stock_clock, enqueued, pump, admin_headers
):
    enqueued.clear()
    body = {"product_id": pump.id, "quantity": 1, "reason": "damaged", "note": ""}
    refused = client.post(WRITE_OFFS, json=body, headers=admin_headers)
    assert refused.status_code == 409, refused.get_json()
    assert _zero_checks(enqueued) == []


def test_a_flush_rolled_back_publishes_nothing(db, van_stock_clock, enqueued, pump):
    """The detector flags at the flush; only the commit publishes."""
    customer = trip_customer(db)
    enqueued.clear()
    order = Order(user_id=customer.id, status=OrderStatus.PENDING, subtotal=0, total_amount=0)
    db.session.add(order)
    db.session.flush()
    db.session.add(OrderItem(order_id=order.id, product_id=pump.id, quantity=1, unit_price=0, total_price=0))
    db.session.flush()
    assert _zero_checks(enqueued) == []
    db.session.rollback()
    db.session.commit()
    assert _zero_checks(enqueued) == []


def test_the_detector_asks_the_one_accessory_rule(
    app, db, monkeypatch, van_stock_clock, enqueued, pump, sample_product
):
    """The detector decides "is it an accessory" only through `Product.is_accessory`: its instance side when the
    product and its category are already loaded (no SQL), its SQL side when they are not. The instance side is swapped
    here for one that calls the water product the accessory, and the detector follows it."""
    from sqlalchemy.ext.hybrid import hybrid_property

    from business_app.utils.van_stock_zero_dispatch import PENDING_KEY

    original = Product.__dict__["is_accessory"]
    asked = []

    def flipped(product):
        asked.append(product.id)
        return product.id == sample_product.id

    monkeypatch.setattr(Product, "is_accessory", hybrid_property(flipped, expr=original.expr))
    customer = trip_customer(db)
    enqueued.clear()

    def order_lines(*products):
        order = Order(user_id=customer.id, status=OrderStatus.PENDING, subtotal=0, total_amount=0)
        db.session.add(order)
        db.session.flush()
        for product in products:
            db.session.add(OrderItem(order_id=order.id, product_id=product.id, quantity=1, unit_price=0, total_price=0))

    # Loaded: both products and their categories are in the session, so the instance side answers, with no SQL.
    assert (sample_product.category.kind, pump.category.kind) == ("water", "accessory")
    order_lines(sample_product, pump)
    with _statements(app) as seen:
        db.session.flush()
    assert db.session.info[PENDING_KEY] == {sample_product.id}
    assert sorted(asked) == sorted([sample_product.id, pump.id])
    assert not [sql for sql in seen if "FROM products" in sql]
    db.session.rollback()

    # Not loaded: the SQL side of the same hybrid answers (its expression was kept), one SELECT.
    db.session.expire_all()
    asked.clear()
    order_lines(pump)
    with _statements(app) as seen:
        db.session.flush()
    assert db.session.info[PENDING_KEY] == {pump.id}
    assert asked == []
    assert len([sql for sql in seen if "FROM products" in sql]) == 1
    db.session.rollback()
    assert _zero_checks(enqueued) == []


def test_a_short_count_alerts_and_a_matching_one_does_not(
    client, app, db, van_stock_clock, enqueued, aziz, van, pump, manager_headers
):
    trip_on_van(db, aziz, van, status="closed")
    put_on_van(db, van, pump, 2)
    enqueued.clear()

    assert client.get(COUNTS + "/new", query_string={"vehicle_id": van.id}, headers=manager_headers).status_code == 200
    _created(office_count(client, manager_headers, van, [(pump, 2)]))
    assert _zero_checks(enqueued) == []

    _created(office_count(client, manager_headers, van, [(pump, 1)]))  # one short: van -> case
    assert _zero_checks(enqueued) == [(pump.id,)]


def test_a_short_transfer_alerts(client, app, db, van_stock_clock, enqueued, aziz, bobur, van, other, pump):
    trip_on_van(db, aziz, van, status="closed")
    put_on_van(db, van, pump, 3)
    trip_on_van(db, bobur, other, status="closed")
    transfer_id = _created(_send(client, app, aziz, bobur, [(pump, 2)]))["id"]
    assert _zero_checks(enqueued) == []  # van -> in transit: still held

    answered = _answer_transfer(client, app, bobur, transfer_id, [(pump, 1)])  # one short: transit -> case

    assert answered.status_code == 200, answered.get_json()
    assert _zero_checks(enqueued) == [(pump.id,)]


def test_a_returned_order_moved_back_to_pending_alerts(
    client, app, db, van_stock_clock, enqueued, pump, sample_product, manager_headers, admin_headers
):
    """Spec §6.20: an order back from Returned promises its units again."""
    _created(receipt(client, manager_headers, pump.id, 1))
    with_pump = order_with_lines(db, trip_customer(db), [(pump, 1)], status=OrderStatus.RETURNED)
    water_only = order_with_lines(db, trip_customer(db), [(sample_product, 1)], status=OrderStatus.RETURNED)
    enqueued.clear()

    assert orders_page(client, water_only.id, admin_headers, status="pending").status_code == 200
    assert _zero_checks(enqueued) == []
    moved = orders_page(client, with_pump.id, admin_headers, status="pending")

    assert moved.status_code == 200, moved.get_json()
    assert db.session.get(Order, with_pump.id).status == OrderStatus.PENDING
    assert _zero_checks(enqueued) == [(pump.id,)]


# --------------------------------------------------------------------------- #
# The beat
# --------------------------------------------------------------------------- #


def test_the_beat_entries(celery_app_module):
    from celery.schedules import crontab

    schedule = celery_app_module.celery.conf.beat_schedule
    assert schedule["van-stock-daily-digest"] == {
        "task": "van_stock.daily_digest",
        "schedule": crontab(hour=9, minute=0),
    }
    assert schedule["van-stock-integrity-check"] == {
        "task": "van_stock.integrity_check",
        "schedule": crontab(hour=3, minute=30),
    }
    assert celery_app_module.celery.conf.timezone == "Asia/Tashkent"
    for task in (daily_digest, integrity_check, alert_sellable_zero):
        assert task.name in celery_app_module.celery.tasks


# --------------------------------------------------------------------------- #
# The daily digest
# --------------------------------------------------------------------------- #


def _trip_at(db, clock, driver, vehicle, *, status="closed"):
    """SETUP ONLY: `driver`'s trip on `vehicle`, started on the one clock (the builder's default is the wall clock)."""
    session = trip_on_van(db, driver, vehicle, status=status)
    session.started_at = clock.now()
    db.session.commit()
    return session


def _ids(model, **filters):
    return [row.id for row in model.query.filter_by(**filters).order_by(model.id)]


def test_the_digest_lists_yesterday_exactly(
    client,
    app,
    db,
    monkeypatch,
    van_stock_clock,
    slack,
    enqueued,
    aziz,
    bobur,
    kamol,
    van,
    other,
    pump,
    handle,
    big,
    admin_user,
    admin_headers,
    manager_headers,
):
    """Every §6.21 item, each action through the route the page or the bot calls, on the one clock. Trips read their
    own clock (`BottleTrackingService._utc_now`); it is pinned to the same instant here."""
    monkeypatch.setenv("FLASK_ENV", "testing")
    monkeypatch.setattr(BottleTrackingService, "_utc_now", staticmethod(van_stock_clock.now))
    clock = van_stock_clock
    isuzu = make_van(db, "Isuzu", "01C789EF")
    hose = make_accessory(db, name="Shlang", price=30000)
    hose.is_active = False  # retired, yet a Returned order moved back still holds one: over-promised
    handle.min_stock_level = 10  # "Alert at"
    db.session.commit()
    order_with_lines(db, trip_customer(db), [(hose, 1)])

    # --- Before yesterday ---
    clock.set_local(2026, 10, 1, 10, 0)
    _created(receipt(client, manager_headers, pump.id, 10))
    _created(receipt(client, manager_headers, handle.id, 5))
    clock.set_local(2026, 10, 15, 10, 0)
    _created(office_count(client, manager_headers, None, [(handle, 5), (pump, 10)]))  # the warehouse, 36 days ago
    clock.set_local(2026, 11, 1, 10, 0)
    _trip_at(db, clock, aziz, van)
    _trip_at(db, clock, bobur, other)
    _trip_at(db, clock, kamol, isuzu)
    put_on_van(db, isuzu, handle, 2)  # never counted since
    StockHolding.query.filter_by(vehicle_id=isuzu.id, product_id=handle.id).one().quantity = 3  # a stray write: drift
    db.session.commit()

    # --- Yesterday, the 19th (Tashkent) ---
    clock.set_local(2026, 11, 19, 0, 1)  # = 2026-11-18 19:01 UTC: listed
    _created(receipt(client, manager_headers, pump.id, 2))
    clock.set_local(2026, 11, 19, 8, 0)
    count_a = _created(office_count(client, manager_headers, van, [(handle, 0), (pump, 0)]))
    clock.set_local(2026, 11, 19, 8, 5)
    assert _answer_count(client, app, aziz, count_a["id"], "agree").status_code == 200
    clock.set_local(2026, 11, 19, 8, 10)
    load_1 = _created(load(client, manager_headers, van.id, count_a["id"], [(pump, 3)]))  # never answered
    clock.set_local(2026, 11, 19, 9, 0)
    return_1 = _created(take_back(client, manager_headers, van.id, [(pump, 1)]))
    clock.set_local(2026, 11, 19, 9, 5)
    assert answer_load(client, app, aziz, return_1["id"], "correct").status_code == 200
    clock.set_local(2026, 11, 19, 10, 0)
    transfer_1 = _created(_send(client, app, aziz, bobur, [(pump, 1)]))
    clock.set_local(2026, 11, 19, 10, 30)
    assert _answer_transfer(client, app, bobur, transfer_1["id"], reject=True).status_code == 200
    clock.set_local(2026, 11, 19, 11, 0)
    write_off = {"product_id": pump.id, "quantity": 1, "reason": "damaged", "note": ""}
    _created(client.post(WRITE_OFFS, json=write_off, headers=admin_headers))
    clock.set_local(2026, 11, 19, 11, 30)
    count_b = _created(office_count(client, admin_headers, other, [(handle, 0), (pump, 1)]))  # one over
    clock.set_local(2026, 11, 19, 11, 35)
    assert _answer_count(client, app, bobur, count_b["id"], "agree").status_code == 200
    clock.set_local(2026, 11, 19, 11, 40)
    [over] = count_b["cases"]
    assert decide(client, manager_headers, over["id"], "found").status_code == 200
    clock.set_local(2026, 11, 19, 13, 0)  # Kamol opens on the Labo after Bobur, counting the pump missing
    from tests.integration._van_stock_helpers import handover_lines

    opened = open_trip(
        client, app, kamol, vehicle_id=other.id, lines=water(big), handover_lines=handover_lines((handle, 0), (pump, 0))
    )
    assert opened.status_code == 201, opened.get_json()
    clock.set_local(2026, 11, 19, 15, 0)
    stop = _stop(db, aziz, [(pump, 3)])  # SETUP ONLY: an Arrived stop wanting 3; the van holds 2
    overridden = orders_page(client, stop.order_id, admin_headers, override_missing_units=True)
    assert overridden.status_code == 200, overridden.get_json()
    clock.set_local(2026, 11, 19, 15, 30)
    [unrecorded] = _ids(StockCase, kind="delivered_unrecorded")
    assert decide(client, manager_headers, unrecorded, "not_company_stock").status_code == 200
    clock.set_local(2026, 11, 19, 16, 0)
    count_d = _created(office_count(client, admin_headers, van, [(handle, 0), (pump, 0)]))
    clock.set_local(2026, 11, 19, 16, 5)
    assert _answer_count(client, app, aziz, count_d["id"], "disagree").status_code == 200
    clock.set_local(2026, 11, 19, 16, 30)
    recount = client.post(
        COUNTS,
        json={
            "vehicle_id": van.id,
            "recount_of_id": count_d["id"],
            "lines": [{"product_id": handle.id, "counted": 0}, {"product_id": pump.id, "counted": 0}],
        },
        headers=admin_headers,
    )
    count_e = _created(recount)  # the admin's own recount: flagged
    clock.set_local(2026, 11, 19, 16, 40)
    count_f = _created(office_count(client, manager_headers, other, [(handle, 0), (pump, 0)]))
    clock.set_local(2026, 11, 19, 16, 45)
    assert _answer_count(client, app, kamol, count_f["id"], "disagree").status_code == 200

    # --- Today, the 20th ---
    clock.set_local(2026, 11, 20, 0, 1)  # today: not listed
    _created(receipt(client, manager_headers, handle.id, 1))
    clock.set_local(2026, 11, 20, 9, 0)
    slack.clear()

    assert daily_digest.run() == 18

    [handover_count] = _ids(StockCount, kind="handover")
    [short] = _ids(StockCase, kind="van_short")
    [found_override] = [m.id for m in StockMovement.query.filter_by(movement_type="found", to_vehicle_id=van.id)]
    assert found_override
    [((posted,), kwargs)] = slack
    assert kwargs == {}
    assert posted.split("\n") == [
        "📋 *Van stock digest* — 2026-11-19",
        "📥 Receipt: Qo'l nasosi ×2 into the warehouse — by Malika Menejer",
        f"🔎 Found: Qo'l nasosi ×1 on Labo 01B456CD (case #{over['id']}) — by Malika Menejer",
        "🔎 Found: Qo'l nasosi ×1 on Damas 01A123BC — by Admin User",
        f"🚚 Load #{load_1['id']} onto Damas 01A123BC: Qo'l nasosi ×3 — by Malika Menejer",
        f"↩️ Return #{return_1['id']} from Damas 01A123BC: Qo'l nasosi ×1 — by Malika Menejer",
        "🗑 Write-off: Qo'l nasosi ×1 from the warehouse, damaged — by Admin User",
        f"🔁 Handover: Kamol opened a trip on Labo 01B456CD after Bobur — handover count "
        f"#{handover_count}: Ko'tarish dastagi 0 counted, 0 on record; Qo'l nasosi 0 counted, 1 on record",
        f"❌ Transfer #{transfer_1['id']}: Aziz (Damas 01A123BC) → Bobur (Labo 01B456CD): Qo'l nasosi ×1 " "— rejected",
        f"⚠️ Not company stock: case #{unrecorded} Qo'l nasosi ×1, Damas 01A123BC, driver Aziz — "
        "decided by Malika Menejer",
        "📉 At or below Alert at: Ko'tarish dastagi — 9 available, Alert at 10",
        "🔴 Over-promised: Shlang — 1 more on open orders than held",
        f"📂 Open case #{short} Van count short: Qo'l nasosi ×1, Labo 01B456CD, driver Bobur — "
        "91 days left to charge",
        f"⏳ Unanswered 24 h: load #{load_1['id']} of Damas 01A123BC — Aziz, recorded 2026-11-19 08:10",
        f"🔁 Recount pending: count #{count_f['id']} of Labo 01B456CD — Kamol disagreed",
        f"🚩 Own recount: #{count_e['id']} of Damas 01A123BC by Admin User, who made count " f"#{count_d['id']}",
        "🕐 No count for 7 days: Isuzu 01C789EF holds 3 units — never counted",
        "🏬 Warehouse not counted for 30 days: holds 15 units — last counted 2026-10-15",
        "🧮 Integrity drift: Ko'tarish dastagi — the log says 8, the places hold 9",
        "Time: 2026-11-20 09:00:00 +0500 | Env: testing",
        f"Action: {ADMIN_SITE}/delivery/van-stock",
    ]


def test_the_digest_lists_what_waits_for_an_answer_and_flags_a_pushed_correction(
    client,
    app,
    db,
    monkeypatch,
    van_stock_clock,
    slack,
    enqueued,
    aziz,
    bobur,
    kamol,
    van,
    other,
    pump,
    admin_headers,
    manager_headers,
):
    """The other unanswered kinds (a count, a return, a transfer, 24 h after), and a correction a case decision put
    onto a van: `StockLoad.flagged`, marked ⚠️ with who decided."""
    monkeypatch.setenv("FLASK_ENV", "testing")
    clock = van_stock_clock
    isuzu = make_van(db, "Isuzu", "01C789EF")
    clock.set_local(2026, 11, 18, 7, 0)
    _trip_at(db, clock, aziz, van)
    _trip_at(db, clock, bobur, other)
    _trip_at(db, clock, kamol, isuzu)
    put_on_van(db, van, pump, 3)
    clock.set_local(2026, 11, 18, 7, 30)
    count = _created(office_count(client, manager_headers, van, [(pump, 3)]))
    clock.set_local(2026, 11, 18, 8, 0)
    returned = _created(take_back(client, manager_headers, van.id, [(pump, 1)]))
    clock.set_local(2026, 11, 18, 9, 0)
    transfer = _created(_send(client, app, aziz, bobur, [(pump, 1)]))
    clock.set_local(2026, 11, 19, 10, 0)
    over = _created(office_count(client, admin_headers, isuzu, [(pump, 1)]))
    clock.set_local(2026, 11, 19, 10, 5)
    assert _answer_count(client, app, kamol, over["id"], "agree").status_code == 200
    clock.set_local(2026, 11, 19, 10, 10)
    [case] = over["cases"]
    decided = decide(client, manager_headers, case["id"], "load_not_recorded")
    assert decided.status_code == 200, decided.get_json()
    [correction] = _ids(StockLoad, kind="correction")
    clock.set_local(2026, 11, 20, 9, 0)

    assert daily_digest.run() == 4

    [((posted,), _kwargs)] = slack
    assert posted.split("\n")[1:-2] == [
        f"⚠️ ✏️ Correction #{correction} onto Isuzu 01C789EF (case #{case['id']}): Qo'l nasosi ×1 — by Malika Menejer",
        f"⏳ Unanswered 24 h: count #{count['id']} of Damas 01A123BC — Aziz, counted 2026-11-18 07:30",
        f"⏳ Unanswered 24 h: return #{returned['id']} of Damas 01A123BC — Aziz, recorded 2026-11-18 08:00",
        f"⏳ Unanswered 24 h: transfer #{transfer['id']} — Bobur, sent 2026-11-18 09:00",
    ]


def test_a_closed_count_is_not_listed_as_unanswered(
    client, app, db, van_stock_clock, slack, aziz, van, pump, manager_headers
):
    """25 hours old and never answered: listed, until the office closes it without an answer."""
    _trip_at(db, van_stock_clock, aziz, van)
    put_on_van(db, van, pump, 3)
    count = _created(office_count(client, manager_headers, van, [(pump, 3)]))
    van_stock_clock.advance(hours=25)
    daily_digest.run()
    [((before,), _kwargs)] = slack
    assert f"Unanswered 24 h: count #{count['id']} " in before
    slack.clear()

    closed = client.post(
        f"{COUNTS}/{count['id']}/close-answer", json={"reason": "Aziz left the company"}, headers=manager_headers
    )
    assert closed.status_code == 200, closed.get_json()
    daily_digest.run()

    assert "Unanswered" not in "".join(posted for (posted,), _kwargs in slack)


def test_the_digest_skips_a_former_drivers_unanswered_count_and_load(
    client, app, db, van_stock_clock, slack, aziz, bobur, van, other, pump, admin_headers, manager_headers
):
    """Former staff can never answer, so their count and their return would be listed for ever. Return to staff lists
    them again: the rows still wait."""
    for driver, vehicle in ((aziz, van), (bobur, other)):
        _trip_at(db, van_stock_clock, driver, vehicle)
        put_on_van(db, vehicle, pump, 1)
    gone_count = _created(office_count(client, manager_headers, van, [(pump, 1)]))
    gone_load = _created(take_back(client, manager_headers, van.id, [(pump, 1)]))  # the van is empty: he may leave
    count = _created(office_count(client, manager_headers, other, [(pump, 1)]))
    van_stock_clock.advance(hours=25)

    def unanswered():
        slack.clear()
        daily_digest.run()
        [((posted,), _kwargs)] = slack
        return [line for line in posted.split("\n") if "Unanswered" in line]

    of_the_gone = [
        f"⏳ Unanswered 24 h: count #{gone_count['id']} of Damas 01A123BC — Aziz, counted 2026-11-19 12:00",
        f"⏳ Unanswered 24 h: return #{gone_load['id']} of Damas 01A123BC — Aziz, recorded 2026-11-19 12:00",
    ]
    of_the_current = f"⏳ Unanswered 24 h: count #{count['id']} of Labo 01B456CD — Bobur, counted 2026-11-19 12:00"

    remove_from_staff(client, admin_headers, aziz.id)
    assert unanswered() == [of_the_current]

    return_to_staff(client, admin_headers, aziz.id, ["delivery_driver"])
    assert unanswered() == [of_the_gone[0], of_the_current, of_the_gone[1]]


@pytest.mark.parametrize("back_as", [None, ["operator"]], ids=["former staff", "back as an operator only"])
def test_a_case_about_a_former_driver_is_not_pushed_to_them(
    client, db, van_stock_clock, slack, enqueued, aziz, bobur, pump, admin_headers, back_as
):
    """The one push to a driver (`VanStockAlerts.push`, asking `StaffService.staff_push_chat_id`), through the office
    routes that can still name a removed one. The customer gave the order back, so it held nobody here; then the
    office puts it back to pending, confirms it and marks it delivered anyway, which opens a case, and decides the
    case. A current driver is told both times; Aziz, removed, never. Back in another role only, he is not former
    staff any more, and is told like before the removal (C17 narrowed: only former staff are skipped)."""
    _created(receipt(client, admin_headers, pump.id, 5))
    given_back = {
        driver.id: _stop(db, driver, [(pump, 1)], order_status=OrderStatus.RETURNED).order_id
        for driver in (aziz, bobur)
    }
    remove_from_staff(client, admin_headers, aziz.id)
    if back_as is not None:
        return_to_staff(client, admin_headers, aziz.id, back_as)
    enqueued.clear()

    cases = {}
    for driver_id, order_id in given_back.items():
        for status, extra in (("pending", {}), ("confirmed", {}), ("delivered", {"override_missing_units": True})):
            moved = orders_page(client, order_id, admin_headers, status=status, **extra)
            assert moved.status_code == 200, moved.get_json()
        [case] = StockCase.query.filter_by(order_id=order_id).all()
        assert case.driver_id == driver_id
        cases[driver_id] = case.id
        assert alert_case_opened.run(case.id) is True
        decided = decide(client, admin_headers, case.id, "not_company_stock")
        assert decided.status_code == 200, decided.get_json()

    pushed = [args for name, args, _kwargs in enqueued if name == PUSH]
    told = [aziz] if back_as is not None else []
    assert [(chat, event, payload["case_id"]) for chat, event, payload in pushed] == [
        (int(driver.telegram_id), event, cases[driver.id])
        for driver in told + [bobur]
        for event in ("case_opened", "case_decided")
    ]
    assert len(slack) == 2  # the office still hears of both cases


def test_an_empty_day_posts_nothing(client, db, van_stock_clock, slack, manager_headers, pump):
    van_stock_clock.set_local(2026, 11, 10, 10, 0)
    _created(receipt(client, manager_headers, pump.id, 5))
    _created(office_count(client, manager_headers, None, [(pump, 5)]))
    van_stock_clock.set_local(2026, 11, 20, 9, 0)

    assert daily_digest.run() == 0
    assert slack == []


def test_no_accessory_at_all_posts_nothing(db, van_stock_clock, slack):
    assert daily_digest.run() == 0
    assert integrity_check.run() == 0
    assert slack == []


def _statements(app):
    """Count the SQL statements run inside the `with` block."""
    seen = []

    class _Counter:
        def __enter__(self):
            event.listen(_db.engine, "before_cursor_execute", self._count)
            return seen

        def __exit__(self, *exc):
            event.remove(_db.engine, "before_cursor_execute", self._count)

        @staticmethod
        def _count(conn, cursor, statement, *args):
            seen.append(statement)

    return _Counter()


def _a_busy_world(db, clock, n, start):
    """SETUP ONLY, `n` of everything a digest lists that scales: vans holding units never counted with an open case,
    accessories at "Alert at" and over-promised, old pending transfers, and yesterday's receipts and loads."""
    for i in range(start, start + n):
        clock.set_local(2026, 11, 10, 10, 0)
        product = make_accessory(db, name=f"Accessory {i}", price=10000)
        product.min_stock_level = 100
        van_i = make_van(db, f"Van {i}", f"01X{i:03d}AA")
        driver = trip_driver(db, f"Driver {i}", telegram_id=str(920000000 + i))
        receiver = trip_driver(db, f"Receiver {i}", telegram_id=str(930000000 + i))
        _trip_at(db, clock, driver, van_i)
        order_with_lines(db, trip_customer(db), [(product, 50)])
        open_case(db, van_i, product)
        pending_transfer(db, van_i, driver, receiver)
        clock.set_local(2026, 11, 19, 10, 0)
        put_on_van(db, van_i, product, 2)


def test_the_digest_runs_a_fixed_number_of_statements(app, db, van_stock_clock, slack):
    _a_busy_world(db, van_stock_clock, 1, 0)
    van_stock_clock.set_local(2026, 11, 20, 9, 0)
    with _statements(app) as one:
        lines_one = daily_digest.run()
    _a_busy_world(db, van_stock_clock, 3, 1)
    van_stock_clock.set_local(2026, 11, 20, 9, 0)
    with _statements(app) as four:
        lines_four = daily_digest.run()

    assert lines_four > lines_one
    assert len(four) == len(one), (len(one), len(four))


# --------------------------------------------------------------------------- #
# The integrity check
# --------------------------------------------------------------------------- #


def _every_row():
    """Every van-stock row and every product's stock figure, read fresh."""
    _db.session.expire_all()
    models = (StockHolding, StockMovement, StockCase, StockTransfer, StockCount, StockLoad)
    rows = {
        model.__tablename__: [
            tuple(getattr(row, column.key) for column in model.__table__.columns)
            for row in model.query.order_by(model.id)
        ]
        for model in models
    }
    rows["products"] = [(p.id, p.stock_quantity) for p in Product.query.order_by(Product.id)]
    return rows


def test_the_integrity_check_reports_drift_and_fixes_nothing(
    client,
    app,
    db,
    monkeypatch,
    van_stock_clock,
    slack,
    enqueued,
    aziz,
    bobur,
    van,
    other,
    pump,
    handle,
    manager_headers,
):
    monkeypatch.setenv("FLASK_ENV", "testing")
    trip_on_van(db, aziz, van, status="closed")
    trip_on_van(db, bobur, other, status="closed")
    _created(receipt(client, manager_headers, pump.id, 5))
    count = _created(office_count(client, manager_headers, van, [(handle, 0), (pump, 0)]))
    _created(load(client, manager_headers, van.id, count["id"], [(pump, 3)]))
    _created(_send(client, app, aziz, bobur, [(pump, 1)]))  # one in transit
    _created(office_count(client, manager_headers, None, [(handle, 0), (pump, 1)]))  # one short: in a case
    assert integrity_check.run() == 0
    assert slack == []

    # Two stray writes no route makes: a balance raised by hand, and a found left unplaced.
    StockHolding.query.filter_by(place=StockPlace.WAREHOUSE.value, product_id=pump.id).one().quantity += 1
    from business_app.services.inventory_service import InventoryService
    from business_app.services.van_stock.ledger import StockLedger
    from shared.enums import StockMovementType

    InventoryService.lock_product_rows([handle.id])
    StockLedger.move(
        handle.id,
        1,
        StockMovementType.FOUND,
        from_place=StockPlace.OUTSIDE,
        to_place=StockPlace.UNPLACED,
        actor_user_id=None,
    )
    db.session.commit()
    van_stock_clock.set_local(2026, 11, 20, 3, 30)
    before = _every_row()

    assert integrity_check.run() == 2

    assert _every_row() == before
    assert slack == [
        (
            (
                "🧮 *Van stock integrity check* — 2 product(s) drift; nothing was changed\n"
                "🧮 Integrity drift: Ko'tarish dastagi — the log says 1, the places hold 0, 1 unplaced\n"
                "🧮 Integrity drift: Qo'l nasosi — the log says 5, the places hold 6\n"
                "Time: 2026-11-20 03:30:00 +0500 | Env: testing\n"
                f"Action: {ADMIN_SITE}/delivery/van-stock",
            ),
            {},
        )
    ]
