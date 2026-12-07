"""The Contracts page's address-binding copy is seeded, in three languages, and says what the page says
(spec 2026-12-07 §6). Every admin-UI call passes an inline English fallback, so an unseeded key degrades silently to
English for a ru/uz admin; this pins the rows, and that the seeded `en` is the call site's fallback byte for byte.

Data only: nothing here opens an app context or touches a database.
"""

import re
from collections import defaultdict
from pathlib import Path

import pytest

from scripts.seed_backend_translations import BACKEND_TRANSLATIONS, _category_for
from tests.unit.test_place_group_translation_seeds import _JS_PAIR, _JS_STRING, _i18next_placeholders, _unquote_js

REPO_ROOT = Path(__file__).resolve().parents[2]
UI_FILES = ("src/pages/CorporateContracts.js", "src/components/corporate/ContractAddressesModal.jsx")
_LITERAL = re.compile(r"""['"](ui\.corporate\.addresses\.[a-z_]+)['"]""")


def _sources():
    return [(REPO_ROOT / "admin_ui" / rel).read_text(encoding="utf-8") for rel in UI_FILES]


def _used_keys():
    return sorted({key for text in _sources() for key in _LITERAL.findall(text)})


def _fallbacks():
    found = defaultdict(set)
    for text in _sources():
        for _, key, expr in _JS_PAIR.findall(text):
            found[key].add("".join(_unquote_js(lit) for lit in re.findall(_JS_STRING, expr, re.S)))
    return found


@pytest.mark.unit
def test_the_page_uses_the_address_keys():
    assert len(_used_keys()) >= 10, "no ui.corporate.addresses keys found — did the files move?"


@pytest.mark.unit
@pytest.mark.parametrize("key", _used_keys())
def test_key_is_seeded_in_three_languages_with_the_call_sites_english(key):
    row = BACKEND_TRANSLATIONS.get(key)
    assert row is not None, f"{key} is not seeded"
    for lang in ("en", "uz", "ru"):
        assert isinstance(row[lang], str) and row[lang].strip(), (key, lang)
    assert _category_for(key) == "ui"
    assert _fallbacks()[key] == {row["en"]}, key
    tokens = _i18next_placeholders(row["en"])
    assert _i18next_placeholders(row["uz"]) == tokens == _i18next_placeholders(row["ru"]), key
