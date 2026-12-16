"""The Create Order payment Select's three placeholders are seeded in en, uz and ru (customer-type Phase 0, bug 0a).

`ui.orders.address_required` now shows in a new, always-visible place (the payment Select while no address is chosen),
beside `select_customer_first` and `select_payment_method`. All three were English-only rows, so uz and ru admins saw
English. Data only: nothing here opens an app context or touches a database.
"""

import re
from collections import defaultdict
from pathlib import Path

import pytest

from scripts.seed_backend_translations import ADMIN_UI_ORDER_TRANSLATIONS
from tests.unit.test_place_group_translation_seeds import _JS_PAIR, _JS_STRING, _unquote_js

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_UI_SRC = REPO_ROOT / "admin_ui" / "src"

KEYS = ("ui.orders.address_required", "ui.orders.select_customer_first", "ui.orders.select_payment_method")


def _fallbacks(rel_path) -> dict[str, set[str]]:
    """key -> every inline English fallback `admin_ui/src/<rel_path>` passes for it."""
    found = defaultdict(set)
    text = (ADMIN_UI_SRC / rel_path).read_text(encoding="utf-8")
    for _, key, expr in _JS_PAIR.findall(text):
        found[key].add("".join(_unquote_js(lit) for lit in re.findall(_JS_STRING, expr, re.S)))
    return found


@pytest.mark.unit
@pytest.mark.parametrize("key", KEYS)
def test_payment_select_copy_is_seeded_in_three_languages(key):
    row = ADMIN_UI_ORDER_TRANSLATIONS[key]
    for lang in ("en", "uz", "ru"):
        assert isinstance(row[lang], str) and row[lang].strip(), (key, lang)  # None seeds the English text
    assert row["uz"] != row["en"] and row["ru"] != row["en"]


@pytest.mark.unit
@pytest.mark.parametrize("key", KEYS)
def test_seeded_english_is_the_orders_pages_fallback(key):
    assert _fallbacks("pages/Orders.js")[key] == {ADMIN_UI_ORDER_TRANSLATIONS[key]["en"]}, key
