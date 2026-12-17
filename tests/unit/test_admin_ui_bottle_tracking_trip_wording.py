"""The office says "trip" (reys / рейс), never "session" (sessiya / сессия), for a driver's trip.

Design G5 / controller ruling 6 of docs/superpowers/specs/2026-11-25-trip-products-uniform-design.md: the
`bottle_tracking` namespace and its inline fallbacks in admin_ui/src/pages/BottleTracking.js are swept. Cash-session
copy (`ui.orders.cash_session_will_reopen`, staff cash reconciliation) is a different "session" and lives in other
seeds; this guard reads only the bottle_tracking seed and page.
"""

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "scripts" / "seed_ui_bottle_tracking_translations.py"
PAGE = ROOT / "admin_ui" / "src" / "pages" / "BottleTracking.js"

# The keys that carried "session" before the sweep (their NAMES stay: renaming a key breaks the old admin UI that is
# live until the new one deploys).
SWEPT_KEYS = (
    "session_force_closed",
    "force_close_failed",
    "tab_sessions",
    "session_detail_title",
    "force_close_title",
    "reason_placeholder",
)

SESSION_WORD = re.compile(r"session|sessiya|сесси", re.IGNORECASE)


def _catalog():
    spec = importlib.util.spec_from_file_location("_seed_bottle_tracking", SEED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.UI_BOTTLE_TRACKING_TRANSLATIONS


def _inline_fallbacks():
    """{key: defaultValue} for every `t('key', { defaultValue: '...' ...` call of the page, in either quote (a text
    with an apostrophe is written in double quotes)."""
    source = PAGE.read_text(encoding="utf-8")
    calls = re.findall(
        r"""t\('([a-z_0-9]+)',\s*\{[^}]*?defaultValue:\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")""", source
    )
    return {key: single or double for key, single, double in calls}


def test_no_seeded_bottle_tracking_value_says_session():
    offenders = {
        (lang, key): value
        for lang, pairs in _catalog().items()
        for key, value in pairs.items()
        if SESSION_WORD.search(value)
    }
    assert not offenders, f"A trip is a trip/reys/рейс in the office copy: {offenders}"


def test_no_inline_fallback_says_session():
    offenders = {k: v for k, v in _inline_fallbacks().items() if SESSION_WORD.search(v)}
    assert not offenders, f"Inline fallbacks must say trip: {offenders}"


def test_every_swept_key_is_seeded_in_all_three_languages_and_en_equals_the_fallback():
    catalog = _catalog()
    fallbacks = _inline_fallbacks()
    for key in SWEPT_KEYS:
        for lang in ("en", "uz", "ru"):
            assert catalog[lang].get(key), f"{key} missing in {lang}"
        assert fallbacks[key] == catalog["en"][key], key


def test_the_trip_vocabulary_is_seeded():
    catalog = _catalog()
    assert catalog["en"]["tab_sessions"] == "Driver trips"
    assert catalog["uz"]["tab_sessions"] == "Haydovchi reyslari"
    assert catalog["ru"]["tab_sessions"] == "Рейсы водителей"
    assert catalog["en"]["force_close_title"] == "Force close trip"
    assert catalog["uz"]["force_close_title"] == "Reysni majburan yopish"


def test_the_new_trip_line_keys_are_seeded_and_equal_the_page_fallbacks():
    catalog = _catalog()
    fallbacks = _inline_fallbacks()
    new_keys = (
        "trip_col_loaded", "trip_col_delivered", "trip_col_on_board", "trip_col_empties", "trip_col_returned",
        "trip_col_returned_tooltip", "trip_col_discrepancy",
        "detail_loaded", "detail_delivered", "detail_sent", "detail_received", "detail_on_board", "detail_free",
        "detail_empties_label", "detail_empties", "detail_returned_full_and_empty", "detail_returned",
        "detail_discrepancy",
        "force_close_loaded_lines", "force_close_returnable_returned_label", "force_close_line_returned_label",
    )
    for key in new_keys:
        for lang in ("en", "uz", "ru"):
            assert catalog[lang].get(key), f"{key} missing in {lang}"
        assert fallbacks[key] == catalog["en"][key], key


def test_the_staged_only_empties_keys_are_gone_from_the_seed():
    gone = (
        "empties_group", "empties_collected", "empties_returned", "empties_discrepancy", "combined_tag",
        "force_close_empties_returned_label", "line_free", "line_loaded", "line_delivered", "line_on_board",
        "line_returned", "line_discrepancy",
    )
    for lang, pairs in _catalog().items():
        for key in gone:
            assert key not in pairs, f"{key} still seeded in {lang}"


def test_the_office_action_keys_are_seeded_and_equal_the_page_fallbacks():
    """Cancel transfer and Take off this trip (spec 2026-12-16 §5.4)."""
    catalog = _catalog()
    fallbacks = _inline_fallbacks()
    new_keys = (
        "cancel_transfer", "cancel_transfer_text", "transfer_cancelled", "office_cancelled", "office_cancelled_by",
        "transfer_not_pending", "take_off_trip", "take_off_trip_text", "taken_off_trip", "take_off_has_stops",
        "take_off_not_member",
    )
    for key in new_keys:
        placeholders = set(re.findall(r"\{\{(\w+)\}\}", catalog["en"][key]))
        for lang in ("en", "uz", "ru"):
            assert catalog[lang].get(key), f"{key} missing in {lang}"
            assert set(re.findall(r"\{\{(\w+)\}\}", catalog[lang][key])) == placeholders, f"{key}:{lang}"
        assert fallbacks[key] == catalog["en"][key], key
