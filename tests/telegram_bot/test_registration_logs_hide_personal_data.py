import logging

import pytest

import bot as _bot_module  # noqa: F401  (importing bot runs logging_config.setup_logging() once, at collection, not mid-test where it would wipe caplog's handler)
from tests.telegram_bot.ptb_harness import DEFAULT_USER_ID
from tests.telegram_bot.test_registration_journey_dispatcher import make_bot  # noqa: F401  (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

EMAIL = "kamola.private@example.com"
PHONE = "+998901112233"
PASSWORD_HASH = "pbkdf2:sha256:600000$SECRETSALT$deadbeef"
FIRST_NAME = "Kamolaxon"


def _row(phone=PHONE):
    return {
        "id": 4242, "telegram_id": str(DEFAULT_USER_ID), "first_name": FIRST_NAME, "email": EMAIL,
        "phone": phone, "password_hash": PASSWORD_HASH, "preferred_language": "uz", "role": "customer",
        "status": "active", "bot_state": "{}", "user_type": "individual",
    }


def _handler_lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "handlers"]


def _assert_no_personal_data(caplog):
    for record in caplog.records:
        text = record.getMessage()
        for secret in (EMAIL, PHONE, PASSWORD_HASH, "SECRETSALT", FIRST_NAME):
            assert secret not in text, f"{secret!r} reached the log: {text!r}"


async def test_start_logs_the_row_id_and_booleans_never_the_row(make_bot, caplog):
    caplog.set_level(logging.INFO, logger="handlers")
    bot = await make_bot(row=_row())

    await bot.send(bot.updates().command("/start"))

    assert f"existing_user id=4242 exists=True has_phone=True for user_id {DEFAULT_USER_ID}" in _handler_lines(caplog)
    _assert_no_personal_data(caplog)


async def test_language_tap_logs_the_row_id_and_booleans_never_the_row(make_bot, caplog):
    caplog.set_level(logging.INFO, logger="handlers")
    bot = await make_bot()            # no row: a brand-new Telegram
    user = bot.updates()
    await bot.send(user.command("/start"))
    assert f"existing_user id=None exists=False has_phone=False for user_id {DEFAULT_USER_ID}" in _handler_lines(caplog)

    bot.database.row = _row(phone=None)   # a row appeared (another device) before the language tap
    caplog.clear()
    await bot.send(user.tap("set_language_uz"))

    assert f"existing_user id=4242 exists=True has_phone=False for user_id {DEFAULT_USER_ID}" in _handler_lines(caplog)
    _assert_no_personal_data(caplog)
