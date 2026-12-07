"""The driver's 🚚 "Mashinadagi tovar" screen, its ✍️ explanations, the Delivered refusal `STOCK_NOT_ON_BOARD` with its
🚚 remedy, and 🏢 Return refused while a co-driver's accessory stop is under way (spec 2026-11-18 §6.14, §6.18,
§6.24; pre-flight F5, F11, F12, F24).

The staff bot's real PTB `Application` (`build_staff_harness`) is driven by taps and typed text. Wherever the screen
reads the van, its own HTTP funnel (signing included) is answered by the REAL Flask app, so the hub's `stock` block,
`GET /staff/stock/mine`, the active stop's `progress_block_code` / `progress_block_details` and the 409 of a refused
Delivered are the backend's own; every request the bot sent is recorded and asserted exactly. The Return block reads
the recorded hub fixtures (`tests/fixtures/trip_lines/driver_hub_*`). Only Telegram, the bot's own SQL, its token
Redis and Celery are faked. The copy is the seed's uz table; the texts the spec gives are asserted word for word.
"""

from types import SimpleNamespace

import pytest
from telegram import Update

from business_app.models.van_stock import StockCase
from business_app.utils import timezone_utils
from shared.enums import DeliveryStatus, OrderStatus, StockCaseKind
from staff_bot import api_client as staff_api_module
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `pump`, `van`, `slack`, ...)
    answer_load,
    load,
    make_accessory,
    make_van,
    office_count,
    open_case,
    pending_transfer,
    pump,
    put_on_van,
    receipt,
    ride_along,
    slack,
    trip_on_van,
    van,
    van_stock_clock,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import delivery_for, order_with_lines, trip, trip_customer, trip_driver
from tests.staff_bot.conftest import trip_fixture
from tests.staff_bot.ptb_harness import DEFAULT_DRIVER_TELEGRAM_ID, staff_backend_failure
from tests.staff_bot.staff_copy import LANGUAGES, SEED
from tests.staff_bot.test_staff_bot_signs_in_again_after_revocation import _token_manager
from tests.staff_bot.test_staff_bottle_flows_dispatcher import (
    HUB,
    SESSION_CLOSE,
    SESSION_CURRENT,
    backend_calls,
    build_driver as build_bottle_driver,
    sign_in as bottle_sign_in,
    user_data,
)
from tests.staff_bot.test_staff_delivery_journey_dispatcher import (  # noqa: F401  (autouse fixture + attached desk)
    FakeDeliveryDesk,  # noqa: F401  (build_driver attaches it)
    _isolated_route_card_state,  # noqa: F401  (autouse fixture: fresh route-card locks per test)
    build_driver,
    capture_errors,
    sign_in,
)
from tests.staff_bot.test_stock_push_answers_journey import RecordingBackend
from tests.staff_bot.test_webhook_stock_event import SECRET, _webhook_secret  # noqa: F401  (autouse fixture)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ME_TG = DEFAULT_DRIVER_TELEGRAM_ID
OTHER_TG = 910000002
MINE = "/api/v1/staff/stock/mine"
EXPLANATION = "/api/v1/staff/stock/cases/{}/explanation"
STAFF_STATUS = "/api/v1/staff/delivery/{}/status"

SCREEN = "staff_van_stock"
CASH_HUB = "staff_cash_hub"
GIVE = "staff_bottle_transfer_start"
INCOMING = "staff_bottle_transfers_pending"
VAN_BUTTON = "🚚 Mashinadagi tovar"

# The spec's texts (§6.14, §6.24), word for word.
NO_VAN_TEXTS = {
    "no_trip": "Siz ochiq reysda emassiz. Reysni mashinada oching yoki undagi reysga qo'shiling.",
    "trip_no_vehicle": "Bu reys mashinasiz ochilgan, undan tovar yetkazilmaydi.",
    "trip_reopened": "Siz qayta ochilgan eski reysdasiz. Uni yoping, keyin reysni mashinada oching.",
}
SHORT_ONE_PUMP = (
    "Bu buyurtmaga 1 ta Qo'l nasosi kerak, mashinada qayd qilingani 0 ta. Ofisdan yuklamani qayd qilishni so'rang."
)


def copy_table() -> dict:
    """Every staff string the seed curates, in every language: what the dev DB holds after the seed runs."""
    return {
        (language, key): value
        for key in SEED.STAFF_TRANSLATIONS
        for language in LANGUAGES
        if (value := SEED._curated_value(key, language))
    }


def uz(key: str, **values) -> str:
    return SEED._curated_value(key, "uz").format(**values)


# --------------------------------------------------------------------------- #
# The real backend behind the bot
# --------------------------------------------------------------------------- #


@pytest.fixture
def me(db):
    """The driver the bot is signed in as (Bobur): his Telegram id is the harness's, his language uz."""
    driver = trip_driver(db, "Bobur", telegram_id=str(ME_TG))
    driver.preferred_language = "uz"
    db.session.commit()
    return driver


@pytest.fixture
def aziz(db):
    """Another driver: the trip owner a co-driver rides with, or the colleague a Give goes to."""
    return trip_driver(db, "Aziz", telegram_id=str(OTHER_TG))


@pytest.fixture
def world(client, app, db, van_stock_clock, enqueued, slack, me, aziz, pump, van, manager_claim_headers):
    return SimpleNamespace(
        client=client,
        app=app,
        db=db,
        clock=van_stock_clock,
        me=me,
        aziz=aziz,
        pump=pump,
        van=van,
        manager=manager_claim_headers,
    )


async def _driver_bot(app, monkeypatch):
    """My staff bot in uz, its own request funnel answered by the real Flask app, signed in through the real login."""
    monkeypatch.setitem(app.config, "WEBHOOK_SECRET", SECRET)
    bot = await build_driver(monkeypatch, language="uz", translations=copy_table())
    tokens = _token_manager()
    bot.application.bot_data["token_manager"] = tokens
    client = staff_api_module.api_client
    monkeypatch.setattr(client, "token_manager", tokens)
    monkeypatch.delattr(client, "_make_request")  # the bot's own funnel, not the harness double
    backend = RecordingBackend(app)
    monkeypatch.setattr(client, "_client", backend)
    errors = capture_errors(bot)
    tapper, _labels = await sign_in(bot)
    return SimpleNamespace(bot=bot, backend=backend, errors=errors, tapper=tapper)


async def _open_screen(driver):
    """💰 Cash, then the hub's 🚚 row: the screen as the driver reaches it."""
    await driver.bot.send(driver.tapper.tap(CASH_HUB))
    hub = driver.bot.telegram.last_shown()
    assert dict(zip(hub.callback_data(), hub.button_labels()))[SCREEN] == VAN_BUTTON
    await driver.bot.send(driver.tapper.tap(SCREEN))
    return driver.bot.telegram.last_shown()


def _calls(driver, path):
    return [call for call in driver.backend.sent if call[1] == path]


def _short_count(w, *, on_record, counted, extra=()):
    """An office count of my van: `on_record` pumps before it, `counted` found. A short one opens a van_short case."""
    put_on_van(w.db, w.van, w.pump, on_record)
    r = office_count(w.client, w.manager, w.van, [(w.pump, counted), *extra])
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]["id"]


# --------------------------------------------------------------------------- #
# The Cash hub's 🚚 row is the hub's `stock.screen`
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "fixture, expected",
    [
        (
            "driver_hub_stock_give_incoming",
            [
                "staff_reconcile_session",
                "staff_cod_collect_menu",
                "staff_bottle_collect_menu",
                "staff_bottle_return_warehouse",
                "staff_bottle_my_accountability",
                SCREEN,
                "staff_expense_list",
                "staff_back_to_main",
            ],
        ),
        (
            "driver_hub_owner",
            [
                "staff_reconcile_session",
                "staff_cod_collect_menu",
                "staff_bottle_collect_menu",
                "staff_bottle_return_warehouse",
                "staff_bottle_my_accountability",
                "staff_expense_list",
                "staff_back_to_main",
            ],
        ),
    ],
    ids=["screen-published", "screen-not-published"],
)
async def test_the_cash_hub_draws_the_van_row_only_when_the_hub_publishes_it(monkeypatch, fixture, expected):
    harness = await build_bottle_driver(monkeypatch, language="uz", translations=copy_table())
    harness.backend.route("GET", HUB, lambda _call: trip_fixture(fixture)["response"])
    updates, _labels = await bottle_sign_in(harness)

    await harness.send(updates.tap(CASH_HUB))

    hub = harness.telegram.last_shown()
    assert hub.callback_data() == expected
    assert (VAN_BUTTON in hub.button_labels()) is (SCREEN in expected)


# --------------------------------------------------------------------------- #
# The screen
# --------------------------------------------------------------------------- #


async def test_the_accountable_driver_sees_his_van_its_last_count_and_the_case_to_explain(monkeypatch, world):
    w = world
    handle = make_accessory(w.db, name="Ko'tarish dastagi", price=40000)
    trip_on_van(w.db, w.me, w.van)
    put_on_van(w.db, w.van, handle, 5)
    # 16.11: 4 pumps on record, 3 found: a van_short case of 1 that names me. 17.11: the office counts 3 again.
    w.clock.set_local(2026, 11, 16, 18, 0)
    _short_count(w, on_record=4, counted=3, extra=[(handle, 5)])
    case = StockCase.query.one()
    w.clock.set_local(2026, 11, 17, 18, 40)
    r = office_count(w.client, w.manager, w.van, [(w.pump, 3), (handle, 5)])
    assert r.status_code == 201, r.get_json()
    # One pump is on my stop under way; Aziz is on another van (someone to give to) and gave me something to count.
    order = order_with_lines(w.db, trip_customer(w.db), [(w.pump, 1)], status=OrderStatus.OUT_FOR_DELIVERY)
    delivery_for(w.db, order, w.me, DeliveryStatus.IN_TRANSIT)
    labo = make_van(w.db, name="Labo", plate="01B456CD")
    trip_on_van(w.db, w.aziz, labo)
    pending_transfer(w.db, labo, w.aziz, w.me)
    driver = await _driver_bot(w.app, monkeypatch)

    screen = await _open_screen(driver)

    assert screen.text == "\n".join(
        [
            "🚚 Damas 01A123BC — javobgar: siz",
            "Ko'tarish dastagi: 5 · bo'sh 5",
            "Qo'l nasosi: 3 · buyurtmalarga 1 · bo'sh 2",
            "Oxirgi sanash: 17.11 18:40 ✅",
            "⚠️ 16.11 sanash: Qo'l nasosi −1 — izoh kerak",
        ]
    )
    assert screen.button_labels() == [
        "✍️ Izoh yozish",
        "🔄 Boshqa haydovchiga berish",
        "📥 Kutilayotganlar (1)",
        "⬅️ Orqaga",
    ]
    assert screen.callback_data() == [f"stock_case_explain_{case.id}", GIVE, INCOMING, CASH_HUB]
    assert _calls(driver, MINE) == [("GET", MINE, None)]
    assert not driver.errors, driver.errors


async def test_a_co_driver_sees_who_answers_for_the_van_and_no_give(monkeypatch, world):
    w = world
    session = trip_on_van(w.db, w.aziz, w.van)
    ride_along(w.db, session, w.me)
    put_on_van(w.db, w.van, w.pump, 2)
    driver = await _driver_bot(w.app, monkeypatch)

    screen = await _open_screen(driver)

    assert screen.text == "🚚 Damas 01A123BC — Aziz javobgar\nQo'l nasosi: 2 · bo'sh 2"
    assert screen.callback_data() == [CASH_HUB]
    assert not driver.errors, driver.errors


def _no_trip(w):
    return None


def _trip_without_van(w):
    trip(w.db, w.me)


def _reopened_trip_on_van(w):
    session = trip_on_van(w.db, w.me, w.van)
    session.reopened_at = timezone_utils.get_utc_now()
    w.db.session.commit()


@pytest.mark.parametrize(
    "reason, setup",
    [("no_trip", _no_trip), ("trip_no_vehicle", _trip_without_van), ("trip_reopened", _reopened_trip_on_van)],
)
async def test_a_driver_on_no_van_reads_why(monkeypatch, world, reason, setup):
    setup(world)
    driver = await _driver_bot(world.app, monkeypatch)

    screen = await _open_screen(driver)

    assert screen.text == f"{VAN_BUTTON}\n{NO_VAN_TEXTS[reason]}"
    assert screen.callback_data() == [CASH_HUB]
    assert not driver.errors, driver.errors


async def test_a_reason_the_bot_does_not_know_reads_the_refusals_neutral_copy(monkeypatch, world):
    """A newer backend publishes a no-van reason this bot has no sentence for: the screen says what the Delivered
    refusal would say for it (the neutral STOCK_NOT_ON_BOARD copy), never another reason's advice."""
    from business_app.services.van_stock_service import VanAnswer, VanStockService

    monkeypatch.setattr(VanStockService, "vehicle_for", staticmethod(lambda _driver_id: VanAnswer(None, "van_retired")))
    driver = await _driver_bot(world.app, monkeypatch)

    screen = await _open_screen(driver)

    assert screen.text == f"{VAN_BUTTON}\n{uz('staff.error.api.stock_not_on_board')}"
    assert screen.callback_data() == [CASH_HUB]
    assert not driver.errors, driver.errors


async def test_the_screens_explain_button_posts_the_typed_explanation(monkeypatch, world):
    w = world
    trip_on_van(w.db, w.me, w.van)
    _short_count(w, on_record=3, counted=2)
    case = StockCase.query.one()
    driver = await _driver_bot(w.app, monkeypatch)
    screen = await _open_screen(driver)
    explain = f"stock_case_explain_{case.id}"
    assert explain in screen.callback_data()
    driver.bot.telegram.reset()

    await driver.bot.send(driver.tapper.tap(explain))
    await driver.bot.send(driver.tapper.text("Bittasi yo'lda sindi"))

    assert [call.text for call in driver.bot.telegram.of("sendMessage")] == [
        uz("staff.stock.case.explain_prompt"),
        uz("staff.stock.case.explained"),
    ]
    url = EXPLANATION.format(case.id)
    assert _calls(driver, url) == [("POST", url, {"text": "Bittasi yo'lda sindi"})]
    w.db.session.expire_all()
    assert w.db.session.get(StockCase, case.id).explanation == "Bittasi yo'lda sindi"
    assert not driver.errors, driver.errors


async def test_a_stored_explanation_takes_only_its_pen_off_the_screen(monkeypatch, world):
    """O21a on the 🚚 screen (the push's entry reused): the tap as Telegram delivers it carries the screen's keyboard;
    after the 200 the screen keeps every button but the ✍️ that was answered."""
    w = world
    trip_on_van(w.db, w.me, w.van)
    _short_count(w, on_record=3, counted=2)
    case = StockCase.query.one()
    driver = await _driver_bot(w.app, monkeypatch)
    screen = await _open_screen(driver)
    explain = f"stock_case_explain_{case.id}"
    others = [data for data in screen.callback_data() if data != explain]
    assert explain in screen.callback_data() and others
    screen_id = int(screen.params["message_id"])
    driver.bot.telegram.reset()
    payload = driver.tapper.tap(explain, message_id=screen_id).to_dict()
    payload["callback_query"]["message"]["reply_markup"] = screen.reply_markup

    await driver.bot.send(Update.de_json(payload, driver.tapper.bot))
    await driver.bot.send(driver.tapper.text("Bittasi yo'lda sindi"))

    edits = driver.bot.telegram.of("editMessageReplyMarkup")
    assert [(int(call.params["message_id"]), call.callback_data()) for call in edits] == [(screen_id, others)]
    assert not driver.errors, driver.errors


async def test_each_case_reads_in_its_kinds_words_and_two_buttons_never_read_the_same(monkeypatch, world):
    w = world
    trip_on_van(w.db, w.me, w.van)
    w.clock.set_local(2026, 11, 16, 18, 0)
    _short_count(w, on_record=3, counted=2)
    short = StockCase.query.one()
    w.clock.set_local(2026, 11, 18, 9, 0)
    disputed = open_case(w.db, w.van, w.pump, kind=StockCaseKind.LOAD_DISPUTED, quantity=2)
    disputed.driver_id = w.me.id  # SETUP ONLY: the case names me, as a disputed load of my van does
    disputed.discovered_at = timezone_utils.get_utc_now()
    w.db.session.commit()
    driver = await _driver_bot(w.app, monkeypatch)

    screen = await _open_screen(driver)

    assert screen.text.split("\n")[-2:] == [
        "⚠️ 16.11 sanash: Qo'l nasosi −1 — izoh kerak",
        "⚠️ 18.11 yuklama: Qo'l nasosi 2 ta — izoh kerak",
    ]
    assert screen.button_labels()[:2] == ["✍️ Izoh yozish · 16.11 Qo'l nasosi", "✍️ Izoh yozish · 18.11 Qo'l nasosi"]
    assert screen.callback_data()[:2] == [f"stock_case_explain_{short.id}", f"stock_case_explain_{disputed.id}"]
    assert not driver.errors, driver.errors


async def test_a_disputed_load_asks_once_and_one_explanation_answers_it(monkeypatch, world):
    w = world
    handle = make_accessory(w.db, name="Ko'tarish dastagi", price=40000)
    for product in (w.pump, handle):
        assert receipt(w.client, w.manager, product.id, 5).status_code == 201
    trip_on_van(w.db, w.me, w.van)
    r = office_count(w.client, w.manager, w.van, [(w.pump, 0), (handle, 0)])
    assert r.status_code == 201, r.get_json()
    r = load(w.client, w.manager, w.van.id, r.get_json()["data"]["id"], [(w.pump, 2), (handle, 3)])
    assert r.status_code == 201, r.get_json()
    r = answer_load(w.client, w.app, w.me, r.get_json()["data"]["id"], "not_correct")
    assert r.status_code == 200, r.get_json()
    first, second = r.get_json()["data"]["disputed_case_ids"]
    driver = await _driver_bot(w.app, monkeypatch)

    screen = await _open_screen(driver)

    # One line and one ✍️ for the load, never one per product.
    assert screen.text.split("\n")[-1] == "⚠️ 19.11 yuk: Ko'tarish dastagi ×3, Qo'l nasosi ×2 — izoh kerak"
    explains = [data for data in screen.callback_data() if data.startswith("stock_case_explain_")]
    assert explains == [f"stock_case_explain_{first}"]
    assert screen.button_labels()[0] == "✍️ Izoh yozish"
    driver.bot.telegram.reset()

    await driver.bot.send(driver.tapper.tap(explains[0]))
    await driver.bot.send(driver.tapper.text("Ikkalasi ham kam keldi"))

    url = EXPLANATION.format(first)
    assert _calls(driver, url) == [("POST", url, {"text": "Ikkalasi ham kam keldi"})]
    assert _calls(driver, EXPLANATION.format(second)) == []
    w.db.session.expire_all()
    assert [w.db.session.get(StockCase, c).explanation for c in (first, second)] == ["Ikkalasi ham kam keldi"] * 2
    assert not driver.errors, driver.errors


async def test_a_disputed_loads_button_names_the_whole_load_beside_another_case(monkeypatch, world):
    w = world
    handle = make_accessory(w.db, name="Ko'tarish dastagi", price=40000)
    for product in (w.pump, handle):
        assert receipt(w.client, w.manager, product.id, 5).status_code == 201
    trip_on_van(w.db, w.me, w.van)
    r = office_count(w.client, w.manager, w.van, [(w.pump, 0), (handle, 0)])
    assert r.status_code == 201, r.get_json()
    r = load(w.client, w.manager, w.van.id, r.get_json()["data"]["id"], [(w.pump, 2), (handle, 3)])
    assert r.status_code == 201, r.get_json()
    r = answer_load(w.client, w.app, w.me, r.get_json()["data"]["id"], "not_correct")
    assert r.status_code == 200, r.get_json()
    first, _second = r.get_json()["data"]["disputed_case_ids"]
    # Later the same day a count finds 1 pump of the 2: a van_short case beside the load's one brief.
    w.clock.advance(minutes=30)
    r = office_count(w.client, w.manager, w.van, [(w.pump, 1), (handle, 3)])
    assert r.status_code == 201, r.get_json()
    short = StockCase.query.filter_by(kind="van_short").one()
    driver = await _driver_bot(w.app, monkeypatch)

    screen = await _open_screen(driver)

    assert screen.text.split("\n")[-2:] == [
        "⚠️ 19.11 yuk: Ko'tarish dastagi ×3, Qo'l nasosi ×2 — izoh kerak",
        "⚠️ 19.11 sanash: Qo'l nasosi −1 — izoh kerak",
    ]
    assert screen.button_labels()[:2] == [
        "✍️ Izoh yozish · 19.11 Ko'tarish dastagi ×3, Qo'l nasosi ×2",
        "✍️ Izoh yozish · 19.11 Qo'l nasosi",
    ]
    assert screen.callback_data()[:2] == [f"stock_case_explain_{first}", f"stock_case_explain_{short.id}"]
    assert not driver.errors, driver.errors


# --------------------------------------------------------------------------- #
# Delivered: refused when the van does not hold the units, with the 🚚 remedy
# --------------------------------------------------------------------------- #


def _arrived_with_a_pump(w):
    """My stop, Arrived, an order of one pump my van does not hold (I am on the van; it holds none)."""
    trip_on_van(w.db, w.me, w.van)
    order = order_with_lines(w.db, trip_customer(w.db), [(w.pump, 1)], status=OrderStatus.OUT_FOR_DELIVERY)
    return delivery_for(w.db, order, w.me, DeliveryStatus.ARRIVED)


async def test_the_stop_card_shows_what_is_missing_and_the_van_button_instead_of_delivered(monkeypatch, world):
    delivery = _arrived_with_a_pump(world)
    address = delivery.order.delivery_address_id
    driver = await _driver_bot(world.app, monkeypatch)

    await driver.bot.send(driver.tapper.tap(f"staff_view_active_{delivery.id}"))

    card = driver.bot.telegram.last_shown()
    assert card.text.endswith(f"\n\n⚠️ {SHORT_ONE_PUMP}")
    assert card.callback_data() == [
        SCREEN,
        f"staff_status_{delivery.id}_failed:{address}",
        f"staff_navigate_{delivery.id}",
        "staff_active_deliveries",
    ]
    assert card.button_labels()[0] == VAN_BUTTON

    await driver.bot.send(driver.tapper.tap(SCREEN))

    assert driver.bot.telegram.last_shown().text == (
        "🚚 Damas 01A123BC — javobgar: siz\nQo'l nasosi: 0 · buyurtmalarga 1 · bo'sh 0"
    )
    assert not driver.errors, driver.errors


async def test_a_stale_delivered_is_refused_with_the_short_text_and_the_van_button(monkeypatch, world):
    delivery = _arrived_with_a_pump(world)
    address = delivery.order.delivery_address_id
    driver = await _driver_bot(world.app, monkeypatch)

    # A Delivered left on a message drawn before the block: the cash step, then the full amount taken.
    await driver.bot.send(driver.tapper.tap(f"staff_status_{delivery.id}_delivered:{address}"))
    await driver.bot.send(driver.tapper.tap(f"staff_cash_full_{delivery.id}"))

    refusal = driver.bot.telegram.last_shown()
    assert refusal.text == f"❌ {SHORT_ONE_PUMP}"
    assert refusal.callback_data() == [SCREEN]
    assert refusal.button_labels() == [VAN_BUTTON]
    url = STAFF_STATUS.format(delivery.id)
    assert _calls(driver, url) == [
        (
            "PUT",
            url,
            {"status": "delivered", "metadata": {"cash_collected": 60000.0}, "delivery_address_id": address},
        )
    ]
    assert [step[2] for step in driver.backend.seen if step[1] == url] == [409]
    world.db.session.expire_all()
    assert world.db.session.get(type(delivery), delivery.id).status == DeliveryStatus.ARRIVED
    assert not driver.errors, driver.errors


async def test_a_refused_delivered_ends_the_at_door_flow_so_the_next_text_posts_nothing(monkeypatch, world):
    """No cash taken, the reason typed, the Delivered refused: nothing was recorded and no repeat of this door can
    pass, so the at-door flow is over. The next text the driver types is not read as that door's note again."""
    delivery = _arrived_with_a_pump(world)
    address = delivery.order.delivery_address_id
    driver = await _driver_bot(world.app, monkeypatch)
    await driver.bot.send(driver.tapper.tap(f"staff_status_{delivery.id}_delivered:{address}"))
    await driver.bot.send(driver.tapper.tap(f"staff_cash_none_{delivery.id}"))

    await driver.bot.send(driver.tapper.text("Mijoz ertaga to'laydi"))

    refusal = driver.bot.telegram.last_shown()
    assert (refusal.text, refusal.callback_data()) == (f"❌ {SHORT_ONE_PUMP}", [SCREEN])
    url = STAFF_STATUS.format(delivery.id)
    assert _calls(driver, url) == [
        (
            "PUT",
            url,
            {
                "status": "delivered",
                "metadata": {"cash_collected": 0.0, "notes": "Mijoz ertaga to'laydi"},
                "delivery_address_id": address,
            },
        )
    ]
    assert "pending_delivery_cash_flow" not in driver.bot.application.user_data[ME_TG]

    await driver.bot.send(driver.tapper.text("Mijoz ertaga to'laydi"))

    assert len(_calls(driver, url)) == 1
    assert not driver.errors, driver.errors


# --------------------------------------------------------------------------- #
# 🏢 Return while a co-driver's accessory stop is under way
# --------------------------------------------------------------------------- #

CREW_BLOCK_TEXT = (
    "Sherigingiz mashinadagi tovar bilan buyurtma yetkazmoqda. U yetkazilgach, reysni yoping.\n" "• Buyurtma #1 — Ahmad"
)


async def _return_driver(monkeypatch, hub_fixture):
    harness = await build_bottle_driver(monkeypatch, language="uz", translations=copy_table())
    harness.backend.route("GET", HUB, lambda _call: trip_fixture(hub_fixture)["response"])
    harness.backend.route("GET", SESSION_CURRENT, lambda _call: trip_fixture("session_open_nineteen_only")["response"])
    updates, _labels = await bottle_sign_in(harness)
    return harness, updates


@pytest.mark.parametrize("tap", ["staff_bottle_return_warehouse", "staff_bottle_session_return"])
async def test_return_shows_the_hubs_close_block_and_its_stops_before_the_picker(monkeypatch, tap):
    harness, updates = await _return_driver(monkeypatch, "driver_hub_owner_crew_stock_under_way")

    await harness.send(updates.tap(tap))

    shown = harness.telegram.last_shown()
    assert shown.text == f"⚠️ {CREW_BLOCK_TEXT}"
    assert shown.callback_data() == [
        "staff_bottle_session_return",
        "staff_bottle_transfer_start",
        "bottles_invite_driver",
        CASH_HUB,
    ]
    assert backend_calls(harness, "GET", SESSION_CURRENT) == []
    assert harness.conversation_state("staff_bottle_returned_wh") is None
    assert "pending_return_draft" not in user_data(harness)


async def test_a_close_refused_after_the_picker_names_the_stops_too(monkeypatch):
    """The hub said nothing blocked, then a co-driver set off before ✅: the close's own refusal, same copy."""
    harness, updates = await _return_driver(monkeypatch, "driver_hub_owner")
    block = trip_fixture("driver_hub_owner_crew_stock_under_way")["response"]["trip"]
    harness.backend.route(
        "POST",
        SESSION_CLOSE,
        lambda _call: staff_backend_failure(
            "A co-driver has an order with an accessory on the way.",
            status_code=409,
            error_code=block["close_block_code"],
            details=block["close_block_details"],
        ),
    )

    await harness.send(updates.tap("staff_bottle_return_warehouse"))
    picker_message = int(harness.telegram.last_shown().params["message_id"])
    await harness.send(updates.text("40"))
    await harness.send(updates.tap("staff_pick_close_ok", message_id=picker_message))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)] == [
        {"lines": [{"product_id": 2, "quantity": 40}]},
    ]
    assert harness.telegram.last_shown().text == f"❌ {CREW_BLOCK_TEXT}"


async def test_a_close_refused_for_two_stops_reads_the_base_sentence_and_both_stops(monkeypatch):
    """O21e: the refusal has one sentence (the base copy, never a second row that repeats it) and the stops it waits
    for, one `crew_stock_stop_line` each, under it. The recorded refusal, with a second co-driver's stop added."""
    harness, updates = await _return_driver(monkeypatch, "driver_hub_owner")
    block = trip_fixture("driver_hub_owner_crew_stock_under_way")["response"]["trip"]
    stops = [*block["close_block_details"]["stops"], {"driver_name": "Vali", "order_id": 7}]
    harness.backend.route(
        "POST",
        SESSION_CLOSE,
        lambda _call: staff_backend_failure(
            "A co-driver has an order with an accessory on the way.",
            status_code=409,
            error_code=block["close_block_code"],
            details={**block["close_block_details"], "stops": stops},
        ),
    )

    await harness.send(updates.tap("staff_bottle_return_warehouse"))
    picker_message = int(harness.telegram.last_shown().params["message_id"])
    await harness.send(updates.text("40"))
    await harness.send(updates.tap("staff_pick_close_ok", message_id=picker_message))

    assert harness.telegram.last_shown().text == (
        "❌ Sherigingiz mashinadagi tovar bilan buyurtma yetkazmoqda. U yetkazilgach, reysni yoping.\n"
        "• Buyurtma #1 — Ahmad\n"
        "• Buyurtma #7 — Vali"
    )
    assert SEED._curated_value("staff.error.api.crew_stock_stop_line", "uz") == "• Buyurtma #{order} — {driver}"
