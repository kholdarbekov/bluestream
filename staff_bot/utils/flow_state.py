"""
Per-driver flow-state mirror + deferred pool-suggestion queue.

Why this module exists
----------------------
The bot tracks "this user is currently waiting to type something" via flags
on `context.user_data` (`pending_delivery_cash_flow`, `pending_*_flow`,
`tryout_pickup_task_id`).  Those flags live inside PTB's per-user context —
visible to handlers, invisible to the webhook server even though both run
in the same process.

Without coordination, an asynchronous webhook (`/internal/pool-insertion-suggestion`,
`/internal/route-updated`) can land an Accept-style keyboard mid-cash-collection,
the driver taps it, and the previous `pending_delivery_cash_flow` is left
orphaned — the next text they type is parsed as cash for the wrong order.

This module solves it by mirroring the *fact that a flow is active* into Redis
under `RedisKeyspace.staff_bot_active_flow(telegram_id)`.  The webhook handler
reads that key before sending; if a flow is active, the suggestion is pushed
to a per-driver queue (`staff_bot_pool_suggestion_queue`) instead.  When the
flow clears, the bot's flow-cancel/complete paths drain that queue and dispatch
the deferred suggestions.

Failure semantics
-----------------
The mirror is best-effort.  A Redis outage degrades to "no flow active" — the
webhook proceeds as it did before this module existed, which is no worse than
the prior behaviour.  All failures route through `report_redis_failure(...,
tier="cache")` so ops sees sustained outages without the bot itself crashing.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Mapping, Optional

import redis.asyncio as redis_async

from shared.redis_failure import report_redis_failure
from shared.redis_keyspace import RedisKeyspace
from shared.settings import get_setting

logger = logging.getLogger(__name__)

# The marker's life (STAFF_BOT_ACTIVE_FLOW_TTL_SECONDS: outlives any open flow, short enough that a crashed flow
# doesn't shadow real notifications forever), how long a deferred pool suggestion stays valid
# (STAFF_BOT_POOL_SUGGESTION_TTL_SECONDS: the pool shifts as drivers accept/decline) and how many of the newest are
# kept (STAFF_BOT_POOL_SUGGESTION_QUEUE_MAX, LPUSH + LTRIM) are admin Settings, read at each write.

_redis: Optional[redis_async.Redis] = None

# THE SSOT for "which `context.user_data` keys belong to a FLOW rather than to
# the staff member's session".  Leaving a flow — by any route — clears exactly
# this set, through the one function below.
#
# Why every one of these lives in ONE tuple
# -----------------------------------------
# "Has this staff member left the flow they were in?" used to have two
# implementations that disagreed.  A reply-keyboard menu tap lands in
# `StaffBot._conv_menu_escape` when the conversation state it hit reads text,
# and in `StaffBot._handle_text_message` when it does not — and the two cleared
# different key sets, so the SAME gesture left different residue depending on
# where the driver happened to be standing.  Keys written by no-conversation
# flows (the bottle transfer's inventory ceiling, the address flow's client id)
# were in NEITHER list and were never cleared by anything: a stale inline button
# in the scrollback resumed an abandoned flow and re-checked "you cannot
# transfer more than you have" against a truck load measured hours earlier.
#
# So there is one list and one clean-up.  The rule for adding to it is
# WRITE-side, not read-side: if a flow stamps the key, it goes here, even when
# nothing reads it back today — a rule you can check by grepping the writes is
# a rule that stays true, and the day someone starts reading the key the
# clean-up is already right.
#
# The complement — keys that must SURVIVE leaving a flow, because they describe
# the session and not the step — is deliberately excluded: `language`,
# `authenticated`, `access_token`, `user_id`, `first_name`, `last_name`,
# `phone`, `staff_roles`, `delivery_person_id`, `invite_token`,
# `current_delivery`, `route_card_session`, `live_location_ack_sent`, and the
# `*_page` pagination cursors.
#
# Consumed by `StaffBot._clear_all_pending_flows` (which serves both the
# conversation escape and the catch-all router), `_handle_flow_cancel`, `/start`
# and every navigation landing handler (main menu / cash hub).
# Named because THREE modules read it, not two: `handlers/sales/visit.py` owns
# the draft, and `handlers/sales/hub.py::_refused_by_open_visit` tests it to
# decide whether a stale sales tap may open a new flow on top of a live visit.
# A second spelling of it is a guard that silently stops guarding.
SALES_VISIT_FLOW_KEY = 'sales_visit'
# The other two sales drafts. Named for the same reason the visit's is: entering
# ANY sales conversation drops the others' drafts
# (`handlers/sales/hub.py::_drop_other_sales_drafts`) and each of those
# conversations' timeout clears only its OWN key, so both spellings are read
# outside the module that stamps them.
SALES_NEARBY_FLOW_KEY = 'sales_nearby'
SALES_TRYOUT_FLOW_KEY = 'sales_tryout'
# D31: the outlet card's 📞 screen. Named for the same two reasons --
# `_drop_other_sales_drafts` drops it, and its conversation's timeout clears
# only this key -- and `handlers/sales/outlet_phone.py` imports it rather than
# spelling it again.
SALES_SET_PHONE_FLOW_KEY = 'sales_set_phone'
# The driver's Add expense draft (`handlers/delivery/expenses.py`): category, amount, note, receipt photo and the
# idempotency key its Send posts. Named here for the same reasons: a menu tap must drop it, and the conversation
# imports it rather than spelling it again.
EXPENSE_FLOW_KEY = 'pending_expense_draft'
# The trip's Load, Return and Send screens and the receiver's "Enter other numbers" ask one number per line and post
# once at the end: the numbers typed so far live in one draft each, its trip picker (`staff_bot/utils/trip_picker.py`:
# the lines, the line being typed, the picker's message; Return's also keeps the trip screen it draws above the
# picker, Send's the colleague's name). Same rule: a menu tap must drop them.
LOAD_FLOW_KEY = 'pending_load_draft'
# The ✍️ explanation of a van-stock case (`handlers/delivery/van_stock.py`): the case the next text explains. Same
# rule: a menu tap must drop it, or the driver's next message would be posted as his explanation.
STOCK_EXPLANATION_FLOW_KEY = 'pending_stock_explanation'
RETURN_FLOW_KEY = 'pending_return_draft'
SEND_PICKER_KEY = 'pending_transfer_picker'
COUNT_PICKER_KEY = 'pending_confirm_transfer_picker'
# The van-stock count picker (`trip_picker` kind "stock_count"): the handover count of the van's accessories after the
# Load ✅, before the trip opens on it (spec 2026-11-18 §6.18), holding the load picker it opens with. Same rule.
STOCK_COUNT_PICKER_KEY = "pending_stock_count_picker"
# The 🚚 Give's van-stock branch (spec 2026-11-18 §6.17, `handlers/delivery/van_stock.py`): the drivers on another van
# it may go to, as the recipient list drew them, and the van's lines with their published `free`; then the
# `stock_send` picker over those lines. The receiver's blind count of a van-stock transfer is the `stock_receive`
# picker, a conversation and draft of its own (never Load's `stock_count` draft). Same rule: a menu tap must drop them.
STOCK_GIVE_FLOW_KEY = "pending_stock_give_flow"
STOCK_SEND_PICKER_KEY = "pending_stock_send_picker"
STOCK_RECEIVE_PICKER_KEY = "pending_stock_receive_picker"

PENDING_FLOW_USER_DATA_KEYS = (
    # -- Text-router flows: while present, the catch-all router feeds the next
    #    text update to the flow instead of to the menu. --
    'pending_delivery_cash_flow',
    'pending_reconciliation_flow',
    'pending_cod_collection_flow',
    'pending_bottle_collection_flow',
    # Set when the optimize tap was refused for a stale/missing fix and we asked
    # for a location. The pin that follows optimizes and renders on its own, so
    # the driver never taps "optimize" twice. Registered here so a menu tap in
    # between disarms it — an armed flag plus an unrelated later pin would
    # otherwise re-render the route card out of nowhere.
    'pending_optimize_after_location',
    # Armed by the shared-place question under the Delivered message: the next
    # text is the driver's note for the admin (`handlers/delivery/shared_place.py`
    # reads it; the router's LAST flow branch, so a COD amount is never taken as a
    # note). WRITE-side rule: the Delivered screen and the question's taps stamp it,
    # so a menu tap must drop it. No `mark_active`: a note holds no money, and route
    # offers keep arriving while it waits.
    'pending_shared_place_note',
    'tryout_pickup_task_id',
    'tryout_pickup_products',
    'tryout_pickup_state',
    # -- ConversationHandler working data.  Half-entered clients/orders/
    #    addresses/try-outs, plus the picker caches the order flow reads back
    #    when an inline button is tapped.  These used to be a SECOND list
    #    (`StaffBot._CONVERSATION_WORK_KEYS`) that only the conversation escape
    #    consumed, which is precisely how one gesture came to mean two things. --
    'new_client',
    'new_order',
    'new_outlet',
    # The visit conversation's working record (states 310-319). The WRITE-side
    # rule applies: `handlers/sales/visit.py` stamps it, so a menu tap must
    # drop it. The VISIT itself stays open server-side — abandoning is an
    # explicit button, never a side effect of walking away.
    SALES_VISIT_FLOW_KEY,
    # Nearby (states 320-321). The dict is EMPTY by design — the pin is
    # answered in one round trip, so there is no half-built record — but the
    # key is what `_require_flow` reads to tell "still in the conversation"
    # from "a menu tap cleared it", and it must be dropped by the same one
    # gesture as every other flow.
    SALES_NEARBY_FLOW_KEY,
    # The try-out basket (states 322-325). Same WRITE-side rule as the visit
    # draft above -- `handlers/sales/tryout.py` stamps it, so a menu tap must
    # drop it. Nothing is written server-side until Confirm, so dropping it
    # costs the agent only the taps.
    SALES_TRYOUT_FLOW_KEY,
    # The 📞 set-phone screen (state 327). Same WRITE-side rule:
    # `handlers/sales/outlet_phone.py` stamps it, so a menu tap must drop it.
    # Its one state reads free TEXT, and an armed draft would send the agent's
    # next message to `PUT /outlets/<id>/primary-phone`.
    SALES_SET_PHONE_FLOW_KEY,
    # The Add expense draft (states 130-132). WRITE-side rule: `handlers/delivery/expenses.py` stamps it, so a menu
    # tap must drop it -- and every Send/category button left in the scrollback is then refused out loud.
    EXPENSE_FLOW_KEY,
    # The trip Load / Return drafts (`handlers/delivery/bottle_collection.py`; the pickers' states are 133-134): the
    # numbers typed so far. WRITE-side rule: a menu tap must drop them, and the pickers' buttons left in the
    # scrollback are then refused out loud.
    LOAD_FLOW_KEY,
    RETURN_FLOW_KEY,
    # The handover count after the Load ✅ (the `stock_count` picker, states 133-134 of the Load conversation), with
    # the load it opens. Same WRITE-side rule.
    STOCK_COUNT_PICKER_KEY,
    # The 🚚 Give's van-stock branch (the recipient list and the `stock_send` picker, states of the hand-over
    # conversation) and the receiver's blind count (the `stock_receive` picker, states 133-134 of its own
    # conversation). Same WRITE-side rule.
    STOCK_GIVE_FLOW_KEY,
    STOCK_SEND_PICKER_KEY,
    STOCK_RECEIVE_PICKER_KEY,
    # The ✍️ case explanation (state 140). WRITE-side rule: `handlers/delivery/van_stock.py` stamps it.
    STOCK_EXPLANATION_FLOW_KEY,
    'new_address',
    'new_tryout',
    'new_tryout_products',
    'available_products',
    'selecting_product_id',
    'adding_address_for',
    # The saved addresses the backend named when it asked "possible duplicate?" (`manage_address.py`, state 45).
    # WRITE-side rule: the add-address conversation stamps it, so a menu tap must drop it.
    'address_duplicate',
    'managing_addresses_for',
    # -- Inline-keyboard flows whose entire record is a loose key.  Nothing
    #    cleared these before, so an abandoned flow stayed armed with numbers
    #    measured at the moment it opened:
    #      * `pending_transfer_flow` keeps a bottle transfer alive: stamped by
    #        `start_transfer_bottles` with the trip's lines and empties as the
    #        backend published them (each line's `transferable`), its
    #        `transferable_any` (what the send screen shows; the backend caps the
    #        send) and the colleagues' names, and checked by every colleague and
    #        send-screen tap, so a button left in the chat is refused once the
    #        driver walks away;
    #      * `pending_transfer_receiver_id` names the colleague the bottles go
    #        to, chosen from a list that may be hours old, and
    #        `SEND_PICKER_KEY` is the send picker, the numbers typed so far;
    #      * the `pending_confirm_transfer_*` keys are the receiver-side mirror:
    #        the transfer being counted, and `COUNT_PICKER_KEY`, the count
    #        picker over its asked lines (the numbers typed so far);
    #      * `pending_join_session_id` / `pending_invite_driver_id` are the
    #        co-driver flows' breadcrumbs. --
    'pending_transfer_flow',
    'pending_transfer_receiver_id',
    SEND_PICKER_KEY,
    'pending_confirm_transfer_id',
    COUNT_PICKER_KEY,
    'pending_join_session_id',
    'pending_invite_driver_id',
    # Stamped by `initiate_status_change`. Its `flow_address_id` is what the three
    # status PUTs send (R10). Dropped with the flow, like every key here.
    'pending_status',
)

# The flows that arm the active-flow mirror: exactly the keys `mark_active` is called
# with (the at-door cash flow, the reconciliation hand-off, a COD collection, a bottle
# collection, a try-out pick-up). A subset of the list above. Read by `leave_stop_flow`
# (a stop leaving the driver's list, ⬅️ Back at the door), which keeps the mirror only while
# one of these is still armed; tests/staff_bot/test_webhook_route_updated_cancelled_stop.py
# checks the set against every `mark_active` call in the source. Every `mark_active` call must
# pass its flow name as a literal string (positional or `flow_name=`); the test fails on any call
# whose name it cannot read, so a computed name cannot slip past it.
ACTIVE_FLOW_MARKER_KEYS = (
    'pending_delivery_cash_flow',
    'pending_reconciliation_flow',
    'pending_cod_collection_flow',
    'pending_bottle_collection_flow',
    'tryout_pickup_task_id',
)


# The at-door flow's keys. Each carries the `delivery_id` of the stop it was armed for.
STOP_FLOW_KEYS = ('pending_status', 'pending_delivery_cash_flow')


async def leave_stop_flow(user_data, telegram_id: int, bot, delivery_id: int) -> List[str]:
    """Clear ONE stop's at-door flow: the `STOP_FLOW_KEYS` naming `delivery_id`, and nothing else.

    A key armed for another stop (its bottle prompt or cash step, its status confirm) is left as it is. The
    active-flow mirror and the deferred offers (`clear_and_drain`) go only when this stop's flow was cleared and no
    flow in `ACTIVE_FLOW_MARKER_KEYS` is still armed (another stop's at-door cash flow, a COD or bottle collection,
    the reconciliation hand-off, a try-out pick-up): that flow owns the mirror, and its own exit releases it.

    Shared by the stop that left the driver's list (`webhook_server._leave_dropped_stop`) and ⬅️ Back at the door
    (`StatusUpdateHandler.leave_door_flow`), so the two leave a stop by the same rule. Returns the keys it cleared.
    """
    cleared = [key for key in STOP_FLOW_KEYS if (user_data.get(key) or {}).get('delivery_id') == delivery_id]
    for key in cleared:
        user_data.pop(key, None)
    if cleared and not any(user_data.get(key) for key in ACTIVE_FLOW_MARKER_KEYS):
        await clear_and_drain(telegram_id, bot, language=user_data.get('language'))
    return cleared


def driver_is_mid_flow(user_data: Mapping) -> bool:
    """Is the staff member in the middle of something the next tap or text belongs to?

    Armed when any flow the text router owns is live: an active-flow marker, an optimize waiting for its location,
    the shared-place note prompt, or a trip picker's draft. Not `pending_status`: it lingers after every status change
    until the next menu tap. Read by the location nudge, which must never interrupt a flow. The handler modules are
    imported here, not at the top, because both import this module.
    """
    from staff_bot.handlers.delivery.bottle_collection import BottleCollectionHandler
    from staff_bot.handlers.delivery.shared_place import PENDING_NOTE_KEY

    keys = (
        *ACTIVE_FLOW_MARKER_KEYS,
        'pending_optimize_after_location',
        PENDING_NOTE_KEY,
        *BottleCollectionHandler.PICKER_DRAFT_KEYS.values(),
    )
    return any(user_data.get(key) for key in keys)


async def clear_pending_flows(context, update=None) -> None:
    """THE clean-up for leaving a flow: drop every `context.user_data` key a flow
    owns AND the Redis mirror, draining any deferred pool-insertion suggestions.

    One function, one key list (`PENDING_FLOW_USER_DATA_KEYS`), called from every
    exit — the conversation menu escape, the catch-all text router, `/cancel`,
    `/start`, and each navigation landing screen — so "the staff member left"
    cannot mean two different things depending on which screen they left from.

    Duck-typed on PTB's `context`/`update` to stay import-light. Best-effort:
    safe to call when Redis is unconfigured (the drain degrades to a no-op).
    """
    user_data = getattr(context, 'user_data', None)
    if user_data is None:
        return
    for key in PENDING_FLOW_USER_DATA_KEYS:
        user_data.pop(key, None)
    effective_user = getattr(update, 'effective_user', None) if update is not None else None
    if effective_user is not None:
        language = user_data.get('language')
        await clear_and_drain(effective_user.id, getattr(context, 'bot', None), language=language)


def configure(redis_client: Optional[redis_async.Redis]) -> None:
    """Install the Redis client used by this module.

    Called once at bot startup with a connected `redis.asyncio.Redis` instance
    (or `None` to disable mirroring entirely — the latter is useful for tests
    and for `DISABLE_TOKEN_CACHE`-style runs).
    """
    global _redis
    _redis = redis_client


def is_enabled() -> bool:
    return _redis is not None


async def mark_active(telegram_id: int, flow_name: str) -> None:
    """Mirror the fact that `telegram_id` is now in `flow_name`.

    Safe to call repeatedly — overwrites the existing marker and refreshes
    the TTL.  Failures are logged + reported but never raised.
    """
    if _redis is None:
        return
    try:
        key = RedisKeyspace.staff_bot_active_flow(int(telegram_id))
        await _redis.set(key, flow_name, ex=get_setting("STAFF_BOT_ACTIVE_FLOW_TTL_SECONDS"))
    except Exception as exc:
        report_redis_failure("staff_bot.flow_state.mark_active", str(exc), tier="cache")


async def clear_active(telegram_id: int) -> None:
    """Remove the active-flow marker. Idempotent."""
    if _redis is None:
        return
    try:
        key = RedisKeyspace.staff_bot_active_flow(int(telegram_id))
        await _redis.delete(key)
    except Exception as exc:
        report_redis_failure("staff_bot.flow_state.clear_active", str(exc), tier="cache")


async def get_active_flow(telegram_id: int) -> Optional[str]:
    """Read the active-flow marker.

    Returns the flow name if set, `None` if absent or on Redis failure
    (failure-mode is "proceed as not-in-flow" — see module docstring).
    """
    if _redis is None:
        return None
    try:
        key = RedisKeyspace.staff_bot_active_flow(int(telegram_id))
        return await _redis.get(key)
    except Exception as exc:
        report_redis_failure("staff_bot.flow_state.get_active_flow", str(exc), tier="cache")
        return None


async def queue_pool_suggestion(telegram_id: int, payload: Dict[str, Any]) -> bool:
    """Defer a pool-insertion suggestion until the user's next idle moment.

    Uses LPUSH + LTRIM so the newest N suggestions survive a backlog; older
    ones drop on the floor (they're stale by the time the user is free).

    Returns True if queued, False if Redis is unavailable.
    """
    if _redis is None:
        return False
    try:
        key = RedisKeyspace.staff_bot_pool_suggestion_queue(int(telegram_id))
        serialized = json.dumps(payload, separators=(",", ":"), default=str)
        async with _redis.pipeline(transaction=False) as pipe:
            pipe.lpush(key, serialized)
            pipe.ltrim(key, 0, get_setting("STAFF_BOT_POOL_SUGGESTION_QUEUE_MAX") - 1)
            pipe.expire(key, get_setting("STAFF_BOT_POOL_SUGGESTION_TTL_SECONDS"))
            await pipe.execute()
        return True
    except Exception as exc:
        report_redis_failure(
            "staff_bot.flow_state.queue_pool_suggestion", str(exc), tier="cache"
        )
        return False


async def drain_pool_suggestions(telegram_id: int) -> List[Dict[str, Any]]:
    """Pop and return every queued suggestion for this user.

    Atomic via a pipeline (`LRANGE 0 -1` + `DEL`). Returns oldest-to-newest
    so the caller can dispatch them in arrival order.
    """
    if _redis is None:
        return []
    key = RedisKeyspace.staff_bot_pool_suggestion_queue(int(telegram_id))
    try:
        async with _redis.pipeline(transaction=True) as pipe:
            pipe.lrange(key, 0, -1)
            pipe.delete(key)
            results = await pipe.execute()
    except Exception as exc:
        report_redis_failure(
            "staff_bot.flow_state.drain_pool_suggestions", str(exc), tier="cache"
        )
        return []

    raw_items = results[0] or []
    suggestions: List[Dict[str, Any]] = []
    # LRANGE returns newest-first because we LPUSH; reverse for chronological.
    for raw in reversed(raw_items):
        try:
            suggestions.append(json.loads(raw))
        except Exception:
            logger.debug("Skipping malformed queued suggestion: %r", raw)
    return suggestions


async def clear_and_drain(telegram_id: int, bot, language: Optional[str] = None) -> None:
    """Convenience: drop the active-flow marker AND deliver any deferred
    pool-insertion suggestions through `bot.send_message`.

    Called from every flow-exit point (success, cancel, error). `bot` is the
    `telegram.Bot` instance from `context.bot` or `Application.bot` —
    passing it here keeps this module dependency-free of PTB types.

    Renders through `staff_bot.utils.offers.build_offer` -- the SAME builder
    the live webhook path uses -- so the copy and callback data for a
    drained suggestion can never drift from the live one (CLAUDE.md SSOT).
    Lazy-imports telegram (via `offers`) to keep test suites that mock the
    bot light.
    """
    await clear_active(telegram_id)
    payloads = await drain_pool_suggestions(telegram_id)
    if not payloads or bot is None:
        return

    # Lazy import: keeps `flow_state` importable in test environments that
    # don't have python-telegram-bot installed.
    from staff_bot.i18n import i18n
    from staff_bot.utils import offers

    if language is None:
        try:
            language = await i18n.get_user_language(int(telegram_id))
        except Exception:
            language = 'en'

    for payload in payloads:
        delivery_id = payload.get('delivery_id')
        if not delivery_id:
            continue
        try:
            text, keyboard = offers.build_offer(payload, language)
            # Deferred, therefore non-urgent by definition: a drained offer
            # never pings, even a diversion shape that would have pinged if
            # sent live (Task 10 brief, "Rules that must hold").
            await bot.send_message(
                chat_id=int(telegram_id), text=text, reply_markup=keyboard,
                disable_notification=True,
            )
        except Exception as exc:
            logger.warning(
                f"Failed to deliver deferred pool suggestion "
                f"to {telegram_id} (delivery={delivery_id}): {exc}"
            )
