"""The admin product save refuses what an accessory cannot be (spec 2026-11-18 §6.1, §6.8, §6.19).

Driven through the routes the Products and Product categories pages call: `POST /api/v1/admin/products`,
`PUT /api/v1/admin/products/<id>` and `POST|PUT /api/v1/admin/categories`, with an admin role-claim token and the
bodies the forms send. Every refusal judges the product as it will be saved (category, returnability, the trip
setting and `cash_only` together), and every refusal leaves the row as it was.
"""

from decimal import Decimal

import pytest

from business_app.models.corporate import CorporateContractStatus
from business_app.models.product import Product, ProductCategory, ProductFiscalProfile
from business_app.models.subscription import Subscription, SubscriptionItem
from shared.enums import (
    OrderStatus,
    PaymentMethod,
    ProductCategoryKind,
    SubscriptionFrequency,
    SubscriptionStatus,
)
from tests.integration._van_stock_helpers import make_accessory
from tests.integration.contract_pricing_factory import BANK as CONTRACT_BANK, make_contract, make_workplace
from tests.integration.price_change_builders import make_admin, make_price_change
from tests.integration.reorder_reminder_builders import (
    add_order_lines,
    home_address,
    live_order,
    make_customer,
    at,
    _utc,
)

pytestmark = pytest.mark.integration

PRODUCTS = "/api/v1/admin/products"
CATEGORIES = "/api/v1/admin/categories"


def _accessory_category(db, name="Aksessuarlar"):
    category = ProductCategory(name=name, kind=ProductCategoryKind.ACCESSORY.value, is_active=True)
    db.session.add(category)
    db.session.commit()
    return category


def _water(db, sample_category, *, stock=0, **fields):
    product = Product(
        name="Water 5 L",
        category_id=sample_category.id,
        size="5L",
        base_price=Decimal("9000.00"),
        stock_quantity=stock,
        is_active=True,
        **fields,
    )
    db.session.add(product)
    db.session.commit()
    return product


def _stored(db, product_id):
    db.session.expire_all()
    return db.session.get(Product, product_id)


def _assert_refused(response, status, code):
    assert response.status_code == status, response.get_data(as_text=True)
    assert response.get_json()["error_code"] == code


def _row(client, headers, product_id):
    listing = client.get(PRODUCTS, headers=headers)
    assert listing.status_code == 200, listing.get_data(as_text=True)
    return next(item for item in listing.get_json()["data"]["items"] if item["id"] == product_id)


def _subscription(db, user, product, status):
    plan = Subscription(
        subscription_number=f"ACC-SUB-{user.id}-{product.id}",
        user_id=user.id,
        status=status,
        name="Standard",
        frequency=SubscriptionFrequency.WEEKLY,
        billing_amount=Decimal("50000.00"),
        next_delivery_date=_utc(at(7)).date(),
        delivery_address_id=home_address(db, user).id,
        payment_method=PaymentMethod.CARD,
        start_date=_utc(at(-30)),
    )
    db.session.add(plan)
    db.session.flush()
    db.session.add(
        SubscriptionItem(
            subscription_id=plan.id,
            product_id=product.id,
            quantity=1,
            unit_price=Decimal("9000.00"),
            total_price=Decimal("9000.00"),
        )
    )
    db.session.commit()
    return plan


def _open_order(db, product, payment_method):
    user = make_customer(db)
    order = live_order(db, user, at(-1), status=OrderStatus.CONFIRMED)
    order.payment_method = payment_method
    db.session.commit()
    add_order_lines(db, order, [(product, 1)])
    return order


# --- Moving a product into Accessories ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["category", "category_by_id_string", "category_id"])
def test_moving_a_stocked_product_into_accessories_is_refused(client, db, admin_claim_headers, sample_product, field):
    """By name, by id and by `category_id` the one rule answers: the stock is not 0, so 409 PRODUCT_STOCK_NOT_ZERO."""
    accessories = _accessory_category(db)
    body = {
        "category": {"category": accessories.name},
        "category_by_id_string": {"category": str(accessories.id)},
        "category_id": {"category_id": accessories.id},
    }[field]

    r = client.put(f"{PRODUCTS}/{sample_product.id}", json=body, headers=admin_claim_headers)

    _assert_refused(r, 409, "PRODUCT_STOCK_NOT_ZERO")
    assert _stored(db, sample_product.id).category_id == sample_product.category_id


def test_moving_a_product_with_a_line_on_an_open_order_into_accessories_is_refused(
    client, db, admin_claim_headers, sample_category
):
    product = _water(db, sample_category, stock=0)
    _open_order(db, product, PaymentMethod.CASH)
    accessories = _accessory_category(db)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"category_id": accessories.id}, headers=admin_claim_headers)

    _assert_refused(r, 409, "PRODUCT_STOCK_NOT_ZERO")


def test_moving_an_unstocked_product_into_accessories_saves(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category, stock=0)
    accessories = _accessory_category(db)

    r = client.put(
        f"{PRODUCTS}/{product.id}", json={"category": accessories.name, "cash_only": True}, headers=admin_claim_headers
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _stored(db, product.id).category_id == accessories.id


# --- What an accessory cannot be -------------------------------------------------------------------------------------


def test_an_accessory_cannot_track_returnable_bottles(client, db, admin_claim_headers):
    pump = make_accessory(db)

    r = client.put(
        f"{PRODUCTS}/{pump.id}",
        json={"tracks_returnable_bottles": True, "returnable_bottles_per_unit": 1},
        headers=admin_claim_headers,
    )

    _assert_refused(r, 400, "PRODUCT_ACCESSORY_RETURNABLE")
    assert _stored(db, pump.id).tracks_returnable_bottles is False


def test_an_accessory_cannot_be_counted_on_the_trip(client, db, admin_claim_headers):
    pump = make_accessory(db)

    r = client.put(f"{PRODUCTS}/{pump.id}", json={"counted_on_bottle_trip": True}, headers=admin_claim_headers)

    _assert_refused(r, 400, "PRODUCT_COUNTED_TWICE")
    assert _stored(db, pump.id).counted_on_bottle_trip is False


def test_a_counted_product_cannot_be_moved_into_accessories(client, db, admin_claim_headers, sample_category):
    counted = _water(db, sample_category, stock=0, counted_on_bottle_trip=True)
    accessories = _accessory_category(db)

    r = client.put(f"{PRODUCTS}/{counted.id}", json={"category_id": accessories.id}, headers=admin_claim_headers)

    _assert_refused(r, 400, "PRODUCT_COUNTED_TWICE")
    assert _stored(db, counted.id).category_id == sample_category.id


def test_a_returnable_product_cannot_be_moved_into_accessories(client, db, admin_claim_headers, sample_category):
    bottle = _water(db, sample_category, stock=0, tracks_returnable_bottles=True, returnable_bottles_per_unit=1)
    accessories = _accessory_category(db)

    r = client.put(f"{PRODUCTS}/{bottle.id}", json={"category_id": accessories.id}, headers=admin_claim_headers)

    _assert_refused(r, 400, "PRODUCT_ACCESSORY_RETURNABLE")


def test_an_accessory_cannot_be_a_tryout(client, db, admin_claim_headers):
    pump = make_accessory(db)

    r = client.put(f"{PRODUCTS}/{pump.id}", json={"is_tryout_eligible": True}, headers=admin_claim_headers)

    _assert_refused(r, 400, "PRODUCT_ACCESSORY_TRYOUT")


def test_a_new_accessory_cannot_be_returnable_and_nothing_is_created(client, db, admin_claim_headers):
    accessories = _accessory_category(db)

    r = client.post(
        PRODUCTS,
        json={
            "name": "Pump",
            "price": 60000,
            "category_id": accessories.id,
            "tracks_returnable_bottles": True,
            "returnable_bottles_per_unit": 1,
        },
        headers=admin_claim_headers,
    )

    _assert_refused(r, 400, "PRODUCT_ACCESSORY_RETURNABLE")
    assert Product.query.filter_by(name="Pump").count() == 0


# --- Create defaults --------------------------------------------------------------------------------------------------


def test_create_defaults_for_an_accessory(client, db, admin_claim_headers):
    accessories = _accessory_category(db)

    r = client.post(
        PRODUCTS,
        json={"name": "Handle 19 L", "price": 25000, "category": accessories.name, "category_id": accessories.id},
        headers=admin_claim_headers,
    )

    assert r.status_code in (200, 201), r.get_data(as_text=True)
    product = Product.query.filter_by(name="Handle 19 L").one()
    assert (product.cash_only, product.size, product.is_tryout_eligible, product.stock_quantity) == (
        True,
        None,
        False,
        0,
    )


def test_create_by_category_name_resolves_the_category(client, db, admin_claim_headers):
    accessories = _accessory_category(db)

    r = client.post(
        PRODUCTS, json={"name": "Pump", "price": 60000, "category": accessories.name}, headers=admin_claim_headers
    )

    assert r.status_code in (200, 201), r.get_data(as_text=True)
    assert Product.query.filter_by(name="Pump").one().category_id == accessories.id


def test_a_water_product_saves_exactly_as_before(client, db, admin_claim_headers, sample_category):
    created = client.post(
        PRODUCTS,
        json={"name": "Water 19 L", "price": 18000, "category_id": sample_category.id},
        headers=admin_claim_headers,
    )
    assert created.status_code == 200, created.get_data(as_text=True)
    product = Product.query.filter_by(name="Water 19 L").one()
    assert created.get_json()["data"]["product"]["id"] == product.id
    assert (
        product.base_price,
        product.size.value,
        product.is_tryout_eligible,
        product.cash_only,
        product.is_active,
        product.track_inventory,
        product.stock_quantity,
        product.min_stock_level,
        product.max_stock_level,
        product.volume_unit,
        product.weight_unit,
        product.in_sales_stock_check,
        product.min_order_quantity,
    ) == (Decimal("18000.00"), "19L", True, False, True, True, 0, 0, 1000, "L", "kg", False, 1)

    updated = client.put(
        f"{PRODUCTS}/{product.id}", json={"price": 19000, "is_tryout_eligible": True}, headers=admin_claim_headers
    )
    assert updated.status_code == 200, updated.get_data(as_text=True)
    assert set(updated.get_json()["data"]["product"]) == set(created.get_json()["data"]["product"])
    assert _stored(db, product.id).base_price == Decimal("19000.00")


@pytest.mark.parametrize("price", [None, 0])
def test_create_with_an_empty_price_stores_the_base_price(client, db, admin_claim_headers, sample_category, price):
    r = client.post(
        PRODUCTS,
        json={"name": "Water A", "price": price, "base_price": 7000, "category_id": sample_category.id},
        headers=admin_claim_headers,
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    assert Product.query.filter_by(name="Water A").one().base_price == Decimal("7000.00")


def test_create_with_a_blank_minimum_order_gives_one(client, db, admin_claim_headers, sample_category):
    r = client.post(
        PRODUCTS,
        json={"name": "Water B", "price": 7000, "min_order_quantity": "", "category_id": sample_category.id},
        headers=admin_claim_headers,
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    assert Product.query.filter_by(name="Water B").one().min_order_quantity == 1


@pytest.mark.parametrize("minimum", [0, -3, "0"])
def test_create_refuses_a_minimum_order_below_one(client, db, admin_claim_headers, minimum):
    """Spec 2026-12-02 §7 (B9): an explicit minimum under 1 is refused on create as on update, never coerced."""
    accessories = _accessory_category(db)
    before = Product.query.count()

    r = client.post(
        PRODUCTS,
        json={
            "name": "Pump C",
            "price": 15000,
            "category_id": accessories.id,
            "cash_only": True,
            "min_order_quantity": minimum,
        },
        headers=admin_claim_headers,
    )

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["errors"] == ["min_order_quantity: Must be at least 1"]
    assert Product.query.count() == before


def test_update_refuses_a_minimum_order_below_one(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category, min_order_quantity=3)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"min_order_quantity": 0}, headers=admin_claim_headers)

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["errors"] == ["min_order_quantity: Must be at least 1"]
    assert _stored(db, product.id).min_order_quantity == 3


def test_an_unknown_category_id_is_a_400(client, db, admin_claim_headers, sample_product):
    r = client.put(f"{PRODUCTS}/{sample_product.id}", json={"category_id": 99999}, headers=admin_claim_headers)

    assert r.status_code == 400, r.get_data(as_text=True)


def test_a_category_name_with_wildcards_matches_literally(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category)
    ProductCategory.query.session.add(ProductCategory(name="Pumps", is_active=True))
    db.session.commit()

    r = client.put(f"{PRODUCTS}/{product.id}", json={"category": "%"}, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _stored(db, product.id).category_id == sample_category.id


# --- Moving into Accessories and cash only (the end state) -------------------------------------------------------


def test_a_move_into_accessories_without_cash_only_is_refused_while_fiscalization_is_off(
    client, db, admin_claim_headers, sample_category
):
    product = _water(db, sample_category, stock=0)
    accessories = _accessory_category(db)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"category_id": accessories.id}, headers=admin_claim_headers)

    _assert_refused(r, 409, "PRODUCT_FACT_CHANGE_BLOCKED")
    assert r.get_json()["details"]["reason"] == "fiscalization_off"
    assert _stored(db, product.id).category_id == sample_category.id


def test_a_move_into_accessories_with_cash_only_saves(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category, stock=0)
    accessories = _accessory_category(db)

    r = client.put(
        f"{PRODUCTS}/{product.id}",
        json={"category_id": accessories.id, "cash_only": True},
        headers=admin_claim_headers,
    )

    assert r.status_code == 200, r.get_data(as_text=True)
    stored = _stored(db, product.id)
    assert (stored.category_id, stored.cash_only, stored.is_tryout_eligible) == (accessories.id, True, False)


def test_a_move_into_accessories_without_cash_only_saves_once_fiscalization_is_on(
    client, db, admin_claim_headers, sample_category
):
    product = _water(db, sample_category, stock=0)
    db.session.add(ProductFiscalProfile(product_id=product.id, fiscalization_enabled=True))
    db.session.commit()
    accessories = _accessory_category(db)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"category_id": accessories.id}, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)


def test_an_accessory_without_cash_only_is_refused_when_the_save_turns_fiscalization_off(
    client, db, admin_claim_headers
):
    pump = make_accessory(db, cash_only=False)
    db.session.add(ProductFiscalProfile(product_id=pump.id, fiscalization_enabled=True))
    db.session.commit()

    r = client.put(f"{PRODUCTS}/{pump.id}", json={"fiscalization_enabled": False}, headers=admin_claim_headers)

    _assert_refused(r, 409, "PRODUCT_FACT_CHANGE_BLOCKED")
    assert r.get_json()["details"]["reason"] == "fiscalization_off"


def test_an_accessory_created_without_cash_only_is_refused_while_fiscalization_is_off(client, db, admin_claim_headers):
    accessories = _accessory_category(db)

    r = client.post(
        PRODUCTS,
        json={"name": "Pump", "price": 60000, "category_id": accessories.id, "cash_only": False},
        headers=admin_claim_headers,
    )

    _assert_refused(r, 409, "PRODUCT_FACT_CHANGE_BLOCKED")
    assert Product.query.filter_by(name="Pump").count() == 0


def test_moving_into_accessories_is_refused_while_a_price_change_holds_the_product(
    client, db, admin_claim_headers, sample_category
):
    product = _water(db, sample_category, stock=0)
    make_price_change(db, [(product, Decimal("10000.00"), 2, None)], created_by=make_admin(db))
    db.session.commit()
    accessories = _accessory_category(db)

    r = client.put(
        f"{PRODUCTS}/{product.id}",
        json={"category_id": accessories.id, "cash_only": True},
        headers=admin_claim_headers,
    )

    _assert_refused(r, 409, "PRODUCT_FACT_CHANGE_BLOCKED")
    assert r.get_json()["details"]["reason"] == "pending_price_change"


def test_an_open_order_with_no_payment_method_blocks_cash_only(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category)
    _open_order(db, product, None)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    _assert_refused(r, 409, "PRODUCT_FACT_CHANGE_BLOCKED")
    assert r.get_json()["details"]["reason"] == "open_non_cash_order"


# --- Turning cash only on -------------------------------------------------------------------------------------------


def test_cash_only_on_saves_when_nothing_holds_the_product(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _stored(db, product.id).cash_only is True


@pytest.mark.parametrize(
    "blocker,reason",
    [
        ("subscription", "live_subscription"),
        ("trial_subscription", "live_subscription"),
        ("click_order", "open_non_cash_order"),
        ("price_change", "pending_price_change"),
    ],
)
def test_turning_cash_only_on_is_refused_while(client, db, admin_claim_headers, sample_category, blocker, reason):
    product = _water(db, sample_category)
    if blocker == "subscription":
        _subscription(db, make_customer(db), product, SubscriptionStatus.ACTIVE)
    elif blocker == "trial_subscription":
        _subscription(db, make_customer(db), product, SubscriptionStatus.TRIAL)
    elif blocker == "click_order":
        _open_order(db, product, PaymentMethod.CLICK)
    else:
        make_price_change(db, [(product, Decimal("10000.00"), 2, None)], created_by=make_admin(db))
        db.session.commit()

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    _assert_refused(r, 409, "PRODUCT_FACT_CHANGE_BLOCKED")
    assert r.get_json()["details"]["reason"] == reason
    assert _stored(db, product.id).cash_only is False


def test_a_cash_order_does_not_block_cash_only(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category)
    _open_order(db, product, PaymentMethod.CASH)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)


def test_moving_into_accessories_is_refused_while_on_a_live_subscription(
    client, db, admin_claim_headers, sample_category
):
    product = _water(db, sample_category, stock=0)
    _subscription(db, make_customer(db), product, SubscriptionStatus.PAUSED)
    accessories = _accessory_category(db)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"category_id": accessories.id}, headers=admin_claim_headers)

    _assert_refused(r, 409, "PRODUCT_FACT_CHANGE_BLOCKED")
    assert r.get_json()["details"]["reason"] == "live_subscription"


def test_a_cancelled_subscription_does_not_block(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category)
    _subscription(db, make_customer(db), product, SubscriptionStatus.CANCELLED)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)


# --- A contract holding bank money for the product (spec 2026-12-02 §5, B7) ------------------------------------------


def _contract(db, product, *, bank=CONTRACT_BANK, prepayment=False):
    """A corporate contract row for `product`: its bank-transfer price `bank` (None = the catalogue price), and
    prepayment ticked or not (the contracts page's checkbox)."""
    workplace, _address = make_workplace(db)
    contract, row = make_contract(db, workplace, product, bank=bank)
    row.is_prepayment_eligible = prepayment
    db.session.commit()
    return contract


def _assert_held_by_contracts(response, reason, contracts):
    _assert_refused(response, 409, "PRODUCT_FACT_CHANGE_BLOCKED")
    details = response.get_json()["details"]
    assert details == {
        "reason": reason,
        "contracts": [{"id": c.id, "contract_number": c.contract_number} for c in contracts],
    }


def test_a_contract_bank_price_blocks_the_cash_only_flip(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category)
    contract = _contract(db, product)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    _assert_held_by_contracts(r, "contract_bank_price", [contract])
    assert _stored(db, product.id).cash_only is False


def test_a_contract_bank_price_blocks_the_move_into_accessories(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category, stock=0)
    contract = _contract(db, product)
    accessories = _accessory_category(db)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"category_id": accessories.id}, headers=admin_claim_headers)

    _assert_held_by_contracts(r, "contract_bank_price", [contract])
    assert _stored(db, product.id).category_id == sample_category.id


def test_every_contract_with_a_bank_price_is_named_in_contract_order(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category)
    first, second = _contract(db, product), _contract(db, product, bank=Decimal("11000.00"))

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    _assert_held_by_contracts(r, "contract_bank_price", sorted([first, second], key=lambda c: c.id))


def test_a_cash_price_only_row_without_prepayment_lets_the_flip_save(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category)
    _contract(db, product, bank=None, prepayment=False)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _stored(db, product.id).cash_only is True


def test_clearing_the_bank_price_on_the_contract_unblocks_the_flip(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category)
    contract = _contract(db, product)
    blocked = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)
    _assert_held_by_contracts(blocked, "contract_bank_price", [contract])

    # The body the contracts page's Manage Prices drawer sends with the bank price cleared and prepayment unticked.
    cleared = client.put(
        f"/api/v1/admin/corporate/contracts/{contract.id}/prices",
        json={
            "prices": [
                {
                    "product_id": product.id,
                    "business_account_unit_price": None,
                    "cash_unit_price": 13500,
                    "is_prepayment_eligible": False,
                    "is_active": True,
                    "notes": "",
                }
            ]
        },
        headers=admin_claim_headers,
    )
    assert cleared.status_code == 200, cleared.get_data(as_text=True)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _stored(db, product.id).cash_only is True


def test_a_terminated_contract_still_blocks(client, db, admin_claim_headers, sample_category):
    """Any row, whatever the contract's status: the exact mirror of CONTRACT_BANK_PRICE_CASH_ONLY on the contract."""
    product = _water(db, sample_category)
    contract = _contract(db, product)
    contract.status = CorporateContractStatus.TERMINATED
    contract.is_active = False
    db.session.commit()

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    _assert_held_by_contracts(r, "contract_bank_price", [contract])


def test_a_live_subscription_is_named_before_a_contract_bank_price(client, db, admin_claim_headers, sample_category):
    product = _water(db, sample_category)
    _contract(db, product)
    _subscription(db, make_customer(db), product, SubscriptionStatus.ACTIVE)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    _assert_refused(r, 409, "PRODUCT_FACT_CHANGE_BLOCKED")
    assert r.get_json()["details"] == {"reason": "live_subscription"}


def test_a_prepayment_eligible_contract_row_blocks_the_flip(client, db, admin_claim_headers, sample_category):
    """Owner default Q-B7 (approved 2026-12-02): a row paid from the contract's prepayment holds bank money too.
    The column defaults to true, so any product listed on a contract is held until prepayment is unticked."""
    product = _water(db, sample_category)
    contract = _contract(db, product, bank=None, prepayment=True)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    _assert_held_by_contracts(r, "contract_prepayment_line", [contract])
    assert _stored(db, product.id).cash_only is False


def test_a_row_with_both_a_bank_price_and_prepayment_names_the_bank_price(
    client, db, admin_claim_headers, sample_category
):
    """A3-05: one contract row holding both a bank-transfer price and prepayment is named for its bank price, the
    first contract reason `_fact_change_blocker` checks."""
    product = _water(db, sample_category)
    contract = _contract(db, product, prepayment=True)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"cash_only": True}, headers=admin_claim_headers)

    _assert_held_by_contracts(r, "contract_bank_price", [contract])
    assert _stored(db, product.id).cash_only is False


def test_a_prepayment_eligible_contract_row_blocks_the_move_into_accessories(
    client, db, admin_claim_headers, sample_category
):
    """A3-06: owner default Q-B7 holds the move into Accessories too, not only the cash-only flip."""
    product = _water(db, sample_category, stock=0)
    contract = _contract(db, product, bank=None, prepayment=True)
    accessories = _accessory_category(db)

    r = client.put(f"{PRODUCTS}/{product.id}", json={"category_id": accessories.id}, headers=admin_claim_headers)

    _assert_held_by_contracts(r, "contract_prepayment_line", [contract])
    assert _stored(db, product.id).category_id == sample_category.id


# --- Turning cash only off -------------------------------------------------------------------------------------------


def test_cash_only_cannot_go_off_while_fiscalization_is_off(client, db, admin_claim_headers):
    pump = make_accessory(db)

    r = client.put(f"{PRODUCTS}/{pump.id}", json={"cash_only": False}, headers=admin_claim_headers)

    _assert_refused(r, 409, "PRODUCT_FACT_CHANGE_BLOCKED")
    assert r.get_json()["details"]["reason"] == "fiscalization_off"
    assert _stored(db, pump.id).cash_only is True


def test_cash_only_goes_off_once_fiscalization_is_on(client, db, admin_claim_headers):
    pump = make_accessory(db)
    db.session.add(ProductFiscalProfile(product_id=pump.id, fiscalization_enabled=True))
    db.session.commit()

    r = client.put(f"{PRODUCTS}/{pump.id}", json={"cash_only": False}, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _stored(db, pump.id).cash_only is False


def test_an_echoed_modal_save_of_an_accessory_is_not_refused(client, db, admin_claim_headers):
    """The edit modal echoes every field back; an unchanged `cash_only` is not a change."""
    pump = make_accessory(db)
    row = _row(client, admin_claim_headers, pump.id)
    row["cash_only"] = True
    row["name"] = "Pump, renamed"

    r = client.put(f"{PRODUCTS}/{pump.id}", json=row, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _stored(db, pump.id).name == "Pump, renamed"


# --- Category kind ----------------------------------------------------------------------------------------------------


def test_a_category_kind_is_locked_once_it_holds_products(client, db, admin_claim_headers, sample_product):
    r = client.put(
        f"{CATEGORIES}/{sample_product.category_id}", json={"kind": "accessory"}, headers=admin_claim_headers
    )

    _assert_refused(r, 409, "PRODUCT_CATEGORY_KIND_LOCKED")
    db.session.expire_all()
    assert db.session.get(ProductCategory, sample_product.category_id).kind == "water"


def test_an_empty_category_changes_kind(client, db, admin_claim_headers):
    category = ProductCategory(name="Empty", is_active=True)
    db.session.add(category)
    db.session.commit()

    r = client.put(f"{CATEGORIES}/{category.id}", json={"kind": "accessory"}, headers=admin_claim_headers)

    assert r.status_code == 200, r.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(ProductCategory, category.id).kind == "accessory"
    assert r.get_json()["data"]["category"]["kind"] == "accessory"


def test_a_category_save_that_keeps_its_kind_is_not_locked(client, db, admin_claim_headers, sample_product):
    r = client.put(
        f"{CATEGORIES}/{sample_product.category_id}",
        json={"kind": "water", "description": "Still water"},
        headers=admin_claim_headers,
    )

    assert r.status_code == 200, r.get_data(as_text=True)


def test_a_category_is_created_with_a_kind(client, db, admin_claim_headers):
    r = client.post(CATEGORIES, json={"name": "Parts", "kind": "accessory"}, headers=admin_claim_headers)

    assert r.status_code == 201, r.get_data(as_text=True)
    assert ProductCategory.query.filter_by(name="Parts").one().kind == "accessory"


def test_a_category_kind_must_be_a_known_one(client, db, admin_claim_headers):
    r = client.post(CATEGORIES, json={"name": "Parts", "kind": "gadget"}, headers=admin_claim_headers)

    assert r.status_code == 400, r.get_data(as_text=True)
    assert ProductCategory.query.filter_by(name="Parts").count() == 0
