"""The Phase 3 copy is seeded in three languages, the API English is the service default byte for byte, and the UI
English is the Contracts page fallback byte for byte (plan 2026-12-21 Phase 3, Task 10). Data only."""

import re
from collections import defaultdict
from pathlib import Path

import pytest

from business_app.services.corporate_contract_service import CorporateContractService
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS, CUSTOMER_TYPE_PHASE3_TRANSLATIONS, _category_for
from shared.contract_legal import LEGAL_EDIT_PROBLEMS
from tests.unit.test_place_group_translation_seeds import _JS_PAIR, _JS_STRING, _i18next_placeholders, _unquote_js

pytestmark = pytest.mark.unit
REPO_ROOT = Path(__file__).resolve().parents[2]
UI_FILES = ("src/pages/CorporateContracts.js", "src/components/corporate/ContractEndPreview.jsx")
NEW = CUSTOMER_TYPE_PHASE3_TRANSLATIONS
UI_KEYS = sorted(k for k in NEW if k.startswith("ui."))
_UI_LITERAL = re.compile(r"""['"](ui\.corporate\.(?:legal\.[a-z_]+|ending\.[a-z_]+|locked_hint))['"]""")


@pytest.mark.parametrize("key", sorted(NEW))
def test_seeded_in_three_languages_with_the_same_placeholders(key):
    row = NEW[key]
    for lang in ("en", "uz", "ru"):
        assert isinstance(row[lang], str) and row[lang].strip(), (key, lang)
    assert _category_for(key) == key.split(".")[0]
    for lang in ("uz", "ru"):
        assert set(re.findall(r"{(\w+)}", row[lang])) == set(re.findall(r"{(\w+)}", row["en"])), (key, lang)
        assert _i18next_placeholders(row[lang]) == _i18next_placeholders(row["en"]), (key, lang)
    assert BACKEND_TRANSLATIONS[key] is row


def test_api_english_is_the_service_default():
    copy = CorporateContractService.REFUSAL_COPY
    assert set(copy) <= set(NEW)
    for key, english in copy.items():
        assert NEW[key]["en"] == english, key


def test_every_legal_edit_problem_has_its_refusal_copy():
    """update_contract words a problem as REFUSAL_COPY[f"api.corporate.error.{reason}"]: a reason without copy would
    be a KeyError, a 500, the day LEGAL_EDIT_PROBLEMS grows."""
    wanted = {f"api.corporate.error.{reason}" for reason in LEGAL_EDIT_PROBLEMS}
    assert wanted <= set(CorporateContractService.REFUSAL_COPY)


def test_the_old_merge_key_is_gone():
    assert "api.auth.error.merge_contract_address" not in BACKEND_TRANSLATIONS


def _fallbacks():
    found = defaultdict(set)
    for rel in UI_FILES:
        text = (REPO_ROOT / "admin_ui" / rel).read_text(encoding="utf-8")
        for _, key, expr in _JS_PAIR.findall(text):
            found[key].add("".join(_unquote_js(lit) for lit in re.findall(_JS_STRING, expr, re.S)))
    return found


@pytest.mark.parametrize("key", UI_KEYS)
def test_ui_english_is_the_call_site_fallback(key):
    assert _fallbacks()[key] == {NEW[key]["en"]}, key


def test_every_phase3_ui_key_the_page_renders_is_seeded():
    used = {k for rel in UI_FILES for k in _UI_LITERAL.findall((REPO_ROOT / "admin_ui" / rel).read_text("utf-8"))}
    assert used == set(UI_KEYS)
