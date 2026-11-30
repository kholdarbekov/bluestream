"""The new-order push messages of each delivery, so that the copies the other drivers hold can be taken back
(button audit B-15).

The webhook's new-order handler (`StaffWebhookServer.new_order_handler`) sends one push per eligible driver and
`remember`s each copy right after it lands: a Redis hash of telegram id -> message id (plus the order's number) under
`RedisKeyspace.staff_bot_new_order_pushes(delivery_id)`, its 24 h TTL set in the same transaction. After a successful
accept, from the push or the pool, `retract_others` edits every other copy to "already taken" (naming the order) with
no buttons, and leaves only who took it (`taken_by`, 24 h). A copy recorded after that (the accept landed while the
broadcast was still sending) finds `taken_by` in the same transaction that records it and is taken back at once.
`taken_by` speaks for one broadcast only: each new broadcast of the delivery starts by dropping it (`begin_broadcast`),
because the backend broadcasts a delivery only while drivers can claim it (an accepted order back in the pool, a held or
failed one released on its new day), and its copies must keep their Accept.

Same Redis, same degraded path as `route_card_state`: configured with the TokenManager's client by `StaffBot`, and
with None (Redis unreachable) every call is a no-op. A copy that is not taken back keeps its Accept, which the accept
endpoint still refuses, as it did before this module. Failures are reported, never raised: an accept that succeeded
must never read as failed because a colleague's message could not be edited.
"""
from __future__ import annotations

import logging
from typing import Optional

from shared.redis_failure import report_redis_failure
from shared.redis_keyspace import RedisKeyspace
from staff_bot.i18n import i18n

logger = logging.getLogger(__name__)

PUSHES_TTL_SECONDS = 24 * 3600
# The hash's fields beside the telegram ids (which are all digits): the order's number, for the "already taken" copy,
# and who took the order once someone did.
ORDER_NUMBER_FIELD = "order_number"
TAKEN_FIELD = "taken_by"

_redis = None


def configure(redis_client) -> None:
    """Install the redis.asyncio client, or None to turn the ledger off."""
    global _redis
    _redis = redis_client


async def begin_broadcast(delivery_id: int) -> None:
    """A new broadcast of `delivery_id` is about to be sent: drop who took the order last time (`taken_by`), so the new
    copies keep their Accept. Copies of an earlier broadcast nobody accepted stay recorded, and are taken back by the
    next accept like the new ones."""
    if _redis is None:
        return
    try:
        await _redis.hdel(RedisKeyspace.staff_bot_new_order_pushes(int(delivery_id)), TAKEN_FIELD)
    except Exception as exc:
        report_redis_failure("staff_bot.new_order_pushes.begin_broadcast", str(exc), tier="cache")


async def remember(
    bot, delivery_id: int, telegram_id: int, message_id: int, *, order_number: Optional[str] = None,
) -> None:
    """Record one push copy just sent for `delivery_id`, with the key's TTL, in one transaction. When the order was
    taken during this broadcast, before this copy was recorded (`taken_by` already there), the copy is taken back at
    once."""
    if _redis is None:
        return
    key = RedisKeyspace.staff_bot_new_order_pushes(int(delivery_id))
    mapping = {str(telegram_id): str(message_id)}
    if order_number:
        mapping[ORDER_NUMBER_FIELD] = str(order_number)
    try:
        async with _redis.pipeline(transaction=True) as pipe:
            pipe.hset(key, mapping=mapping)
            pipe.expire(key, PUSHES_TTL_SECONDS)
            pipe.hget(key, TAKEN_FIELD)
            _set, _expire, taken_by = await pipe.execute()
    except Exception as exc:
        report_redis_failure("staff_bot.new_order_pushes.remember", str(exc), tier="cache")
        return
    if taken_by is not None and str(taken_by) != str(telegram_id):
        await _take_back(bot, delivery_id, telegram_id, message_id, order_number)


async def retract_others(bot, delivery_id: int, accepted_by: Optional[int]) -> None:
    """`delivery_id` was just accepted by `accepted_by`: every other push copy becomes "already taken", without
    buttons, in its reader's language. Edit failures (a deleted message, a blocked bot) are logged and skipped."""
    if _redis is None:
        return
    key = RedisKeyspace.staff_bot_new_order_pushes(int(delivery_id))
    try:
        async with _redis.pipeline(transaction=True) as pipe:
            pipe.hgetall(key)
            pipe.delete(key)
            pipe.hset(key, mapping={TAKEN_FIELD: '' if accepted_by is None else str(accepted_by)})
            pipe.expire(key, PUSHES_TTL_SECONDS)
            entries, *_rest = await pipe.execute()
    except Exception as exc:
        report_redis_failure("staff_bot.new_order_pushes.retract_others", str(exc), tier="cache")
        return
    entries = entries or {}
    order_number = entries.get(ORDER_NUMBER_FIELD)
    for raw_tid, raw_message_id in entries.items():
        if not str(raw_tid).isdigit():
            continue
        if accepted_by is not None and int(raw_tid) == int(accepted_by):
            continue
        await _take_back(bot, delivery_id, raw_tid, raw_message_id, order_number)


async def _take_back(bot, delivery_id, telegram_id, message_id, order_number: Optional[str]) -> None:
    """Edit one push copy to "already taken" (plain text, as the push's edit has always been), naming the order when
    its number is known (a ledger written before the number was kept has none)."""
    try:
        telegram_id = int(telegram_id)
        language = await i18n.get_user_language(telegram_id)
        text = (
            i18n.get('staff.delivery.already_taken_order', language, order_number=order_number)
            if order_number else i18n.get('staff.delivery.already_taken', language)
        )
        await bot.edit_message_text(chat_id=telegram_id, message_id=int(message_id), text=f"❌ {text}")
    except Exception as exc:
        logger.info("Could not retract new-order push %s for delivery %s: %s", telegram_id, delivery_id, exc)
