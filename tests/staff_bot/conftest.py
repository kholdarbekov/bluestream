"""Test bootstrap for staff_bot modules with local-style imports."""

import importlib
import json
import sys
from pathlib import Path

import pytest


BOT_DIR = Path(__file__).resolve().parents[2]

# APPENDED, never inserted at position 0. `tests/telegram_bot/conftest.py`
# ranks `telegram_bot/` FIRST so the customer bot's workdir-relative bare
# imports (`from config import config`) resolve to `telegram_bot/config.py`.
# Conftest files are imported once, in collection order, so a `sys.path.insert(
# 0, repo_root)` here would outrank it for the rest of the worker process and
# every telegram_bot module would then fail to import with
#     ImportError: cannot import name 'config' from 'config' (/app/config.py)
# — which is exactly what running the two bot suites in one pytest invocation
# used to do. The repo root is already importable as pytest's rootdir; this
# append only guarantees it.
if str(BOT_DIR) not in sys.path:
    sys.path.append(str(BOT_DIR))


# `staff_bot/bot.py` runs with WORKDIR=/app/staff_bot in production, so it uses
# two staff-dir-relative bare imports: `from logging_config import ...` and
# `from webhook_server import ...`. Importing `staff_bot.bot` in tests would
# otherwise ModuleNotFoundError. Rather than putting the staff_bot dir on
# sys.path (which would shadow common module names like `config`/`database`),
# alias those two modules from their package-qualified counterparts. Surgical
# and side-effect-free for tests that never touch bot.py.
for _bare, _pkg in (("logging_config", "staff_bot.logging_config"),
                    ("webhook_server", "staff_bot.webhook_server")):
    if _bare not in sys.modules:
        try:
            sys.modules[_bare] = importlib.import_module(_pkg)
        except Exception:
            # Leave unresolved; tests that don't import bot.py are unaffected.
            pass


TRIP_FIXTURES = BOT_DIR / "tests" / "fixtures" / "trip_lines"
BUTTON_FIXTURES = BOT_DIR / "tests" / "fixtures" / "button_rules"


def trip_fixture(name: str) -> dict:
    """One recorded trip-lines case (`tests/integration/test_trip_lines_fixtures.py` writes them from the real
    routes): `{"case", "request": {"method", "path", "body"}, "response", "status"}`. A fresh copy on every call,
    so a test may edit what it got."""
    return json.loads((TRIP_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def button_fixture(name: str) -> dict:
    """One recorded button-rule case (`tests/integration/test_button_rules_fixtures.py` writes them from the real
    routes): `{"case", "request": {"method", "path", "body"}, "response", "status"}`. The new-order push is a Celery
    task, so its `request.method` is `TASK` and its `response` the webhook body. A fresh copy on every call."""
    return json.loads((BUTTON_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _no_text_is_sent_as_a_late_answer():
    """Fail any test in which the staff bot sent text as a second answer to a tap.

    Telegram shows only the first answer to a tap, so a later one is read by nobody. The staff bot sends none:
    errors go through `BaseHandler._notify_user` (a chat message once the tap is answered) and info toasts through
    `safe_callback_answer` only while `answer_can_carry` says the tap can still show them. Checked on every harness
    the test built (`ptb_harness.BUILT_HARNESSES`).
    """
    from tests.staff_bot import ptb_harness

    ptb_harness.BUILT_HARNESSES.clear()
    yield
    late = [call.params for harness in ptb_harness.BUILT_HARNESSES for call in harness.telegram.late_text_answers]
    ptb_harness.BUILT_HARNESSES.clear()
    assert late == [], f"text sent as a late answer to a tap already answered (nobody sees it): {late}"
