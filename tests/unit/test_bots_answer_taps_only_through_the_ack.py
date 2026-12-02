"""Every tap is answered through the ack helpers, and every failure through the error door (Q10).

Telegram shows only the FIRST answer to a tap, refuses a late one ("query is too old" after every redeploy), and
refuses text over 200 characters. A raw ``query.answer()`` lets that refusal escape into the handler's
``except``, so a screen that rendered fine ends in an error toast; and a failure toast sent through the plain ack
on an already-answered tap is read by nobody. So:

- a tap is answered only inside the ack helpers (`ALLOWED_ANSWER_MODULES`); everywhere else, in the customer bot,
  ``self._ack(query[, text])`` inside a handler group or ``ack_tap(query[, text])`` outside one; in the staff bot
  (whose ``_ack``/``ack_tap`` take no text), ``self._ack(query)`` or ``ack_tap(query)``, with a toast through
  ``ack_with_toast(query, text)`` and an error through ``self._notify_user(update, text)``;
- in the customer bot, a failure toast (an ``i18n.get`` key naming an error) never goes through the plain ack: it
  goes through ``reply_error``, which shows it as a toast while the tap is free and as a chat message otherwise.

Each failure names ``file:line``.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# The only modules allowed to call ``.answer(`` on a tap, per bot.
ALLOWED_ANSWER_MODULES = {
    "telegram_bot": {"telegram_bot/handlers/base.py", "telegram_bot/handlers/callback_dedup.py"},
    "staff_bot": {"staff_bot/handlers/base.py"},
}

# Inside the staff bot's allowed module, the one function that may call ``.answer(``: every other ack there
# (``ack_tap``, ``BaseHandler._ack``, ``_notify_user``, the stale-tap toast) goes through it.
STAFF_ANSWER_FUNCTION = "safe_callback_answer"
STAFF_BASE = "staff_bot/handlers/base.py"

ACK_HELPERS = {"_ack", "ack_tap"}
FAILURE_KEY = re.compile(r"error|failed|not_found|invalid|unknown_action|missing")


def _bot_sources(bot: str):
    for path in sorted((REPO / bot).rglob("*.py")):
        yield path.relative_to(REPO).as_posix(), path.read_text(encoding="utf-8")


def _called_name(call: ast.Call):
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def raw_answer_sites(source: str, path: str) -> list[str]:
    """``file:line`` of every call whose function is an attribute named ``answer``."""
    return [
        f"{path}:{node.lineno}"
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "answer"
    ]


def _failure_key_in(node: ast.AST):
    """The failure key of an ``i18n.get("<literal>", ...)`` call in ``node``, if any."""
    for sub in ast.walk(node):
        if (
            isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Attribute)
            and sub.func.attr == "get"
            and isinstance(sub.func.value, ast.Name)
            and sub.func.value.id == "i18n"
            and sub.args
            and isinstance(sub.args[0], ast.Constant)
            and isinstance(sub.args[0].value, str)
            and FAILURE_KEY.search(sub.args[0].value)
        ):
            return sub.args[0].value
    return None


def failure_toast_sites(source: str, path: str) -> list[str]:
    """``file:line (key)`` of every ``_ack``/``ack_tap`` call whose text is ``i18n.get`` of a failure key."""
    sites = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or _called_name(node) not in ACK_HELPERS:
            continue
        texts = node.args[1:2] + [kw.value for kw in node.keywords if kw.arg == "text"]
        for text in texts:
            key = _failure_key_in(text)
            if key:
                sites.append(f"{path}:{node.lineno} ({key})")
    return sites


# ---------------------------------------------------------------------------
# The detectors, on synthetic snippets
# ---------------------------------------------------------------------------


def test_the_raw_answer_detector_finds_every_answer_call_and_nothing_else():
    source = (
        "async def f(update, query, self):\n"
        "    await query.answer()\n"
        "    await update.callback_query.answer('hi', show_alert=True)\n"
        "    await self._ack(query)\n"
        "    await ack_tap(query, 'ok')\n"
        "    answer = 42\n"
        "    answer()\n"
    )
    assert raw_answer_sites(source, "x.py") == ["x.py:2", "x.py:3"]


def test_the_failure_toast_detector_finds_failure_keys_only_in_ack_text():
    source = (
        "async def f(update, query, self, language):\n"
        "    await self._ack(query, i18n.get('telegram.error.generic', language))\n"
        "    await ack_tap(query, i18n.get('telegram.address.not_found', language), show_alert=True)\n"
        "    await self._ack(query, text=i18n.get('telegram.unknown_action', language))\n"
        "    await self._ack(query, i18n.get('telegram.address.set_default_success_toast', language))\n"
        "    await self._ack(query)\n"
        "    await reply_error(update, i18n.get('telegram.error.generic', language))\n"
        "    await self._ack(query, f\"x {i18n.get('telegram.orders.missing_info', language)}\")\n"
        "    await self._ack(query, i18n.get(key, language))\n"
    )
    assert failure_toast_sites(source, "x.py") == [
        "x.py:2 (telegram.error.generic)",
        "x.py:3 (telegram.address.not_found)",
        "x.py:4 (telegram.unknown_action)",
        "x.py:8 (telegram.orders.missing_info)",
    ]


@pytest.mark.parametrize(
    "key",
    [
        "telegram.error_occurred",
        "telegram.registration.failed_toast",
        "telegram.address.not_found",
        "telegram.language.invalid_selection",
        "telegram.unknown_action",
        "telegram.orders.missing_info",
    ],
)
def test_the_failure_key_rule_names_every_failure_family(key):
    assert FAILURE_KEY.search(key)


# ---------------------------------------------------------------------------
# The guards
# What each bot answers a tap through: the staff bot's `_ack` and `ack_tap` take no text.
ACK_GUIDANCE = {
    "telegram_bot": "self._ack(query[, text]) (or ack_tap(query[, text]) outside a handler group)",
    "staff_bot": (
        "self._ack(query) (or ack_tap(query) outside a handler group), a toast through ack_with_toast(query, text), "
        "an error through self._notify_user(update, text)"
    ),
}
assert set(ACK_GUIDANCE) == set(ALLOWED_ANSWER_MODULES)

# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bot", sorted(ALLOWED_ANSWER_MODULES))
def test_no_raw_answer_outside_the_ack_helpers(bot):
    allowed = ALLOWED_ANSWER_MODULES[bot]
    for path in allowed:
        assert (REPO / path).is_file(), f"{path} is allowed to answer taps but does not exist"
    offenders = [
        site
        for path, source in _bot_sources(bot)
        if path not in allowed
        for site in raw_answer_sites(source, path)
    ]
    assert offenders == [], f"Answer a tap through {ACK_GUIDANCE[bot]}, never a raw .answer(): " + ", ".join(offenders)


def answer_sites_by_function(source: str, path: str) -> dict[str, list[str]]:
    """``{enclosing function name: [file:line, ...]}`` of every ``.answer(`` call (``<module>`` at top level)."""
    sites: dict[str, list[str]] = {}

    def visit(node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, child.name)
                continue
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) and child.func.attr == "answer":
                sites.setdefault(function, []).append(f"{path}:{child.lineno}")
            visit(child, function)

    visit(ast.parse(source), "<module>")
    return sites


def test_the_by_function_detector_names_the_enclosing_function():
    source = (
        "async def safe_callback_answer(query):\n"
        "    await query.answer(None)\n"
        "class B:\n"
        "    async def _ack(self, query):\n"
        "        await query.answer()\n"
        "x = lambda q: q.answer()\n"
    )
    assert answer_sites_by_function(source, "x.py") == {
        "safe_callback_answer": ["x.py:2"],
        "_ack": ["x.py:5"],
        "<module>": ["x.py:6"],
    }


def test_the_staff_base_answers_taps_only_inside_safe_callback_answer():
    source = (REPO / STAFF_BASE).read_text(encoding="utf-8")
    sites = answer_sites_by_function(source, STAFF_BASE)
    assert STAFF_ANSWER_FUNCTION in sites, f"{STAFF_BASE} has no module-level {STAFF_ANSWER_FUNCTION} answering taps"
    offenders = [site for function, found in sites.items() if function != STAFF_ANSWER_FUNCTION for site in found]
    assert offenders == [], (
        f"In {STAFF_BASE} only {STAFF_ANSWER_FUNCTION} calls .answer(); ack through ack_tap/self._ack, and send "
        "text through _notify_user or safe_callback_answer: " + ", ".join(offenders)
    )


def test_no_staff_handler_class_redefines_the_ack():
    """``BaseHandler._ack(query)`` is the ack every staff handler calls; a subclass method of the same name with
    another signature (``VisitHandler._ack(update, state)`` once) turns each inherited ``self._ack(query)`` into a
    TypeError."""
    offenders = [
        f"{path}:{node.lineno} ({cls.name})"
        for path, source in _bot_sources("staff_bot")
        for cls in ast.walk(ast.parse(source))
        if isinstance(cls, ast.ClassDef) and not (path == STAFF_BASE and cls.name == "BaseHandler")
        for node in cls.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "_ack"
    ]
    assert offenders == [], "Only BaseHandler defines _ack: " + ", ".join(offenders)


def test_no_failure_toast_outside_the_error_door():
    offenders = [site for path, source in _bot_sources("telegram_bot") for site in failure_toast_sites(source, path)]
    assert offenders == [], (
        "A failure toast goes through reply_error(update, text[, show_alert=True]), which shows it whether or not "
        "the tap was answered: " + ", ".join(offenders)
    )
