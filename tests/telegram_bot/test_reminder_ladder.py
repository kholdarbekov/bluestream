"""The generic in-conversation reminder ladder (`telegram_bot/reminder_ladder.py`, spec 2026-12-10 §3).

`next_action` alone for the record fields the address form never used (`not_before`, `declined`) and for an old
three-key record; the sweep through the real `Application` for a ladder switched off (no sends, the close still runs);
the production bot for its schedule.
"""

import dataclasses
import logging
from datetime import datetime, timedelta

import pytest

import reminder_ladder
from address_reminders import ADDRESS_SPEC
from reminder_ladder import fresh_activity, next_action
from shared.settings import get_setting
from shared.business_config import ADDRESS_FORM_CLOSE_HOURS, ADDRESS_REMINDER_OFFSETS_HOURS

from tests.telegram_bot import test_manual_address_entry_journey as address_form
from tests.telegram_bot.ladder_helpers import NOON, TASHKENT, frozen_ladder_clock, run_sweep
from tests.telegram_bot.test_address_reminder_journey import (  # noqa: F401  (harnesses is a fixture)
    TRANSLATIONS,
    harnesses,
    walk_to_the_apartment_prompt,
)
from tests.telegram_bot.ptb_harness import DEFAULT_CHAT_ID, DEFAULT_USER_ID
from tests.telegram_bot.test_flows_survive_restart import initialize_production_bot


def test_fresh_activity_has_every_field():
    assert reminder_ladder.fresh_activity(NOON) == {
        "last_answer_at": NOON.isoformat(), "reminders_sent": 0, "last_reminder_at": None, "line_failures": 0,
        "not_before": None, "declined": False, "declined_reason": None,
    }


def test_not_before_is_a_floor_for_the_next_reminder():
    record = {
        **fresh_activity(NOON), "reminders_sent": 2, "last_reminder_at": (NOON + timedelta(hours=24)).isoformat(),
        "not_before": (NOON + timedelta(hours=70)).isoformat(),
    }
    assert next_action(record, NOON) == ("remind", NOON + timedelta(hours=70))  # 48 h due, floored to 70 h (in window)


def test_not_before_outside_the_window_moves_to_the_night_send():
    record = {**fresh_activity(NOON), "not_before": (NOON + timedelta(hours=10)).isoformat()}  # 22:00
    assert next_action(record, NOON) == ("remind", datetime(2026, 12, 10, 10, 0, tzinfo=TASHKENT))


def test_declined_skips_every_remaining_reminder_and_keeps_the_close():
    record = {
        **fresh_activity(NOON), "reminders_sent": 1, "last_reminder_at": (NOON + timedelta(hours=3)).isoformat(),
        "declined": True,
    }
    assert next_action(record, NOON) == ("close", NOON + timedelta(hours=ADDRESS_FORM_CLOSE_HOURS))


def test_declined_remembers_the_backends_reason_and_a_later_decline_keeps_it():
    record = reminder_ladder.declined(fresh_activity(NOON), "stopped")
    assert (record["declined"], record["declined_reason"]) == (True, "stopped")
    # A "just looking" tap afterwards (no reason of its own) must not wipe what the backend said.
    assert reminder_ladder.declined(record)["declined_reason"] == "stopped"
    assert reminder_ladder.declined(fresh_activity(NOON)).get("declined_reason") is None


def test_an_old_three_key_record_still_reads():
    assert next_action({"last_answer_at": NOON.isoformat(), "reminders_sent": 0, "last_reminder_at": None}, NOON)[0] \
        == "remind"


@pytest.mark.integration
@pytest.mark.anyio
async def test_a_disabled_ladder_sends_nothing_and_still_closes(monkeypatch, harnesses):  # noqa: F811
    bot = await address_form.build_address_bot(monkeypatch, translations=TRANSLATIONS)
    harnesses.append(bot)
    clock = frozen_ladder_clock(monkeypatch, NOON)
    await walk_to_the_apartment_prompt(bot, bot.updates())
    quiet = dataclasses.replace(ADDRESS_SPEC, enabled=lambda: False)

    for hours in ADDRESS_REMINDER_OFFSETS_HOURS:
        assert await run_sweep(bot, quiet, clock, NOON + timedelta(hours=hours)) == []
    assert bot.conversation_state("address_conversation") is not None  # a disabled ladder must not close early
    await run_sweep(bot, quiet, clock, NOON + timedelta(hours=ADDRESS_FORM_CLOSE_HOURS))

    assert bot.conversation_state("address_conversation") is None


@pytest.mark.integration
@pytest.mark.anyio
async def test_the_sweep_hands_send_reminder_touch_1_2_3_in_order_and_no_welcome_coins(monkeypatch, harnesses):  # noqa: F811
    bot = await address_form.build_address_bot(monkeypatch, translations=TRANSLATIONS)
    harnesses.append(bot)
    clock = frozen_ladder_clock(monkeypatch, NOON)
    await walk_to_the_apartment_prompt(bot, bot.updates())
    state = bot.conversation_state("address_conversation")
    calls = []

    async def send_reminder(*args):
        calls.append(args)
        return True

    spy = dataclasses.replace(ADDRESS_SPEC, send_reminder=send_reminder)
    for hours in ADDRESS_REMINDER_OFFSETS_HOURS:
        await run_sweep(bot, spy, clock, NOON + timedelta(hours=hours))

    chat_id, user_id = DEFAULT_CHAT_ID, DEFAULT_USER_ID
    assert calls == [(bot.application, chat_id, user_id, state, touch, None) for touch in (1, 2, 3)]


@pytest.mark.integration
@pytest.mark.anyio
async def test_production_bot_schedules_the_address_sweep(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="bot")
    application = await initialize_production_bot(monkeypatch)

    (job,) = application.job_queue.get_jobs_by_name(ADDRESS_SPEC.job_name)
    assert job.data is ADDRESS_SPEC
    assert job.job.trigger.interval == timedelta(seconds=get_setting("REMINDER_LADDER_SWEEP_INTERVAL_SECONDS"))
    # The line the deploy runbook (docs/customer_bot_flow_persistence_deploy_runbook.md) tells the operator to look for.
    assert "Address-form sweep address_form_sweep scheduled: every 600 s, first run in 60 s" in [
        record.getMessage() for record in caplog.records
    ]
