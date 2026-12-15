"""Guards for scripts/seed_ui_settings_translations.py, the admin Settings page's copy (spec 2026-12-13 §7).

The seed is read as data (no app context: its side effect is behind its `__main__` guard) and the page's source
through the same extractor the other admin-UI seed pins use, so:
* every registered setting and group has en/uz/ru, and the seeded English IS the registry's, byte for byte;
* every literal `t('settings:...', '...')` key the page renders is seeded, with its fallback as the English;
* the families settingWords.js builds from the registry are the ones the seed writes.
The last test runs the seed against the test database and reads it back through the endpoint the admin UI loads.
"""

import re

import pytest

from shared.settings import GROUPS, REGISTRY
from shared.settings.types import SERVICES
from tests.unit.test_place_group_translation_seeds import (
    _JS_STRING,
    REPO_ROOT,
    _i18next_placeholders,
    _load,
    _source,
    _unquote_js,
)

SEED = "seed_ui_settings_translations"
LANGUAGES = {"en", "uz", "ru"}
PAGE_DIR = REPO_ROOT / "admin_ui" / "src" / "pages" / "settings"
_CALL = re.compile(
    r"""\bt\(\s*(['"])settings:([A-Za-z0-9_.]+)\1\s*,\s*({s}(?:\s*\+\s*{s})*)""".format(s=_JS_STRING), re.S
)
_ANY_LITERAL_KEY = re.compile(r"""['"]settings:([A-Za-z0-9_.]+)['"]""")


@pytest.fixture(scope="module")
def seed():
    return _load(SEED)


@pytest.fixture(scope="module")
def table(seed):
    return seed.build_table()


def _page_sources():
    return {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted(PAGE_DIR.iterdir())
        if path.suffix in (".js", ".jsx") and ".test." not in path.name
    }


def _page_fallbacks():
    """`{key: {fallback, ...}}` of every literal `t('settings:key', 'English')` call on the page."""
    found = {}
    for text in _page_sources().values():
        for _, key, expr in _CALL.findall(text):
            english = "".join(_unquote_js(literal) for literal in re.findall(_JS_STRING, expr, re.S))
            found.setdefault(key, set()).add(english)
    return found


@pytest.mark.unit
def test_seed_side_effect_is_behind_a_main_guard():
    src = _source(SEED)
    assert 'if __name__ == "__main__":' in src
    assert "main()" not in src.split('if __name__ == "__main__":')[0].replace("def main()", "")


@pytest.mark.unit
def test_every_key_has_all_three_languages(table):
    assert set(table) == LANGUAGES
    assert set(table["uz"]) == set(table["en"]) == set(table["ru"])
    for language, rows in table.items():
        for key, value in rows.items():
            assert value.strip(), f"{key}:{language}"


@pytest.mark.unit
def test_every_registered_setting_is_seeded_with_the_registrys_english(table):
    for key, definition in REGISTRY.items():
        assert table["en"][f"setting.{key}.label"] == definition.label, key
        assert table["en"][f"setting.{key}.description"] == definition.description, key
        if definition.warning:
            assert table["en"][f"setting.{key}.warning"] == definition.warning, key
        for language in ("uz", "ru"):
            assert table[language][f"setting.{key}.label"] != definition.label, f"{key}:{language} is English"


@pytest.mark.unit
def test_every_group_and_its_links_are_seeded_with_the_registrys_english(table):
    for group in GROUPS:
        assert table["en"][f"group.{group.id}.label"] == group.label
        assert table["en"][f"group.{group.id}.description"] == group.description
        for page in group.related_pages:
            assert table["en"][f"group.{group.id}.link.{page.slug}"] == page.label


@pytest.mark.unit
def test_every_section_unit_and_service_the_page_can_show_is_seeded(seed, table):
    for definition in REGISTRY.values():
        assert f"section.{definition.group}.{seed.section_slug(definition.section)}" in table["en"], definition.key
        if definition.unit:
            assert table["en"][f"unit.{definition.unit}"] == definition.unit
    for service in SERVICES:
        assert f"service.{service}" in table["en"], service


@pytest.mark.unit
def test_service_english_is_the_pages_service_labels(table):
    source = (PAGE_DIR / "settingValues.js").read_text(encoding="utf-8")
    labels = dict(re.findall(r"\[\s*'([a-z_]+)'\s*,\s*'([^']+)'\s*\]", source.split("SERVICE_LABELS", 1)[1]))
    assert set(SERVICES) <= set(labels), "SERVICE_LABELS lost a service"
    for service in SERVICES:
        assert table["en"][f"service.{service}"] == labels[service], service


@pytest.mark.unit
def test_every_literal_key_the_page_renders_is_seeded_with_its_fallback(seed, table):
    fallbacks = _page_fallbacks()
    assert fallbacks, "no t('settings:...') call found: did the page move?"
    for key, englishes in fallbacks.items():
        assert len(englishes) == 1, f"{key} has two different fallbacks: {sorted(englishes)}"
        assert key in table["en"], f"unseeded page key: {key}"
        assert table["en"][key] == next(iter(englishes)), key
    literal_keys = {key for text in _page_sources().values() for key in _ANY_LITERAL_KEY.findall(text)}
    assert not literal_keys - set(fallbacks), f"a call without an English fallback: {literal_keys - set(fallbacks)}"
    assert not set(seed.CHROME) - set(fallbacks), f"seeded but never rendered: {set(seed.CHROME) - set(fallbacks)}"


@pytest.mark.unit
def test_the_registry_families_are_the_ones_the_page_builds():
    words = (PAGE_DIR / "settingWords.js").read_text(encoding="utf-8")
    for family in (
        "settings:setting.${setting.key}.label",
        "settings:setting.${setting.key}.description",
        "settings:setting.${setting.key}.warning",
        "settings:group.${group.id}.label",
        "settings:group.${group.id}.description",
        "settings:group.${group.id}.link.${link.slug}",
        "settings:section.${groupId}.${sectionSlug(section)}",
        "settings:unit.${setting.unit}",
        "settings:service.${service}",
    ):
        assert family in words, f"settingWords.js no longer reads {family}"


@pytest.mark.unit
def test_section_english_matches_the_pages_humanize_examples(seed):
    """settingWords.js documents `cash_on_delivery` -> "Cash on delivery"; settingValues.js the slug rule."""
    assert seed.section_english("cash_on_delivery") == "Cash on delivery"
    assert seed.section_slug("Cash on delivery") == "cash_on_delivery"
    assert seed.section_slug("") == "general"


@pytest.mark.unit
def test_placeholders_are_identical_in_every_language(table):
    for key, english in table["en"].items():
        for language in ("uz", "ru"):
            assert _i18next_placeholders(table[language][key]) == _i18next_placeholders(english), f"{key}:{language}"


@pytest.mark.unit
def test_no_stale_copy_for_a_setting_that_is_not_registered(seed):
    from ui_settings_translations import BY_GROUP

    assert set(BY_GROUP) == {group.id for group in GROUPS}
    for group_id, module in BY_GROUP.items():
        registered = {key for key, definition in REGISTRY.items() if definition.group == group_id}
        stale = set(module.SETTINGS) - registered
        assert not stale, f"{group_id}: copy for settings nothing registers: {sorted(stale)}"


@pytest.mark.unit
def test_a_registered_setting_without_copy_stops_the_seed(seed, monkeypatch):
    from ui_settings_translations import orders

    monkeypatch.setattr(orders, "SETTINGS", {})
    with pytest.raises(seed.MissingTranslation, match="MIN_ORDER_AMOUNT"):
        seed.build_table()


@pytest.mark.integration
def test_the_seed_is_idempotent_and_the_admin_ui_loads_it(app, db, seed, table):
    from business_app.models.translation import Translation

    seed.seed_ui_settings_translations()
    seed.seed_ui_settings_translations()

    rows = Translation.query.filter_by(category="ui_settings").count()
    assert rows == sum(len(values) for values in table.values())

    client = app.test_client(use_cookies=False)
    for language in ("en", "uz", "ru"):
        served = client.get(f"/api/v1/translations/{language}/settings").get_json()
        assert served["setting.MIN_ORDER_AMOUNT.label"] == table[language]["setting.MIN_ORDER_AMOUNT.label"]
        assert served["page.title"] == table[language]["page.title"]
