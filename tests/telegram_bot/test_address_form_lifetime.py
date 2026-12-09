"""The address form's lifetime (spec 2026-12-08 §5, owner decisions D11, D12, D15).

* D11: the form has no idle timeout. Left alone, it stays open, across a restart too.
* D12/D15: ANY other customer activity in the bot ends it before that activity reaches its destination: an order
  screen, an old inline button, a command, a menu label, text the form does not take. The destination is still
  drawn. Updates the customer did not make (`my_chat_member`, edits) are not activity.
* Free text at a button-only step (region, district, geocode confirm) is most likely a mistaken answer: the step is
  shown again with its buttons and the form stays.
* Free text at the share-location step goes to the Support Inbox AND the step is shown again; the form stays
  (owner, 2026-12-09). A menu label typed there still leaves it.
* A late tap on one of the form's own buttons (a second Skip queued behind the first) keeps the form: only its
  spinner is stopped (owner, 2026-12-09).
* Closing keeps an address the pin branch already created; only Cancel deletes it.
* `bot_state.address_draft` is gone: PTB's persisted conversation is the one record of an open form.

Every test drives the real `Application` (tests/telegram_bot/ptb_harness.py); only Telegram, the backend and the
bot's SQL are faked.
"""

import json

import pytest
from telegram.ext import ConversationHandler

from flow_conversation import FLOW_TIMERS_KEY
from flow_exit import ADDRESS_CONVERSATION
from handlers.conversation_states import (
    ADDRESS_APARTMENT,
    ADDRESS_BUILDING,
    ADDRESS_DELIVERY_INSTRUCTIONS,
    ADDRESS_DISTRICT,
    ADDRESS_FLOOR,
    ADDRESS_GEOCODE_CONFIRM,
    ADDRESS_LOCATION,
    ADDRESS_REGION,
    ADDRESS_STREET,
    ADDRESS_TITLE,
)
from keyboards import orders_page_callback

from tests.telegram_bot import test_manual_address_entry_journey as address_form
from tests.telegram_bot.ptb_harness import DEFAULT_CHAT_ID, DEFAULT_USER_ID, backend_failure
from tests.telegram_bot.test_flows_survive_restart import (  # noqa: F401  (fixtures)
    namespace,
    restart,
    store,
)
from tests.telegram_bot.test_menu_label_routing import MENU_LABEL_TRANSLATIONS, MENU_LABELS

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

KEY = (DEFAULT_CHAT_ID, DEFAULT_USER_ID)
ADDRESS = ADDRESS_CONVERSATION
SUPPORT = "/api/v1/support/messages"
HELP_LABEL = MENU_LABELS["telegram.menu.support"]["uz"]

TRANSLATIONS = {
    **address_form.UZ,
    **MENU_LABEL_TRANSLATIONS,
    "telegram.main_menu": "ASOSIY-MENYU",
    "telegram.orders.no_orders": "BUYURTMALAR-YOQ",
    "telegram.support.menu_intro": "YORDAM-EKRANI",
    "telegram.help.command_hint": "PASTDAGI-TUGMALAR",
    "telegram.address.form_closed": "MANZIL-FORMASI-YOPILDI",
    "telegram.address.title_prompt": "Bu manzilga nom bering",
}

# Inside TASHKENT_POLYGON, so the pin branch's delivery-zone check accepts it.
PIN_LAT = 41.2876
PIN_LNG = 69.2224


class BotStateWrites(address_form.AddressBookDatabase):
    """`AddressBookDatabase` that also keeps every `bot_state` document the bot wrote."""

    async def execute(self, query, *args):
        if "bot_state" in query and args:
            self.__dict__.setdefault("bot_state_writes", []).append(json.loads(args[0]))
        return await super().execute(query, *args)


@pytest.fixture
async def bot(monkeypatch):
    return await address_form.build_address_bot(monkeypatch, translations=TRANSLATIONS)


@pytest.fixture
def user(bot):
    return bot.updates()


def state(bot):
    return bot.conversation_state(ADDRESS)


def user_data(bot):
    return bot.application.user_data.get(DEFAULT_USER_ID, {})


def calls(bot, method, endpoint):
    return [c for c in bot.backend.calls if c.method == method and c.endpoint == endpoint]


def support_posts(bot):
    return [c.data for c in calls(bot, "POST", SUPPORT)]


async def send_fresh(bot, update):
    """One update from a clean slate: only what THIS send showed and called."""
    address_form.let_the_dedup_window_lapse()
    bot.telegram.reset()
    bot.backend.calls.clear()
    await bot.send(update)


async def name_a_pin(bot, user):
    """The pin branch up to the title, which creates the address row; returns its id."""
    await bot.send(user.tap("add_new_address"))
    await bot.send(user.location(PIN_LAT, PIN_LNG))
    assert state(bot) == ADDRESS_TITLE
    await bot.send(user.tap("addr_title_home"))
    assert state(bot) == ADDRESS_APARTMENT
    (address_id,) = bot.backend.addresses
    return address_id


# ---------------------------------------------------------------------------
# D11: no idle timeout
# ---------------------------------------------------------------------------


async def test_address_form_has_no_idle_timeout(bot):
    address = bot.conversation(ADDRESS)
    assert address.conversation_timeout in (None, 0)
    assert ConversationHandler.TIMEOUT not in address.states


async def test_a_consumed_step_still_writes_the_timer_record(bot, user):
    """The form's steps are `_consumes`-wrapped (they raise `ApplicationHandlerStop`); the record is written anyway,
    with no deadline, which is what a restart reads to leave the form open."""
    await bot.send(user.tap("add_new_address"))
    await bot.send(user.text(address_form.MANUAL_BUTTON))
    assert state(bot) == ADDRESS_REGION

    record = user_data(bot)[FLOW_TIMERS_KEY][ADDRESS]
    assert record["deadline"] is None
    assert (record["chat_id"], record["user_id"]) == KEY
    # Only a timeout handler reads the stored update; with no deadline none runs, so the customer's message is not
    # kept in Redis for nothing.
    assert "update" not in record
    assert KEY not in bot.conversation(ADDRESS).timeout_jobs


async def test_an_open_form_survives_a_restart_with_no_timer(monkeypatch, store):  # noqa: F811
    """The `deadline is None` restore path: the form stays open, no timeout job is armed, the next answer continues."""

    def build(database=None):
        return address_form.build_address_bot(
            monkeypatch, persistence=store(), translations=TRANSLATIONS, database=database,
        )

    old = await build()
    user = old.updates()
    await address_form.walk_to_the_street_prompt(old, user)

    new = await restart(old, lambda: build(database=old.database), user)

    assert state(new) == ADDRESS_STREET
    assert KEY not in new.conversation(ADDRESS).timeout_jobs
    assert user_data(new)[FLOW_TIMERS_KEY][ADDRESS]["deadline"] is None

    await new.send(user.text("Bunyodkor"))

    assert state(new) == ADDRESS_BUILDING
    assert user_data(new)["temp_address_data"]["street_address"] == "Bunyodkor"
    assert support_posts(new) == []


# ---------------------------------------------------------------------------
# D12/D15: any other activity ends the form; the update still reaches its destination
# ---------------------------------------------------------------------------


async def test_order_screen_tap_ends_the_form_and_opens_the_screen(bot, user):
    await address_form.walk_to_the_street_prompt(bot, user)

    await send_fresh(bot, user.tap(orders_page_callback(1)))

    assert state(bot) is None
    assert "temp_address_data" not in user_data(bot)
    assert ADDRESS not in user_data(bot).get(FLOW_TIMERS_KEY, {})
    assert calls(bot, "GET", "/api/v1/orders/"), "the orders screen was never asked for"
    assert bot.telegram.last_shown().text == "BUYURTMALAR-YOQ"


async def test_old_inline_button_ends_the_form(bot, user):
    await address_form.walk_to_the_street_prompt(bot, user)

    await send_fresh(bot, user.tap("product_5", message_id=3))

    assert state(bot) is None
    assert "temp_address_data" not in user_data(bot)
    assert calls(bot, "GET", "/api/v1/products/5"), "the product's quantity screen was never asked for"


async def test_command_ends_the_form(bot, user):
    await address_form.walk_to_the_street_prompt(bot, user)

    await send_fresh(bot, user.command("menu"))

    assert state(bot) is None
    assert "temp_address_data" not in user_data(bot)
    assert bot.telegram.last_shown().text == "ASOSIY-MENYU"


async def test_support_text_from_menu_ends_the_form(bot, user):
    """Spec §5: at a button-only step the customer reaches Support through the menu, which ends the form."""
    await address_form.start_manual_entry(bot, user)

    await send_fresh(bot, user.text(HELP_LABEL))

    assert state(bot) is None
    assert bot.telegram.last_shown().text == "YORDAM-EKRANI\n\nPASTDAGI-TUGMALAR"

    await send_fresh(bot, user.text("Suv qachon keladi?"))

    assert support_posts(bot) == [{"content": "Suv qachon keladi?", "message_type": "text"}]


async def test_text_at_the_location_step_reaches_support_and_shows_the_step_again(bot, user):
    """Owner, 2026-12-09 (I-3): words typed at the share-location step go to the Support Inbox, exactly as typed and
    silently (no ack line), and the location step is shown again: its prompt, the share keyboard, the pin re-armed.
    The form stays at the step, and a pin afterwards carries on."""
    await bot.send(user.tap("add_new_address"))
    assert state(bot) == ADDRESS_LOCATION

    await send_fresh(bot, user.text("Salom, suv kerak"))

    assert state(bot) == ADDRESS_LOCATION
    assert support_posts(bot) == [{"content": "Salom, suv kerak", "message_type": "text"}]
    (prompt,) = bot.telegram.shown
    assert prompt.text == TRANSLATIONS["telegram.address.location_prompt_enhanced"]
    assert prompt.reply_markup["keyboard"] == [
        [{"text": TRANSLATIONS["telegram.address.share_location_button"], "request_location": True}],
        [{"text": address_form.MANUAL_BUTTON}],
    ], "not the keyboard the step first sent"
    assert user_data(bot)["awaiting_location"] is True, "the pin prompt was not armed again"
    assert "MANZIL-FORMASI-YOPILDI" not in bot.telegram.texts()

    await send_fresh(bot, user.location(PIN_LAT, PIN_LNG))

    assert state(bot) == ADDRESS_TITLE, "the pin after the re-shown step did not carry the form on"
    assert support_posts(bot) == []


async def test_a_failed_support_capture_at_the_location_step_still_shows_the_step_again(bot, user):
    bot.backend.route("POST", SUPPORT, lambda _call: backend_failure("inbox down", status_code=500))
    await bot.send(user.tap("add_new_address"))

    await send_fresh(bot, user.text("Salom, suv kerak"))

    assert state(bot) == ADDRESS_LOCATION
    assert [call.text for call in bot.telegram.shown] == [TRANSLATIONS["telegram.address.location_prompt_enhanced"]]


async def test_a_menu_label_typed_at_the_location_step_still_leaves_the_form(bot, user):
    """The flow exit (group -3) reads labels before the address conversation (group -2) could take the text."""
    await bot.send(user.tap("add_new_address"))
    assert state(bot) == ADDRESS_LOCATION

    await send_fresh(bot, user.text(HELP_LABEL))

    assert state(bot) is None
    assert "temp_address_data" not in user_data(bot)
    assert support_posts(bot) == []
    assert "YORDAM-EKRANI\n\nPASTDAGI-TUGMALAR" in bot.telegram.texts()
    assert TRANSLATIONS["telegram.address.location_prompt_enhanced"] not in bot.telegram.texts()


async def test_chat_member_update_does_not_end_the_form(bot, user):
    await address_form.walk_to_the_street_prompt(bot, user)

    await send_fresh(bot, user.bot_membership("member", old_status="kicked"))

    assert state(bot) == ADDRESS_STREET
    assert user_data(bot)["temp_address_data"]["district"] == address_form.DISTRICT_KEY


# ---------------------------------------------------------------------------
# Free text at a button-only step: shown again, form kept
# ---------------------------------------------------------------------------


async def test_text_at_region_step_reprompts_and_keeps_the_form(bot, user):
    await address_form.start_manual_entry(bot, user)

    await send_fresh(bot, user.text("Toshkent"))

    assert state(bot) == ADDRESS_REGION
    shown = bot.telegram.last_shown()
    assert shown.text == TRANSLATIONS["telegram.address.select_region"]
    assert any(data.startswith("region_") for data in shown.callback_data())
    assert support_posts(bot) == []
    assert "MANZIL-FORMASI-YOPILDI" not in bot.telegram.texts()


async def test_text_at_district_step_reprompts_and_keeps_the_form(bot, user):
    await address_form.start_manual_entry(bot, user)
    await bot.send(user.tap("region_tashkent_city"))

    await send_fresh(bot, user.text("Chilonzor"))

    assert state(bot) == ADDRESS_DISTRICT
    shown = bot.telegram.last_shown()
    assert shown.text == TRANSLATIONS["telegram.address.select_district"]
    assert f"district_{address_form.DISTRICT_KEY}" in shown.callback_data()
    assert support_posts(bot) == []


async def test_text_at_geocode_confirm_step_reprompts_and_keeps_the_form(bot, user):
    await address_form.walk_to_the_geocode_confirmation(bot, user)

    await send_fresh(bot, user.text("ha"))

    assert state(bot) == ADDRESS_GEOCODE_CONFIRM
    assert bot.telegram.of("sendLocation"), "the pin the customer confirms was not shown again"
    assert "confirm_geocode" in bot.telegram.last_shown().callback_data()
    assert support_posts(bot) == []

    await send_fresh(bot, user.tap("confirm_geocode"))
    assert state(bot) == ADDRESS_TITLE, "the form carries on from the re-shown step"


# ---------------------------------------------------------------------------
# A late tap on the form's own button keeps the form (owner, 2026-12-09)
# ---------------------------------------------------------------------------


async def walk_to_the_delivery_instructions(bot, user):
    await address_form.walk_to_the_street_prompt(bot, user)
    for answer, step in (
        ("Bunyodkor", ADDRESS_BUILDING), ("15", ADDRESS_APARTMENT), ("45", ADDRESS_FLOOR),
        ("9", ADDRESS_DELIVERY_INSTRUCTIONS),
    ):
        await bot.send(user.text(answer))
        assert state(bot) == step


def assert_spinner_stopped_quietly(bot):
    """One answer to the tap, with no text and no alert, and the buttons left where they are."""
    (answer,) = bot.telegram.of("answerCallbackQuery")
    assert not answer.params.get("text") and not answer.params.get("show_alert")
    assert bot.telegram.of("editMessageReplyMarkup") == []
    assert "MANZIL-FORMASI-YOPILDI" not in bot.telegram.texts()


async def test_a_late_second_skip_at_delivery_instructions_keeps_the_form(bot, user):
    """Skip at delivery instructions waits on the geocoder, so an impatient second tap outlives the 2 s dedup window
    and arrives when the form already stands on the geocode confirmation, which does not take it. It is the form's
    own button, not other activity: the form and every answer stay, the spinner stops, and the next answer goes on."""
    await walk_to_the_delivery_instructions(bot, user)
    await bot.send(user.tap("skip_delivery_instructions"))
    assert state(bot) == ADDRESS_GEOCODE_CONFIRM

    await send_fresh(bot, user.tap("skip_delivery_instructions"))

    assert state(bot) == ADDRESS_GEOCODE_CONFIRM
    assert user_data(bot)["temp_address_data"]["street_address"] == "Bunyodkor"
    assert calls(bot, "POST", "/api/v1/addresses/geocode") == [], "the late tap was answered as a second Skip"
    assert_spinner_stopped_quietly(bot)

    await send_fresh(bot, user.tap("confirm_geocode"))

    assert state(bot) == ADDRESS_TITLE


async def test_an_old_title_tap_after_the_title_step_keeps_the_form(bot, user):
    """The pin branch's title tap creates the row; a second one queued behind it lands at the apartment step."""
    address_id = await name_a_pin(bot, user)

    await send_fresh(bot, user.tap("addr_title_home"))

    assert state(bot) == ADDRESS_APARTMENT
    assert list(bot.backend.addresses) == [address_id]
    assert calls(bot, "POST", "/api/v1/auth/addresses") == [], "the late tap created a second address"
    assert_spinner_stopped_quietly(bot)

    await send_fresh(bot, user.text("45"))

    assert state(bot) == ADDRESS_FLOOR


# ---------------------------------------------------------------------------
# The pin branch's row: closing keeps it, Cancel deletes it
# ---------------------------------------------------------------------------


async def test_closing_after_pin_title_keeps_the_address(bot, user):
    address_id = await name_a_pin(bot, user)

    await send_fresh(bot, user.tap(orders_page_callback(1)))

    assert state(bot) is None
    assert [c for c in bot.backend.calls if c.method == "DELETE"] == []
    assert address_id in bot.backend.addresses


async def test_cancel_after_pin_title_deletes_the_address(bot, user):
    address_id = await name_a_pin(bot, user)

    await send_fresh(bot, user.tap("cancel_address_creation"))

    assert state(bot) is None
    assert calls(bot, "DELETE", f"/api/v1/auth/addresses/{address_id}")
    assert address_id not in bot.backend.addresses


# ---------------------------------------------------------------------------
# No second record of the open form
# ---------------------------------------------------------------------------


async def test_no_address_draft_written(monkeypatch):
    database = BotStateWrites()
    bot = await address_form.build_address_bot(monkeypatch, translations=TRANSLATIONS, database=database)
    user = bot.updates()

    await address_form.walk_to_the_geocode_confirmation(bot, user)
    await bot.send(user.tap("confirm_geocode"))
    await bot.send(user.tap("addr_title_home"))

    assert state(bot) is None and len(bot.backend.addresses) == 1, "the walk saved the address"
    writes = database.__dict__.get("bot_state_writes", [])
    assert writes, "the walk wrote no bot_state at all, so this proves nothing"
    assert [w for w in writes if "address_draft" in w] == []
