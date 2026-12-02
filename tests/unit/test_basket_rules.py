"""The basket payment rule (spec 2026-11-18 §6.1): a basket whose PAID lines hold a cash-only product may only use
a cash rail (`is_cod_rail`); free reward lines are ignored. Pure functions, driven with plain stand-ins."""

from types import SimpleNamespace

import pytest

from business_app.services.basket_rules import (
    assert_method_allowed_for_basket,
    basket_requires_cod_rail,
    filter_menu_for_basket,
    method_allowed_for_basket,
    paid_products,
)
from business_app.utils.exceptions import ValidationError
from business_app.utils.translations import get_translation
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared.enums import PaymentMethod

REFUSAL_KEY = "api.orders.error.payment_method_not_offered_for_items"
WATER = SimpleNamespace(id=1, cash_only=False)
PUMP = SimpleNamespace(id=2, cash_only=True)
MENU = [
    {"method": "cash", "name": "Cash on Delivery"},
    {"method": "click", "name": "Click"},
    {"method": "business_account", "name": "Business Account"},
]


def test_paid_products_skip_free_reward_lines_of_either_shape():
    dict_lines = [{"product": WATER, "quantity": 2}, {"product": PUMP, "quantity": 1, "is_reward_item": True}]
    row_lines = [
        SimpleNamespace(product=PUMP, is_reward_item=True),
        SimpleNamespace(product=WATER, is_reward_item=False),
    ]

    assert paid_products(dict_lines) == [WATER]
    assert paid_products(row_lines) == [WATER]


def test_a_cash_only_product_requires_the_cod_rail():
    assert basket_requires_cod_rail([WATER, PUMP]) is True
    assert basket_requires_cod_rail([WATER]) is False
    assert basket_requires_cod_rail([]) is False


@pytest.mark.parametrize("method", ["cash", PaymentMethod.CASH])
def test_cash_is_allowed_for_a_pump_basket(method):
    assert method_allowed_for_basket(method, [PUMP]) is True


@pytest.mark.parametrize("method", ["click", "card", "business_account", PaymentMethod.PAYME, None])
def test_every_other_rail_is_refused_for_a_pump_basket_and_allowed_for_water(method):
    assert method_allowed_for_basket(method, [WATER, PUMP]) is False
    assert method_allowed_for_basket(method, [WATER]) is True


def test_the_menu_keeps_cash_only_and_says_the_basket_restricted_it():
    menu, restricted = filter_menu_for_basket(MENU, [WATER, PUMP])

    assert [m["method"] for m in menu] == ["cash"]
    assert restricted is True


def test_a_water_basket_leaves_the_menu_as_it_is():
    menu, restricted = filter_menu_for_basket(MENU, [WATER])

    assert menu == MENU
    assert restricted is False


def test_a_menu_that_already_held_only_cash_is_not_restricted_by_the_basket():
    """`basket_restricted` says the basket took a method off; nothing was taken here."""
    menu, restricted = filter_menu_for_basket(MENU[:1], [PUMP])

    assert menu == MENU[:1]
    assert restricted is False


def test_a_menu_the_cod_cap_left_without_cash_is_emptied_by_the_basket():
    """The operator bot shows `no_rails_basket` on an empty menu the basket caused."""
    assert filter_menu_for_basket(MENU[1:], [PUMP]) == ([], True)


def test_an_empty_menu_from_another_rule_is_not_blamed_on_the_basket():
    assert filter_menu_for_basket([], [PUMP]) == ([], False)


def test_the_write_guard_refuses_a_non_cash_rail_with_its_code(app):
    with app.test_request_context():
        assert_method_allowed_for_basket("cash", [PUMP])
        assert_method_allowed_for_basket("click", [WATER])
        with pytest.raises(ValidationError) as refused:
            assert_method_allowed_for_basket("click", [WATER, PUMP])

        assert refused.value.message == get_translation(REFUSAL_KEY)

    assert refused.value.error_code == "PAYMENT_METHOD_NOT_OFFERED_FOR_ITEMS"


def test_the_customer_refusal_never_names_cash_or_a_reason():
    """§6.27 row 1: perk-toned, no reason, no "cash", no call, no price digits."""
    row = BACKEND_TRANSLATIONS[REFUSAL_KEY]

    assert row["en"] == "Please choose another payment method for this order."
    assert row["uz"] == "Bu buyurtma uchun boshqa to'lov usulini tanlang."
    assert row["ru"] == "Для этого заказа выберите другой способ оплаты."
    for text in row.values():
        lowered = text.lower()
        assert not any(word in lowered for word in ("cash", "naqd", "налич", "call", "qo'ng'iroq", "звон"))
        assert not any(ch.isdigit() for ch in text)
