"""The Orders page's accessory copy (spec 2026-11-18 §6.4, §6.5, §6.14, §6.20, §6.27) and the Users page's status
action, seeded in three languages, saying what the page says:
- Create Order's basket-caused empty payment menu (`ui.orders.no_rails_basket`);
- the edit previews' accessory reasons, one row per code the backend publishes as `<code>: <names>` (or a bare code),
  read through ONE helper, admin_ui/src/utils/orderEditReasons.js, keyed by the code;
- the Users row menu's Deactivate (`ui.users.deactivate`), which replaced the "suspended" PUT /admin/users/<id>/status
  refuses.

The owner of the `ui.orders.*` rows is `ADMIN_UI_ORDER_TRANSLATIONS`, of the `ui.users.*` row
`ADMIN_UI_BACKFILL_TRANSLATIONS`, both in scripts/seed_backend_translations.py; their dotted `ui.*` keys land in
category `ui`, and each seeded `en` value must be the call site's fallback byte for byte (the contract of
tests/unit/test_order_awaiting_new_date_ui_translations.py).

Data only: nothing here opens an app context or touches a database.
"""

import re
from collections import defaultdict
from pathlib import Path

import pytest

from scripts.seed_backend_translations import BACKEND_TRANSLATIONS, _category_for
from tests.unit.test_place_group_translation_seeds import (
    _JS_PAIR,
    _JS_STRING,
    _i18next_placeholders,
    _unquote_js,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_UI_SRC = REPO_ROOT / "admin_ui" / "src"
HELPER = ADMIN_UI_SRC / "utils" / "orderEditReasons.js"
REASON_PREFIX = "ui.orders.edit_reason."

# key -> the file that renders it.
KEYS = {
    "ui.orders.no_rails_basket": "pages/Orders.js",
    "ui.orders.edit_reason.cash_only_needs_cash_order": "utils/orderEditReasons.js",
    "ui.orders.edit_reason.cash_only_needs_cash_order_remedy": "utils/orderEditReasons.js",
    "ui.orders.edit_reason.cash_only_items": "utils/orderEditReasons.js",
    "ui.orders.edit_reason.accessory_after_delivery": "utils/orderEditReasons.js",
    "ui.orders.edit_reason.stock_unavailable": "utils/orderEditReasons.js",
    "ui.orders.edit_reason.van_short": "utils/orderEditReasons.js",
    "ui.orders.edit_reason.order_awaiting_staff_approval": "utils/orderEditReasons.js",
    "ui.users.deactivate": "pages/Users.js",
}


def _fallbacks(rel):
    """key -> every inline English fallback the file passes for it. A set, so drift shows up."""
    found = defaultdict(set)
    for _, key, expr in _JS_PAIR.findall((ADMIN_UI_SRC / rel).read_text(encoding="utf-8")):
        found[key].add("".join(_unquote_js(lit) for lit in re.findall(_JS_STRING, expr, re.S)))
    return found


def _business_source():
    return "\n".join(path.read_text(encoding="utf-8") for path in (REPO_ROOT / "business_app").rglob("*.py"))


@pytest.mark.unit
@pytest.mark.parametrize("key", sorted(KEYS))
def test_key_is_seeded_in_three_languages_under_the_shared_ui_category(key):
    row = BACKEND_TRANSLATIONS.get(key)
    assert row is not None, f"{key} is not seeded"
    for lang in ("en", "uz", "ru"):
        # `_ui_tr(en)` alone leaves uz/ru as None, which seeds the ENGLISH text into both.
        assert isinstance(row[lang], str) and row[lang].strip(), (key, lang)
    assert _category_for(key) == "ui"


@pytest.mark.unit
@pytest.mark.parametrize("key", sorted(KEYS))
def test_seeded_english_is_the_call_sites_fallback(key):
    assert _fallbacks(KEYS[key])[key] == {BACKEND_TRANSLATIONS[key]["en"]}, key


@pytest.mark.unit
@pytest.mark.parametrize("key", sorted(KEYS))
def test_translations_keep_every_interpolation_token(key):
    row = BACKEND_TRANSLATIONS[key]
    tokens = _i18next_placeholders(row["en"])
    assert _i18next_placeholders(row["uz"]) == tokens, key
    assert _i18next_placeholders(row["ru"]) == tokens, key


@pytest.mark.unit
def test_every_reason_row_names_a_code_the_backend_publishes_and_the_helper_reads():
    """A row whose code no service writes is dead copy; a code the helper keys but nothing seeds shows English."""
    helper = HELPER.read_text(encoding="utf-8")
    helper_codes = set(re.findall(r"\[\s*'([a-z_]+)',\s*\['" + re.escape(REASON_PREFIX), helper))
    seeded_codes = {key[len(REASON_PREFIX) :] for key in BACKEND_TRANSLATIONS if key.startswith(REASON_PREFIX)}
    assert helper_codes == seeded_codes
    source = _business_source()
    for code in seeded_codes:
        # `"<code>"` or the start of a published `"<code>: …"` string.
        assert re.search(rf"""["']{re.escape(code)}["':]""", source), f"{code}: no service publishes it"
