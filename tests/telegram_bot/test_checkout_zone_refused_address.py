"""The customer bot never offers an address the delivery zone refuses (zone-refusal plan 2026-12-14 §3, §4.4).

The backend publishes the answer on every address row it sends (`UserAddress.to_dict()`'s `in_delivery_zone`, built
here by the real serializer through `address_row`, so the real zone rule decides each row) and refuses an order to
such an address with a 400 whose `data.error_code` is ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE. The bot reads the field,
never the coordinates:

* every picker that offers a saved address (checkout, the duplicate-address prompt, the subscription's creation and
  Change address menus) draws such a row as `🚫 {name} — {outside delivery area}` sending `zone_refused_address`,
  whose tap is an alert and nothing else;
* the single-address card names it under the zone sentence and has no "Yes, deliver here";
* a reorder or Your-usual hand-off of such an address runs the regular flow instead of the payment picker;
* a refused POST /orders says the zone sentence and opens the picker again.

Every update goes in through the real PTB dispatcher; only the backend and Telegram are faked.
"""

from __future__ import annotations

import json

import pytest
from telegram.helpers import escape_markdown

import bot as bot_module  # noqa: F401
import utils as utils_module
from handlers.profile import ADDRESS_DUPLICATE
from handlers.subscriptions import SELECT_PAYMENT
from keyboards import ZONE_REFUSED_ADDRESS_CALLBACK
from menu_keyboard import MENU_KEYBOARD_STATE_KEY, wanted_menu_labels

# AFTER the bot import, for the sys.path reason test_agent_order_callbacks.py documents.
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS  # noqa: E402
from business_app.utils.geo_validation import ORDER_ADDRESS_OUTSIDE_ZONE_CODE  # noqa: E402

from tests.integration.address_row_builders import address_row, customer_list_row, possible_duplicate_body
from tests.telegram_bot.ptb_harness import DEFAULT_USER_ID, backend_failure, build_bot_harness
from tests.telegram_bot.test_checkout_journey_dispatcher import (
    BOTTLE_19L,
    Shop,
    backend_calls,
    expire_dedup_window,
    fill_cart,
    reach_confirmation,
)
from tests.telegram_bot.test_order_water_and_order_again import CANDIDATE, serve_reorder
from tests.telegram_bot.test_subscription_flow_journeys import (
    ADDRESS_ID,
    OTHER_ADDRESS_ID,
    build_subscription_bot,
    reach_address_screen,
)
from tests.telegram_bot.test_subscription_flow_journeys import TRANSLATIONS as SUBSCRIPTION_COPY

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

LANGUAGES = ("uz", "ru", "en")
# Production copy: every seeded telegram.* row. The customer row reads uz.
TRANSLATIONS = {
    (language, key): row[language]
    for key, row in BACKEND_TRANSLATIONS.items()
    if key.startswith("telegram.")
    for language in LANGUAGES
    if isinstance(row, dict) and row.get(language)
}

ZONE_SENTENCE_KEY = "telegram.orders.address_outside_delivery_zone"
ZONE_TAG_KEY = "telegram.orders.address_outside_zone_tag"
ZONE_COPY = {
    (language, key): BACKEND_TRANSLATIONS[key][language]
    for key in (ZONE_SENTENCE_KEY, ZONE_TAG_KEY)
    for language in LANGUAGES
}

IN_ZONE_PIN = (41.2876, 69.2224)  # Chilonzor, Tashkent
OUT_OF_ZONE_PIN = (39.6548, 66.9597)  # Registon, Samarkand

HOME_ID, WORK_ID, DACHA_ID = 900, 901, 902


def uz(key: str) -> str:
    return BACKEND_TRANSLATIONS[key]["uz"]


def refused_label(name: str) -> str:
    return f"🚫 {name} — {uz(ZONE_TAG_KEY)}"


def saved(address_id, title, full_address, pin, **columns) -> dict:
    """A saved address as the backend serves it (`UserAddress.to_dict()`): the zone answer is the real rule's."""
    return address_row(address_id, title=title, full_address=full_address, latitude=pin[0], longitude=pin[1], **columns)


HOME = saved(HOME_ID, "Uy", "Chilonzor 15", IN_ZONE_PIN)
WORK = saved(WORK_ID, "Ish", "Amir Temur 45", IN_ZONE_PIN)
DACHA = saved(DACHA_ID, "Dacha", "Samarqand, Registon ko'chasi 5", OUT_OF_ZONE_PIN)


def save(bot, *rows):
    for row in rows:
        bot.backend.addresses[row["id"]] = row


def user_data(bot):
    return bot.application.user_data[DEFAULT_USER_ID]


def zone_alerts(bot) -> list:
    return [
        answer.params.get("text")
        for answer in bot.telegram.visible_answers
        if answer.params.get("show_alert") and answer.params.get("text") == uz(ZONE_SENTENCE_KEY)
    ]


def zone_refusal(message="Delivery address is outside the delivery zone"):
    """`POST /orders/`'s refusal body (`api/orders.py::_refusal_response`): the sentence in `message`, the code under
    `data.error_code`."""
    return backend_failure(
        message,
        status_code=400,
        data={"success": False, "message": message, "data": {"error_code": ORDER_ADDRESS_OUTSIDE_ZONE_CODE}},
    )


async def _always_allowed(*_args, **_kwargs):
    return True


@pytest.fixture
async def bot(monkeypatch):
    harness = await build_bot_harness(monkeypatch, translations=TRANSLATIONS)
    monkeypatch.setattr(utils_module.rate_limiter, "allow_request", _always_allowed)
    harness.database.user["bot_state"] = json.dumps(
        {
            MENU_KEYBOARD_STATE_KEY: {"labels": wanted_menu_labels("uz", True), "language": "uz", "loyalty": True},
        }
    )
    return harness


@pytest.fixture
def shop(bot, monkeypatch):
    return Shop(bot.backend, monkeypatch)


@pytest.fixture
def user(bot):
    return bot.updates()


def test_the_rows_carry_the_backends_zone_answer():
    """The fixtures' premise, from the real serializer: Tashkent rows are in the zone, the Samarkand one is not."""
    assert (HOME["in_delivery_zone"], WORK["in_delivery_zone"], DACHA["in_delivery_zone"]) == (True, True, False)


# ---------------------------------------------------------------------------
# Checkout
# ---------------------------------------------------------------------------


async def test_the_checkout_picker_tags_the_refused_address_and_its_tap_only_explains(bot, shop, user):
    save(bot, HOME, DACHA)
    await fill_cart(bot, user, BOTTLE_19L, quantity=3)
    await bot.send(user.tap("cart_view"))
    await bot.send(user.tap("cart_checkout"))

    picker = bot.telegram.last_shown()
    assert picker.callback_data() == [
        f"address_{HOME_ID}",
        ZONE_REFUSED_ADDRESS_CALLBACK,
        "add_new_address_checkout",
        "back_to_cart",
    ]
    assert picker.button_labels()[1] == refused_label("Dacha")
    bot.telegram.reset()

    await bot.send(user.tap(ZONE_REFUSED_ADDRESS_CALLBACK, message_id=picker.params.get("message_id")))

    assert zone_alerts(bot) == [uz(ZONE_SENTENCE_KEY)]
    assert bot.telegram.shown == [], "the picker stays as it is"
    assert backend_calls(bot, "GET", "/api/v1/payments/methods") == []
    assert "selected_address_id" not in user_data(bot)

    # The in-zone address still checks out.
    await bot.send(user.tap(f"address_{HOME_ID}"))
    (methods_query,) = backend_calls(bot, "GET", "/api/v1/payments/methods")
    assert methods_query.params["delivery_address_id"] == HOME_ID


async def test_a_single_refused_address_gets_a_card_without_yes(bot, shop, user):
    save(bot, DACHA)
    await fill_cart(bot, user, BOTTLE_19L, quantity=3)
    await bot.send(user.tap("cart_view"))
    await bot.send(user.tap("cart_checkout"))

    card = bot.telegram.last_shown()
    assert [[button["callback_data"] for button in row] for row in card.reply_markup["inline_keyboard"]] == [
        ["add_new_address_checkout", "back_to_cart"],
    ]
    assert uz("telegram.checkout.deliver_here") not in card.button_labels()
    # Named under the zone sentence (MarkdownV2), not under "Delivering to".
    assert card.text.split("\n")[0] == escape_markdown(uz(ZONE_SENTENCE_KEY), version=2)
    assert escape_markdown(uz("telegram.checkout.delivering_to"), version=2) not in card.text
    assert "Dacha" in card.text
    assert backend_calls(bot, "GET", "/api/v1/payments/methods") == []


async def test_a_reorder_of_a_refused_address_runs_the_regular_flow(bot, shop, user):
    """Repeat last hands the last order's address over; outside the zone it is not taken to the payment picker."""
    save(bot, DACHA, WORK)
    serve_reorder(
        bot,
        shop,
        candidate={
            **CANDIDATE,
            "address": {"id": DACHA_ID, "title": "Dacha", "full_address": DACHA["full_address"]},
        },
    )

    await bot.send(user.tap("quick_repeat_last"))

    picker = bot.telegram.last_shown()
    assert picker.callback_data()[:2] == [ZONE_REFUSED_ADDRESS_CALLBACK, f"address_{WORK_ID}"]
    assert backend_calls(bot, "GET", "/api/v1/payments/methods") == []


async def test_a_refused_order_says_why_and_opens_the_picker_again(bot, shop, user):
    """The confirm screen was drawn while the address was in the zone; it moved out before Confirm. The backend's 400
    with the code is worded by the bot's own sentence, the address and method are dropped, and the picker shows the
    address tagged."""
    save(bot, HOME, WORK)
    await fill_cart(bot, user, BOTTLE_19L, quantity=3)
    await reach_confirmation(bot, user, HOME_ID, payment="cash")
    assert user_data(bot)["selected_address_id"] == HOME_ID
    # The address moved out of the zone (an admin re-pinned it), and the order is refused for it.
    save(bot, saved(HOME_ID, "Uy", "Samarqand, Registon ko'chasi 5", OUT_OF_ZONE_PIN))
    shop.order_response = zone_refusal()
    bot.telegram.reset()

    await bot.send(user.tap("confirm_order"))

    assert shop.orders == []
    assert shop.cart == {BOTTLE_19L: 3}, "a refused order keeps the cart"
    (answer,) = bot.telegram.visible_answers
    assert answer.params.get("text") == uz(ZONE_SENTENCE_KEY)
    assert answer.params.get("show_alert") is True
    assert "Delivery address is outside" not in " ".join(bot.telegram.seen_texts)
    picker = bot.telegram.last_shown()
    assert picker.callback_data() == [
        ZONE_REFUSED_ADDRESS_CALLBACK,
        f"address_{WORK_ID}",
        "add_new_address_checkout",
        "back_to_cart",
    ]
    assert not {"selected_address_id", "selected_payment_method", "confirm_expected_total"} & set(user_data(bot))

    # A queued Confirm cannot post the dropped address again.
    expire_dedup_window()
    await bot.send(user.tap("confirm_order"))
    assert len(backend_calls(bot, "POST", "/api/v1/orders")) == 1


# ---------------------------------------------------------------------------
# The duplicate-address prompt
# ---------------------------------------------------------------------------

DUPLICATE_COPY = {
    (language, key): BACKEND_TRANSLATIONS[key][language]
    for key in (
        "telegram.address.duplicate_prompt_header",
        "telegram.address.duplicate_prompt_footer",
        "telegram.address.duplicate_new_button",
        "telegram.address.duplicate_use_button",
    )
    for language in LANGUAGES
}


async def test_the_duplicate_prompts_use_is_the_refused_button_for_an_out_of_zone_candidate(monkeypatch):
    from tests.telegram_bot.test_manual_address_entry_journey import UZ, build_address_bot, state

    bot = await build_address_bot(monkeypatch, translations={**UZ, **DUPLICATE_COPY, **ZONE_COPY})
    user = bot.updates()
    save(bot, DACHA)
    bot.backend.route(
        "POST",
        "/api/v1/auth/addresses",
        lambda _call: backend_failure(
            "Conflict",
            409,
            data=possible_duplicate_body([DACHA | {"distance_m": 14}], move_address_id=None),
        ),
    )

    await bot.send(user.tap("add_new_address_checkout"))
    # The new pin is in the zone (the location step refuses one outside it); the saved address next to it, across
    # the zone's edge, is not.
    await bot.send(user.location(*IN_ZONE_PIN))
    await bot.send(user.tap("addr_title_home"))
    assert state(bot) == ADDRESS_DUPLICATE, bot.telegram.texts()

    prompt = bot.telegram.last_shown()
    assert prompt.callback_data() == [ZONE_REFUSED_ADDRESS_CALLBACK, "adup_new", "cancel_address_creation"]
    assert prompt.button_labels()[0] == refused_label("Dacha")
    writes_before = [call for call in bot.backend.calls if call.method != "GET"]
    bot.telegram.reset()

    await bot.send(user.tap(ZONE_REFUSED_ADDRESS_CALLBACK, message_id=prompt.params.get("message_id")))

    assert zone_alerts(bot) == [uz(ZONE_SENTENCE_KEY)]
    assert state(bot) == ADDRESS_DUPLICATE, "the prompt stays open: Save as new and Cancel still work"
    assert [call for call in bot.backend.calls if call.method != "GET"] == writes_before
    assert backend_calls(bot, "GET", "/api/v1/payments/methods") == []


# ---------------------------------------------------------------------------
# Subscriptions
# ---------------------------------------------------------------------------


async def test_the_subscription_address_step_tags_the_refused_address(monkeypatch):
    bot = await build_subscription_bot(monkeypatch, translations={**SUBSCRIPTION_COPY, **ZONE_COPY})
    user = bot.updates()
    save(
        bot,
        saved(ADDRESS_ID, "Uy", "15, Chilonzor dahasi, Toshkent", IN_ZONE_PIN),
        saved(OTHER_ADDRESS_ID, "Dacha", "Samarqand, Registon ko'chasi 5", OUT_OF_ZONE_PIN),
    )

    await reach_address_screen(bot, user)

    picker = bot.telegram.last_shown()
    assert list(zip(picker.button_labels(), picker.callback_data()))[:2] == [
        ("Uy", f"addr_{ADDRESS_ID}"),
        (refused_label("Dacha"), ZONE_REFUSED_ADDRESS_CALLBACK),
    ]
    bot.telegram.reset()

    await bot.send(user.tap(ZONE_REFUSED_ADDRESS_CALLBACK, message_id=picker.params.get("message_id")))

    assert zone_alerts(bot) == [uz(ZONE_SENTENCE_KEY)]
    assert bot.conversation_state("subscription_creation") == SELECT_PAYMENT, "still on the address step"
    assert bot.telegram.shown == []


async def test_change_address_tags_the_refused_address_and_its_tap_only_explains(monkeypatch):
    from tests.telegram_bot.test_order_customer_actions_dispatcher import tap
    from tests.telegram_bot.test_subscription_address_and_payment_dispatcher import PREVIEW, _bot

    bot = await _bot(monkeypatch, "write_address_move")  # an English customer; the card's address is id 1
    # Office (id 2) re-pinned outside the zone; the rows are the real serializer's.
    current = address_row(
        1, full_address="1 Test St, Tashkent", is_default=True, latitude=IN_ZONE_PIN[0], longitude=IN_ZONE_PIN[1]
    )
    office = address_row(
        2,
        title="Office",
        full_address="Samarqand, Registon ko'chasi 5",
        latitude=OUT_OF_ZONE_PIN[0],
        longitude=OUT_OF_ZONE_PIN[1],
    )
    bot.backend.route(
        "GET",
        "/api/v1/auth/addresses",
        lambda _call: {"data": {"addresses": [customer_list_row(current), customer_list_row(office)]}},
    )

    await tap(bot, "change_address_1")

    menu = bot.telegram.last_shown()
    tag = BACKEND_TRANSLATIONS[ZONE_TAG_KEY]["en"]
    assert menu.callback_data() == [ZONE_REFUSED_ADDRESS_CALLBACK, "edit_sub_1"]
    assert menu.button_labels()[0] == f"🚫 Office — {tag}"
    bot.telegram.reset()

    await tap(bot, ZONE_REFUSED_ADDRESS_CALLBACK)

    (alert,) = [answer for answer in bot.telegram.visible_answers if answer.params.get("show_alert")]
    assert alert.params.get("text") == BACKEND_TRANSLATIONS[ZONE_SENTENCE_KEY]["en"]
    assert bot.telegram.shown == []
    assert [call for call in bot.backend.calls if call.endpoint == PREVIEW] == []
