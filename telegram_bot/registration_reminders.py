"""Sign-up's reminder ladder (spec 2026-12-10 §3): registration's activity record, its reports and its backstop.

Registration is one ladder of the generic reminder ladder (`reminder_ladder.py`). This module is its lifecycle:

* every update the registration conversation handles (`on_handled`, the conversation's hook) touches the
  customer's `last_bot_interaction` (`BotUserRepository.touch_activity`, in the background) and restarts the flow's
  ACTIVITY RECORD (`REGISTRATION_ACTIVITY_KEY`, `reminder_ladder.fresh_activity`), persisted with the rest of
  `user_data`. A tap on a reminder's own button (`reminder_ladder.is_ladder_tap`) is activity, not an answer: it
  never restarts the record;
* the update that ends sign-up drops the record and reports the close: `completed` when the customer's row now has
  a phone, else `cancelled`. No record, no report: a `/start` from a registered customer ends at its entry point;
* the conversation's backstop (`flow_timeouts.REGISTRATION_BACKSTOP_S`, `backstop_timeout`) ends a flow the ladder
  never closed, without a word, and reports it `expired`. The web-link card keeps its own 10-minute timeout, which
  says the link expired;
* the ladder (`REGISTRATION_SPEC`, swept by `reminder_ladder.sweep`) reminds an idle sign-up
  (`send_registration_reminder`) at 3 h, 24 h and 48 h after the last answer, then closes it without a word
  (`quiet_close`). The language card is reminded in every language and never reported; a pending SMS code has
  expired by then, so that step goes back to the phone, and a pending link code back to the link question.
  `SILENT_STATES` are never reminded nor reported; their close still comes. `REGISTRATION_REMINDER_MODE` off sends
  nothing, and the close still runs. A reminder the backend refuses because the customer blocked the bot
  (`may_send` "blocked") closes sign-up at once, reported `blocked` (owner decision 6, 2026-12-11); any other "no"
  (Stop switched off) never closes sign-up early: the remaining reminders are skipped and the normal close reports
  the backend's reason instead of `expired` (owner decision 4, 2026-12-11).
"""
import logging
from datetime import datetime
from typing import Optional

from telegram import InlineKeyboardMarkup
from telegram.ext import Application, ConversationHandler

import reminder_ladder
from database import BotUserRepository, db_manager
from flow_conversation import FlowConversationHandler, close_flow, set_flow_state
from flow_exit import PHONE_FLOW_KEYS
from handlers.conversation_states import (
    HELP_CAPTURE,
    LINK_ACCOUNT_CONFIRM,
    LINK_ACCOUNT_OTP,
    PHONE,
    REGISTER_OTP,
    SELECT_LANGUAGE,
    WEB_LINK_CONFIRM,
)
from i18n import i18n
from keyboards import NudgeKeyboards, ProfileKeyboards
from nudge_copy import language_step_text, phone_step_text, with_last_signup_line, with_why_prompt
from reminder_ladder import LADDER_REGISTRATION, LadderSpec
from shared import business_config
from shared.business_config import ADDRESS_REMINDER_OFFSETS_HOURS

logger = logging.getLogger('bot')

REGISTRATION_CONVERSATION = "registration"
REGISTRATION_ACTIVITY_KEY = "registration_activity"
# Never reminded and never reported; the 72 h close still runs. The web-link card has its own 10-minute timeout;
# HELP_CAPTURE (a question being typed to Support) keeps the ladder's idle time.
SILENT_STATES = frozenset({WEB_LINK_CONFIRM, HELP_CAPTURE})
# user_data marker holding the id of the update that was a question typed at HELP_CAPTURE. Set by `help_captured`, popped
# by `on_handled`, which honours it only for that same update: asking Support is not an answer to the reminder, so it
# does not restart the ladder, and a marker left behind can never swallow a later real answer.
HELP_CAPTURED_KEY = "registration_help_captured"


def registration_conversation(application: Application) -> Optional[FlowConversationHandler]:
    """The registration conversation (`REGISTRATION_CONVERSATION`), or None in a bot built without it."""
    for handlers in application.handlers.values():
        for conv in handlers:
            if isinstance(conv, FlowConversationHandler) and conv.name == REGISTRATION_CONVERSATION:
                return conv
    return None


def drop_signup_keys(user_data) -> None:
    """Drop sign-up's `user_data`: its flow keys (`REGISTRATION_FLOW_KEYS`, which hold another account's phone and
    masked name at the link question), a waiting web link and the ladder's activity record. The one teardown for
    whatever ends sign-up without its own (the backstop, the quiet close, a Stop on a sign-up reminder). Report the
    close first: the report reads the record."""
    from handlers.profile import REGISTRATION_FLOW_KEYS, WEB_LINK_PENDING_KEY  # lazy: handlers import the bot's modules

    for name in (*REGISTRATION_FLOW_KEYS, WEB_LINK_PENDING_KEY, REGISTRATION_ACTIVITY_KEY):
        user_data.pop(name, None)


async def _report_end(user_id: int, last_answer_at: Optional[datetime]) -> None:
    """Report the end of sign-up: `completed` when the customer's row has a phone now, else `cancelled`."""
    try:
        row = await BotUserRepository(db_manager).get_user_by_telegram_id(user_id)
    except Exception as error:
        logger.warning("Could not read %s to report the end of sign-up; reporting it cancelled: %s", user_id, error)
        row = None
    reason = "completed" if row and row.get("phone") else "cancelled"
    await reminder_ladder.deliver_report(
        REGISTRATION_SPEC, user_id, "closed", last_answer_at=last_answer_at, reason=reason,
    )


def on_handled(update, context, state) -> None:
    """The registration conversation's `on_handled` hook: the customer acted, so the flow's clock restarts.

    Every handled update touches `last_bot_interaction` (a tap is activity too). A tap on a reminder's own button
    never restarts the record (nor does a question typed at HELP_CAPTURE); one that ended the flow drops it (its own handler reported what it did). The update
    that ended sign-up drops the record and reports the close.
    """
    application = context.application
    user_id = update.effective_user.id
    application.create_task(BotUserRepository(db_manager).touch_activity(user_id), name="touch-activity")

    user_data = context.user_data
    if user_data.pop(HELP_CAPTURED_KEY, None) == update.update_id:
        return
    if reminder_ladder.is_ladder_tap(update):
        if state is None:
            user_data.pop(REGISTRATION_ACTIVITY_KEY, None)
        return
    if state is None:
        record = user_data.pop(REGISTRATION_ACTIVITY_KEY, None)
        if record is not None:
            application.create_task(
                _report_end(user_id, reminder_ladder.last_answer_of(record)),
                name="ladder-report-registration-closed",
            )
        return
    user_data[REGISTRATION_ACTIVITY_KEY] = reminder_ladder.fresh_activity(reminder_ladder._now())


async def backstop_timeout(update, context) -> int:
    """Registration's TIMEOUT handler.

    While a web link waits for Yes, its own 10-minute timeout says the LINK expired and drops it (spec 2026-10-19
    D15b): registration's "Send /start" would put an unknown Telegram on the language card, whose tap creates the
    row that then blocks the link. The card is never reported, so its record just goes.

    Otherwise this is the backstop: the close is reported `expired` (while the record is still there), sign-up's
    keys and record are dropped, and nothing is sent. The share-contact keyboard stays up on purpose: a later tap on
    it is answered.
    """
    # lazy: handlers import the bot's modules
    from handlers.profile import WEB_LINK_PENDING_KEY, profile_handlers

    user_data = context.user_data
    if WEB_LINK_PENDING_KEY in user_data:
        user_data.pop(REGISTRATION_ACTIVITY_KEY, None)
        return await profile_handlers.web_link_timeout(update, context)

    user_id = update.effective_user.id
    if REGISTRATION_ACTIVITY_KEY in user_data:
        try:
            reminder_ladder.report(context.application, REGISTRATION_SPEC, user_id, "closed", reason="expired")
        except Exception as error:
            logger.warning("Could not report the expired sign-up of %s: %s", user_id, error)
    drop_signup_keys(user_data)
    logger.info("Registration of %s reached its backstop; closed quietly", user_id)
    return ConversationHandler.END


async def _phone_reminder(
    application: Application, chat_id: int, user_id: int, language: str, welcome_coins: Optional[int], *,
    last: bool, why: bool, resend_code: bool,
) -> bool:
    """"Only your phone number is left" with Need help and Stop, then the share-contact prompt with its keyboard,
    sent by `reminder_ladder.send_line_then_prompt` (what counts as a sent reminder)."""
    text = with_why_prompt(
        phone_step_text(language, welcome_coins=welcome_coins, last_touch=last, resend_code=resend_code),
        language, why=why,
    )

    async def share_contact_prompt() -> None:
        await application.bot.send_message(
            chat_id=chat_id,
            text=i18n.get("telegram.registration.share_contact_prompt", language),
            reply_markup=ProfileKeyboards.phone_request(language, persistent=True),
        )

    return await reminder_ladder.send_line_then_prompt(
        application, chat_id, user_id, text,
        InlineKeyboardMarkup(NudgeKeyboards.assist_rows(language, "reg", why=why)),
        share_contact_prompt, "Sign-up reminder (share-contact prompt)",
    )


async def send_registration_reminder(
    application: Application, chat_id: int, user_id: int, state: object, touch: int, welcome_coins: Optional[int],
) -> bool:
    """Remind this customer of their unfinished sign-up (the ladder's `send_reminder`). False on Forbidden.

    `welcome_coins` is the sweep's one `may_send` answer (None when the backend could not say). By state:

    * SELECT_LANGUAGE: the language line in every language, the language buttons and a bare Stop;
    * PHONE: `_phone_reminder`;
    * REGISTER_OTP: the code has expired by now, so the flow goes back to PHONE (its code keys dropped) and the
      reminder asks for the number again;
    * LINK_ACCOUNT_OTP: back to LINK_ACCOUNT_CONFIRM, then as there;
    * LINK_ACCOUNT_CONFIRM: the link question again, with Need help and Stop under Yes / No; with no pending phone
      left, back to PHONE;
    * `SILENT_STATES`: nothing is sent, and the reminder counts, so the close still comes (they are not reported).
      A state this function does not know sends nothing and returns False (so nothing is reported), with a WARNING.

    Moving the flow never restarts the series: the ladder record is left as it is.
    """
    from handlers.profile import ProfileHandlers  # lazy: handlers import the bot's modules

    if state in SILENT_STATES:
        return True
    if state == SELECT_LANGUAGE:
        return await reminder_ladder.send_line_then_prompt(
            application, chat_id, user_id, language_step_text(), NudgeKeyboards.language_with_stop(), None,
            "Sign-up reminder (language card)",
        )
    if state not in (PHONE, REGISTER_OTP, LINK_ACCOUNT_CONFIRM, LINK_ACCOUNT_OTP):
        logger.warning("Sign-up reminder for %s skipped: no reminder for state %s", user_id, state)
        return False

    language = await i18n.get_user_language(user_id)
    last = touch == len(ADDRESS_REMINDER_OFFSETS_HOURS)
    why = touch == 2
    conv = registration_conversation(application)
    key = (chat_id, user_id)
    user_data = application.user_data[user_id]

    if state == REGISTER_OTP:
        for name in PHONE_FLOW_KEYS:
            user_data.pop(name, None)
        set_flow_state(application, conv, key, PHONE)
        return await _phone_reminder(
            application, chat_id, user_id, language, welcome_coins, last=last, why=why, resend_code=True,
        )
    if state == LINK_ACCOUNT_OTP:
        set_flow_state(application, conv, key, LINK_ACCOUNT_CONFIRM)
        state = LINK_ACCOUNT_CONFIRM
    if state == LINK_ACCOUNT_CONFIRM:
        question = ProfileHandlers.pending_link_question(language, user_data)
        if question is None:
            set_flow_state(application, conv, key, PHONE)
        else:
            text, rows = question
            if last:
                text = with_last_signup_line(text, language)
            markup = InlineKeyboardMarkup([*rows, *NudgeKeyboards.assist_rows(language, "reg", why=why)])
            return await reminder_ladder.send_line_then_prompt(
                application, chat_id, user_id, with_why_prompt(text, language, why=why), markup, None,
                "Sign-up reminder (link question)",
            )
    return await _phone_reminder(
        application, chat_id, user_id, language, welcome_coins, last=last, why=why, resend_code=False,
    )


async def quiet_close(
    application: Application, conv: FlowConversationHandler, key: tuple[int, int], state: object, unreachable: bool,
) -> None:
    """End an idle sign-up without a word (the ladder's `close`): the conversation and its timer record, sign-up's
    keys and its activity record. The sweep reported its own reason before closing. The share-contact keyboard stays
    up on purpose: a later tap on it is answered (`/start` picks sign-up up where it stopped)."""
    user_id = key[1]
    close_flow(application, conv, key)
    drop_signup_keys(application.user_data[user_id])
    application.mark_data_for_update_persistence(user_ids=[user_id])
    logger.info("Idle registration of %s closed%s", user_id, " (chat unreachable)" if unreachable else "")


REGISTRATION_SPEC = LadderSpec(
    name=LADDER_REGISTRATION,
    activity_key=REGISTRATION_ACTIVITY_KEY,
    conversation=registration_conversation,
    send_reminder=send_registration_reminder,
    close=quiet_close,
    enabled=lambda: business_config.REGISTRATION_REMINDER_MODE == "on",
    reported=lambda state: state not in (SELECT_LANGUAGE, *SILENT_STATES),
    job_name="registration_sweep",
)
