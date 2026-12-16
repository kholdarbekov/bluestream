"""Need help, "What stopped you?" and Stop on a sign-up / address / cart reminder (spec 2026-12-10 §8, C-13).

Every tap goes in through the real PTB `Application` (`ptb_harness.build_bot_harness`); only Telegram, the backend and
the bot's own SQL are faked. The keyboards are the production ones (`NudgeKeyboards`, `CustomerNoticeKeyboards`).
"""

import json

import pytest

from i18n import i18n
from keyboards import CustomerNoticeKeyboards
from nudge_copy import reason_reply_key, stopped_text
from payment_methods import build_payment_method_buttons
from shared.constants import NUDGE_REASON_CODES

from tests.telegram_bot.test_checkout_journey_dispatcher import (  # noqa: F401  (fixtures)
    add_address,
    bot,
    fill_cart,
    reach_payment_picker,
    shop,
    user,
)
from tests.telegram_bot.ptb_harness import backend_failure
from tests.telegram_bot.test_nudge_continue_router import NEXT_STEP, NUDGE_TAPS, next_step_is, taps
from tests.telegram_bot.test_registration_journey_dispatcher import (  # noqa: F401  (fixtures)
    make_bot,
    posts,
    reach_language_step,
    toasts,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

STOP, SUPPORT = "/api/v1/reorder-reminders/stop", "/api/v1/support/messages"
MENU = "/api/v1/payments/methods"


def stop_bodies(bot):
    return [{k: v for k, v in c.data.items() if v is not None} for c in posts(bot, STOP)]


def support_bodies(bot):
    return [{k: v for k, v in c.data.items() if v is not None} for c in posts(bot, SUPPORT)]


def calls(bot, method, endpoint):
    return [c for c in bot.backend.calls if c.method == method and c.endpoint == endpoint]


def tap_on_reminder(user, data, language="uz"):
    """A tap on a second reminder: the message carries the production keyboard, so rows can be told apart."""
    update = user.tap(data)
    payload = json.loads(update.to_json())
    markup = CustomerNoticeKeyboards.nudge(language, nudge_id=7, kind="nudge_cart", touch=2)
    payload["callback_query"]["message"]["reply_markup"] = json.loads(markup.to_json())
    return type(update).de_json(payload, user.bot)


async def test_need_help_on_a_cart_notice_files_the_next_message_with_its_context(bot, shop, user):
    await fill_cart(bot, user, quantity=2)
    next_step_is(bot, "checkout", ["payment", "confirm"])
    bot.telegram.reset()
    await bot.send(user.tap("nudge_help_7"))
    assert taps(bot) == [{"action": "help_requested", "nudge_id": 7}]
    assert bot.telegram.last_shown().text == i18n.get("telegram.nudge.help.prompt", "uz")
    assert bot.telegram.last_shown().callback_data() == ["support_cancel"]
    await bot.send(user.text("Do you deliver on Sunday?"))
    assert support_bodies(bot) == [{
        "message_type": "text",
        "content": "[Reminder: #7 · checkout; Aqua Element 19L × 2] Do you deliver on Sunday?",
        "nudge_id": 7,
    }]
    assert bot.telegram.last_shown().text == i18n.get("telegram.support.ack", "uz")


async def test_a_photo_at_need_help_names_the_reminder_too(bot, user):
    next_step_is(bot, "address")
    await bot.send(user.tap("nudge_help_7"))
    await bot.send(user.photo())
    body = support_bodies(bot)[0]
    assert (body["message_type"], body["content"], body["nudge_id"]) == ("photo", "[Reminder: #7 · address]", 7)


async def test_only_the_need_help_question_names_the_reminder(bot, user):
    """Owner decision 2026-12-11: only the question filed through a reminder's Need help ends that series, so only it
    carries the reminder's id; the next Support message is a plain one and names none."""
    next_step_is(bot, "address")
    await bot.send(user.tap("nudge_help_7"))
    await bot.send(user.text("Where is my street?"))
    await bot.send(user.text("And one more thing"))
    assert support_bodies(bot) == [
        {"message_type": "text", "content": "[Reminder: #7 · address] Where is my street?", "nudge_id": 7},
        {"message_type": "text", "content": "And one more thing"},
    ]


@pytest.mark.parametrize("target, label", [("reg", "reg"), ("addr", "addr")])
async def test_need_help_on_a_ladder_reminder_names_the_ladder_and_the_step(bot, user, target, label):
    next_step_is(bot, "address", ["address", "order"])
    await bot.send(user.tap(f"nudge_help_{target}"))
    assert taps(bot) == [{"action": "help_requested", "ladder": {"reg": "registration", "addr": "address_form"}[target]}]
    await bot.send(user.text("I cannot find my street"))
    assert support_bodies(bot) == [
        {"message_type": "text", "content": f"[Reminder: {label} · address] I cannot find my street"}
    ]                                                                  # a bot ladder names no backend series


async def test_need_help_with_nothing_left_files_a_dash(bot, user):
    next_step_is(bot, None)
    await bot.send(user.tap("nudge_help_7"))
    await bot.send(user.text("hello"))
    assert support_bodies(bot) == [{"message_type": "text", "content": "[Reminder: #7 · —] hello", "nudge_id": 7}]


async def test_cancelling_the_help_prompt_disarms_it(bot, user):
    next_step_is(bot, "address")
    await bot.send(user.tap("nudge_help_7"))
    await bot.send(user.tap("support_cancel"))
    await bot.send(user.text("later text"))
    assert all("Reminder" not in b["content"] and "nudge_id" not in b for b in support_bodies(bot))


async def test_an_order_report_keeps_its_order_prefix(bot, user):  # the support.py change is additive
    bot.backend.route("GET", "/api/v1/orders/17", lambda _c: {"data": {"order": {"id": 17, "order_number": "WB_000017_27"}}})
    await bot.send(user.tap("report_issue_17"))
    await bot.send(user.text("The bottle leaks"))
    assert support_bodies(bot) == [{"message_type": "text", "content": "[Order #WB_000017_27] The bottle leaks"}]


@pytest.mark.parametrize("code", NUDGE_REASON_CODES)
async def test_each_reason_is_recorded_once_with_its_follow_up(bot, shop, user, code):
    bot.backend.route("GET", "/api/v1/delivery/time-slots", lambda _c: {
        "weekday": "any", "delivery_weekdays": [0], "time_slots": [{"time_range": "09:00-12:00"}]})
    bot.backend.route("GET", "/api/v1/onboarding/next-step", lambda _c: {"data": {"step": "address", "remaining": []}})
    await bot.send(user.tap(f"nudge_why_7_{code}"))
    follow = {"later": [{"action": "later", "nudge_id": 7}], "just_looking": [{"action": "declined", "nudge_id": 7}]}
    assert taps(bot) == [{"action": "reason_given", "nudge_id": 7, "reason": code}] + follow.get(code, [])
    assert not set(bot.telegram.texts()) & bot.error_texts


async def test_delivery_time_reply_reads_the_backends_days_and_windows(bot, user):
    bot.backend.route("GET", "/api/v1/delivery/time-slots", lambda _c: {
        "weekday": "any", "delivery_weekdays": [0, 3],
        "time_slots": [{"time_range": "09:00-12:00"}, {"time_range": "14:00-18:00"}]})
    await bot.send(user.tap("nudge_why_7_delivery_time"))
    day = f'{i18n.get("telegram.subscription.weekday_0", "uz")}, {i18n.get("telegram.subscription.weekday_3", "uz")}'
    assert i18n.get(reason_reply_key("delivery_time"), "uz", day=day, windows="09:00-12:00, 14:00-18:00") in bot.telegram.texts()


async def test_delivery_time_reply_without_days_says_the_generic_error_not_an_empty_day(bot, user):
    bot.backend.route("GET", "/api/v1/delivery/time-slots", lambda _c: {
        "weekday": "any", "delivery_weekdays": [], "time_slots": [{"time_range": "09:00-12:00"}]})
    await bot.send(user.tap("nudge_why_7_delivery_time"))
    shown = bot.telegram.texts()
    assert i18n.get("telegram.error.generic", "uz") in shown
    assert not [t for t in shown if "09:00-12:00" in t]
    assert taps(bot) == [{"action": "reason_given", "nudge_id": 7, "reason": "delivery_time"}]   # still recorded


async def test_payment_reply_names_the_ways_to_pay_this_basket(bot, shop, user):
    await fill_cart(bot, user, quantity=2)
    shop.available_methods = [{"method": "cash", "is_active": True}, {"method": "click", "is_active": True}]
    await bot.send(user.tap("nudge_why_7_payment"))
    assert calls(bot, "GET", "/api/v1/payments/methods")[-1].params["items"] == "101:2"
    names = ", ".join(b["name"] for b in build_payment_method_buttons(shop.available_methods, "uz"))
    assert i18n.get(reason_reply_key("payment"), "uz", methods=names) in bot.telegram.texts()


async def test_price_reply_shows_the_live_product_list(bot, shop, user):
    await bot.send(user.tap("nudge_why_7_price"))
    assert calls(bot, "GET", "/api/v1/products/categories")        # the live catalogue, not a copy
    assert i18n.get(reason_reply_key("price"), "uz") in bot.telegram.texts()
    assert any(data.startswith("category_") for data in bot.telegram.last_shown().callback_data())


async def test_phone_or_location_reply_then_offers_to_write_to_us_without_ending_the_series(bot, user):
    """Only the Need help button's question ends a series (owner decision 2026-12-11): the question typed after
    "Phone or location" keeps the reminder's context but carries no nudge_id."""
    next_step_is(bot, "address")
    await bot.send(user.tap("nudge_why_7_phone_or_location"))
    assert bot.telegram.texts()[-2] == i18n.get(reason_reply_key("phone_or_location"), "uz")
    assert bot.telegram.last_shown().text == i18n.get("telegram.nudge.help.prompt", "uz")
    await bot.send(user.text("Where do I type it?"))
    assert support_bodies(bot) == [
        {"message_type": "text", "content": "[Reminder: #7 · address] Where do I type it?"}
    ]


async def test_a_reason_tap_removes_only_the_reason_rows(bot, user):
    await bot.send(tap_on_reminder(user, "nudge_why_7_later"))
    (edit,) = bot.telegram.of("editMessageReplyMarkup")
    kept = [b["callback_data"] for row in edit.params["reply_markup"]["inline_keyboard"] for b in row]
    assert kept == ["nudge_go_7", "nudge_help_7", "rem_stop_7"]


async def test_a_failed_data_call_after_a_reason_says_the_generic_error(bot, user):
    from tests.telegram_bot.ptb_harness import backend_failure
    bot.backend.route("GET", "/api/v1/delivery/time-slots", lambda _c: backend_failure("boom", 500))
    await bot.send(user.tap("nudge_why_7_delivery_time"))
    assert taps(bot) == [{"action": "reason_given", "nudge_id": 7, "reason": "delivery_time"}]
    assert toasts(bot)[-1] == i18n.get("telegram.error.generic", "uz")


@pytest.mark.parametrize("data, body", [
    ("rem_stop_7", {"nudge_id": 7}),
    ("rem_stop_reg", {"ladder": "registration"}),
    ("rem_stop_addr", {"ladder": "address_form"}),
])
async def test_stop_after_the_conversation_ended_reaches_the_one_stop_route(bot, user, data, body):
    await bot.send(user.tap(data))
    assert stop_bodies(bot) == [body]
    assert bot.telegram.texts()[-1].endswith(stopped_text("uz", has_menu=True))   # a customer with a phone has the menu


async def test_stop_names_the_settings_path_only_to_a_customer_with_the_menu(bot, user):
    """R-REG-closed goes to a customer with no phone, who has no menu to turn reminders back on from: their Stop is
    answered without the Profile → Notifications path."""
    bot.database.user["phone"] = None
    await bot.send(user.tap("rem_stop_7"))
    assert stop_bodies(bot) == [{"nudge_id": 7}]
    answer = bot.telegram.texts()[-1]
    assert answer.endswith(stopped_text("uz", has_menu=False))
    assert not answer.endswith(stopped_text("uz", has_menu=True))


async def test_a_failed_stop_keeps_the_buttons_and_says_the_generic_error(bot, user):
    from tests.telegram_bot.ptb_harness import backend_failure
    bot.backend.route("POST", STOP, lambda _c: backend_failure("boom", 500))
    await bot.send(user.tap("rem_stop_7"))
    assert toasts(bot)[-1] == i18n.get("telegram.error.generic", "uz")
    assert not bot.telegram.of("editMessageReplyMarkup", "editMessageText")


async def test_bare_stop_at_the_language_step_closes_signup_quietly(make_bot):
    bot = await make_bot()
    user = bot.updates()
    await reach_language_step(bot, user)
    assert bot.conversation_state("registration") is not None
    bot.telegram.reset()
    await bot.send(user.tap("rem_stop"))
    assert bot.conversation_state("registration") is None
    assert stop_bodies(bot) == [] and taps(bot) == []
    assert [c.method for c in bot.telegram.calls if c.method in ("sendMessage", "editMessageText")] == []


def test_every_nudge_callback_fits_64_bytes():
    assert len("nudge_why_2147483647_phone_or_location".encode()) <= 64


async def test_payment_reply_asks_the_menu_at_the_address_chosen_at_checkout(bot, shop, user):
    add_address(bot, 900, "Ofis", "Yunusobod 3")
    add_address(bot, 901, "Uy", "Chilonzor 1", is_default=True)      # the checkout's choice wins over it (D26)
    await fill_cart(bot, user, quantity=2)
    await reach_payment_picker(bot, user, 900)
    await bot.send(user.tap("nudge_why_7_payment"))
    assert calls(bot, "GET", MENU)[-1].params == {"context": "order", "delivery_address_id": 900, "items": "101:2"}


async def test_payment_reply_with_no_address_chosen_asks_the_menu_at_the_default_address(bot, shop, user):
    add_address(bot, 900, "Ofis", "Yunusobod 3")
    add_address(bot, 901, "Uy", "Chilonzor 1", is_default=True)
    await fill_cart(bot, user, quantity=2)
    await bot.send(user.tap("nudge_why_7_payment"))
    assert calls(bot, "GET", "/api/v1/auth/addresses")
    assert calls(bot, "GET", MENU)[-1].params == {"context": "order", "delivery_address_id": 901, "items": "101:2"}


async def test_payment_reply_with_no_address_chosen_asks_the_menu_without_one(bot, shop, user):
    await fill_cart(bot, user, quantity=2)          # the harness book is empty: no choice, no default
    await bot.send(user.tap("nudge_why_7_payment"))
    assert calls(bot, "GET", MENU)[-1].params == {"context": "order", "items": "101:2"}


async def test_payment_reply_for_an_address_the_backend_refuses_asks_again_without_it(bot, shop, user):
    add_address(bot, 900, "Ofis", "Yunusobod 3")
    await fill_cart(bot, user, quantity=2)
    await reach_payment_picker(bot, user, 900)
    shop.available_methods = [{"method": "cash", "is_active": True}, {"method": "click", "is_active": True}]
    bot.backend.route("GET", MENU, lambda call: backend_failure("Address not found", 400)
                      if "delivery_address_id" in call.params else shop._payment_methods(call))
    before = len(calls(bot, "GET", MENU))
    await bot.send(user.tap("nudge_why_7_payment"))
    assert [c.params for c in calls(bot, "GET", MENU)][before:] == [
        {"context": "order", "delivery_address_id": 900, "items": "101:2"},
        {"context": "order", "items": "101:2"},
    ]
    names = ", ".join(b["name"] for b in build_payment_method_buttons(shop.available_methods, "uz"))
    assert i18n.get(reason_reply_key("payment"), "uz", methods=names) in bot.telegram.texts()
    assert not set(bot.telegram.texts()) & bot.error_texts


async def test_payment_reply_when_the_address_book_cannot_be_read_asks_the_menu_without_an_address(bot, shop, user):
    add_address(bot, 901, "Uy", "Chilonzor 1", is_default=True)
    await fill_cart(bot, user, quantity=2)          # no checkout choice, so the default is looked up
    bot.backend.route("GET", "/api/v1/auth/addresses", lambda call: backend_failure("boom", 500))
    before = len(calls(bot, "GET", MENU))
    await bot.send(user.tap("nudge_why_7_payment"))
    assert calls(bot, "GET", "/api/v1/auth/addresses")
    assert [c.params for c in calls(bot, "GET", MENU)][before:] == [{"context": "order", "items": "101:2"}]
    names = ", ".join(b["name"] for b in build_payment_method_buttons(shop.available_methods, "uz"))
    assert i18n.get(reason_reply_key("payment"), "uz", methods=names) in bot.telegram.texts()
    assert not set(bot.telegram.texts()) & bot.error_texts
