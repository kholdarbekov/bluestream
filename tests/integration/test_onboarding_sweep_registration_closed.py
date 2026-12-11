"""The hourly sweep and R-REG-closed (plan 2026-12-10 Task 14; spec §4, §7, §10.4, D13, D23; contract C-10).

`run_hourly` opens, simulates and publishes; `drive(now)` is one run followed by the send task's body for each touch
it published, as a worker would run it. Only the bot webhook transport and the Celery publish are faked.
"""

import dataclasses
from datetime import timedelta

import pytest

from business_app.models.customer_nudge import CustomerNudge
from business_app.models.loyalty import LoyaltyProgram
from business_app.services.loyalty_service import LoyaltyService
from business_app.services.onboarding_reminders import engine
from business_app.services.onboarding_reminders.engine import run_hourly
from business_app.services.onboarding_reminders.messaging import send_touch
from business_app.utils.timezone_utils import ensure_utc
from shared.business_config import ladder_open_bound_hours
from shared.send_windows import OUTBOUND, into_window, window_end
from tests.integration.onboarding_reminder_builders import (  # noqa: F401  (fixtures by their *_fixture name)
    at,
    bot_fixture,
    drive_fixture,
    event_rows,
    link,
    make_customer,
    make_nudge,
    nudge_modes_fixture,
    only_nudge,
    only_nudges,
    published_fixture,
)

# Day 10, 10:35 local: the :35 beat, inside the 09:00-18:00 outbound window.
RUN = at(10, 10, 35)

_ZERO = {"opened": 0, "published": 0, "simulated": 0, "skipped": 0, "closed": 0}


def _reg_closed_candidate(db, **fields):
    """A self-registered Telegram customer who never shared a phone and has been idle in the bot since day 6."""
    defaults = {
        "phone": None,
        "telegram": True,
        "language": "en",
        "registration_source": "telegram",
        "last_bot_interaction": at(6, 9),
    }
    return make_customer(db, **{**defaults, **fields})


@pytest.fixture(name="sam")
def sam_fixture(db):
    return _reg_closed_candidate(db)


def _all_off(nudge_modes):
    nudge_modes(registration_closed="off", address="off", cart="off")


def test_off_mode_touches_nothing(db, sam, bot, published, nudge_modes):
    _all_off(nudge_modes)

    result = run_hourly(now=RUN)

    assert result["kinds"]["registration_closed"] == {"mode": "off", **_ZERO}
    assert (result["failed"], result["errors"], result["ladder_rows_expired"]) == (False, 0, 0)
    assert CustomerNudge.query.count() == 0 and published == [] and bot.calls == []


def test_dry_run_simulates_without_calling_the_bot(db, sam, bot, published, nudge_modes):
    nudge_modes(registration_closed="dry_run")

    result = run_hourly(now=RUN)

    row = only_nudge(sam, "registration_closed")
    assert (row.is_dry_run, ensure_utc(row.anchor_at), row.step, row.touches_sent, row.status, row.close_reason) == (
        True,
        RUN,
        "phone",
        1,
        "closed",
        "expired",
    )
    assert event_rows(row) == [
        ("opened", None, None, None),
        ("reminder_simulated", 1, "telegram", None),
        ("closed", None, None, "expired"),
    ]
    assert bot.calls == [] and published == []
    assert result["kinds"]["registration_closed"] == {
        "mode": "dry_run",
        "opened": 1,
        "published": 0,
        "simulated": 1,
        "skipped": 0,
        "closed": 1,
    }


def test_live_sends_one_message_with_the_exact_payload(db, sam, bot, published, drive, nudge_modes):
    nudge_modes(registration_closed="on")
    db.session.add(LoyaltyProgram(name="Default", is_active=True, is_default=True, signup_bonus=200))
    db.session.commit()
    LoyaltyService().grant_welcome_bonus(sam.id)
    db.session.commit()

    summary = drive(RUN)

    row = only_nudge(sam, "registration_closed")
    assert published == [(row.id, 1, window_end(OUTBOUND, RUN))]
    assert window_end(OUTBOUND, RUN) == at(10, 18)  # 18:00 local = 13:00 UTC
    assert bot.calls == [
        {
            "endpoint": "/internal/customer-notice",
            "request_id": f"nudge-{row.id}-1",
            "payload": {
                "notice_id": f"nudge-{row.id}-1",
                "kind": "nudge_registration_closed",
                "telegram_id": sam.telegram_id,
                "language": "en",
                "nudge_id": row.id,
                "touch": 1,
                "last_touch": True,
                "step": "phone",
                "remaining": ["phone", "address", "order"],
                "welcome_coins": 200,
            },
        }
    ]
    assert (row.status, row.close_reason, row.holdout, row.is_dry_run) == ("closed", "expired", False, False)
    assert event_rows(row) == [
        ("opened", None, None, None),
        ("reminder_sent", 1, "telegram", None),
        ("closed", None, None, "expired"),
    ]
    assert summary["kinds"]["registration_closed"] == {
        "mode": "on",
        "opened": 1,
        "published": 1,
        "simulated": 0,
        "skipped": 0,
        "closed": 0,
    }


def test_never_a_second_live_message(db, sam, bot, drive, nudge_modes):
    nudge_modes(registration_closed="on")

    drive(RUN)
    drive(at(11, 10, 35))
    drive(at(20, 10, 35))

    assert len(bot.calls) == 1
    assert CustomerNudge.query.filter_by(kind="registration_closed").count() == 1


@pytest.mark.parametrize("idle_hours, opens", [(71, False), (73, True)])
def test_idle_under_72_hours_is_not_a_candidate(db, bot, published, nudge_modes, idle_hours, opens):
    nudge_modes(registration_closed="on")
    sam = _reg_closed_candidate(db, last_bot_interaction=RUN - timedelta(hours=idle_hours))

    run_hourly(now=RUN)

    assert len(only_nudges(sam, "registration_closed")) == int(opens)


@pytest.mark.parametrize("signed_up_days_ago, opens", [(5, True), (2, False)])
def test_null_last_bot_interaction_uses_created_at(db, bot, published, nudge_modes, signed_up_days_ago, opens):
    """Owner question 7: a row the bot never stamped counts its idle time from sign-up."""
    nudge_modes(registration_closed="on")
    sam = _reg_closed_candidate(
        db, last_bot_interaction=None, created_at=RUN - timedelta(days=signed_up_days_ago)
    )

    run_hourly(now=RUN)

    assert len(only_nudges(sam, "registration_closed")) == int(opens)


def test_a_ladder_reminded_person_never_gets_it(db, sam, bot, drive, nudge_modes):
    """D23: the bot's registration ladder already reminded this person about the phone step."""
    nudge_modes(registration_closed="on")
    make_nudge(db, sam, "registration", anchor_at=at(5, 12), touches_sent=1, status="closed")

    drive(RUN)

    assert only_nudges(sam, "registration_closed") == [] and bot.calls == []


def test_a_ladder_reminded_linked_account_blocks_it_too(db, sam, bot, drive, nudge_modes):
    nudge_modes(registration_closed="on")
    sibling = make_customer(db, telegram=True, language="en", registration_source="telegram")
    link(db, sam, sibling)
    make_nudge(db, sibling, "registration", anchor_at=at(5, 12), touches_sent=1, status="closed")

    drive(RUN)

    assert only_nudges(sam, "registration_closed") == [] and bot.calls == []


def test_a_registration_ended_without_a_reminder_gets_one(db, sam, bot, drive, nudge_modes):
    nudge_modes(registration_closed="on")
    make_nudge(
        db, sam, "registration", anchor_at=at(5, 12), touches_sent=0, status="closed", close_reason="cancelled"
    )

    drive(RUN)

    assert len(bot.calls) == 1


def test_dry_run_rows_do_not_use_up_the_live_message(db, sam, bot, published, drive, nudge_modes):
    nudge_modes(registration_closed="dry_run")
    run_hourly(now=RUN)

    nudge_modes(registration_closed="on")
    drive(at(11, 10, 35))

    assert len(bot.calls) == 1
    assert only_nudge(sam, "registration_closed", is_dry_run=False).status == "closed"
    assert only_nudge(sam, "registration_closed", is_dry_run=True).close_reason == "expired"


def test_a_run_outside_the_window_opens_and_publishes_at_nine(db, sam, bot, published, drive, nudge_modes):
    nudge_modes(registration_closed="on")
    evening = at(10, 19, 35)

    run_hourly(now=evening)

    row = only_nudge(sam, "registration_closed")
    assert (ensure_utc(row.anchor_at), ensure_utc(row.next_due_at)) == (evening, into_window(OUTBOUND, evening))
    assert into_window(OUTBOUND, evening) == at(11, 9)
    assert published == []

    drive(at(11, 9, 35))

    assert published == [(row.id, 1, window_end(OUTBOUND, at(11, 9, 35)))]
    assert len(bot.calls) == 1


def test_a_phone_added_before_the_send_closes_completed(db, sam, bot, published, nudge_modes):
    nudge_modes(registration_closed="on")
    run_hourly(now=RUN)
    row = only_nudge(sam, "registration_closed")
    assert published == [(row.id, 1, window_end(OUTBOUND, RUN))]

    sam.phone = "+998901234567"
    sam.phone_verified_at = RUN  # the bot's sign-up contact step saves the number verified
    db.session.commit()

    assert send_touch(row.id, 1, now=RUN) == "closed:completed"
    assert bot.calls == []


def test_switching_on_closes_open_dry_run_rows(db, bot, published, nudge_modes):
    """Plan call "dry run ended": an open dry-run row of a kind turned `on` closes at the next run. The person here
    has a phone, so the sweep opens nothing new for them."""
    kim = make_customer(db, telegram=True, language="en", registration_source="telegram")
    make_nudge(db, kim, "registration_closed", is_dry_run=True, anchor_at=at(9, 10, 35), next_due_at=at(30, 9))
    nudge_modes(registration_closed="on")

    result = run_hourly(now=RUN)

    dry = only_nudge(kim, "registration_closed")
    assert (dry.status, dry.close_reason) == ("closed", "expired")
    assert event_rows(dry)[-1][3] == "dry_run_ended"
    assert result["kinds"]["registration_closed"]["closed"] == 1
    assert published == [] and bot.calls == []


def test_stale_ladder_rows_are_closed_each_run(db, published, nudge_modes):
    _all_off(nudge_modes)
    bound = ladder_open_bound_hours()
    stale_user, fresh_user = make_customer(db, telegram=True), make_customer(db, telegram=True)
    make_nudge(db, stale_user, "address_form", last_activity_at=RUN - timedelta(hours=bound + 1))
    make_nudge(db, fresh_user, "address_form", last_activity_at=RUN - timedelta(hours=bound - 1))

    assert run_hourly(now=RUN)["ladder_rows_expired"] == 1

    old, fresh = only_nudge(stale_user, "address_form"), only_nudge(fresh_user, "address_form")
    assert (old.status, old.close_reason, fresh.status) == ("closed", "expired", "open")


def test_a_person_whose_facts_fail_is_skipped_others_still_open(db, sam, bot, published, nudge_modes, monkeypatch):
    """Review Focus 4: one person's unreadable facts skip that person only."""
    nudge_modes(registration_closed="on")
    kim = _reg_closed_candidate(db)
    real_evaluate = engine.evaluate

    def evaluate(user, kind, now, **kwargs):
        if user.id == sam.id:
            raise RuntimeError("facts unreadable")
        return real_evaluate(user, kind, now, **kwargs)

    monkeypatch.setattr(engine, "evaluate", evaluate)

    result = run_hourly(now=RUN)

    assert (result["errors"], result["failed"]) == (1, False)
    assert only_nudges(sam, "registration_closed") == []
    kim_row = only_nudge(kim, "registration_closed")
    assert published == [(kim_row.id, 1, window_end(OUTBOUND, RUN))]


@pytest.mark.parametrize("failing_kind", ["registration_closed", "address"])
def test_a_run_level_read_failure_publishes_nothing(db, bot, published, nudge_modes, monkeypatch, failing_kind):
    """D19 fail closed: a candidate read that fails marks the run failed, and no touch is published, not even one
    already due on another row (here kim's, due since day 9)."""
    nudge_modes(registration_closed="on", address="on")
    kim = make_customer(db, phone=None, telegram=True, language="en", last_bot_interaction=at(6, 9))
    make_nudge(db, kim, "registration_closed", anchor_at=at(9, 10, 35), next_due_at=at(9, 10, 35))

    def unreadable(at_, dry, cfg):
        raise RuntimeError("candidate read failed")

    spec = engine._KIND_SPECS.get(failing_kind) or engine._KindSpec(
        failing_kind, failing_kind, holdout=True, candidates=unreadable
    )
    monkeypatch.setitem(engine._KIND_SPECS, failing_kind, dataclasses.replace(spec, candidates=unreadable))

    result = run_hourly(now=RUN)

    assert result["failed"] is True
    assert published == [] and bot.calls == []
    assert only_nudge(kim, "registration_closed").status == "open"


def test_excluded_audience_never_opens(db, bot, drive, nudge_modes):
    nudge_modes(registration_closed="on")
    sam = _reg_closed_candidate(db, registration_source="sales_agent")

    drive(RUN)

    assert only_nudges(sam, "registration_closed") == [] and bot.calls == []
