"""The new-order push and the 📦 New orders pool draw Accept only where the backend would take it (spec 2026-11-25
§16.5, button audit B-14…B-19), driven through the real dispatcher.

The backend publishes each driver's accept refusal: `accept_block_codes` per recipient on the push, `accept_block_code`
per pool row, and `joinable` beside them. A driver with no trip gets ▶️ Open trip (🤝 Join only when a trip is open to
join) instead of Accept; a COD-blocked driver reads why and gets no Accept. Once one driver takes the order, every other
copy of the push turns into "already taken". 🛠️ Mark preparing follows the published `can_mark_preparing` in both
pools, and the pool's Accept takes one tap, like the push's. The push is posted, signed, to the real webhook server,
whose bot is the harness's; the backend answers are the recorded fixtures (`tests/fixtures/button_rules/`), and the
copy is the seed's uz table.
"""

from __future__ import annotations

import hashlib
import hmac
import json

import pytest

from shared.redis_keyspace import KEYSPACE_TIERS, RedisKeyspace, RedisUsageTier
from staff_bot.i18n import i18n
from staff_bot.utils import new_order_pushes
from staff_bot.webhook_server import StaffWebhookServer
from tests.staff_bot.conftest import button_fixture
from tests.staff_bot.ptb_harness import DEFAULT_DRIVER_TELEGRAM_ID, staff_backend_failure
from tests.staff_bot.test_staff_delivery_journey_dispatcher import (
    DELIVERY_KEYS,
    POOL,
    SESSION_CURRENT,
    accept_endpoint,
    active_row,
    backend_calls,
    build_driver,
    capture_errors,
    copy_for,
    sign_in,
    status_endpoint,
    status_writes,
    translation_table,
)
from tests.staff_bot.test_staff_menu_routing_journey import build_staff

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

LANGUAGE = "uz"
# The copy these screens draw beyond the journey file's table, production's own wording.
EXTRA_KEYS = (
    "staff.notification.new_order",
    "staff.delivery.push_needs_trip",
    "staff.error.api.driver_cod_blocked",
    "staff.delivery.mark_preparing",
    "staff.delivery.items",
    "staff.operator.pool_title",
    "staff.error.api.preparing_not_claimable",
    "staff.delivery.already_taken_order",
    "staff.delivery.push_needs_trip_open",
    "staff.delivery.pool_needs_trip",
    "staff.delivery.pool_needs_trip_open",
    "staff.bottles.session_required_to_accept_open",
)

# Served under the bare key, over the journey file's en table: the seed's uz copy for every key these screens draw.
UZ_COPY = {key: copy_for(key, LANGUAGE) for key in DELIVERY_KEYS + EXTRA_KEYS}


def uz(key: str) -> str:
    """The seed's uz copy (menu labels are served per language by the journey table)."""
    return copy_for(key, LANGUAGE)


WEBHOOK_SECRET = "test-webhook-secret"
OTHER_DRIVER = 900000002

# The buttons, by the callback each one sends.
OPEN_TRIP, JOIN, NEW_ORDERS = "bottles_start_session", "bottles_join_session", "staff_new_orders_unified"
ACCEPT, DECLINE, VIEW = "staff_confirm_accept_1", "staff_decline_suggestion_1", "staff_view_order_1"
BACK_TO_POOL = "staff_new_orders"
ACTIVE_DELIVERIES = "staff_active_deliveries"

# `new_order_push_body`'s order, as `_format_new_order_message` draws it in uz.
PUSH_TEXT = "\n".join([
    f"🆕 {uz('staff.notification.new_order')}",
    "",
    "📦 #ORD-0001",
    "👤 Test User",
    "📍 1 Test St, Tashkent",
    f"💰 30,000 {uz('staff.currency.uzs')} ({uz('staff.delivery.payment.cash')})",
    "📝 19 litrlik suv × 2",
])
# The trip line names only the remedies drawn under it: Join only when a trip is open to join (B-18), and the pool
# header speaks of the pool's orders, not "this order".
NEEDS_TRIP = f"⚠️ {uz('staff.delivery.push_needs_trip')}"
NEEDS_TRIP_OPEN = f"⚠️ {uz('staff.delivery.push_needs_trip_open')}"
POOL_NEEDS_TRIP = f"⚠️ {uz('staff.delivery.pool_needs_trip')}"
POOL_NEEDS_TRIP_OPEN = f"⚠️ {uz('staff.delivery.pool_needs_trip_open')}"
COD_BLOCKED = f"⚠️ {uz('staff.error.api.driver_cod_blocked')}"
# The retracted copy keeps which order it was (B-15): `new_order_push_body`'s order number.
TAKEN = f"❌ {uz('staff.delivery.already_taken_order').format(order_number='ORD-0001')}"


class RecordingRedis:
    """The hash commands `new_order_pushes` sends, kept in memory with each key's TTL; every pipeline is recorded
    as `(transaction, [command name, ...])` in the order it ran."""

    def __init__(self):
        self.hashes: dict[str, dict[str, str]] = {}
        self.ttls: dict[str, int] = {}
        self.pipelines: list[tuple[bool, list[str]]] = []

    def pipeline(self, transaction=True):
        return RecordingPipeline(self, transaction)

    async def hset(self, key, mapping):
        self.hashes.setdefault(key, {}).update({str(k): str(v) for k, v in mapping.items()})

    async def hget(self, key, field):
        return self.hashes.get(key, {}).get(field)

    async def expire(self, key, seconds):
        self.ttls[key] = seconds

    async def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    async def delete(self, key):
        self.hashes.pop(key, None)
        self.ttls.pop(key, None)

    async def hdel(self, key, *fields):
        for field in fields:
            self.hashes.get(key, {}).pop(field, None)


class RecordingPipeline:
    """`redis.asyncio`'s pipeline: commands queue synchronously and run together on `execute()`."""

    def __init__(self, redis: RecordingRedis, transaction: bool):
        self.redis, self.transaction, self.commands = redis, transaction, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __getattr__(self, name):
        def queue(*args, **kwargs):
            self.commands.append((name, args, kwargs))
            return self

        return queue

    async def execute(self):
        self.redis.pipelines.append((self.transaction, [name for name, _args, _kwargs in self.commands]))
        return [await getattr(self.redis, name)(*args, **kwargs) for name, args, kwargs in self.commands]


class SignedRequest:
    """`POST /internal/new-order` as the backend sends it: the JSON body, signed with the webhook secret."""

    path = "/internal/new-order"

    def __init__(self, body: dict):
        self._raw = json.dumps(body).encode("utf-8")
        self.headers = {
            "X-Bot-Webhook-Signature": hmac.new(WEBHOOK_SECRET.encode(), self._raw, hashlib.sha256).hexdigest()
        }

    async def read(self):
        return self._raw

    async def json(self):
        return json.loads(self._raw)


async def _uzbek(_telegram_id):
    return LANGUAGE


@pytest.fixture
def pushes(monkeypatch):
    """The push ledger's Redis, recorded; the webhook secret the request is signed with; every recipient reads uz."""
    redis = RecordingRedis()
    monkeypatch.setattr("staff_bot.utils.new_order_pushes._redis", redis)
    monkeypatch.setattr("staff_bot.webhook_server.config.security.webhook_secret", WEBHOOK_SECRET)
    monkeypatch.setattr(i18n, "get_user_language", _uzbek)
    return redis


async def uz_driver(monkeypatch):
    """A uz driver's bot, the seed's uz copy served for every key these screens draw."""
    return await build_driver(monkeypatch, language=LANGUAGE, translations=UZ_COPY)


async def driver_bot(monkeypatch):
    harness = await uz_driver(monkeypatch)
    driver, _labels = await sign_in(harness)
    return harness, driver


def push_body(codes: dict, *, joinable: bool = True) -> dict:
    """The recorded push, sent to the drivers in `codes` (telegram id -> accept_block_code)."""
    body = button_fixture("new_order_push_body")["response"]
    body["delivery_person_telegram_ids"] = [str(tid) for tid in codes]
    body["accept_block_codes"] = {str(tid): code for tid, code in codes.items()}
    body["joinable"] = joinable
    return body


async def post_push(harness, body: dict):
    server = StaffWebhookServer()
    server.set_application(harness.application)
    response = await server.new_order_handler(SignedRequest(body))
    assert response.status == 200, response.text
    return {int(call.params["chat_id"]): call for call in harness.telegram.of("sendMessage")}


def pool_answer(name: str, **row_fields) -> dict:
    """A recorded pool page; `row_fields` replace fields of its one row."""
    answer = button_fixture(name)["response"]
    answer["items"][0].update(row_fields)
    return answer


def serve_pool(harness, answer: dict):
    """GET /delivery/pool (the page and a row's detail alike) answers `answer`."""
    harness.backend.route("GET", POOL, lambda _call: answer)


async def open_pool(harness, driver):
    """📦 New orders, as the driver's main menu and the push both open it."""
    harness.telegram.reset()
    await harness.send(driver.tap(NEW_ORDERS))
    header, *cards = harness.telegram.shown
    return header, cards


# ---------------------------------------------------------------------------
# B-14: the push per recipient
# ---------------------------------------------------------------------------


async def test_a_driver_without_a_trip_gets_the_remedy_not_accept(monkeypatch, pushes):
    """`new_order_push_body` as recorded: 900000001 has no trip (`BOTTLE_SESSION_REQUIRED`), 900000002 nothing blocks.
    The first reads why, with ▶️ Open trip, 🤝 Join (a trip is open to join) and 📦 New orders; the second keeps
    today's Accept / Cancel."""
    harness = await uz_driver(monkeypatch)

    sent = await post_push(harness, button_fixture("new_order_push_body")["response"])

    assert set(sent) == {900000001, 900000002}
    blocked, free = sent[900000001], sent[900000002]
    assert blocked.text == f"{PUSH_TEXT}\n\n{NEEDS_TRIP}"
    assert blocked.callback_data() == [OPEN_TRIP, JOIN, NEW_ORDERS]
    assert blocked.button_labels() == [
        uz("staff.bottles.start_session"),
        uz("staff.bottles.join_session"),
        f"📦 {uz('staff.menu.new_orders')}",
    ]
    assert free.text == PUSH_TEXT
    assert free.callback_data() == [ACCEPT, DECLINE]
    assert free.button_labels() == [f"✅ {uz('staff.delivery.accept')}", f"❌ {uz('staff.cancel')}"]


async def test_a_cod_blocked_driver_gets_the_reason(monkeypatch, pushes):
    """A cash order pushed to a driver blocked from cash orders: the reason under the order, and no Accept."""
    harness = await uz_driver(monkeypatch)

    sent = await post_push(harness, push_body({OTHER_DRIVER: "STAFF_DRIVER_COD_BLOCKED"}, joinable=False))

    assert sent[OTHER_DRIVER].text == f"{PUSH_TEXT}\n\n{COD_BLOCKED}"
    assert sent[OTHER_DRIVER].callback_data() == []


# ---------------------------------------------------------------------------
# B-15: the other copies turn to "already taken"
# ---------------------------------------------------------------------------


async def test_the_other_pushes_turn_to_already_taken(monkeypatch, pushes):
    """Two drivers get the push; the signed-in one accepts from theirs. Each copy is recorded as it is sent, with the
    key's 24 h TTL in the same transaction. The other's copy becomes "already taken", still naming the order, with no
    buttons; the ledger keeps only who took it, so a copy recorded later is taken back too."""
    harness, driver = await driver_bot(monkeypatch)
    harness.desk.serve(1)
    key = RedisKeyspace.staff_bot_new_order_pushes(1)

    await post_push(harness, push_body({DEFAULT_DRIVER_TELEGRAM_ID: None, OTHER_DRIVER: None}))

    ledger = pushes.hashes[key]
    assert set(ledger) == {str(DEFAULT_DRIVER_TELEGRAM_ID), str(OTHER_DRIVER), "order_number"}
    assert ledger["order_number"] == "ORD-0001"
    assert pushes.ttls[key] == 24 * 60 * 60
    assert pushes.pipelines == [(True, ["hset", "expire", "hget"])] * 2
    assert KEYSPACE_TIERS["staff_bot_new_order_pushes"] is RedisUsageTier.TIER_CACHE
    assert key == "staff_bot:new_order_pushes:1"

    harness.telegram.reset()
    await harness.send(driver.tap(ACCEPT, message_id=int(ledger[str(DEFAULT_DRIVER_TELEGRAM_ID)])))

    assert len(backend_calls(harness, "POST", accept_endpoint(1))) == 1
    edits = {int(call.params["chat_id"]): call for call in harness.telegram.of("editMessageText")}
    assert edits[DEFAULT_DRIVER_TELEGRAM_ID].text == f"✅ {uz('staff.delivery.accepted_success')}"
    assert edits[OTHER_DRIVER].text == TAKEN
    assert int(edits[OTHER_DRIVER].params["message_id"]) == int(ledger[str(OTHER_DRIVER)])
    assert edits[OTHER_DRIVER].callback_data() == []
    assert pushes.hashes[key] == {"taken_by": str(DEFAULT_DRIVER_TELEGRAM_ID)}
    assert pushes.ttls[key] == 24 * 60 * 60
    assert pushes.pipelines[-1] == (True, ["hgetall", "delete", "hset", "expire"])


async def test_a_copy_sent_after_the_order_was_taken_is_taken_back_at_once(monkeypatch, pushes):
    """The order is accepted while the broadcast is still sending: the signed-in driver's copy lands first and they
    accept from it before the other driver's copy goes out. That later copy, of the same broadcast, is edited to
    "already taken" right after it lands, instead of keeping an Accept for 24 h."""
    harness, driver = await driver_bot(monkeypatch)
    harness.desk.serve(1)
    key = RedisKeyspace.staff_bot_new_order_pushes(1)
    real_remember = new_order_pushes.remember
    landed = {}

    async def accept_after_the_first_copy(bot, delivery_id, telegram_id, message_id, **kwargs):
        landed[int(telegram_id)] = int(message_id)
        await real_remember(bot, delivery_id, telegram_id, message_id, **kwargs)
        if int(telegram_id) == DEFAULT_DRIVER_TELEGRAM_ID:
            await harness.send(driver.tap(ACCEPT, message_id=int(message_id)))

    monkeypatch.setattr(new_order_pushes, "remember", accept_after_the_first_copy)

    sent = await post_push(harness, push_body({DEFAULT_DRIVER_TELEGRAM_ID: None, OTHER_DRIVER: None}))

    assert len(backend_calls(harness, "POST", accept_endpoint(1))) == 1
    edits = {int(call.params["chat_id"]): call for call in harness.telegram.of("editMessageText")}
    assert edits[DEFAULT_DRIVER_TELEGRAM_ID].text == f"✅ {uz('staff.delivery.accepted_success')}"
    # The copy just sent, as Telegram numbered it.
    assert int(edits[OTHER_DRIVER].params["message_id"]) == landed[OTHER_DRIVER]
    assert sent[OTHER_DRIVER].callback_data() == [ACCEPT, DECLINE]
    assert edits[OTHER_DRIVER].text == TAKEN
    assert edits[OTHER_DRIVER].callback_data() == []
    assert pushes.hashes[key]["taken_by"] == str(DEFAULT_DRIVER_TELEGRAM_ID)


async def test_a_later_broadcast_of_the_same_delivery_offers_accept_again(monkeypatch, pushes):
    """A driver accepted the order, which then came back to the pool (a failed delivery released on its new day, an
    accepted order rescheduled back into today's pool) and is broadcast again under the same delivery: who took it
    last time does not stop the new copies. Every new copy keeps a live Accept and none is edited; the new accept
    then takes the other copies back as usual."""
    harness, driver = await driver_bot(monkeypatch)
    harness.desk.serve(1)
    key = RedisKeyspace.staff_bot_new_order_pushes(1)
    await post_push(harness, push_body({DEFAULT_DRIVER_TELEGRAM_ID: None, OTHER_DRIVER: None}))
    mine = int(pushes.hashes[key][str(DEFAULT_DRIVER_TELEGRAM_ID)])
    await harness.send(driver.tap(ACCEPT, message_id=mine))
    assert pushes.hashes[key] == {"taken_by": str(DEFAULT_DRIVER_TELEGRAM_ID)}

    harness.telegram.reset()
    again = push_body({DEFAULT_DRIVER_TELEGRAM_ID: None, OTHER_DRIVER: None})
    again["event_id"] = "new_order:released-on-its-new-day"
    sent = await post_push(harness, again)

    assert harness.telegram.of("editMessageText") == []
    assert sent[DEFAULT_DRIVER_TELEGRAM_ID].callback_data() == [ACCEPT, DECLINE]
    assert sent[OTHER_DRIVER].callback_data() == [ACCEPT, DECLINE]
    ledger = pushes.hashes[key]
    assert set(ledger) == {str(DEFAULT_DRIVER_TELEGRAM_ID), str(OTHER_DRIVER), "order_number"}
    assert pushes.ttls[key] == 24 * 60 * 60

    harness.telegram.reset()
    await harness.send(driver.tap(ACCEPT, message_id=int(ledger[str(DEFAULT_DRIVER_TELEGRAM_ID)])))

    edits = {int(call.params["chat_id"]): call for call in harness.telegram.of("editMessageText")}
    assert edits[OTHER_DRIVER].text == TAKEN
    assert int(edits[OTHER_DRIVER].params["message_id"]) == int(ledger[str(OTHER_DRIVER)])


async def test_a_copy_that_cannot_be_edited_does_not_spoil_the_accept(monkeypatch, pushes):
    """The other driver deleted their copy: Telegram refuses the edit, the accept still reads as done, and the ledger
    still goes."""
    harness, driver = await driver_bot(monkeypatch)
    harness.desk.serve(1)
    await post_push(harness, push_body({DEFAULT_DRIVER_TELEGRAM_ID: None, OTHER_DRIVER: None}))
    mine = int(pushes.hashes[RedisKeyspace.staff_bot_new_order_pushes(1)][str(DEFAULT_DRIVER_TELEGRAM_ID)])
    errors = capture_errors(harness)

    harness.telegram.reset()
    harness.telegram.failures["editMessageText"] = lambda params: (
        (400, {"ok": False, "error_code": 400, "description": "Bad Request: message to edit not found"})
        if int(params["chat_id"]) == OTHER_DRIVER
        else (200, {"ok": True, "result": harness.telegram._message(params)})
    )
    await harness.send(driver.tap(ACCEPT, message_id=mine))

    assert not errors
    assert [int(call.params["chat_id"]) for call in harness.telegram.of("editMessageText")] == [
        DEFAULT_DRIVER_TELEGRAM_ID, OTHER_DRIVER,
    ]
    assert pushes.hashes[RedisKeyspace.staff_bot_new_order_pushes(1)] == {"taken_by": str(DEFAULT_DRIVER_TELEGRAM_ID)}


# ---------------------------------------------------------------------------
# B-16 / B-19: the pool
# ---------------------------------------------------------------------------


async def test_pool_rows_follow_their_block(monkeypatch):
    """`pool_page_driver_required`: the row has no Accept, and the header carries one ▶️ Open trip row (nothing to
    join). `pool_page_driver_cod_blocked`: the card says why and has no Accept. The detail follows the same row."""
    harness, driver = await driver_bot(monkeypatch)

    serve_pool(harness, pool_answer("pool_page_driver_required"))
    header, cards = await open_pool(harness, driver)
    assert header.text == (
        f"📦 <b>{uz('staff.delivery.pool_title')}</b>\n"
        + uz("staff.delivery.pool_count").format(count=1)
        + f"\n\n{POOL_NEEDS_TRIP_OPEN}"
    )
    assert header.callback_data() == [OPEN_TRIP]
    assert [card.callback_data() for card in cards] == [[VIEW]]

    await harness.send(driver.tap(VIEW))
    detail = harness.telegram.last_shown()
    assert detail.text.endswith(f"\n\n{NEEDS_TRIP_OPEN}")
    assert detail.callback_data() == [OPEN_TRIP, "staff_mark_preparing_1", BACK_TO_POOL]

    serve_pool(harness, pool_answer("pool_page_driver_cod_blocked"))
    header, cards = await open_pool(harness, driver)
    assert header.callback_data() == []
    assert cards[0].text.endswith(f"\n\n{COD_BLOCKED}")
    assert [card.callback_data() for card in cards] == [[VIEW]]

    await harness.send(driver.tap(VIEW))
    detail = harness.telegram.last_shown()
    assert detail.text.endswith(f"\n\n{COD_BLOCKED}")
    assert detail.callback_data() == ["staff_mark_preparing_1", BACK_TO_POOL]
    assert not backend_calls(harness, "POST", accept_endpoint(1))


async def test_the_pool_header_offers_join_when_a_trip_is_open_to_join(monkeypatch):
    """The same blocked page while a colleague's trip is open to join: the header says "open or join", for the pool's
    orders, above ▶️ Open trip and 🤝 Join; the detail says it of this order."""
    harness, driver = await driver_bot(monkeypatch)
    answer = pool_answer("pool_page_driver_required")
    answer["joinable"] = True
    serve_pool(harness, answer)

    header, _cards = await open_pool(harness, driver)
    assert header.text.endswith(f"\n\n{POOL_NEEDS_TRIP}")
    assert header.callback_data() == [OPEN_TRIP, JOIN]

    await harness.send(driver.tap(VIEW))
    detail = harness.telegram.last_shown()
    assert detail.text.endswith(f"\n\n{NEEDS_TRIP}")
    assert detail.callback_data() == [OPEN_TRIP, JOIN, "staff_mark_preparing_1", BACK_TO_POOL]


async def test_a_capacity_short_row_keeps_accept(monkeypatch):
    """A trip too short for the order is no `accept_block_code`: Accept stays, and the accept answers with the
    numbers (the race between drivers and loads is real)."""
    harness, driver = await driver_bot(monkeypatch)
    serve_pool(harness, pool_answer("pool_page_driver_required", accept_block_code=None))

    _header, cards = await open_pool(harness, driver)

    assert [card.callback_data() for card in cards] == [[VIEW, ACCEPT]]


async def test_pool_accept_takes_one_tap(monkeypatch):
    """B-19: the card's Accept is the claim itself (no confirm screen), one POST, like the push."""
    harness, driver = await driver_bot(monkeypatch)
    serve_pool(harness, pool_answer("pool_page_driver_required", accept_block_code=None))
    harness.desk.serve(1)
    _header, cards = await open_pool(harness, driver)

    harness.telegram.reset()
    await harness.send(driver.tap(cards[0].callback_data()[1]))

    assert len(backend_calls(harness, "POST", accept_endpoint(1))) == 1
    done = harness.telegram.last_shown()
    assert done.text == f"✅ {uz('staff.delivery.accepted_success')}"
    assert done.callback_data() == ["staff_active_deliveries"]
    assert uz("staff.delivery.confirm_accept") not in [call.text for call in harness.telegram.shown]


async def test_an_old_pool_card_still_asks_to_confirm(monkeypatch):
    """A card drawn before this change carries `staff_accept_order_<id>`: still registered, still the confirm."""
    harness, driver = await driver_bot(monkeypatch)

    await harness.send(driver.tap("staff_accept_order_1"))

    confirm = harness.telegram.last_shown()
    assert confirm.text == uz("staff.delivery.confirm_accept")
    assert confirm.callback_data() == [ACCEPT, BACK_TO_POOL]


# ---------------------------------------------------------------------------
# B-17: 🛠️ follows the published flag, in both pools
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("can_mark_preparing", [True, False])
async def test_preparing_follows_the_published_flag(monkeypatch, can_mark_preparing):
    """The row is confirmed and claimable either way; only `can_mark_preparing` decides 🛠️, for the driver and the
    operator alike."""
    preparing = ["staff_mark_preparing_1"] if can_mark_preparing else []
    harness, driver = await driver_bot(monkeypatch)
    serve_pool(harness, pool_answer(
        "pool_page_driver_required", accept_block_code=None, can_mark_preparing=can_mark_preparing,
    ))

    await harness.send(driver.tap(VIEW))

    assert harness.telegram.last_shown().callback_data() == [ACCEPT, *preparing, BACK_TO_POOL]

    operator_bot = await build_staff(
        monkeypatch, roles=["operator"],
        language=LANGUAGE, translations={**translation_table(), **UZ_COPY},
    )
    operator = operator_bot.updates()
    await operator_bot.send(operator.command("start"))
    serve_pool(operator_bot, pool_answer("pool_page_operator", can_mark_preparing=can_mark_preparing))

    await operator_bot.send(operator.tap("staff_op_view_order_1"))

    op_preparing = ["staff_op_mark_preparing_1"] if can_mark_preparing else []
    assert operator_bot.telegram.last_shown().callback_data() == [*op_preparing, "staff_op_new_orders"]


async def test_a_card_opened_after_the_order_moved_offers_neither_accept_nor_preparing(monkeypatch):
    """`pool_detail_driver_rescheduled`, as the backend answers the driver's 👀 View after dispatch moved the order
    to a later day: still `confirmed`, but `is_claimable` and `can_mark_preparing` are false, so the card offers only
    the way back (B-17). A stale 🛠️ tapped anyway is refused by the write with its own sentence."""
    harness, driver = await driver_bot(monkeypatch)
    serve_pool(harness, button_fixture("pool_detail_driver_rescheduled")["response"])

    await harness.send(driver.tap(VIEW))

    detail = harness.telegram.last_shown()
    assert "#ORD-0001" in detail.text
    assert detail.callback_data() == [BACK_TO_POOL]
    assert backend_calls(harness, "GET", POOL)[-1].params == {
        "delivery_id": 1, "include_assigned": True, "page": 1, "per_page": 1,
    }

    harness.backend.route("PUT", "/api/v1/staff/orders/1/preparing", lambda _call: staff_backend_failure(
        "A driver can only mark an order preparing while they can still accept it",
        status_code=400, error_code="STAFF_PREPARING_NOT_CLAIMABLE",
    ))
    harness.telegram.reset()
    await harness.send(driver.tap("staff_mark_preparing_1"))
    assert harness.telegram.last_shown().text == f"❌ {uz('staff.error.api.preparing_not_claimable')}"


@pytest.mark.parametrize(
    "row_fields, preparing",
    [
        ({"is_claimable": True, "status": "confirmed"}, ["staff_mark_preparing_1"]),
        ({"is_claimable": False, "status": "confirmed"}, []),
        ({"is_claimable": True, "status": "preparing"}, []),
    ],
    ids=["claimable-confirmed", "not-claimable", "already-preparing"],
)
async def test_a_row_without_the_preparing_flag_keeps_todays_button(monkeypatch, row_fields, preparing):
    """An older backend publishes no `can_mark_preparing`: the card draws today's 🛠️ (a claimable, confirmed order),
    not none at all (audit §0 rule 4)."""
    harness, driver = await driver_bot(monkeypatch)
    answer = pool_answer("pool_page_driver_required", accept_block_code=None, **row_fields)
    del answer["items"][0]["can_mark_preparing"]
    serve_pool(harness, answer)

    await harness.send(driver.tap(VIEW))

    accept = [ACCEPT] if row_fields["is_claimable"] else []
    assert harness.telegram.last_shown().callback_data() == [*accept, *preparing, BACK_TO_POOL]


@pytest.mark.parametrize(
    "status, preparing", [("confirmed", ["staff_op_mark_preparing_1"]), ("preparing", [])],
    ids=["confirmed", "already-preparing"],
)
async def test_an_operator_row_without_the_preparing_flag_keeps_todays_button(monkeypatch, status, preparing):
    """The operator's pool card on an older backend that publishes no `can_mark_preparing`: today's operator 🛠️ (a
    confirmed order), not none at all (audit §0 rule 4)."""
    operator_bot = await build_staff(
        monkeypatch, roles=["operator"],
        language=LANGUAGE, translations={**translation_table(), **UZ_COPY},
    )
    operator = operator_bot.updates()
    await operator_bot.send(operator.command("start"))
    answer = pool_answer("pool_page_operator", status=status)
    del answer["items"][0]["can_mark_preparing"]
    serve_pool(operator_bot, answer)

    await operator_bot.send(operator.tap("staff_op_view_order_1"))

    assert operator_bot.telegram.last_shown().callback_data() == [*preparing, "staff_op_new_orders"]


# ---------------------------------------------------------------------------
# B-18: 🤝 Join only when a trip is open to join
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "details, remedy",
    [({"joinable": False}, [OPEN_TRIP]), ({"joinable": True}, [OPEN_TRIP, JOIN]), (None, [OPEN_TRIP, JOIN])],
    ids=["nothing-joinable", "joinable", "field-missing"],
)
async def test_join_hides_when_nothing_is_joinable(monkeypatch, pushes, details, remedy):
    """Every remedy row reads `joinable`: the refused accept, a refused status step (the generic remedy), and the
    push. A missing field keeps today's Join."""
    harness, driver = await driver_bot(monkeypatch)
    required = staff_backend_failure(
        "A bottle session is required to accept this order. Please start your own session or join a colleague's.",
        status_code=400, error_code="BOTTLE_SESSION_REQUIRED", details=details,
    )
    harness.desk.serve(1, 1388)
    harness.desk.accept_outcomes[1] = required
    harness.backend.route(
        "GET", SESSION_CURRENT,
        lambda _call: staff_backend_failure(
            "No open bottle session found for this driver", status_code=404, error_code="BOTTLE_SESSION_NOT_FOUND"
        ),
    )

    await harness.send(driver.tap(ACCEPT))
    accept_refusal = harness.telegram.last_shown()
    accept_key = (
        "staff.bottles.session_required_to_accept" if JOIN in remedy
        else "staff.bottles.session_required_to_accept_open"
    )
    assert accept_refusal.text == f"⚠️ {uz(accept_key)}"
    assert accept_refusal.callback_data() == [*remedy, BACK_TO_POOL]

    harness.desk.active = [active_row(1388, "BS-1388", status="assigned")]
    harness.desk.status_outcomes[1388] = required
    await harness.send(driver.tap(ACTIVE_DELIVERIES))
    await harness.send(driver.tap("staff_view_active_1388"))
    harness.telegram.reset()
    await harness.send(driver.tap("staff_status_1388_picked_up"))
    assert harness.telegram.last_shown().callback_data() == remedy
    assert status_writes(harness) == [(status_endpoint(1388), {"status": "picked_up"})]

    if details is not None:
        harness.telegram.reset()
        sent = await post_push(
            harness, push_body({OTHER_DRIVER: "BOTTLE_SESSION_REQUIRED"}, joinable=details["joinable"]),
        )
        assert sent[OTHER_DRIVER].callback_data() == [*remedy, NEW_ORDERS]
        assert sent[OTHER_DRIVER].text.endswith(NEEDS_TRIP if JOIN in remedy else NEEDS_TRIP_OPEN)


# ---------------------------------------------------------------------------
# The journey
# ---------------------------------------------------------------------------


async def test_a_blocked_push_leads_to_a_pool_that_offers_accept_once_the_trip_is_open(monkeypatch, pushes):
    """The driver had no trip when the push came. He opens one, then taps 📦 New orders on the push: the pool reads
    again, the row is no longer blocked, and its Accept claims the order in one tap."""
    harness, driver = await driver_bot(monkeypatch)
    harness.desk.serve(1)
    sent = await post_push(harness, push_body({DEFAULT_DRIVER_TELEGRAM_ID: "BOTTLE_SESSION_REQUIRED"}))
    push = sent[DEFAULT_DRIVER_TELEGRAM_ID]
    assert ACCEPT not in push.callback_data()
    serve_pool(harness, pool_answer("pool_page_driver_required", accept_block_code=None))

    harness.telegram.reset()
    await harness.send(driver.tap(NEW_ORDERS))
    header, *cards = harness.telegram.shown
    assert header.callback_data() == []
    assert [card.callback_data() for card in cards] == [[VIEW, ACCEPT]]

    await harness.send(driver.tap(ACCEPT))

    assert len(backend_calls(harness, "POST", accept_endpoint(1))) == 1
    assert harness.telegram.last_shown().text == f"✅ {uz('staff.delivery.accepted_success')}"
