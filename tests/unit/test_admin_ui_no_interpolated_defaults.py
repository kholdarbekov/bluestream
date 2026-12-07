"""Admin copy carries its numbers (owner-decisions batch 2026-12-04, O5).

`t('ui.orders.x', `Collect ${amount} UZS …`)` puts the amount only in the English DEFAULT. Once the key's row is
seeded, i18next serves the row and the amount is gone, in every language. The one rule: a value travels as an
i18next interpolation var (`t(key, 'Collect {{amount}} UZS …', { amount })`) and the seeded rows carry the same
`{{…}}` placeholders. This static scan of `admin_ui/src` (tests excluded) keeps it true:

(a) no `t('key', `…${…}…`)` and no `t('key', { …, defaultValue: `…${…}…` })` call: the default is never built by JS
    interpolation;
(b) for every literal default carrying a placeholder, `t('key', '…{{x}}…')` or `t('key', { …, defaultValue:
    '…{{x}}…' })`, whose key is seeded by `scripts/seed_backend_translations.py` or
    `scripts/seed_customer_link_translations.py`, the seeded en row equals the default byte for byte and every
    language's row carries exactly the default's placeholders.
"""

import re
from pathlib import Path

from scripts import seed_backend_translations, seed_customer_link_translations

ROOT = Path(__file__).resolve().parents[2]
ADMIN_SRC = ROOT / "admin_ui" / "src"
LANGUAGES = ("en", "uz", "ru")

# The key, then the default: the second argument, or the `defaultValue` of an options object.
_KEY = r"""(?<![\w.$])t\(\s*(['"])([\w.:]+)\1\s*,\s*(?:\{[^}]*?\bdefaultValue\s*:\s*)?"""
_INTERPOLATED_DEFAULT = re.compile(_KEY + r"`[^`]*\$\{", re.S)
_LITERAL_DEFAULT = re.compile(_KEY + r"""(['"`])((?:\\.|(?!\3).)*)\3""", re.S)
_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def _sources():
    for path in sorted(ADMIN_SRC.rglob("*")):
        if path.suffix not in (".js", ".jsx") or "__tests__" in path.parts or ".test." in path.name:
            continue
        yield path, path.read_text(encoding="utf-8")


def _where(path, source, offset):
    return f"{path.relative_to(ROOT)}:{source.count(chr(10), 0, offset) + 1}"


def _seeded_ui_rows():
    """{key: {lang: text}} of the two seeds' admin rows; a locale left None is seeded as the English text."""
    rows = {}
    for value in vars(seed_backend_translations).values():
        if not isinstance(value, dict):
            continue
        for key, row in value.items():
            if isinstance(key, str) and key.startswith("ui.") and isinstance(row, dict) and "en" in row:
                rows[key] = {lang: row.get(lang) or row["en"] for lang in LANGUAGES}
    for key, (en, uz, ru) in seed_customer_link_translations.KEYS.items():
        rows[key] = {"en": en, "uz": uz, "ru": ru}
    return rows


def test_no_admin_call_builds_its_default_by_js_interpolation():
    hits = [
        _where(path, source, match.start())
        for path, source in _sources()
        for match in _INTERPOLATED_DEFAULT.finditer(source)
    ]
    assert hits == []


def _placeholder_gaps(key, default, row):
    wanted = set(_PLACEHOLDER.findall(default))
    gaps = [f"{key} en {row['en']!r} != {default!r}"] if row["en"] != default else []
    gaps += [
        f"{key} {lang} lacks {sorted(wanted)}"
        for lang in LANGUAGES
        if set(_PLACEHOLDER.findall(row[lang])) != wanted
    ]
    return gaps


def test_seeded_rows_carry_the_call_sites_placeholders():
    rows = _seeded_ui_rows()
    gaps = []
    for path, source in _sources():
        for match in _LITERAL_DEFAULT.finditer(source):
            key, default = match.group(2), match.group(4)
            if key not in rows or not _PLACEHOLDER.search(default):
                continue
            gaps += [f"{_where(path, source, match.start())} {gap}" for gap in _placeholder_gaps(key, default, rows[key])]
    assert gaps == []
