"""The in-conversation reminder ladder: the one schedule and sweep for a flow left idle (spec 2026-12-10 §3).

A ladder is one open conversation (the address form, registration) whose idle customer is reminded up to three
times and then closed quietly. What differs per ladder — its conversation, its activity record's key, how a
reminder looks, how the flow closes, whether it is switched on — is its `LadderSpec`; everything else lives here:

* the ACTIVITY RECORD, `user_data[spec.activity_key]` (`fresh_activity`): `{"last_answer_at": ISO,
  "reminders_sent": int, "last_reminder_at": ISO | None, "line_failures": int, "not_before": ISO | None,
  "declined": bool, "declined_reason": str | None}`, persisted with the rest of `user_data`. Every field but
  `last_answer_at` is read with a default, so a record written before a field existed still reads;
* `next_action`, the schedule (Asia/Tashkent, the `ADDRESS_REMINDER_*` settings, read through `get_setting` at each
  call so the admin's Settings-page values apply at the next sweep; the defaults are in `shared/business_config.py`):
  reminders at last answer + 3 h, 24 h, 48 h, never within 12 h of the previous one, never before `not_before`,
  only inside the `in_conversation_window()` (a due time outside it moves to the next 10:00; a reminder already due is
  held while the sweep's own clock is outside it, after an outage say); `declined` skips every remaining reminder.
  The close at last answer + 72 h, never sooner than 24 h after the last reminder, at any hour (it sends nothing);
* `sweep`, the repeating JobQueue job (`schedule`): walks the conversation's OPEN keys — PTB's own state is the
  one answer to "is the flow open" — each under its chat's update lock (`PerChatSerialUpdateProcessor.holding`),
  re-reading state and record there, so it never acts on a flow while the customer's own update for it is in
  flight. A reminder the backend refuses (`may_send` "no") sends nothing. Its `blocked` (the customer blocked the
  bot, so cannot use the flow) closes the flow at once and reports `closed` / `blocked` (owner decision 6,
  2026-12-11). Any other "no" (the Stop switch, or one with no reason) does NOT close the flow (owner decision 4,
  2026-12-11): the record is `declined` with the backend's reason (`declined_reason`), so the backend is asked
  once, every remaining reminder is skipped, and the flow's normal close reports `closed` with that reason instead
  of `expired` (`close_reason`). A customer answer starts a fresh record, reason and all. A backend that cannot
  answer lets the reminder go. A reminder refused with Forbidden (`send_reminder` answers False) closes the flow
  at once, reported `blocked` too; any other Telegram error is logged, counted in
  `line_failures` and retried at the next sweep, and `REMINDER_LINE_FAILURES_TO_CLOSE` in a row close the flow
  quietly. A delivered reminder resets the count.

The sweep runs with no update, so it marks each user whose data it changed for saving
(`application.mark_data_for_update_persistence`); otherwise a restart would send the same reminder again.
"""
import asyncio
import logging
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from typing import Awaitable, Callable, Optional

from telegram import InlineKeyboardMarkup, Update
from telegram.error import Forbidden, TelegramError
from telegram.ext import Application, CallbackContext

from api_client import api_client
from flow_conversation import FlowConversationHandler
from keyboards import NUDGE_HELP_PATTERN, NUDGE_WHY_PATTERN, REM_STOP_PATTERN
from shared.send_windows import TASHKENT, in_conversation_window, in_window, into_window
from shared.settings import get_setting
from utils import get_auth_token

logger = logging.getLogger('bot')

# The ladders' names as the backend knows them, and the callback-data suffix each is tapped by.
LADDER_REGISTRATION, LADDER_ADDRESS_FORM = "registration", "address_form"
CALLBACK_LADDERS = {"reg": LADDER_REGISTRATION, "addr": LADDER_ADDRESS_FORM}

# The sweep runs every `REMINDER_LADDER_SWEEP_INTERVAL_SECONDS` (a setting, bound when `schedule` runs); the first
# run this long after start.
SWEEP_FIRST_SECONDS = 60

REMIND = "remind"
CLOSE = "close"

# The close reason of a chat the customer blocked: the backend's `may_send` answer, or a reminder Telegram refused.
BLOCKED = "blocked"


@dataclass(frozen=True)
class LadderSpec:
    """One ladder: what the generic sweep needs to know about its flow."""

    name: str  # LADDER_*
    activity_key: str
    conversation: Callable[[Application], Optional[FlowConversationHandler]]
    # (application, chat_id, user_id, state, touch, welcome_coins) -> False when Telegram answers Forbidden
    send_reminder: Callable[[Application, int, int, object, int, Optional[int]], Awaitable[bool]]
    # (application, conversation, key, state, unreachable)
    close: Callable[[Application, FlowConversationHandler, tuple[int, int], object, bool], Awaitable[None]]
    enabled: Callable[[], bool]  # the mode knob; False -> no reminders, the close still runs
    reported: Callable[[object], bool]  # state -> report it to the backend
    job_name: str


@dataclass(frozen=True)
class MaySend:
    """The backend's answer to "may this reminder go out?": `reason` is why not, the backend's close reason, which
    the ladder reports as it is: `blocked` at once, with the flow closed; any other at the flow's normal close.
    `welcome_coins` is the welcome offer to mention, if any."""

    send: bool
    welcome_coins: Optional[int]
    reason: Optional[str] = None


_LADDER_TAP_PATTERNS = tuple(re.compile(p) for p in (NUDGE_HELP_PATTERN, NUDGE_WHY_PATTERN, REM_STOP_PATTERN))


def is_ladder_tap(update: Update) -> bool:
    """True for a tap on a reminder's own button (help, a "what stopped you" reason, Stop): not an answer to the
    flow, so it never restarts the flow's clock."""
    query = getattr(update, "callback_query", None)
    data = getattr(query, "data", None)
    return isinstance(data, str) and any(pattern.match(data) for pattern in _LADDER_TAP_PATTERNS)


async def deliver_report(
    spec: LadderSpec, user_id: int, action: str, *, last_answer_at: Optional[datetime], reason: Optional[str] = None,
) -> None:
    """Tell the backend what happened to a ladder's flow: up to `REMINDER_LADDER_REPORT_ATTEMPTS` tries,
    `REMINDER_LADDER_REPORT_RETRY_DELAY_S` apart (settings). A report that never lands is logged and dropped; never
    raises."""
    error = None
    for attempt in range(get_setting("REMINDER_LADDER_REPORT_ATTEMPTS")):
        if attempt:
            await asyncio.sleep(get_setting("REMINDER_LADDER_REPORT_RETRY_DELAY_S"))
        try:
            async with api_client as client:
                response = await client.reminder_ladder(
                    user_id, spec.name, action, last_answer_at=last_answer_at, reason=reason,
                )
        except Exception as exc:
            error = exc
            continue
        if response.success:
            return
        error = response.error
    logger.warning("ladder report dropped: ladder=%s action=%s user=%s error=%s", spec.name, action, user_id, error)


def report(application: Application, spec: LadderSpec, user_id: int, action: str, *, reason: Optional[str] = None) -> None:
    """Report `action` for this flow in the background. Call it BEFORE the activity record is dropped: the record's
    `last_answer_at` is what the report carries."""
    # `.get`, not `[]`: PTB's user_data is a defaultdict, and indexing an unknown user would create (and, with
    # Redis persistence, persist) an empty entry.
    last_answer_at = last_answer_of((application.user_data.get(user_id) or {}).get(spec.activity_key))
    application.create_task(
        deliver_report(spec, user_id, action, last_answer_at=last_answer_at, reason=reason),
        name=f"ladder-report-{spec.name}-{action}",
    )


async def stop_and_report(update: Update, context: CallbackContext, spec: LadderSpec, **target) -> bool:
    """Stop tapped on a ladder's reminder while its flow is open: the one rule for what the backend hears.

    Calls the Stop endpoint for `target` (`ladder=` or `nudge_id=`), then reports the flow `closed` while its record
    is still there (the report carries its `last_answer_at`): `stopped` when the Stop was recorded, `cancelled` when
    it was not or could not be sent, so the backend never hears `stopped` for a Stop it did not record. Returns
    whether it was recorded; never raises. The caller tears its flow down and replies.
    """
    user_id = update.effective_user.id
    stopped = False
    try:
        async with api_client as client:
            token = await get_auth_token(update, context, client)
            if token:
                response = await client.stop_reorder_reminders(token, **target)
                stopped = bool(response.success)
                if not stopped:
                    logger.warning(
                        "Stop on the %s reminder of %s not recorded (status %s): %s",
                        spec.name, user_id, response.status_code, response.error,
                    )
    except Exception as exc:
        logger.warning("Stop on the %s reminder failed for %s: %s", spec.name, user_id, exc)
    report(context.application, spec, user_id, "closed", reason="stopped" if stopped else "cancelled")
    return stopped


async def may_send(application: Application, spec: LadderSpec, user_id: int) -> MaySend:
    """Ask the backend whether this reminder may go out. One try; a backend that cannot answer lets it go."""
    try:
        async with api_client as client:
            response = await client.reminder_ladder(user_id, spec.name, "may_send")
    except Exception as exc:
        logger.warning("ladder may_send failed open: ladder=%s user=%s error=%s", spec.name, user_id, exc)
        return MaySend(True, None)
    if not response.success:
        return MaySend(True, None)
    data = (response.data or {}).get("data") or {}
    return MaySend(bool(data.get("send", True)), data.get("welcome_coins"), data.get("reason"))


async def send_line_then_prompt(
    application: Application, chat_id: int, user_id: int, text: str, markup: InlineKeyboardMarkup,
    prompt: Optional[Callable[[], Awaitable[None]]], what: str,
) -> bool:
    """Send a reminder: its line (`text` with `markup`), then its `prompt`, if any. The one rule for what counts as a
    sent reminder, for every ladder's `send_reminder`:

    * The line refused with Forbidden: False (the bot is blocked), and nothing more is sent.
    * The line refused with any other Telegram error: it propagates; the sweep logs it at WARNING, counts the
      failure (not a reminder) and tries again at its next run, closing the flow after
      `REMINDER_LINE_FAILURES_TO_CLOSE` (a setting) in a row.
    * Once the line is delivered, the reminder COUNTS AS SENT, whatever happens to the prompt: the customer has the
      reminder and its buttons, and sending it again would repeat it. The prompt refused with Forbidden: False (the
      bot was blocked in between). With any other Telegram error: logged at WARNING. With anything else (a
      programming error): logged with `logger.exception`, at ERROR, so it reaches Sentry.

    `what` names the reminder and its prompt in those logs.
    """
    try:
        await application.bot.send_message(chat_id=chat_id, text=text, reply_markup=markup)
    except Forbidden:
        return False
    if prompt is None:
        return True

    # The line is out: from here on the reminder counts as sent.
    try:
        await prompt()
    except Forbidden:
        return False
    except TelegramError as error:
        logger.warning("%s for %s sent without its prompt: %s", what, user_id, error)
    except Exception:
        logger.exception("%s for %s could not send its prompt", what, user_id)
    return True


def _now() -> datetime:
    """The one ladder clock; tests freeze it."""
    return datetime.now(timezone.utc)


def fresh_activity(now: datetime) -> dict:
    """The activity record of a flow the customer just acted on: its clock starts at `now`, and nothing of an
    earlier series (a decline, the backend's reason for it) carries over."""
    return {
        "last_answer_at": now.isoformat(), "reminders_sent": 0, "last_reminder_at": None, "line_failures": 0,
        "not_before": None, "declined": False, "declined_reason": None,
    }


def held_until(activity: dict, hours: float) -> dict:
    """The record with its next reminder held until `hours` after now (a "later" answer). The series is not
    restarted: `last_answer_at` and `reminders_sent` stay."""
    return {**activity, "not_before": (_now() + timedelta(hours=hours)).isoformat()}


def declined(activity: dict, reason: Optional[str] = None) -> dict:
    """The record with every remaining reminder skipped (a "just looking" answer, or a `may_send` "no" other than
    `blocked`); the quiet close still comes. `reason` is the backend's, which that close reports instead of
    `expired`; a decline with no reason of its own keeps one already remembered."""
    record = {**activity, "declined": True}
    if reason:
        record["declined_reason"] = reason
    return record


def close_reason(activity: Optional[dict]) -> str:
    """What the flow's normal close reports: the backend's remembered `may_send` reason, else `expired`."""
    return (activity or {}).get("declined_reason") or "expired"


def _parse(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


def last_answer_of(activity: Optional[dict]) -> Optional[datetime]:
    """The `last_answer_at` an activity record's report carries; None for no record or an unreadable one."""
    try:
        return _parse((activity or {}).get("last_answer_at"))
    except (TypeError, ValueError, AttributeError):
        return None


def next_action(activity: dict, now: datetime) -> tuple[str, datetime]:
    """What is next for a flow with this activity record, and when: `("remind" | "close", due_at)`, Tashkent time.

    `now` is accepted for the sweep's symmetry; the schedule depends only on the record.
    """
    last_answer = datetime.fromisoformat(activity["last_answer_at"])
    sent = int(activity.get("reminders_sent") or 0)
    last_reminder = _parse(activity.get("last_reminder_at"))

    offsets = get_setting("ADDRESS_REMINDER_OFFSETS_HOURS")
    if not activity.get("declined") and sent < len(offsets):
        due = last_answer + timedelta(hours=offsets[sent])
        if last_reminder is not None:
            due = max(due, last_reminder + timedelta(hours=get_setting("ADDRESS_REMINDER_MIN_GAP_HOURS")))
        not_before = _parse(activity.get("not_before"))
        if not_before is not None:
            due = max(due, not_before)
        return REMIND, into_window(in_conversation_window(), due)

    due = last_answer + timedelta(hours=get_setting("ADDRESS_FORM_CLOSE_HOURS"))
    if last_reminder is not None:
        due = max(due, last_reminder + timedelta(hours=get_setting("ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS")))
    return CLOSE, due.astimezone(TASHKENT)


def _chat_lock(application: Application, chat_id: int, user_id: int):
    """The lock this chat's updates are processed under (`PerChatSerialUpdateProcessor.holding`), so the sweep never
    acts on a flow while the customer's update for it is in flight, nor the other way round. An update processor
    without one (the tests' default) gets no lock."""
    holding = getattr(application.update_processor, "holding", None)
    return holding(chat_id, user_id) if holding is not None else nullcontext()


async def _sweep_one(application: Application, spec: LadderSpec, conv: FlowConversationHandler,
                     key: tuple[int, int]) -> None:
    """Decide and act for one open flow. Runs under the chat's lock, so what it reads is what it acts on."""
    chat_id, user_id = key
    now = _now()
    state = conv.state_of(key)
    if state is None:
        return
    user_data = application.user_data[user_id]
    activity = user_data.get(spec.activity_key)
    try:
        plan = activity if spec.enabled() else {**activity, "declined": True}  # off: no reminders, close still runs
        action, due = next_action(plan, now)
    except (TypeError, KeyError, ValueError, AttributeError):
        # No record (a flow opened before its ladder shipped) or an unreadable one: its clock starts now.
        user_data[spec.activity_key] = fresh_activity(now)
        application.mark_data_for_update_persistence(user_ids=[user_id])
        return
    if due > now:
        return
    reported = spec.reported(state)
    if action == CLOSE:
        if reported:
            report(application, spec, user_id, "closed", reason=close_reason(activity))
        await spec.close(application, conv, key, state, False)
        return
    if not in_window(in_conversation_window(), now):
        return  # due, but night: the first sweep inside the window sends it

    welcome_coins = None
    if reported:
        decision = await may_send(application, spec, user_id)
        if not decision.send and decision.reason == BLOCKED:
            # Owner decision 6: a customer who blocked the bot cannot use the flow; it closes now (held open, the
            # backend's open address-form row would hold their address and checkout emails back until its close).
            # Not `unreachable`: the flag is the backend's record, not a send Telegram refused here.
            report(application, spec, user_id, "closed", reason=BLOCKED)
            await spec.close(application, conv, key, state, False)
            return
        if not decision.send:
            # Owner decision 4: the flow stays open to its normal close, which reports this reason.
            user_data[spec.activity_key] = declined(activity, decision.reason)
            application.mark_data_for_update_persistence(user_ids=[user_id])
            return
        welcome_coins = decision.welcome_coins

    touch = int(activity.get("reminders_sent") or 0) + 1
    try:
        sent = await spec.send_reminder(application, chat_id, user_id, state, touch, welcome_coins)
    except TelegramError as error:
        failures = int(activity.get("line_failures") or 0) + 1
        if failures >= get_setting("REMINDER_LINE_FAILURES_TO_CLOSE"):
            logger.warning("%s reminder for %s failed %d times in a row; closing the flow: %s",
                           spec.name, user_id, failures, error)
            if reported:
                report(application, spec, user_id, "closed", reason=BLOCKED)
            await spec.close(application, conv, key, state, True)
            return
        logger.warning("%s reminder for %s not sent (%d in a row); the next sweep tries again: %s",
                       spec.name, user_id, failures, error)
        user_data[spec.activity_key] = {**activity, "line_failures": failures}
        application.mark_data_for_update_persistence(user_ids=[user_id])
        return
    if not sent:
        if reported:
            report(application, spec, user_id, "closed", reason=BLOCKED)
        await spec.close(application, conv, key, state, True)
        return
    # Built from the record read BEFORE the send: a reminder that moved the flow never restarts the series.
    user_data[spec.activity_key] = {
        **activity, "reminders_sent": touch, "last_reminder_at": now.isoformat(), "line_failures": 0,
    }
    application.mark_data_for_update_persistence(user_ids=[user_id])
    if reported:
        report(application, spec, user_id, "sent")


async def sweep(spec: LadderSpec, context: CallbackContext) -> None:
    """Remind or close every open flow of `spec` whose time has come. Never raises.

    One customer's failure is logged and the sweep goes on to the next.
    """
    application = context.application
    conv = spec.conversation(application)
    if not isinstance(conv, FlowConversationHandler):
        return
    for key in conv.open_keys():
        try:
            async with _chat_lock(application, *key):
                await _sweep_one(application, spec, conv, key)
        except Exception:
            logger.exception("%s sweep failed for %s", spec.name, key)


async def _run_sweep(context: CallbackContext) -> None:
    await sweep(context.job.data, context)


def schedule(application: Application, spec: LadderSpec) -> None:
    """Run `spec`'s sweep on the bot's JobQueue every `REMINDER_LADDER_SWEEP_INTERVAL_SECONDS` (read once, here:
    the setting applies on a restart), the first in `SWEEP_FIRST_SECONDS`."""
    interval = get_setting("REMINDER_LADDER_SWEEP_INTERVAL_SECONDS")
    application.job_queue.run_repeating(
        _run_sweep, interval=interval, first=SWEEP_FIRST_SECONDS, name=spec.job_name, data=spec,
    )
    # The line the deploy runbook tells the operator to look for.
    logger.info(
        "%s sweep %s scheduled: every %s s, first run in %s s",
        spec.name.replace("_", "-").capitalize(), spec.job_name, interval, SWEEP_FIRST_SECONDS,
    )
