"""The two send windows (`shared/send_windows.py`): the one place the clock rules live."""

import importlib
import re
from datetime import datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from shared.send_windows import IN_CONVERSATION, OUTBOUND, SendWindow, in_window, into_window, window_end

pytestmark = pytest.mark.unit

TASHKENT = ZoneInfo("Asia/Tashkent")
ROOT = Path(__file__).resolve().parents[2]


def local(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=TASHKENT)


def test_the_two_windows_on_shipped_defaults():
    assert OUTBOUND == SendWindow(start=time(9, 0), end=time(18, 0), defer_to=time(9, 0))
    assert IN_CONVERSATION == SendWindow(start=time(9, 0), end=time(21, 0), defer_to=time(10, 0))


@pytest.mark.parametrize(
    "window, hhmm, inside",
    [
        (OUTBOUND, (8, 59), False),
        (OUTBOUND, (9, 0), True),
        (OUTBOUND, (17, 59), True),
        (OUTBOUND, (18, 0), False),
        (IN_CONVERSATION, (8, 59), False),
        (IN_CONVERSATION, (9, 0), True),
        (IN_CONVERSATION, (20, 59), True),
        (IN_CONVERSATION, (21, 0), False),
    ],
)
def test_in_window_is_start_inclusive_end_exclusive_local_time(window, hhmm, inside):
    assert in_window(window, local(10, *hhmm).astimezone(timezone.utc)) is inside


def test_a_naive_instant_reads_as_utc():
    assert in_window(OUTBOUND, datetime(2026, 12, 10, 4, 0)) is True  # 09:00 Tashkent
    assert in_window(OUTBOUND, datetime(2026, 12, 10, 3, 59)) is False


@pytest.mark.parametrize(
    "window, due, expected",
    [
        (OUTBOUND, local(10, 0, 30), local(10, 9, 0)),
        (OUTBOUND, local(10, 8, 30), local(10, 9, 0)),
        (OUTBOUND, local(10, 17, 59), local(10, 17, 59)),
        (OUTBOUND, local(10, 18, 0), local(11, 9, 0)),
        (OUTBOUND, local(10, 23, 30), local(11, 9, 0)),
        (IN_CONVERSATION, local(10, 8, 59), local(10, 10, 0)),
        (IN_CONVERSATION, local(10, 9, 0), local(10, 9, 0)),
        (IN_CONVERSATION, local(10, 20, 59), local(10, 20, 59)),
        (IN_CONVERSATION, local(10, 21, 0), local(11, 10, 0)),
    ],
)
def test_into_window_moves_a_due_time_outside_to_defer_to(window, due, expected):
    moved = into_window(window, due.astimezone(timezone.utc))
    assert moved == expected
    assert moved.tzinfo == TASHKENT


def test_window_end_is_the_window_end_on_nows_local_day_as_utc():
    assert window_end(OUTBOUND, local(10, 10, 0)) == local(10, 18, 0)
    assert window_end(OUTBOUND, local(10, 10, 0)).tzinfo == timezone.utc
    # 01:00 on the 11th in Tashkent is 20:00Z on the 10th: the LOCAL day decides.
    assert window_end(OUTBOUND, local(11, 1, 0).astimezone(timezone.utc)) == local(11, 18, 0)
    assert window_end(IN_CONVERSATION, local(10, 10, 0)) == local(10, 21, 0)


def test_in_conversation_follows_the_address_reminder_knobs(monkeypatch):
    from shared import business_config, send_windows

    monkeypatch.setenv("ADDRESS_REMINDER_WINDOW_END", "20:00")
    monkeypatch.setenv("ADDRESS_REMINDER_NIGHT_SEND", "11:30")
    try:
        importlib.reload(business_config)
        reloaded = importlib.reload(send_windows)
        assert reloaded.IN_CONVERSATION == reloaded.SendWindow(time(9, 0), time(20, 0), time(11, 30))
    finally:
        monkeypatch.delenv("ADDRESS_REMINDER_WINDOW_END")
        monkeypatch.delenv("ADDRESS_REMINDER_NIGHT_SEND")
        importlib.reload(business_config)
        importlib.reload(send_windows)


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
