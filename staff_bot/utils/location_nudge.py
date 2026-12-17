"""The smart location nudge: ask a driver whose position is stale to tap the 📍 button, without getting in their way.

The backend decides whether a driver is due (`GET /staff/delivery/me/location-nudge`: on shift, no stop under way,
last fix older than its interval) and publishes the interval; the bot keeps no copy of either. The bot only decides
WHEN it may ask:

- on a navigation tap (a command, a main-menu label, a hub or route-card navigation callback) by a signed-in driver in
  a private chat, never on a tap inside a flow, never while a flow is armed (`flow_state.driver_is_mid_flow`), never
  on a location (that is the answer);
- after the tap's own reply: the handler is registered in a late group (`StaffBot._setup_handlers`, group 2);
- silently, as one short message with no keyboard (the 📍 button is already on the driver's menu);
- never two at once: the previous nudge is deleted before the next one, and a share deletes the outstanding one;
- with a cool-down of the backend's interval, doubled for each nudge in a row the driver ignored, at most
  DRIVER_LOCATION_NUDGE_MAX_DOUBLINGS times (default 2: 20 -> 40 -> 80 min); a share resets it.

State is one JSON blob per driver in Redis (`RedisKeyspace.staff_bot_location_nudge`): the staff bot has no PTB
persistence, so `user_data` would forget the cool-down on a restart. Without Redis the nudge is off (no backend call,
no message), like `flow_state` and `route_card_state`. Every failure is swallowed: a reminder must never break a tap.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Awaitable, Callable, Optional

from telegram import Update
from telegram.ext import ContextTypes

from shared.redis_failure import report_redis_failure
from shared.redis_keyspace import RedisKeyspace
from shared.settings import get_setting
from staff_bot import permissions
from staff_bot.api_client import api_client
from staff_bot.i18n import i18n
from staff_bot.keyboards.menu import MenuKeyboards
from staff_bot.utils import flow_state

logger = logging.getLogger(__name__)

STATE_TTL_SECONDS = 24 * 3600
# How long a "not due" answer is reused before the backend is asked again.
CHECK_CACHE_SECONDS = 60

# The inline callbacks that land on a hub or route-card screen: opening a screen is a natural moment to ask.
NAVIGATION_CALLBACKS = frozenset({
    "staff_back_to_main",
    "staff_active_deliveries",
    "staff_route_refresh",
    "staff_route_view_all",
    "staff_cash_hub",
    "staff_sales_hub",
    "staff_tryouts_hub",
})

_redis = None


def configure(redis_client) -> None:
    """Install the redis.asyncio client, or None to turn the nudge off."""
    global _redis
    _redis = redis_client


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


async def _load(telegram_id: int) -> Optional[dict]:
    """The driver's state ({} when there is none yet), or None when Redis cannot be read: without the cool-down the
    caller must not ask at all, or a Redis blip would mean a nudge on every tap."""
    try:
        raw = await _redis.get(RedisKeyspace.staff_bot_location_nudge(int(telegram_id)))
        return json.loads(raw) if raw else {}
    except Exception as exc:
        report_redis_failure("staff_bot.location_nudge.load", str(exc), tier="cache")
        return None


async def _save(telegram_id: int, state: dict) -> None:
    try:
        await _redis.set(
            RedisKeyspace.staff_bot_location_nudge(int(telegram_id)),
            json.dumps(state, separators=(",", ":")),
            ex=STATE_TTL_SECONDS,
        )
    except Exception as exc:
        report_redis_failure("staff_bot.location_nudge.save", str(exc), tier="cache")


async def clear(telegram_id: int) -> Optional[int]:
    """Forget the driver's nudge state. Returns the outstanding nudge's message id, for the caller to delete, or None."""
    if _redis is None:
        return None
    state = await _load(telegram_id) or {}
    try:
        await _redis.delete(RedisKeyspace.staff_bot_location_nudge(int(telegram_id)))
    except Exception as exc:
        report_redis_failure("staff_bot.location_nudge.clear", str(exc), tier="cache")
    return state.get("message_id")


async def _delete_message(bot, chat_id: int, message_id: int) -> None:
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception as exc:  # gone already, or older than Telegram's 48 h delete window
        logger.debug("location nudge %s could not be deleted: %s", message_id, exc)


def _cooling_down(state: dict, now: datetime) -> bool:
    last = _parse(state.get("last_nudge_at"))
    interval = state.get("interval")
    if last is None or not interval:
        return False
    ignored = int(state.get("ignored") or 0)
    # The cool-down doubles per ignored nudge up to 2 ** DRIVER_LOCATION_NUDGE_MAX_DOUBLINGS (Settings page; 2 = 20 ->
    # 40 -> 80 min for a 20-minute interval).
    doublings = min(ignored, get_setting("DRIVER_LOCATION_NUDGE_MAX_DOUBLINGS"))
    return (now - last).total_seconds() < int(interval) * 2**doublings


async def _refresh(state: dict, telegram_id: int, context, now: datetime) -> bool:
    """Ask the backend and cache its answer in `state`; False when there is no answer to cache (no token)."""
    token_manager = (context.bot_data or {}).get("token_manager")
    if token_manager is None:
        return False
    token = await token_manager.get_valid_token(telegram_id, api_client)
    if not token:
        return False
    async with api_client as client:
        response = await client.get_location_nudge(token)
    data = response.data if response.success and isinstance(response.data, dict) else {}
    interval = data.get("interval_seconds")
    has_interval = isinstance(interval, int) and interval > 0
    if has_interval:
        state["interval"] = interval
    # A failed check, or an answer without the interval the cool-down needs, reads as "not due".
    state["due"] = data.get("due") is True and has_interval
    state["checked_at"] = now.isoformat()
    return True


def make_handler(
    is_navigation_tap: Callable[[Update], bool],
) -> Callable[[Update, ContextTypes.DEFAULT_TYPE], Awaitable[None]]:
    """The late-group callback that may send the nudge after a navigation tap (`is_navigation_tap`, built by the bot
    from its own menu labels, commands and `NAVIGATION_CALLBACKS`)."""

    async def maybe_nudge(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if _redis is None:
            return
        try:
            chat = update.effective_chat
            user = update.effective_user
            message = update.effective_message
            user_data = context.user_data
            if chat is None or chat.type != "private" or user is None or user_data is None:
                return
            if not user_data.get("authenticated") or not permissions.is_delivery_driver(context):
                return
            if message is not None and message.location is not None:
                return
            if not is_navigation_tap(update) or flow_state.driver_is_mid_flow(user_data):
                return

            now = _now()
            state = await _load(user.id)
            if state is None:
                return
            checked_at = _parse(state.get("checked_at"))
            fresh = checked_at is not None and (now - checked_at).total_seconds() < CHECK_CACHE_SECONDS
            if fresh and not state.get("due"):
                return
            if _cooling_down(state, now):
                return
            if not fresh:
                if not await _refresh(state, user.id, context, now):
                    return
                if not state["due"]:
                    await _save(user.id, state)
                    return

            if state.get("message_id"):
                await _delete_message(context.bot, chat.id, state["message_id"])
                state["message_id"] = None
                state["ignored"] = int(state.get("ignored") or 0) + 1
            language = i18n.normalize_language(user_data.get("language"))
            try:
                sent = await context.bot.send_message(
                    chat_id=chat.id,
                    text=i18n.get(
                        "staff.delivery.location_nudge", language,
                        button=MenuKeyboards.location_button_label(language),
                    ),
                    disable_notification=True,
                )
                state["message_id"] = sent.message_id
                state["last_nudge_at"] = now.isoformat()
                state.setdefault("ignored", 0)
            finally:
                await _save(user.id, state)
        except Exception as exc:
            logger.warning("location nudge skipped: %s", exc, exc_info=True)

    return maybe_nudge


async def on_location_shared(bot, telegram_id: int) -> bool:
    """The driver shared a position: take back the outstanding nudge, reset the back-off and drop the cached answer.

    True iff a nudge was outstanding, so the location handler can answer it with the short acknowledgement. Runs for
    live-location ticks too. Never raises.
    """
    if _redis is None:
        return False
    try:
        state = await _load(telegram_id) or {}
        message_id = state.get("message_id")
        if message_id:
            # A private chat's id is the user's id.
            await _delete_message(bot, int(telegram_id), message_id)
        reset = {**state, "message_id": None, "ignored": 0, "checked_at": None, "due": False}
        if state and reset != state:  # a live stream's later ticks find nothing left to reset
            await _save(telegram_id, reset)
        return bool(message_id)
    except Exception as exc:
        logger.warning("location nudge reset after a share failed: %s", exc, exc_info=True)
        return False
