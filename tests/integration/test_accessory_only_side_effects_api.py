"""An accessory-only order has none of water's side effects (spec 2026-11-18 §6.3, §6.8, §6.28).

A pump bought on its own binds to no bottle trip and offers no "Order again"; it does not move the reorder-reminder
clock (in any of its three readers), does not count for the price-change courtesy and does not pay the referral
bonus. "Your usual" and "Order again" copy only water (`OrderService.reorderable_lines`, the paid non-accessory
lines). Subscriptions are water only: every item path refuses a product that is not `is_subscribable` (W6) with the
seeded perk-toned sentence, and the pickers never offer one. `reorder_candidate` and the inactive-customers report
still read every delivered order.

Driven through the routes and jobs the clients and the beat run, with their bodies. Only the bot webhook, Telegram
and Celery publishing are replaced. Setup-only rows are marked.
"""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import create_autospec, patch

import pytest
from sqlalchemy import select

from business_app.models.delivery import Delivery, DeliveryStatusHistory
from business_app.models.loyalty import LoyaltyProgram, ReferralProgram
from business_app.models.order import Order, OrderItem
from business_app.models.product import Product, ProductCategory
from business_app.models.subscription import SubscriptionItem
from business_app.models.user import User
from business_app.services import notification_service
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.loyalty_service import LoyaltyService
from business_app.services.order_service import OrderService
from business_app.services.reorder_reminders.facts import load_customers
from business_app.tasks.loyalty_tasks import process_pending_referral_rewards
from business_app.tasks.notification_tasks import send_delivery_update_task
from business_app.utils.bot_webhook import trigger_bot_webhook
from business_app.utils.timezone_utils import get_utc_now
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared.enums import DeliveryStatus, SubscriptionStatus
from tests.integration._van_stock_helpers import delivered_with_lines, make_accessory
from tests.integration.price_change_builders import make_admin
from tests.integration.price_courtesy_builders import announced_change, entry_of, person, switch
from tests.integration.price_courtesy_builders import water as courtesy_water
from tests.integration.reorder_reminder_builders import (  # noqa: F401  (`sends_fixture`, `store_fixture` are fixtures)
    FakeRedis,
    WEEKLY,
    add_order_lines,
    at,
    customer_headers,
    day,
    delivered_order,
    live_order,
    make_customer,
    make_product,
    only_lapse,
    place,
    run_engine,
    seed_translations,
    sends_fixture,
    store_fixture,
    subscription,
)

pytestmark = pytest.mark.integration

NOT_SUBSCRIBABLE_KEY = "api.subscriptions.error.product_not_subscribable"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


@pytest.fixture
def water(db, sample_category):
    return make_product(db, sample_category, "Water 19L")


@pytest.fixture
def pump(db):
    return make_accessory(db)


# --- The one "holds water" rule and its SQL twin ----------------------------------------------------------------


def test_order_holds_water_and_its_sql_twin_agree_and_so_do_the_reorderable_lines(store):
    """`order_holds_water` (Python) and `order_holds_water_clause` (SQL) answer the same on every shape of order, on
    SQLite and on Postgres; so do `reorderable_lines` and `reorderable_line_clause`. Only an order whose every line is
    an accessory holds no water; a free reward water line is water on the truck."""
    category = ProductCategory(name="Suv", is_active=True)
    store.session.add(category)
    store.session.commit()
    h2o = make_product(store, category, "Water 19L")
    hand_pump = make_accessory(store)
    ali = make_customer(store)
    shapes = {
        "water_only": ([(h2o, 2)], ()),
        "pump_only": ([(hand_pump, 1)], ()),
        "water_and_pump": ([(h2o, 2), (hand_pump, 1)], ()),
        "reward_only_water": ((), [(h2o, 1)]),
        "pump_and_a_free_water": ([(hand_pump, 1)], [(h2o, 1)]),
        "no_lines": ((), ()),
    }
    orders = {
        name: add_order_lines(store, delivered_order(store, ali, at(-1)), lines, reward_lines=rewards)
        for name, (lines, rewards) in shapes.items()
    }
    ids = [order.id for order in orders.values()]

    python = {name: OrderService.order_holds_water(order) for name, order in orders.items()}
    in_sql = set(
        store.session.execute(select(Order.id).where(Order.id.in_(ids), OrderService.order_holds_water_clause()))
        .scalars()
        .all()
    )

    assert python == {
        "water_only": True,
        "pump_only": False,
        "water_and_pump": True,
        "reward_only_water": True,
        "pump_and_a_free_water": True,
        "no_lines": True,
    }
    assert {name for name, order in orders.items() if order.id in in_sql} == {n for n, v in python.items() if v}

    python_lines = {line.id for order in orders.values() for line in OrderService.reorderable_lines(order)}
    sql_lines = set(
        store.session.execute(
            select(OrderItem.id).where(OrderItem.order_id.in_(ids), OrderService.reorderable_line_clause())
        )
        .scalars()
        .all()
    )
    assert python_lines == sql_lines
    assert {(line.order_id, line.product_id) for line in OrderItem.query.filter(OrderItem.id.in_(sql_lines))} == {
        (orders["water_only"].id, h2o.id),
        (orders["water_and_pump"].id, h2o.id),
    }


# --- The delivered summary and the order screen -----------------------------------------------------------------


@pytest.fixture
def bot_post(monkeypatch):
    """The HTTP hop to the customer bot, with `trigger_bot_webhook`'s own signature; the idempotency claim on a
    FakeRedis."""
    fake = create_autospec(trigger_bot_webhook, return_value={"success": True, "message": "Notification sent"})
    monkeypatch.setattr(notification_service, "trigger_bot_webhook", fake)
    monkeypatch.setattr(notification_service, "redis_client", FakeRedis())
    return fake


def _deliver_and_dispatch(db, order):
    """The DELIVERED delivery-history row every delivered path commits, then the task it enqueues."""
    delivery = Delivery(
        order_id=order.id,
        status=DeliveryStatus.DELIVERED,
        scheduled_date=get_utc_now(),
        scheduled_time_slot="09:00-12:00",
    )
    db.session.add(delivery)
    db.session.flush()
    history = DeliveryStatusHistory(
        delivery_id=delivery.id,
        old_status=DeliveryStatus.ARRIVED,
        new_status=DeliveryStatus.DELIVERED,
        changed_at=get_utc_now(),
    )
    db.session.add(history)
    db.session.commit()
    return send_delivery_update_task.run(history.id)


def _summary(order, user, reorder_order_id):
    # No returnable product and no ledger row: every bottle figure is "0".
    return {
        "order_id": order.id,
        "order_number": order.order_number,
        "telegram_id": int(user.telegram_id),
        "bottles_delivered": "0",
        "bottles_collected": "0",
        "balance": "0",
        "reorder_order_id": reorder_order_id,
    }


def _reorder_action(app, client, user, order):
    response = client.get(f"/api/v1/orders/{order.id}", headers=customer_headers(app, user))
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["order"]["customer_actions"]["reorder"]["allowed"]


def test_an_accessory_only_order_binds_nothing_and_offers_no_order_again(app, client, db, bot_post, water, pump):
    alice = make_customer(db, telegram=True)
    # SETUP ONLY: two delivered orders, a pump on its own and a pump with water.
    pump_only = delivered_with_lines(db, alice, at(-2), [(pump, 1)])
    with_water = delivered_with_lines(db, alice, at(-1), [(water, 2), (pump, 1)])

    # No bottle-trip unit, so the assignment binds it to no trip (`delivery_assignment_service`).
    assert BottleTrackingService().trip_units_for_order(pump_only).any is False

    assert _deliver_and_dispatch(db, pump_only) == {"success": True, "dispatched": True, "order_id": pump_only.id}
    assert _deliver_and_dispatch(db, with_water) == {"success": True, "dispatched": True, "order_id": with_water.id}
    assert [c.args for c in bot_post.call_args_list] == [
        ("/internal/delivery-completed", _summary(pump_only, alice, None)),
        ("/internal/delivery-completed", _summary(with_water, alice, with_water.id)),
    ]
    # The order screens' Reorder follows the same rule.
    assert _reorder_action(app, client, alice, pump_only) is False
    assert _reorder_action(app, client, alice, with_water) is True


# --- The reorder-reminder clock -----------------------------------------------------------------------------------


def test_it_does_not_move_the_reminder_clock_in_any_of_the_three_readers(
    client, db, sends, admin_claim_headers, water, pump
):
    """A weekly water customer whose newest delivery is a pump: the lapse opens on day 11 on the day-0 water order,
    as it would without the pump (own deliveries, `delivery_cadence`). A pump a neighbour took to the shared office
    is not the place's supply either (`place_supply_by_customer`), nor the neighbour's last delivery there on the
    staff worklist (`worklist._last_place_deliveries`); and a customer who only ever bought a pump is no reminder
    customer at all (`facts._seed_user_ids`)."""
    ali = make_customer(db, telegram=True, first_name="Ali")
    weekly = [delivered_with_lines(db, ali, at(n), [(water, 2)]) for n in WEEKLY]
    pump_at_home = delivered_with_lines(db, ali, at(3), [(pump, 1)])
    bobur = make_customer(db, first_name="Bobur")
    office = place(db, ali, bobur)
    bobur_water = delivered_with_lines(db, bobur, at(-10), [(water, 2)], address=office[bobur.id])
    delivered_with_lines(db, bobur, at(4), [(pump, 1)], address=office[bobur.id])
    pumpy = make_customer(db, telegram=True, first_name="Pumpy")
    delivered_with_lines(db, pumpy, at(-5), [(pump, 1)])

    customers = {customer.key: customer for customer in load_customers(today=day(10))}
    ali_facts = customers[f"u:{ali.id}"]
    assert [order_id for order_id, _ in ali_facts.own_deliveries] == [o.id for o in reversed(weekly)]
    assert ali_facts.supply == (weekly[-1].id, at(0))
    assert f"u:{pumpy.id}" not in customers
    assert pump_at_home.id not in {order_id for c in customers.values() for order_id, _ in c.own_deliveries}

    assert run_engine(10).opened == 0
    run_engine(11)
    episode = only_lapse(weekly[-1])
    assert (episode.user_id, episode.status, episode.due_on) == (ali.id, "open", day(11))

    response = client.get(
        "/api/v1/admin/reorder-reminders/episodes",
        query_string={"tab": "reminding"},
        headers=admin_claim_headers,
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    [row] = [item for item in response.get_json()["data"]["items"] if item["episode_id"] == episode.id]
    [office_block] = row["places"]
    assert office_block["members"] == [
        {
            "user_id": bobur.id,
            "name": "Bobur Test",
            "phone": bobur.phone,
            "last_delivery_at": _instant(bobur_water),
        }
    ]


def _instant(order):
    """The published instant of `order`'s delivery (its DELIVERED history row), as the worklist prints it."""
    from business_app.utils.order_timing import delivered_instants_by_order

    return delivered_instants_by_order([order.id])[order.id].isoformat()


# --- The price-change courtesy ------------------------------------------------------------------------------------


def test_it_does_not_count_for_the_price_change_courtesy(app, db, sample_product, pump):
    """A pump delivered before the announcement does not put a person on the list; a pump-only order placed during
    the notice does not take a water customer off it."""
    product = courtesy_water(db, sample_product)
    only_a_pump = person(app, db, "+998901515101")
    pump_before = delivered_order(db, only_a_pump.user, get_utc_now() - timedelta(days=40), address=only_a_pump.address)
    add_order_lines(db, pump_before, [(pump, 1)])
    regular = person(app, db, "+998901515102")
    water_before = delivered_order(db, regular.user, get_utc_now() - timedelta(days=40), address=regular.address)
    add_order_lines(db, water_before, [(product, 4)])
    pump_in_notice = live_order(db, regular.user, get_utc_now() - timedelta(days=10), address=regular.address)
    add_order_lines(db, pump_in_notice, [(pump, 1)])

    announced_change(db, product, make_admin(db))
    switch(db)

    assert entry_of(db, only_a_pump.user) is None
    assert entry_of(db, regular.user) is not None


# --- The referral bonus -------------------------------------------------------------------------------------------


def test_a_pump_only_first_order_pays_no_referral_and_a_later_water_order_does(
    db, signed_bot_post, monkeypatch, water, pump
):
    monkeypatch.setattr(LoyaltyService, "_send_points_notification", lambda *a, **k: None)
    db.session.add(
        LoyaltyProgram(
            name="Default",
            description="d",
            is_active=True,
            is_default=True,
            uzs_per_point=250,
            signup_bonus=0,
            referral_bonus=50,
            birthday_bonus=25,
        )
    )
    db.session.commit()
    referrer = make_customer(db, first_name="Referrer")
    code = LoyaltyService().get_user_referral_code(referrer.id)
    # The bot's deep link: t.me/<bot>?start=ref_CODE forwards the code to telegram-register.
    registered = signed_bot_post(
        "/api/v1/auth/telegram-register",
        {"telegram_id": 778899281, "first_name": "New", "language_code": "uz", "referral_code": code},
    )
    assert registered.status_code == 201, registered.get_json()
    referee = User.query.filter_by(telegram_id="778899281").one()

    pump_order = delivered_with_lines(db, referee, get_utc_now() - timedelta(days=3), [(pump, 1)], paid=True)
    assert process_pending_referral_rewards()["processed_count"] == 0
    referral = ReferralProgram.query.filter_by(referee_id=referee.id).one()
    assert (referral.status, referral.first_order_id) == ("pending", None)
    points_before = LoyaltyService().get_available_points(referrer.id)

    water_order = delivered_with_lines(db, referee, get_utc_now() - timedelta(days=1), [(water, 2)], paid=True)
    assert process_pending_referral_rewards()["processed_count"] == 1

    db.session.expire_all()
    referral = db.session.get(ReferralProgram, referral.id)
    assert (referral.status, referral.first_order_id) == ("completed", water_order.id)
    assert pump_order.id != water_order.id
    assert LoyaltyService().get_available_points(referrer.id) == points_before + 50


# --- "Your usual", "Order again", the repeat and the reminder's lines ---------------------------------------------


def test_your_usual_and_order_again_leave_accessories_out(app, client, db, water, pump):
    ali = make_customer(db, telegram=True)
    headers = customer_headers(app, ali)
    recent = get_utc_now() - timedelta(days=10)
    # SETUP ONLY: the pump is what Ali bought most often; the newest order has water and a pump.
    for n in range(3):
        delivered_with_lines(db, ali, recent - timedelta(days=n + 1), [(pump, 1)])
    with_water = delivered_with_lines(db, ali, recent, [(water, 3), (pump, 1)])
    pump_only = delivered_with_lines(db, ali, recent - timedelta(days=5), [(pump, 1)])

    # The bot's "⭐ Your usual" (limit=1) and the website's list.
    usual = client.get("/api/v1/orders/quick-reorder", query_string={"limit": 1}, headers=headers)
    assert usual.status_code == 200, usual.get_json()
    assert [
        (s["product_id"], s["suggested_quantity"]) for s in usual.get_json()["data"]["quick_reorder_suggestions"]
    ] == [(water.id, 3)]
    listed = client.get("/api/v1/orders/quick-reorder", headers=headers)
    assert pump.id not in {s["product_id"] for s in listed.get_json()["data"]["quick_reorder_suggestions"]}

    # "🔁 Repeat last" reads reorder-info: the newest delivered order, its water only.
    info = client.get("/api/v1/orders/reorder-info", headers=headers)
    assert info.status_code == 200, info.get_json()
    candidate = info.get_json()["data"]["candidate"]
    assert (candidate["order_id"], [(i["product_id"], i["quantity"]) for i in candidate["items"]]) == (
        with_water.id,
        [(water.id, 3)],
    )

    # "Order again" fills the cart with the water only; a pump-only order is refused before the cart is touched.
    filled = client.post(f"/api/v1/cart/fill-from-order/{with_water.id}", headers=headers)
    assert filled.status_code == 200, filled.get_json()
    assert filled.get_json()["data"] == {"added": [{"product_id": water.id, "quantity": 3}], "dropped": []}
    refused = client.post(f"/api/v1/cart/fill-from-order/{pump_only.id}", headers=headers)
    assert refused.status_code == 409, refused.get_json()
    cart = client.get("/api/v1/cart/", headers=headers).get_json()["data"]["cart"]
    assert [(line["product_id"], line["quantity"]) for line in cart["cart_items"]] == [(water.id, 3)]


# --- Reorder candidate and the inactive-customers report keep every delivered order ------------------------------


def test_reorder_candidate_still_reads_every_delivered_order(app, client, db, water, pump, admin_claim_headers):
    """The candidate walks every delivered order, newest first, and takes the first one with water to copy: the
    pump-only one is read and passed over, not hidden. The inactive-customers report counts the pump's delivery."""
    ali = make_customer(db, first_name="Ali")
    water_order = delivered_with_lines(db, ali, get_utc_now() - timedelta(days=40), [(water, 2)])
    pump_order = delivered_with_lines(db, ali, get_utc_now() - timedelta(days=35), [(pump, 1)])

    info = client.get("/api/v1/orders/reorder-info", headers=customer_headers(app, ali))
    assert info.get_json()["data"]["candidate"]["order_id"] == water_order.id

    report = client.get(
        "/api/v1/admin/analytics/inactive-customers",
        query_string={"days_since": 30, "per_page": 100},
        headers=admin_claim_headers,
    )
    assert report.status_code == 200, report.get_data(as_text=True)
    [row] = [r for r in _report_rows(report.get_json()) if r["user_id"] == ali.id]
    assert (row["last_order_date"], row["total_orders"]) == (_instant(pump_order), 2)


def _report_rows(body):
    return body["data"]["items"]


# --- Subscriptions are water only (W6) ---------------------------------------------------------------------------


@pytest.fixture
def _no_external_io():
    """Celery publish and customer notifications are external I/O."""
    with patch("business_app.tasks.subscription_tasks.create_subscription_delivery_task.delay"), patch(
        "business_app.api.subscriptions.get_notification_service"
    ):
        yield


def _create_body(address, lines):
    """The body the Telegram bot posts (telegram_bot/handlers/subscriptions.py)."""
    return {
        "name": "Subscription - Weekly",
        "frequency": "weekly",
        "delivery_address_id": address.id,
        "payment_method": "cash",
        "items": [{"product_id": product.id, "quantity": quantity} for product, quantity in lines],
        "auto_renew": True,
        "delivery_time_slot_id": None,
    }


def _admin_create_body(user, address, lines):
    """The admin Subscriptions page's create (admin_ui/src/pages/Subscriptions.js)."""
    return {
        "user_id": user.id,
        "name": "Weekly Water",
        "frequency": "monthly",
        "delivery_address_id": address.id,
        "payment_method": "cash",
        "items": [{"product_id": product.id, "quantity": quantity} for product, quantity in lines],
    }


def _refusal_text(body):
    """The sentence a refusal shows: the customer routes' `message`; the admin routes' validation envelope keeps it as
    the one entry of `errors` (its `message` is the generic "Validation failed")."""
    if body.get("errors"):
        [text] = body["errors"]
        return text
    return body["message"]


def test_a_subscription_cannot_hold_a_pump(
    app, client, db, _no_external_io, sample_user, user_address, auth_headers, admin_claim_headers, water, pump
):
    seed_translations(db, [NOT_SUBSCRIBABLE_KEY])
    seeded = set(BACKEND_TRANSLATIONS[NOT_SUBSCRIBABLE_KEY].values())
    cash_water = Product(
        name="Cash Water 19L",
        category_id=water.category_id,
        size="19L",
        base_price=Decimal("15000.00"),
        stock_quantity=100,
        is_active=True,
        cash_only=True,
    )
    db.session.add(cash_water)
    db.session.commit()

    created = client.post("/api/v1/subscriptions/", json=_create_body(user_address, [(water, 2)]), headers=auth_headers)
    assert created.status_code == 201, created.get_json()
    sub_id = created.get_json()["data"]["subscription"]["id"]
    shown = client.get(f"/api/v1/subscriptions/{sub_id}", headers=auth_headers)
    expected_state = shown.get_json()["data"]["subscription"]["allowed_actions"]["expected_state"]
    water_item = SubscriptionItem.query.filter_by(subscription_id=sub_id).one()

    with_pump = [{"product_id": water.id, "quantity": 2}, {"product_id": pump.id, "quantity": 1}]
    paths = {
        "customer_create": client.post(
            "/api/v1/subscriptions/", json=_create_body(user_address, [(pump, 1)]), headers=auth_headers
        ),
        "customer_create_cash_only_water": client.post(
            "/api/v1/subscriptions/", json=_create_body(user_address, [(cash_water, 2)]), headers=auth_headers
        ),
        "customer_preview": client.post(
            "/api/v1/subscriptions/preview",
            json={"frequency": "weekly", "items": [{"product_id": pump.id, "quantity": 1}]},
            headers=auth_headers,
        ),
        "customer_items_save": client.put(
            f"/api/v1/subscriptions/{sub_id}/items",
            json={"items": with_pump, "expected_state": expected_state},
            headers=auth_headers,
        ),
        "customer_items_preview": client.post(
            f"/api/v1/subscriptions/{sub_id}/preview", json={"items": with_pump}, headers=auth_headers
        ),
        "admin_create": client.post(
            "/api/v1/admin/subscriptions",
            json=_admin_create_body(sample_user, user_address, [(pump, 1)]),
            headers=admin_claim_headers,
        ),
        "admin_add_item": client.post(
            f"/api/v1/admin/subscriptions/{sub_id}/items",
            json={"product_id": pump.id, "quantity": 1},
            headers=admin_claim_headers,
        ),
    }
    # The admin's quantity edit of a pump line a legacy plan still holds. SETUP ONLY: that line, saved as a row
    # before subscriptions were water only.
    legacy = SubscriptionItem(
        subscription_id=sub_id, product_id=pump.id, quantity=1, unit_price=pump.base_price, total_price=pump.base_price
    )
    db.session.add(legacy)
    db.session.commit()
    paths["admin_update_item"] = client.put(
        f"/api/v1/admin/subscriptions/{sub_id}/items/{legacy.id}", json={"quantity": 2}, headers=admin_claim_headers
    )

    for name, response in paths.items():
        assert response.status_code == 400, (name, response.get_json())
        message = _refusal_text(response.get_json())
        assert message in seeded, (name, message)
        assert "cash" not in message.lower() and "naqd" not in message.lower(), (name, message)
    db.session.expire_all()
    assert sorted(
        (item.product_id, item.quantity) for item in SubscriptionItem.query.filter_by(subscription_id=sub_id)
    ) == sorted([(water.id, 2), (pump.id, 1)])
    assert db.session.get(SubscriptionItem, water_item.id).quantity == 2

    # Every picker (the website's builder, /my-subscriptions and the bot) offers water only.
    picker = client.get("/api/v1/subscriptions/products", headers=auth_headers)
    assert picker.status_code == 200, picker.get_json()
    offered = {item["id"] for item in picker.get_json()["data"]["items"]}
    assert water.id in offered and pump.id not in offered and cash_water.id not in offered


def test_cash_only_on_is_refused_while_the_product_is_on_a_paused_subscription(client, db, admin_claim_headers, water):
    """The fact-change guard counts every subscription that can bill again without being recreated: a paused one
    resumes. A cancelled one cannot, so it does not block."""
    paused_plan = subscription(db, make_customer(db), status=SubscriptionStatus.PAUSED)
    db.session.add(
        SubscriptionItem(
            subscription_id=paused_plan.id,
            product_id=water.id,
            quantity=2,
            unit_price=water.base_price,
            total_price=water.base_price * 2,
        )
    )
    db.session.commit()

    refused = client.put(f"/api/v1/admin/products/{water.id}", json={"cash_only": True}, headers=admin_claim_headers)
    assert refused.status_code == 409, refused.get_data(as_text=True)
    assert (refused.get_json()["error_code"], refused.get_json()["details"]["reason"]) == (
        "PRODUCT_FACT_CHANGE_BLOCKED",
        "live_subscription",
    )
    db.session.expire_all()
    assert db.session.get(Product, water.id).cash_only is False

    paused_plan.status = SubscriptionStatus.CANCELLED
    db.session.commit()
    saved = client.put(f"/api/v1/admin/products/{water.id}", json={"cash_only": True}, headers=admin_claim_headers)
    assert saved.status_code == 200, saved.get_data(as_text=True)
