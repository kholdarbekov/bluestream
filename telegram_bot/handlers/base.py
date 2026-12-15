"""
Base handler class with shared error handling for Telegram bot handlers.
"""
import logging
from types import SimpleNamespace
from typing import Any, Awaitable, Callable
from telegram import Message, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from shared.telegram_answered_callbacks import answer_can_carry, callback_already_answered

from api_client import order_refusal_code
from i18n import i18n
from menu_keyboard import assert_editable_markup, send_menu_keyboard
from database import db_manager, BotUserRepository
from flow_exit import put_the_menu_back
from handlers.errors import (
    BotAPIError,
    BotAuthError,
    BotError,
    BotNetworkError,
    BotValidationError,
)

logger = logging.getLogger(__name__)

# The refusal codes the bot words itself, in the customer's language (`BaseHandler._refusal_text`): the backend's own
# sentence for them is English.
# ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE: the order's address is outside the delivery zone or has no pin (zone-refusal
# plan 2026-12-14 §4.1); `confirm_order` shows it as an alert and opens the address picker again.
ORDER_ADDRESS_OUTSIDE_ZONE_CODE = "ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE"
REFUSAL_COPY = {
    "ORDER_STOCK_UNAVAILABLE": "telegram.products.out_of_stock",
    ORDER_ADDRESS_OUTSIDE_ZONE_CODE: "telegram.orders.address_outside_delivery_zone",
}


async def ack_tap(query: Any, text: str | None = None, **kwargs) -> bool:
    """Dismiss the spinner on a tap — and never let that cost the work.

    Telegram discards callback queries after ~60s and refuses a late
    ``answerCallbackQuery`` with "query is too old and response timeout
    expired or query id is invalid". That is routine, not exceptional:
    every redeploy ends with Telegram redelivering the taps that piled up
    while the bot was down, so the first taps a restarted bot processes are
    frequently already expired.

    The ack only stops the spinner in the customer's client. The fetch and
    the render that follow it are the reason they tapped. An ack allowed to
    escape into a handler's ``except Exception`` turns a cosmetic failure
    into a flow failure: nothing is fetched, nothing is drawn, and the
    global error handler's one user-facing action fails for exactly the same
    reason. From the customer's side that is a screen that never opens, with
    no error to report.

    Telegram shows only the first answer to a tap, so ``text`` on a tap that
    is already answered (``callback_already_answered``) is never seen: it is
    still sent, and logged as a WARNING so the call site can be found. An
    error belongs in :func:`reply_error`, which never spends text that way.

    Returns True when Telegram accepted the ack, False when there was no
    callback query to answer or Telegram refused it. Callers that only want
    the spinner to stop can ignore the result; the point is that they keep
    running.
    """
    if query is None:
        return False

    if text is not None and callback_already_answered(query):
        logger.warning("A text answer to tap %s, which is already answered, will not be shown", query.id)

    try:
        # Forward exactly what the caller passed, so a caller's contract
        # with Telegram (and with the tests pinning it) is unchanged.
        if text is None:
            await query.answer(**kwargs)
        else:
            await query.answer(text, **kwargs)
        return True
    except Exception as exc:
        # INFO, not WARNING: an expired callback is Telegram working as
        # designed, and the handler carries on regardless.
        logger.info("Callback ack refused (cosmetic; the handler continues): %s", exc)
        return False


async def reply_error(update: Any, text: str, *, show_alert: bool = False) -> None:
    """Tell the customer `text` where they will see it. The one door for every error reply.

    - A tap whose popup slot is free and whose text fits (``answer_can_carry``) gets the toast, as an alert with
      `show_alert`. A refused toast still spends the tap, so the text then comes as a message.
    - Any other tap: a quiet ack when it is still unanswered (the spinner stops), then `text` as a chat message to
      ``update.effective_chat``, with no parse mode and no keyboard, so backend text with markup characters
      (``<b>``, ``&``, ``*_``) arrives verbatim. An update with no chat (an inline-mode message) gets nothing,
      and a WARNING.
    - A message or an edited message gets a reply.

    Never raises: a failure (the customer blocked the bot, say) is logged at ERROR and the handler carries on.
    """
    try:
        query = getattr(update, "callback_query", None)
        if query is not None:
            if answer_can_carry(query, text):
                if await ack_tap(query, text, **({"show_alert": True} if show_alert else {})):
                    return
            elif not callback_already_answered(query):
                await ack_tap(query)
            chat = getattr(update, "effective_chat", None)
            if chat is None:
                logger.warning("No chat to send the error reply to; the customer is not told")
                return
            await query.get_bot().send_message(chat_id=chat.id, text=text)
            return

        message = getattr(update, "message", None) or getattr(update, "edited_message", None)
        if message is not None:
            await message.reply_text(text)
        else:
            logger.warning("No tap or message to send the error reply to; the customer is not told")
    except Exception as exc:
        logger.error("Failed to deliver the error reply to the customer: %s", exc)


class BaseHandler:
    """Base class for bot handler groups with shared error handling and user repository."""

    def __init__(self):
        self.user_repo = BotUserRepository(db_manager)

    @staticmethod
    def as_message_update(update: Update):
        """A message-shaped view of a tap, so the next screen is a NEW message.

        Handlers that render by replying (checkout, cart) edit the tapped message when they
        see a callback query. Wrapping the tap hides the query, so the tapped message (a
        reminder, the Products screen) is never edited or deleted. PTB 22.3 gives no
        `effective_message` for an inline or inaccessible callback message; such an update is
        returned unchanged. It acks nothing: the caller acks first.
        """
        message = update.effective_message
        if message is None:
            return update
        return SimpleNamespace(
            effective_user=update.effective_user,
            callback_query=None,
            message=message,
        )

    async def _ack(self, query: Any, text: str | None = None, **kwargs) -> bool:
        """:func:`ack_tap`, for every handler group: dismiss the spinner, and never let that cost the work."""
        return await ack_tap(query, text, **kwargs)

    async def _ack_failed_call(self, update: Update, response: Any, language: str, *, operation: str) -> None:
        """Answer a tap whose backend call failed for a reason the button does not branch on.

        `response.error` is technical text the customer can do nothing with, and it is English:
        the API client's 'HTTP 502', 'Connection failed after 3 retries: ...', 'Request timed out
        ...', 'Service temporarily unavailable (circuit breaker open)', or the backend's own
        `message` (a 429's "Rate limit exceeded ..."). It goes to the log; the customer reads the
        seeded `telegram.error.generic` in their own language (final review E2), through
        :func:`reply_error`, so it is seen whether or not the tap was answered first. The message
        keeps its buttons, because nothing was answered: the customer can tap again. One expression
        for every inline-button flow that answers this way (the reorder-reminder Later/Stop buttons,
        the agent-order proposal, the payment picker and the add-on row).
        """
        await reply_error(update, self._failed_call_text(response, language, operation=operation))

    @staticmethod
    def _log_failed_call(response: Any, operation: str) -> None:
        """The one log line for a failed backend call: operation, status and the backend's text."""
        logger.warning(
            "%s: the backend call failed (status %s): %s",
            operation,
            getattr(response, "status_code", None),
            getattr(response, "error", None),
        )

    @staticmethod
    def _failed_call_text(response: Any, language: str, *, operation: str) -> str:
        """The one sentence a failed backend call shows the customer (the seeded `telegram.error.generic`); the
        technical detail goes to the log. Shared by :meth:`_ack_failed_call` and every screen that words the same
        refusal itself."""
        BaseHandler._log_failed_call(response, operation)
        return i18n.get('telegram.error.generic', language)

    @classmethod
    def _refusal_text(cls, response: Any, language: str, *, operation: str) -> str:
        """What a refused backend call says, with one log line (:meth:`_log_failed_call`):

        * a refusal code the bot words itself (`REFUSAL_COPY`) is that seeded sentence, in the customer's language: a
          sold-out line (`ORDER_STOCK_UNAVAILABLE`, a 400 whose backend sentence is English) reads
          `telegram.products.out_of_stock`, on the add-on row and at Confirm alike;
        * a 409 carrying the backend's own sentence is that sentence (a business rule refusing the tap);
        * anything else is :meth:`_failed_call_text`.

        The code is read from either envelope (:meth:`_refusal_code`)."""
        copy_key = REFUSAL_COPY.get(cls._refusal_code(response))
        if copy_key is not None:
            cls._log_failed_call(response, operation)
            return i18n.get(copy_key, language)
        if getattr(response, "status_code", None) == 409 and getattr(response, "error", None):
            cls._log_failed_call(response, operation)
            return response.error
        return cls._failed_call_text(response, language, operation=operation)

    @classmethod
    def _refusal_code(cls, response: Any) -> str | None:
        """A refused call's code, from either envelope the backend answers with: top level on an
        `@handle_api_exception` route (:meth:`_response_error_code`: `POST /cart/items`), under `data` on the
        customer's order routes (`order_refusal_code`: `POST /orders/`)."""
        return cls._response_error_code(response) or order_refusal_code(response)

    async def _arm_awaiting_input(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, telegram_id: int, awaiting_input: str,
        **companions: Any,
    ) -> None:
        """Arm a typed-answer prompt from a screen that is no flow exit (`BotUserRepository.arm_awaiting_input`).

        bot_state holds one prompt, so this one replaces whatever was armed. When that was Edit location's
        (`relocate_address`), its location keyboard is still up in place of the bottom one, and a pin from its Share
        button would no longer move anything: it would be filed to the Support Inbox in silence. So the bottom
        keyboard goes back, silently, the way `ProfileHandlers._leave_address_edit_prompts` puts it back.
        """
        replaced = await self.user_repo.arm_awaiting_input(telegram_id, awaiting_input, **companions)
        if replaced == 'relocate_address' and awaiting_input != 'relocate_address':
            await put_the_menu_back(update, context, telegram_id)

    async def _delete_callback_message(self, query: Any) -> bool:
        """Drop the bubble a tap came from — and never let that cost the work.

        The third member of the family beside :meth:`_ack` and
        :meth:`_edit_or_replace_callback_message`, and it exists for the same
        reason: deleting is TIDY-UP, the render that follows is the work, and a
        bare ``delete()`` puts them in the same fate.

        Telegram refuses ``deleteMessage`` routinely and for reasons the bot
        cannot control: "Message can't be deleted for everyone" past the ~48h
        window, and "Message to delete not found" when the customer removed it
        first. Neither says anything about whether the screen the customer
        asked for can be drawn.

        Reported from the running dev bot on 2026-08-22: a category tap on a
        PHOTO message — which cannot be edited to text, so the handler deletes
        and re-sends — hit the 48h window, the BadRequest escaped into
        ``category_handler``'s blanket except, and the customer got an error
        toast instead of the products. Deterministically, for that message.

        Returns True when Telegram accepted the delete, so a caller that must
        know (for instance to choose between replying and editing) can ask.
        """
        if query is None:
            return False

        try:
            await query.delete_message()
            return True
        except Exception as exc:
            # INFO, not WARNING: an undeletable bubble is Telegram working as
            # designed, and the handler carries on regardless.
            logger.info("Could not delete the callback message (cosmetic): %s", exc)
            return False

    @staticmethod
    def _is_entity_parse_error(exc: BaseException) -> bool:
        """The one rule for "Telegram refused the markup".

        Telegram words every such refusal "can't parse entities: ...". Any other
        BadRequest (message too long, chat not found, bad button data, message
        to edit not found) does not depend on ``parse_mode``, so a plain-text
        retry would fail identically and must not be attempted.
        """
        return isinstance(exc, BadRequest) and "can't parse entities" in str(exc).lower()

    @staticmethod
    async def _reply_markdown_or_plain(
        message,
        text: str,
        reply_markup=None,
        *,
        parse_mode: str | None = 'Markdown',
    ) -> Message:
        """Send `text` with `parse_mode`, falling back to plain text if Telegram can't parse it.

        Escaping the interpolated geocoder string fixes the hazard we know
        about; it cannot fix the one we do not. The cost of being wrong here is
        total — a refused prompt used to end the conversation, leaving the
        customer on a dead screen with no way to self-rescue, because
        re-sharing the pin re-runs the same deterministic failure. Losing the
        bold is a much smaller price than losing the flow.

        Only a markup refusal is retried (``_is_entity_parse_error``); every
        other BadRequest propagates, because a plain resend cannot cure it.
        """
        kwargs: dict[str, Any] = {}
        if reply_markup is not None:
            kwargs["reply_markup"] = reply_markup
        if parse_mode is not None:
            kwargs["parse_mode"] = parse_mode
        try:
            return await message.reply_text(text=text, **kwargs)
        except BadRequest as exc:
            if parse_mode is None or not BaseHandler._is_entity_parse_error(exc):
                raise
            logger.warning("%s prompt refused (%s); resending as plain text", parse_mode, exc)
            kwargs.pop("parse_mode")
            return await message.reply_text(text=text, **kwargs)

    async def _edit_or_replace_callback_message(
        self,
        query: Any,
        text: str,
        reply_markup: Any = None,
        parse_mode: str | None = None,
    ) -> Message | None:
        """Edit callback text when possible, otherwise replace the message with a text reply.

        Returns the message now showing ``text`` — the edited one, or the
        replacement — for callers that need to know which bubble holds the
        screen (the quantity screen records it so a typed number can replace
        it). Callers that do not care ignore it.

        A refused-markup edit is retried once as plain text before anything is
        replaced. A replacement is SENT before the old bubble is deleted, so a
        send that fails leaves the old screen in place instead of nothing.
        """
        assert_editable_markup(reply_markup)
        kwargs = {"text": text}
        if reply_markup is not None:
            kwargs["reply_markup"] = reply_markup
        if parse_mode is not None:
            kwargs["parse_mode"] = parse_mode

        edit_exc: Exception
        try:
            edited = await query.edit_message_text(**kwargs)
            # `True` instead of a Message only for inline-mode messages.
            return edited if isinstance(edited, Message) else getattr(query, "message", None)
        except Exception as exc:
            edit_exc = exc

        if parse_mode is not None and self._is_entity_parse_error(edit_exc):
            logger.warning(
                "Telegram refused the %s markup; retrying the edit as plain text: %s", parse_mode, edit_exc
            )
            kwargs.pop("parse_mode")
            parse_mode = None
            try:
                edited = await query.edit_message_text(**kwargs)
                return edited if isinstance(edited, Message) else getattr(query, "message", None)
            except Exception as exc:
                edit_exc = exc

        reason = str(edit_exc).lower()
        if isinstance(edit_exc, BadRequest) and "message is not modified" in reason:
            # The message already shows exactly this content; nothing to do.
            return getattr(query, "message", None)
        if isinstance(edit_exc, BadRequest) and "there is no text in the message" in reason:
            # Expected for media (photo/caption) messages: replace below.
            logger.info("Callback message has no editable text; replacing message: %s", edit_exc)
        else:
            logger.warning("Failed to edit callback message text; falling back to replace message: %s", edit_exc)

        message = getattr(query, "message", None)
        if not message:
            raise edit_exc

        # Send first: if this raises, the old message is untouched.
        sent = await self._reply_markdown_or_plain(message, text, reply_markup, parse_mode=parse_mode)

        try:
            await message.delete()
        except Exception as delete_exc:
            logger.warning("Failed to delete callback message after replacement send: %s", delete_exc)

        return sent

    async def _show(
        self,
        update: Any,
        text: str,
        *,
        reply_markup: Any = None,
        parse_mode: str | None = None,
    ) -> Message | None:
        """Draw a screen: on the tapped message, or as a new message when nothing was tapped.

        A tap edits (or replaces) the message it came from, through
        :meth:`_edit_or_replace_callback_message`. A `/start order_<id>` deep
        link arrives as a message, with no bubble of ours to edit, so the screen
        is sent as a reply, falling back to plain text if Telegram refuses the
        markup. One door, so a screen opened both ways is drawn the same.
        """
        query = getattr(update, "callback_query", None)
        if query is not None:
            return await self._edit_or_replace_callback_message(
                query, text, reply_markup=reply_markup, parse_mode=parse_mode,
            )
        message = getattr(update, "effective_message", None) or update.message
        return await self._reply_markdown_or_plain(message, text, reply_markup, parse_mode=parse_mode)

    async def _ensure_loyalty_eligible(self, update, context, telegram_id, language) -> bool:
        """Block loyalty actions for ineligible users: the notice, sent with the bottom menu.

        The menu follows eligibility, so the keyboard that comes with the notice has no
        Aqua Club button. Sent as a new message for a tap and a typed label alike: an
        edit can never carry that keyboard.

        Returns True when the user may proceed, False when blocked (caller returns).
        """
        import eligibility

        if await eligibility.is_loyalty_eligible(telegram_id):
            return True

        query = getattr(update, "callback_query", None)
        if query is not None:
            await self._ack(query)
        await send_menu_keyboard(
            context.bot, update.effective_chat.id, telegram_id,
            i18n.get('telegram.loyalty.not_available', language), language,
        )
        return False

    async def _resolve_language(self, update: Update) -> str:
        """Best-effort language lookup for error replies. Falls back to 'en'."""
        try:
            user = update.effective_user
            if user is not None:
                return await i18n.get_user_language(user.id)
        except Exception as e:
            logger.warning(f"Failed to resolve user language for error reply: {e}")
        return 'en'

    async def _reply_error(self, update: Update, text: str) -> None:
        """:func:`reply_error`: `text` where the customer will see it, a toast or a message."""
        await reply_error(update, text)

    async def _reply_error_on_tapped_message(self, update: Update, text: str) -> None:
        """`_reply_error` for a prompt whose tap was answered first: the tapped message is edited to `text`.

        Its buttons answered nothing, so they go with the edit. When Telegram refuses the edit and the replacement
        (`_edit_or_replace_callback_message`), `text` comes through :func:`reply_error`.
        """
        try:
            await self._edit_or_replace_callback_message(update.callback_query, text)
        except Exception as e:
            logger.warning("Could not show the error on the tapped message; sending it to the chat: %s", e)
            await reply_error(update, text)

    @staticmethod
    def _response_error_code(response) -> str | None:
        """The structured `error_code` off a failed APIResponse, or None.

        `@handle_api_exception` puts it at the TOP level of the error body
        (business_app/utils/error_handlers.py:76-77), and `_make_request` hands the whole body
        back as `APIResponse.data`. The other envelope, `validation_error_response`, nests it
        under `data.error_code`: reading that shape here would make a branch dead in
        production while a fabricated test payload kept it green.
        """
        body = getattr(response, 'data', None)
        if not isinstance(body, dict):
            return None
        return body.get('error_code')

    @staticmethod
    def _response_reason_code(response) -> str | None:
        """The `reason_code` a refused write carries, or None when it has none."""
        return BaseHandler._response_detail(response, 'reason_code')

    @staticmethod
    def _response_detail(response, field: str) -> str | None:
        """A text field a refused write carries (`reason_code`, `refusal_copy`), or None when it has none.

        DEPTH MATTERS: the order routes answer through `error_response(..., data={...})`,
        so the field sits at `data.<field>` of the body, and `_make_request` hands
        the whole error body back as `APIResponse.data`.
        """
        body = getattr(response, 'data', None)
        detail = body.get('data') if isinstance(body, dict) else None
        value = detail.get(field) if isinstance(detail, dict) else None
        return value if isinstance(value, str) and value else None

    async def _settle_callback_message(self, query, note: str) -> None:
        """Retire an answered message: drop its buttons, append the answer.

        Editing the text with NO `reply_markup` does both in one call, because Telegram removes
        the inline keyboard of a message edited without one. The message's own text stays as
        the record of what was answered. `note` is our own seeded copy, so it needs no escaping
        under the parse_mode='HTML' the message was sent with.

        Never lets tidy-up cost the answer, like `_ack`: the backend has already committed by
        the time this runs, and Telegram refuses `editMessageText` routinely (past the 48h
        window, a deleted message, "message is not modified"). It is deliberately NOT
        `_edit_or_replace_callback_message`, whose fallback deletes the bubble: the message is
        the record, and a refused edit is no reason to destroy it.
        """
        message = getattr(query, 'message', None)
        body = getattr(message, 'text_html', None) if message is not None else None
        try:
            await query.edit_message_text(
                text=f'{body}\n\n{note}' if body else note,
                parse_mode='HTML',
            )
        except Exception as exc:
            logger.info("Could not retire the answered message (cosmetic): %s", exc)

    async def _handle_error(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE = None,
        *,
        exc: Exception | None = None,
        operation: str | None = None,
        reply: Callable[[Update, str], Awaitable[None]] | None = None,
    ):
        """Unified error handler.

        Back-compat: callers that pass only `(update, context)` continue to work and
        receive the generic `telegram.error_occurred` reply. New callers pass the
        raised exception via `exc=` and a short `operation=` tag so we can dispatch
        by error category and emit a structured log line.

        `reply` delivers the text, `_reply_error` by default, which is seen whether or
        not the tap was answered first. `reply=` exists only for
        `_reply_error_on_tapped_message`: a prompt whose error replaces the prompt.
        """
        language = await self._resolve_language(update)

        if isinstance(exc, BotError):
            i18n_key = exc.i18n_key
            localized = i18n.get(i18n_key, language)
            # BotValidationError carries the user-presentable reason in `message`
            # and should surface it verbatim when the i18n key is generic.
            if isinstance(exc, BotValidationError) and exc.message:
                text = f"❌ {exc.message}"
            elif isinstance(exc, BotAPIError) and exc.message and i18n_key == BotAPIError.default_i18n_key:
                text = f"❌ {exc.message}"
            else:
                text = localized
        else:
            text = i18n.get('telegram.error_occurred', language)

        log_extra = {
            'operation': operation,
            'update_id': getattr(update, 'update_id', None),
            'telegram_id': getattr(update.effective_user, 'id', None) if update.effective_user else None,
            'error_type': type(exc).__name__ if exc is not None else None,
        }
        if exc is not None:
            logger.error("Bot handler error in %s: %s", operation or "unknown", exc, exc_info=exc, extra=log_extra)
        else:
            logger.error("Bot handler error in %s (no exception context)", operation or "unknown", extra=log_extra)

        await (reply or self._reply_error)(update, text)

    async def _handle_auth_error(self, update: Update, language: str):
        """Back-compat shim: prefer raising `BotAuthError` and letting `_handle_error` dispatch."""
        error_msg = i18n.get('telegram.error.auth_failed', language)

        if update.callback_query:
            await self._reply_error_on_tapped_message(update, error_msg)
            await self._ack(update.callback_query)
        else:
            await reply_error(update, error_msg)

    async def _handle_api_error(self, update: Update, error: str, language: str):
        """Back-compat shim: prefer raising `BotAPIError(error)` and letting `_handle_error` dispatch."""
        await reply_error(update, f"❌ {error}")
