"""The PTB internals `telegram_bot/flow_conversation.py` (and `flow_exit.py`) lean on still exist.

Restoring a conversation's timer after a restart cannot be done through PTB's public API: PTB 22.3
restores `_conversations` from persistence but schedules no timeout job for them. So the bot reaches
into `ConversationHandler`'s private members, all from one module. A PTB upgrade that renames any of
them must fail HERE, loudly, rather than leave restored flows that never time out (spec 2026-12-08,
"Anti-goals").
"""

import dataclasses
import inspect

import telegram
from telegram.ext import ConversationHandler
from telegram.ext._handlers import conversationhandler as ptb_conversation


def test_ptb_private_members_exist():
    assert telegram.__version__ == "22.3", (
        "python-telegram-bot moved: re-read ConversationHandler and re-check flow_conversation.py"
    )
    for member in (
        "_conversations",
        "_update_state",
        "_schedule_job",
        "timeout_jobs",
        "_timeout_jobs_lock",
        "_trigger_timeout",
        "_get_key",
    ):
        assert hasattr(ConversationHandler, member), member

    fields = {field.name for field in dataclasses.fields(ptb_conversation._ConversationTimeoutContext)}
    assert fields == {"conversation_key", "update", "application", "callback_context"}

    # `FlowConversationHandler._schedule_job` overrides this exact signature.
    assert list(inspect.signature(ConversationHandler._schedule_job).parameters) == [
        "self", "new_state", "application", "update", "context", "conversation_key",
    ]
