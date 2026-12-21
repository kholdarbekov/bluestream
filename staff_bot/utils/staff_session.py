"""Ending a person's staff session: everything the bot keeps about a signed-in staff member, let go of in one place.

For someone whose staff role is gone. The next sign-in that succeeds starts clean (`auth_refusals.forget`).
"""
import logging
from typing import Awaitable, Optional

from telegram import Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from staff_bot.utils import auth_refusals, flow_state, location_nudge, route_card_state

logger = logging.getLogger(__name__)

# What a person reads when the office ends their session here (`/internal/staff-access-ended`), by the push's
# `reason`: a removal from staff (`left`, also a body without one) or a promotion to admin that disconnected their
# Telegram (`promoted`).
SESSION_ENDED_COPY = {
    'left': auth_refusals.SESSION_ENDING_COPY['STAFF_NO_ROLE'],
    'promoted': 'staff.telegram_disconnected',
}


async def _take_route_card(telegram_id: int) -> Optional[dict]:
    """Forget the pinned route card and return what was known of it."""
    async with route_card_state.get_lock(telegram_id):
        card = await route_card_state.load(telegram_id)
        await route_card_state.clear(telegram_id)
    return card


async def _delete_message(bot, chat_id: int, message_id: int) -> None:
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except BadRequest as exc:
        # Telegram's answer for a message that is gone already. Any other refusal leaves it in the chat.
        if "message to delete not found" not in str(exc).lower():
            raise
        logger.debug("Message %s of %s was deleted already", message_id, chat_id)


async def had_staff_session(telegram_id: int, user_data: Optional[dict]) -> bool:
    """Was this person signed in here? The stored route card answers for a session a restart of the bot wiped."""
    return bool((user_data or {}).get('authenticated') or await route_card_state.load(telegram_id))


async def end_session_if_access_ended(
    telegram_id: int, user_data: Optional[dict], error_code: Optional[str], *, token_manager=None, bot=None
) -> bool:
    """A sign-in was refused with `error_code`: end the session when the code says the person has left the staff.

    True when it ended one. The same code answers a person who never was staff: they have no session, so nothing ends.
    """
    if error_code not in auth_refusals.SESSION_ENDING_COPY or not await had_staff_session(telegram_id, user_data):
        return False
    await end_staff_session(telegram_id, user_data, token_manager=token_manager, bot=bot)
    return True


async def end_session_refused_mid_request(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """After a tap's own handlers: end a session that `StaffAPIClient` could not renew.

    The client signs in again inside a request, with no chat and no `user_data` at hand, so it only remembers the
    refusal. A sign-in that works forgets it, so a live session beside a remembered refusal is one that just ended.
    """
    user = update.effective_user
    if user is None or not (context.user_data or {}).get('authenticated') or not auth_refusals.access_ended(user.id):
        return
    await end_staff_session(
        user.id, context.user_data, token_manager=context.bot_data.get('token_manager'), bot=context.bot,
    )


async def end_staff_session(
    telegram_id: int, user_data: Optional[dict], *, token_manager=None, bot=None
) -> None:
    """Drop the session of a person who is no longer staff; only their language stays in `user_data`.

    The offers queued for them are thrown away, not delivered. With `bot`, the route card message (it shows customers'
    addresses) and the open location nudge are deleted from the chat too. Best effort: a step that fails is logged and
    the others still run. Says nothing to the person; the caller does.
    """
    async def step(name: str, action: Awaitable):
        try:
            return await action
        except Exception as exc:
            logger.warning("Ending the staff session of %s: could not %s: %s", telegram_id, name, exc)
            return None

    if user_data is not None:
        language = user_data.get('language')
        user_data.clear()
        if language:
            user_data['language'] = language

    if token_manager is not None:
        await step("drop the cached tokens", token_manager.invalidate_tokens(telegram_id))
    await step("clear the active flow", flow_state.clear_active(telegram_id))
    await step("drop the queued offers", flow_state.drain_pool_suggestions(telegram_id))
    card = await step("forget the route card", _take_route_card(telegram_id)) or {}
    nudge_message_id = await step("forget the location nudge", location_nudge.clear(telegram_id))
    auth_refusals.remember(telegram_id, 'STAFF_NO_ROLE')

    if bot is None:
        return
    # A private chat's id is the user's id.
    if card.get('message_id'):
        await step("delete the route card", _delete_message(
            bot, card.get('chat_id', telegram_id), card['message_id'],
        ))
    if nudge_message_id:
        await step("delete the location nudge", _delete_message(bot, telegram_id, nudge_message_id))
