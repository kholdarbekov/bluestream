"""Every open flow of the customer bot survives a deploy (spec 2026-12-08 §1 and §2).

A restart here is the real thing, minus the process: harness A runs on a `RedisFlowPersistence` (real Redis, the
test DB, a namespace of its own), the customer gets half-way through a flow, and A is shut down — `shutdown()` is
what saves, as it is when `run_polling` stops on SIGTERM; `stop()` saves nothing. Harness B is built on a NEW
persistence over the same namespace, so it can only know what A wrote; it settles the restored flows as
production's `post_init` does, and the customer sends the next answer. The bot's own database lives outside the
bot, so B is given A's `database`; B's backend is a new fake, seeded again with the same routes A had.

Only the three harness seams are faked (Telegram, the backend, the bot's SQL); Redis is real.
"""

import logging
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import redis.asyncio as aioredis

import flow_conversation
from flow_conversation import FLOW_TIMERS_KEY, settle_restored_flows
from flow_persistence import RedisFlowPersistence
from handlers.conversation_states import (
    ADDRESS_BUILDING,
    ADDRESS_LOCATION,
    ADDRESS_REGION,
    ADDRESS_STREET,
    PHONE_VERIFY_NAME,
    PHONE_VERIFY_OTP,
    REGISTER_OTP,
)
from handlers.subscriptions import CONFIRM_SUBSCRIPTION, ITEM_SELECT_QUANTITY, SELECT_FREQUENCY, SELECT_PAYMENT

from shared.settings import get_setting
from tests.telegram_bot import test_change_phone_journey_dispatcher as change_phone
from tests.telegram_bot import test_checkout_journey_dispatcher as checkout
from tests.telegram_bot import test_manual_address_entry_journey as address_form
from tests.telegram_bot import test_registration_journey_dispatcher as registration
from tests.telegram_bot import test_subscription_flow_journeys as subscriptions
from tests.telegram_bot.ptb_harness import DEFAULT_CHAT_ID, DEFAULT_USER_ID, build_bot_harness
from tests.telegram_bot.test_registration_journey_dispatcher import make_bot  # noqa: F401  (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

KEY = (DEFAULT_CHAT_ID, DEFAULT_USER_ID)
FLOW_NAMES = (
    "registration", "phone_verification", "address_conversation",
    "subscription_creation", "item_management", "update_item",
)


@pytest.fixture
async def namespace():
    """A namespace of this test's own on the test Redis DB, emptied afterwards."""
    name = f"test-flows-{uuid.uuid4().hex}"
    yield name
    client = aioredis.from_url(os.environ["REDIS_URL"])
    try:
        keys = [key async for key in client.scan_iter(match=f"{name}:*")]
        if keys:
            await client.delete(*keys)
    finally:
        await client.aclose()


@pytest.fixture
def store(namespace):
    """A fresh `RedisFlowPersistence` over this test's namespace, as each new process would build one."""
    return lambda: RedisFlowPersistence(os.environ["REDIS_URL"], namespace=namespace)


async def restart(old, build, user):
    """Shut `old` down (that is what saves), start the next process with `build()`, and settle what it restored.

    `user` keeps its numbering (Telegram's update ids never restart) and is rebound to the new bot.
    """
    await old.application.shutdown()
    new = await build()
    user.bot = new.application.bot
    await settle_restored_flows(new.application)
    return new


def user_data(harness, user_id=DEFAULT_USER_ID):
    return harness.application.user_data.get(user_id, {})


def texts(harness):
    return [call.text for call in harness.telegram.shown if call.text]


def calls(harness, method, endpoint):
    return [call for call in harness.backend.calls if call.method == method and call.endpoint == endpoint]


# ---------------------------------------------------------------------------
# Each flow, restarted half-way
# ---------------------------------------------------------------------------


async def test_every_flow_is_persistent_when_the_bot_has_persistence(monkeypatch, store):
    harness = await build_bot_harness(monkeypatch, persistence=store())

    assert {name: harness.conversation(name).persistent for name in FLOW_NAMES} == dict.fromkeys(FLOW_NAMES, True)


async def initialize_production_bot(monkeypatch, database=None):
    """`WaterBusinessBot.initialize()` itself, with only its outside world stubbed; returns the Application it built.

    `database` is the bot's SQL seam (default: the harness's `FakeDatabase`)."""
    import bot as bot_module
    from login_safe_bot import LoginSafeBot
    from tests.telegram_bot.ptb_harness import FakeDatabase

    database = database or FakeDatabase()
    for method in ("connect", "execute", "fetchone", "fetchall", "fetchval"):
        monkeypatch.setattr(bot_module.db_manager, method, getattr(database, method))

    async def nothing(*_args, **_kwargs):
        return None

    async def me(self, *_args, **_kwargs):
        return type("Me", (), {"name": "@test_bot", "id": 424242})()

    async def connected(self):
        return False

    monkeypatch.setattr(bot_module.i18n, "load_translations", nothing)
    monkeypatch.setattr(bot_module.api_client, "start", nothing)
    monkeypatch.setattr(bot_module.webhook_server, "start", nothing)
    monkeypatch.setattr(bot_module.TokenManager, "connect", connected)
    monkeypatch.setattr(LoginSafeBot, "get_me", me)
    monkeypatch.setattr(bot_module.WaterBusinessBot, "_setup_bot_commands", nothing)

    water_bot = bot_module.WaterBusinessBot()
    await water_bot.initialize()
    return water_bot.application


async def test_production_bot_is_built_with_the_flow_persistence(monkeypatch):
    """The Application `initialize()` builds keeps the flows in Redis and settles them in `post_init` (before the
    updater fetches the backlog)."""
    import flow_persistence

    application = await initialize_production_bot(monkeypatch)

    assert isinstance(application.persistence, flow_persistence.RedisFlowPersistence)
    assert application.persistence.update_interval == 5
    assert application.persistence.store_data == flow_persistence.PersistenceInput(
        user_data=True, chat_data=False, bot_data=False, callback_data=False,
    )
    assert application.post_init is settle_restored_flows
    flows = {
        handler.name: handler.persistent
        for handlers in application.handlers.values() for handler in handlers
        if getattr(handler, "name", None) in FLOW_NAMES
    }
    assert flows == dict.fromkeys(FLOW_NAMES, True)


async def test_manual_address_form_survives_restart(monkeypatch, store):
    old = await address_form.build_address_bot(monkeypatch, persistence=store())
    user = old.updates()
    await address_form.walk_to_the_street_prompt(old, user)

    new = await restart(
        old, lambda: address_form.build_address_bot(monkeypatch, persistence=store(), database=old.database), user,
    )

    assert new.conversation_state("address_conversation") == ADDRESS_STREET
    draft = user_data(new)["temp_address_data"]
    assert (draft["region"], draft["district"]) == ("tashkent_city", address_form.DISTRICT_KEY)

    await new.send(user.text("Bunyodkor"))

    assert new.conversation_state("address_conversation") == ADDRESS_BUILDING
    assert new.telegram.last_shown().text == address_form.UZ["telegram.address.enter_building"]
    draft = user_data(new)["temp_address_data"]
    assert (draft["region"], draft["district"], draft["street_address"]) == (
        "tashkent_city", address_form.DISTRICT_KEY, "Bunyodkor",
    )


async def test_registration_survives_restart(make_bot, store):  # noqa: F811
    old = await make_bot(persistence=store())
    user = old.updates()
    assert await registration.reach_register_otp_step(old, user) == REGISTER_OTP

    new = await restart(old, lambda: make_bot(row=old.database.row, persistence=store()), user)
    assert new.conversation_state("registration") == REGISTER_OTP
    new.backend.route("POST", registration.VERIFY_PHONE, lambda _c: {"data": {"verified": True}})

    await new.send(user.text("123456"))

    assert registration.payloads(new, registration.VERIFY_PHONE) == [{"otp": "123456"}]
    assert "uz|Ro'yxatdan o'tdingiz" in texts(new), "the language chosen before the restart is the one used after"
    assert new.conversation_state("registration") is None


async def test_change_phone_survives_restart(monkeypatch, store):
    old = await change_phone.build_change_phone_bot(monkeypatch, persistence=store())
    user = old.updates()
    await change_phone.reach_code_step(old, user)
    assert old.conversation_state("phone_verification") == PHONE_VERIFY_OTP

    new = await restart(
        old,
        lambda: change_phone.build_change_phone_bot(monkeypatch, persistence=store(), database=old.database),
        user,
    )
    assert user_data(new)["pending_phone_verification"] == change_phone.NEW_PHONE_E164
    new.backend.route("POST", change_phone.VERIFY_PHONE, lambda _c: {"data": {"phone": change_phone.NEW_PHONE_E164}})

    await new.send(user.text("123456"))

    assert change_phone.payloads(new, "POST", change_phone.VERIFY_PHONE) == [{"otp": "123456"}]
    assert texts(new) == ["Phone number is verified", "Enter your full name"]
    assert new.conversation_state("phone_verification") == PHONE_VERIFY_NAME


async def test_subscription_creation_survives_restart(monkeypatch, store):
    old = await subscriptions.build_subscription_bot(monkeypatch, persistence=store())
    user = old.updates()
    await subscriptions.reach_payment_screen(old, user)

    new = await restart(
        old,
        lambda: subscriptions.build_subscription_bot(monkeypatch, persistence=store(), database=old.database),
        user,
    )
    assert new.conversation_state("subscription_creation") == CONFIRM_SUBSCRIPTION

    await new.send(user.tap("sub_payment_cash"))

    (preview,) = calls(new, "POST", "/api/v1/subscriptions/preview")
    assert preview.data == {"frequency": "weekly", "items": [{"product_id": subscriptions.PRODUCT_ID, "quantity": 2}]}
    shown = new.telegram.last_shown().text
    assert "WEEKLY" in shown and "THURSDAY" in shown and "10:00-12:00" in shown


async def test_item_management_survives_restart(monkeypatch, store):
    old = await subscriptions.build_subscription_bot(monkeypatch, persistence=store())
    user = old.updates()
    await old.send(user.tap(f"add_item_{subscriptions.SUB_ID}"))
    await old.send(user.tap("sub_product_8"))
    assert old.conversation_state("item_management") == ITEM_SELECT_QUANTITY

    new = await restart(
        old,
        lambda: subscriptions.build_subscription_bot(monkeypatch, persistence=store(), database=old.database),
        user,
    )
    assert new.conversation_state("item_management") == ITEM_SELECT_QUANTITY

    await new.send(user.tap("sub_qty_3"))

    (preview,) = calls(new, "POST", f"/api/v1/subscriptions/{subscriptions.SUB_ID}/preview")
    assert {item["product_id"] for item in preview.data["items"]} == {8}
    assert new.conversation_state("item_management") is None
    assert "SUBSCRIPTION-SESSION-EXPIRED" not in texts(new)


async def test_update_item_survives_restart(monkeypatch, store):
    old = await subscriptions.build_subscription_bot(monkeypatch, persistence=store())
    user = old.updates()
    await old.send(user.tap(f"update_item_{subscriptions.SUB_ID}_{subscriptions.ITEM_ID}"))
    assert old.conversation_state("update_item") == ITEM_SELECT_QUANTITY

    new = await restart(
        old,
        lambda: subscriptions.build_subscription_bot(monkeypatch, persistence=store(), database=old.database),
        user,
    )
    assert new.conversation_state("update_item") == ITEM_SELECT_QUANTITY

    await new.send(user.tap("sub_qty_5"))

    (preview,) = calls(new, "POST", f"/api/v1/subscriptions/{subscriptions.SUB_ID}/preview")
    assert preview.data["items"] == [{"product_id": 8, "quantity": 5}]
    assert new.conversation_state("update_item") is None


async def _checkout_bot(monkeypatch, persistence, database=None, cart=None):
    harness = await build_bot_harness(
        monkeypatch, translations=checkout.TRANSLATIONS, persistence=persistence, database=database,
    )
    shop = checkout.Shop(harness.backend, monkeypatch)
    shop.cart = dict(cart or {})
    checkout.add_address(harness, 900, "Uy", "Chilonzor 15", is_default=True)
    checkout.add_address(harness, 901, "Ish", "Amir Temur 45")
    return harness, shop


async def test_checkout_choice_survives_restart(monkeypatch, store):
    """The address list is kept by INT id (`checkout_addresses`); a plain JSON round trip would turn the ids into
    strings, the lookup would miss, and the bot would fetch the addresses again to name the one chosen."""
    old, shop = await _checkout_bot(monkeypatch, store())
    user = old.updates()
    await checkout.fill_cart(old, user, checkout.BOTTLE_19L, quantity=3)
    await old.send(user.tap("cart_view"))
    await old.send(user.tap("cart_checkout"))
    assert set(user_data(old)["checkout_addresses"]) == {900, 901}

    async def build():
        harness, _shop = await _checkout_bot(monkeypatch, store(), database=old.database, cart=shop.cart)
        return harness

    new = await restart(old, build, user)
    assert set(user_data(new)["checkout_addresses"]) == {900, 901}

    await new.send(user.tap("address_901"))
    await new.send(user.tap("payment_cash"))

    assert calls(new, "GET", "/api/v1/auth/addresses") == [], "the restored address map missed"
    assert "Ish" in new.telegram.last_shown().text
    await new.send(user.tap("confirm_order"))
    assert [payload["delivery_address_id"] for payload in checkout.order_payloads(new)] == [901]


# ---------------------------------------------------------------------------
# Review focus
# ---------------------------------------------------------------------------


async def test_two_open_flows_survive_restart(monkeypatch, store):
    """Subscription creation's "Add address" opens the address form on top of it: two flows, two timer records,
    one timer (the address form has no idle timeout, spec 2026-12-08 §5)."""
    translations = {**address_form.UZ, **subscriptions.TRANSLATIONS}

    def build(database=None):
        return subscriptions.build_subscription_bot(
            monkeypatch, persistence=store(), translations=translations, database=database,
        )

    old = await build()
    user = old.updates()
    await subscriptions.reach_address_screen(old, user)
    await old.send(user.tap("add_new_address"))
    await old.send(user.text(address_form.MANUAL_BUTTON))
    assert old.conversation_state("address_conversation") == ADDRESS_REGION
    assert old.conversation_state("subscription_creation") == SELECT_PAYMENT

    new = await restart(old, lambda: build(database=old.database), user)

    assert new.conversation_state("address_conversation") == ADDRESS_REGION
    assert new.conversation_state("subscription_creation") == SELECT_PAYMENT
    timers = user_data(new)[FLOW_TIMERS_KEY]
    assert set(timers) >= {"address_conversation", "subscription_creation"}
    assert KEY in new.conversation("subscription_creation").timeout_jobs, "subscription_creation got no timer back"
    assert timers["address_conversation"]["deadline"] is None
    assert KEY not in new.conversation("address_conversation").timeout_jobs

    # Ending one leaves the other, its keys and its timer.
    await new.send(user.tap("cancel_address_creation"))

    assert new.conversation_state("address_conversation") is None
    assert "address_conversation" not in user_data(new)[FLOW_TIMERS_KEY]
    assert "subscription_creation" in user_data(new)[FLOW_TIMERS_KEY]
    assert user_data(new)["subscription_creation"]
    assert KEY in new.conversation("subscription_creation").timeout_jobs

    await new.send(user.tap(f"addr_{subscriptions.ADDRESS_ID}"))
    assert new.conversation_state("subscription_creation") == CONFIRM_SUBSCRIPTION


async def test_a_flow_settled_as_overdue_is_saved_closed_at_once(monkeypatch, store):
    """Settling writes straight away: a crash before PTB's next write must not announce the same flow twice."""
    old = await subscriptions.build_subscription_bot(monkeypatch, persistence=store())
    user = old.updates()
    await subscriptions.reach_quantity_screen(old, user)
    assert old.conversation_state("subscription_creation") == SELECT_FREQUENCY
    await old.application.shutdown()

    # The bot comes back after the flow's deadline.
    later = datetime.now(timezone.utc) + timedelta(seconds=get_setting("SUBSCRIPTION_CREATION_TIMEOUT_S") + 60)
    monkeypatch.setattr(flow_conversation, "_utcnow", lambda: later)
    new = await subscriptions.build_subscription_bot(monkeypatch, persistence=store(), database=old.database)
    user.bot = new.application.bot
    await settle_restored_flows(new.application)
    assert texts(new).count(subscriptions.TRANSLATIONS["telegram.subscription.flow_timed_out"]) == 1

    # It dies here, before any write of its own; the next process finds nothing left to announce.
    again = await subscriptions.build_subscription_bot(monkeypatch, persistence=store(), database=old.database)
    await settle_restored_flows(again.application)

    assert again.conversation_state("subscription_creation") is None
    assert "subscription_creation" not in user_data(again).get(FLOW_TIMERS_KEY, {})
    assert again.telegram.shown == []


async def test_backlog_double_tap_acts_once(monkeypatch, store):
    """Two identical Confirm taps queued while the bot was down arrive back to back after the restart."""
    old, shop = await _checkout_bot(monkeypatch, store())
    user = old.updates()
    await checkout.fill_cart(old, user, checkout.BOTTLE_19L, quantity=3)
    await checkout.reach_confirmation(old, user, 900, payment="cash")

    async def build():
        harness, _shop = await _checkout_bot(monkeypatch, store(), database=old.database, cart=shop.cart)
        return harness

    new = await restart(old, build, user)

    first, second = user.tap("confirm_order"), user.tap("confirm_order")
    await new.send(first)
    await new.send(second)

    assert len(checkout.order_payloads(new)) == 1
    assert checkout.order_payloads(new)[0]["delivery_address_id"] == 900


async def test_redis_down_bot_still_serves(monkeypatch, namespace, caplog):
    import flow_persistence

    caplog.set_level(logging.WARNING)
    alerts = []
    monkeypatch.setattr(
        flow_persistence, "report_redis_failure",
        lambda component, reason, tier="cache": alerts.append((component, reason.split(":", 1)[0], tier)),
    )
    unreachable = RedisFlowPersistence("redis://127.0.0.1:1/0", namespace=namespace)

    bot = await subscriptions.build_subscription_bot(monkeypatch, persistence=unreachable)
    user = bot.updates()
    await settle_restored_flows(bot.application)
    bot.backend.route("POST", "/api/v1/subscriptions", lambda _c: {"data": {"subscription": {"id": 99}}})
    await subscriptions.reach_payment_screen(bot, user)
    await bot.send(user.tap("sub_payment_cash"))
    await bot.send(user.tap("confirm_create_subscription"))
    await bot.application.update_persistence()
    await bot.application.shutdown()

    assert len(calls(bot, "POST", "/api/v1/subscriptions")) == 1
    assert bot.conversation_state("subscription_creation") is None
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "persistence" in r.getMessage().lower()]
    assert warnings, "a Redis outage must be logged"
    # Alerted through the shared reporter (it throttles per component), with operations that never name a user.
    assert set(alerts) >= {
        ("bot_flow_persistence", "loading user_data", "cache"),
        ("bot_flow_persistence", "loading conversations", "cache"),
        ("bot_flow_persistence", "saving a conversation", "cache"),
    }
    assert {component for component, _operation, _tier in alerts} == {"bot_flow_persistence"}
    assert not any(str(DEFAULT_USER_ID) in operation for _component, operation, _tier in alerts)


async def test_unencodable_value_skips_only_that_user(monkeypatch, store, caplog):
    caplog.set_level(logging.ERROR)
    other_user_id, other_chat_id = DEFAULT_USER_ID + 1, DEFAULT_CHAT_ID + 1
    old = await subscriptions.build_subscription_bot(monkeypatch, persistence=store())
    other = old.updates(user_id=other_user_id, chat_id=other_chat_id)
    await old.send(other.tap("create_subscription"))
    # What a future handler might store: a value JSON cannot hold.
    old.application.user_data[DEFAULT_USER_ID]["seen_offers"] = {"secret-offer-a", "secret-offer-b"}
    old.application.mark_data_for_update_persistence(user_ids=[DEFAULT_USER_ID])

    await old.application.shutdown()
    new = await subscriptions.build_subscription_bot(monkeypatch, persistence=store(), database=old.database)

    assert DEFAULT_USER_ID not in new.application.user_data
    assert "subscription_creation" in user_data(new, other_user_id)
    assert new.conversation_state("subscription_creation", other_chat_id, other_user_id) is not None
    refused = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("seen_offers" in message for message in refused), refused
    assert not any("secret-offer" in message for message in refused)


async def test_a_malformed_stored_value_drops_only_that_entry(store, namespace, caplog):
    """A stored value whose tag is malformed (`{"__dict__": 5}`: JSON, but not a pair list) is dropped with an
    error; every other customer's flows are still restored."""
    from shared.redis_keyspace import RedisKeyspace

    caplog.set_level(logging.ERROR)
    good_user, bad_user = DEFAULT_USER_ID, DEFAULT_USER_ID + 1
    client = aioredis.from_url(os.environ["REDIS_URL"])
    try:
        await client.set(
            f"{namespace}:{RedisKeyspace.bot_flow_user_data(good_user)}",
            '{"user_id": %d, "data": {"temp_address": "Chilonzor"}}' % good_user,
        )
        await client.set(
            f"{namespace}:{RedisKeyspace.bot_flow_user_data(bad_user)}",
            '{"user_id": %d, "data": {"__dict__": 5}}' % bad_user,
        )
    finally:
        await client.aclose()
    persistence = store()

    restored = await persistence.get_user_data()
    await persistence.flush()

    assert restored == {good_user: {"temp_address": "Chilonzor"}}
    assert any("not readable" in record.getMessage() for record in caplog.records)


async def test_pending_updates_are_kept_by_default(monkeypatch):
    import config as config_module

    monkeypatch.delenv("TELEGRAM_DROP_PENDING_UPDATES", raising=False)

    assert config_module.BotConfig().telegram.drop_pending_updates is False
    assert config_module.TelegramConfig.drop_pending_updates is False
