"""The money rules of a basket with accessories (spec 2026-11-18 §6.7, §6.8).

* The loyalty tier discount is taken off every paid line, accessories included (owner rule 2026-12-23;
  `LoyaltyService.tier_discount_basis`); every quote and charge passes that basis, and the channel rule of
  2026-10-23 still decides whether it applies at all (a phone order never gets it).
* A sales agent's accessory line earns no commission unless the plan has its own schedule for that product; the
  new-outlet bonus thresholds count the accessory's money [C8].
* A free-product reward cannot name an accessory (REWARD_PRODUCT_NOT_ELIGIBLE), and a product a live reward names
  cannot become one (PRODUCT_NAMED_BY_REWARD) [C22].
* A contract's bank-transfer price for a cash-only product is refused (CONTRACT_BANK_PRICE_CASH_ONLY); its cash price
  is kept and the line is never prepayment eligible.
* A try-out never carries an accessory: the item check reads `Product.tryout_eligible`.

Driven through the routes the clients call, with the bodies they send. Setup-only rows are marked.
"""

from datetime import date
from decimal import Decimal

import pytest

from business_app.models.corporate import CorporateContractProductPrice
from business_app.models.loyalty import LoyaltyReward
from business_app.models.order import Order
from business_app.models.product import Product, ProductCategory
from business_app.models.sales_pay import SalesPayLedgerLine, SalesPayOutletCheck
from shared.enums import ProductCategoryKind
from tests.integration._van_stock_helpers import (  # noqa: F401  (`pump` is a fixture)
    make_accessory,
    make_van,
    pump,
    put_on_van,
    receipt,
    trip_on_van,
)
from tests.integration.contract_pricing_factory import admin_headers, make_contract, make_workplace
from tests.integration.price_courtesy_builders import person
from tests.integration.sales_pay_builders import (  # noqa: F401  (`water` is a fixture)
    _driver,
    approved_outlet,
    grocery_store,
    local_at,
    make_order,
    move_clock,
    pay_route,
    pay_world,
    start_pay,
    sync_agent,
    tier,
    utc_at,
    version_payload,
    water,
)
from tests.integration.test_sales_pay_tiers_api import a8, placed_and_paid, sync_now
from tests.integration.tier_discount_factory import seed_program, seed_tier
from tests.unit.test_outlet_dedupe import PIN

pytestmark = pytest.mark.integration

ORDERS = "/api/v1/orders/"
QUOTE = "/api/v1/orders/cart/estimate"
WEB_QUOTE = "/api/v1/cart/estimate"
PHONE_QUOTE = "/api/v1/staff/operator/users/{}/order-estimate"
REWARDS = "/api/v1/admin/loyalty/rewards"
PRODUCTS = "/api/v1/admin/products"
CONTRACT_PRICES = "/api/v1/admin/corporate/contracts/{}/prices"
TRYOUTS = "/api/v1/admin/tryouts"

WATER_PRICE = Decimal("20000.00")
TIER_RATE = Decimal("5")  # seeded here; no assertion reads a DB-resident rate


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


def _lines(lines):
    return [{"product_id": product.id, "quantity": quantity} for product, quantity in lines]


def _code(response):
    """A refusal's code, wherever its route's envelope carries it (top level, or `data.error_code`)."""
    body = response.get_json() or {}
    return body.get("error_code") or (body.get("data") or {}).get("error_code")


# --- The tier discount basis ----------------------------------------------------------------------------------------


@pytest.fixture
def gold(app, db):
    """A verified customer holding a tier whose live rate is TIER_RATE."""
    seed_tier(db, seed_program(db), name="Gold", rate=TIER_RATE)
    return person(app, db, "+998935550401")


@pytest.fixture
def bottle(db, sample_product):
    sample_product.base_price = WATER_PRICE
    db.session.commit()
    return sample_product


@pytest.fixture
def stocked_pump(client, pump, manager_claim_headers):
    assert receipt(client, manager_claim_headers, pump.id, 10).status_code == 201
    return pump


def _bot_quote(client, customer, lines, method=None):
    """The bot's quote (`estimate_cart`): the picker sends no method, the confirm screen sends the chosen one."""
    body = {"items": _lines(lines), "delivery_address_id": customer.address.id}
    if method is not None:
        body.update(payment_method=method, reward_id=None)
    response = client.post(QUOTE, json=body, headers=customer.headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["pricing"]


def _web_quote(client, customer, lines, method):
    """checkout.js's quote (`POST /api/v1/cart/estimate`)."""
    body = {"cart_items": _lines(lines), "delivery_address_id": customer.address.id, "payment_method": method}
    response = client.post(WEB_QUOTE, json=body, headers=customer.headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["estimate"]["pricing"]


def _bot_order(client, customer, lines):
    """The customer bot's confirm (`telegram_bot/handlers/orders.py`): cash, source telegram, the cart's lines."""
    body = {
        "delivery_address_id": customer.address.id,
        "payment_method": "cash",
        "source": "telegram",
        "items": _lines(lines),
    }
    response = client.post(ORDERS, json=body, headers=customer.headers)
    assert response.status_code == 201, response.get_json()
    return Order.query.get(response.get_json()["data"]["order"]["id"])


def _phone_quote(client, operator_headers, customer, lines):
    """The operator bot's quote on the cash rail (`staff_bot/handlers/operator/create_order.py`)."""
    response = client.post(
        PHONE_QUOTE.format(customer.user.id),
        json={"items": _lines(lines), "payment_method": "cash"},
        headers=operator_headers,
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


def test_the_tier_discount_applies_to_water_and_accessories(
    client, db, gold, bottle, stocked_pump, operator_auth_headers
):
    """Gold at TIER_RATE: water 2 x 20 000 + a pump at 60 000. The discount is taken off the whole 100 000, and the
    bot's quote, the website's quote and `POST /orders` agree on it. A pump-only basket is discounted too, so the cash
    button carries its "−N%". A phone order never carries the tier (owner rule 2026-10-23), water only or not."""
    water_and_pump = [(bottle, 2), (stocked_pump, 1)]
    water_only = [(bottle, 2)]
    pump_only = [(stocked_pump, 1)]
    on_both, on_water, on_pump = Decimal("5000.00"), Decimal("2000.00"), Decimal("3000.00")

    picker = _bot_quote(client, gold, water_and_pump)
    assert (picker["cod_savings"], picker["tier_discount_percentage"], picker["tier_name"]) == (
        float(on_both),
        float(TIER_RATE),
        "Gold",
    )
    bot_cash = _bot_quote(client, gold, water_and_pump, "cash")
    web_cash = _web_quote(client, gold, water_and_pump, "cash")
    assert bot_cash["items_subtotal"] == 100000.0
    assert bot_cash["tier_discount"] == web_cash["tier_discount"] == float(on_both)

    placed = _bot_order(client, gold, water_and_pump)
    assert placed.tier_discount == on_both
    assert placed.total_amount == Decimal(str(bot_cash["final_total"]))

    # Water only: quoted and charged alike.
    water_cash = _bot_quote(client, gold, water_only, "cash")
    assert water_cash["tier_discount"] == float(on_water)
    assert _bot_order(client, gold, water_only).tier_discount == on_water

    # A pump-only basket: discounted like any other, so the picker's cash button carries its "−N%".
    pump_picker = _bot_quote(client, gold, pump_only)
    assert (pump_picker["cod_savings"], pump_picker["tier_discount_percentage"], pump_picker["tier_name"]) == (
        float(on_pump),
        float(TIER_RATE),
        "Gold",
    )
    pump_cash = _bot_quote(client, gold, pump_only, "cash")
    assert pump_cash["tier_discount"] == float(on_pump)
    pump_order = _bot_order(client, gold, pump_only)
    assert pump_order.tier_discount == on_pump
    assert pump_order.total_amount == Decimal(str(pump_cash["final_total"]))

    # The operator's quote for the same Gold customer: no tier, water only or with the pump.
    assert _phone_quote(client, operator_auth_headers, gold, water_only)["tier_discount"] == 0.0
    assert _phone_quote(client, operator_auth_headers, gold, water_and_pump)["tier_discount"] == 0.0


# --- Sales-agent commission and the new-outlet bonus ---------------------------------------------------------------


@pytest.fixture
def world(app, db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user):
    """`pay_world`: October 2026, 19 L at 1 500 a unit on its own schedule, every other product at 3 % by default."""
    return pay_world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user)


def _pumps_on_the_builders_van(db, product, n=5):
    """SETUP ONLY: the builders' driver answers for a van holding `n` pumps, so the office's Delivered books them."""
    vehicle = make_van(db, name="Labo", plate="01B777CC")
    trip_on_van(db, _driver(db), vehicle, status="closed")
    put_on_van(db, vehicle, product, n)


def _commission_by_product(world):
    move_clock(world, local_at(2026, 10, 20))
    sync_now(world, "2026-10")
    commission = a8(world, "2026-10")["summary"]["commission"]
    return commission, {row["product_id"]: row for row in commission["products"]}


def test_a_pump_earns_no_commission_without_its_own_schedule(db, world, pump):
    """A water + pump agent order, delivered and paid: 10 x 1 500 = 15 000 on the water. The pump would earn 3 % of
    60 000 = 1 800 on the default schedule; an accessory without a schedule of its own earns 0."""
    _pumps_on_the_builders_van(db, pump)

    placed_and_paid(world, [(world.products.water, 10), (pump, 1)], date(2026, 10, 5), name="Shop P")
    commission, products = _commission_by_product(world)

    assert products[world.products.water.id]["total"] == 15000.0
    assert (products[pump.id]["units"], products[pump.id]["total"]) == (1, 0.0)
    assert commission["gross"] == 15000.0


def test_a_pump_with_its_own_schedule_earns_it(db, world, pump):
    """The plan gives the pump its own schedule (2 000 a unit): it earns that, not 0."""
    _pumps_on_the_builders_van(db, pump)
    version = version_payload("2026-10", world.products.water.id)
    version["rates"].append({"product_id": pump.id, "tiers": [tier(1, "per_unit", 2000)]})
    pay_route(world, "POST", f"/plans/{world.plan['id']}/versions", version, status=201)

    placed_and_paid(world, [(world.products.water, 10), (pump, 1)], date(2026, 10, 5), name="Shop P")
    commission, products = _commission_by_product(world)

    assert (products[pump.id]["total"], products[pump.id]["uses_default_tiers"]) == (2000.0, False)
    assert commission["gross"] == 17000.0


def test_a_pump_counts_for_the_new_outlet_bonus(
    client, db, admin_user, admin_claim_headers, operator_user, sales_agent_user, water, pump
):
    """[C8]. Plan "Standard": 2 orders with a combined 300 000. Two orders of 10 x 10 000 water + a 60 000 pump on two
    days: 320 000 with the pumps (the bonus lands), 200 000 without them (it would not)."""
    _pumps_on_the_builders_van(db, pump)
    start_pay(client, admin_user, admin_claim_headers, sales_agent_user)
    customer = grocery_store(db, "+998901239401", "Pump market")
    outlet = approved_outlet(
        db, agent=sales_agent_user, operator=operator_user, customer=customer, onboarded_at=utc_at(2026, 10, 3), pin=PIN
    )
    orders = [
        make_order(
            db,
            customer=customer,
            lines=[(water, 10), (pump, 1)],
            source="telegram",
            outlet=outlet,
            delivered_at=utc_at(2026, 10, day),
            paid_at=utc_at(2026, 10, day),
        )
        for day in (20, 21)
    ]
    assert [order.total_amount for order in orders] == [Decimal("160000.00")] * 2

    sync_agent(sales_agent_user, utc_at(2026, 10, 22))

    check = SalesPayOutletCheck.query.filter_by(outlet_id=outlet.id).one()
    [line] = SalesPayLedgerLine.query.filter_by(kind="new_outlet_bonus", outlet_id=outlet.id).all()
    assert check.status == "qualified" and check.ledger_line_id == line.id
    assert line.snapshot["rule_met"] == "orders_with_total"


# --- Rewards ---------------------------------------------------------------------------------------------------------


def _reward_body(product, **extra):
    """The admin Rewards page's form (`LoyaltyRewards.js`): every field it holds, dates as ISO strings or null."""
    return {
        "reward_type": "free_product",
        "name": "Free item",
        "points_cost": 500,
        "free_product_id": product.id,
        "free_product_quantity": 1,
        "is_active": True,
        "valid_from": None,
        "valid_until": None,
        **extra,
    }


def _reward(db, program, product, *, is_active=True):
    """SETUP ONLY: a free-product reward naming `product`."""
    reward = LoyaltyReward(
        program_id=program.id,
        name="Free item",
        reward_type="free_product",
        points_cost=500,
        free_product_id=product.id,
        free_product_quantity=1,
        is_active=is_active,
    )
    db.session.add(reward)
    db.session.commit()
    return reward


def test_a_reward_cannot_name_an_accessory(client, db, admin_claim_headers, sample_product, pump):
    program = seed_program(db)

    created = client.post(REWARDS, json=_reward_body(pump, program_id=program.id), headers=admin_claim_headers)
    assert (created.status_code, _code(created)) == (400, "REWARD_PRODUCT_NOT_ELIGIBLE"), created.get_json()
    assert LoyaltyReward.query.filter_by(free_product_id=pump.id).count() == 0

    # Water is a reward as before.
    water_reward = client.post(
        REWARDS, json=_reward_body(sample_product, program_id=program.id), headers=admin_claim_headers
    )
    assert water_reward.status_code == 201, water_reward.get_json()
    reward_id = water_reward.get_json()["data"]["reward"]["id"]

    # The edit form sends the whole form: pointing the reward at the pump is refused, and nothing changes.
    moved = client.put(
        f"{REWARDS}/{reward_id}", json=_reward_body(pump, program_id=program.id), headers=admin_claim_headers
    )
    assert (moved.status_code, _code(moved)) == (400, "REWARD_PRODUCT_NOT_ELIGIBLE"), moved.get_json()
    db.session.expire_all()
    assert db.session.get(LoyaltyReward, reward_id).free_product_id == sample_product.id

    # An old, switched-off reward that names an accessory cannot be switched back on.
    legacy = _reward(db, program, pump, is_active=False)
    revived = client.put(f"{REWARDS}/{legacy.id}", json={"is_active": True}, headers=admin_claim_headers)
    assert (revived.status_code, _code(revived)) == (400, "REWARD_PRODUCT_NOT_ELIGIBLE"), revived.get_json()
    db.session.expire_all()
    assert db.session.get(LoyaltyReward, legacy.id).is_active is False


def test_a_reward_naming_a_non_numeric_product_id_is_a_400_not_a_500(client, db, admin_claim_headers, sample_product):
    """The accessory check reads the named product; an id that is no number is the form's mistake, said as a 400
    validation error on create and on edit, never a crash."""
    program = seed_program(db)
    body = {**_reward_body(sample_product, program_id=program.id), "free_product_id": "abc"}

    created = client.post(REWARDS, json=body, headers=admin_claim_headers)
    assert created.status_code == 400, created.get_json()
    assert LoyaltyReward.query.count() == 0

    reward = _reward(db, program, sample_product)
    edited = client.put(f"{REWARDS}/{reward.id}", json={"free_product_id": "abc"}, headers=admin_claim_headers)
    assert edited.status_code == 400, edited.get_json()
    db.session.expire_all()
    assert db.session.get(LoyaltyReward, reward.id).free_product_id == sample_product.id


def test_a_product_a_live_reward_names_cannot_become_an_accessory(client, db, admin_claim_headers, sample_category):
    program = seed_program(db)
    handle = Product(
        name="Dastak", category_id=sample_category.id, size="5L", base_price=Decimal("9000.00"), stock_quantity=0
    )
    db.session.add(handle)
    db.session.commit()
    accessories = ProductCategory(name="Aksessuarlar", kind=ProductCategoryKind.ACCESSORY.value, is_active=True)
    db.session.add(accessories)
    db.session.commit()
    live = _reward(db, program, handle)
    body = {"category_id": accessories.id, "cash_only": True}

    refused = client.put(f"{PRODUCTS}/{handle.id}", json=body, headers=admin_claim_headers)
    assert (refused.status_code, refused.get_json()["error_code"]) == (
        409,
        "PRODUCT_NAMED_BY_REWARD",
    ), refused.get_json()
    db.session.expire_all()
    assert db.session.get(Product, handle.id).category_id == sample_category.id

    # Once the reward is switched off, the move saves.
    db.session.get(LoyaltyReward, live.id).is_active = False
    db.session.commit()
    saved = client.put(f"{PRODUCTS}/{handle.id}", json=body, headers=admin_claim_headers)
    assert saved.status_code == 200, saved.get_json()


# --- Contracts -------------------------------------------------------------------------------------------------------


def test_a_contract_bank_price_for_a_cash_only_product_is_refused(app, db, admin_user, sample_product, pump):
    user, _address = make_workplace(db)
    contract, _row = make_contract(db, user, sample_product)

    def put_prices(entry):
        return app.test_client().put(
            CONTRACT_PRICES.format(contract.id), json={"prices": [entry]}, headers=admin_headers(app, admin_user)
        )

    entry = {
        "product_id": pump.id,
        "business_account_unit_price": 50000,
        "cash_unit_price": 55000,
        "is_prepayment_eligible": True,
        "is_active": True,
        "notes": "",
    }
    refused = put_prices(entry)
    assert (refused.status_code, _code(refused)) == (400, "CONTRACT_BANK_PRICE_CASH_ONLY"), refused.get_json()
    assert CorporateContractProductPrice.query.filter_by(contract_id=contract.id, product_id=pump.id).count() == 0

    saved = put_prices({**entry, "business_account_unit_price": None, "cash_unit_price": 200})
    assert saved.status_code == 200, saved.get_json()
    [row] = saved.get_json()["data"]["prices"]
    assert (row["cash_unit_price"], row["business_account_unit_price"], row["is_prepayment_eligible"]) == (
        200.0,
        None,
        False,
    )


# --- Try-outs --------------------------------------------------------------------------------------------------------


def test_a_tryout_with_a_pump_is_refused(client, db, admin_claim_headers):
    """SETUP ONLY: a pump whose column still says try-out (the product save would refuse it); the item check reads
    `Product.tryout_eligible`, which an accessory never is."""
    legacy_pump = make_accessory(db, name="Nasos", tryout=True)

    response = client.post(
        TRYOUTS,
        json={
            "trial_contact": {"first_name": "Trial", "phone": "+998901112244"},
            "address": {"full_address": "Chilonzor 15", "latitude": 41.2995, "longitude": 69.2401},
            "items": [{"product_id": legacy_pump.id, "quantity": 1}],
        },
        headers=admin_claim_headers,
    )

    assert (response.status_code, _code(response)) == (400, "TRYOUT_PRODUCT_UNAVAILABLE"), response.get_json()
