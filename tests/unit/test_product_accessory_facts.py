"""The two product facts: a category kind (water / accessory) and the cash-only / suggested flags."""

from business_app.models.product import Product, ProductCategory
from tests.integration._van_stock_helpers import make_accessory

HIDDEN_KEYS = ("cash_only", "suggest_at_checkout")


def test_is_accessory_and_its_sql_twin_agree(db, sample_product):
    acc = make_accessory(db, tryout=True)
    ids = {p.id for p in Product.query.filter(Product.is_accessory)}
    assert ids == {acc.id} and acc.is_accessory and not sample_product.is_accessory
    assert {p.id for p in Product.query.filter(Product.price_change_eligible)} == {sample_product.id}
    assert acc.price_change_eligible is False and sample_product.price_change_eligible is True


def test_the_derived_properties(db, sample_product):
    acc = make_accessory(db, tryout=True, cash_only=True)
    assert (acc.is_subscribable, acc.tryout_eligible, acc.click_receipt_risk) == (False, False, False)
    sample_product.cash_only = True
    assert sample_product.is_subscribable is False  # cash-only water is not subscribable either


def test_a_new_category_is_water_and_publishes_its_kind(db):
    cat = ProductCategory(name="Suv")
    db.session.add(cat)
    db.session.flush()
    assert cat.kind == "water" and cat.to_dict()["kind"] == "water"


def test_the_flags_default_off(db, sample_product):
    assert sample_product.cash_only is False and sample_product.suggest_at_checkout is False


def test_customer_payloads_never_carry_the_accessory_flags(db):
    acc = make_accessory(db, tryout=True, cash_only=True, suggest=True)
    for payload in (acc.to_dict(), acc.to_dict(include_all_translations=True), acc.to_dict_multilingual()):
        for key in HIDDEN_KEYS:
            assert key not in payload
    assert acc.to_dict()["size"] is None
