"""POST /internal/stock-event: every van-stock push reaches the driver (spec 2026-11-18 §6.13-§6.17, §6.24).

Every payload is RECORDED from the real backend: the test drives the real admin and staff routes (receive, count,
load, return, decide, a handover through the real trip open, a transfer send and answer, the timeout alert run by
hand) and reads what `VanStockAlerts.push` published as `staff.push_stock_event` (the `enqueued` recorder). The
webhook body is the one `staff_tasks._push_driver_event` builds. Nothing here writes a payload dict by hand, so a
backend key that moves breaks these renders.

The door is reached the way the backend reaches it: a real aiohttp server from `StaffWebhookServer.setup()`, a body
signed with the webhook secret, the real rate limiter and the real dedup (Redis is an in-memory fake). The message
leaves through the staff bot's real PTB `Application`, so what is asserted is what Telegram received. The copy is the
seed's own (`_curated_value`); the expected texts are literals.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp import test_utils

from business_app.models.van_stock import StockCase, StockCount
from business_app.services.van_stock.alerts import VanStockAlerts
from business_app.services.van_stock.transfers import StockTransfers
from shared.staff_constants import STOCK_EVENTS
from staff_bot import webhook_server as webhook_module
from staff_bot.config import config as staff_config
from staff_bot.i18n import Translation
from staff_bot.webhook_server import StaffWebhookServer
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `aziz`, `bobur`, `pump`, `van`, ...)
    A_TG,
    PUSH,
    aziz,
    bobur,
    decide,
    explain,
    handover,
    load,
    make_accessory,
    make_van,
    office_count,
    pump,
    put_on_van,
    receipt,
    slack,
    take_back,
    trip_on_van,
    van,
    van_stock_clock,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import big  # noqa: F401  (fixture)
from tests.staff_bot.staff_copy import SEED as _SEED
from tests.staff_bot.test_staff_operator_journey_dispatcher import _translation_table, build_staff
from tests.staff_bot.test_webhook_delivery_failed import _FakeRedis

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ROUTE = "/internal/stock-event"
SECRET = "stock-event-webhook-test-secret"
LANGUAGES = ("en", "uz", "ru")
B_TG = 910000002
COUNT_ANSWER = "/api/v1/staff/stock/counts/{}/answer"
LOAD_ANSWER = "/api/v1/staff/stock/loads/{}/answer"
TRANSFERS = "/api/v1/staff/stock/transfers"
ADMIN_TRANSFERS = "/api/v1/admin/van-stock/transfers"
ADMIN_COUNTS = "/api/v1/admin/van-stock/counts"

# Every van-stock string the bot can draw, as the seed curates it, plus the shared words a render borrows.
COPY_KEYS = tuple(sorted(key for key in _SEED.STAFF_TRANSLATIONS if key.startswith("staff.stock."))) + (
    "staff.currency.uzs",
    "staff.common.unknown_driver",
    "staff.error.api.stock_answer_stale",
    "staff.error.api.service_unavailable",
)


def _handle():
    """The second accessory, made only by the scenarios that carry it (a handover asks for every active one)."""
    from business_app import db

    return make_accessory(db, name="Ko'tarish dastagi", price=40000)


@pytest.fixture
def other(db):
    return make_van(db, "Labo", "01B456CD")


@pytest.fixture
def world(
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    slack,
    aziz,
    bobur,
    pump,
    van,
    other,
    big,
    manager_claim_headers,
    admin_claim_headers,
):
    """The fixtures every scenario reads, in one place."""
    return SimpleNamespace(
        client=client,
        app=app,
        db=db,
        clock=van_stock_clock,
        enqueued=enqueued,
        aziz=aziz,
        bobur=bobur,
        pump=pump,
        van=van,
        other=other,
        big=big,
        manager=manager_claim_headers,
        admin=admin_claim_headers,
    )


# --------------------------------------------------------------------------- #
# The real backend, driven to each push
# --------------------------------------------------------------------------- #


def pushed(w, event, telegram_id=A_TG) -> dict:
    """The one `event` push the backend published to `telegram_id`, JSON round-tripped as Celery carries it."""
    payloads = [
        args[2] for name, args, _kw in w.enqueued if name == PUSH and args[1] == event and args[0] == telegram_id
    ]
    assert len(payloads) == 1, (event, telegram_id, w.enqueued)
    return json.loads(json.dumps(payloads[0]))


def _counted(w, lines, headers=None) -> int:
    r = office_count(w.client, headers or w.manager, w.van, lines)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]["id"]


def _agree(w, driver, count_id):
    r = w.client.post(COUNT_ANSWER.format(count_id), json={"answer": "agree"}, headers=driver_headers(w.app, driver))
    assert r.status_code == 200, r.get_json()


def _ok(response, status=201):
    assert response.status_code == status, response.get_json()
    return response.get_json()["data"]


def a_load(w) -> dict:
    """The office counts the van, then loads 2 pumps and 3 handles: `load_recorded` (kind load) to Aziz."""
    handle = _handle()
    _ok(receipt(w.client, w.manager, w.pump.id, 5))
    _ok(receipt(w.client, w.manager, handle.id, 5))
    trip_on_van(w.db, w.aziz, w.van)
    count_id = _counted(w, [(w.pump, 0), (handle, 0)])
    _ok(load(w.client, w.manager, w.van.id, count_id, [(w.pump, 2), (handle, 3)]))
    return pushed(w, "load_recorded")


def a_return(w) -> dict:
    """The office takes a pump off the van: `load_recorded` (kind return)."""
    trip_on_van(w.db, w.aziz, w.van)
    put_on_van(w.db, w.van, w.pump, 3)
    _ok(take_back(w.client, w.manager, w.van.id, [(w.pump, 1)]))
    return pushed(w, "load_recorded")


def a_correction(w) -> SimpleNamespace:
    """A count finds a pump the record lacks; Aziz agrees; an admin decides "Load was not recorded", which puts the
    warehouse's pump on the van as a correction: `load_recorded` (kind correction) and `case_decided`."""
    _ok(receipt(w.client, w.manager, w.pump.id, 5))
    trip_on_van(w.db, w.aziz, w.van)
    count_id = _counted(w, [(w.pump, 1)])
    _agree(w, w.aziz, count_id)
    case = StockCase.query.filter_by(count_id=count_id).one()
    _ok(decide(w.client, w.admin, case.id, "load_not_recorded"), 200)
    return SimpleNamespace(load=pushed(w, "load_recorded"), decided=pushed(w, "case_decided"))


def a_short_count(w) -> SimpleNamespace:
    """The office counts 2 pumps of 3 on record and the 5 handles: `count_recorded`; the short case's alert run
    (`announce_case_opened`, the Celery task's body) asks Aziz to explain: `case_opened`. He agrees and explains, and
    an admin charges him: `case_decided`."""
    handle = _handle()
    trip_on_van(w.db, w.aziz, w.van)
    put_on_van(w.db, w.van, w.pump, 3)
    put_on_van(w.db, w.van, handle, 5)
    count_id = _counted(w, [(w.pump, 2), (handle, 5)])
    case = StockCase.query.filter_by(count_id=count_id).one()
    VanStockAlerts.announce_case_opened(case.id)
    _agree(w, w.aziz, count_id)
    _ok(explain(w.client, w.app, w.aziz, case.id, "Bittasi sindi"), 200)
    _ok(decide(w.client, w.admin, case.id, "charge"), 200)
    return SimpleNamespace(
        count=pushed(w, "count_recorded"),
        opened=pushed(w, "case_opened"),
        decided=pushed(w, "case_decided"),
        case_id=case.id,
        count_id=count_id,
    )


def a_disputed_load(w) -> dict:
    """Aziz answers ❌ to the two-product load; the load's one alert run (`announce_load_disputed`, the Celery task's
    body) asks him once for both: `case_opened` with `lines`."""
    load_id = a_load(w)["load_id"]
    body = {"answer": "not_correct"}
    _ok(w.client.post(LOAD_ANSWER.format(load_id), json=body, headers=driver_headers(w.app, w.aziz)), 200)
    VanStockAlerts.announce_load_disputed(load_id)
    return pushed(w, "case_opened")


def a_matching_count(w) -> dict:
    trip_on_van(w.db, w.aziz, w.van)
    put_on_van(w.db, w.van, w.pump, 3)
    _counted(w, [(w.pump, 3)])
    return pushed(w, "count_recorded")


def a_handover(w) -> SimpleNamespace:
    """Aziz had 3 pumps on the van; Bobur opens his trip on it through the real open and counts 2: Aziz gets
    `handover_count`, Bobur `handover_result`."""
    handover(w.client, w.app, w.db, w.aziz, w.bobur, w.van, w.big, w.pump, on_record=3, counted=2)
    return SimpleNamespace(
        to_outgoing=pushed(w, "handover_count", A_TG),
        to_incoming=pushed(w, "handover_result", B_TG),
        count_id=StockCount.query.filter_by(kind="handover").one().id,
    )


def _two_vans_and_a_transfer(w, n=2) -> int:
    """Aziz answers for Damas with 3 pumps on it, Bobur for Labo; Aziz gives Bobur `n` pumps through the 🚚 Send."""
    trip_on_van(w.db, w.aziz, w.van, status="closed")
    put_on_van(w.db, w.van, w.pump, 3)
    trip_on_van(w.db, w.bobur, w.other, status="closed")
    body = {"receiver_id": w.bobur.id, "lines": [{"product_id": w.pump.id, "quantity": n}]}
    return _ok(w.client.post(TRANSFERS, json=body, headers=driver_headers(w.app, w.aziz)))["id"]


def a_transfer(w) -> dict:
    _two_vans_and_a_transfer(w)
    return pushed(w, "transfer_incoming", B_TG)


def an_outcome(w, answer="different") -> dict:
    """The transfer's end, told to the sender: counted (1 of 2: different; 2: received), rejected or cancelled."""
    transfer_id = _two_vans_and_a_transfer(w)
    url = f"{TRANSFERS}/{transfer_id}"
    if answer == "cancelled":
        _ok(w.client.post(f"{url}/cancel", headers=driver_headers(w.app, w.aziz)), 200)
    else:
        body = {
            "different": {"lines": [{"product_id": w.pump.id, "counted": 1}]},
            "received": {"lines": [{"product_id": w.pump.id, "counted": 2}]},
            "rejected": {"reject": True},
        }[answer]
        _ok(w.client.post(f"{url}/answer", json=body, headers=driver_headers(w.app, w.bobur)), 200)
    return pushed(w, "transfer_outcome", A_TG)


def an_office_cancel(w) -> dict:
    """The office cancels the pending transfer on the Van stock page: the one outcome both drivers are pushed."""
    transfer_id = _two_vans_and_a_transfer(w)
    body = {"reason": "Aziz left the company"}
    _ok(w.client.post(f"{ADMIN_TRANSFERS}/{transfer_id}/cancel", json=body, headers=w.manager), 200)
    outcome = pushed(w, "transfer_outcome", A_TG)
    assert pushed(w, "transfer_outcome", B_TG) == outcome
    return outcome


def a_closed_count(w) -> dict:
    """The office counts Damas (2 pumps of 3 on record) and Aziz never answers; the office closes the count on the Van
    stock page's Counts tab: `count_closed` to Aziz."""
    trip_on_van(w.db, w.aziz, w.van)
    put_on_van(w.db, w.van, w.pump, 3)
    count_id = _counted(w, [(w.pump, 2)])
    body = {"reason": "Aziz is on leave"}
    _ok(w.client.post(f"{ADMIN_COUNTS}/{count_id}/close-answer", json=body, headers=w.manager), 200)
    return pushed(w, "count_closed")


def a_reminder(w, telegram_id=B_TG) -> dict:
    """Nobody answered for 4 h 01: the timeout run reminds both drivers."""
    _two_vans_and_a_transfer(w)
    w.clock.advance(hours=4, minutes=1)
    assert StockTransfers.send_due_alerts() == 1
    return pushed(w, "transfer_reminder", telegram_id)


# One real push per event; the variants of an event have tests of their own below.
SCENARIOS = {
    "load_recorded": a_load,
    "count_recorded": lambda w: a_short_count(w).count,
    "handover_count": lambda w: a_handover(w).to_outgoing,
    "handover_result": lambda w: a_handover(w).to_incoming,
    "case_opened": lambda w: a_short_count(w).opened,
    "case_decided": lambda w: a_short_count(w).decided,
    "transfer_incoming": a_transfer,
    "transfer_outcome": an_outcome,
    "transfer_reminder": a_reminder,
    "count_closed": a_closed_count,
}

EXPECTED = {
    ("load_recorded", "en"): (
        "📦 The office (Malika Menejer) loaded onto Damas 01A123BC:\n"
        "• Ko'tarish dastagi ×3\n• Qo'l nasosi ×2\nIs this right?"
    ),
    ("load_recorded", "uz"): (
        "📦 Ofis (Malika Menejer) Damas 01A123BC ga yukladi:\n" "• Ko'tarish dastagi ×3\n• Qo'l nasosi ×2\nTo'g'rimi?"
    ),
    ("load_recorded", "ru"): (
        "📦 Офис (Malika Menejer) загрузил в Damas 01A123BC:\n" "• Ko'tarish dastagi ×3\n• Qo'l nasosi ×2\nВсё верно?"
    ),
    ("count_recorded", "en"): (
        "🔎 The office (Malika Menejer) counted Damas 01A123BC at 19.11 12:00:\n"
        "• Ko'tarish dastagi: 5\n• Qo'l nasosi: 2 (on record 3)"
    ),
    ("count_recorded", "uz"): (
        "🔎 Ofis (Malika Menejer) 19.11 12:00 da Damas 01A123BC ni sanadi:\n"
        "• Ko'tarish dastagi: 5\n• Qo'l nasosi: 2 (qaydda 3)"
    ),
    ("count_recorded", "ru"): (
        "🔎 Офис (Malika Menejer) пересчитал Damas 01A123BC в 19.11 12:00:\n"
        "• Ko'tarish dastagi: 5\n• Qo'l nasosi: 2 (по записи 3)"
    ),
    ("handover_count", "en"): "🔎 Bobur counted Damas when taking it over:\n• Qo'l nasosi: 2 (on record 3)",
    ("handover_count", "uz"): "🔎 Bobur Damas ni qabul qilishda sanadi:\n• Qo'l nasosi: 2 (qaydda 3)",
    ("handover_count", "ru"): "🔎 Bobur пересчитал Damas при приёме:\n• Qo'l nasosi: 2 (по записи 3)",
    ("handover_result", "en"): (
        "🔎 You counted Damas, taking it over from Aziz:\n• Qo'l nasosi: 2 (on record 3)\nSent to Aziz to confirm."
    ),
    ("handover_result", "uz"): (
        "🔎 Siz Damas ni Aziz dan qabul qilib sanadingiz:\n• Qo'l nasosi: 2 (qaydda 3)\n"
        "Aziz ga tasdiqlash uchun yuborildi."
    ),
    ("handover_result", "ru"): (
        "🔎 Вы пересчитали Damas, принимая её от Aziz:\n• Qo'l nasosi: 2 (по записи 3)\n"
        "Отправлено Aziz на подтверждение."
    ),
    ("case_opened", "en"): "⚠️ Van count short · Damas\nQo'l nasosi: 1 · 19.11\nPlease write what happened.",
    ("case_opened", "uz"): (
        "⚠️ Mashinada kam chiqdi · Damas\nQo'l nasosi: 1 ta · 19.11\nNima bo'lganini izoh bilan yozing."
    ),
    ("case_opened", "ru"): "⚠️ Недостача в машине · Damas\nQo'l nasosi: 1 шт. · 19.11\nНапишите, что произошло.",
    ("case_decided", "en"): (
        "📋 Decision: Charged to the driver\nVan count short · Damas\nQo'l nasosi: 1\n" "Recorded charge: 60,000 UZS"
    ),
    ("case_decided", "uz"): (
        "📋 Qaror: Haydovchiga hisoblandi\nMashinada kam chiqdi · Damas\nQo'l nasosi: 1 ta\n"
        "Hisoblangan summa: 60,000 som"
    ),
    ("case_decided", "ru"): (
        "📋 Решение: Начислено водителю\nНедостача в машине · Damas\nQo'l nasosi: 1 шт.\n"
        "Начисленная сумма: 60,000 сум"
    ),
    ("transfer_incoming", "en"): "Aziz is giving you 🚚 van stock: Qo'l nasosi. How many did you get?",
    ("transfer_incoming", "uz"): "Aziz sizga 🚚 tovar bermoqda: Qo'l nasosi. Nechta oldingiz?",
    ("transfer_incoming", "ru"): "Aziz передаёт вам 🚚 товар: Qo'l nasosi. Сколько вы получили?",
    ("transfer_outcome", "en"): (
        "⚠️ Bobur counted a different number of the 🚚 van stock from Aziz (Damas → Labo). "
        "The office will check the difference:\n• Qo'l nasosi: sent 2, counted 1"
    ),
    ("transfer_outcome", "uz"): (
        "⚠️ Bobur Aziz bergan 🚚 tovarni boshqa son bilan qabul qildi (Damas → Labo). Farqni ofis tekshiradi:\n"
        "• Qo'l nasosi: berildi 2, sanaldi 1"
    ),
    ("transfer_outcome", "ru"): (
        "⚠️ Bobur насчитал другое количество 🚚 товара от Aziz (Damas → Labo). Разницу проверит офис:\n"
        "• Qo'l nasosi: передано 2, пересчитано 1"
    ),
    ("transfer_reminder", "en"): (
        "⏰ Aziz gave you 🚚 van stock at 19.11 12:00 and it still waits for your count: Qo'l nasosi. "
        "How many did you get?"
    ),
    ("transfer_reminder", "uz"): (
        "⏰ Aziz 19.11 12:00 da bergan 🚚 tovarga hali javob bermadingiz: Qo'l nasosi. Nechta oldingiz?"
    ),
    ("count_closed", "en"): "The office closed the count of Damas. You no longer need to answer it.",
    ("count_closed", "uz"): "Ofis Damas sanog'ini yopdi. Endi unga javob berishingiz shart emas.",
    ("count_closed", "ru"): "Офис закрыл пересчёт Damas. Отвечать на него больше не нужно.",
    ("transfer_reminder", "ru"): (
        "⏰ Aziz передал вам 🚚 товар в 19.11 12:00, а вы ещё не ответили: Qo'l nasosi. Сколько вы получили?"
    ),
}


# --------------------------------------------------------------------------- #
# The door
# --------------------------------------------------------------------------- #


def body_for(event, payload, telegram_id=A_TG, event_id=None) -> dict:
    """The body `staff_tasks._push_driver_event` posts for `push_stock_event`."""
    return {
        "telegram_id": telegram_id,
        "event": event,
        "payload": payload,
        "event_id": event_id or f"stock-event:{event}:{json.dumps(payload, sort_keys=True)}",
    }


def _sign(raw: bytes) -> str:
    return hmac.new(SECRET.encode("utf-8"), raw, hashlib.sha256).hexdigest()


@pytest.fixture(autouse=True)
def _webhook_secret(monkeypatch):
    monkeypatch.setattr(staff_config.security, "webhook_secret", SECRET)


def copy_table() -> dict:
    """The van-stock copy in every language, as the seed curates it, over the operator journey's menu table."""
    return _translation_table(
        {(language, key): _SEED._curated_value(key, language) for key in COPY_KEYS for language in LANGUAGES}
    )


@asynccontextmanager
async def stock_door(monkeypatch, harness=None, *, language="en"):
    """The real webhook server over the staff bot's real `Application` (a fresh driver's bot unless one is given)."""
    if harness is None:
        harness = await build_staff(
            monkeypatch, roles=["delivery_driver"], language=language, translations=copy_table()
        )
    server = StaffWebhookServer()
    redis = _FakeRedis()

    async def _connect():
        server._redis, server._redis_connected = redis, True

    monkeypatch.setattr(server, "_init_redis", _connect)
    server.set_application(harness.application)
    await server.setup()
    async with test_utils.TestClient(test_utils.TestServer(server.app)) as http:
        yield SimpleNamespace(harness=harness, client=http, redis=redis)


async def post(door, body, *, signature=None) -> int:
    raw = json.dumps(body).encode("utf-8")
    response = await door.client.post(
        ROUTE,
        data=raw,
        headers={"Content-Type": "application/json", "X-Bot-Webhook-Signature": signature or _sign(raw)},
    )
    return response.status


def _sent(door):
    return door.harness.telegram.of("sendMessage")


def _buttons(call):
    return [
        (button["text"], button["callback_data"])
        for row in call.reply_markup.get("inline_keyboard", [])
        for button in row
    ]


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("event", STOCK_EVENTS)
async def test_each_event_renders_its_text(monkeypatch, world, event, language):
    payload = SCENARIOS[event](world)

    async with stock_door(monkeypatch, language=language) as door:
        assert await post(door, body_for(event, payload)) == 200

    assert [call.text for call in _sent(door)] == [EXPECTED[(event, language)]]
    assert [call.params.get("parse_mode") for call in _sent(door)] == ["HTML"]


async def test_a_load_and_a_count_carry_their_answer_buttons(monkeypatch, world):
    load_payload = a_load(world)
    count_payload = pushed(world, "count_recorded")

    async with stock_door(monkeypatch, language="uz") as door:
        assert await post(door, body_for("load_recorded", load_payload)) == 200
        assert await post(door, body_for("count_recorded", count_payload)) == 200

    load_call, count_call = _sent(door)
    load_id, count_id = load_payload["load_id"], count_payload["count_id"]
    assert _buttons(load_call) == [
        ("✅ To'g'ri", f"stock_load_ok_{load_id}"),
        ("❌ Noto'g'ri", f"stock_load_bad_{load_id}"),
    ]
    assert _buttons(count_call) == [
        ("✅ Roziman", f"stock_count_ok_{count_id}"),
        ("❌ Rozi emasman", f"stock_count_bad_{count_id}"),
    ]
    # A count where everything matches names no record figure.
    assert count_call.text == (
        "🔎 Ofis (Malika Menejer) 19.11 12:00 da Damas 01A123BC ni sanadi:\n• Ko'tarish dastagi: 0\n• Qo'l nasosi: 0"
    )


async def test_the_handover_count_is_answered_on_its_count_and_its_result_has_no_buttons(monkeypatch, world):
    told = a_handover(world)

    async with stock_door(monkeypatch, language="uz") as door:
        assert await post(door, body_for("handover_count", told.to_outgoing)) == 200
        assert await post(door, body_for("handover_result", told.to_incoming, telegram_id=B_TG)) == 200

    to_outgoing, to_incoming = _sent(door)
    assert _buttons(to_outgoing) == [
        ("✅ Roziman", f"stock_count_ok_{told.count_id}"),
        ("❌ Rozi emasman", f"stock_count_bad_{told.count_id}"),
    ]
    assert _buttons(to_incoming) == []


async def test_a_case_asks_for_an_explanation_and_a_decision_has_no_buttons(monkeypatch, world):
    told = a_short_count(world)

    async with stock_door(monkeypatch, language="uz") as door:
        assert await post(door, body_for("case_opened", told.opened)) == 200
        assert await post(door, body_for("case_decided", told.decided)) == 200

    opened, decided = _sent(door)
    assert _buttons(opened) == [("✍️ Izoh yozish", f"stock_case_explain_{told.case_id}")]
    assert _buttons(decided) == []


async def test_a_disputed_load_asks_once_for_every_product(monkeypatch, world):
    payload = a_disputed_load(world)
    first = StockCase.query.order_by(StockCase.id).first().id

    async with stock_door(monkeypatch, language="uz") as door:
        assert await post(door, body_for("case_opened", payload)) == 200

    [call] = _sent(door)
    assert call.text == (
        "⚠️ Yuklama bo'yicha e'tiroz · Damas\n"
        "• Ko'tarish dastagi ×3\n"
        "• Qo'l nasosi ×2\n"
        "19.11\n"
        "Nima bo'lganini yozing — bitta izoh butun yuk uchun."
    )
    assert _buttons(call) == [("✍️ Izoh yozish", f"stock_case_explain_{first}")]


@pytest.mark.parametrize(
    "scenario, expected",
    [
        (a_return, "📤 Ofis (Malika Menejer) Damas 01A123BC dan oldi:\n• Qo'l nasosi ×1\nTo'g'rimi?"),
        (
            lambda w: a_correction(w).load,
            "🛠 Ofis (Admin User) tuzatish bilan Damas 01A123BC ga qo'shdi:\n• Qo'l nasosi ×1\nTo'g'rimi?",
        ),
    ],
    ids=["return", "correction"],
)
async def test_a_return_and_a_correction_have_their_own_first_line(monkeypatch, world, scenario, expected):
    payload = scenario(world)

    async with stock_door(monkeypatch, language="uz") as door:
        assert await post(door, body_for("load_recorded", payload)) == 200

    [call] = _sent(door)
    assert call.text == expected
    load_id = payload["load_id"]
    assert _buttons(call) == [("✅ To'g'ri", f"stock_load_ok_{load_id}"), ("❌ Noto'g'ri", f"stock_load_bad_{load_id}")]


async def test_a_decision_without_a_charge_names_its_decision_only(monkeypatch, world):
    payload = a_correction(world).decided

    async with stock_door(monkeypatch, language="uz") as door:
        assert await post(door, body_for("case_decided", payload)) == 200

    assert [call.text for call in _sent(door)] == [
        "📋 Qaror: Yuklama qayd qilinmagan edi\nMashinada ortiqcha chiqdi · Damas\nQo'l nasosi: 1 ta"
    ]


async def test_a_write_off_names_the_reason_the_office_picked(monkeypatch, world):
    trip_on_van(world.db, world.aziz, world.van)
    put_on_van(world.db, world.van, world.pump, 3)
    count_id = _counted(world, [(world.pump, 2)])
    _agree(world, world.aziz, count_id)
    case = StockCase.query.filter_by(count_id=count_id).one()
    _ok(decide(world.client, world.admin, case.id, "write_off", reason="damaged"), 200)
    payload = pushed(world, "case_decided")

    async with stock_door(monkeypatch, language="uz") as door:
        assert await post(door, body_for("case_decided", payload)) == 200

    assert [call.text for call in _sent(door)] == [
        "📋 Qaror: Hisobdan chiqarildi\nMashinada kam chiqdi · Damas\nQo'l nasosi: 1 ta\nSabab: shikastlangan"
    ]


@pytest.mark.parametrize(
    "answer, expected",
    [
        (
            "received",
            "✅ Bobur Aziz bergan 🚚 tovarni qabul qildi (Damas → Labo):\n• Qo'l nasosi: berildi 2, sanaldi 2",
        ),
        ("rejected", "❌ Bobur Aziz bergan 🚚 tovarni olmadi. Tovar Damas ga qaytdi:\n• Qo'l nasosi: berildi 2"),
        (
            "cancelled",
            "↩️ Aziz Bobur ga 🚚 tovar berishni bekor qildi. Tovar Damas ga qaytdi:\n• Qo'l nasosi: berildi 2",
        ),
    ],
)
async def test_each_transfer_outcome_has_its_own_first_line(monkeypatch, world, answer, expected):
    payload = an_outcome(world, answer)

    async with stock_door(monkeypatch, language="uz") as door:
        assert await post(door, body_for("transfer_outcome", payload)) == 200

    assert [call.text for call in _sent(door)] == [expected]


OFFICE_CANCELLED = {
    "en": "↩️ The office cancelled the 🚚 van stock transfer from Aziz to Bobur. It is back on Damas:\n"
    "• Qo'l nasosi: sent 2",
    "uz": "↩️ Ofis Aziz dan Bobur ga 🚚 tovar o'tkazmasini bekor qildi. Tovar Damas ga qaytdi:\n"
    "• Qo'l nasosi: berildi 2",
    "ru": "↩️ Офис отменил передачу 🚚 товара от Aziz для Bobur. Он вернулся в Damas:\n• Qo'l nasosi: передано 2",
}
SENDER_CANCELLED = {
    "en": "↩️ Aziz cancelled the 🚚 van stock transfer to Bobur. It is back on Damas:\n• Qo'l nasosi: sent 2",
    "uz": "↩️ Aziz Bobur ga 🚚 tovar berishni bekor qildi. Tovar Damas ga qaytdi:\n• Qo'l nasosi: berildi 2",
    "ru": "↩️ Aziz отменил передачу 🚚 товара для Bobur. Он вернулся в Damas:\n• Qo'l nasosi: передано 2",
}


@pytest.mark.parametrize("language", LANGUAGES)
async def test_an_office_cancel_tells_both_drivers_that_the_office_cancelled(monkeypatch, world, language):
    payload = an_office_cancel(world)
    assert (payload["status"], payload["cancelled_by_office"]) == ("cancelled", True)

    async with stock_door(monkeypatch, language=language) as door:
        for telegram_id in (A_TG, B_TG):
            body = body_for("transfer_outcome", payload, telegram_id=telegram_id, event_id=f"to-{telegram_id}")
            assert await post(door, body) == 200

    assert [(call.params["chat_id"], call.text) for call in _sent(door)] == [
        (A_TG, OFFICE_CANCELLED[language]),
        (B_TG, OFFICE_CANCELLED[language]),
    ]


@pytest.mark.parametrize("language", LANGUAGES)
async def test_a_drivers_own_cancel_and_a_payload_without_the_key_name_the_sender(monkeypatch, world, language):
    payload = an_outcome(world, "cancelled")
    assert payload["cancelled_by_office"] is False
    # A push published before the key existed.
    older = {key: value for key, value in payload.items() if key != "cancelled_by_office"}

    async with stock_door(monkeypatch, language=language) as door:
        assert await post(door, body_for("transfer_outcome", payload)) == 200
        assert await post(door, body_for("transfer_outcome", older)) == 200

    assert [call.text for call in _sent(door)] == [SENDER_CANCELLED[language]] * 2


def test_the_office_cancel_text_is_required_by_health():
    """`/health` is red until the row is seeded, as for the family's other texts."""
    assert "staff.stock.transfer_status.cancelled_by_office" in Translation().get_required_staff_keys()


async def test_the_sender_is_reminded_in_his_own_words(monkeypatch, world):
    payload = a_reminder(world, telegram_id=A_TG)

    async with stock_door(monkeypatch, language="uz") as door:
        assert await post(door, body_for("transfer_reminder", payload)) == 200

    assert [call.text for call in _sent(door)] == [
        "⏰ Bobur siz 19.11 12:00 da bergan 🚚 tovarga hali javob bermadi: Qo'l nasosi. "
        "Javob bergunicha tovar yo'lda turadi."
    ]


async def test_an_unknown_event_is_400(monkeypatch, world):
    payload = a_matching_count(world)

    async with stock_door(monkeypatch) as door:
        assert await post(door, body_for("count_recorded", payload) | {"event": "count_deleted"}) == 400
        assert await post(door, body_for("count_recorded", payload) | {"telegram_id": None}) == 400

    assert _sent(door) == []
    assert door.redis.store == {}


@pytest.mark.parametrize("event, scenario", [("count_recorded", a_matching_count), ("count_closed", a_closed_count)])
async def test_a_repeated_event_id_is_sent_once(monkeypatch, world, event, scenario):
    payload = scenario(world)

    async with stock_door(monkeypatch) as door:
        assert await post(door, body_for(event, payload, event_id="stock-event:1")) == 200
        assert await post(door, body_for(event, payload, event_id="stock-event:1")) == 200

    assert len(_sent(door)) == 1


async def test_a_closed_count_has_no_buttons(monkeypatch, world):
    """Nothing is left to answer: the count's own ✅ / ❌ are stale now."""
    payload = a_closed_count(world)

    async with stock_door(monkeypatch, language="uz") as door:
        assert await post(door, body_for("count_closed", payload)) == 200

    assert [_buttons(call) for call in _sent(door)] == [[]]


def test_the_count_closed_text_is_required_by_health():
    """`/health` is red until the row is seeded, as for the other van-stock pushes."""
    assert "staff.stock.count_closed" in Translation().get_required_staff_keys()


async def test_a_bad_signature_is_401(monkeypatch, world):
    payload = a_matching_count(world)

    async with stock_door(monkeypatch) as door:
        assert await post(door, body_for("count_recorded", payload), signature="0" * 64) == 401

    assert _sent(door) == []


async def test_a_failed_send_frees_the_event_for_the_retry(monkeypatch, world):
    payload = a_matching_count(world)
    body = body_for("count_recorded", payload, event_id="stock-event:7")

    async with stock_door(monkeypatch) as door:
        door.harness.telegram.fail("sendMessage", "Internal Server Error", status=500)
        assert await post(door, body) == 502
        door.harness.telegram.clear_failures()
        assert await post(door, body) == 200

    assert [call.refused is None for call in _sent(door)] == [False, True]


async def test_the_door_is_rate_limited(monkeypatch, world):
    payload = a_matching_count(world)
    # Frozen clock: no token refills between posts, so the burst of 60 is exact.
    monkeypatch.setattr(webhook_module, "time", SimpleNamespace(monotonic=lambda: 1000.0))

    async with stock_door(monkeypatch) as door:
        statuses = [
            await post(door, body_for("count_recorded", payload, event_id=f"stock-event:{n}")) for n in range(61)
        ]

    assert statuses == [200] * 60 + [429]
