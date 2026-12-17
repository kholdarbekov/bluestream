"""🔄 Hand over: water or van stock, and the receiver's blind count (spec 2026-11-18 §6.17, §6.24; pre-flight F4, F5,
F13; Task 38).

The staff bot's real PTB `Application` (`build_staff_harness`) is driven by taps and typed text. Wherever a van-stock
screen is read, its own HTTP funnel (signing included) is answered by the REAL Flask app, so the hub's `trip` and
`stock` halves, `GET /staff/stock/transfers/recipients`, `GET /staff/stock/mine`, `GET /staff/stock/transfers/pending`
and every answer (the outcome, the 409 `STOCK_ANSWER_STALE`) are the backend's own; every request the bot sent is
recorded and asserted exactly. A push reaches the bot through the real `/internal/stock-event` door with the payload
the backend published (the `enqueued` recorder). The 💧 water branch re-runs a 10 L send journey on its recorded
fixtures through the new choice. Only Telegram, the bot's own SQL, its token Redis and Celery are faked. The copy is
the seed's uz table; the texts the spec gives are asserted word for word.
"""

from types import SimpleNamespace

import pytest

from business_app.models.van_stock import StockTransfer
from business_app.services.van_stock.transfers import StockTransfers
from shared.enums import StockTransferStatus
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `pump`, `van`, `slack`, ...)
    make_accessory,
    make_van,
    open_case,
    pump,
    put_on_van,
    slack,
    trip_on_van,
    van,
    van_stock_clock,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import big, trip_driver  # noqa: F401  (`big` is a fixture)
from tests.staff_bot.conftest import trip_fixture
from tests.staff_bot.ptb_harness import DEFAULT_DRIVER_TELEGRAM_ID, staff_backend_failure
from tests.staff_bot.test_staff_bottle_flows_dispatcher import (
    HUB,
    TRANSFER_RECIPIENTS,
    TRANSFERS,
    backend_calls,
    build_driver as build_bottle_driver,
    open_cash_hub,
    sign_in as bottle_sign_in,
    user_data,
)
from tests.staff_bot.test_staff_delivery_journey_dispatcher import (  # noqa: F401  (autouse fixture)
    _isolated_route_card_state,
)
from tests.staff_bot.test_trip_load_picker_journey import recorded
from tests.staff_bot.test_trip_send_journey import AHMAD, CANCEL, PICKER, SEND, type_line
from tests.staff_bot.test_van_stock_screen_journey import _driver_bot, aziz, copy_table, me  # noqa: F401  (fixtures)
from tests.staff_bot.test_webhook_stock_event import (  # noqa: F401  (`_webhook_secret` is an autouse fixture)
    _webhook_secret,
    body_for,
    post,
    pushed,
    stock_door,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ME_TG = DEFAULT_DRIVER_TELEGRAM_ID
OTHER_TG = 910000002
CONVERSATION = "staff_bottle_transfer"
RECEIVE_CONVERSATION = "staff_stock_receive"

HAND_OVER = "staff_bottle_transfer_start"
MY_TRIP = "staff_bottle_my_accountability"
INBOX = "staff_bottle_transfers_pending"
VAN_SCREEN = "staff_van_stock"
CASH_HUB = "staff_cash_hub"

RECIPIENTS = "/api/v1/staff/stock/transfers/recipients"
MINE = "/api/v1/staff/stock/mine"
SEND_URL = "/api/v1/staff/stock/transfers"
PENDING = "/api/v1/staff/stock/transfers/pending"
ANSWER = "/api/v1/staff/stock/transfers/{}/answer"
CANCEL_URL = "/api/v1/staff/stock/transfers/{}/cancel"
DRIVER_HUB = "/api/v1/staff/driver/hub"
SESSION_CURRENT = "/api/v1/staff/bottles/session/current"

# A push's message: the bot draws the receiver's count into it, so its taps carry its id.
PUSH_MESSAGE = 7001

# The spec's own wording (§6.17), word for word.
RECEIVE_ONE_PUMP = "Aziz sizga 🚚 tovar bermoqda: Qo'l nasosi. Nechta oldingiz?"
CHOICE = ["💧 Suv", "🚚 Mashinadagi tovar", "⬅️ Orqaga"]
STALE = "❌ Bu allaqachon yopilgan, shuning uchun hech narsa o'zgarmadi."
SLIP = "Iltimos, musbat son kiriting."


@pytest.fixture
def world(client, app, db, van_stock_clock, enqueued, slack, me, aziz, pump, van):
    """Me (Bobur, the bot's driver, uz) and Aziz, each answering for a van of his own: Damas and Labo."""
    labo = make_van(db, name="Labo", plate="01B456CD")
    return SimpleNamespace(
        client=client,
        app=app,
        db=db,
        clock=van_stock_clock,
        enqueued=enqueued,
        slack=slack,
        me=me,
        aziz=aziz,
        pump=pump,
        van=van,
        labo=labo,
    )


def _on_van(w, driver, vehicle, *, pumps=0):
    """`driver` answers for `vehicle` and delivers from it (his latest trip there, closed: no trip open now), with
    `pumps` on it."""
    trip_on_van(w.db, driver, vehicle, status="closed")
    if pumps:
        put_on_van(w.db, vehicle, w.pump, pumps)


def _calls(driver, path):
    return [call for call in driver.backend.sent if call[1] == path]


def _paths(driver):
    """The paths the bot read or wrote since the last reset, in order (the sign-in excluded)."""
    return [(method, path) for method, path, _body in driver.backend.sent if "/auth/" not in path]


def _message_id(call) -> int:
    return int(call.params["message_id"])


def _no_digit(text: str) -> bool:
    return not any(character.isdigit() for character in text)


async def _uz_sender(monkeypatch):
    """`test_trip_send_journey.uz_sender` over the whole seeded copy (the van-stock words included): the recorded
    `session_open_mixed` trip, Ahmad to hand over to, signed in, the Cash hub open."""
    harness = await build_bottle_driver(monkeypatch, language="uz", translations=copy_table())
    harness.backend.route("GET", SESSION_CURRENT, lambda _call: recorded("session_open_mixed"))
    harness.backend.route(
        "GET",
        TRANSFER_RECIPIENTS,
        lambda _call: [{"user_id": AHMAD, "name": "Ahmad", "bottle_status": "own_session"}],
    )
    driver_updates, labels = await bottle_sign_in(harness)
    await open_cash_hub(harness, driver_updates, labels, "uz")
    return harness, driver_updates


def _send_as(w, sender, receiver, *lines):
    """The sender's 🚚 Give through the real route, with the body the bot sends; returns the transfer id."""
    body = {"receiver_id": receiver.id, "lines": [{"product_id": p.id, "quantity": n} for p, n in lines]}
    r = w.client.post(SEND_URL, json=body, headers=driver_headers(w.app, sender))
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]["id"]


async def _my_trip(driver):
    """💰 Cash, then 📊 My trip: the trip buttons as the hub publishes them."""
    await driver.bot.send(driver.tapper.tap(CASH_HUB))
    await driver.bot.send(driver.tapper.tap(MY_TRIP))
    return driver.bot.telegram.last_shown()


async def _push(monkeypatch, driver, event, payload):
    """Deliver one van-stock push through the real door; return the message Telegram received."""
    async with stock_door(monkeypatch, driver.bot) as door:
        assert await post(door, body_for(event, payload, telegram_id=ME_TG)) == 200
    message = driver.bot.telegram.last_shown()
    driver.bot.telegram.reset()
    return message


# --------------------------------------------------------------------------- #
# Which Give: the hub's two published halves (pre-flight F5)
# --------------------------------------------------------------------------- #


async def test_with_only_van_stock_to_give_hand_over_goes_straight_to_the_drivers_on_another_van(monkeypatch, world):
    """No trip open (only van stock to give): My trip still draws 🔄 (`stock.give`), and it never asks 💧 / 🚚."""
    w = world
    _on_van(w, w.me, w.van, pumps=3)
    _on_van(w, w.aziz, w.labo)
    driver = await _driver_bot(w.app, monkeypatch)

    trip_menu = await _my_trip(driver)
    assert HAND_OVER in trip_menu.callback_data()
    driver.backend.sent.clear()

    await driver.bot.send(driver.tapper.tap(HAND_OVER))

    shown = driver.bot.telegram.last_shown()
    assert shown.text == "🚚 Tovarni kimga berasiz? Boshqa mashinadagi haydovchilar:"
    assert shown.button_labels() == ["👤 Aziz — Labo", "⬅️ Orqaga"]
    assert shown.callback_data() == [f"staff_give_stock_to_{w.aziz.id}", CASH_HUB]
    assert _paths(driver) == [("GET", DRIVER_HUB), ("GET", RECIPIENTS), ("GET", MINE)]
    assert driver.bot.conversation_state(CONVERSATION) is not None
    assert not driver.errors, driver.errors


async def test_with_one_van_hand_over_is_not_drawn_for_van_stock_alone(monkeypatch, world):
    """One active van: nobody is on another van, so the hub publishes no Give (`stock.give` false) and My trip draws
    no 🔄 for a driver with only van stock; the 🚚 screen has no Give either."""
    w = world
    w.labo.is_active = False
    w.db.session.commit()
    _on_van(w, w.me, w.van, pumps=3)
    driver = await _driver_bot(w.app, monkeypatch)

    trip_menu = await _my_trip(driver)

    assert HAND_OVER not in trip_menu.callback_data()
    await driver.bot.send(driver.tapper.tap(VAN_SCREEN))
    assert HAND_OVER not in driver.bot.telegram.last_shown().callback_data()
    assert not driver.errors, driver.errors


def _water_and_van_stock(w, big_product):
    """My trip open on Damas with 40 × 19 L to hand over and 3 pumps on the van; Aziz answers for Labo."""
    session = trip_on_van(w.db, w.me, w.van)
    session.bottles_loaded = 40
    w.db.session.commit()
    put_on_van(w.db, w.van, w.pump, 3)
    _on_van(w, w.aziz, w.labo)


async def test_with_water_and_van_stock_to_give_hand_over_asks_which_first(monkeypatch, world, big):
    w = world
    _water_and_van_stock(w, big)
    driver = await _driver_bot(w.app, monkeypatch)
    trip_menu = await _my_trip(driver)
    assert HAND_OVER in trip_menu.callback_data()
    driver.backend.sent.clear()

    await driver.bot.send(driver.tapper.tap(HAND_OVER))

    choice = driver.bot.telegram.last_shown()
    assert choice.text == "🔄 Nimani berasiz?"
    assert choice.button_labels() == CHOICE
    assert choice.callback_data() == ["staff_give_water", "staff_give_stock", CASH_HUB]
    assert _paths(driver) == [("GET", DRIVER_HUB)], "a branch was read before the driver chose"

    await driver.bot.send(driver.tapper.tap("staff_give_stock"))

    shown = driver.bot.telegram.last_shown()
    assert shown.callback_data() == [f"staff_give_stock_to_{w.aziz.id}", CASH_HUB]
    assert _paths(driver)[1:] == [("GET", RECIPIENTS), ("GET", MINE)]
    assert ("GET", SESSION_CURRENT) not in _paths(driver)
    assert not driver.errors, driver.errors


async def test_with_one_van_left_nobody_is_listed_and_the_join_hint_says_why(monkeypatch, world, big):
    """The choice was drawn while Labo was active; by the 🚚 tap it is not: one van, so nobody is on another van and
    the hint says the other driver joins the trip on it (spec §6.17)."""
    w = world
    _water_and_van_stock(w, big)
    driver = await _driver_bot(w.app, monkeypatch)
    await driver.bot.send(driver.tapper.tap(HAND_OVER))
    assert driver.bot.telegram.last_shown().button_labels() == CHOICE
    w.labo.is_active = False
    w.db.session.commit()
    driver.backend.sent.clear()

    await driver.bot.send(driver.tapper.tap("staff_give_stock"))

    shown = driver.bot.telegram.last_shown()
    assert shown.text == (
        "Hozir faqat bitta mashina bor. Tovarni boshqa haydovchiga berish uchun u mashinangizdagi reysga qo'shilsin."
    )
    assert shown.callback_data() == [VAN_SCREEN, CASH_HUB]
    assert _paths(driver) == [("GET", RECIPIENTS)]
    assert _calls(driver, RECIPIENTS)[0][2] is None
    assert driver.bot.conversation_state(CONVERSATION) is None
    assert not driver.errors, driver.errors


async def test_water_through_the_choice_runs_the_10_l_send_unchanged(monkeypatch):
    """F16: `test_trip_send_journey.test_the_picker_sends_one_transfer_with_lines`, through 💧 Suv. The hub publishes
    both halves (recorded `driver_hub_stock_give_incoming`), so 🔄 asks first; 💧 is then the water hand-over as it
    was: the same colleague list, send screen, picker, body and receipt."""
    harness, driver_updates = await _uz_sender(monkeypatch)
    harness.backend.route("GET", HUB, lambda _call: trip_fixture("driver_hub_stock_give_incoming")["response"])
    answer = trip_fixture("transfer_send_answer")
    harness.backend.route("POST", TRANSFERS, lambda _call: answer["response"])

    await harness.send(driver_updates.tap(HAND_OVER))
    assert harness.telegram.last_shown().button_labels() == CHOICE
    await harness.send(driver_updates.tap("staff_give_water"))
    assert harness.telegram.last_shown().callback_data()[0] == f"staff_transfer_driver_{AHMAD}"
    await harness.send(driver_updates.tap(f"staff_transfer_driver_{AHMAD}"))
    screen = harness.telegram.last_shown()
    await harness.send(driver_updates.tap("staff_transfer_choose"))
    message_id = _message_id(harness.telegram.last_shown())
    assert message_id == _message_id(screen)

    await type_line(harness, driver_updates, message_id, 0, "5")
    await type_line(harness, driver_updates, message_id, 1, "3")
    await type_line(harness, driver_updates, message_id, 2, "2")
    assert harness.telegram.last_shown().button_labels() == [
        "💧 19 litrlik suv (to'la): 5 / 40",
        "♻️ 19 litrlik suv (bo'sh idish): 3 / 6",
        "💧 10 Litr suv: 2 / 12",
        SEND,
        CANCEL,
    ]
    await harness.send(driver_updates.tap("staff_pick_send_ok", message_id=message_id))

    sent = [call.data for call in backend_calls(harness, "POST", TRANSFERS)]
    assert (
        sent
        == [answer["request"]["body"]]
        == [
            {
                "receiver_driver_id": AHMAD,
                "lines": [{"product_id": 2, "quantity": 5}, {"product_id": 3, "quantity": 2}],
                "empty_quantity": 3,
            }
        ]
    )
    receipt = harness.telegram.last_shown()
    assert receipt.text == (
        "✅ <b>O'tkazish boshlandi!</b>\n\n"
        "📦 <b>19 litrlik suv (to'la) 5 · 19 litrlik suv (bo'sh idish) 3 · 10 Litr suv 2</b>\n"
        "Qabul qiluvchi haydovchi tasdiqlash uchun bildirishnoma oladi.\nRaqam: <code>TRF-0001</code>"
    )
    # The trip buttons under it read both published halves: 🔄 and 📥 (one van-stock transfer waits).
    assert HAND_OVER in receipt.callback_data() and INBOX in receipt.callback_data()
    assert harness.conversation_state(CONVERSATION) is None
    for key in ("pending_transfer_flow", "pending_transfer_receiver_id", PICKER):
        assert key not in user_data(harness), f"{key} outlived the transfer it belonged to"
    assert not [call for call in harness.backend.calls if "/staff/stock/" in call.endpoint]


# --------------------------------------------------------------------------- #
# The Give (kind "stock_send"): one number per product, capped at `free`
# --------------------------------------------------------------------------- #


async def _to_aziz(w, monkeypatch):
    """My bot, at the `stock_send` picker for Aziz: 3 pumps on Damas, no trip open, Aziz on Labo."""
    _on_van(w, w.me, w.van, pumps=3)
    _on_van(w, w.aziz, w.labo)
    driver = await _driver_bot(w.app, monkeypatch)
    await driver.bot.send(driver.tapper.tap(HAND_OVER))
    await driver.bot.send(driver.tapper.tap(f"staff_give_stock_to_{w.aziz.id}"))
    return driver


async def test_send_moves_the_typed_units_into_transit_and_tells_the_receiver_names_only(monkeypatch, world):
    w = world
    driver = await _to_aziz(w, monkeypatch)
    prompt = driver.bot.telegram.last_shown()
    message_id = _message_id(prompt)
    # One accessory with units free: asked at once, capped at its `free`; nothing to return to but Cancel.
    assert prompt.text == "Qo'l nasosi: nechta berasiz? Son yozing (ko'pi bilan 3)."
    assert prompt.button_labels() == ["❌ Bekor qilish"]

    await driver.bot.send(driver.tapper.text("0"))
    assert driver.bot.telegram.last_shown().text == f"{SLIP}\n\n{prompt.text}"
    # Above the published `free`: the slip names the cap (fix round 1, Minor 6).
    await driver.bot.send(driver.tapper.text("4"))
    assert driver.bot.telegram.last_shown().text == f"Ko'pi bilan 3 ta berish mumkin.\n\n{prompt.text}"
    await driver.bot.send(driver.tapper.text("2"))
    picker = driver.bot.telegram.last_shown()
    assert picker.text == "🚚 Nimani berasiz? (Aziz)"
    assert picker.button_labels() == ["🧰 Qo'l nasosi: 2 / 3", "✅ Yuborish", "❌ Bekor qilish"]
    assert not _calls(driver, SEND_URL), "sent before ✅"

    await driver.bot.send(driver.tapper.tap("staff_pick_stock_send_ok", message_id=message_id))

    assert _calls(driver, SEND_URL) == [
        ("POST", SEND_URL, {"receiver_id": w.aziz.id, "lines": [{"product_id": w.pump.id, "quantity": 2}]}),
    ]
    transfer = StockTransfer.query.one()
    assert transfer.status == StockTransferStatus.PENDING.value
    receipt = driver.bot.telegram.last_shown()
    assert _message_id(receipt) == message_id
    assert receipt.text == "🚚 Aziz ga berildi:\n• Qo'l nasosi ×2\nAziz sanab javob berguncha tovar yo'lda turadi."
    assert receipt.button_labels() == ["↩️ Berishni bekor qilish", "🚚 Mashinadagi tovar", "⬅️ Orqaga"]
    assert receipt.callback_data() == [f"stock_transfer_cancel_{transfer.id}", VAN_SCREEN, CASH_HUB]
    assert driver.bot.conversation_state(CONVERSATION) is None
    for key in ("pending_stock_give_flow", "pending_stock_send_picker"):
        assert key not in user_data(driver.bot), f"{key} outlived the Give"
    # Aziz is told who gives which products, never how many (blind).
    incoming = pushed(w, "transfer_incoming", OTHER_TG)
    assert incoming == {
        "id": transfer.id,
        "sender_name": "Bobur",
        "products": [{"product_id": w.pump.id, "name": "Qo'l nasosi"}],
        "sent_at": incoming["sent_at"],
    }
    assert not driver.errors, driver.errors


async def test_the_send_picker_lists_each_accessory_with_units_free_and_sends_only_the_typed_ones(monkeypatch, world):
    w = world
    handle = make_accessory(w.db, name="Ko'tarish dastagi", price=40000)
    put_on_van(w.db, w.van, handle, 5)
    driver = await _to_aziz(w, monkeypatch)
    picker = driver.bot.telegram.last_shown()
    message_id = _message_id(picker)
    assert picker.text == "🚚 Nimani berasiz? (Aziz)"
    assert picker.button_labels() == ["🧰 Ko'tarish dastagi: — / 5", "🧰 Qo'l nasosi: — / 3", "❌ Bekor qilish"]

    await driver.bot.send(driver.tapper.tap("staff_pick_stock_send_0", message_id=message_id))
    assert driver.bot.telegram.last_shown().text == "Ko'tarish dastagi: nechta berasiz? Son yozing (ko'pi bilan 5)."
    await driver.bot.send(driver.tapper.text("4"))
    await driver.bot.send(driver.tapper.tap("staff_pick_stock_send_ok", message_id=message_id))

    assert _calls(driver, SEND_URL) == [
        ("POST", SEND_URL, {"receiver_id": w.aziz.id, "lines": [{"product_id": handle.id, "quantity": 4}]}),
    ]
    assert not driver.errors, driver.errors


async def test_the_sender_cancels_while_it_waits_and_a_second_cancel_is_stale(monkeypatch, world):
    w = world
    driver = await _to_aziz(w, monkeypatch)
    message_id = _message_id(driver.bot.telegram.last_shown())
    await driver.bot.send(driver.tapper.text("2"))
    await driver.bot.send(driver.tapper.tap("staff_pick_stock_send_ok", message_id=message_id))
    transfer = StockTransfer.query.one()
    cancel = f"stock_transfer_cancel_{transfer.id}"
    driver.bot.telegram.reset()

    await driver.bot.send(driver.tapper.tap(cancel, message_id=message_id))

    outcome = driver.bot.telegram.last_shown()
    assert outcome.text == (
        "↩️ Bobur Aziz ga 🚚 tovar berishni bekor qildi. Tovar Damas ga qaytdi:\n• Qo'l nasosi: berildi 2"
    )
    assert outcome.callback_data() == [VAN_SCREEN, CASH_HUB]
    w.db.session.refresh(transfer)
    assert transfer.status == StockTransferStatus.CANCELLED.value

    driver.bot.telegram.reset()
    await driver.bot.send(driver.tapper.tap(cancel, message_id=message_id))

    assert [call.text for call in driver.bot.telegram.of("sendMessage")] == [STALE[2:]]
    url = CANCEL_URL.format(transfer.id)
    assert _calls(driver, url) == [("POST", url, None)] * 2
    assert [step[2] for step in driver.backend.seen if step[1] == url] == [200, 409]
    assert not driver.errors, driver.errors


# --------------------------------------------------------------------------- #
# The receiver: a blind count (kind "stock_receive"), or ❌ Olmadim
# --------------------------------------------------------------------------- #


def _aziz_gives_me(w, *lines):
    """Aziz answers for Labo with what he gives on it; I answer for Damas. He gives me `lines` through the real Send;
    returns `(transfer id, the transfer_incoming payload pushed to me)`."""
    _on_van(w, w.me, w.van)
    _on_van(w, w.aziz, w.labo)
    for product, n in lines:
        put_on_van(w.db, w.labo, product, n + 1)
    transfer_id = _send_as(w, w.aziz, w.me, *lines)
    return transfer_id, pushed(w, "transfer_incoming", ME_TG)


@pytest.mark.parametrize(
    "typed, status, title",
    [
        ("2", "received", "✅ Bobur Aziz bergan 🚚 tovarni qabul qildi (Labo → Damas):"),
        (
            "1",
            "different",
            ("⚠️ Bobur Aziz bergan 🚚 tovarni boshqa son bilan qabul qildi (Labo → Damas). Farqni ofis tekshiradi:"),
        ),
    ],
)
async def test_the_receiver_counts_blind_and_both_drivers_get_the_outcome(monkeypatch, world, typed, status, title):
    w = world
    transfer_id, incoming = _aziz_gives_me(w, (w.pump, 2))
    driver = await _driver_bot(w.app, monkeypatch)
    message = await _push(monkeypatch, driver, "transfer_incoming", incoming)
    assert message.text == RECEIVE_ONE_PUMP
    assert message.button_labels() == ["🔢 Nechta olganimni yozaman", "❌ Olmadim"]
    assert message.callback_data() == [f"stock_receive_{transfer_id}", f"stock_receive_reject_{transfer_id}"]

    await driver.bot.send(driver.tapper.tap(f"stock_receive_{transfer_id}", message_id=PUSH_MESSAGE))

    question = driver.bot.telegram.last_shown()
    assert _message_id(question) == PUSH_MESSAGE
    assert question.text == f"{RECEIVE_ONE_PUMP}\n\nQo'l nasosi: nechta oldingiz? Son yozing (0 ham bo'ladi)."
    assert _no_digit(question.text.replace("(0 ham", "(ham")), "the receiver was shown a number"
    assert question.button_labels() == ["❌ Bekor qilish"]
    assert driver.bot.conversation_state(RECEIVE_CONVERSATION) is not None

    await driver.bot.send(driver.tapper.text(typed))
    assert driver.bot.telegram.last_shown().button_labels() == [
        f"🧰 Qo'l nasosi: {typed}",
        "✅ Tasdiqlash",
        "❌ Olmadim",
        "❌ Bekor qilish",
    ]
    await driver.bot.send(driver.tapper.tap("staff_pick_stock_receive_ok", message_id=PUSH_MESSAGE))

    url = ANSWER.format(transfer_id)
    assert _calls(driver, url) == [("POST", url, {"lines": [{"product_id": w.pump.id, "counted": int(typed)}]})]
    reply = driver.bot.telegram.last_shown()
    assert reply.text == f"{title}\n• Qo'l nasosi: berildi 2, sanaldi {typed}"
    assert reply.callback_data() == [VAN_SCREEN, CASH_HUB]
    assert w.db.session.get(StockTransfer, transfer_id).status == status
    assert "pending_stock_receive_picker" not in user_data(driver.bot)
    assert driver.bot.conversation_state(RECEIVE_CONVERSATION) is None
    # Both drivers are told, with both numbers: the backend's push to each is the reply's outcome.
    outcome = pushed(w, "transfer_outcome", OTHER_TG)
    assert pushed(w, "transfer_outcome", ME_TG) == outcome
    assert outcome["status"] == status
    async with stock_door(monkeypatch, driver.bot) as door:
        assert await post(door, body_for("transfer_outcome", outcome, telegram_id=OTHER_TG)) == 200
    told = driver.bot.telegram.last_shown()
    assert (told.params["chat_id"], told.text) == (OTHER_TG, reply.text)
    assert not driver.errors, driver.errors


async def test_every_box_is_asked_in_turn_and_answered_zero_included(monkeypatch, world):
    w = world
    handle = make_accessory(w.db, name="Ko'tarish dastagi", price=40000)
    transfer_id, incoming = _aziz_gives_me(w, (w.pump, 2), (handle, 1))
    driver = await _driver_bot(w.app, monkeypatch)
    message = await _push(monkeypatch, driver, "transfer_incoming", incoming)
    question = "Aziz sizga 🚚 tovar bermoqda: Ko'tarish dastagi, Qo'l nasosi. Nechta oldingiz?"
    assert message.text == question

    await driver.bot.send(driver.tapper.tap(f"stock_receive_{transfer_id}", message_id=PUSH_MESSAGE))
    assert driver.bot.telegram.last_shown().text == (
        f"{question}\n\nKo'tarish dastagi: nechta oldingiz? Son yozing (0 ham bo'ladi)."
    )
    await driver.bot.send(driver.tapper.text("0"))
    assert driver.bot.telegram.last_shown().text == (
        f"{question}\n\nQo'l nasosi: nechta oldingiz? Son yozing (0 ham bo'ladi)."
    )
    await driver.bot.send(driver.tapper.text("2"))
    picker = driver.bot.telegram.last_shown()
    assert picker.text == question
    assert picker.button_labels() == [
        "🧰 Ko'tarish dastagi: 0",
        "🧰 Qo'l nasosi: 2",
        "✅ Tasdiqlash",
        "❌ Olmadim",
        "❌ Bekor qilish",
    ]
    await driver.bot.send(driver.tapper.tap("staff_pick_stock_receive_ok", message_id=PUSH_MESSAGE))

    url = ANSWER.format(transfer_id)
    assert _calls(driver, url) == [
        (
            "POST",
            url,
            {
                "lines": [
                    {"product_id": handle.id, "counted": 0},
                    {"product_id": w.pump.id, "counted": 2},
                ]
            },
        )
    ]
    assert w.db.session.get(StockTransfer, transfer_id).status == StockTransferStatus.DIFFERENT.value
    assert not driver.errors, driver.errors


async def test_olmadim_is_asked_once_then_returns_the_units_to_the_sender_and_alerts_the_office(monkeypatch, world):
    w = world
    transfer_id, incoming = _aziz_gives_me(w, (w.pump, 2))
    driver = await _driver_bot(w.app, monkeypatch)
    await _push(monkeypatch, driver, "transfer_incoming", incoming)

    await driver.bot.send(driver.tapper.tap(f"stock_receive_reject_{transfer_id}", message_id=PUSH_MESSAGE))

    ask = driver.bot.telegram.last_shown()
    assert ask.text == "Olmadingizmi? Tovar Aziz mashinasiga qaytadi va ofisga xabar beriladi."
    assert ask.button_labels() == ["Ha, olmadim", "⬅️ Orqaga"]
    assert ask.callback_data() == [f"stock_receive_reject_yes_{transfer_id}", INBOX]
    url = ANSWER.format(transfer_id)
    assert not _calls(driver, url), "rejected before he said yes"

    await driver.bot.send(driver.tapper.tap(f"stock_receive_reject_yes_{transfer_id}", message_id=PUSH_MESSAGE))

    assert _calls(driver, url) == [("POST", url, {"reject": True})]
    outcome = driver.bot.telegram.last_shown()
    assert outcome.text == "❌ Bobur Aziz bergan 🚚 tovarni olmadi. Tovar Labo ga qaytdi:\n• Qo'l nasosi: berildi 2"
    assert outcome.callback_data() == [VAN_SCREEN, CASH_HUB]
    assert w.db.session.get(StockTransfer, transfer_id).status == StockTransferStatus.REJECTED.value
    # The office is alerted at once (spec §6.17): the backend's Slack task, published after the commit.
    assert [args for name, args, _kw in w.enqueued if name == "van_stock.alert_transfer_rejected"] == [(transfer_id,)]
    assert not driver.errors, driver.errors


async def test_an_answer_after_the_sender_cancelled_shows_the_stale_copy(monkeypatch, world):
    w = world
    transfer_id, incoming = _aziz_gives_me(w, (w.pump, 2))
    driver = await _driver_bot(w.app, monkeypatch)
    await _push(monkeypatch, driver, "transfer_incoming", incoming)
    await driver.bot.send(driver.tapper.tap(f"stock_receive_{transfer_id}", message_id=PUSH_MESSAGE))
    await driver.bot.send(driver.tapper.text("2"))
    r = w.client.post(CANCEL_URL.format(transfer_id), headers=driver_headers(w.app, w.aziz))
    assert r.status_code == 200, r.get_json()

    await driver.bot.send(driver.tapper.tap("staff_pick_stock_receive_ok", message_id=PUSH_MESSAGE))

    url = ANSWER.format(transfer_id)
    assert [step[2] for step in driver.backend.seen if step[1] == url] == [409]
    refusal = driver.bot.telegram.last_shown()
    assert (refusal.text, refusal.callback_data()) == (STALE, [VAN_SCREEN, CASH_HUB])
    assert "pending_stock_receive_picker" not in user_data(driver.bot)
    assert not driver.errors, driver.errors


async def test_the_reminder_asks_the_receiver_again_and_offers_the_sender_his_cancel(monkeypatch, world):
    w = world
    transfer_id, _incoming = _aziz_gives_me(w, (w.pump, 2))
    w.clock.advance(hours=4, minutes=1)
    assert StockTransfers.send_due_alerts() == 1
    driver = await _driver_bot(w.app, monkeypatch)

    to_me = await _push(monkeypatch, driver, "transfer_reminder", pushed(w, "transfer_reminder", ME_TG))
    to_sender = await _push(monkeypatch, driver, "transfer_reminder", pushed(w, "transfer_reminder", OTHER_TG))

    assert to_me.callback_data() == [f"stock_receive_{transfer_id}", f"stock_receive_reject_{transfer_id}"]
    assert to_me.button_labels() == ["🔢 Nechta olganimni yozaman", "❌ Olmadim"]
    assert "2" not in to_me.text.split(":")[-1], "the reminder names a number sent"
    assert (to_sender.button_labels(), to_sender.callback_data()) == (
        ["↩️ Berishni bekor qilish"],
        [f"stock_transfer_cancel_{transfer_id}"],
    )
    assert not driver.errors, driver.errors


# --------------------------------------------------------------------------- #
# The inbox: one list for both kinds, van-stock rows without numbers
# --------------------------------------------------------------------------- #


async def test_the_inbox_lists_van_stock_rows_blind_five_with_buttons_then_more(monkeypatch, world):
    w = world
    _on_van(w, w.me, w.van)
    _on_van(w, w.aziz, w.labo, pumps=6)
    ids = [_send_as(w, w.aziz, w.me, (w.pump, 1)) for _ in range(6)]
    driver = await _driver_bot(w.app, monkeypatch)

    trip_menu = await _my_trip(driver)
    # 📥 is drawn from the van-stock count alone (no water waits): `stock.incoming_pending`.
    assert dict(zip(trip_menu.callback_data(), trip_menu.button_labels()))[INBOX] == "📥 Kiruvchi o'tkazmalar (6)"
    driver.backend.sent.clear()

    await driver.bot.send(driver.tapper.tap(INBOX))

    inbox = driver.bot.telegram.last_shown()
    title, *rows = inbox.text.split("\n")
    assert [row for row in rows if row] == ["📥 Aziz sizga 🚚 tovar bermoqda: Qo'l nasosi"] * 6
    assert all(_no_digit(row) for row in rows), "an inbox row names a number"
    expected = []
    for transfer_id in ids[:5]:
        expected += [f"stock_receive_{transfer_id}", f"stock_receive_reject_{transfer_id}"]
    assert inbox.callback_data() == [*expected, "noop", CASH_HUB]
    assert inbox.button_labels()[:2] == ["🔢 Aziz: nechta olganimni yozaman", "❌ Aziz: olmadim"]
    assert inbox.button_labels()[-2:] == ["+1", "⬅️ Orqaga"]
    assert ("GET", PENDING) in _paths(driver)
    assert not driver.errors, driver.errors


async def test_the_inbox_puts_water_and_van_stock_in_one_list(monkeypatch, world):
    """The water rows (recorded `transfers_pending_mixed`) and a van-stock row read from the real pending route: one
    list, the van-stock row with its two buttons and no number."""
    w = world
    transfer_id, _incoming = _aziz_gives_me(w, (w.pump, 3))
    r = w.client.get(PENDING, headers=driver_headers(w.app, w.me))
    assert r.status_code == 200, r.get_json()
    stock_pending = r.get_json()["data"]
    harness, driver_updates = await _uz_sender(monkeypatch)
    water = trip_fixture("transfers_pending_mixed")["response"]
    harness.backend.route("GET", "/api/v1/staff/bottles/transfers/pending", lambda _call: water)
    harness.backend.route("GET", PENDING, lambda _call: stock_pending)

    await harness.send(driver_updates.tap(INBOX))

    inbox = harness.telegram.last_shown()
    assert inbox.text.split("\n")[-1] == "📥 Aziz sizga 🚚 tovar bermoqda: Qo'l nasosi"
    assert "3" not in inbox.text.split("\n")[-1]
    water_buttons = 3 * len(water)
    assert inbox.callback_data()[water_buttons:] == [
        f"stock_receive_{transfer_id}",
        f"stock_receive_reject_{transfer_id}",
        CASH_HUB,
    ]


# --------------------------------------------------------------------------- #
# Fix round 1: each refusal says what to do; an unreadable hub asks; one half of the inbox failing
# --------------------------------------------------------------------------- #


async def test_with_the_hub_unreadable_hand_over_asks_and_van_stock_still_reaches_the_drivers(monkeypatch, world):
    """Minor 2: the hub read fails (503), so 🔄 offers both, as `trip_menu` draws every row then. A driver with only
    van stock picks 🚚 and gets his drivers, never "you have no trip"."""
    w = world
    _on_van(w, w.me, w.van, pumps=3)
    _on_van(w, w.aziz, w.labo)
    driver = await _driver_bot(w.app, monkeypatch)
    driver.backend.unavailable_once.add(DRIVER_HUB)

    await driver.bot.send(driver.tapper.tap(HAND_OVER))

    choice = driver.bot.telegram.last_shown()
    assert (choice.text, choice.button_labels()) == ("🔄 Nimani berasiz?", CHOICE)
    assert [step[2] for step in driver.backend.seen if step[1] == DRIVER_HUB] == [503]

    await driver.bot.send(driver.tapper.tap("staff_give_stock"))

    assert driver.bot.telegram.last_shown().callback_data() == [f"staff_give_stock_to_{w.aziz.id}", CASH_HUB]
    assert ("GET", SESSION_CURRENT) not in _paths(driver)
    assert not driver.errors, driver.errors


async def test_a_send_refused_for_an_open_case_says_to_write_the_explanation(monkeypatch, world):
    """Important 1, the sender's side: an open case on my van refuses the Send (`open_case`); the refusal says what
    to do, with the 🚚 screen under it."""
    w = world
    driver = await _to_aziz(w, monkeypatch)
    message_id = _message_id(driver.bot.telegram.last_shown())
    await driver.bot.send(driver.tapper.text("2"))
    open_case(w.db, w.van, w.pump)

    await driver.bot.send(driver.tapper.tap("staff_pick_stock_send_ok", message_id=message_id))

    assert [step[2] for step in driver.backend.seen if step[1] == SEND_URL] == [409]
    refusal = driver.bot.telegram.last_shown()
    assert refusal.text == (
        "❌ Mashinada ochiq holat bor. 🚚 oynasida izohingizni yozing; ofis qaror qilgunicha o'tkazmalar kutadi."
    )
    assert refusal.callback_data() == [VAN_SCREEN, CASH_HUB]
    assert StockTransfer.query.count() == 0
    assert "pending_stock_send_picker" not in user_data(driver.bot)
    assert not driver.errors, driver.errors


async def test_a_count_refused_on_no_van_says_why_and_olmadim_still_works(monkeypatch, world):
    """Important 1 and Minor 4, the receiver's side: my van went inactive while the transfer waited, so my count has
    nowhere to land (`receiver_no_vehicle`). The refusal says so and keeps ❌ Olmadim (the backend refuses the count,
    never the reject), and the reject goes through."""
    w = world
    transfer_id, incoming = _aziz_gives_me(w, (w.pump, 2))
    driver = await _driver_bot(w.app, monkeypatch)
    await _push(monkeypatch, driver, "transfer_incoming", incoming)
    await driver.bot.send(driver.tapper.tap(f"stock_receive_{transfer_id}", message_id=PUSH_MESSAGE))
    await driver.bot.send(driver.tapper.text("2"))
    w.van.is_active = False
    w.db.session.commit()

    await driver.bot.send(driver.tapper.tap("staff_pick_stock_receive_ok", message_id=PUSH_MESSAGE))

    url = ANSWER.format(transfer_id)
    assert [step[2] for step in driver.backend.seen if step[1] == url] == [409]
    refusal = driver.bot.telegram.last_shown()
    assert refusal.text == (
        "❌ Qabul qiluvchi haydovchi hozir mashinada emas, tovar tushadigan joy yo'q. U avval mashinasida reys ochsin "
        'yoki "Olmadim" deb javob bersin.'
    )
    assert refusal.callback_data() == [f"stock_receive_reject_{transfer_id}", VAN_SCREEN, CASH_HUB]
    assert refusal.button_labels()[0] == "❌ Olmadim"

    await driver.bot.send(driver.tapper.tap(f"stock_receive_reject_{transfer_id}", message_id=PUSH_MESSAGE))
    await driver.bot.send(driver.tapper.tap(f"stock_receive_reject_yes_{transfer_id}", message_id=PUSH_MESSAGE))

    assert _calls(driver, url) == [
        ("POST", url, {"lines": [{"product_id": w.pump.id, "counted": 2}]}),
        ("POST", url, {"reject": True}),
    ]
    assert w.db.session.get(StockTransfer, transfer_id).status == StockTransferStatus.REJECTED.value
    assert not driver.errors, driver.errors


async def test_a_failed_van_stock_read_keeps_the_water_rows_and_says_why_for_its_half(monkeypatch):
    """Minor 3: the water inbox (recorded `transfers_pending_mixed`) still lists and answers its rows when the van-stock
    pending read fails; the failed half adds the resolver's line, once."""
    harness, driver_updates = await _uz_sender(monkeypatch)
    water = trip_fixture("transfers_pending_mixed")["response"]
    harness.backend.route("GET", "/api/v1/staff/bottles/transfers/pending", lambda _call: water)
    harness.backend.route("GET", PENDING, lambda _call: staff_backend_failure("Service unavailable", status_code=503))

    await harness.send(driver_updates.tap(INBOX))

    inbox = harness.telegram.last_shown()
    lines = inbox.text.split("\n")
    assert lines[-2:] == ["", "⚠️ Xizmat vaqtincha mavjud emas. Keyinroq urinib koring."]
    assert sum(line.startswith("📥 ") for line in lines[1:]) == len(water)
    assert len(inbox.callback_data()) == 3 * len(water) + 1
    assert not any(data.startswith("stock_receive") for data in inbox.callback_data())


# --------------------------------------------------------------------------- #
# B13: the sender's own pending transfers in the inbox, each with ↩️ Cancel
# --------------------------------------------------------------------------- #

WATER_PENDING = "/api/v1/staff/bottles/transfers/pending"
INCOMING_TITLE = "📥 <b>Kutilayotgan kiruvchi o'tkazmalar:</b>"
OUTGOING_TITLE = "📤 Siz yuborgan, sanoq kutilmoqda:"
NOTHING_WAITING = "Tasdiqlashingizni kutayotgan o'tkazmalar yo'q."


async def _sent_two_pumps_to_aziz(w, monkeypatch):
    """My bot after I gave Aziz 2 of my 3 pumps through the real Give (Damas → Labo): returns `(driver, transfer)`."""
    driver = await _to_aziz(w, monkeypatch)
    message_id = _message_id(driver.bot.telegram.last_shown())
    await driver.bot.send(driver.tapper.text("2"))
    await driver.bot.send(driver.tapper.tap("staff_pick_stock_send_ok", message_id=message_id))
    transfer = StockTransfer.query.one()
    assert transfer.status == StockTransferStatus.PENDING.value
    return driver, transfer


def _on_board(w, driver_user, product) -> int:
    """What the driver's 🚚 screen says is on his van for `product` (`GET /staff/stock/mine`, his own token)."""
    r = w.client.get(MINE, headers=driver_headers(w.app, driver_user))
    assert r.status_code == 200, r.get_json()
    return {line["product_id"]: line["on_board"] for line in r.get_json()["data"]["lines"]}.get(product.id, 0)


async def test_a_sender_with_only_a_sent_transfer_reaches_it_from_my_trip_and_cancels_it_from_the_inbox(
    monkeypatch, world
):
    w = world
    driver, transfer = await _sent_two_pumps_to_aziz(w, monkeypatch)
    assert _on_board(w, w.me, w.pump) == 1

    trip_menu = await _my_trip(driver)
    # Nothing waits for my count: the way in is the 📤 row alone, drawn from the hub's `stock.outgoing_pending`.
    assert trip_menu.callback_data() == ["staff_bottle_session_load", HAND_OVER, INBOX, CASH_HUB]
    assert dict(zip(trip_menu.callback_data(), trip_menu.button_labels()))[INBOX] == "📤 Yuborilgan, kutilmoqda (1)"
    driver.backend.sent.clear()

    await driver.bot.send(driver.tapper.tap(INBOX))

    inbox = driver.bot.telegram.last_shown()
    assert inbox.text == f"{OUTGOING_TITLE}\n📤 Qabul qiluvchi: Aziz — • Qo'l nasosi ×2"
    assert inbox.button_labels() == ["↩️ Aziz: qaytarib olaman", "⬅️ Orqaga"]
    assert inbox.callback_data() == [f"stock_transfer_cancel_{transfer.id}", CASH_HUB]
    assert _paths(driver) == [("GET", WATER_PENDING), ("GET", PENDING)]
    inbox_message = _message_id(inbox)
    driver.backend.sent.clear()
    w.enqueued.clear()

    await driver.bot.send(driver.tapper.tap(f"stock_transfer_cancel_{transfer.id}", message_id=inbox_message))

    url = CANCEL_URL.format(transfer.id)
    assert driver.backend.sent == [("POST", url, None)]
    outcome = driver.bot.telegram.last_shown()
    assert _message_id(outcome) == inbox_message
    assert outcome.text == (
        "↩️ Bobur Aziz ga 🚚 tovar berishni bekor qildi. Tovar Damas ga qaytdi:\n• Qo'l nasosi: berildi 2"
    )
    assert outcome.callback_data() == [VAN_SCREEN, CASH_HUB]
    w.db.session.refresh(transfer)
    assert transfer.status == StockTransferStatus.CANCELLED.value
    assert (_on_board(w, w.me, w.pump), _on_board(w, w.aziz, w.pump)) == (3, 0)
    # Aziz is told it was taken back, with the number sent: the backend's own push.
    assert pushed(w, "transfer_outcome", OTHER_TG) == {
        "transfer_id": transfer.id,
        "status": "cancelled",
        "cancelled_by_office": False,
        "sender_name": "Bobur",
        "receiver_name": "Aziz",
        "from_vehicle_name": "Damas",
        "to_vehicle_name": None,
        "lines": [{"product_id": w.pump.id, "name": "Qo'l nasosi", "sent": 2, "counted": None}],
    }

    driver.bot.telegram.reset()
    await driver.bot.send(driver.tapper.tap(f"stock_transfer_cancel_{transfer.id}", message_id=inbox_message))

    assert [call.text for call in driver.bot.telegram.of("sendMessage")] == [STALE[2:]]
    assert [step[2] for step in driver.backend.seen if step[1] == url] == [200, 409]
    assert not driver.errors, driver.errors


async def test_the_inbox_lists_incoming_then_outgoing_five_buttons_then_more(monkeypatch, world):
    """3 transfers wait for my count and 4 of mine wait for Aziz's: every row is listed, incoming first; the five
    buttons go to the incoming three (they need my answer) and then two of mine; "+2" counts the rest."""
    w = world
    _on_van(w, w.me, w.van, pumps=4)
    _on_van(w, w.aziz, w.labo, pumps=3)
    incoming = [_send_as(w, w.aziz, w.me, (w.pump, 1)) for _ in range(3)]
    outgoing = [_send_as(w, w.me, w.aziz, (w.pump, 1)) for _ in range(4)]
    driver = await _driver_bot(w.app, monkeypatch)

    trip_menu = await _my_trip(driver)
    labels = dict(zip(trip_menu.callback_data(), trip_menu.button_labels()))
    assert trip_menu.callback_data()[-3:] == [INBOX, INBOX, CASH_HUB]
    assert [label for data, label in zip(trip_menu.callback_data(), trip_menu.button_labels()) if data == INBOX] == [
        "📥 Kiruvchi o'tkazmalar (3)",
        "📤 Yuborilgan, kutilmoqda (4)",
    ]
    assert labels[CASH_HUB] == "⬅️ Orqaga"

    await driver.bot.send(driver.tapper.tap(INBOX))

    inbox = driver.bot.telegram.last_shown()
    assert inbox.text.split("\n") == [
        INCOMING_TITLE,
        "",
        *["📥 Aziz sizga 🚚 tovar bermoqda: Qo'l nasosi"] * 3,
        "",
        OUTGOING_TITLE,
        *["📤 Qabul qiluvchi: Aziz — • Qo'l nasosi ×1"] * 4,
    ]
    expected = []
    for transfer_id in incoming:
        expected += [f"stock_receive_{transfer_id}", f"stock_receive_reject_{transfer_id}"]
    expected += [f"stock_transfer_cancel_{transfer_id}" for transfer_id in outgoing[:2]]
    assert inbox.callback_data() == [*expected, "noop", CASH_HUB]
    assert inbox.button_labels()[-4:] == ["↩️ Aziz: qaytarib olaman", "↩️ Aziz: qaytarib olaman", "+2", "⬅️ Orqaga"]
    assert not driver.errors, driver.errors


async def test_another_drivers_pending_transfer_is_not_in_my_inbox(monkeypatch, world):
    """Aziz gives Kamol: neither its sender nor its receiver, I see no way in and an empty inbox."""
    w = world
    kamol = trip_driver(w.db, "Kamol", telegram_id="910000003")
    isuzu = make_van(w.db, name="Isuzu", plate="01C789EF")
    _on_van(w, w.me, w.van)
    _on_van(w, w.aziz, w.labo, pumps=2)
    _on_van(w, kamol, isuzu)
    _send_as(w, w.aziz, kamol, (w.pump, 1))
    driver = await _driver_bot(w.app, monkeypatch)

    trip_menu = await _my_trip(driver)
    assert INBOX not in trip_menu.callback_data()
    await driver.bot.send(driver.tapper.tap(VAN_SCREEN))
    assert INBOX not in driver.bot.telegram.last_shown().callback_data()

    await driver.bot.send(driver.tapper.tap(INBOX))

    inbox = driver.bot.telegram.last_shown()
    assert (inbox.text, inbox.callback_data()) == (NOTHING_WAITING, [CASH_HUB])
    assert not driver.errors, driver.errors


async def test_a_cancel_after_the_receiver_answered_shows_the_stale_copy(monkeypatch, world):
    """The inbox was drawn while my transfer waited; Aziz counted it before my ↩️: the backend's 409 stale copy,
    the buttons gone, his count kept."""
    w = world
    driver, transfer = await _sent_two_pumps_to_aziz(w, monkeypatch)
    await driver.bot.send(driver.tapper.tap(INBOX))
    inbox = driver.bot.telegram.last_shown()
    assert inbox.callback_data() == [f"stock_transfer_cancel_{transfer.id}", CASH_HUB]
    r = w.client.post(
        ANSWER.format(transfer.id),
        json={"lines": [{"product_id": w.pump.id, "counted": 2}]},
        headers=driver_headers(w.app, w.aziz),
    )
    assert r.status_code == 200, r.get_json()
    driver.bot.telegram.reset()

    await driver.bot.send(driver.tapper.tap(f"stock_transfer_cancel_{transfer.id}", message_id=_message_id(inbox)))

    url = CANCEL_URL.format(transfer.id)
    assert [step[2] for step in driver.backend.seen if step[1] == url] == [409]
    assert [call.text for call in driver.bot.telegram.of("sendMessage")] == [STALE[2:]]
    assert [call.callback_data() for call in driver.bot.telegram.of("editMessageReplyMarkup")] == [[]]
    w.db.session.refresh(transfer)
    assert transfer.status == StockTransferStatus.RECEIVED.value
    assert (_on_board(w, w.me, w.pump), _on_board(w, w.aziz, w.pump)) == (1, 2)
    assert not driver.errors, driver.errors


async def test_the_van_screen_draws_sent_while_a_transfer_of_mine_waits(monkeypatch, world):
    """🚚: `pending_transfers_out` draws 📤 Yuborilgan (n), to the same inbox."""
    w = world
    driver, _transfer = await _sent_two_pumps_to_aziz(w, monkeypatch)

    await driver.bot.send(driver.tapper.tap(VAN_SCREEN))

    screen = driver.bot.telegram.last_shown()
    assert screen.button_labels()[-3:] == ["🔄 Boshqa haydovchiga berish", "📤 Yuborilgan (1)", "⬅️ Orqaga"]
    assert screen.callback_data()[-3:] == [HAND_OVER, INBOX, CASH_HUB]
    assert not driver.errors, driver.errors
