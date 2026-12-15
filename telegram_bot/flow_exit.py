"""Leaving unfinished prompts (spec 2026-10-21 §2): the customer bot's flow exit.

Before this module nothing could end a prompt from outside it. Every
conversation lives in group -2 and its text steps stop dispatch (`bot.py`'s
`_consumes`), so a bottom-keyboard label typed into a step became the answer;
/menu and the menu callbacks run in group 0, which an open flow outlives; and
saved prompts in `bot_state.awaiting_input` kept waiting after the customer had
gone somewhere else.

An EXIT GESTURE is one of:

* a bottom-keyboard label, in any supported language (`keyboards.MAIN_MENU_KEYS`
  through `menu_tap.resolve_tapped_label`), or a label the customer still has
  installed (the `menu_keyboard` marker in bot_state, through
  `menu_tap.resolve_installed_label`), so a button the owner has since retitled
  keeps working;
* /start, /menu, /help, /language (`EXIT_COMMANDS`);
* a callback an old inline menu in the customer's chat still sends
  (`LEGACY_MENU_CALLBACK_PATTERN`).

For one, `FlowExitHandler` (group `FLOW_EXIT_GROUP`, after the quantity-screen
middleware and before every conversation) calls `leave_all_flows`, which ends
every open conversation for this chat except signup, runs each flow's own
teardown, and disarms the saved prompts in `PROMPTS_LEFT_BY_EXIT`. It never
stops dispatch and never re-dispatches: the same update then walks on to group
0, where the destination is drawn exactly once. A label is resolved here, once,
and handed to the group-0 router through `pending_menu_tap`.

Signup (`EXEMPT_CONVERSATIONS`) is never ended by an exit, and while it is open
nothing is touched at all: it shares the phone keys with the profile phone flow.

The ADDRESS FORM is ended by more than an exit gesture (spec 2026-12-08 §5, D12,
D15): it has no idle timeout, so ANY other customer activity ends it — a tap the
form does not take (an order screen, an older message's button), a command, text
it does not take. `FlowExitHandler`, built with the address conversation, checks
that rule after the exit gestures: when the form is open for the update's chat,
the update is the customer's (a new message or a callback query; not an edit,
not `my_chat_member`), signup is not open, and the address conversation's own
`check_update` declines it, `leave_address_form` ends the form alone. The update
then walks on to whatever it was for. Free text at a button-only step, or at the
share-location step, is claimed by the form (it shows the step again), so it
never gets here. Nor does a late tap on one of the form's own buttons
(`ADDRESS_FORM_BUTTONS`) while the form is open: a second Skip queued behind a
slow first one is not the customer leaving (owner, 2026-12-09); group 0 only
stops its spinner.

An armed "Report an issue" (`SUPPORT_PROMPT`) is closed the same way (owner,
2026-12-09, amending D10): ANY customer update other than its own answer (free
text, or an attachment or pin the Support Inbox takes), its own Cancel and the
Report button itself disarms it (`leave_report_prompt`), and the update walks
on. It reuses the `bot_state` this update already read
(`BotUserRepository.get_user_state_as_found`), so the check costs no extra read.

An exit from a step that put a share-location or share-contact keyboard in place
of the bottom one (`_share_keyboard_up`) puts the bottom keyboard back, silently,
unless the gesture is /start or /menu, which install it themselves (spec §1).

The per-flow key tuples below are the ONLY lists of each flow's keys. The
flows' own cancels and timeouts import them, and only the exit pops their
union, so a flow's timeout can never drop another open flow's keys.

The customer-bot counterpart of `staff_bot/utils/flow_state.clear_pending_flows`.
A leaf module: `handlers.profile` and `handlers.subscriptions` import it, so it
imports `handlers` only lazily, inside `leave_all_flows`. `menu_keyboard`
imports it too, so `menu_keyboard` is imported only inside the functions that
use it.
"""
import logging
from typing import Optional, Union

from telegram import Update
from telegram.ext import (
    BaseHandler,
    CallbackQueryHandler,
    CommandHandler,
    ConversationHandler,
    filters,
)

from database import db_manager, BotUserRepository
from i18n import i18n
from keyboards import MAIN_MENU_KEYS
from menu_tap import resolve_installed_label, resolve_tapped_label

logger = logging.getLogger('bot')


FLOW_EXIT_GROUP = -3
# The address form's ConversationHandler name: bot.py registers it under this, and `leave_address_form` finds it by it.
ADDRESS_CONVERSATION = "address_conversation"
EXIT_COMMANDS = ("start", "menu", "help", "language")
# The exit commands whose own answer installs the bottom keyboard, so the exit sends none.
SELF_INSTALLING_COMMANDS = ("start", "menu")
LEGACY_MENU_CALLBACK_PATTERN = (
    r"^(back_to_main|menu_(products|orders|subscriptions|loyalty|profile|support|language)|cart_view)$"
)
EXEMPT_CONVERSATIONS = frozenset({"registration"})
# Every button of the address form, on any of its messages. Registered in group 0 (bot.py, `_address_form_expired`)
# for a tap the open form does not take, and read here: while the form is open such a tap is the form's own (a second
# Skip queued behind a slow first one), not other activity. ONE pattern for both.
#
# A button stays on the customer's screen after its form ended (Cancel, an exit, other activity, the quiet close
# after its reminders; a Redis outage across a deploy can also lose it). Before group 0 answered these, such a tap
# matched nothing, nothing answered the callback query, and Telegram spun the button until its own client timeout.
#
# Plain `(a|b|c)` alternation and `\w+` rather than non-capturing groups, so `test_callback_contract_customer`'s
# collision sampler can still read it. Safe beside the live conversation in group -2: its state handlers are wrapped
# in `_consumes`, so a tap the current step takes stops dispatch before group 0 sees it.
# tests/telegram_bot/test_address_buttons_after_restart.py, tests/telegram_bot/test_address_form_lifetime.py
ADDRESS_FORM_BUTTONS = (
    r"^(cancel_address_creation|back_to_region|confirm_geocode|retry_geocode"
    r"|skip_street|skip_building|skip_apartment|skip_floor"
    r"|skip_delivery_instructions|region_\w+|district_\w+|addr_title_\w+|adup_\w+)$"
)
# "Report an issue": the prompt `handlers/support.py` arms, its button (which arms it again) and its Cancel.
SUPPORT_PROMPT = "support_message"
REPORT_ISSUE_PATTERN = r"^report_issue_\d+$"
REPORT_ISSUE_CANCEL_PATTERN = "^support_cancel$"
# The attachments the Support Inbox takes (bot.py's attachment catch-all, `_handle_attachment_message`). Sticker,
# animation, poll and dice have no `message_type` of their own; they are recorded as UNSUPPORTED rather than dropped.
SUPPORT_ATTACHMENT_FILTER = (
    filters.PHOTO
    | filters.Document.ALL
    | filters.VIDEO
    | filters.VIDEO_NOTE
    | filters.AUDIO
    | filters.VOICE
    | filters.Sticker.ALL
    | filters.ANIMATION
    | filters.POLL
    | filters.Dice.ALL
)
# A shared pin (a venue is one too): the address conversation's entry point decides whether the bot asked for it
# (an address) or not (a Support Inbox message).
PIN_FILTER = filters.LOCATION | filters.VENUE
# The messages an armed report may take as its answer besides free text.
_REPORT_ANSWERS = SUPPORT_ATTACHMENT_FILTER | PIN_FILTER
# The free text the group-0 catch-all (`bot.py::_handle_text_message`) answers. ONE object, used by
# that catch-all AND `FlowExitHandler`, because the router trusts `pending_menu_tap` alone to
# recognise a label: a text the catch-all gets must be one the exit could have resolved.
FREE_TEXT_FILTER = filters.TEXT & ~filters.COMMAND & ~filters.UpdateType.EDITED_MESSAGE

# `phone_otp` is deliberately absent: a code typed within its lifetime still
# verifies after the customer tapped elsewhere (spec §2, "Phone-code steps").
PROMPTS_LEFT_BY_EXIT = (
    SUPPORT_PROMPT,
    "edit_profile_name",
    "edit_profile_birthday",
    "edit_address_title",
    "edit_address_instructions",
    "relocate_address",
)

# --- Each flow's `context.user_data` keys: the one list per flow -------------
# The address form's activity record (`address_reminders.py`): when it was last answered and which reminders went
# out. A key of the form like the rest, so every teardown that ends the form drops it.
ADDRESS_ACTIVITY_KEY = 'address_flow_activity'
ADDRESS_FLOW_KEYS = (
    'temp_location',
    'temp_address',
    'temp_address_data',
    'address_flow_origin',
    'awaiting_location',
    'awaiting_location_at',
    # The duplicate prompt on screen: the step it interrupted and the candidates it offers.
    'address_duplicate_prompt',
    ADDRESS_ACTIVITY_KEY,
)
# When the `PHONE_VERIFY_OTP` step's SMS went out. An exit carries it into the
# durable `phone_otp` prompt (`leave_all_flows`), so leaving never extends a code.
PHONE_OTP_SENT_AT = 'phone_otp_sent_at'
PHONE_FLOW_KEYS = (
    'pending_phone', 'pending_phone_verification', 'awaiting_otp', 'otp_prompted_update_id', PHONE_OTP_SENT_AT,
)
SUBSCRIPTION_CREATION_KEYS = ('subscription_creation', 'current_product_id')
ITEM_MANAGEMENT_KEYS = ('editing_subscription_id', 'adding_product_id')
UPDATE_ITEM_KEYS = ('editing_subscription_id', 'editing_item_id')
# Only the exit pops the union: an item flow timing out (the `ITEM_MANAGEMENT_TIMEOUT_S` setting) must not drop
# the basket a creation flow (`SUBSCRIPTION_CREATION_TIMEOUT_S`, never shorter: its def's rule) is still building.
SUBSCRIPTION_FLOW_KEYS = tuple(dict.fromkeys((*SUBSCRIPTION_CREATION_KEYS, *ITEM_MANAGEMENT_KEYS, *UPDATE_ITEM_KEYS)))
ADDRESS_EDIT_KEYS = ('edit_address_id', 'edit_field')

_MENU_TAP_PENDING = '_menu_tap_pending'
# `FlowExitHandler.check_update`'s answer for free text that is not a label as it reads now: it
# may still be one the customer has installed, which only `handle_update` can read (it is async).
_CHECK_INSTALLED_LABELS = object()
# `FlowExitHandler.check_update`'s answer for customer activity that is neither an exit gesture nor free text and
# that leaves the open address form, an armed report, or both.
_OTHER_ACTIVITY = object()

# `db_manager` is the shared instance, so the test harness's in-place method
# patches serve this repository too.
_user_repository = BotUserRepository(db_manager)


async def _no_op(_update, _context) -> None:
    return None


async def _end_flow(_update, _context):
    return ConversationHandler.END


class _EndFlowHandler(BaseHandler):
    """What `leave_all_flows` hands `ConversationHandler.handle_update` as "the
    handler that matched". It matches nothing on its own, so PTB never
    dispatches it, and it only answers END. No teardown of its own: those run
    once in `leave_all_flows` (open conversation or not) or `leave_address_form`."""

    __slots__ = ()

    def check_update(self, update: object) -> bool:
        return False


END_FLOW_HANDLER = _EndFlowHandler(_end_flow)
_SELF_INSTALLING = CommandHandler(SELF_INSTALLING_COMMANDS, _no_op, filters=filters.UpdateType.MESSAGE)


async def leave_all_flows(update, context, *, keyboard_follows: bool = False) -> None:
    """End every unfinished flow for this chat except signup. Never raises.

    `keyboard_follows` is for a caller that sends its own reply keyboard right
    after (Edit location's location keyboard): step 5 then sends no bottom
    keyboard that the caller's would replace a moment later.

    The order is load-bearing:

    1. Return, touching nothing, while signup is open
       (`exempt_conversation_active`); otherwise collect the open conversations.
    2. End each one through PTB's own `handle_update`, which pops and cancels
       its timeout job (so no "timed out" message arrives later) and then
       deletes the state.
    3. Disarm the saved prompts the exit leaves (`PROMPTS_LEFT_BY_EXIT`), then
       move an open `PHONE_VERIFY_OTP` code into the durable `phone_otp`
       prompt (`_keep_code_answerable`) while its keys are still in `user_data`.
    4. Run every flow's teardown, open or not: keys can outlive their
       conversation (a Redis outage across a deploy loses the conversations
       but not `bot_state`; a pin prompt armed with no form open).
    5. Put the bottom keyboard back when a share-location or share-contact
       keyboard was up (`_share_keyboard_up`, read before any teardown clears
       the pin prompt it reads), unless the gesture installs it itself or the
       caller's own keyboard follows (`keyboard_follows`).

    It never raises `ApplicationHandlerStop` and never re-dispatches: the
    update walks on to group 0, which draws the destination.
    """
    if update.effective_chat is None or update.effective_user is None:
        return
    if exempt_conversation_active(update, context.application):
        return  # signup is open: touch nothing, not even the phone keys it shares
    telegram_id = update.effective_user.id

    open_flows = []
    for handlers in context.application.handlers.values():
        for conv in handlers:
            flow = _open_flow(conv, update) if isinstance(conv, ConversationHandler) else None
            if flow is not None:
                open_flows.append(flow)
    share_keyboard_up = not keyboard_follows and await _share_keyboard_up(context, telegram_id, open_flows)

    await _end_flows(update, context, open_flows)
    if open_flows:
        logger.info("Flow exit for %s ended %s", telegram_id, [conv.name for conv, _key, _state in open_flows])

    try:
        await _user_repository.abandon_prompts(telegram_id, PROMPTS_LEFT_BY_EXIT)
    except Exception as error:
        logger.warning("Flow exit could not disarm the saved prompts for %s: %s", telegram_id, error)
    await _keep_code_answerable(context, telegram_id, open_flows)

    for name in (*PHONE_FLOW_KEYS, *SUBSCRIPTION_FLOW_KEYS, *ADDRESS_EDIT_KEYS):
        context.user_data.pop(name, None)
    try:
        from handlers.profile import profile_handlers

        await profile_handlers.clear_address_flow_keys(context, telegram_id)
    except Exception as error:
        logger.warning("Flow exit could not clear the address flow for %s: %s", telegram_id, error)

    if share_keyboard_up and _SELF_INSTALLING.check_update(update) in (None, False):
        await put_the_menu_back(update, context, telegram_id)


async def leave_address_form(update, context) -> None:
    """End the address form alone for this chat: any other activity reached the bot (spec 2026-12-08 §5, D15).

    The same end as `leave_all_flows`, for one conversation: PTB's `handle_update` with `END_FLOW_HANDLER` (which
    drops its timer record too), then the address teardown (`clear_address_flow_keys`, which keeps an address the
    pin step already created: only Cancel deletes one), then the bottom keyboard back, silently, when the form's
    share-location keyboard was up (`_share_keyboard_up`, read before the teardown). Every other flow and saved
    prompt is left as it was. A form that is not open is left alone.

    Never raises and never stops dispatch: the update walks on to its destination.
    """
    if update.effective_chat is None or update.effective_user is None:
        return
    conv = address_conversation(context.application)
    flow = _open_flow(conv, update) if conv is not None else None
    if flow is None:
        return
    telegram_id = update.effective_user.id
    share_keyboard_up = await _share_keyboard_up(context, telegram_id, [flow])

    await _end_flows(update, context, [flow])
    logger.info("Other activity from %s ended the address form", telegram_id)
    try:
        from handlers.profile import profile_handlers

        await profile_handlers.clear_address_flow_keys(context, telegram_id)
    except Exception as error:
        logger.warning("Could not clear the address form for %s: %s", telegram_id, error)

    if share_keyboard_up:
        await put_the_menu_back(update, context, telegram_id)


def address_form_state(update, context) -> Optional[object]:
    """The step the address form stands on for this update's chat, or None when the form is not open.

    Never raises: a failed read answers None, so a caller deciding a cosmetic detail (the bottom keyboard after
    Cancel) still does its real work."""
    try:
        conv = address_conversation(context.application)
        flow = _open_flow(conv, update) if conv is not None else None
    except Exception as error:
        logger.warning("Could not read the address form's step: %s", error)
        return None
    return None if flow is None else flow[2]


def shows_share_location_keyboard(address_state: Optional[object]) -> bool:
    """Does an address form standing on `address_state` have the share-location keyboard up in place of the bottom
    one? Only at `ADDRESS_LOCATION`: every later step sits behind the bottom keyboard already (the pin and Enter
    manually both send it). The one answer for every teardown that must put the bottom keyboard back."""
    from handlers.conversation_states import ADDRESS_LOCATION  # lazy: this module stays a leaf

    return address_state is not None and address_state == ADDRESS_LOCATION


async def leave_report_prompt(update, context) -> None:
    """Disarm an armed "Report an issue": the customer did something else (owner, 2026-12-09, amending D10).

    Reads the `bot_state` this update already read (`get_user_state_as_found`), so an update with nothing armed costs
    no read of its own; only an armed report is disarmed, through the single disarm path (`disarm`), which leaves
    every other key as it was. Never raises and never stops dispatch: the update walks on to its destination.
    """
    telegram_id = update.effective_user.id
    try:
        state = await _user_repository.get_user_state_as_found(context, telegram_id)
        if state.get('awaiting_input') != SUPPORT_PROMPT:
            return
        if await _user_repository.disarm(telegram_id, SUPPORT_PROMPT):
            logger.info("Other activity from %s closed the armed report", telegram_id)
    except Exception as error:
        logger.warning("Could not close the armed report for %s: %s", telegram_id, error)


def _open_flow(conv: ConversationHandler, update) -> Optional[tuple]:
    """`(conv, key, state)` when `conv` is open for this update's chat, else None."""
    key = conv._get_key(update)
    state = conv._conversations.get(key)
    return None if state is None else (conv, key, state)


def address_conversation(application) -> Optional[ConversationHandler]:
    """The address form's ConversationHandler (`ADDRESS_CONVERSATION`), or None in a bot built without it."""
    for handlers in application.handlers.values():
        for conv in handlers:
            if isinstance(conv, ConversationHandler) and conv.name == ADDRESS_CONVERSATION:
                return conv
    return None


async def _end_flows(update, context, open_flows) -> None:
    """End each `(conv, key, state)` through PTB's own `handle_update`, which cancels its timeout job (so no
    "timed out" message arrives later) and then deletes the state. One failure does not stop the others."""
    for conv, key, state in open_flows:
        try:
            await conv.handle_update(update, context.application, (state, key, END_FLOW_HANDLER, True), context)
        except Exception as error:
            logger.warning("Flow exit could not end %s for %s: %s", conv.name, update.effective_user.id, error)


async def _share_keyboard_up(context, telegram_id: int, open_flows) -> bool:
    """Is a share-contact or share-location keyboard on screen in place of the bottom one?

    * Profile -> Phone at `PHONE_VERIFY_PHONE` (share contact);
    * the address form at its share-location step (`shows_share_location_keyboard`);
      Enter manually leaves the pin prompt armed, so this asks the form's state;
    * no address form open, with a pin prompt armed (`utils.arm_location_request`,
      in `user_data` or its durable twin in bot_state): the zero-address
      checkout prompt, which starts no form, or a form a restart emptied;
    * Edit location's prompt armed (`awaiting_input == 'relocate_address'` in
      bot_state, `ProfileHandlers.edit_location_handler`). It is durable only,
      and read here before `abandon_prompts` disarms it.

    Signup never gets here (`leave_all_flows` returns first while it is open).
    A failed read answers False: the destination is still drawn.
    """
    try:
        from handlers.conversation_states import PHONE_VERIFY_PHONE

        states = {conv.name: state for conv, _key, state in open_flows}
        if states.get("phone_verification") == PHONE_VERIFY_PHONE:
            return True
        if ADDRESS_CONVERSATION in states:
            return shows_share_location_keyboard(states[ADDRESS_CONVERSATION])
        if context.user_data.get('awaiting_location'):
            return True
        state = await _user_repository.get_user_state(telegram_id)
        return bool(state.get('awaiting_location_at')) or state.get('awaiting_input') == 'relocate_address'
    except Exception as error:
        logger.warning("Flow exit could not read the share keyboard for %s: %s", telegram_id, error)
        return False


async def put_the_menu_back(update, context, telegram_id: int) -> None:
    """Send the bottom keyboard, silently, through its one installer. `send_menu_keyboard`
    keeps its own gate: a chat without a phone gets the share keyboard taken down instead.

    Public for the screens that end Edit location's prompt without a keyboard of their own
    (`ProfileHandlers._leave_address_edit_prompts`). Never raises."""
    await send_the_menu_back(context.bot, update.effective_chat.id, telegram_id)


async def send_the_menu_back(bot, chat_id: int, telegram_id: int) -> None:
    """`put_the_menu_back` with no update to read the chat from: the address-reminder sweep's quiet close
    (`address_reminders.py`). Never raises."""
    try:
        from menu_keyboard import send_menu_keyboard  # lazy: menu_keyboard imports this module

        language = await i18n.get_user_language(telegram_id)
        await send_menu_keyboard(
            bot, chat_id, telegram_id, i18n.get('telegram.main_menu', language), language, silent=True,
        )
    except Exception as error:
        logger.warning("Flow exit could not put the menu back for %s: %s", telegram_id, error)


async def _keep_code_answerable(context, telegram_id: int, open_flows) -> None:
    """A customer leaving Profile -> Phone at its code step keeps that code answerable.

    `ProfileHandlers.keep_code_answerable` moves the step's code into the
    durable `phone_otp` prompt, stamped with the SMS's send time. It runs after
    `abandon_prompts`, so a prompt this exit leaves is never mistaken for a
    newer one, and before the `PHONE_FLOW_KEYS` pop, which it reads from.
    `phone_otp` is not in `PROMPTS_LEFT_BY_EXIT`, so the durable half stays.
    """
    try:
        from handlers.conversation_states import PHONE_VERIFY_OTP
        from handlers.profile import profile_handlers

        if any((conv.name, state) == ("phone_verification", PHONE_VERIFY_OTP) for conv, _key, state in open_flows):
            await profile_handlers.keep_code_answerable(context, telegram_id)
    except Exception as error:
        logger.warning("Flow exit could not keep the phone code answerable for %s: %s", telegram_id, error)


class FlowExitHandler(BaseHandler):
    """Claims every exit gesture and draws nothing; group 0 draws the destination.

    `check_update` answers True for an exit command or a legacy menu callback,
    and the `MAIN_MENU_KEYS` key for a typed label, which `handle_update`
    stashes for `pending_menu_tap` so the label is resolved once per update.

    Any other fresh text gets `_CHECK_INSTALLED_LABELS`: `handle_update` then
    reads the labels the customer still has installed (spec 2026-10-21 §1,
    Review Focus 4), so a button the owner retitled since it was sent keeps
    leaving the flow and opening its screen. While signup is open nothing is
    read at all: its stale labels stay signup's.

    Built with the address conversation, it also ends the address form for any
    other customer activity the form does not take (`_leaves_address_form`,
    spec 2026-12-08 §5), and closes an armed "Report an issue" for any customer
    update that is not the report's own (`_reports_own`, owner 2026-12-09):
    `_OTHER_ACTIVITY` for an update that is neither an exit gesture nor free
    text, and the address-form check again for text that turned out to be no
    label (free text is the report's own answer). That runs
    `leave_address_form` and `leave_report_prompt`, never `leave_all_flows`.
    """

    __slots__ = ("_commands", "_legacy_callbacks", "_address_conversation", "_address_buttons", "_report_buttons")

    def __init__(self, address_conversation: Optional[ConversationHandler] = None):
        super().__init__(_no_op)
        self._commands = CommandHandler(EXIT_COMMANDS, _no_op, filters=filters.UpdateType.MESSAGE)
        self._legacy_callbacks = CallbackQueryHandler(_no_op, pattern=LEGACY_MENU_CALLBACK_PATTERN)
        self._address_conversation = address_conversation
        self._address_buttons = CallbackQueryHandler(_no_op, pattern=ADDRESS_FORM_BUTTONS)
        self._report_buttons = (
            CallbackQueryHandler(_no_op, pattern=REPORT_ISSUE_PATTERN),
            CallbackQueryHandler(_no_op, pattern=REPORT_ISSUE_CANCEL_PATTERN),
        )

    def check_update(self, update: object) -> Optional[Union[bool, str, object]]:
        if not isinstance(update, Update):
            return None
        if self._commands.check_update(update) not in (None, False):
            return True
        if self._legacy_callbacks.check_update(update) not in (None, False):
            return True
        if FREE_TEXT_FILTER.check_update(update):
            return resolve_tapped_label(update.effective_message.text, MAIN_MENU_KEYS) or _CHECK_INSTALLED_LABELS
        if _is_customer_activity(update) and (not self._reports_own(update) or self._leaves_address_form(update)):
            return _OTHER_ACTIVITY
        return None

    def _reports_own(self, update: Update) -> bool:
        """Is this update one an armed "Report an issue" takes or owns: an attachment or a pin the Support Inbox
        takes (its answer; free text is checked before this), its Cancel, or the Report button itself?"""
        if update.message is not None and _REPORT_ANSWERS.check_update(update):
            return True  # a new message only: a tap's own message (a product photo card, say) is no answer
        return any(handler.check_update(update) not in (None, False) for handler in self._report_buttons)

    def _leaves_address_form(self, update: Update) -> bool:
        """Is this update customer activity that the open address form does not take (D15)?

        The form's own `check_update` decides what it takes (its entry points,
        its current state's handlers, its fallbacks), so the "Add address"
        buttons and Cancel keep the form, and free text at a button-only step or
        the share-location step is its re-prompt's. A tap on one of the form's
        own buttons (`ADDRESS_FORM_BUTTONS`) that its current step does not take
        keeps it too: a late second tap, not the customer leaving. Signup is
        checked in `handle_update`, which has the application.
        """
        conv = self._address_conversation
        if conv is None or not _is_customer_activity(update):
            return False
        if _open_flow(conv, update) is None:
            return False
        if self._address_buttons.check_update(update) not in (None, False):
            return False
        return conv.check_update(update) in (None, False)

    async def handle_update(self, update, application, check_result, context) -> None:
        if check_result is _OTHER_ACTIVITY:
            if exempt_conversation_active(update, application):  # while signup is open, nothing is activity
                return
            if not self._reports_own(update):
                await leave_report_prompt(update, context)
            if self._leaves_address_form(update):
                await leave_address_form(update, context)
            return
        if check_result is _CHECK_INSTALLED_LABELS:
            if update.effective_user is None or exempt_conversation_active(update, application):
                return
            try:
                from menu_keyboard import installed_menu_labels  # lazy: this module stays a leaf

                installed = await installed_menu_labels(update.effective_user.id)
                check_result = resolve_installed_label(update.effective_message.text, installed)
            except Exception as error:
                logger.warning(
                    "Flow exit could not read the installed labels for %s: %s", update.effective_user.id, error
                )
                check_result = None
            if check_result is None:
                # Not a label: the text belongs to whatever asked for it. If that is not the open address form,
                # this text is other activity, which ends the form (D15).
                if self._leaves_address_form(update):
                    await leave_address_form(update, context)
                return
        if isinstance(check_result, str) and context.user_data is not None:
            context.user_data[_MENU_TAP_PENDING] = (update.update_id, check_result)
        await leave_all_flows(update, context)


def _is_customer_activity(update: Update) -> bool:
    """A new message or a callback query, from a chat and a user. An edit or a `my_chat_member` update is Telegram's
    doing, not the customer's (spec 2026-12-08 §5)."""
    if update.message is None and update.callback_query is None:
        return False
    return update.effective_chat is not None and update.effective_user is not None


def exempt_conversation_active(update, application) -> bool:
    """Is a conversation in `EXEMPT_CONVERSATIONS` (signup) open for this chat?

    The one decider for "signup owns this customer": `leave_all_flows` touches
    nothing while it is True, the installed-label lookup reads nothing, and the
    lazy menu-keyboard installer (`menu_keyboard.ensure_menu_keyboard_middleware`)
    sends nothing. False for an update with no chat or user.
    """
    if update.effective_chat is None or update.effective_user is None:
        return False
    for handlers in application.handlers.values():
        for conv in handlers:
            if (
                isinstance(conv, ConversationHandler)
                and conv.name in EXEMPT_CONVERSATIONS
                and conv._conversations.get(conv._get_key(update)) is not None
            ):
                return True
    return False


def pending_menu_tap(update, context) -> Optional[str]:
    """The `MAIN_MENU_KEYS` key `FlowExitHandler` resolved for THIS update, or None.

    Popped either way, and keyed on the update id, so a label a conversation
    consumed before group 0 can never be answered by a later message.
    """
    user_data = context.user_data
    if user_data is None:
        return None
    pending = user_data.pop(_MENU_TAP_PENDING, None)
    if pending is None:
        return None
    update_id, key = pending
    return key if update_id == update.update_id else None
