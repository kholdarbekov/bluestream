"""The two send windows (`shared/send_windows.py`): the one place the clock rules live."""

import re
from datetime import datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from shared.send_windows import (
    OUTBOUND,
    SendWindow,
    in_conversation_window,
    in_conversation_window_error,
    in_window,
    into_window,
    window_end,
)
from shared.settings import store

pytestmark = pytest.mark.unit

TASHKENT = ZoneInfo("Asia/Tashkent")
ROOT = Path(__file__).resolve().parents[2]


def local(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=TASHKENT)


@pytest.fixture(autouse=True)
def bot_like_store(monkeypatch):
    """No pull loader (a bot process): the settings snapshot is only what a test pushes (`store.set_snapshot`)."""
    monkeypatch.setattr(store, "_loader", None)


def _window(name):
    """The window under test, read when the test runs (the in-conversation one is a call-time setting read)."""
    return OUTBOUND if name == "outbound" else in_conversation_window()


def test_the_two_windows_on_shipped_defaults():
    assert OUTBOUND == SendWindow(start=time(9, 0), end=time(18, 0), defer_to=time(9, 0))
    assert in_conversation_window() == SendWindow(start=time(9, 0), end=time(21, 0), defer_to=time(10, 0))


@pytest.mark.parametrize(
    "window, hhmm, inside",
    [
        ("outbound", (8, 59), False),
        ("outbound", (9, 0), True),
        ("outbound", (17, 59), True),
        ("outbound", (18, 0), False),
        ("in_conversation", (8, 59), False),
        ("in_conversation", (9, 0), True),
        ("in_conversation", (20, 59), True),
        ("in_conversation", (21, 0), False),
    ],
)
def test_in_window_is_start_inclusive_end_exclusive_local_time(window, hhmm, inside):
    assert in_window(_window(window), local(10, *hhmm).astimezone(timezone.utc)) is inside


def test_a_naive_instant_reads_as_utc():
    assert in_window(OUTBOUND, datetime(2026, 12, 10, 4, 0)) is True  # 09:00 Tashkent
    assert in_window(OUTBOUND, datetime(2026, 12, 10, 3, 59)) is False


@pytest.mark.parametrize(
    "window, due, expected",
    [
        ("outbound", local(10, 0, 30), local(10, 9, 0)),
        ("outbound", local(10, 8, 30), local(10, 9, 0)),
        ("outbound", local(10, 17, 59), local(10, 17, 59)),
        ("outbound", local(10, 18, 0), local(11, 9, 0)),
        ("outbound", local(10, 23, 30), local(11, 9, 0)),
        ("in_conversation", local(10, 8, 59), local(10, 10, 0)),
        ("in_conversation", local(10, 9, 0), local(10, 9, 0)),
        ("in_conversation", local(10, 20, 59), local(10, 20, 59)),
        ("in_conversation", local(10, 21, 0), local(11, 10, 0)),
    ],
)
def test_into_window_moves_a_due_time_outside_to_defer_to(window, due, expected):
    moved = into_window(_window(window), due.astimezone(timezone.utc))
    assert moved == expected
    assert moved.tzinfo == TASHKENT


def test_window_end_is_the_window_end_on_nows_local_day_as_utc():
    assert window_end(OUTBOUND, local(10, 10, 0)) == local(10, 18, 0)
    assert window_end(OUTBOUND, local(10, 10, 0)).tzinfo == timezone.utc
    # 01:00 on the 11th in Tashkent is 20:00Z on the 10th: the LOCAL day decides.
    assert window_end(OUTBOUND, local(11, 1, 0).astimezone(timezone.utc)) == local(11, 18, 0)
    assert window_end(in_conversation_window(), local(10, 10, 0)) == local(10, 21, 0)


def test_in_conversation_follows_the_admins_settings_at_each_call():
    store.set_snapshot({"ADDRESS_REMINDER_WINDOW_END": "20:00", "ADDRESS_REMINDER_NIGHT_SEND": "11:30"})
    assert in_conversation_window() == SendWindow(time(9, 0), time(20, 0), time(11, 30))
    assert into_window(in_conversation_window(), local(10, 20, 0)) == local(11, 11, 30)

    store.set_snapshot({})
    assert in_conversation_window() == SendWindow(time(9, 0), time(21, 0), time(10, 0))


@pytest.mark.parametrize(
    "start, end, night_send, error",
    [
        ("09:00", "21:00", "10:00", None),
        ("09:00", "21:00", "09:00", None),
        ("21:00", "09:00", "10:00", "The reminder hours must start before they end, within one day"),
        ("09:00", "09:00", "09:00", "The reminder hours must start before they end, within one day"),
        ("09:00", "21:00", "21:00", "The night-time send time must fall inside the reminder hours, from 09:00 to "
         "before 21:00"),
        ("09:00", "21:00", "08:00", "The night-time send time must fall inside the reminder hours, from 09:00 to "
         "before 21:00"),
    ],
)
def test_the_window_rule_the_settings_page_refuses_a_save_by(start, end, night_send, error):
    assert in_conversation_window_error(start, end, night_send) == error


SECOND_COPY = re.compile(
    r"def (in_send_window|send_window_end|_into_window|_in_send_window)\b|SEND_WINDOW_(START|END)\s*="
)


def test_no_second_send_window_definition():
    found = [
        str(path.relative_to(ROOT))
        for folder in ("business_app", "shared", "telegram_bot")
        for path in (ROOT / folder).rglob("*.py")
        if SECOND_COPY.search(path.read_text(encoding="utf-8"))
    ]
    assert found == []
