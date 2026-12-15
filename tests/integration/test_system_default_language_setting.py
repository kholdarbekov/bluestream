"""The system default language on the Settings page (group `system`, key DEFAULT_LANGUAGE, spec 2026-12-13 §8).

Each test saves the way the admin UI does (`PATCH /api/v1/admin/settings` with an admin token), then drives the real
consumer: a website request through the app's own language detection (`before_request`, read back through the
language debug headers, another Settings-page value), the clean-URL redirect of `?lang=<default>`, and the reorder
reminder's language rule (`shared.i18n_rendering.reminder_language`, the one the backend, Celery and the worklist
ask). With no override rows every consumer answers what it did before the page existed: the environment's
DEFAULT_LANGUAGE, else uz.
"""

import pytest

from business_app.config.base import BaseConfig
from shared.i18n_rendering import env_default_language, reminder_language, system_default_language
from shared.settings import REGISTRY, get_setting
from tests.integration.test_admin_settings_api import _client, _patch, admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

RESET = "/api/v1/admin/settings/reset"


def _home(app, query=""):
    """`/` as a first-time visitor opens it: no cookies, no session, no Accept-Language."""
    return _client(app).get(f"/{query}", headers={"Accept-Language": ""})


def test_zero_rows_keep_todays_language(app, monkeypatch):
    # .env sets uz in every process; the backend config class reads the same environment value.
    assert env_default_language() == "uz"
    assert get_setting("DEFAULT_LANGUAGE") == "uz"
    assert system_default_language() == "uz"
    assert app.config["DEFAULT_LANGUAGE"] == BaseConfig.DEFAULT_LANGUAGE == "uz"
    assert reminder_language(None) == "uz"

    # The environment stays the default when the page has no value: unset or unsupported still reads as uz.
    monkeypatch.setenv("DEFAULT_LANGUAGE", "ru")
    assert get_setting("DEFAULT_LANGUAGE") == "ru"
    monkeypatch.setenv("DEFAULT_LANGUAGE", "de")
    assert get_setting("DEFAULT_LANGUAGE") == "uz"

    definition = REGISTRY["DEFAULT_LANGUAGE"]
    assert definition.group == "system" and definition.section == "localisation"
    assert set(definition.services) == {"business_app", "celery_worker", "telegram_bot", "staff_bot"}


def test_a_first_time_visitor_sees_the_website_in_the_admins_default_language(app, db, admin):  # noqa: F811
    assert _patch(app, admin, {"LANGUAGE_DEBUG_HEADERS": True}).status_code == 200

    today = _home(app)
    assert today.headers["X-App-Language"] == "uz"
    assert today.headers["X-App-Language-Source"] == "Default"

    assert _patch(app, admin, {"DEFAULT_LANGUAGE": "ru"}).status_code == 200
    assert app.config["DEFAULT_LANGUAGE"] == "ru"

    saved = _home(app)
    assert saved.headers["X-App-Language"] == "ru"
    assert saved.headers["X-App-Language-Source"] == "Default"

    reset = _client(app).post(RESET, json={"keys": ["DEFAULT_LANGUAGE"]}, headers=admin)
    assert reset.status_code == 200, reset.get_data(as_text=True)
    assert _home(app).headers["X-App-Language"] == "uz"


def test_the_plain_page_address_follows_the_default_language(app, db, admin):  # noqa: F811
    # Today: ?lang=uz is the default's own address and is cleaned to the plain one; ?lang=ru stays as it is.
    cleaned = _home(app, "?lang=uz")
    assert cleaned.status_code == 301
    assert "lang=" not in cleaned.headers["Location"]
    assert _home(app, "?lang=ru").status_code == 200

    assert _patch(app, admin, {"DEFAULT_LANGUAGE": "ru"}).status_code == 200

    cleaned = _home(app, "?lang=ru")
    assert cleaned.status_code == 301
    assert "lang=" not in cleaned.headers["Location"]
    assert _home(app, "?lang=uz").status_code == 200


def test_a_reminder_to_a_customer_with_no_language_follows_the_admins_default(app, db, admin):  # noqa: F811
    assert reminder_language(None) == reminder_language("tr") == "uz"

    assert _patch(app, admin, {"DEFAULT_LANGUAGE": "en"}).status_code == 200

    assert reminder_language(None) == reminder_language("tr") == "en"
    assert reminder_language("ru-RU") == "ru", "a customer's own language still wins"


def test_the_page_refuses_a_language_with_no_copy(app, db, admin):  # noqa: F811
    response = _patch(app, admin, {"DEFAULT_LANGUAGE": "de"})

    assert response.status_code == 400
    assert "DEFAULT_LANGUAGE" in response.get_json()["data"]["errors"]
    assert get_setting("DEFAULT_LANGUAGE") == "uz"
