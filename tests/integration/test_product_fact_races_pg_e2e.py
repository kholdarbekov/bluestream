"""REAL POSTGRES: a product's facts and the writes that judge them never both land (lock audit L8; spec
docs/superpowers/specs/2026-12-03-lock-hardening-design.md §2.8).

An admin product save that turns `cash_only` on, or moves the product into Accessories, refuses while the product is
on a live subscription, a contract's bank-transfer price or prepayment line (`ProductService._fact_change_blocker`,
409 PRODUCT_FACT_CHANGE_BLOCKED). The other side judges the product too: a contract price save refuses a bank price
for a cash-only product (CONTRACT_BANK_PRICE_CASH_ONLY) and never ticks prepayment for one; a subscription item write
refuses a product that is not subscribable (SUBSCRIPTION_PRODUCT_NOT_SUBSCRIBABLE). Each read the other's facts
unlocked, and the price row's or item's foreign-key check takes only FOR KEY SHARE on the product, which never meets
the save: both passed, and a cash-only product kept a bank price, a prepayment line or a live subscription.

The pairing: the save takes the product row FOR NO KEY UPDATE before its blockers; the contract save and every item
write hold their products FOR SHARE (`ProductService.hold_product_facts`) before they read them. Whichever comes second
waits and reads what the first committed, and is refused with the refusal it always had.

The price switch locks products, then the plans holding them; an item writer holds its plan, then its products. So the
switch now locks the plans first (`SubscriptionService.lock_live_plans_for_products`): Subscription -> products
everywhere, and the switch and an admin's item add at the switch instant serialize on the plan.

The interleaving is forced with `_double_tap` (test_bottle_transfer_races_pg_e2e.py): the first side is held right
after the read its lock protects, the second must be seen waiting, and the database's deadlock counter must not move
(`no_new_deadlocks`). Every write goes through the route the admin page or the website calls, with the body it sends;
the switch runs as its beat task runs it. Celery publishing (`enqueued`) is the only thing faked.
"""

import threading
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from business_app.models.corporate import CorporateContractProductPrice
from business_app.models.delivery import DeliveryTimeSlot
from business_app.models.product import Product, ProductCategory
from business_app.models.subscription import Subscription, SubscriptionItem
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.services.order_service import OrderService
from business_app.services.price_change import switch
from business_app.services.product_service import ProductService
from business_app.services.subscription_service import SubscriptionService
from business_app.utils.local_windows import local_date
from business_app.utils.timezone_utils import get_utc_now
from shared.enums import (
    DeliveryStatus,
    PaymentMethod,
    ProductCategoryKind,
    SubscriptionStatus,
    UserRole,
    UserType,
)
from tests.integration.contract_pricing_factory import make_contract, make_workplace
from tests.integration.pg_race_harness import LOCK_WAIT_BOUND_S
from tests.integration.price_change_builders import make_price_change
from tests.integration.reorder_reminder_builders import home_address
from tests.integration.test_admin_product_accessory_rules import _subscription
from tests.integration.test_bottle_lock_order_pg_e2e import _cash_delivered, _drivers_trip, _stop, _water
from tests.integration.test_bottle_transfer_races_pg_e2e import _admin_bearer, _bearer, _double_tap
from tests.integration.test_collection_delivery_lock_order_pg_e2e import _tables_waited_on
from tests.integration.test_customer_cancel_races_pg import _finish, _lock_waiters, _thread, _user
from tests.integration.test_order_death_lock_order_pg_e2e import _error_code, _in_order, _redis
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

PRODUCTS = "/api/v1/admin/products"
CONTRACT_PRICES = "/api/v1/admin/corporate/contracts/{}/prices"
ADMIN_SUBSCRIPTIONS = "/api/v1/admin/subscriptions"
ADMIN_ITEMS = ADMIN_SUBSCRIPTIONS + "/{}/items"
SUBSCRIPTION = "/api/v1/subscriptions/{}"
ITEMS = SUBSCRIPTION + "/items"


# --------------------------------------------------------------------------- #
# The world (ids only cross into the request threads)
# --------------------------------------------------------------------------- #


def _product(pg_db, name, *, size="5L", price=Decimal("9000.00"), category=None):
    """A water product: not returnable, not on the trip, card and cash alike (`cash_only` false), stock 0 (so a move
    into Accessories is refused only by its facts)."""
    if category is None:
        category = ProductCategory(name=f"Water {uuid.uuid4().hex[:6]}", is_active=True)
        pg_db.session.add(category)
        pg_db.session.flush()
    product = Product(
        name=name,
        category_id=category.id,
        size=size,
        base_price=price,
        stock_quantity=0,
        is_active=True,
        cash_only=False,
    )
    pg_db.session.add(product)
    pg_db.session.commit()
    return product


def _accessories(pg_db):
    category = ProductCategory(name="Aksessuarlar", kind=ProductCategoryKind.ACCESSORY.value, is_active=True)
    pg_db.session.add(category)
    pg_db.session.commit()
    return category


def _admin(pg_db):
    return _user(pg_db, "+998901291009", role=UserRole.ADMIN, user_type=UserType.STAFF)


def _form_row(pg_app, headers, product_id):
    """The Products page's edit modal: the listing's row, which the modal echoes back on Save."""
    listing = pg_app.test_client().get(PRODUCTS, headers=headers)
    assert listing.status_code == 200, listing.get_data(as_text=True)
    return next(item for item in listing.get_json()["data"]["items"] if item["id"] == product_id)


def _saves_product(headers, product_id, body):
    return lambda client: client.put(f"{PRODUCTS}/{product_id}", json=body, headers=headers)


def _contract_page_rows(contract_id):
    """The contract's saved price rows as the Prices form holds them (`handlePricesSubmit`, CorporateContracts.js)."""
    return [
        {
            "product_id": row.product_id,
            "business_account_unit_price": (
                None if row.business_account_unit_price is None else float(row.business_account_unit_price)
            ),
            "cash_unit_price": None if row.cash_unit_price is None else float(row.cash_unit_price),
            "is_prepayment_eligible": row.is_prepayment_eligible,
            "is_active": row.is_active,
            "notes": row.notes or "",
        }
        for row in CorporateContractProductPrice.query.filter_by(contract_id=contract_id).order_by("id")
    ]


def _saves_contract_prices(headers, contract_id, rows):
    body = {"prices": rows}
    return lambda client: client.put(CONTRACT_PRICES.format(contract_id), json=body, headers=headers)


def _contract_without(pg_db, other_product):
    """Contract K of a workplace, whose one row is another product's (so P has none yet)."""
    workplace, _address = make_workplace(pg_db)
    contract, _row = make_contract(pg_db, workplace, other_product)
    return contract.id


def _row_of(contract_id, product_id):
    return CorporateContractProductPrice.query.filter_by(contract_id=contract_id, product_id=product_id).first()


def _slot(pg_db):
    row = DeliveryTimeSlot(
        name="Morning", start_time="10:00", end_time="12:00", is_active=True, available_days=[0, 1, 2, 3, 4, 5, 6]
    )
    pg_db.session.add(row)
    pg_db.session.commit()
    return row


def _admin_creates_subscription(headers, body):
    return lambda client: client.post(ADMIN_SUBSCRIPTIONS, json=body, headers=headers)


def _live_items_of(product_id):
    live = {SubscriptionStatus.ACTIVE, SubscriptionStatus.PAUSED, SubscriptionStatus.TRIAL}
    return (
        SubscriptionItem.query.join(Subscription, Subscription.id == SubscriptionItem.subscription_id)
        .filter(SubscriptionItem.product_id == product_id, Subscription.status.in_(live))
        .count()
    )


def _assert_fact_change_refused(status, body, reason):
    assert (status, _error_code(body)) == (409, "PRODUCT_FACT_CHANGE_BLOCKED"), body
    assert body["details"]["reason"] == reason, body


# --------------------------------------------------------------------------- #
# cash_only turned on vs a contract's bank-transfer price
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["product_save", "contract_save"])
def test_a_cash_only_flip_and_a_contract_bank_price_never_both_land(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """The office ticks "Cash only" on water P while a colleague gives contract K a bank-transfer price for P. Whichever
    comes second waits on P's row and is refused for what the first saved: never a cash-only product with a bank
    price."""
    admin = _admin(pg_db)
    headers = _admin_bearer(admin)
    water = _product(pg_db, "Water 5 L")
    water_id = water.id
    contract_id = _contract_without(pg_db, _product(pg_db, "Water 10 L", size="10L"))
    form = {**_form_row(pg_app, headers, water_id), "cash_only": True}
    rows = _contract_page_rows(contract_id) + [
        {
            "product_id": water_id,
            "business_account_unit_price": 15000,
            "cash_unit_price": 14000,
            "is_prepayment_eligible": False,
            "is_active": True,
            "notes": "",
        }
    ]
    pg_db.session.rollback()
    taps = {
        "product_save": _saves_product(headers, water_id, form),
        "contract_save": _saves_contract_prices(headers, contract_id, rows),
    }
    second = "contract_save" if first == "product_save" else "product_save"
    held = {
        # The save has read every blocker (none yet), before it writes.
        "product_save": dict(owner=ProductService, held_method="_fact_change_blocker"),
        # The contract save has passed its cash-only check and written P's row, before its flush.
        "contract_save": dict(owner=CorporateContractService, held_method="_validate_contract_price_overlaps"),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("product_save", "contract_save"),
    )

    (save_status, save_body), (contract_status, contract_body) = answers["product_save"], answers["contract_save"]
    pg_db.session.expire_all()
    product, row = pg_db.session.get(Product, water_id), _row_of(contract_id, water_id)
    if first == "product_save":
        assert save_status == 200, save_body
        assert (contract_status, _error_code(contract_body)) == (400, "CONTRACT_BANK_PRICE_CASH_ONLY"), contract_body
        assert contract_body["data"]["details"] == {"product_id": water_id}
        assert (product.cash_only, row) == (True, None)
    else:
        assert contract_status == 200, contract_body
        _assert_fact_change_refused(save_status, save_body, "contract_bank_price")
        assert product.cash_only is False
        assert row.business_account_unit_price == Decimal("15000.00")
    assert not (product.cash_only and row is not None and row.business_account_unit_price is not None)


# --------------------------------------------------------------------------- #
# cash_only turned on vs a new subscription
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["product_save", "subscription_create"])
def test_a_cash_only_flip_and_a_new_subscription_never_both_land(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """The office ticks "Cash only" on water P while an operator creates Aziza's weekly subscription of 2 x P on the
    Subscriptions page. Whichever comes second waits on P's row and is refused: never a cash-only product on a live
    subscription."""
    admin = _admin(pg_db)
    headers = _admin_bearer(admin)
    water_id = _product(pg_db, "Water 5 L").id
    customer = _user(pg_db, "+998901291002", role=UserRole.CUSTOMER, user_type=UserType.INDIVIDUAL)
    customer_id = customer.id
    # What the page's create form submits (buildSubscriptionPayload, isEdit false;
    # tests/integration/test_admin_ui_subscription_payloads.py `_create_body`).
    subscription_body = {
        "user_id": customer_id,
        "name": "Weekly Water",
        "description": None,
        "frequency": "weekly",
        "delivery_day_of_week": 3,
        "delivery_day_of_month": None,
        "delivery_time_slot_id": _slot(pg_db).id,
        "delivery_address_id": home_address(pg_db, customer).id,
        "payment_method": "cash",
        "auto_renew": True,
        "discount_percentage": 0,
        "loyalty_points_multiplier": None,
        "items": [{"product_id": water_id, "quantity": 2}],
    }
    form = {**_form_row(pg_app, headers, water_id), "cash_only": True}
    pg_db.session.rollback()
    taps = {
        "product_save": _saves_product(headers, water_id, form),
        "subscription_create": _admin_creates_subscription(headers, subscription_body),
    }
    second = "subscription_create" if first == "product_save" else "product_save"
    held = {
        "product_save": dict(owner=ProductService, held_method="_fact_change_blocker"),
        # The create has judged P subscribable, before it writes the plan.
        "subscription_create": dict(owner=SubscriptionService, held_method="_ensure_subscribable"),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("product_save", "subscription_create"),
    )

    (save_status, save_body), (create_status, create_body) = answers["product_save"], answers["subscription_create"]
    pg_db.session.expire_all()
    cash_only, on_plans = pg_db.session.get(Product, water_id).cash_only, _live_items_of(water_id)
    if first == "product_save":
        assert save_status == 200, save_body
        assert (create_status, _error_code(create_body)) == (400, "SUBSCRIPTION_PRODUCT_NOT_SUBSCRIBABLE"), create_body
        assert (cash_only, on_plans, Subscription.query.filter_by(user_id=customer_id).count()) == (True, 0, 0)
    else:
        assert create_status == 201, create_body
        _assert_fact_change_refused(save_status, save_body, "live_subscription")
        assert (cash_only, on_plans) == (False, 1)
    assert not (cash_only and on_plans)


# --------------------------------------------------------------------------- #
# A move into Accessories vs a contract's prepayment line
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["product_save", "contract_save"])
def test_entering_accessories_and_a_prepayment_line_never_both_land(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """The office moves P (stock 0) into Accessories, cash only, while a colleague lists P on contract K paid from its
    prepayment, at the catalogue bank price. Behind the move the contract keeps P's line off prepayment (the rule for a
    cash-only product); behind the contract the move is refused. Never an accessory on a prepayment line."""
    admin = _admin(pg_db)
    headers = _admin_bearer(admin)
    water_id = _product(pg_db, "Water 5 L").id
    accessories_id = _accessories(pg_db).id
    contract_id = _contract_without(pg_db, _product(pg_db, "Water 10 L", size="10L"))
    # The modal's row moved to Accessories, cash only, its try-out box unticked (an accessory is never a try-out).
    form = {
        **_form_row(pg_app, headers, water_id),
        "category_id": accessories_id,
        "cash_only": True,
        "is_tryout_eligible": False,
    }
    rows = _contract_page_rows(contract_id) + [
        {
            "product_id": water_id,
            "business_account_unit_price": None,
            "cash_unit_price": 14000,
            "is_prepayment_eligible": True,
            "is_active": True,
            "notes": "",
        }
    ]
    pg_db.session.rollback()
    taps = {
        "product_save": _saves_product(headers, water_id, form),
        "contract_save": _saves_contract_prices(headers, contract_id, rows),
    }
    second = "contract_save" if first == "product_save" else "product_save"
    held = {
        "product_save": dict(owner=ProductService, held_method="_fact_change_blocker"),
        "contract_save": dict(owner=CorporateContractService, held_method="_validate_contract_price_overlaps"),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("product_save", "contract_save"),
    )

    (save_status, save_body), (contract_status, contract_body) = answers["product_save"], answers["contract_save"]
    pg_db.session.expire_all()
    product, row = pg_db.session.get(Product, water_id), _row_of(contract_id, water_id)
    assert contract_status == 200, contract_body
    if first == "product_save":
        assert save_status == 200, save_body
        assert (product.is_accessory, product.cash_only) == (True, True)
        assert (row.business_account_unit_price, row.is_prepayment_eligible) == (None, False)
    else:
        _assert_fact_change_refused(save_status, save_body, "contract_prepayment_line")
        assert (product.is_accessory, product.cash_only) == (False, False)
        assert row.is_prepayment_eligible is True
    assert not (product.is_accessory and row.is_prepayment_eligible)


# --------------------------------------------------------------------------- #
# The price switch vs an admin's item add (Review Focus 4)
# --------------------------------------------------------------------------- #


def _switch_runs(price_change_id, now):
    """The beat task's run of one due change (`apply_due_price_changes` -> `_apply_one`), answered in the shape
    `_double_tap`'s threads read."""

    def runs(_client):
        applied = switch._apply_one(price_change_id, now)
        return SimpleNamespace(status_code=200, get_json=lambda: applied._asdict() if applied else None)

    return runs


@pytest.mark.parametrize("first", ["switch", "item_add"])
def test_the_price_switch_and_an_admin_item_add_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """An announced change moves 18.9 L (15 000 -> 17 000) and 10 L (11 000 -> 12 500) tonight; Aziza's live plan holds
    one 18.9 L. At the switch instant an operator adds one 10 L to her plan. The switch locks the plans holding its
    products before the products, and the add holds the plan before the 10 L: whichever comes second waits on the plan.
    Both finish, and the plan ends at the new prices (the added line too), repriced once."""
    admin = _admin(pg_db)
    headers = _admin_bearer(admin)
    category = ProductCategory(name="Price change water", is_active=True)
    pg_db.session.add(category)
    pg_db.session.flush()
    big = _product(pg_db, "Water 18.9 L", size="19L", price=Decimal("15000.00"), category=category)
    small = _product(pg_db, "Water 10 L", size="10L", price=Decimal("11000.00"), category=category)
    big_id, small_id = big.id, small.id
    customer = _user(pg_db, "+998901291012", role=UserRole.CUSTOMER, user_type=UserType.INDIVIDUAL)
    plan_id = _subscription(pg_db, customer, big, SubscriptionStatus.ACTIVE).id
    today = local_date()
    price_change = make_price_change(
        pg_db,
        [(big, Decimal("17000.00"), 2, None), (small, Decimal("12500.00"), 3, None)],
        created_by=admin,
        announce_on=today - timedelta(days=28),
        change_on=today,
        announcement_started_at=datetime.now(UTC) - timedelta(days=28),
    )
    pg_db.session.commit()
    change_id = price_change.id
    now = get_utc_now()
    assert price_change.effective_at <= now
    pg_db.session.rollback()
    taps = {
        "switch": _switch_runs(change_id, now),
        "item_add": lambda client: client.post(
            ADMIN_ITEMS.format(plan_id), json={"product_id": small_id, "quantity": 1}, headers=headers
        ),
    }
    second = "item_add" if first == "switch" else "switch"
    held = {
        # The switch has locked its products (and, now, the plans holding them first), before it reprices the plans.
        "switch": dict(owner=switch, held_method="build_courtesy_list"),
        # The add holds the plan (and, now, the 10 L) and has judged the 10 L subscribable, before it writes the line.
        "item_add": dict(owner=SubscriptionService, held_method="_ensure_subscribable"),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("switch", "item_add"),
    )

    (_, applied), (add_status, add_body) = answers["switch"], answers["item_add"]
    assert applied is not None and applied["subscriptions_refreshed"] == 1, applied
    assert add_status == 201, add_body
    pg_db.session.expire_all()
    plan = pg_db.session.get(Subscription, plan_id)
    lines = sorted((item.product_id, item.unit_price, item.total_price) for item in plan.subscription_items)
    assert lines == sorted(
        [
            (big_id, Decimal("17000.00"), Decimal("17000.00")),
            (small_id, Decimal("12500.00"), Decimal("12500.00")),
        ]
    )
    assert plan.billing_amount == Decimal("29500.00")
    assert (pg_db.session.get(Product, big_id).base_price, pg_db.session.get(Product, small_id).base_price) == (
        Decimal("17000.00"),
        Decimal("12500.00"),
    )
    if first == "switch":
        # The add read the 10 L after the switch committed: its line was priced new, never repriced.
        assert add_body["data"]["item"]["unit_price"] == 12500.0
    else:
        assert add_body["data"]["item"]["unit_price"] == 11000.0


# --------------------------------------------------------------------------- #
# Two items saves listing two products in opposite orders, behind a Delivered (Review Focus 5)
# --------------------------------------------------------------------------- #


def _state(client, subscription_id, headers):
    """The `expected_state` the website's screen is drawn from (`allowed_actions.expected_state`)."""
    resp = client.get(SUBSCRIPTION.format(subscription_id), headers=headers)
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["data"]["subscription"]["allowed_actions"]["expected_state"]


def _saves_items(subscription_id, headers, product_ids, expected_state):
    """The website's Items save bar: the whole list, one bottle of each, with the token its screen showed."""
    body = {"items": [{"product_id": pid, "quantity": 1} for pid in product_ids], "expected_state": expected_state}
    return lambda client: client.put(ITEMS.format(subscription_id), json=body, headers=headers)


def test_two_item_saves_listing_products_in_opposite_order_and_a_delivered_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued  # noqa: F811 -- `enqueued` is the fixture
):
    """Dilshod taps Delivered at a cash door with 2 bottles of P1, holding P1's row. Meanwhile Aziza saves her plan as
    [P2, P1] and Bobur saves his as [P1, P2]. Each save holds both products in one ascending statement, so both queue
    on P1 behind the Delivered, holding nothing of the other's: no deadlock, and both saves land."""
    _redis()
    driver, trip = _drivers_trip(pg_db, "+998901291021", delivered=0)
    p1 = _water(pg_db)
    p1_id = p1.id
    p2_id = _product(pg_db, "Water 10 L", size="10L").id
    stop_id = _stop(
        pg_db,
        p1,
        _user(pg_db, "+998901291022", role=UserRole.CUSTOMER, user_type=UserType.INDIVIDUAL),
        bottles=2,
        status=DeliveryStatus.ARRIVED,
        driver=driver,
        trip=trip,
        payment_method=PaymentMethod.CASH,
    ).id
    aziza = _user(pg_db, "+998901291023", role=UserRole.CUSTOMER, user_type=UserType.INDIVIDUAL)
    bobur = _user(pg_db, "+998901291024", role=UserRole.CUSTOMER, user_type=UserType.INDIVIDUAL)
    p2 = pg_db.session.get(Product, p2_id)
    aziza_plan, bobur_plan = _subscription(pg_db, aziza, p1, SubscriptionStatus.ACTIVE).id, _subscription(
        pg_db, bobur, p2, SubscriptionStatus.ACTIVE
    ).id
    aziza_headers, bobur_headers = _bearer(aziza), _bearer(bobur)
    reader = pg_app.test_client()
    saves = {
        "aziza": _saves_items(aziza_plan, aziza_headers, [p2_id, p1_id], _state(reader, aziza_plan, aziza_headers)),
        "bobur": _saves_items(bobur_plan, bobur_headers, [p1_id, p2_id], _state(reader, bobur_plan, bobur_headers)),
    }
    pg_db.session.rollback()

    delivered_holds, release_the_delivered = threading.Event(), threading.Event()
    original = OrderService.lock_for_delivered

    def held(order_id):
        order = original(order_id)
        if threading.current_thread().name == "delivered" and not delivered_holds.is_set():
            delivered_holds.set()
            assert release_the_delivered.wait(timeout=3 * LOCK_WAIT_BOUND_S), "the test never released the Delivered"
        return order

    monkeypatch.setattr(OrderService, "lock_for_delivered", staticmethod(held))
    answers, errors = {}, []
    delivered = _thread(
        "delivered", pg_app, _cash_delivered(driver, stop_id, 30000), answers, errors, finally_set=delivered_holds
    )
    savers = [_thread(name, pg_app, call, answers, errors) for name, call in saves.items()]
    delivered.start()
    started = [delivered]
    try:
        assert delivered_holds.wait(timeout=LOCK_WAIT_BOUND_S), "the Delivered never reached its hold point"
        assert errors == [], errors
        for saver in savers:
            saver.start()
            started.append(saver)
        deadline = datetime.now(UTC) + timedelta(seconds=LOCK_WAIT_BOUND_S)
        while _lock_waiters(pg_db) < 2 and datetime.now(UTC) < deadline:
            threading.Event().wait(0.05)
        assert _lock_waiters(pg_db) == 2, "both saves must be seen waiting on the Delivered"
        assert _tables_waited_on(pg_db) == ["products"]
        assert all(saver.is_alive() for saver in savers)
    finally:
        release_the_delivered.set()
        _finish(*started)

    assert errors == [], errors
    assert answers["delivered"][0] == 200, answers["delivered"]
    assert answers["aziza"][0] == 200, answers["aziza"]
    assert answers["bobur"][0] == 200, answers["bobur"]
    pg_db.session.expire_all()
    for plan_id in (aziza_plan, bobur_plan):
        plan = pg_db.session.get(Subscription, plan_id)
        assert sorted((item.product_id, item.quantity) for item in plan.subscription_items) == [(p1_id, 1), (p2_id, 1)]
