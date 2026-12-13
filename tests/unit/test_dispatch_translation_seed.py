"""The dispatch panel's delivery-plan copy (owner decision D13) is seeded in step with the panel.

`scripts/seed_dispatch_translations.py` seeds `(uz, ru, en)` rows for `DriverRoutePanel.jsx`. Once a row is seeded,
i18next serves it instead of the JSX default, so:

- every key the panel's planned-arrival / finish copy uses has a row;
- the three languages carry the same `{{placeholder}}` set (a row without `{{time}}` silently drops the time);
- the Russian rows contain no Latin letters (placeholders excepted);
- the seeded English equals the JSX default byte for byte.

It also pins that importing the seed writes nothing (the DB work sits behind a `__main__` guard).
"""

import re
from pathlib import Path

import pytest

from scripts import seed_dispatch_translations

ROOT = Path(__file__).resolve().parents[2]
PANEL = ROOT / "admin_ui" / "src" / "components" / "dispatch" / "DriverRoutePanel.jsx"
SEED = ROOT / "scripts" / "seed_dispatch_translations.py"

D13_KEYS = (
    "ui.dispatch.finish_at",
    "ui.dispatch.planned_estimate_hint",
    "ui.dispatch.arrival_tomorrow",
    "ui.dispatch.arrival_later",
    "ui.dispatch.arrival_rolled_hint",
)

_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")
# t('key', 'default' ...) or t('key', "default" ...), the key and the default possibly on their own lines.
_CALL = re.compile(r"""(?<![\w.$])t\(\s*(['"])([\w.:]+)\1\s*,\s*(['"])((?:\\.|(?!\3).)*)\3""", re.S)


def _js_defaults():
    source = PANEL.read_text(encoding="utf-8")
    defaults = {}
    for match in _CALL.finditer(source):
        quote, raw = match.group(3), match.group(4)
        defaults[match.group(2)] = raw.replace("\\" + quote, quote).replace("\\\\", "\\")
    return defaults


@pytest.mark.unit
@pytest.mark.parametrize("key", D13_KEYS)
def test_key_is_seeded_in_three_non_empty_languages(key):
    assert key in seed_dispatch_translations.KEYS, f"{key} has no seeded row"
    uz, ru, en = seed_dispatch_translations.KEYS[key]
    for lang, value in (("uz", uz), ("ru", ru), ("en", en)):
        assert isinstance(value, str) and value.strip(), f"{key}:{lang} empty"


@pytest.mark.unit
@pytest.mark.parametrize("key", D13_KEYS)
def test_placeholders_match_across_languages(key):
    uz, ru, en = seed_dispatch_translations.KEYS[key]
    wanted = set(_PLACEHOLDER.findall(en))
    assert set(_PLACEHOLDER.findall(uz)) == wanted, f"{key} uz {uz!r}"
    assert set(_PLACEHOLDER.findall(ru)) == wanted, f"{key} ru {ru!r}"


@pytest.mark.unit
@pytest.mark.parametrize("key", D13_KEYS)
def test_russian_has_no_latin_letters(key):
    _, ru, _ = seed_dispatch_translations.KEYS[key]
    assert not re.search(r"[A-Za-z]", _PLACEHOLDER.sub("", ru)), f"{key} ru {ru!r}"


@pytest.mark.unit
@pytest.mark.parametrize("key", D13_KEYS)
def test_seeded_english_equals_the_panel_default(key):
    defaults = _js_defaults()
    assert key in defaults, f"{key} has no t('{key}', '<default>') call in DriverRoutePanel.jsx"
    assert seed_dispatch_translations.KEYS[key][2] == defaults[key]


@pytest.mark.unit
def test_importing_the_seed_writes_nothing():
    source = SEED.read_text(encoding="utf-8")
    assert 'if __name__ == "__main__":' in source
    before_guard = source.split('if __name__ == "__main__":')[0]
    assert not re.search(r"^(app\s*=|with\s|\s*main\(\))", before_guard, re.M)
