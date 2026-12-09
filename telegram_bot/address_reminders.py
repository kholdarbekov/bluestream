"""Reminders for an idle address form, then its quiet close (spec 2026-12-08 §5, owner decisions D13, D14).

The address form has no idle timeout: manual entry is seven prompts long and customers put the phone down mid-way.
Instead, a form left alone is reminded up to three times and then closed:

* every update the address conversation handles stamps its ACTIVITY RECORD (`stamp_activity`, the conversation's
  `on_handled` hook): `user_data[ACTIVITY_KEY] = {"last_answer_at": ISO, "reminders_sent": 0..3,
  "last_reminder_at": ISO | None}`, persisted with the rest of `user_data`. It is one of the form's keys
  (`flow_exit.ADDRESS_FLOW_KEYS`), so every teardown drops it;
* a repeating JobQueue job (`sweep_address_forms`, scheduled by `bot.py::initialize`) walks the address
  conversation's OPEN keys — PTB's own conversation state is the one answer to "is the form open" — and does what
  `next_action` says is due: a reminder (`send_address_reminder`), or the close. Each form is handled under its
  chat's update lock (`PerChatSerialUpdateProcessor.holding`), re-reading its state and record there, so the sweep
  never acts on a form while the customer's own update for it is in flight;
* the reminder is a new message: one line saying the address is not saved yet, with Cancel; then the step's own
  prompt and keyboard, drawn from the step table (`handlers/address_flow.py`), or the duplicate-address prompt
  again at that step, so a tap or an answer carries on;
* the close ends the form the way a restart closes an unknown flow (`flow_conversation.close_flow`), runs the
  address teardown and sends nothing, except the bottom keyboard (silently) when the share-location keyboard was
  up. It keeps an address the pin branch already created: only Cancel deletes one;
* a reminder Telegram refuses with Forbidden (the customer blocked the bot) closes the form at once. Any other
  failed send of the reminder line is logged and left for the next sweep, and counted in the activity record
  (`line_failures`): `REMINDER_LINE_FAILURES_TO_CLOSE` in a row (a refusal that never clears, such as BadRequest
  "chat not found") close the form quietly too. A delivered line resets the count.

When (Asia/Tashkent, the knobs in `shared/business_config.py`): reminders at last answer + 3 h, 24 h, 48 h, never
within 12 h of the previous one, only from 09:00 to 21:00 (a due time outside it moves to the next 10:00, and a
reminder already due is held while the sweep's own clock is outside it, after an outage say); the close at last
answer + 72 h, never sooner than 24 h after the third reminder, at any hour (it sends nothing).

The sweep runs with no update, so it marks each user whose data it changed for saving
(`application.mark_data_for_update_persistence`); otherwise a restart would send the same reminder again (spec §1).
"""
import logging
from contextlib import nullcontext
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Optional
from zoneinfo import ZoneInfo

from telegram.error import Forbidden, TelegramError
from telegram.ext import Application, CallbackContext

from flow_conversation import FlowConversationHandler, close_flow
from flow_exit import ADDRESS_ACTIVITY_KEY, address_conversation, send_the_menu_back, shows_share_location_keyboard
from i18n import i18n
from keyboards import ProfileKeyboards
from shared.business_config import (
    ADDRESS_FORM_CLOSE_HOURS,
    ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS,
    ADDRESS_REMINDER_MIN_GAP_HOURS,
    ADDRESS_REMINDER_NIGHT_SEND,
    ADDRESS_REMINDER_OFFSETS_HOURS,
    ADDRESS_REMINDER_WINDOW_END,
    ADDRESS_REMINDER_WINDOW_START,
)
from shared.constants import DISPLAY_TIMEZONE
from utils import arm_location_request

logger = logging.getLogger('bot')

ACTIVITY_KEY = ADDRESS_ACTIVITY_KEY
TASHKENT = ZoneInfo(DISPLAY_TIMEZONE)
REMINDER_LINE_KEY = 'telegram.address.reminder_unfinished'

SWEEP_JOB_NAME = "address_form_sweep"
SWEEP_INTERVAL_SECONDS = 600
SWEEP_FIRST_SECONDS = 60

# Failed sends of the reminder line (anything but Forbidden) in a row, one per sweep, after which the form is closed
# quietly, as for a blocked bot.
REMINDER_LINE_FAILURES_TO_CLOSE = 3

REMIND = "remind"
CLOSE = "close"


def _now() -> datetime:
    """The one clock of this module; tests freeze it."""
    return datetime.now(timezone.utc)


def _clock_time(hhmm: str) -> time:
    hour, minute = (int(part) for part in hhmm.split(":"))
    return time(hour, minute)


_WINDOW_START = _clock_time(ADDRESS_REMINDER_WINDOW_START)
_WINDOW_END = _clock_time(ADDRESS_REMINDER_WINDOW_END)
_NIGHT_SEND = _clock_time(ADDRESS_REMINDER_NIGHT_SEND)


def _fresh_activity(now: datetime) -> dict:
    return {"last_answer_at": now.isoformat(), "reminders_sent": 0, "last_reminder_at": None}


def stamp_activity(update, context, state) -> None:
    """The address conversation's `on_handled` hook: the customer just acted on the form, so its clock restarts.

    A form the update ended (Cancel, a save, an exit) has its record dropped instead: its teardown ran before this
    hook, and a record must never outlive its form.
    """
    if state is None:
        context.user_data.pop(ACTIVITY_KEY, None)
        return
    context.user_data[ACTIVITY_KEY] = _fresh_activity(_now())


def _into_window(due: datetime) -> datetime:
    """`due`, or the next NIGHT_SEND when it falls outside the day window; Tashkent time."""
    local = due.astimezone(TASHKENT)
    if local.time() < _WINDOW_START:
        return datetime.combine(local.date(), _NIGHT_SEND, tzinfo=TASHKENT)
    if local.time() >= _WINDOW_END:
        return datetime.combine(local.date() + timedelta(days=1), _NIGHT_SEND, tzinfo=TASHKENT)
    return local


def next_action(activity: dict, now: datetime) -> tuple[str, datetime]:
    """What is next for a form with this activity record, and when: `("remind" | "close", due_at)`, Tashkent time.

    `now` is accepted for the sweep's symmetry; the schedule depends only on the record.
    """
    last_answer = datetime.fromisoformat(activity["last_answer_at"])
    sent = int(activity.get("reminders_sent") or 0)
    last_reminder = activity.get("last_reminder_at")
    last_reminder = datetime.fromisoformat(last_reminder) if last_reminder else None

    if sent < len(ADDRESS_REMINDER_OFFSETS_HOURS):
        due = last_answer + timedelta(hours=ADDRESS_REMINDER_OFFSETS_HOURS[sent])
        if last_reminder is not None:
            due = max(due, last_reminder + timedelta(hours=ADDRESS_REMINDER_MIN_GAP_HOURS))
        return REMIND, _into_window(due)

    due = last_answer + timedelta(hours=ADDRESS_FORM_CLOSE_HOURS)
    if last_reminder is not None:
        due = max(due, last_reminder + timedelta(hours=ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS))
    return CLOSE, due.astimezone(TASHKENT)


class ChatRenderTarget:
    """A `handlers.address_flow.RenderTarget` that sends NEW messages to a chat, with no update to answer.

    The reminder's counterpart of `ProfileHandlers._send_for`: the step's prompt goes out the same way, and
    `request_location` arms the pin prompt (`utils.arm_location_request`) before it sends the share-location
    keyboard, as every site that sends that keyboard must.
    """

    def __init__(self, bot, context: CallbackContext, chat_id: int, user_id: int):
        self._bot = bot
        self._context = context
        self._chat_id = chat_id
        self._user_id = user_id

    async def send_text(self, text: str, keyboard=None, parse_mode: Optional[str] = None) -> Any:
        return await self._bot.send_message(
            chat_id=self._chat_id, text=text, reply_markup=keyboard, parse_mode=parse_mode,
        )

    async def send_markdown_or_plain(self, text: str, keyboard=None) -> None:
        from handlers.base import BaseHandler  # the one "Markdown, else plain" rule

        async def reply_text(text, **kwargs):
            return await self._bot.send_message(chat_id=self._chat_id, text=text, **kwargs)

        await BaseHandler._reply_markdown_or_plain(SimpleNamespace(reply_text=reply_text), text, keyboard)

    async def send_location(self, latitude: float, longitude: float) -> None:
        await self._bot.send_location(chat_id=self._chat_id, latitude=latitude, longitude=longitude)

    async def request_location(self, text: str, keyboard: Any) -> None:
        # The bot's doing, not the customer's: `last_bot_interaction` stays as it was.
        await arm_location_request(self._context, self._user_id, touch_activity=False)
        await self._bot.send_message(chat_id=self._chat_id, text=text, reply_markup=keyboard, parse_mode='Markdown')


def _user_context(application: Application, chat_id: int, user_id: int) -> CallbackContext:
    return application.context_types.context(application, chat_id=chat_id, user_id=user_id)


async def _send_step_prompt(
    application: Application, chat_id: int, user_id: int, state: object, language: str,
) -> None:
    """The prompt of the step the form stands on, with its keyboard, as a new message: the step table's prompt for a
    field step (`render_prompt`), the stored duplicate prompt at `ADDRESS_DUPLICATE`, nothing for any other state."""
    from handlers.address_flow import field_for_state, render_prompt  # lazy: handlers import the bot's modules
    from handlers.conversation_states import ADDRESS_DUPLICATE
    from handlers.profile import profile_handlers

    context = _user_context(application, chat_id, user_id)
    target = ChatRenderTarget(application.bot, context, chat_id, user_id)
    if state == ADDRESS_DUPLICATE:
        await profile_handlers.redraw_duplicate_prompt(context, language, target)
        return
    field = field_for_state(state)
    if field is not None:
        await render_prompt(field, language, target, context.user_data.get('temp_address_data') or {})


async def send_address_reminder(application: Application, chat_id: int, user_id: int, state: object) -> bool:
    """Remind this customer of their open address form. False when Telegram answers Forbidden (bot blocked).

    First the reminder line with Cancel, then the step's own prompt with its keyboard (`_send_step_prompt`).

    * The line refused with Forbidden: False, and nothing more is sent.
    * The line refused with any other Telegram error: it propagates; the sweep logs it at WARNING, counts the
      failure (not a reminder) and tries again at its next run, closing the form after
      `REMINDER_LINE_FAILURES_TO_CLOSE` in a row.
    * Once the line is delivered, the reminder COUNTS AS SENT, whatever happens to the prompt: the customer has the
      reminder and its Cancel, and sending it again would repeat it. The prompt refused with Forbidden: False (the
      bot was blocked in between). With any other Telegram error: logged at WARNING. With anything else (a
      programming error): logged with `logger.exception`, at ERROR, so it reaches Sentry.
    """
    language = await i18n.get_user_language(user_id)
    try:
        await application.bot.send_message(
            chat_id=chat_id,
            text=i18n.get(REMINDER_LINE_KEY, language),
            reply_markup=ProfileKeyboards.required_field_keyboard(language),
        )
    except Forbidden:
        return False

    # The line is out: from here on the reminder counts as sent (see the docstring).
    try:
        await _send_step_prompt(application, chat_id, user_id, state, language)
    except Forbidden:
        return False
    except TelegramError as error:
        logger.warning("Address reminder for %s sent without its step prompt (state %s): %s", user_id, state, error)
    except Exception:
        logger.exception("Address reminder for %s could not draw its step prompt (state %s)", user_id, state)
    return True


async def _close_form(
    application: Application, conv: FlowConversationHandler, key: tuple[int, int], state: object, *,
    unreachable: bool,
) -> None:
    """End the form quietly: the conversation and its timer record, the form's keys, then the bottom keyboard back
    when the share-location keyboard was up (not to a chat the reminder could not reach: blocked, or refusing every
    send)."""
    from handlers.profile import profile_handlers

    chat_id, user_id = key
    close_flow(application, conv, key)
    try:
        await profile_handlers.clear_address_flow_keys(_user_context(application, chat_id, user_id), user_id)
    except Exception as error:
        logger.warning("Could not clear the closed address form for %s: %s", user_id, error)
    if shows_share_location_keyboard(state) and not unreachable:
        await send_the_menu_back(application.bot, chat_id, user_id)
    logger.info("Idle address form of %s closed%s", user_id, " (chat unreachable)" if unreachable else "")


def _in_send_window(now: datetime) -> bool:
    """Reminders go out only from WINDOW_START to (not at) WINDOW_END, Tashkent time, whenever they fell due."""
    return _WINDOW_START <= now.astimezone(TASHKENT).time() < _WINDOW_END


def _chat_lock(application: Application, chat_id: int, user_id: int):
    """The lock this chat's updates are processed under (`PerChatSerialUpdateProcessor.holding`), so the sweep never
    acts on a form while the customer's update for it is in flight, nor the other way round. An update processor
    without one (the tests' default) gets no lock."""
    holding = getattr(application.update_processor, "holding", None)
    return holding(chat_id, user_id) if holding is not None else nullcontext()


async def _sweep_one(application: Application, conv: FlowConversationHandler, key: tuple[int, int]):
    """Decide and act for one open form. Runs under the chat's lock, so what it reads is what it acts on."""
    chat_id, user_id = key
    now = _now()
    state = conv.state_of(key)
    if state is None:
        return
    user_data = application.user_data[user_id]
    activity = user_data.get(ACTIVITY_KEY)
    try:
        action, due = next_action(activity, now)
    except (TypeError, KeyError, ValueError):
        # No record (a form opened before reminders shipped) or an unreadable one: its clock starts now.
        user_data[ACTIVITY_KEY] = _fresh_activity(now)
        application.mark_data_for_update_persistence(user_ids=[user_id])
        return
    if due > now:
        return
    if action == REMIND and not _in_send_window(now):
        return  # due, but night: the first sweep inside the window sends it

    if action == CLOSE:
        await _close_form(application, conv, key, state, unreachable=False)
        return
    try:
        sent = await send_address_reminder(application, chat_id, user_id, state)
    except TelegramError as error:
        failures = int(activity.get("line_failures") or 0) + 1
        if failures >= REMINDER_LINE_FAILURES_TO_CLOSE:
            logger.warning("Address reminder for %s failed %d times in a row; closing the form: %s",
                           user_id, failures, error)
            await _close_form(application, conv, key, state, unreachable=True)
            return
        logger.warning("Address reminder for %s not sent (%d in a row); the next sweep tries again: %s",
                       user_id, failures, error)
        user_data[ACTIVITY_KEY] = {**activity, "line_failures": failures}
        application.mark_data_for_update_persistence(user_ids=[user_id])
        return
    if not sent:
        await _close_form(application, conv, key, state, unreachable=True)
        return
    user_data[ACTIVITY_KEY] = {
        **activity, "reminders_sent": int(activity.get("reminders_sent") or 0) + 1, "last_reminder_at": now.isoformat(),
        "line_failures": 0,
    }
    application.mark_data_for_update_persistence(user_ids=[user_id])


async def sweep_address_forms(context: CallbackContext) -> None:
    """The JobQueue job: remind or close every open address form whose time has come. Never raises.

    One customer's failure is logged and the sweep goes on to the next.
    """
    application = context.application
    conv = address_conversation(application)
    if not isinstance(conv, FlowConversationHandler):
        return
    for key in conv.open_keys():
        try:
            async with _chat_lock(application, *key):
                await _sweep_one(application, conv, key)
        except Exception:
            logger.exception("Address-form sweep failed for %s", key)
