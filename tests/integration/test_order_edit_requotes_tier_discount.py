"""An admin's "Edit items" re-quotes the loyalty tier discount (decision batch 2026-12-02, B6, spec §4).

The preview and the apply read one projected figure: `tier_discount_for_rail` over the paid lines that are not
accessories after the edit (`LoyaltyService.tier_discount_basis`), with the order's own channel. So an order edited down
to a pump loses water's discount, an order edited up gains it at the live rate, and a phone or Click order never gets
one (owner rule 2026-10-23: the tier is for the customer's own bot or website order, on the cash rail).

Driven through the routes the admin UI calls (`edit-preview`, `edit`) with the body it sends; orders are placed through
the routes the customer bot and the operator bot call. Setup-only rows are marked.
"""

from decimal import Decimal

import pytest

from business_app import db as _db
from business_app.models.order import Order, OrderItem
from business_app.models.payment import Payment
from business_app.services.loyalty_service import LoyaltyService, tier_discount_for_rail
from tests.integration._van_stock_helpers import pump, receipt  # noqa: F401  (`pump` is a fixture)
from tests.integration.price_courtesy_builders import person
from tests.integration.tier_discount_factory import seed_program, seed_tier

pytestmark = pytest.mark.integration

ORDERS = "/api/v1/orders/"
PHONE_ORDERS = "/api/v1/staff/operator/orders"
PREVIEW = "/api/v1/admin/orders/{}/edit-preview"
APPLY = "/api/v1/admin/orders/{}/edit"

WATER_PRICE = Decimal("20000.00")
PUMP_PRICE = Decimal("60000.00")  # `make_accessory`'s default price
TIER_RATE = Decimal("5")  # seeded here; no assertion reads a DB-resident rate
REASON = "Customer asked"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


@pytest.fixture
def gold(app, db):
    """A verified customer holding a tier whose live rate is TIER_RATE."""
    seed_tier(db, seed_program(db), name="Gold", rate=TIER_RATE)
    return person(app, db, "+998935550811")


@pytest.fixture
def water(db, sample_product):
    sample_product.base_price = WATER_PRICE
    db.session.commit()
    return sample_product


@pytest.fixture
def stocked_pump(client, pump, admin_claim_headers):
    assert receipt(client, admin_claim_headers, pump.id, 10).status_code == 201
    return pump


def _lines(lines):
    return [{"product_id": product.id, "quantity": quantity} for product, quantity in lines]


def _reload(order_id):
    _db.session.expire_all()
    return Order.query.get(order_id)


def _bot_order(client, customer, lines, method="cash"):
    """The customer bot's confirm (`telegram_bot/handlers/orders.py`): source telegram, the cart's lines."""
    body = {
        "delivery_address_id": customer.address.id,
        "payment_method": method,
        "source": "telegram",
        "items": _lines(lines),
    }
    response = client.post(ORDERS, json=body, headers=customer.headers)
    assert response.status_code == 201, response.get_json()
    return _reload(response.get_json()["data"]["order"]["id"])


def _phone_order(client, operator_headers, customer, lines):
    """The operator bot's phone order (`staff_bot/handlers/operator/create_order.py`), on cash."""
    body = {
        "client_id": customer.user.id,
        "items": _lines(lines),
        "delivery_address_id": customer.address.id,
        "payment_method": "cash",
        "delivery_notes": "",
    }
    response = client.post(PHONE_ORDERS, json=body, headers=operator_headers)
    assert response.status_code == 201, response.get_json()
    return _reload(response.get_json()["data"]["id"])


def _line(order, product, *, reward=False):
    return next(i for i in order.order_items if i.product_id == product.id and bool(i.is_reward_item) == reward)


def _edit_body(*changes):
    """The admin UI's Edit items body: `[(line, new_quantity)]`, each line named by its id."""
    return {
        "items": [
            {"order_item_id": line.id, "product_id": line.product_id, "quantity": quantity} for line, quantity in changes
        ],
        "reason": REASON,
    }


def _preview(client, headers, order, body):
    response = client.post(PREVIEW.format(order.id), json=body, headers=headers)
    assert response.status_code == 200, response.get_json()
    data = response.get_json()["data"]
    assert data["blocking_reasons"] == []
    return data


def _apply(client, headers, order, body):
    response = client.post(APPLY.format(order.id), json=body, headers=headers)
    assert response.status_code == 200, response.get_json()
    return _reload(order.id)


def _fee(order):
    return Decimal(str(order.delivery_fee or 0))


def _assert_apply_wrote_the_preview(order, preview):
    """The row and its payment carry exactly the figures the admin confirmed."""
    after = preview["totals_after"]
    assert float(order.tier_discount) == after["tier_discount"]
    assert float(order.total_amount) == after["total_amount"]
    assert float(order.subtotal) == after["subtotal"]
    payment = Payment.query.filter_by(order_id=order.id).one()
    assert payment.amount == order.total_amount


def test_editing_down_to_the_pump_drops_the_tier_discount(client, db, admin_claim_headers, gold, water, stocked_pump):
    """Gold cash bot order: water 2 x 20 000 + a 60 000 pump; the tier takes 5 % of the 40 000 of water = 2 000.
    Edited down to the pump only, nothing is left to discount: preview and apply both say 0, and the pump plus the
    delivery fee is the whole charge."""
    order = _bot_order(client, gold, [(water, 2), (stocked_pump, 1)])
    assert order.tier_discount == Decimal("2000.00")
    fee = _fee(order)

    body = _edit_body((_line(order, water), 0))
    preview = _preview(client, admin_claim_headers, order, body)

    assert preview["totals_before"]["tier_discount"] == 2000.0
    assert preview["totals_after"]["tier_discount"] == 0.0
    assert preview["totals_after"]["total_amount"] == float(PUMP_PRICE + fee)

    edited = _apply(client, admin_claim_headers, order, body)
    assert edited.tier_discount == Decimal("0.00")
    assert edited.total_amount == PUMP_PRICE + fee
    _assert_apply_wrote_the_preview(edited, preview)


def test_raising_water_requotes_from_the_live_tier(client, db, admin_claim_headers, gold, water, stocked_pump):
    """Water 2 -> 4 beside the pump: the basis is the 80 000 of water (the pump is an accessory), 5 % = 4 000 —
    the SSOT's own answer for the projected lines, not the 2 000 the order was placed with."""
    order = _bot_order(client, gold, [(water, 2), (stocked_pump, 1)])
    assert order.tier_discount == Decimal("2000.00")

    body = _edit_body((_line(order, water), 4))
    preview = _preview(client, admin_claim_headers, order, body)

    projected = [
        {"product": water, "is_reward_item": False, "total_price": WATER_PRICE * 4},
        {"product": stocked_pump, "is_reward_item": False, "total_price": PUMP_PRICE},
    ]
    ssot = tier_discount_for_rail(
        _reload(order.id),
        basis=LoyaltyService.tier_discount_basis(projected),
        subtotal=WATER_PRICE * 4 + PUMP_PRICE,
        discount_amount=Decimal(str(order.discount_amount or 0)),
        loyalty_discount=Decimal(str(order.loyalty_discount or 0)),
        payment_method=order.payment_method,
    )
    assert preview["totals_after"]["tier_discount"] == float(ssot) == 4000.0
    assert preview["totals_after"]["total_amount"] == float(WATER_PRICE * 4 + PUMP_PRICE - Decimal("4000") + _fee(order))

    edited = _apply(client, admin_claim_headers, order, body)
    assert edited.tier_discount == Decimal("4000.00")
    _assert_apply_wrote_the_preview(edited, preview)


def test_a_phone_order_stays_without_a_tier_discount(
    client, db, admin_claim_headers, operator_auth_headers, gold, water, stocked_pump
):
    """The same Gold customer phones in: the operator's order carries no tier, and an edit up does not grant one."""
    order = _phone_order(client, operator_auth_headers, gold, [(water, 2), (stocked_pump, 1)])
    assert order.order_source == "phone"
    assert order.tier_discount == Decimal("0.00")

    body = _edit_body((_line(order, water), 5))
    preview = _preview(client, admin_claim_headers, order, body)
    assert (preview["totals_before"]["tier_discount"], preview["totals_after"]["tier_discount"]) == (0.0, 0.0)
    assert preview["totals_after"]["total_amount"] == float(WATER_PRICE * 5 + PUMP_PRICE + _fee(order))

    edited = _apply(client, admin_claim_headers, order, body)
    assert edited.tier_discount == Decimal("0.00")
    _assert_apply_wrote_the_preview(edited, preview)


def test_a_click_bot_order_stays_without_a_tier_discount(client, db, admin_claim_headers, gold, water):
    """A Gold customer's own bot order on Click: the tier is for the cash rail only, before and after the edit."""
    order = _bot_order(client, gold, [(water, 2)], method="click")
    assert order.tier_discount == Decimal("0.00")

    body = _edit_body((_line(order, water), 4))
    preview = _preview(client, admin_claim_headers, order, body)
    assert (preview["totals_before"]["tier_discount"], preview["totals_after"]["tier_discount"]) == (0.0, 0.0)
    assert preview["totals_after"]["total_amount"] == float(WATER_PRICE * 4 + _fee(order))

    edited = _apply(client, admin_claim_headers, order, body)
    assert edited.tier_discount == Decimal("0.00")
    _assert_apply_wrote_the_preview(edited, preview)


def test_a_reward_line_never_counts_toward_the_requoted_tier(client, db, admin_claim_headers, gold, water):
    """Review Focus 4. A cash bot order of 2 paid waters plus a reward water line; the paid line goes to 3. The tier
    is taken off the 60 000 of paid water only = 3 000, never off the reward line.

    SETUP ONLY: the reward row carries 20 000 of money. A free-product reward writes 0 (`LoyaltyService` redemption),
    which would make the exclusion invisible; the `is_reward_item` column is the rule (`is_free_reward_item`), so a
    priced reward row is what shows the basis leaves it out (it would add 1 000)."""
    order = _bot_order(client, gold, [(water, 2)])
    assert order.tier_discount == Decimal("2000.00")
    order.order_items.append(
        OrderItem(
            order_id=order.id,
            product_id=water.id,
            quantity=1,
            unit_price=WATER_PRICE,
            total_price=WATER_PRICE,
            is_reward_item=True,
        )
    )
    order.calculate_total()
    _db.session.commit()
    order = _reload(order.id)

    body = _edit_body((_line(order, water), 3))
    preview = _preview(client, admin_claim_headers, order, body)

    paid_water = {"product": water, "is_reward_item": False, "total_price": WATER_PRICE * 3}
    reward_water = {"product": water, "is_reward_item": True, "total_price": WATER_PRICE}
    quote = dict(
        subtotal=WATER_PRICE * 4,
        discount_amount=Decimal(str(order.discount_amount or 0)),
        loyalty_discount=Decimal(str(order.loyalty_discount or 0)),
        payment_method=order.payment_method,
    )
    paid_only = tier_discount_for_rail(order, basis=LoyaltyService.tier_discount_basis([paid_water, reward_water]), **quote)
    counting_the_reward = tier_discount_for_rail(
        order, basis=LoyaltyService.tier_discount_basis([paid_water, {**reward_water, "is_reward_item": False}]), **quote
    )
    assert preview["totals_after"]["tier_discount"] == float(paid_only) == 3000.0
    assert counting_the_reward == Decimal("4000.00") != paid_only

    edited = _apply(client, admin_claim_headers, order, body)
    assert edited.tier_discount == Decimal("3000.00")
    _assert_apply_wrote_the_preview(edited, preview)
