"""The customer bot's conversations, made restartable (spec 2026-12-08 §2, "Restoring timers").

`FlowConversationHandler` is a `ConversationHandler` that

* times each STATE out on its own clock (`state_timeouts`, else `conversation_timeout`), so the
  web-link card can live 10 minutes inside sign-up's seven-day backstop;
* keeps a TIMER RECORD per open flow in `user_data[FLOW_TIMERS_KEY][name]` — when its idle timer
  fires and the last update it handled — refreshed after every update the flow handles (a handler
  returning `None` restarts PTB's timer too) and dropped when the flow ends;
* calls an optional `on_handled(update, context, state)` hook after each update it handled.

PTB 22.3 restores a persistent conversation's state but schedules no timeout job for it. At
startup `settle_restored_flows` reads each restored flow's record and either announces it as
timed out (deadline passed, exactly once) or re-arms PTB's own timer for the time left. A
restored flow with no record is closed silently: a flow that can never time out would eat every
answer forever.

Every touch of a PTB private member (`_conversations`, `_update_state`, `_schedule_job`,
`timeout_jobs`, `_timeout_jobs_lock`, `_trigger_timeout`, `_ConversationTimeoutContext`) lives
here, `set_flow_state` included (plus `flow_exit.py`'s older uses), pinned by
tests/telegram_bot/test_ptb_internals_contract.py.
"""
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, Mapping, Optional, Union

from telegram import Update
from telegram.ext import Application, ApplicationHandlerStop, CallbackContext, ConversationHandler
from telegram.ext._handlers.conversationhandler import _ConversationTimeoutContext

logger = logging.getLogger('bot')

FLOW_TIMERS_KEY = "_flow_timers"
# user_data[FLOW_TIMERS_KEY][handler.name] = {"chat_id": int, "user_id": int,
#     "deadline": str | None,  # ISO-8601 UTC; None for a flow without a timeout
#     "update": dict}          # ONLY with a deadline: the last update the flow handled, which the flow's TIMEOUT
#                              # handlers read; as plain JSON (`Update.to_json()`: to_dict() keeps PTB enums such
#                              # as ChatType, which the persistence codec will not store). A flow with no timeout
#                              # (the address form) stores none: nothing would read the customer's message.

# What `_settle` did with one restored flow; `settle_restored_flows` counts them for its summary line.
REARMED = "re-armed"
ANNOUNCED = "announced as timed out"
OPEN_NO_TIMER = "open with no timer"
CLOSED_NO_RECORD = "closed with no timer record"

OnHandled = Callable[[Update, CallbackContext, object], None]


def _utcnow() -> datetime:
    """The one clock of this module; tests freeze it."""
    return datetime.now(timezone.utc)


def _as_timedelta(timeout: Union[float, timedelta]) -> timedelta:
    return timeout if isinstance(timeout, timedelta) else timedelta(seconds=timeout)


class FlowConversationHandler(ConversationHandler):
    """A `ConversationHandler` keyed `(chat_id, user_id)` with per-state timeouts and a timer record."""

    def __init__(
        self,
        *args,
        state_timeouts: Optional[Mapping[object, float]] = None,
        on_handled: Optional[OnHandled] = None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        if not (self.per_chat and self.per_user) or self.per_message:
            raise ValueError("FlowConversationHandler keys are (chat_id, user_id): per_chat and per_user only")
        if state_timeouts and not self.conversation_timeout:
            # PTB arms no timer at all without a conversation_timeout, so a per-state one would never fire.
            raise ValueError("state_timeouts need a conversation_timeout")
        self._state_timeouts = dict(state_timeouts or {})
        self._on_handled = on_handled

    def timeout_for(self, state: object) -> Optional[float]:
        """How long the flow may sit idle in `state` before it times out; None for never."""
        return self._state_timeouts.get(state, self.conversation_timeout)

    def open_keys(self) -> list[tuple[int, int]]:
        return list(self._conversations)

    def state_of(self, key: tuple[int, int]) -> Optional[object]:
        return self._conversations.get(key)

    def _schedule_job(self, new_state, application, update, context, conversation_key) -> None:
        """PTB's `_schedule_job`, timed by the state the flow is parked in rather than one clock.

        Runs before PTB stores `new_state`, so `None` (stay) reads the current state. PTB dropped the flow's timer
        before the handler ran, so a timer held here was armed by the handler itself (`set_flow_state` from one of
        the flow's own handled updates): it is replaced, never left running beside the new one (one timer per flow).
        """
        _cancel_timer(self, conversation_key)
        if new_state == self.END:
            return
        state = self._conversations.get(conversation_key) if new_state is None else new_state
        timeout = self.timeout_for(state)
        if timeout is None:
            return
        try:
            self.timeout_jobs[conversation_key] = self._run_timeout_job(
                application, conversation_key, update, context, timeout,
            )
        except Exception:
            logger.exception("Failed to schedule the %s timeout", self.name)

    def _run_timeout_job(self, application, key, update, context, when):
        """PTB's own timeout job for `key`, `when` seconds from now: the one place it is built."""
        return application.job_queue.run_once(
            self._trigger_timeout,
            when,
            data=_ConversationTimeoutContext(key, update, application, context),
        )

    async def handle_update(self, update, application, check_result, context):
        key = check_result[1]
        stop = None
        try:
            result = await super().handle_update(update, application, check_result, context)
        except ApplicationHandlerStop as raised:  # the bot's `_consumes` steps stop dispatch
            stop, result = raised, None

        state = self.state_of(key)
        self._write_record(application, update, key, state)
        if self._on_handled is not None:
            try:
                self._on_handled(update, context, state)
            except Exception:
                logger.exception("on_handled of %s failed for %s", self.name, key)
        if stop is not None:
            raise stop
        return result

    def _write_record(self, application, update, key, state) -> None:
        user_id = key[1]
        user_data = application.user_data[user_id]
        if state is None:
            user_data.get(FLOW_TIMERS_KEY, {}).pop(self.name, None)
            return
        timeout = self.timeout_for(state)
        record = {"chat_id": key[0], "user_id": user_id, "deadline": None}
        if timeout is not None:
            record["deadline"] = (_utcnow() + _as_timedelta(timeout)).isoformat()
            record["update"] = json.loads(update.to_json())
        user_data.setdefault(FLOW_TIMERS_KEY, {})[self.name] = record

    async def _trigger_timeout(self, context) -> None:
        """PTB's timeout, then the record goes with the flow it described."""
        timed_out = context.job.data  # PTB reads only `context.job` here, and so do we
        await super()._trigger_timeout(context)
        if timed_out.conversation_key not in self._conversations:
            _drop_record(timed_out.application, self, timed_out.conversation_key)

    async def _settle(self, application: Application, key: tuple[int, int], now: datetime) -> str:
        """Give one restored flow its timer back, announce it if overdue, or close it; returns which it did."""
        record = _read_record(application, self, key)
        if record is None:
            close_conversation(self, key)
            logger.info("Restored %s for %s had no timer record; closed", self.name, key)
            return CLOSED_NO_RECORD
        if record.get("deadline") is None:
            return OPEN_NO_TIMER

        update = Update.de_json(record["update"], application.bot)
        context = application.context_types.context.from_update(update, application)
        remaining = (datetime.fromisoformat(record["deadline"]) - now).total_seconds()
        if remaining > 0:
            async with self._timeout_jobs_lock:
                self.timeout_jobs[key] = self._run_timeout_job(application, key, update, context, remaining)
            return REARMED

        # Overdue: what `_trigger_timeout` would have done had the process been up, then forgotten,
        # so a second restart cannot announce it again.
        try:
            for handler in self.states.get(self.TIMEOUT, []):
                check = handler.check_update(update)
                if check is not None and check is not False:
                    try:
                        await handler.handle_update(update, application, check, context)
                    except ApplicationHandlerStop:
                        pass
        finally:
            close_flow(application, self, key)
        logger.info("Restored %s for %s was overdue; announced and closed", self.name, key)
        return ANNOUNCED


def _read_record(application: Application, handler: ConversationHandler, key: tuple[int, int]) -> Optional[dict]:
    """The timer record of `handler`'s flow for `key`, or None."""
    return (application.user_data.get(key[1]) or {}).get(FLOW_TIMERS_KEY, {}).get(handler.name)


def _drop_record(application: Application, handler: ConversationHandler, key: tuple[int, int]) -> None:
    user_data = application.user_data.get(key[1])
    if user_data is not None:
        user_data.get(FLOW_TIMERS_KEY, {}).pop(handler.name, None)
    # A job or startup touches user_data outside any update: persistence saves it only when told.
    application.mark_data_for_update_persistence(user_ids=[key[1]])


async def settle_restored_flows(application: Application) -> None:
    """Give every restored open flow its timer back, announce the overdue ones, close the unknown; then save.

    Must run after `Application.initialize()` (which restores the flows) and before any update is dispatched —
    production passes it as `post_init`, which PTB runs before the updater fetches the backlog. The closing save
    keeps an announced flow announced if the process dies before PTB's next write.

    Ends with one INFO summary line, the operator's check after a deploy: "Settled N restored flows: R re-armed,
    A announced as timed out, O open with no timer, C closed with no timer record" (a flow that could not be
    settled at all is logged on its own and counted in N only).

    Never raises: a flow that cannot be settled is closed (silently) and startup goes on.
    """
    now = _utcnow()
    outcomes = []
    for handlers in application.handlers.values():
        for handler in handlers:
            if not isinstance(handler, FlowConversationHandler):
                continue
            for key in handler.open_keys():
                try:
                    outcomes.append(await handler._settle(application, key, now))
                except Exception:
                    logger.exception("Could not settle restored %s for %s; closing it", handler.name, key)
                    outcomes.append(None)
                    close_flow(application, handler, key)
    logger.info(
        "Settled %d restored flows: %s", len(outcomes),
        ", ".join(f"{outcomes.count(outcome)} {outcome}" for outcome in (REARMED, ANNOUNCED, OPEN_NO_TIMER,
                                                                         CLOSED_NO_RECORD)),
    )
    try:
        await application.update_persistence()  # a no-op without a persistence; its errors go to the error handlers
    except Exception:
        logger.exception("Could not save the settled flows")


def close_conversation(handler: ConversationHandler, key: tuple[int, int]) -> None:
    """End `handler`'s conversation for `key` with no update to hand it: cancel its timer, forget its state."""
    _cancel_timer(handler, key)
    handler._update_state(ConversationHandler.END, key)


def _cancel_timer(handler: ConversationHandler, key: tuple[int, int]) -> None:
    """Drop PTB's timeout job for `key`, if one is armed."""
    job = handler.timeout_jobs.pop(key, None)
    if job is not None:
        job.schedule_removal()


def close_flow(application: Application, handler: ConversationHandler, key: tuple[int, int]) -> None:
    """`close_conversation`, then drop the flow's timer record and mark the user's data for saving.

    For code that ends a flow outside any update (startup, a job such as the address-reminder sweep): nothing else
    would drop the record, and persistence saves such a change only when told.
    """
    close_conversation(handler, key)
    _drop_record(application, handler, key)


def set_flow_state(
    application: Application, handler: FlowConversationHandler, key: tuple[int, int], state: object, *,
    activity_key: Optional[str] = None, update: Optional[Update] = None,
) -> None:
    """Move `handler`'s flow for `key` to `state`, typically from outside one of its own handled updates (inside one,
    PTB's own timer, armed after the handler, replaces the one armed here: `FlowConversationHandler._schedule_job`).

    The only caller-facing way to do it (a reminder ladder moving a flow, a contact that reopens sign-up, the
    Continue router). It does what handling an update would have: the state, the flow's timer record and PTB's timer
    for `timeout_for(state)`. The timer's carrier — the update its TIMEOUT handlers read — is `update` when given,
    else the one in the flow's existing timer record; a timed state with neither (a closed flow has no record) is a
    ValueError, raised before anything moves, as is END or None (use `close_flow`).
    A state with no timeout gets a record with no deadline and no timer.

    `activity_key` given: a fresh reminder-ladder record is written there, restarting the flow's ladder; pass it only
    where the flow (re)starts, never for an assist tap. Marks the user's data for saving: a job has no update for
    persistence to follow.
    """
    import reminder_ladder  # lazy: reminder_ladder imports this module

    if state is None or state == ConversationHandler.END:
        raise ValueError(f"set_flow_state: {state!r} ends a flow; use close_flow")
    user_id = key[1]
    user_data = application.user_data[user_id]
    timeout = handler.timeout_for(state)
    carrier = update
    if timeout is not None and carrier is None:
        record = _read_record(application, handler, key) or {}
        if record.get("update") is None:
            raise ValueError(f"set_flow_state: no update to time {handler.name} by")
        carrier = Update.de_json(record["update"], application.bot)

    _cancel_timer(handler, key)
    handler._update_state(state, key)
    handler._write_record(application, carrier, key, state)
    if timeout is not None:
        context = application.context_types.context.from_update(carrier, application)
        handler.timeout_jobs[key] = handler._run_timeout_job(application, key, carrier, context, timeout)

    if activity_key is not None:
        user_data[activity_key] = reminder_ladder.fresh_activity(reminder_ladder._now())
    application.mark_data_for_update_persistence(user_ids=[user_id])
