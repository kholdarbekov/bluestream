"""The Support Inbox's copy is seeded, in three languages, and says what the page says.

Every admin-UI call passes an inline English fallback, so an unseeded key degrades silently to
English for a ru/uz admin and nothing fails. The seeded `en` value must be the call site's
fallback byte for byte, or the page changes wording the moment the seed runs.

The owner is `TRANSLATIONS` in scripts/seed_support_inbox_translations.py (category `ui`); the
Telegram tab's older keys are in scripts/seed_backend_translations.py.
Data only: nothing here opens an app context or touches a database.
"""
import re
from pathlib import Path

import pytest

from scripts.seed_support_inbox_translations import TRANSLATIONS
from tests.unit.test_place_group_translation_seeds import (
    _JS_STRING,
    _i18next_placeholders,
    _unquote_js,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED = REPO_ROOT / "scripts" / "seed_support_inbox_translations.py"
BACKEND_SEED = REPO_ROOT / "scripts" / "seed_backend_translations.py"
UI_SRC = REPO_ROOT / "admin_ui" / "src"
SOURCES = sorted((UI_SRC / "components" / "support").glob("*.js*")) + [UI_SRC / "pages" / "SupportInbox.js"]

# The strings the video-on-demand player and the distinct failure states render.
PLAYER_KEYS = {
    "ui.support.play_video",
    "ui.support.play_video_size",
    "ui.support.attachment_load_failed",
    "ui.support.retry",
    "ui.support.media_cant_play",
}

EMAIL_TAB_KEYS = {
    f"ui.support.{name}"
    for name in (
        "tab_telegram tab_email email_search_placeholder unknown_sender matches_customer sender_not_verified cc "
        "show_quoted hide_quoted delivery_pending email_cut email_cut_see_gmail email_see_gmail email_ask_resend "
        "attachment_not_saved reply_placeholder reply_goes_to no_reply_address reply_file_limit "
        "reply_file_limit_count reply_unknown reply_unknown_hint reply_new_email reply_new_email_hint "
        "reply_to_address reply_send_again "
        "mark_spam mark_spam_confirm not_spam show_spam"
    ).split()
}

_KEY = re.compile(r"""['"](ui\.support\.[a-z_]+)['"]""")
# t('key', 'English'), t('key', { defaultValue: 'English' }) and ['key', 'English'].
_FALLBACK = re.compile(
    r"""['"](ui\.support\.[a-z_]+)['"]\s*,\s*(?:\{[^{}]*?defaultValue:\s*)?(%s)""" % _JS_STRING,
    re.S,
)


def _rendered():
    """(every key the page names, key -> every fallback it passes for it). A set, so drift shows up."""
    keys, fallbacks = set(), {}
    for path in SOURCES:
        source = path.read_text(encoding="utf-8")
        keys.update(_KEY.findall(source))
        for key, literal in _FALLBACK.findall(source):
            fallbacks.setdefault(key, set()).add(_unquote_js(literal))
    return keys, fallbacks


@pytest.mark.unit
def test_importing_the_seed_does_not_write():
    assert 'if __name__ == "__main__":' in SEED.read_text(encoding="utf-8")


@pytest.mark.unit
def test_the_page_renders_every_player_and_email_tab_key():
    assert PLAYER_KEYS | EMAIL_TAB_KEYS <= _rendered()[0]


@pytest.mark.unit
def test_every_key_the_page_renders_is_seeded():
    backend = BACKEND_SEED.read_text(encoding="utf-8")
    missing = {key for key in _rendered()[0] - set(TRANSLATIONS["en"]) if f"'{key}': _ui_tr(" not in backend}
    assert not missing
    assert EMAIL_TAB_KEYS <= set(TRANSLATIONS["en"])


@pytest.mark.unit
def test_every_seeded_key_has_its_fallback_as_english():
    keys, fallbacks = _rendered()
    for key in keys & set(TRANSLATIONS["en"]):
        assert fallbacks.get(key) == {TRANSLATIONS["en"][key]}, key


@pytest.mark.unit
@pytest.mark.parametrize("language", ["uz", "ru"])
def test_every_language_carries_the_same_keys_and_interpolation_tokens(language):
    assert set(TRANSLATIONS[language]) == set(TRANSLATIONS["en"])
    for key, english in TRANSLATIONS["en"].items():
        value = TRANSLATIONS[language][key]
        assert isinstance(value, str) and value.strip(), (key, language)
        assert _i18next_placeholders(value) == _i18next_placeholders(english), (key, language)
