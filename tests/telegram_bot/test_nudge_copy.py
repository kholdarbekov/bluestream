"""Reminder copy builders and assist keyboards (spec 2026-12-10 §8, §10.6; contract C-13)."""

import re

import pytest

from config import config
from keyboards import (
    NUDGE_GO_PATTERN,
    NUDGE_HELP_PATTERN,
    NUDGE_WHY_PATTERN,
    REM_STOP_PATTERN,
    NudgeKeyboards,
)
from shared.constants import NUDGE_REASON_CODES
from tests.telegram_bot.ptb_harness import _install_translations
from utils import format_money

import nudge_copy

T = {
    "telegram.nudge.phone.progress": "PHONE-PROGRESS",
    "telegram.nudge.phone.body": "PHONE-BODY",
    "telegram.nudge.phone.resend_code": "PHONE-RESEND",
    "telegram.registration.phone_why": "PHONE-WHY",
    "telegram.nudge.welcome_coins": "COINS {coins}",
    "telegram.nudge.address.body": "ADDRESS-BODY",
    "telegram.nudge.cart.body": "CART-BODY",
    "telegram.nudge.cart.item": "{name} × {quantity}",
    "telegram.nudge.cart.estimate": "ABOUT {amount}",
    "telegram.nudge.cart.left": "LEFT {steps}",
    "telegram.nudge.remaining.address": "REM-ADDRESS",
    "telegram.nudge.remaining.payment": "REM-PAYMENT",
    "telegram.nudge.remaining.confirm": "REM-CONFIRM",
    "telegram.nudge.last.signup": "LAST-SIGNUP",
    "telegram.nudge.last.address": "LAST-ADDRESS",
    "telegram.nudge.last.cart": "LAST-CART",
    "telegram.nudge.why.prompt": "WHY-PROMPT",
    "telegram.nudge.btn.need_help": "NEED-HELP",
    "telegram.nudge.btn.stop": "STOP",
    **{f"telegram.nudge.why.btn.{code}": f"BTN-{code}" for code in NUDGE_REASON_CODES},
}
LANGUAGE_LINES = {"uz": "LINE-UZ", "ru": "LINE-RU", "en": "LINE-EN"}


@pytest.fixture
def copy(monkeypatch):
    table = dict(T)
    for lang, line in LANGUAGE_LINES.items():
        table[(lang, "telegram.nudge.language_line")] = line
    _install_translations(monkeypatch, table)


def test_phone_text_order_and_optional_lines(copy):
    text = nudge_copy.phone_step_text("uz", welcome_coins=2000, last_touch=True)
    assert text == "\n\n".join([T["telegram.nudge.phone.progress"], T["telegram.nudge.phone.body"],
                                T["telegram.registration.phone_why"], "COINS 2000", T["telegram.nudge.last.signup"]])
    assert nudge_copy.phone_step_text("uz", welcome_coins=0, last_touch=False) == "\n\n".join(
        [T["telegram.nudge.phone.progress"], T["telegram.nudge.phone.body"], T["telegram.registration.phone_why"]])
    resend = nudge_copy.phone_step_text("uz", welcome_coins=None, last_touch=False, resend_code=True)
    assert T["telegram.nudge.phone.resend_code"] in resend
    assert T["telegram.nudge.phone.body"] not in resend


def test_address_text_with_and_without_the_last_line(copy):
    assert nudge_copy.address_step_text("uz", last_touch=False) == "ADDRESS-BODY"
    assert nudge_copy.address_step_text("uz", last_touch=True) == "ADDRESS-BODY\n\nLAST-ADDRESS"


def test_a_question_closed_by_the_last_signup_line_uses_the_paragraph_join(copy):
    assert nudge_copy.with_last_signup_line("QUESTION", "uz") == "QUESTION\n\nLAST-SIGNUP"


def test_language_text_is_one_line_per_supported_language(copy):
    assert list(config.localization.supported_languages) == ["en", "uz", "ru"]
    assert nudge_copy.language_step_text() == "LINE-EN\nLINE-UZ\nLINE-RU"


def test_cart_text_with_and_without_an_estimate(copy):
    items = [{"name": "Suv 19 L", "quantity": 2}]
    with_estimate = nudge_copy.cart_step_text("uz", items=items, estimate_total=30000.0,
                                              remaining=["payment", "confirm"], last_touch=False)
    assert with_estimate == ("CART-BODY\nSuv 19 L × 2\nABOUT " + format_money(30000.0, "uz")
                             + "\n\nLEFT REM-PAYMENT / REM-CONFIRM")
    without = nudge_copy.cart_step_text("uz", items=items, estimate_total=None,
                                        remaining=["address", "payment", "confirm"], last_touch=True)
    assert "ABOUT" not in without and "None" not in without and without.endswith(T["telegram.nudge.last.cart"])


def test_cart_text_ignores_unknown_remaining_steps(copy):
    text = nudge_copy.cart_step_text("uz", items=[], estimate_total=None, remaining=["bogus", "address"],
                                     last_touch=False)
    assert text.endswith("LEFT REM-ADDRESS")


def test_why_prompt_is_appended_only_on_request(copy):
    assert nudge_copy.with_why_prompt("X", "uz", why=False) == "X"
    assert nudge_copy.with_why_prompt("X", "uz", why=True) == "X\n\n" + T["telegram.nudge.why.prompt"]


def test_reason_reply_key():
    assert nudge_copy.reason_reply_key("delivery_time") == "telegram.nudge.why.reply.delivery_time"


def test_assist_rows_shape(copy):
    rows = NudgeKeyboards.assist_rows("uz", "reg", why=True)
    assert [[b.callback_data for b in row] for row in rows] == [
        ["nudge_help_reg", "rem_stop_reg"],
        ["nudge_why_reg_price", "nudge_why_reg_delivery_time"],
        ["nudge_why_reg_payment", "nudge_why_reg_phone_or_location"],
        ["nudge_why_reg_just_looking", "nudge_why_reg_later"]]
    assert rows[0][0].text == "NEED-HELP" and rows[0][1].text == "STOP"
    assert rows[1][0].text == "BTN-price"
    assert [[b.callback_data for b in row]
            for row in NudgeKeyboards.assist_rows("uz", "addr", why=False, help=False)] == [["rem_stop_addr"]]
    assert [b.callback_data for row in NudgeKeyboards.need_help("uz", "reg").inline_keyboard
            for b in row] == ["nudge_help_reg"]


def test_language_keyboard_with_a_bare_stop(copy):
    rows = NudgeKeyboards.language_with_stop().inline_keyboard
    assert [b.callback_data for b in rows[-1]] == ["rem_stop"]
    assert [row[0].callback_data for row in rows[:-1]] == [
        f"set_language_{lang}" for lang in config.localization.supported_languages]
    assert rows[-1][0].text == " / ".join(["STOP"] * len(config.localization.supported_languages))


def test_every_nudge_callback_fits_64_bytes_and_matches_its_pattern(copy):
    widest = "9999999999"
    for target in (widest, "reg", "addr"):
        for row in NudgeKeyboards.assist_rows("ru", target, why=True):
            for button in row:
                assert len(button.callback_data.encode()) <= 64
                assert any(re.match(p, button.callback_data)
                           for p in (NUDGE_HELP_PATTERN, NUDGE_WHY_PATTERN, REM_STOP_PATTERN))
    assert re.match(REM_STOP_PATTERN, "rem_stop") and re.match(NUDGE_GO_PATTERN, f"nudge_go_{widest}")


def test_the_why_pattern_is_the_contract_regex():
    assert NUDGE_WHY_PATTERN == (
        r"^nudge_why_(\d+|reg|addr)_(price|delivery_time|payment|phone_or_location|just_looking|later)$")


def test_the_stop_answer_names_the_menu_path_only_with_the_menu(monkeypatch):
    """`telegram.nudge.stopped` is filled from the menu labels themselves (as the lapsed-customer Stop is), so the path
    it names is the one on the customer's keyboard; without the menu (sign-up) the answer names no path."""
    _install_translations(monkeypatch, {
        "telegram.nudge.stopped": "OFF; BACK IN {profile_label} > {notifications_label}",
        "telegram.nudge.stopped_signup": "OFF",
        "telegram.menu.profile": "PROFILE",
        "telegram.profile.notifications": "NOTIFICATIONS",
    })
    assert nudge_copy.stopped_text("uz", has_menu=True) == "OFF; BACK IN PROFILE > NOTIFICATIONS"
    assert nudge_copy.stopped_text("uz", has_menu=False) == "OFF"
