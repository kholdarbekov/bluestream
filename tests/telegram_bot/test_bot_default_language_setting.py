"""The admin's Settings-page DEFAULT_LANGUAGE (group `system`) reaches both bots (spec 2026-12-13 §8).

The admin saves on the page the way the admin UI does (`PATCH /api/v1/admin/settings` with an admin token); the bot
then reads the saved rows the way it does in production (`shared.settings.bot_sync.load_settings_snapshot` on its
JobQueue tick, here against the real `app_settings` table the request wrote). The consumers are driven for real: the
customer bot's `Translation.get` for a customer with no usable stored language, and the staff bot's /start language
guess for a staff member whose Telegram client names no language. A reset brings today's language (uz) back.
"""

from types import SimpleNamespace

import pytest

import i18n as tg_i18n_module
from shared.settings import get_setting
from staff_bot import i18n as staff_i18n_module
from staff_bot.handlers.start import StartHandler
from tests.telegram_bot.test_bot_limit_and_language_settings import (  # noqa: F401  (fixtures)
    _reset,
    _save,
    admin,
    bot_reads_the_table,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CATALOGUE = {"uz": {"menu.title": "Asosiy menyu"}, "ru": {"menu.title": "Главное меню"}, "en": {"menu.title": "Main menu"}}


@pytest.mark.parametrize("translation_module", [tg_i18n_module, staff_i18n_module], ids=["customer", "staff"])
async def test_a_reader_with_no_usable_language_reads_the_admins_default(
    app, admin, bot_reads_the_table, translation_module  # noqa: F811
):
    catalogue = translation_module.Translation()
    catalogue.translations = {language: dict(rows) for language, rows in CATALOGUE.items()}

    await bot_reads_the_table()
    assert get_setting("DEFAULT_LANGUAGE") == "uz"
    for stored in (None, "", "klingon"):
        assert catalogue.get("menu.title", stored) == "Asosiy menyu", f"today: Uzbek for {stored!r}"

    _save(app, admin, {"DEFAULT_LANGUAGE": "ru"})
    await bot_reads_the_table()
    for stored in (None, "", "klingon"):
        assert catalogue.get("menu.title", stored) == "Главное меню", stored
    assert catalogue.get("menu.title", "en-GB") == "Main menu", "a reader's own language still wins"

    _reset(app, admin, "DEFAULT_LANGUAGE")
    await bot_reads_the_table()
    assert catalogue.get("menu.title", None) == "Asosiy menyu"


async def test_the_staff_bots_first_screen_guesses_the_admins_default(app, admin, bot_reads_the_table):  # noqa: F811
    """/start for a staff member who has picked no language and whose Telegram client names none."""
    update = SimpleNamespace(effective_user=SimpleNamespace(language_code=None))
    context = SimpleNamespace(user_data={})

    await bot_reads_the_table()
    assert StartHandler._preferred_language(update, context) == "uz"

    _save(app, admin, {"DEFAULT_LANGUAGE": "en"})
    await bot_reads_the_table()
    assert StartHandler._preferred_language(update, context) == "en"
