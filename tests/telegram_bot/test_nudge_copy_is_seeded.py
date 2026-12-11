"""The reminder copy (spec 2026-12-10 §8; contract C-14) is real, trilingual, correctly templated copy.

`render_translation` never raises: an unseeded key shows the customer a humanised key instead of the reminder.
"""

import re
from string import Formatter

import pytest

from scripts.seed_backend_translations import BACKEND_TRANSLATIONS, _category_for
from shared.constants import NUDGE_REASON_CODES

LANGUAGES = ("en", "uz", "ru")
_NO_PLACEHOLDERS = (
    "telegram.nudge.language_line",
    "telegram.nudge.phone.progress",
    "telegram.nudge.phone.body",
    "telegram.nudge.phone.resend_code",
    "telegram.registration.phone_why",
    "telegram.registration.phone_invalid_help",
    "telegram.registration.phone_placeholder",
    "telegram.nudge.address.body",
    "telegram.nudge.cart.body",
    "telegram.nudge.remaining.address",
    "telegram.nudge.remaining.payment",
    "telegram.nudge.remaining.confirm",
    "telegram.nudge.last.signup",
    "telegram.nudge.last.address",
    "telegram.nudge.last.cart",
    "telegram.nudge.btn.continue_signup",
    "telegram.nudge.btn.add_address",
    "telegram.nudge.btn.continue_order",
    "telegram.nudge.btn.need_help",
    "telegram.nudge.btn.stop",
    "telegram.nudge.why.prompt",
    "telegram.nudge.help.prompt",
    "telegram.nudge.stopped_signup",
    "telegram.nudge.all_set",
)
EXPECTED_PLACEHOLDERS: dict[str, set[str]] = {
    **{key: set() for key in _NO_PLACEHOLDERS},
    **{f"telegram.nudge.why.btn.{code}": set() for code in NUDGE_REASON_CODES},
    **{f"telegram.nudge.why.reply.{code}": set() for code in NUDGE_REASON_CODES},
    "telegram.nudge.welcome_coins": {"coins"},
    "telegram.nudge.cart.item": {"name", "quantity"},
    "telegram.nudge.cart.estimate": {"amount"},
    "telegram.nudge.cart.left": {"steps"},
    "telegram.nudge.why.reply.delivery_time": {"day", "windows"},
    "telegram.nudge.why.reply.payment": {"methods"},
    "telegram.nudge.stopped": {"profile_label", "notifications_label"},
}
_CYRILLIC = re.compile(r"[А-Яа-яЁё]")
_CALL = re.compile(r"\bcall\b|позвон|qo'ng'iroq|qoʻngʻiroq", re.IGNORECASE)


@pytest.mark.parametrize("key", sorted(EXPECTED_PLACEHOLDERS))
def test_seeded_in_all_three_languages_with_exactly_the_expected_placeholders(key):
    assert key in BACKEND_TRANSLATIONS, f"{key} has no seed row"
    for language in LANGUAGES:
        copy = BACKEND_TRANSLATIONS[key].get(language)
        assert copy, f"{key} has no {language} copy"
        fields = {field for _, field, _, _ in Formatter().parse(copy) if field}
        assert fields == EXPECTED_PLACEHOLDERS[key], f"{key} [{language}]"
    assert _category_for(key) == "telegram"


@pytest.mark.parametrize("key", sorted(EXPECTED_PLACEHOLDERS))
def test_the_russian_copy_is_russian_and_no_copy_says_call(key):
    ru = BACKEND_TRANSLATIONS[key]["ru"]
    if key != "telegram.nudge.cart.item":  # "{name} × {quantity}" is language-neutral
        assert _CYRILLIC.search(ru), f"{key} [ru] carries no Cyrillic"
    for language in LANGUAGES:
        assert not _CALL.search(BACKEND_TRANSLATIONS[key][language]), f"{key} [{language}]"


def test_the_phone_placeholder_fits_telegrams_limit():
    for language in LANGUAGES:
        assert len(BACKEND_TRANSLATIONS["telegram.registration.phone_placeholder"][language]) <= 64


def test_the_three_last_lines_carry_the_specs_meaning():
    assert BACKEND_TRANSLATIONS["telegram.nudge.last.signup"]["en"] == (
        "We'll stop reminding you now — your account stays ready whenever you are.")
    assert BACKEND_TRANSLATIONS["telegram.nudge.last.address"]["en"] == "We'll stop reminding you about this now."
    assert BACKEND_TRANSLATIONS["telegram.nudge.last.cart"]["en"] == (
        "We won't remind you about this cart again; it stays saved.")
