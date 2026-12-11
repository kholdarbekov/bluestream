"""The reminders wording (D5, D12): one "Reminders" switch across the bot, the web profile, the unsubscribe
page and the admin; no switch surface still says "reorder reminder"; the privacy page states the
service-reminders purpose in the reader's language.

Every assertion reads the seeded copy from scripts/seed_backend_translations.py or the shipped source
of the admin page, so the copy, its consumers and these tests cannot drift apart.
"""

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from bs4 import BeautifulSoup
from markupsafe import escape

from business_app.services.reorder_reminders.tokens import unsubscribe_url
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared import reorder_reminder_copy as copy
from tests.integration.reorder_reminder_builders import customer_headers, make_customer, seed_translations
from tests.unit.test_reorder_reminder_copy_is_seeded import _seeded

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
T = BACKEND_TRANSLATIONS

SWITCH = "Reminders: when it is usually time to reorder water, and about an order or sign-up you started"
SAVED = "Reminder setting saved"
FAILED = "Failed to save the reminder setting"
PURPOSE = "landing.privacy.service_reminders_purpose"
LANGS = ("en", "uz", "ru")

RENAMED = (
    "telegram.reorder_reminder.settings_on",
    "telegram.reorder_reminder.settings_off",
    "telegram.reorder_reminder.settings_button_on",
    "telegram.reorder_reminder.settings_button_off",
    "telegram.reorder_reminder.stop_ok",
    "reorder_unsubscribe.title",
    "reorder_unsubscribe.confirm_text",
    "reorder_unsubscribe.done_text",
    "reorder_unsubscribe.undone_text",
    SWITCH,
    SAVED,
    FAILED,
    "ui.reminders.label",
    "ui.lapsed.restriction_stopped",
    "ui.lapsed.turn_off_title",
    "ui.lapsed.turn_off_hint",
)
# The help line names reorder reminders as one of its two kinds on purpose (its pinned copy); it is
# checked for the call-request words in its own loop below.
HELP = "ui.users.reorder_reminders_setting_help"

OLD_WORDS = {
    "en": re.compile(r"reorder reminder", re.I),
    "uz": re.compile(r"qayta buyurtma eslatma|buyurtma eslatmalari", re.I),
    "ru": re.compile(r"напоминани\w* о (повторном )?заказе", re.I),
}
CALL_WORDS = re.compile(r"\bcall\b|звон|qoʻngʻiroq", re.I)


def test_no_switch_surface_still_says_reorder_reminders():
    for key in RENAMED:
        for lang in LANGS:
            assert not OLD_WORDS[lang].search(T[key][lang]), (key, lang)
            assert not CALL_WORDS.search(T[key][lang]), (key, lang)


def test_the_help_line_never_asks_the_customer_to_call():
    for lang in LANGS:
        assert not CALL_WORDS.search(T[HELP][lang]), lang


def test_the_bot_settings_line_says_reminders():
    assert copy.settings_status(_seeded("en"), True) == "Reminders: On"
    assert copy.settings_button(_seeded("ru"), False) == "🔔 Включить напоминания"


@pytest.mark.parametrize("lang", LANGS)
def test_the_unsubscribe_page_is_titled_reminders(app, db, sample_user, client, lang):
    seed_translations(db, ("reorder_unsubscribe.title", "reorder_unsubscribe.confirm_text"))
    app.jinja_env.cache.clear()
    parts = urlsplit(unsubscribe_url(sample_user.id, lang))

    response = client.get(f"{parts.path}?{parts.query}")

    assert response.status_code == 200
    soup = BeautifulSoup(response.get_data(as_text=True), "html.parser")
    assert T["reorder_unsubscribe.title"][lang] in soup.get_text(" ", strip=True)
    assert T["reorder_unsubscribe.confirm_text"][lang] in soup.get_text(" ", strip=True)


@pytest.mark.parametrize("lang", ("uz", "ru"))
def test_the_profile_switch_label_says_reminders(app, db, client, lang):
    user = make_customer(db, telegram=True)
    seed_translations(db, (SWITCH, SAVED, FAILED))
    app.jinja_env.cache.clear()
    url = "/profile-settings" if lang == "uz" else f"/profile-settings?lang={lang}"

    response = client.get(url, headers=customer_headers(app, user))

    assert response.status_code == 200
    soup = BeautifulSoup(response.get_data(as_text=True), "html.parser")
    assert soup.select_one('label[for="reorderRemindersSwitch"]').get_text(strip=True) == T[SWITCH][lang]
    page_data = json.loads(soup.select_one("script#page-data").string)
    assert page_data["i18n"]["reorder_reminders_saved"] == T[SAVED][lang]
    assert page_data["i18n"]["reorder_reminders_failed"] == T[FAILED][lang]


@pytest.mark.parametrize("lang", LANGS)
def test_the_privacy_page_states_the_service_reminders_purpose(app, db, client, lang):
    seed_translations(db, (PURPOSE,))
    app.jinja_env.cache.clear()

    response = client.get(f"/privacy?lang={lang}", follow_redirects=True)

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    soup = BeautifulSoup(html, "html.parser")
    assert soup.select_one("#privacy-service-reminders") is not None
    # Autoescaped like every `|t` output (the uz and ru copy carry apostrophes and quotes).
    assert str(escape(T[PURPOSE][lang])) in html
    for other in LANGS:
        if other != lang:
            assert str(escape(T[PURPOSE][other])) not in html, other


def test_admin_fallbacks_equal_the_seeded_english():
    """The ui.* en value is the call site's inline fallback (seed rule), read from the shipped source."""
    users = (ROOT / "admin_ui/src/pages/Users.js").read_text(encoding="utf-8")
    lapsed = (ROOT / "admin_ui/src/pages/LapsedCustomers.js").read_text(encoding="utf-8")

    assert "t('ui.reminders.label', 'Reminders')" in users
    for key, source in (
        (HELP, users),
        ("ui.users.reorder_reminders_reason_prompt_enable", users),
        ("ui.users.reorder_reminders_reason_prompt_disable", users),
        ("ui.users.reorder_reminders_reason_prompt_exclude", users),
        ("ui.lapsed.restriction_stopped", lapsed),
        ("ui.lapsed.turn_off_title", lapsed),
        ("ui.lapsed.turn_off_hint", lapsed),
    ):
        assert T[key]["en"] in source, key
