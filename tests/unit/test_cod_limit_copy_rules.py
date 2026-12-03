"""B11: the customer-facing COD debt-limit copy never names cash, never says "call", carries no price digits.

Reads the real seeded dicts (never a copy of them). The placeholder sets and the English strings are hard-coded:
a test that read them from the dicts would pass whatever the dicts said.
"""

import re
from string import Formatter

import pytest

from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from scripts.seed_place_group_telegram_translations import KEYS
from scripts.seed_prepayment_translations import PREPAYMENT_TRANSLATIONS

LANGUAGES = ("uz", "ru", "en")

PERSON = "telegram.orders.cod_restricted_person"
HAS_DEBTS = "telegram.orders.cod_restricted_has_debts"
PLACE = "telegram.orders.cod_restricted_place"
UNAVAILABLE = "telegram.orders.cod_restricted_unavailable"
SUBJECT = "telegram.orders.cod_restricted_subject"
PUSH = "telegram.orders.cod_restricted_push"
SKIP = "api.subscriptions.skip_reason.cod_debt_limit"

# key -> (the table that seeds it, its placeholders, the English copy from spec 2026-12-02 §16)
ROWS = {
    PERSON: (
        PREPAYMENT_TRANSLATIONS,
        {"net_debt_total", "threshold"},
        "Card payment is ready for this order. Pay-on-delivery returns once your open balance of {net_debt_total} "
        "so'm is settled (limit: {threshold} so'm).",
    ),
    HAS_DEBTS: (
        PREPAYMENT_TRANSLATIONS,
        {"active_debt_count"},
        "Card payment is ready for this order. Pay-on-delivery returns once your {active_debt_count} open "
        "deliveries are settled.",
    ),
    PLACE: (
        KEYS,
        {"place_active_cod_debt_count"},
        "Card payment is ready for this order. Pay-on-delivery returns once the {place_active_cod_debt_count} open "
        "deliveries at this address are settled.",
    ),
    UNAVAILABLE: (
        PREPAYMENT_TRANSLATIONS,
        set(),
        "Card payment is ready for this order. Pay-on-delivery will be back soon.",
    ),
    SUBJECT: (PREPAYMENT_TRANSLATIONS, set(), "Pay-on-delivery is on hold"),
    PUSH: (
        PREPAYMENT_TRANSLATIONS,
        {"net_debt_total", "threshold"},
        "Pay-on-delivery returns once your open balance of {net_debt_total} so'm is settled (limit: {threshold} so'm).",
    ),
    SKIP: (
        BACKEND_TRANSLATIONS,
        set(),
        "pay-on-delivery is on hold until your open deliveries are settled",
    ),
}
CASES = [(key, language) for key in ROWS for language in LANGUAGES]


def _placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in Formatter().parse(text) if name}


@pytest.mark.parametrize("key, language", CASES)
def test_the_copy_never_names_cash_or_tells_the_customer_to_call(key, language):
    text = ROWS[key][0][key][language]

    assert not re.search(r"(?i)naqd|наличн|cash", text)
    assert not re.search(r"\bCOD\b", text)
    assert not re.search(r"(?i)call|qo'ng'iroq|qo\\'ng\\'iroq|позвон", text)


@pytest.mark.parametrize("key, language", CASES)
def test_the_copy_has_no_price_digits_only_live_placeholders(key, language):
    text = ROWS[key][0][key][language]

    assert not re.search(r"\d", re.sub(r"\{[^}]*\}", "", text))


@pytest.mark.parametrize("key, language", CASES)
def test_the_placeholders_are_the_ones_the_callers_pass(key, language):
    table, placeholders, _ = ROWS[key]

    assert _placeholders(table[key][language]) == placeholders


@pytest.mark.parametrize("key", sorted(ROWS))
def test_the_english_copy_is_the_spec_copy_verbatim(key):
    table, _, english = ROWS[key]

    assert table[key]["en"] == english
