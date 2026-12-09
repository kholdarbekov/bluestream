"""`FlowConversationHandler`: per-state timeouts, the timer record, and settling flows after a restart.

Spec 2026-12-08 §2 ("Restoring timers"). PTB 22.3 restores a persistent conversation's state but
schedules no timeout job for it, so without this a flow open at a deploy would never time out and
would eat every answer forever (an anti-goal). The bot keeps, per open flow, a timer record in
`user_data` — when its idle timer fires and the last update it handled — and at startup either
announces an overdue flow (once), or re-arms PTB's own timer for the time left.

A restart is modelled as a FRESH harness given what persistence would hand it: the conversation's
key in `_conversations` and the customer's `user_data`. Only the three harness seams are faked.
"""

import copy
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest

import flow_conversation
from flow_conversation import FLOW_TIMERS_KEY, settle_restored_flows
from flow_timeouts import REGISTRATION_TIMEOUT_S, SUBSCRIPTION_CREATION_TIMEOUT_S, WEB_LINK_CARD_TIMEOUT_S
from handlers.conversation_states import WEB_LINK_CONFIRM
from handlers.profile import SELECT_LANGUAGE
from handlers.subscriptions import SELECT_FREQUENCY, SELECT_QUANTITY

from tests.telegram_bot.ptb_harness import DEFAULT_CHAT_ID, DEFAULT_USER_ID, build_bot_harness
from tests.telegram_bot.test_registration_journey_dispatcher import make_bot  # noqa: F401  (fixture)
from tests.telegram_bot.test_subscription_flow_journeys import (  # noqa: F401  (bot is a fixture)
    PRODUCT_ID,
    TRANSLATIONS,
    bot,
)
from tests.telegram_bot.test_web_link_journey_dispatcher import TOKEN, link_bot  # noqa: F401  (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

KEY = (DEFAULT_CHAT_ID, DEFAULT_USER_ID)
EXPIRED_COPY = TRANSLATIONS["telegram.subscription.flow_timed_out"]
# The clock tolerance for a job APScheduler schedules a few milliseconds after we read the time.
SLACK = timedelta(seconds=5)


@pytest.fixture
def user(bot):
    return bot.updates()


@asynccontextmanager
async def running_job_queue(harness):
    """The harness never starts the Application, so its JobQueue is idle and PTB schedules no
    conversation timer. Started here only where a test needs a real timer to exist."""
    job_queue = harness.application.job_queue
    await job_queue.start()
    try:
        yield job_queue
    finally:
        await job_queue.stop(wait=False)


class FrozenClock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def frozen_clock(monkeypatch, now=None) -> FrozenClock:
    clock = FrozenClock(now or datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(flow_conversation, "_utcnow", clock)
    return clock


def timer_record(harness, name):
    return harness.application.user_data[DEFAULT_USER_ID].get(FLOW_TIMERS_KEY, {}).get(name)


def texts(harness):
    return [call.text for call in harness.telegram.shown if call.text]


def restore(harness, name, state, record=None, user_data=None):
    """What persistence hands a fresh process: the open key, and the customer's user_data."""
    harness.conversation(name)._conversations[KEY] = state
    stored = harness.application.user_data[DEFAULT_USER_ID]
    stored.update(copy.deepcopy(user_data or {}))
    if record is not None:
        stored.setdefault(FLOW_TIMERS_KEY, {})[name] = record


def record_for(update, deadline):
    return {
        "chat_id": DEFAULT_CHAT_ID,
        "user_id": DEFAULT_USER_ID,
        "deadline": deadline.isoformat(),
        "update": update.to_dict(),
    }


# ---------------------------------------------------------------------------
# Per-state timeouts
# ---------------------------------------------------------------------------


async def test_web_link_card_times_out_after_ten_minutes_rest_of_registration_three_hours(link_bot, monkeypatch):
    harness = await link_bot()
    registration = harness.conversation("registration")
    assert registration.timeout_for(WEB_LINK_CONFIRM) == WEB_LINK_CARD_TIMEOUT_S
    assert registration.timeout_for(SELECT_LANGUAGE) == REGISTRATION_TIMEOUT_S

    # The card's own timer is the one PTB really arms, and the record says the same.
    clock = frozen_clock(monkeypatch, datetime.now(timezone.utc))
    async with running_job_queue(harness):
        await harness.send(harness.updates().command(f"/start web_{TOKEN}"))
        assert harness.conversation_state("registration") == WEB_LINK_CONFIRM
        job = registration.timeout_jobs[KEY]
        expected = clock.now + timedelta(seconds=WEB_LINK_CARD_TIMEOUT_S)
        assert abs(job.next_t - expected) < SLACK
    assert timer_record(harness, "registration")["deadline"] == expected.isoformat()


# ---------------------------------------------------------------------------
# The timer record
# ---------------------------------------------------------------------------


async def test_each_answer_refreshes_the_timer_record(bot, user, monkeypatch):
    clock = frozen_clock(monkeypatch)

    await bot.send(user.tap("create_subscription"))
    assert bot.conversation_state("subscription_creation") == SELECT_QUANTITY
    first = timer_record(bot, "subscription_creation")
    assert first["deadline"] == (clock.now + timedelta(seconds=SUBSCRIPTION_CREATION_TIMEOUT_S)).isoformat()

    clock.now += timedelta(minutes=10)
    answer = await bot.send(user.tap(f"sub_product_{PRODUCT_ID}"))
    assert bot.conversation_state("subscription_creation") == SELECT_FREQUENCY

    record = timer_record(bot, "subscription_creation")
    assert record["deadline"] == (clock.now + timedelta(seconds=SUBSCRIPTION_CREATION_TIMEOUT_S)).isoformat()
    assert record["update"]["update_id"] == answer.update_id
    assert (record["chat_id"], record["user_id"]) == KEY


async def test_ending_a_flow_drops_its_record(bot, user):
    await bot.send(user.tap("create_subscription"))
    assert timer_record(bot, "subscription_creation") is not None

    await bot.send(user.tap("cancel_subscription_creation"))

    assert bot.conversation_state("subscription_creation") is None
    assert "subscription_creation" not in bot.application.user_data[DEFAULT_USER_ID].get(FLOW_TIMERS_KEY, {})


# ---------------------------------------------------------------------------
# Settling restored flows at startup
# ---------------------------------------------------------------------------


async def test_restored_flow_with_time_left_gets_its_timer_back(bot, user):
    deadline = datetime.now(timezone.utc) + timedelta(minutes=20)
    restore(
        bot, "subscription_creation", SELECT_FREQUENCY,
        record=record_for(user.tap(f"sub_product_{PRODUCT_ID}"), deadline),
        user_data={"subscription_creation": {"items": []}},
    )
    conversation = bot.conversation("subscription_creation")

    async with running_job_queue(bot):
        await settle_restored_flows(bot.application)

        job = conversation.timeout_jobs[KEY]
        assert abs(job.next_t - deadline) < SLACK
        assert bot.conversation_state("subscription_creation") == SELECT_FREQUENCY
        assert texts(bot) == []

        # When it fires it is PTB's own timeout: announced, torn down, and its record gone.
        await job.run(bot.application)

    assert EXPIRED_COPY in texts(bot)
    assert bot.conversation_state("subscription_creation") is None
    assert "subscription_creation" not in bot.application.user_data[DEFAULT_USER_ID]
    assert timer_record(bot, "subscription_creation") is None


async def test_overdue_flow_announced_once_across_two_restarts(bot, user, monkeypatch):
    restore(
        bot, "subscription_creation", SELECT_FREQUENCY,
        record=record_for(user.tap(f"sub_product_{PRODUCT_ID}"), datetime.now(timezone.utc) - timedelta(minutes=1)),
        user_data={"subscription_creation": {"items": []}},
    )

    await settle_restored_flows(bot.application)

    assert texts(bot).count(EXPIRED_COPY) == 1
    assert bot.conversation_state("subscription_creation") is None
    assert bot.conversation("subscription_creation").timeout_jobs == {}
    left_behind = dict(bot.application.user_data[DEFAULT_USER_ID])
    assert "subscription_creation" not in left_behind
    assert "subscription_creation" not in left_behind.get(FLOW_TIMERS_KEY, {})

    # The next process starts from the same user_data — even if the closed key was never flushed.
    again = await build_bot_harness(monkeypatch, translations=TRANSLATIONS)
    restore(again, "subscription_creation", SELECT_FREQUENCY, user_data=left_behind)

    await settle_restored_flows(again.application)

    assert again.telegram.shown == []
    assert again.conversation_state("subscription_creation") is None


async def test_restored_flow_without_record_is_closed_silently(bot):
    restore(bot, "subscription_creation", SELECT_FREQUENCY)

    await settle_restored_flows(bot.application)

    assert bot.conversation_state("subscription_creation") is None
    assert bot.telegram.shown == []


async def test_settling_logs_one_summary_line(bot, user, caplog):
    """The operator's proof after a deploy (runbook §5): one INFO line counting what the restart restored and what
    became of it."""
    import logging

    from handlers.conversation_states import ADDRESS_STREET

    caplog.set_level(logging.INFO, logger="bot")
    now = datetime.now(timezone.utc)
    overdue_id, unknown_id, address_id = DEFAULT_USER_ID + 1, DEFAULT_USER_ID + 2, DEFAULT_USER_ID + 3

    restore(
        bot, "subscription_creation", SELECT_FREQUENCY,
        record=record_for(user.tap(f"sub_product_{PRODUCT_ID}"), now + timedelta(minutes=20)),
        user_data={"subscription_creation": {"items": []}},
    )
    overdue = bot.updates(user_id=overdue_id, chat_id=overdue_id).tap(f"sub_product_{PRODUCT_ID}")
    subscriptions = bot.conversation("subscription_creation")
    subscriptions._conversations[(overdue_id, overdue_id)] = SELECT_FREQUENCY
    bot.application.user_data[overdue_id][FLOW_TIMERS_KEY] = {"subscription_creation": {
        "chat_id": overdue_id, "user_id": overdue_id, "deadline": (now - timedelta(minutes=1)).isoformat(),
        "update": overdue.to_dict(),
    }}
    subscriptions._conversations[(unknown_id, unknown_id)] = SELECT_FREQUENCY
    bot.conversation("address_conversation")._conversations[(address_id, address_id)] = ADDRESS_STREET
    bot.application.user_data[address_id][FLOW_TIMERS_KEY] = {"address_conversation": {
        "chat_id": address_id, "user_id": address_id, "deadline": None,
    }}

    async with running_job_queue(bot):
        await settle_restored_flows(bot.application)

    summaries = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Settled ")]
    assert summaries == [
        "Settled 4 restored flows: 1 re-armed, 1 announced as timed out, 1 open with no timer, "
        "1 closed with no timer record"
    ]
