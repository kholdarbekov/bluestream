"""The address form's reminder line and its "closed" alert are real, trilingual copy (spec 2026-12-08 §5-§6).

`render_translation` never raises: an unseeded key shows the customer a humanised key instead of the reminder.
`telegram.address.form_closed` replaces `telegram.address.flow_timed_out`, which said the form "timed out" and
"nothing was saved": the form no longer times out, and a closed pin-branch form keeps its address.
"""

import re

import pytest

from scripts.seed_backend_translations import BACKEND_TRANSLATIONS, _category_for

LANGUAGES = ("en", "uz", "ru")
KEYS = ("telegram.address.reminder_unfinished", "telegram.address.form_closed")
RETIRED_KEYS = ("telegram.address.flow_timed_out", "telegram.address.flow_timed_out_saved")
_CYRILLIC = re.compile(r"[А-Яа-яЁё]")
_PHONE_COPY = re.compile(r"call|позвон|qo'ng'iroq|qoʻngʻiroq|телефон|telefon", re.IGNORECASE)


@pytest.mark.parametrize("key", KEYS)
def test_seeded_in_all_three_languages_under_the_bots_category_with_no_placeholder(key):
    assert key in BACKEND_TRANSLATIONS, f"{key} has no seed row"
    for language in LANGUAGES:
        copy = BACKEND_TRANSLATIONS[key].get(language)
        assert copy, f"{key} has no {language} copy"
        assert "{" not in copy, f"{key} [{language}] carries a placeholder"
    assert _category_for(key) == "telegram"  # telegram_bot/i18n.py loads ONLY this category


@pytest.mark.parametrize("key", KEYS)
def test_the_russian_copy_is_russian_and_no_copy_says_call(key):
    assert _CYRILLIC.search(BACKEND_TRANSLATIONS[key]["ru"]), f"{key} [ru] carries no Cyrillic"
    for language in LANGUAGES:
        assert not _PHONE_COPY.search(BACKEND_TRANSLATIONS[key][language]), f"{key} [{language}]"


def test_the_timed_out_copy_is_retired():
    """Nothing reads it any more, and its words ("timed out", "nothing was saved") are no longer true."""
    assert [key for key in RETIRED_KEYS if key in BACKEND_TRANSLATIONS] == []
