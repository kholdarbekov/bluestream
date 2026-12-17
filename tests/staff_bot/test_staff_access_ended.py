"""A person whose staff role was taken away reads "You no longer have staff access", and the bot lets go of their session
(spec 2026-12-16 remove-from-staff §6.8).

`/start` used to take the stored roles as they came: asyncpg returns `staff_roles` as text, so `'[]'` counted as
"has roles" and a removed driver was welcomed back with the whole menu. Now the stored roles are read, a held session
without one asks the backend (the role may sit on the account alone), and only its STAFF_NO_ROLE ends the session: the
cached login, the queued offers, the route card and the location nudge all go.

The journeys run through the real dispatcher. Telegram, the backend's answers and Redis are faked; the copy is the
seed's.
"""

import json
import logging

import pytest

from staff_bot import api_client as staff_api_module
from staff_bot.handlers.base import BaseHandler
from staff_bot.i18n import Translation
from staff_bot.keyboards.menu import MenuKeyboards
from staff_bot.utils import auth_refusals, flow_state, location_nudge, route_card_state, staff_session
from shared.constants import STAFF_INVITE_START_PREFIX
from shared.redis_keyspace import RedisKeyspace

from tests.staff_bot.ptb_harness import DEFAULT_DRIVER_TELEGRAM_ID as DRIVER, staff_backend_failure
from tests.staff_bot.staff_copy import LANGUAGES, curated, translation_table
from tests.staff_bot.test_new_order_push_and_pool_journey import WEBHOOK_SECRET, post_push, push_body
from tests.staff_bot.test_session_recovery_covers_every_tap import restart, seen_by
from tests.staff_bot.test_staff_bot_signs_in_again_after_revocation import _ScriptedBackend, _token_manager
from tests.staff_bot.test_staff_delivery_journey_dispatcher import accept_endpoint
from tests.staff_bot.test_staff_operator_journey_dispatcher import (
    COPY_KEYS,
    LOGIN_ENDPOINT,
    MENU_KEYS,
    _login_payload,
    backend_calls,
    build_staff,
    capture_errors,
    menu_label,
    sign_in,
    texts,
    user_data,
)
from tests.staff_bot.test_webhook_route_updated_cancelled_stop import _FlowRedis

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ACCESS_ENDED = "staff.no_longer_staff"
KEYS = MENU_KEYS + COPY_KEYS + (
    ACCESS_ENDED,
    "staff.not_staff",
    "staff.session_expired",
    "staff.welcome_intro",
    "staff.welcome_back",
    "staff.login_success",
    "staff.role.delivery_driver",
    "staff.error.api.forbidden",
    "staff.delivery.pool_insertion_offer",
)
NO_ROLE = staff_backend_failure("User does not have a staff role", status_code=403, error_code="STAFF_NO_ROLE")
KEYBOARD_REMOVED = {"remove_keyboard": True}


async def signed_in_driver(monkeypatch):
    """A signed-in driver (en) with the seed's copy for every sentence these tests read."""
    harness = await build_staff(monkeypatch, roles=["delivery_driver"], translations=translation_table(KEYS))
    harness.errors = capture_errors(harness)
    staff, labels = await sign_in(harness)
    return harness, staff, labels


def take_the_role_away(harness):
    """What the bot meets afterwards: the stored roles are an empty list, as the text asyncpg returns, and the login
    is refused."""
    harness.database.staff_user["staff_roles"] = "[]"
    harness.backend.route("POST", LOGIN_ENDPOINT, lambda _call: NO_ROLE)


def remember_everything(monkeypatch):
    """One in-memory Redis behind the flow state, the route card and the location nudge."""
    redis = _FlowRedis()
    for module in (flow_state, route_card_state, location_nudge):
        monkeypatch.setattr(module, "_redis", redis)
    return redis


async def fill_the_session(harness, redis, tokens):
    """A driver mid-shift: a cached login, an armed flow, a queued offer, a pinned route card and an open nudge."""
    harness.application.bot_data["token_manager"] = tokens
    await tokens.store_tokens(DRIVER, "staff-access-token", "staff-refresh-token")
    await flow_state.mark_active(DRIVER, "pending_cod_collection_flow")
    await flow_state.queue_pool_suggestion(DRIVER, {"delivery_id": 9, "order_no": "BS-2002", "detour_minutes": 4})
    await route_card_state.save(DRIVER, {"chat_id": DRIVER, "message_id": 4100, "view": "next"})
    redis.store[RedisKeyspace.staff_bot_location_nudge(DRIVER)] = json.dumps({"message_id": 4200, "ignored": 1})


def in_any_language(key) -> set:
    """A person without a session is written to in their Telegram's language."""
    return {curated(key, language) for language in LANGUAGES}


def deleted_messages(harness, but=None) -> list:
    """(chat, message) of every delete, without `but`: the menu tap itself, which the bot always cleans up."""
    deleted = [
        (int(call.params["chat_id"]), int(call.params["message_id"])) for call in harness.telegram.of("deleteMessage")
    ]
    return [message for message in deleted if but is None or message[1] != but.effective_message.message_id]


async def test_start_after_the_role_is_gone_ends_the_session(monkeypatch):
    harness, staff, _labels = await signed_in_driver(monkeypatch)
    take_the_role_away(harness)

    await harness.send(staff.command("start"))

    assert texts(harness) == [curated(ACCESS_ENDED)]
    assert harness.telegram.last_shown().reply_markup == KEYBOARD_REMOVED
    assert curated("staff.welcome_back").format(name="Aziz") not in texts(harness)
    assert user_data(harness) == {"language": "en"}
    assert not harness.errors, harness.errors


async def test_the_next_menu_tap_after_the_session_ended_says_the_same(monkeypatch):
    """The old keyboard can still be tapped from another device: the silent sign-in is refused, and the text router
    reads the same sentence, not "Session expired"."""
    harness, staff, labels = await signed_in_driver(monkeypatch)
    take_the_role_away(harness)
    await harness.send(staff.command("start"))
    harness.telegram.reset()

    await harness.send(staff.text(menu_label(labels, "staff.menu.new_orders")))

    assert texts(harness) == [curated(ACCESS_ENDED)]


async def test_ending_the_session_lets_go_of_everything_the_bot_kept(monkeypatch):
    """The card shows customers' addresses, so its message goes too, and the nudge with it."""
    harness, staff, _labels = await signed_in_driver(monkeypatch)
    redis, tokens = remember_everything(monkeypatch), _token_manager()
    await fill_the_session(harness, redis, tokens)
    take_the_role_away(harness)

    await harness.send(staff.command("start"))

    assert (redis.store, tokens.redis.data) == ({}, {})
    assert deleted_messages(harness) == [(DRIVER, 4100), (DRIVER, 4200)]
    assert texts(harness) == [curated(ACCESS_ENDED)]
    assert not harness.errors, harness.errors


async def test_a_refused_menu_tap_ends_the_session(monkeypatch):
    """The cached login is gone, so the tap signs in silently and is refused. The card with the customers' addresses
    goes at once: `/start` afterwards finds a person without a session and nothing left to take away."""
    harness, staff, labels = await signed_in_driver(monkeypatch)
    redis, tokens = remember_everything(monkeypatch), _token_manager()
    await fill_the_session(harness, redis, tokens)
    await tokens.invalidate_tokens(DRIVER)
    await flow_state.drain_pool_suggestions(DRIVER)  # a tap with a live session hands these out before it asks
    take_the_role_away(harness)

    tap = await harness.send(staff.text(menu_label(labels, "staff.menu.active_deliveries")))

    assert deleted_messages(harness, but=tap) == [(DRIVER, 4100), (DRIVER, 4200)]
    assert (redis.store, tokens.redis.data) == ({}, {})
    assert texts(harness) == [curated(ACCESS_ENDED)]
    assert user_data(harness) == {"language": "en"}

    harness.telegram.reset()
    await harness.send(staff.command("start"))

    assert texts(harness) == [curated("staff.welcome_intro")]
    assert deleted_messages(harness) == []
    assert not harness.errors, harness.errors


@pytest.mark.parametrize("tap", ["menu label", "button on the card"])
async def test_a_refused_tap_after_a_restart_ends_what_redis_kept(monkeypatch, tap):
    """The bot was restarted: `user_data` is empty and Redis still holds the card, the nudge and the queued offer."""
    harness, staff, labels = await signed_in_driver(monkeypatch)
    redis, tokens = remember_everything(monkeypatch), _token_manager()
    await fill_the_session(harness, redis, tokens)
    take_the_role_away(harness)
    restart(harness)
    update = {
        "menu label": lambda: staff.text(menu_label(labels, "staff.menu.active_deliveries")),
        "button on the card": lambda: staff.tap("staff_route_refresh"),
    }[tap]()

    await harness.send(update)

    assert deleted_messages(harness) == [(DRIVER, 4100), (DRIVER, 4200)]
    assert (redis.store, tokens.redis.data) == ({}, {})
    assert seen_by(harness) == [curated(ACCESS_ENDED)]
    assert not user_data(harness).get("authenticated")
    assert not harness.errors, harness.errors


async def test_start_after_a_restart_ends_what_redis_kept(monkeypatch):
    """The stored route card is the proof of a session: the backend is asked at once, without the language picker a
    stranger gets."""
    harness, staff, _labels = await signed_in_driver(monkeypatch)
    redis, tokens = remember_everything(monkeypatch), _token_manager()
    await fill_the_session(harness, redis, tokens)
    take_the_role_away(harness)
    restart(harness)

    await harness.send(staff.command("start"))

    assert deleted_messages(harness) == [(DRIVER, 4100), (DRIVER, 4200)]
    assert (redis.store, tokens.redis.data) == ({}, {})
    assert texts(harness) == [curated(ACCESS_ENDED)]
    assert harness.telegram.last_shown().reply_markup == KEYBOARD_REMOVED
    assert user_data(harness) == {"language": "en"}
    assert not harness.errors, harness.errors


async def test_a_new_invite_link_is_still_used_while_the_old_card_is_stored(monkeypatch):
    """Hired again through an invite: the stored card must not swallow the link's token."""
    harness, staff, _labels = await signed_in_driver(monkeypatch)
    redis, tokens = remember_everything(monkeypatch), _token_manager()
    await fill_the_session(harness, redis, tokens)
    take_the_role_away(harness)
    restart(harness)

    await harness.send(staff.command(f"start {STAFF_INVITE_START_PREFIX}abc123"))

    assert user_data(harness)["invite_token"] == "abc123"
    assert texts(harness)[0] in in_any_language("staff.welcome_intro")
    assert backend_calls(harness, "POST", LOGIN_ENDPOINT) == []


async def test_a_menu_tap_whose_cached_login_was_ended_takes_the_card_away_too(monkeypatch):
    """Taking a role away ends every login at once, so the usual first tap carries a cached token the backend refuses:
    the request funnel signs in again by itself and is refused, with no chat at hand to clean up."""
    harness = await build_staff(monkeypatch, roles=["delivery_driver"], translations=translation_table(KEYS))
    errors = capture_errors(harness)
    tokens, client = _token_manager(), staff_api_module.api_client
    harness.application.bot_data["token_manager"] = tokens
    monkeypatch.setattr(client, "token_manager", tokens)
    monkeypatch.delattr(client, "_make_request")  # the bot's own funnel, not the harness double
    backend = _ScriptedBackend({("POST", LOGIN_ENDPOINT): (200, {"data": _login_payload(["delivery_driver"], "en")})})
    monkeypatch.setattr(client, "_client", backend)
    staff, labels = await sign_in(harness)
    redis = remember_everything(monkeypatch)
    await fill_the_session(harness, redis, tokens)
    await flow_state.drain_pool_suggestions(DRIVER)
    backend.answers = _EveryRequestRefused(
        {("POST", LOGIN_ENDPOINT): (403, {"error_code": "STAFF_NO_ROLE", "message": "User does not have a staff role"})}
    )

    tap = await harness.send(staff.text(menu_label(labels, "staff.menu.active_deliveries")))

    assert deleted_messages(harness, but=tap) == [(DRIVER, 4100), (DRIVER, 4200)]
    assert (redis.store, tokens.redis.data) == ({}, {})
    assert texts(harness) == [curated(ACCESS_ENDED)]
    assert user_data(harness) == {"language": "en"}
    assert not errors, errors


class _EveryRequestRefused(dict):
    """The scripted answers, and 401 for everything else."""

    def __missing__(self, _request):
        return 401, {}


async def test_a_person_who_was_never_staff_reads_not_staff(monkeypatch):
    """The same refusal code, with no session and no stored card: nothing has ended."""
    harness = await build_staff(monkeypatch, roles=[], translations=translation_table(KEYS))
    remember_everything(monkeypatch)
    harness.backend.route("POST", LOGIN_ENDPOINT, lambda _call: NO_ROLE)
    stranger = harness.updates()

    await harness.send(stranger.command("start"))
    picker = harness.telegram.last_shown().button_labels()
    await harness.send(stranger.text(picker[0]))

    first, last = texts(harness)
    assert first in in_any_language("staff.welcome_intro")
    assert last in in_any_language("staff.not_staff")
    assert deleted_messages(harness) == []


@pytest.mark.parametrize("answer, warned", [
    ("Bad Request: message to delete not found", False),
    ("Bad Request: message can't be deleted", True),  # it stays in the chat with the addresses on it
])
async def test_a_message_already_gone_is_no_warning(monkeypatch, answer, warned):
    harness, staff, _labels = await signed_in_driver(monkeypatch)
    await fill_the_session(harness, remember_everything(monkeypatch), _token_manager())
    take_the_role_away(harness)
    harness.telegram.fail("deleteMessage", answer)
    levels = []
    monkeypatch.setattr(staff_session.logger, "_log", lambda level, *_args, **_kwargs: levels.append(level))
    monkeypatch.setattr(staff_session.logger, "isEnabledFor", lambda _level: True)

    await harness.send(staff.command("start"))

    assert levels == [logging.WARNING if warned else logging.DEBUG] * 2


async def test_one_failing_step_does_not_stop_the_others(monkeypatch):
    """Telegram refuses the deletes (too old) and the token cache raises: the person still reads the sentence, and the
    rest of the session is gone."""
    harness, staff, _labels = await signed_in_driver(monkeypatch)
    redis, tokens = remember_everything(monkeypatch), _token_manager()
    await fill_the_session(harness, redis, tokens)
    take_the_role_away(harness)
    harness.telegram.fail("deleteMessage", "Bad Request: message can't be deleted")

    async def _refuse(_telegram_id):
        raise ConnectionError("redis is away")

    monkeypatch.setattr(tokens, "invalidate_tokens", _refuse)

    await harness.send(staff.command("start"))

    assert redis.store == {}
    assert deleted_messages(harness) == [(DRIVER, 4100), (DRIVER, 4200)]  # both were tried
    assert texts(harness) == [curated(ACCESS_ENDED)]
    assert user_data(harness) == {"language": "en"}
    assert not harness.errors, harness.errors


async def test_an_old_order_card_button_after_the_role_is_gone(monkeypatch):
    """Review focus 3: Accept on a new-order push that is already in the chat. The bot's own request funnel answers
    here: the claim is refused, the sign-in too, and what the person reads carries nothing about the customer."""
    harness = await build_staff(monkeypatch, roles=["delivery_driver"], translations=translation_table(KEYS))
    errors = capture_errors(harness)
    tokens, client = _token_manager(), staff_api_module.api_client
    harness.application.bot_data["token_manager"] = tokens
    monkeypatch.setattr(client, "token_manager", tokens)
    monkeypatch.delattr(client, "_make_request")  # the bot's own funnel, not the harness double
    backend = _ScriptedBackend({("POST", LOGIN_ENDPOINT): (200, {"data": _login_payload(["delivery_driver"], "en")})})
    monkeypatch.setattr(client, "_client", backend)
    staff, _labels = await sign_in(harness)
    monkeypatch.setattr("staff_bot.webhook_server.config.security.webhook_secret", WEBHOOK_SECRET)
    order = push_body({DRIVER: None})
    card = (await post_push(harness, order))[DRIVER]
    customer = (order["order_info"]["address"], order["order_info"]["customer_name"], "+998")
    assert customer[0] in card.text and customer[1] in card.text
    delivery_id = order["order_info"]["delivery_id"]
    assert f"staff_confirm_accept_{delivery_id}" in card.callback_data()

    backend.answers = {
        ("POST", accept_endpoint(delivery_id)): (401, {}),
        ("POST", LOGIN_ENDPOINT): (403, {"error_code": "STAFF_NO_ROLE", "message": "User does not have a staff role"}),
    }
    backend.seen.clear()
    harness.telegram.reset()
    await harness.send(staff.tap(f"staff_confirm_accept_{delivery_id}"))

    assert backend.seen == [
        ("POST", accept_endpoint(delivery_id), "Bearer staff-access-token"),
        ("POST", LOGIN_ENDPOINT, None),
    ]
    assert texts(harness) == [curated(ACCESS_ENDED)]
    everything_sent = json.dumps([call.params for call in harness.telegram.calls], ensure_ascii=False, default=str)
    assert not [detail for detail in customer if detail in everything_sent]
    assert not errors, errors


async def test_queued_offers_are_dropped_not_delivered_to_a_former_driver(monkeypatch):
    """`/start` delivers the offers held back while a driver was busy. A former driver gets none of them."""
    harness, staff, _labels = await signed_in_driver(monkeypatch)
    redis = remember_everything(monkeypatch)
    offer = {"delivery_id": 9, "order_no": "BS-2002", "detour_minutes": 4, "address": "12 Navoi St, Tashkent"}
    assert await flow_state.queue_pool_suggestion(DRIVER, offer)
    take_the_role_away(harness)

    await harness.send(staff.command("start"))

    assert texts(harness) == [curated(ACCESS_ENDED)]
    assert not [text for text in texts(harness) if offer["address"] in text or offer["order_no"] in text]
    assert RedisKeyspace.staff_bot_pool_suggestion_queue(DRIVER) not in redis.store


async def test_start_still_delivers_the_queued_offers_to_a_driver(monkeypatch):
    harness, staff, _labels = await signed_in_driver(monkeypatch)
    remember_everything(monkeypatch)
    await flow_state.queue_pool_suggestion(DRIVER, {"delivery_id": 9, "order_no": "BS-2002", "detour_minutes": 4})

    await harness.send(staff.command("start"))

    assert texts(harness) == [
        curated("staff.delivery.pool_insertion_offer").format(order_no="BS-2002", minutes=4),
        curated("staff.welcome_back").format(name="Aziz"),
    ]


async def test_start_draws_the_menu_from_the_stored_roles(monkeypatch):
    """The admin made the driver an operator while the bot held the old session: no sign-in is needed, and both the
    menu and the role checks follow the stored roles."""
    harness, staff, _labels = await signed_in_driver(monkeypatch)
    harness.database.staff_user["staff_roles"] = '["operator"]'

    await harness.send(staff.command("start"))

    shown = harness.telegram.last_shown()
    assert shown.text == curated("staff.welcome_back").format(name="Aziz")
    assert shown.reply_markup == MenuKeyboards.main_menu("en", ["operator"]).to_dict()
    assert user_data(harness)["staff_roles"] == ["operator"]
    assert backend_calls(harness, "POST", LOGIN_ENDPOINT) == []


async def test_start_signs_in_again_when_the_role_is_only_on_the_account(monkeypatch):
    """The stored list is empty but `users.role` still says driver: the backend decides, and lets them in."""
    harness, staff, _labels = await signed_in_driver(monkeypatch)
    harness.database.staff_user["staff_roles"] = "[]"

    await harness.send(staff.command("start"))

    assert len(backend_calls(harness, "POST", LOGIN_ENDPOINT)) == 1
    assert texts(harness) == [
        curated("staff.login_success").format(name="Aziz", role=curated("staff.role.delivery_driver"))
    ]
    assert user_data(harness)["staff_roles"] == ["delivery_driver"]
    assert user_data(harness)["authenticated"] is True


async def test_a_driver_refused_by_an_operator_route_is_not_told_they_left(monkeypatch):
    """The same code answers a current driver on an operator's route, so the code map keeps its "not allowed"."""
    await build_staff(monkeypatch, roles=["delivery_driver"], translations=translation_table(KEYS))

    message = BaseHandler.__new__(BaseHandler)._resolve_api_error_message("en", None, 403, "STAFF_NO_ROLE")

    assert curated("staff.error.api.forbidden") in message
    assert curated(ACCESS_ENDED) not in message


async def test_health_requires_the_new_sentence():
    """The handlers reach it through a dict value, which the scan for literal keys cannot see."""
    required = set()
    Translation._add_dynamic_family_keys(required)

    assert ACCESS_ENDED in required
    assert set(auth_refusals.SESSION_ENDING_COPY.values()) <= required
