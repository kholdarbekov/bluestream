"""The customer-bot checkout GRAND TOTAL must be the server's figure, not the
bot's arithmetic over a client-visible price.

WHAT WAS SHIPPED. ``OrderHandlers._show_order_confirmation`` — the last screen
before "Confirm order" — recomputed the money itself::

    item_subtotal_price = product_payload.get('current_price', 0) * quantity
    cart_total_amount  += item_subtotal_price
    ...
    grand_total_amount  = max(0.0, float(cart_total_amount) - reward_discount)

That is a SECOND expression of "how much", sitting beside the server's own. The
two agree only by luck:

* ``Product.calculate_price`` (``business_app/models/product.py:140-143``)
  **ignores its ``user`` argument**, so the ``current_price`` that
  ``CartItem.to_dict`` bakes in is contract-blind and price-rule-blind.
  ``CartService.get_cart_details`` patches it afterwards from
  ``get_cart_summary`` — but only for lines that summary KEPT. Any line the
  summary drops (an inactive product) keeps the raw contract-blind number and
  the bot happily added it to a total the server never charges.
* order creation prices through ``resolve_contract_pricing_for_user_product``
  (``order_service.py:1461``), so a corporate-contract customer read one number
  on the confirm screen and was charged another.

THE FIX PRINCIPLE, proven six times over in this repo: **the figure shown and
the figure charged must come from one decision.** The server already publishes
that decision — ``cart['subtotal']`` and per-line ``cart_items[].total_price``,
both composed by ``CartService.get_cart_summary`` — so the bot reads it instead
of deriving its own.

WHY THESE TESTS DO NOT FABRICATE A CART. The defect is a payload-shape
assumption; a hand-written cart dict can only re-assert the fixture author's
idea of the shape. Every payload below comes out of the REAL
``CartService.get_cart_details`` over REAL ``carts`` / ``cart_items`` /
``corporate_contract_product_prices`` rows, and every "charged" figure comes out
of the REAL ``OrderService.create_order``.
"""

import pathlib
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

# The bots use workdir-relative BARE imports, which collide with the
# repo-root `config.py` once business_app has imported it. See
# tests/integration/_bot_import.py for the full mechanism.
from tests.integration._bot_import import REPO_ROOT, import_bot_module  # noqa: E402

orders_module = import_bot_module("telegram_bot", "handlers.orders")

from business_app.models.cart import Cart, CartItem  # noqa: E402
from business_app.models.corporate import (  # noqa: E402
    CorporateContract,
    CorporateContractProductPrice,
    CorporateContractStatus,
)
from business_app.models.user import UserAddress  # noqa: E402
from business_app.services.cart_service import CartService  # noqa: E402
from business_app.services.corporate_contract_service import CorporateContractService  # noqa: E402
from business_app.services.order_service import OrderService  # noqa: E402
from shared.enums import EntitySubtype  # noqa: E402
from tests.telegram_bot.helpers import (  # noqa: E402
    DummyCallbackQuery,
    DummyUpdate,
    FakeAPIClientContext,
    make_context,
)


BASE_PRICE = Decimal("15000.00")
CONTRACT_PRICE = Decimal("9000.00")
QUANTITY = 3


def _resp(success=True, data=None):
    return SimpleNamespace(success=success, data=data or {}, error=None, status_code=200)


def _i18n_get(key, language, *args, **kwargs):
    """Echo key:language and append interpolations, so a money kwarg still
    reaches the rendered string (the real copy interpolates ``{amount}``)."""
    rendered = f"{key}:{language}"
    if kwargs:
        rendered += "(" + ",".join(f"{k}={v}" for k, v in sorted(kwargs.items())) + ")"
    return rendered


# ---------------------------------------------------------------------------
# Fixtures — real rows, real payloads
# ---------------------------------------------------------------------------


@pytest.fixture
def contract_customer(db, sample_user, sample_product):
    """A workplace entity whose ACTIVE contract prices the product BELOW base.

    9 000 against a 15 000 base price: the gap is what the bot used to show and
    the server used to charge, in opposite directions.
    """
    sample_product.base_price = BASE_PRICE
    sample_product.discount_price = None
    sample_user.user_type = "entity"
    sample_user.entity_subtype = EntitySubtype.WORKPLACE
    db.session.commit()

    contract = CorporateContract(
        user_id=sample_user.id,
        contract_number="C-SHOW-VS-CHARGE-1",
        name="Checkout parity contract",
        status=CorporateContractStatus.ACTIVE,
        start_date=datetime.now(UTC) - timedelta(days=1),
        currency="UZS",
        is_active=True,
        allows_debt=True,
    )
    db.session.add(contract)
    db.session.flush()
    db.session.add(
        CorporateContractProductPrice(
            contract_id=contract.id,
            product_id=sample_product.id,
            business_account_unit_price=CONTRACT_PRICE,
            cash_unit_price=CONTRACT_PRICE,
            is_prepayment_eligible=True,
            is_active=True,
        )
    )
    # The office the contract is bound to (spec 2026-12-07 §3): the contract prices deliveries there only.
    office = UserAddress(
        user_id=sample_user.id,
        title="Office",
        full_address="Office Street 1, Tashkent",
        street_address="Office Street 1",
        city="Tashkent",
        latitude=41.31,
        longitude=69.28,
        is_default=True,
    )
    db.session.add(office)
    db.session.commit()
    CorporateContractService().set_contract_addresses(contract.id, [office.id])
    db.session.commit()
    return sample_user


def _office_id(user_id):
    """The address the customer picked in the bot (`selected_address_id`): the contract's office."""
    return UserAddress.query.filter_by(user_id=user_id, title="Office").one().id


@pytest.fixture
def stocked_cart(db, contract_customer, sample_product):
    """``QUANTITY`` units of the product in this customer's REAL cart."""
    cart = Cart(user_id=contract_customer.id)
    db.session.add(cart)
    db.session.flush()
    db.session.add(
        CartItem(cart_id=cart.id, product_id=sample_product.id, quantity=QUANTITY)
    )
    db.session.commit()
    return cart


@pytest.fixture
def delivery_address(db, contract_customer):
    return db.session.get(UserAddress, _office_id(contract_customer.id))


def _served_cart(user_id):
    """The payload ``GET /api/v1/cart`` actually serves for this user."""
    return CartService().get_cart_details(user_id)


def _served_estimate(user_id, product_id, quantity, payment_method):
    """The payload `POST /api/v1/orders/cart/estimate` actually serves.

    The REAL service, over the REAL rows — the fake below is transport only, so
    the money in the screen still comes out of production code.
    """
    return CartService().calculate_cart_estimate(
        user_id=user_id,
        items=[{"product_id": product_id, "quantity": quantity}],
        delivery_address_id=_office_id(user_id),
        payment_method=payment_method,
    )


async def _render_confirmation(monkeypatch, cart_payload, payment_method="cash",
                               estimate_payload=None):
    """Drive the REAL ``_show_order_confirmation`` over a REAL cart payload and
    return the string the customer reads."""
    import eligibility

    handler = orders_module.OrderHandlers()
    update = DummyUpdate()
    update.callback_query = DummyCallbackQuery(data=f"payment_{payment_method}")
    context = make_context()
    context.user_data["selected_address_id"] = 5
    context.user_data["selected_payment_method"] = payment_method

    monkeypatch.setattr(orders_module.i18n, "get_user_language", AsyncMock(return_value="en"))
    monkeypatch.setattr(orders_module.i18n, "get", _i18n_get)
    monkeypatch.setattr(eligibility, "is_loyalty_eligible", AsyncMock(return_value=False))
    monkeypatch.setattr(orders_module, "get_auth_token", AsyncMock(return_value="jwt"))
    monkeypatch.setattr(
        orders_module.OrderKeyboards, "order_confirmation", lambda *_a, **_k: "confirm-kbd"
    )
    monkeypatch.setattr(
        orders_module,
        "api_client",
        FakeAPIClientContext(
            get_cart=_resp(data={"data": {"cart": cart_payload}}),
            estimate_cart=(
                _resp(data={"data": estimate_payload})
                if estimate_payload is not None
                else _resp(success=False, data={})
            ),
        ),
    )

    await handler._show_order_confirmation(update, context)
    return update.callback_query.edit_message_text.await_args.kwargs["text"]


def _charged_subtotal(user_id, product_id, address, mock_inventory_service):
    """What the server ACTUALLY charges — from the REAL order-creation path."""
    mock_inventory_service.check_multiple_products_availability.return_value = [
        SimpleNamespace(
            product_id=product_id,
            requested_quantity=QUANTITY,
            available_quantity=100,
            reserved_quantity=0,
            is_available=True,
            reason="Available",
        )
    ]
    mock_inventory_service.reserve_inventory.return_value = {"success": True, "expires_at": None}

    with patch(
        "business_app.services.payment_service.PaymentService.initialize_order_payment",
        return_value=None,
    ):
        order = OrderService(inventory_service=mock_inventory_service).create_order(
            user_id,
            {
                "items": [{"product_id": product_id, "quantity": QUANTITY}],
                "delivery_address": {
                    "delivery_address_id": address.id,
                    "street": address.street_address,
                    "latitude": address.latitude,
                    "longitude": address.longitude,
                },
                "payment_method": "cash",
            },
        )
    return order


# ---------------------------------------------------------------------------
# Guard rail
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_the_fixture_really_prices_the_contract_below_base(
    app, db, contract_customer, sample_product, stocked_cart
):
    """If contract pricing stopped biting, every assertion below would pass for
    the wrong reason. The raw ``Product.to_dict`` price and the served cart's
    unit price must DISAGREE — that disagreement IS the defect's fuel."""
    raw_product_price = sample_product.to_dict(user=contract_customer, quantity=QUANTITY)
    assert float(raw_product_price["current_price"]) == float(BASE_PRICE), (
        "Product.calculate_price ignores its `user` argument — if that changed, "
        "rewrite this file's premise rather than deleting the assertion"
    )

    # D5 (spec 2026-10-09): the cart is drawn before a method is chosen, so it states the catalogue...
    served = _served_cart(contract_customer.id)
    assert served["subtotal"] == float(BASE_PRICE) * QUANTITY
    # ...and the cash quote the confirm screen renders is the contract price. They must DISAGREE.
    estimate = _served_estimate(contract_customer.id, sample_product.id, QUANTITY, "cash")
    assert estimate["pricing"]["items_subtotal"] == float(CONTRACT_PRICE) * QUANTITY


# ---------------------------------------------------------------------------
# 🔴 THE PIN — shown == charged
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.anyio
async def test_grand_total_on_the_confirm_screen_is_what_the_server_charges(
    app, db, monkeypatch, contract_customer, sample_product, stocked_cart,
    delivery_address, mock_inventory_service,
):
    """🔴 THE INVARIANT. Do not delete this test.

    One number, read off the screen the customer confirms, compared with the
    order the server then creates from the same cart.
    """
    estimate = _served_estimate(contract_customer.id, sample_product.id, QUANTITY, "cash")
    screen = await _render_confirmation(
        monkeypatch, _served_cart(contract_customer.id), estimate_payload=estimate,
    )

    order = _charged_subtotal(
        contract_customer.id, sample_product.id, delivery_address, mock_inventory_service
    )
    charged = float(order.subtotal)
    assert charged == float(CONTRACT_PRICE) * QUANTITY, "contract pricing must have applied"
    assert float(order.delivery_fee or 0) == 0.0, (
        "the screen states a 0 delivery fee; if delivery stops being free the "
        "screen has to state the real one before this comparison means anything"
    )

    from utils import format_price

    assert format_price(charged) in screen, (
        f"the charged {charged} is nowhere on the confirm screen: {screen!r}"
    )
    # ...and the contract-BLIND figure the bot used to compute must be absent.
    assert format_price(float(BASE_PRICE) * QUANTITY) not in screen, (
        f"the screen still shows the non-contract total: {screen!r}"
    )


@pytest.mark.integration
@pytest.mark.anyio
async def test_the_per_line_amount_is_the_servers_line_total(
    app, db, monkeypatch, contract_customer, sample_product, stocked_cart,
):
    """The item rows carry money too, and they were derived from the same
    contract-blind ``current_price``. They must be the server's ``total_price``."""
    served = _served_cart(contract_customer.id)
    assert served["cart_items"][0]["total_price"] == float(BASE_PRICE) * QUANTITY  # D5: pre-method cart

    estimate = _served_estimate(contract_customer.id, sample_product.id, QUANTITY, "cash")
    quoted_line_total = estimate["items"][0]["subtotal"]
    assert quoted_line_total == float(CONTRACT_PRICE) * QUANTITY
    screen = await _render_confirmation(monkeypatch, served, estimate_payload=estimate)

    from utils import format_price

    assert format_price(quoted_line_total) in screen, screen
    assert format_price(float(BASE_PRICE) * QUANTITY) not in screen, screen


@pytest.mark.integration
@pytest.mark.anyio
async def test_a_line_the_server_dropped_is_not_added_to_the_total(
    app, db, monkeypatch, contract_customer, sample_product, stocked_cart,
):
    """The fall-through path, which no contract is needed to reach.

    ``get_cart_details`` only overwrites ``current_price`` for lines that
    ``get_cart_summary`` kept; an INACTIVE product is skipped there and keeps the
    raw ``Product.to_dict`` price, while the server's ``subtotal`` excludes it
    entirely. The bot's own summation therefore charged the customer's eyes for a
    line the order will not contain.
    """
    sample_product.is_active = False
    db.session.commit()

    served = _served_cart(contract_customer.id)
    assert served["subtotal"] == 0.0, "the server drops inactive lines from its subtotal"
    # The line is still on the payload, still carrying the raw base price.
    raw_line = served["cart_items"][0]
    assert float(raw_line["product"]["current_price"]) == float(BASE_PRICE)

    screen = await _render_confirmation(monkeypatch, served)

    from utils import format_price

    assert format_price(float(BASE_PRICE) * QUANTITY) not in screen, (
        "a line the server will not charge for was summed into the shown total: "
        f"{screen!r}"
    )


@pytest.mark.integration
@pytest.mark.anyio
async def test_the_bot_performs_no_price_arithmetic_of_its_own(
    app, db, monkeypatch, contract_customer, sample_product, stocked_cart,
):
    """Structural pin, so the fix cannot be undone by "just adding a fallback".

    A second client-side calculation is the defect itself, not a safety net: it
    is what disagreed with the server. The handler must therefore never multiply
    a unit price by a quantity.

    THE MONEY RENDERS IN THREE FUNCTIONS NOW, not one: item-line and total
    rendering moved out of `_show_order_confirmation` into the shared
    `_build_estimate_block`, and `_show_payment_picker` renders that same
    block's output on the payment-method step (Task 23). A pin that only
    scanned `_show_order_confirmation` would pass green even if arithmetic
    were reintroduced into the helper both screens actually render through —
    which is precisely what happened once this rendering moved and the pin
    was not updated to follow it. All three are scanned below.
    """
    source = (REPO_ROOT / "telegram_bot" / "handlers" / "orders.py").read_text(encoding="utf-8")

    def _method_body(start_marker: str, end_marker: str) -> str:
        """One method's source, comments stripped (a fix's own explanatory
        comment may quote the code it replaced, and a scan that counted that
        would be unfixable)."""
        start = source.index(start_marker)
        end = source.index(end_marker, start + 1)
        return "\n".join(
            line for line in source[start:end].splitlines()
            if not line.lstrip().startswith("#")
        )

    confirmation_body = _method_body(
        "async def _show_order_confirmation", "\n    async def back_to_order_confirm",
    )
    estimate_block_body = _method_body(
        "def _build_estimate_block", "\n    @staticmethod\n    def _cod_restriction_notice",
    )
    payment_picker_body = _method_body(
        "async def _show_payment_picker", "\n    async def payment_handler",
    )

    for label, body in (
        ("_show_order_confirmation", confirmation_body),
        ("_build_estimate_block", estimate_block_body),
        ("_show_payment_picker", payment_picker_body),
    ):
        for forbidden in (
            "current_price'] *", "current_price') *", "current_price', 0) *",
            " * ", "round(",
        ):
            assert forbidden not in body, (
                f"{label} re-derives money ({forbidden!r}); the server's cart "
                "subtotal / line total_price / estimate is the one decision"
            )

    # " - " (not bare "-": `-> str` return-type arrows are exempt) is only
    # forbidden in the two functions that must never touch money arithmetic
    # at all. `_show_order_confirmation` keeps legitimate NON-money "-" uses
    # out of this task's scope (a per-product remaining-quantity count, the
    # MIN_ORDER_AMOUNT-shortfall message, and the pre-existing cod_prepayment
    # display fallback) — pinning those away is a different test's job.
    for label, body in (
        ("_build_estimate_block", estimate_block_body),
        ("_show_payment_picker", payment_picker_body),
    ):
        assert " - " not in body, (
            f"{label} re-derives money (' - ' found); every figure it shows "
            "must be read, never subtracted, from the estimate"
        )

    assert "cart.get('subtotal')" in confirmation_body, (
        "the MIN-ORDER gate still reads the server's cart subtotal"
    )
    # The invariant moved and got stronger: the money on this screen is no
    # longer assembled from the cart payload at all, it is one server-computed
    # QUOTE that already knows the rail, the reward and the tier.
    assert "estimate_cart" in confirmation_body, (
        "the shown money must come from the server's cart estimate"
    )
    for forbidden in ("reward_discount =", "grand_total_amount ="):
        assert forbidden not in confirmation_body, (
            f"_show_order_confirmation re-derives money ({forbidden!r}); "
            "LoyaltyService and the estimate are the one decision"
        )


# ---------------------------------------------------------------------------
# 🔴 THE PIN — the tier discount is the server's too
# ---------------------------------------------------------------------------

TIER_RATE = 4.0          # invented for this file only; never the dev DB's values
TIER_NAME = "Nimbus"
TIER_MIN_POINTS = 700


@pytest.fixture
def tiered_program(db):
    from business_app.models.loyalty import LoyaltyProgram, LoyaltyTierConfig

    program = LoyaltyProgram(
        name="Confirm screen program", description="d",
        is_active=True, is_default=True, uzs_per_point=250,
    )
    db.session.add(program)
    db.session.flush()
    db.session.add_all([
        LoyaltyTierConfig(program_id=program.id, name="Ground", display_order=0,
                          min_points=0, discount_percentage=0.0, is_active=True),
        LoyaltyTierConfig(program_id=program.id, name=TIER_NAME, display_order=1,
                          min_points=TIER_MIN_POINTS, discount_percentage=TIER_RATE,
                          is_active=True),
    ])
    db.session.commit()
    return program


@pytest.fixture
def tiered_contract_customer(db, contract_customer, tiered_program):
    from business_app.models.corporate import CorporateContract
    from business_app.models.loyalty import LoyaltyPoints, LoyaltyTransaction
    from business_app.utils.constants import LoyaltyTransactionType

    # `contract_customer` is a WORKPLACE entity user; `LoyaltyService.
    # is_user_loyalty_eligible` gates entity users on an active contract with
    # `is_loyalty_points_eligible=True`, which `contract_customer`'s contract
    # does not set (it exists only to prove contract pricing, not loyalty).
    # Flip it HERE, scoped to the tiered fixture, so the shared fixture keeps
    # its original meaning for every other test in this file.
    CorporateContract.query.filter_by(user_id=contract_customer.id).update(
        {"is_loyalty_points_eligible": True}
    )

    db.session.add(LoyaltyPoints(
        user_id=contract_customer.id, program_id=tiered_program.id,
        total_earned=TIER_MIN_POINTS, current_balance=TIER_MIN_POINTS,
        current_tier=TIER_NAME, points_to_next_tier=0,
    ))
    db.session.add(LoyaltyTransaction(
        user_id=contract_customer.id,
        transaction_type=LoyaltyTransactionType.EARNED,
        points=TIER_MIN_POINTS, description="qualifying",
        remaining_points=TIER_MIN_POINTS, is_expired=False,
    ))
    db.session.commit()
    return contract_customer


@pytest.mark.integration
@pytest.mark.anyio
async def test_the_cash_confirm_screen_shows_the_tier_discounted_total(
    app, db, monkeypatch, tiered_contract_customer, sample_product, stocked_cart,
):
    """🔴 THE INVARIANT, extended. The tier discount is a SIXTH term in the
    total; the screen may not know it exists except through the quote."""
    user_id = tiered_contract_customer.id
    estimate = _served_estimate(user_id, sample_product.id, QUANTITY, "cash")
    pricing = estimate["pricing"]
    assert pricing["tier_discount"] > 0, "the fixture must actually discount"

    screen = await _render_confirmation(
        monkeypatch, _served_cart(user_id), estimate_payload=estimate,
    )

    from utils import format_price

    assert format_price(pricing["final_total"]) in screen, screen
    assert format_price(pricing["tier_discount"]) in screen, (
        "the customer must SEE the tier line — that is the point of the feature"
    )
    assert TIER_NAME in screen, screen
    assert format_price(pricing["items_subtotal"]) not in screen.split("────")[-1], (
        "the undiscounted subtotal must not be the amount to pay"
    )


@pytest.mark.integration
@pytest.mark.anyio
async def test_a_card_confirm_screen_pays_full_price_with_no_savings_pitch(
    app, db, monkeypatch, tiered_contract_customer, sample_product, stocked_cart,
):
    """A fiscalized rail earns no discount. This screen used to ALSO name what
    cash would have saved (`cod_savings`) — owner screenshot review (2026-08-27
    bot UX rework) moved that motivator to the payment-method PICKER's cash
    button, a screen earlier where the rail choice is still open. Restating it
    here, after the choice is already final, read as a confusing second pitch,
    so the card confirm screen must render NONE of it."""
    user_id = tiered_contract_customer.id
    estimate = _served_estimate(user_id, sample_product.id, QUANTITY, "card")
    pricing = estimate["pricing"]
    assert pricing["tier_discount"] == 0
    assert pricing["cod_savings"] > 0, (
        "the fixture must actually offer a saving to prove it is withheld here"
    )

    screen = await _render_confirmation(
        monkeypatch, _served_cart(user_id), payment_method="card",
        estimate_payload=estimate,
    )

    from utils import format_price

    assert format_price(pricing["final_total"]) in screen, screen
    # `_i18n_get` echoes the KEY itself, so this also proves the call site was
    # removed, not just that this particular amount happens not to appear.
    assert "estimate_cod_savings" not in screen, (
        "the card confirm screen must no longer render the cash-savings pitch: "
        f"{screen!r}"
    )


@pytest.mark.integration
@pytest.mark.anyio
async def test_a_failed_quote_shows_no_money_rather_than_a_guessed_one(
    app, db, monkeypatch, tiered_contract_customer, sample_product, stocked_cart,
):
    """When the quote does not come back the screen must go quiet. Falling back
    to a locally summed total is the defect this whole file exists to prevent —
    a fallback price IS a second expression of the money."""
    screen = await _render_confirmation(
        monkeypatch, _served_cart(tiered_contract_customer.id), estimate_payload=None,
    )

    from utils import format_price

    assert format_price(float(CONTRACT_PRICE) * QUANTITY) not in screen, (
        f"the screen invented a total with no server quote behind it: {screen!r}"
    )


@pytest.mark.integration
@pytest.mark.anyio
async def test_the_cod_prepayment_block_agrees_with_the_tier_discounted_to_pay_line(
    app, db, monkeypatch, tiered_contract_customer, sample_product, stocked_cart,
):
    """F2: the screen must not show a SECOND, contradictory "what you pay" figure.

    ``cart['cod_prepayment']`` (``CartService.get_cart_summary``) prices its
    ``estimated_payable_after_prepayment`` off ``estimated_total``, which is
    computed with every discount — the tier discount included — zeroed. Since
    2026-10-23 the screen reads the prepaid deduction and "To pay" from the
    QUOTE's own ``cod_prepayment`` block, priced off the same tier-discounted
    ``final_total``; the discount-blind cart figure must never reach it.
    """
    user_id = tiered_contract_customer.id
    balance = Decimal("5000.00")
    _give_prepaid_balance(db, user_id, balance)

    cart = _served_cart(user_id)
    assert float(cart["cod_prepayment"]["available_balance"]) == float(balance)

    estimate = _served_estimate(user_id, sample_product.id, QUANTITY, "cash")
    pricing = estimate["pricing"]
    prepaid = estimate["cod_prepayment"]
    assert pricing["tier_discount"] > 0, "the fixture must actually discount"
    assert prepaid["applied"] == float(balance)
    assert prepaid["applied"] + prepaid["payable_after"] == pricing["final_total"], (
        "the quote's prepaid split must be taken off the tier-discounted total"
    )

    wrong_payable = float(cart["cod_prepayment"]["estimated_payable_after_prepayment"])
    assert wrong_payable != prepaid["payable_after"], (
        "fixture must actually create the divergence (tier_discount otherwise "
        "washes out of both figures)"
    )

    screen = await _render_confirmation(monkeypatch, cart, estimate_payload=estimate)

    from utils import format_price

    assert f"telegram.orders.estimate_prepaid_line:en(amount={format_price(prepaid['applied'])})" in screen
    assert f"amount={format_price(prepaid['payable_after'])}" in screen, screen
    assert format_price(wrong_payable) not in screen, (
        "the discount-blind cart['cod_prepayment'] figure reached the screen "
        f"anyway -- two contradictory 'what you pay' numbers on one card: {screen!r}"
    )


# ---------------------------------------------------------------------------
# The prepaid balance, published by the quote (owner 2026-10-23)
#
# The confirm screen states what the customer's prepaid balance does to a CASH
# order: the deduction, what is left to pay at the door, and the balance left
# after. Those figures are the server's, on the same quote as "To pay" — order
# creation reserves min(balance, outstanding) on a cash order and nothing on
# any other rail (`CashCollectionService.reserve_customer_prepaid_credit_for_payment`).
# ---------------------------------------------------------------------------


def _give_prepaid_balance(db, user_id, amount):
    from business_app.models.payment import CashCollectionEvent
    from shared.enums import CashCollectionSource

    db.session.add(
        CashCollectionEvent(
            customer_id=user_id,
            amount=amount,
            currency="UZS",
            source=CashCollectionSource.DELIVERY_COMPLETION,
            unapplied_amount=amount,
            occurred_at=datetime.now(UTC),
        )
    )
    db.session.commit()


def _post_estimate(client, user_id, product_id, payment_method):
    """`POST /api/v1/orders/cart/estimate` with the body the bot's `estimate_cart` sends."""
    from flask_jwt_extended import create_access_token

    token = create_access_token(identity=str(user_id))
    response = client.post(
        "/api/v1/orders/cart/estimate",
        json={
            "items": [{"product_id": product_id, "quantity": QUANTITY}],
            "delivery_address_id": _office_id(user_id),
            "payment_method": payment_method,
            "reward_id": None,
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


CONTRACT_TOTAL = float(CONTRACT_PRICE) * QUANTITY  # 27 000: no tier, no fee on this fixture


@pytest.mark.integration
@pytest.mark.parametrize(
    "balance, expected",
    [
        # The balance covers the order: nothing to pay at the door, 23 000 left.
        (Decimal("50000.00"), {"available_balance": 50000.0, "applied": 27000.0,
                               "payable_after": 0.0, "balance_after": 23000.0}),
        # It covers part: 5 000 off, 22 000 at the door, nothing left.
        (Decimal("5000.00"), {"available_balance": 5000.0, "applied": 5000.0,
                              "payable_after": 22000.0, "balance_after": 0.0}),
        # No balance: the whole total at the door.
        (None, {"available_balance": 0.0, "applied": 0.0,
                "payable_after": 27000.0, "balance_after": 0.0}),
    ],
    ids=["covers-the-order", "covers-part", "no-balance"],
)
def test_a_cash_quote_publishes_what_the_prepaid_balance_does_to_it(
    app, db, client, contract_customer, sample_product, stocked_cart, balance, expected,
):
    if balance is not None:
        _give_prepaid_balance(db, contract_customer.id, balance)

    estimate = _post_estimate(client, contract_customer.id, sample_product.id, "cash")

    assert estimate["pricing"]["final_total"] == CONTRACT_TOTAL, "fixture sanity: 9 000 × 3"
    assert estimate["cod_prepayment"] == expected


@pytest.mark.integration
@pytest.mark.parametrize("payment_method", ["card", "business_account"])
def test_a_quote_on_any_other_rail_publishes_no_prepaid_deduction(
    app, db, client, contract_customer, sample_product, stocked_cart, payment_method,
):
    """The balance is spendable on cash orders only; a card quote that showed it
    would promise a deduction order creation never makes."""
    _give_prepaid_balance(db, contract_customer.id, Decimal("50000.00"))

    estimate = _post_estimate(client, contract_customer.id, sample_product.id, payment_method)

    assert estimate["cod_prepayment"] is None
