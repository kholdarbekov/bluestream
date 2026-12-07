"""The driver answers a van-stock push: ✅ / ❌ on a load, Agree / Disagree on a count, ✍️ on a case (spec 2026-11-18
§6.13, §6.15, §6.16, §6.24).

The push is recorded from the real backend (the office's real routes, `staff.push_stock_event` read from the
`enqueued` recorder) and delivered through the real `/internal/stock-event` door to the staff bot's real PTB
`Application`. The driver then taps the buttons Telegram received. The bot's own `_make_request` (signing included)
is answered by the REAL Flask app, so the answer, the "Mashinada" figures and the 409 `STOCK_ANSWER_STALE` of a
second tap are the backend's own; every request body the bot sent is recorded and asserted exactly. Only Telegram,
the bot's own SQL, its token Redis and the webhook dedup Redis are faked.
"""

import json
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from telegram import Update

from business_app.models.van_stock import StockCase, StockCount, StockLoad
from business_app.services.van_stock.alerts import VanStockAlerts
from staff_bot import api_client as staff_api_module
from tests.bot_dispatcher_harness import FlaskBackend, FlaskResponse
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `pump`, `van`, `slack`, ...)
    explain as explain_as,
    load,
    make_accessory,
    office_count,
    pump,
    put_on_van,
    receipt,
    slack,
    trip_on_van,
    van,
    van_stock_clock,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import trip_driver
from tests.staff_bot.ptb_harness import DEFAULT_DRIVER_TELEGRAM_ID
from tests.staff_bot.staff_copy import curated
from tests.staff_bot.test_staff_bot_signs_in_again_after_revocation import _token_manager
from tests.staff_bot.test_staff_delivery_journey_dispatcher import (  # noqa: F401  (autouse fixture + attached desk)
    FakeDeliveryDesk,  # noqa: F401  (build_driver attaches it)
    _isolated_route_card_state,  # noqa: F401  (autouse fixture: fresh route-card locks per test)
    build_driver,
    capture_errors,
    sign_in,
)
from tests.staff_bot.test_webhook_stock_event import (  # noqa: F401  (`_webhook_secret` is an autouse fixture)
    COPY_KEYS,
    SECRET,
    _webhook_secret,
    body_for,
    post,
    pushed,
    stock_door,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

DRIVER_TG = DEFAULT_DRIVER_TELEGRAM_ID
LOAD_ANSWER = "/api/v1/staff/stock/loads/{}/answer"
COUNT_ANSWER = "/api/v1/staff/stock/counts/{}/answer"
EXPLANATION = "/api/v1/staff/stock/cases/{}/explanation"
STALE = "This is already recorded, so nothing was changed."

_UNAVAILABLE_BODY = json.dumps({"success": False, "message": "Service unavailable"})


class RecordingBackend(FlaskBackend):
    """The real Flask app behind the bot's HTTP client, keeping every body the bot sent: `(method, path, body)`.

    `unavailable_once` holds paths whose next request is answered 503 with no error code (a proxy in front of a
    restarting backend) without reaching the app; the request after it reaches the app as usual."""

    def __init__(self, app):
        super().__init__(app)
        self.sent = []
        self.unavailable_once = set()

    async def request(self, method, url, headers=None, params=None, cookies=None, json=None, content=None):
        path = urlsplit(url).path
        body = json if json is not None else (_json_or_none(content))
        self.sent.append((method, path, body))
        if path in self.unavailable_once:
            self.unavailable_once.discard(path)
            self.seen.append((method, path, 503, (headers or {}).get("Authorization")))
            down = self.app.response_class(
                _UNAVAILABLE_BODY,
                status=503,
                mimetype="application/json",
            )
            return FlaskResponse(down, method)
        return await super().request(
            method, url, headers=headers, params=params, cookies=cookies, json=json, content=content
        )

    def stock_calls(self):
        return [call for call in self.sent if "/staff/stock/" in call[1]]


def _json_or_none(content):
    if not content:
        return None
    return json.loads(content)


@pytest.fixture
def aziz(db):
    """The driver the bot is signed in as: his Telegram id is the harness's."""
    driver = trip_driver(db, "Aziz", telegram_id=str(DRIVER_TG))
    driver.preferred_language = "en"
    db.session.commit()
    return driver


@pytest.fixture
def world(client, app, db, van_stock_clock, enqueued, slack, aziz, pump, van, manager_claim_headers):
    return SimpleNamespace(
        client=client,
        app=app,
        db=db,
        clock=van_stock_clock,
        enqueued=enqueued,
        aziz=aziz,
        pump=pump,
        van=van,
        manager=manager_claim_headers,
    )


async def _driver_bot(app, monkeypatch):
    """Aziz's staff bot, its own request funnel answered by the real Flask app, signed in through the real login.
    The bot signs its login and checks the door with one secret (`config.security.webhook_secret`), so the backend
    is given the same one."""
    monkeypatch.setitem(app.config, "WEBHOOK_SECRET", SECRET)
    bot = await build_driver(monkeypatch, translations={key: curated(key, "en") for key in COPY_KEYS})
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


def _loaded(w) -> dict:
    """The office counts the empty van and loads 2 pumps and 3 handles: the `load_recorded` push to Aziz."""
    handle = make_accessory(w.db, name="Ko'tarish dastagi", price=40000)
    for product in (w.pump, handle):
        assert receipt(w.client, w.manager, product.id, 5).status_code == 201
    trip_on_van(w.db, w.aziz, w.van)
    r = office_count(w.client, w.manager, w.van, [(w.pump, 0), (handle, 0)])
    assert r.status_code == 201, r.get_json()
    r = load(w.client, w.manager, w.van.id, r.get_json()["data"]["id"], [(w.pump, 2), (handle, 3)])
    assert r.status_code == 201, r.get_json()
    return pushed(w, "load_recorded", DRIVER_TG)


def _counted_short(w) -> SimpleNamespace:
    """3 pumps on record, the office counts 2: `count_recorded` to Aziz, and the short case's ✍️ request."""
    trip_on_van(w.db, w.aziz, w.van)
    put_on_van(w.db, w.van, w.pump, 3)
    r = office_count(w.client, w.manager, w.van, [(w.pump, 2)])
    assert r.status_code == 201, r.get_json()
    count_id = r.get_json()["data"]["id"]
    case = StockCase.query.filter_by(count_id=count_id).one()
    VanStockAlerts.announce_case_opened(case.id)
    return SimpleNamespace(
        count=pushed(w, "count_recorded", DRIVER_TG),
        opened=pushed(w, "case_opened", DRIVER_TG),
        case_id=case.id,
    )


async def _pushed_to_the_bot(monkeypatch, driver, event, payload):
    """Deliver the push through the real door; return the message Telegram received."""
    async with stock_door(monkeypatch, driver.bot) as door:
        assert await post(door, body_for(event, payload, telegram_id=DRIVER_TG)) == 200
    message = driver.bot.telegram.last_shown()
    driver.bot.telegram.reset()
    return message


def _replies(driver):
    return [call.text for call in driver.bot.telegram.of("sendMessage")]


def _buttons_removed(driver):
    """Each tap that answered took the push's buttons away (an edit with no inline keyboard)."""
    return [call.reply_markup.get("inline_keyboard") for call in driver.bot.telegram.of("editMessageReplyMarkup")]


async def test_correct_posts_the_answer_once_and_a_second_tap_is_stale(monkeypatch, world):
    payload = _loaded(world)
    driver = await _driver_bot(world.app, monkeypatch)
    message = await _pushed_to_the_bot(monkeypatch, driver, "load_recorded", payload)
    correct = f"stock_load_ok_{payload['load_id']}"
    assert message.callback_data() == [correct, f"stock_load_bad_{payload['load_id']}"]

    await driver.bot.send(driver.tapper.tap(correct))

    assert _replies(driver) == ["Recorded. On the van: Ko'tarish dastagi ×3, Qo'l nasosi ×2"]
    assert _buttons_removed(driver) == [None]
    stock_load = StockLoad.query.one()
    world.db.session.refresh(stock_load)
    assert stock_load.answer == "correct"

    driver.bot.telegram.reset()
    await driver.bot.send(driver.tapper.tap(correct))

    assert _replies(driver) == [STALE]
    assert driver.backend.stock_calls() == [
        ("POST", LOAD_ANSWER.format(payload["load_id"]), {"answer": "correct"}),
        ("POST", LOAD_ANSWER.format(payload["load_id"]), {"answer": "correct"}),
    ]
    assert [step[2] for step in driver.backend.seen if "/staff/stock/" in step[1]] == [200, 409]
    world.db.session.refresh(stock_load)
    assert stock_load.answer == "correct"
    assert not driver.errors, driver.errors


async def test_not_correct_opens_the_dispute(monkeypatch, world):
    payload = _loaded(world)
    driver = await _driver_bot(world.app, monkeypatch)
    await _pushed_to_the_bot(monkeypatch, driver, "load_recorded", payload)

    await driver.bot.send(driver.tapper.tap(f"stock_load_bad_{payload['load_id']}"))

    assert _replies(driver) == ["Recorded: not correct. The office will check it."]
    assert driver.backend.stock_calls() == [
        ("POST", LOAD_ANSWER.format(payload["load_id"]), {"answer": "not_correct"}),
    ]
    handle_case, pump_case = StockCase.query.order_by(StockCase.id).all()
    assert (handle_case.kind, pump_case.kind) == ("load_disputed", "load_disputed")

    # The load's one alert run (`van_stock.alert_load_disputed`): one ✍️ request naming both products.
    VanStockAlerts.announce_load_disputed(payload["load_id"])
    message = await _pushed_to_the_bot(monkeypatch, driver, "case_opened", pushed(world, "case_opened", DRIVER_TG))
    assert message.text == (
        "⚠️ Load disputed · Damas\n"
        "• Ko'tarish dastagi ×3\n"
        "• Qo'l nasosi ×2\n"
        "19.11\n"
        "Please write what happened — one explanation covers the whole load."
    )
    explain = f"stock_case_explain_{handle_case.id}"
    assert message.callback_data() == [explain]

    await driver.bot.send(driver.tapper.tap(explain))
    await driver.bot.send(driver.tapper.text("Ikkalasi ham kam keldi"))

    assert _replies(driver) == ["✍️ Write what happened, in one message.", "Your explanation is recorded."]
    assert driver.backend.stock_calls()[1:] == [
        ("POST", EXPLANATION.format(handle_case.id), {"text": "Ikkalasi ham kam keldi"}),
    ]
    world.db.session.expire_all()
    assert [c.explanation for c in StockCase.query.order_by(StockCase.id)] == ["Ikkalasi ham kam keldi"] * 2
    assert not driver.errors, driver.errors


@pytest.mark.parametrize(
    "verdict, body, reply, answer",
    [
        ("ok", {"answer": "agree"}, "Recorded: you agree.", "agreed"),
        ("bad", {"answer": "disagree"}, "Recorded: you disagree.", "disagreed"),
    ],
)
async def test_a_count_is_agreed_or_disputed_once(monkeypatch, world, verdict, body, reply, answer):
    told = _counted_short(world)
    driver = await _driver_bot(world.app, monkeypatch)
    count_id = told.count["count_id"]
    message = await _pushed_to_the_bot(monkeypatch, driver, "count_recorded", told.count)
    assert message.callback_data() == [f"stock_count_ok_{count_id}", f"stock_count_bad_{count_id}"]

    await driver.bot.send(driver.tapper.tap(f"stock_count_{verdict}_{count_id}"))
    await driver.bot.send(driver.tapper.tap(f"stock_count_{verdict}_{count_id}"))

    assert _replies(driver) == [reply, STALE]
    assert driver.backend.stock_calls() == [("POST", COUNT_ANSWER.format(count_id), body)] * 2
    assert world.db.session.get(StockCount, count_id).answer == answer
    assert not driver.errors, driver.errors


async def test_the_explanation_is_asked_posted_and_a_second_one_is_stale(monkeypatch, world):
    told = _counted_short(world)
    driver = await _driver_bot(world.app, monkeypatch)
    message = await _pushed_to_the_bot(monkeypatch, driver, "case_opened", told.opened)
    explain = f"stock_case_explain_{told.case_id}"
    assert message.callback_data() == [explain]

    await driver.bot.send(driver.tapper.tap(explain))
    await driver.bot.send(driver.tapper.text("Bittasi yo'lda sindi"))

    assert _replies(driver) == ["✍️ Write what happened, in one message.", "Your explanation is recorded."]
    case = world.db.session.get(StockCase, told.case_id)
    world.db.session.refresh(case)
    assert case.explanation == "Bittasi yo'lda sindi"

    driver.bot.telegram.reset()
    await driver.bot.send(driver.tapper.tap(explain))
    await driver.bot.send(driver.tapper.text("Yana bir izoh"))

    assert _replies(driver) == ["✍️ Write what happened, in one message.", STALE]
    assert driver.backend.stock_calls() == [
        ("POST", EXPLANATION.format(told.case_id), {"text": "Bittasi yo'lda sindi"}),
        ("POST", EXPLANATION.format(told.case_id), {"text": "Yana bir izoh"}),
    ]
    world.db.session.refresh(case)
    assert case.explanation == "Bittasi yo'lda sindi"
    assert not driver.errors, driver.errors


async def test_a_failed_explanation_post_keeps_the_flow_open_to_send_it_again(monkeypatch, world):
    told = _counted_short(world)
    driver = await _driver_bot(world.app, monkeypatch)
    await _pushed_to_the_bot(monkeypatch, driver, "case_opened", told.opened)
    url = EXPLANATION.format(told.case_id)
    driver.backend.unavailable_once.add(url)

    await driver.bot.send(driver.tapper.tap(f"stock_case_explain_{told.case_id}"))
    await driver.bot.send(driver.tapper.text("Bittasi yo'lda sindi"))

    assert _replies(driver) == [
        "✍️ Write what happened, in one message.",
        curated("staff.error.api.service_unavailable", "en"),
    ]
    assert driver.bot.conversation_state("staff_stock_explanation") is not None
    world.db.session.expire_all()
    assert world.db.session.get(StockCase, told.case_id).explanation is None

    await driver.bot.send(driver.tapper.text("Bittasi yo'lda sindi"))

    assert _replies(driver)[-1] == "Your explanation is recorded."
    assert driver.bot.conversation_state("staff_stock_explanation") is None
    assert driver.backend.stock_calls() == [("POST", url, {"text": "Bittasi yo'lda sindi"})] * 2
    assert [step[2] for step in driver.backend.seen if step[1] == url] == [503, 200]
    world.db.session.expire_all()
    case = world.db.session.get(StockCase, told.case_id)
    assert (case.explanation, case.second_explanation) == ("Bittasi yo'lda sindi", None)
    assert not driver.errors, driver.errors


async def test_a_menu_tap_leaves_the_explanation_unsent(monkeypatch, world):
    told = _counted_short(world)
    driver = await _driver_bot(world.app, monkeypatch)
    await _pushed_to_the_bot(monkeypatch, driver, "case_opened", told.opened)

    await driver.bot.send(driver.tapper.tap(f"stock_case_explain_{told.case_id}"))
    await driver.bot.send(driver.tapper.command("start"))
    await driver.bot.send(driver.tapper.text("Bittasi yo'lda sindi"))

    assert driver.backend.stock_calls() == []
    assert world.db.session.get(StockCase, told.case_id).explanation is None
    assert not driver.errors, driver.errors


# --------------------------------------------------------------------------- #
# O21a: a stored explanation takes ✍️ off the push it was asked from
# --------------------------------------------------------------------------- #

# The push's message: the tap carries its id, and the edit that drops ✍️ must name it.
PUSH_MESSAGE = 7001


def _tap_on_the_push(driver, push) -> Update:
    """A tap on `push`'s only button, as Telegram delivers it: the callback's message is the push itself, its id and
    its inline keyboard included (the harness's plain `tap` carries neither)."""
    payload = driver.tapper.tap(push.callback_data()[0], message_id=PUSH_MESSAGE).to_dict()
    payload["callback_query"]["message"]["reply_markup"] = push.reply_markup
    return Update.de_json(payload, driver.tapper.bot)


def _markup_edits(driver):
    """(message id, every callback the edited keyboard keeps) per `editMessageReplyMarkup` the bot made."""
    return [
        (int(call.params["message_id"]), call.callback_data())
        for call in driver.bot.telegram.of("editMessageReplyMarkup")
    ]


async def test_a_stored_explanation_takes_the_pen_off_the_push(monkeypatch, world):
    told = _counted_short(world)
    driver = await _driver_bot(world.app, monkeypatch)
    push = await _pushed_to_the_bot(monkeypatch, driver, "case_opened", told.opened)
    explain = f"stock_case_explain_{told.case_id}"
    assert push.callback_data() == [explain]

    await driver.bot.send(_tap_on_the_push(driver, push))
    assert _markup_edits(driver) == [], "the pen stays until the explanation is stored"
    await driver.bot.send(driver.tapper.text("Bittasi yo'lda sindi"))

    url = EXPLANATION.format(told.case_id)
    assert [step[2] for step in driver.backend.seen if step[1] == url] == [200]
    assert _replies(driver) == ["✍️ Write what happened, in one message.", "Your explanation is recorded."]
    assert _markup_edits(driver) == [(PUSH_MESSAGE, [])]
    assert [int(call.params["chat_id"]) for call in driver.bot.telegram.of("editMessageReplyMarkup")] == [
        driver.tapper.chat_id
    ]
    assert not driver.errors, driver.errors


async def test_a_refused_explanation_leaves_the_pen_on_the_push(monkeypatch, world):
    """The case was explained elsewhere first: the backend refuses this one (409 stale), and the push keeps ✍️."""
    told = _counted_short(world)
    assert explain_as(world.client, world.app, world.aziz, told.case_id, "Oldin yozilgan").status_code == 200
    driver = await _driver_bot(world.app, monkeypatch)
    push = await _pushed_to_the_bot(monkeypatch, driver, "case_opened", told.opened)

    await driver.bot.send(_tap_on_the_push(driver, push))
    await driver.bot.send(driver.tapper.text("Bittasi yo'lda sindi"))

    url = EXPLANATION.format(told.case_id)
    assert [step[2] for step in driver.backend.seen if step[1] == url] == [409]
    assert _replies(driver) == ["✍️ Write what happened, in one message.", STALE]
    assert _markup_edits(driver) == []
    assert not driver.errors, driver.errors
