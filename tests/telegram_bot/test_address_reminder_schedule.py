"""When an idle address form is reminded and when it closes (spec 2026-12-08 §5, D13).

`reminder_ladder.next_action` alone, on the shipped defaults: the clock is Asia/Tashkent, reminders go out at
last answer + 3 h, 24 h and 48 h, never at night (09:00-21:00; outside it, the next 10:00) and never within 12 h of
the previous one; the form closes at last answer + 72 h, never sooner than 24 h after the third reminder.

Each case replays a whole idle period the way the sweep lives it: a reminder is sent at the time it fell due, and
that send time is what the next step is measured from.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from reminder_ladder import next_action
from shared.business_config import ADDRESS_REMINDER_OFFSETS_HOURS

TASHKENT = ZoneInfo("Asia/Tashkent")


def at(day: int, hhmm: str) -> datetime:
    """Tashkent local time on 2026-12-(8 + day)."""
    hour, minute = (int(part) for part in hhmm.split(":"))
    return datetime(2026, 12, 8 + day, hour, minute, tzinfo=TASHKENT)


def replay(last_answer: datetime) -> list[tuple[str, datetime]]:
    """Every (action, due) of one idle period, each reminder sent exactly when it fell due."""
    activity = {"last_answer_at": last_answer.isoformat(), "reminders_sent": 0, "last_reminder_at": None}
    steps = []
    while True:
        action, due = next_action(activity, last_answer)
        steps.append((action, due))
        if action == "close":
            return steps
        activity = {**activity, "reminders_sent": activity["reminders_sent"] + 1, "last_reminder_at": due.isoformat()}


@pytest.mark.parametrize(
    "last_answer, expected",
    [
        pytest.param(
            at(0, "12:00"),
            [("remind", at(0, "15:00")), ("remind", at(1, "12:00")), ("remind", at(2, "12:00")),
             ("close", at(3, "12:00"))],
            id="midday: 3 h, 24 h, 48 h, close at 72 h",
        ),
        pytest.param(
            at(0, "20:00"),
            [
                ("remind", at(1, "10:00")),  # due 23:00: night, so the next 10:00
                ("remind", at(2, "10:00")),  # due 20:00 day 1, only 10 h after reminder 1: 22:00, night again
                ("remind", at(3, "10:00")),  # due 20:00 day 2, 12 h gap: 22:00, night again
                ("close", at(4, "10:00")),   # 72 h is 20:00 day 3, but only 10 h after reminder 3: 24 h after it
            ],
            id="evening: night and spacing push every reminder to 10:00",
        ),
        pytest.param(
            at(0, "05:00"),
            [("remind", at(0, "10:00")), ("remind", at(1, "10:00")), ("remind", at(2, "10:00")),
             ("close", at(3, "10:00"))],
            id="early morning: 08:00 is before the window, so 10:00 the same day",
        ),
    ],
)
def test_one_idle_period(last_answer, expected):
    assert replay(last_answer) == expected


def test_every_due_time_is_tashkent_local_and_inside_the_window_or_at_the_night_send():
    for start in (at(0, f"{hour:02d}:30") for hour in range(24)):
        for action, due in replay(start):
            local = due.astimezone(TASHKENT)
            if action == "remind":
                assert "09:00" <= local.strftime("%H:%M") < "21:00", (start, due)


def test_close_is_never_sooner_than_24_h_after_reminder_3():
    # Reminder 3 sent late (the bot was down for a day): the close waits 24 h from the send, not from 72 h.
    last_answer = at(0, "12:00")
    activity = {
        "last_answer_at": last_answer.isoformat(),
        "reminders_sent": len(ADDRESS_REMINDER_OFFSETS_HOURS),
        "last_reminder_at": at(3, "11:00").isoformat(),
    }

    assert next_action(activity, at(3, "11:00")) == ("close", at(4, "11:00"))


def test_reminder_2_waits_12_h_after_a_late_reminder_1():
    # Reminder 1 went out at 23:30 the next day (a long outage): reminder 2 is due 12 h later, at 11:30.
    activity = {
        "last_answer_at": at(0, "12:00").isoformat(),
        "reminders_sent": 1,
        "last_reminder_at": at(0, "23:30").isoformat(),
    }

    assert next_action(activity, at(0, "23:30")) == ("remind", at(1, "12:00"))
    late = {**activity, "last_reminder_at": at(1, "06:00").isoformat()}
    assert next_action(late, at(1, "06:00")) == ("remind", at(1, "18:00"))


def test_a_mistyped_clock_knob_is_logged_and_keeps_its_default(monkeypatch, caplog):
    """`ADDRESS_REMINDER_WINDOW_START/_END/NIGHT_SEND` are "HH:MM". A typo in the env costs a logged error and the
    default, never a bot that crashes importing `address_reminders` (spec 2026-12-08 §5; business_config's promise)."""
    import importlib
    import logging

    from shared import business_config

    defaults = {
        "ADDRESS_REMINDER_WINDOW_START": business_config.ADDRESS_REMINDER_WINDOW_START,
        "ADDRESS_REMINDER_WINDOW_END": business_config.ADDRESS_REMINDER_WINDOW_END,
        "ADDRESS_REMINDER_NIGHT_SEND": business_config.ADDRESS_REMINDER_NIGHT_SEND,
    }
    typos = {"ADDRESS_REMINDER_WINDOW_START": "9am", "ADDRESS_REMINDER_WINDOW_END": "25:00",
             "ADDRESS_REMINDER_NIGHT_SEND": "10-00"}
    caplog.set_level(logging.ERROR)
    for name, typo in typos.items():
        monkeypatch.setenv(name, typo)
    try:
        reloaded = importlib.reload(business_config)
        assert {name: getattr(reloaded, name) for name in defaults} == defaults
        logged = " ".join(record.getMessage() for record in caplog.records)
        assert all(name in logged for name in typos), logged
    finally:
        for name in typos:
            monkeypatch.delenv(name)
        importlib.reload(business_config)


def test_a_clock_knob_reads_a_valid_time():
    from shared.business_config import hhmm_clock

    assert hhmm_clock("7:05") == "07:05"
    assert hhmm_clock("21:00") == "21:00"
