"""Log lines name no personal data (spec 2026-11-23 §4.5, Q9 part 3).

The backend's log filter hides personal data it can recognise in a line, but it is a safety net: a value logged with
no name next to it (an address, a typed street, a whole request body) reads as plain text. So every log call, in the
backend and both bots, logs ids, a length, ``mask_phone_number(...)`` or ``hide_named(...)``, never the data itself.

A log call is ``<receiver whose name contains "log">.debug/info/warning/error/exception/critical/log(...)``. Inspected:
every positional argument, every f-string value, the arguments of a ``.format(...)`` call, and the keys and values of
an ``extra={...}`` dict literal. An inspected expression fails when:

1. its final name names personal data (``names_personal_data``): a Name, an Attribute, a str-key Subscript or
   ``.get("<key>")``; an ``extra`` key is checked the same way;
2. it is a raw source: ``request.get_json(...)``, ``request.json``, ``request.form...``, ``response.json()``, a
   Telegram typed text (``<x>.message.text``, ``<x>.effective_message.text``), or a local assigned from one of them
   (``.strip()`` and slicing included) in the same function;
3. it is a bare Name with a body-shaped name: ``data``, ``payload``, ``body``, ``params``, ``fields``, or one ending in
   ``_data``, ``_payload`` or ``_body``.

BoolOp, IfExp, BinOp (the ``%`` form included), tuples and f-strings are searched inside; ALL_CAPS names are skipped.
A call is a transform and is not searched (``hide_named``, ``mask_phone_number``, ``len``, any other), except ``str``,
``repr``, ``format``, ``json.dumps``, ``loggable_json``, ``dict`` and ``list``, which are searched inside.

Each failure names ``file:line``.

The guard is name-based: a parameter is never traced back to its caller's raw source (a ``text`` or ``address``
parameter holding a typed message passes unless its own name is personal), and ``request.args``, ``extra=`` that is
not a dict literal, ``*args`` and a nested function's use of its outer function's locals are not traced either; the
backend log filter (``SecuritySensitiveFilter``) is the safety net for those.
"""
from __future__ import annotations

import ast
import textwrap
from pathlib import Path

import pytest

from shared.personal_data import names_personal_data

REPO = Path(__file__).resolve().parents[2]
ROOTS = ("business_app", "telegram_bot", "staff_bot", "shared")

LOG_METHODS = frozenset({"debug", "info", "warning", "error", "exception", "critical", "log"})
BODY_NAMES = frozenset({"data", "payload", "body", "params", "fields"})
BODY_SUFFIXES = ("_data", "_payload", "_body")
# Calls that only reshape what they are given: searched inside. Every other call is a transform.
SEARCHED_CALLS = frozenset({"str", "repr", "format", "dict", "list", "loggable_json"})
# A local assigned from a raw source through these still holds it.
KEEPS_TEXT = frozenset({"strip", "lstrip", "rstrip"})
TYPED_MESSAGE = frozenset({"message", "effective_message"})


def _final_name(node: ast.AST):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        return _final_name(node.func)
    return None


def _is_log_call(node: ast.AST) -> bool:
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return False
    receiver = _final_name(node.func.value)
    return node.func.attr in LOG_METHODS and receiver is not None and "log" in receiver.lower()


def _str_constant(node: ast.AST):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _personal(name) -> bool:
    return bool(name) and not name.isupper() and names_personal_data(name)


def _body_shaped(name: str) -> bool:
    return not name.isupper() and (name in BODY_NAMES or name.endswith(BODY_SUFFIXES))


def _is_request(node: ast.AST) -> bool:
    return isinstance(node, ast.Name) and node.id == "request"


def _rooted_at_request_form(node: ast.AST) -> bool:
    while True:
        if isinstance(node, ast.Attribute) and node.attr == "form" and _is_request(node.value):
            return True
        if isinstance(node, (ast.Attribute, ast.Subscript)):
            node = node.value
        elif isinstance(node, ast.Call):
            node = node.func
        else:
            return False


def _is_raw(node: ast.AST, raw_locals: frozenset) -> bool:
    """A raw source (rule 2), or a local assigned from one."""
    while True:
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
            node = node.value
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in KEEPS_TEXT
        ):
            node = node.func.value
        else:
            break
    if isinstance(node, ast.BoolOp):
        return any(_is_raw(value, raw_locals) for value in node.values)
    if isinstance(node, ast.IfExp):
        return _is_raw(node.body, raw_locals) or _is_raw(node.orelse, raw_locals)
    if isinstance(node, ast.Name):
        return node.id in raw_locals
    if isinstance(node, ast.Attribute):
        if node.attr == "json" and _is_request(node.value):
            return True
        if node.attr == "text" and isinstance(node.value, ast.Attribute) and node.value.attr in TYPED_MESSAGE:
            return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr == "get_json" and _is_request(node.func.value):
            return True
        receiver = (_final_name(node.func.value) or "").lower()
        if node.func.attr == "json" and not node.args and ("response" in receiver or receiver == "resp"):
            return True
    return _rooted_at_request_form(node)


def _searched_call(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id in SEARCHED_CALLS
    if isinstance(func, ast.Attribute):
        if func.attr == "format":
            return True
        if func.attr == "dumps" and isinstance(func.value, ast.Name) and func.value.id == "json":
            return True
        return func.attr == "loggable_json"
    return False


def _offends(node: ast.AST, raw_locals: frozenset) -> bool:
    """Whether a logged expression shows personal data (rules 1 to 3), searching inside where the module says."""
    if node is None or isinstance(node, ast.Constant):
        return False
    if isinstance(node, ast.JoinedStr):
        return any(_offends(part.value, raw_locals) for part in node.values if isinstance(part, ast.FormattedValue))
    if isinstance(node, ast.BoolOp):
        return any(_offends(value, raw_locals) for value in node.values)
    if isinstance(node, ast.IfExp):
        return _offends(node.body, raw_locals) or _offends(node.orelse, raw_locals)
    if isinstance(node, ast.BinOp):
        return _offends(node.left, raw_locals) or _offends(node.right, raw_locals)
    if isinstance(node, (ast.Tuple, ast.List)):
        return any(_offends(element, raw_locals) for element in node.elts)
    if _is_raw(node, raw_locals):
        return True
    if isinstance(node, ast.Name):
        return _personal(node.id) or _body_shaped(node.id)
    if isinstance(node, ast.Attribute):
        return _personal(node.attr)
    if isinstance(node, ast.Subscript):
        key = _str_constant(node.slice)
        return _personal(key) if key is not None else _offends(node.value, raw_locals)
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "get" and node.args and _str_constant(node.args[0]):
            return _personal(_str_constant(node.args[0]))
        if _searched_call(node):
            inside = list(node.args) + [keyword.value for keyword in node.keywords]
            return any(_offends(argument, raw_locals) for argument in inside)
    return False


def _inspected(call: ast.Call):
    """(expression, extra key) pairs a log call shows."""
    for argument in call.args:
        yield argument, None
    for keyword in call.keywords:
        if keyword.arg == "extra" and isinstance(keyword.value, ast.Dict):
            for key, value in zip(keyword.value.keys, keyword.value.values):
                yield value, _str_constant(key) if key is not None else None


def _raw_locals(function: ast.AST) -> frozenset:
    """The locals of a function assigned from a raw source, directly or through another such local."""
    assignments = []
    for node in ast.walk(function):
        if isinstance(node, ast.Assign):
            assignments.append((node.targets, node.value))
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
            assignments.append(([node.target], node.value))
    raw: set = set()
    changed = True
    while changed:
        changed = False
        for targets, value in assignments:
            if _is_raw(value, frozenset(raw)):
                for target in targets:
                    if isinstance(target, ast.Name) and target.id not in raw:
                        raw.add(target.id)
                        changed = True
    return frozenset(raw)


class _Scanner(ast.NodeVisitor):
    def __init__(self):
        self.lines = []
        self._raw = [frozenset()]

    def _function(self, node):
        self._raw.append(_raw_locals(node))
        self.generic_visit(node)
        self._raw.pop()

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def visit_Call(self, node):
        if _is_log_call(node) and any(
            _personal(key) or _offends(value, self._raw[-1]) for value, key in _inspected(node)
        ):
            self.lines.append(node.lineno)
        self.generic_visit(node)


def offending_lines(source: str) -> list:
    scanner = _Scanner()
    scanner.visit(ast.parse(source))
    return scanner.lines


def _sources():
    for root in ROOTS:
        for path in sorted((REPO / root).rglob("*.py")):
            relative = path.relative_to(REPO)
            if "migrations" in relative.parts:
                continue
            yield relative.as_posix(), path.read_text(encoding="utf-8")


def test_no_log_line_names_personal_data():
    sites = [f"{path}:{line}" for path, source in _sources() for line in offending_lines(source)]
    assert sites == [], (
        "These log calls show personal data; log ids, a length, mask_phone_number(...) or hide_named(...) "
        "instead:\n" + "\n".join(sites)
    )


FAILING = {
    "rule 1, a Name": 'logger.info("sent to %s", phone)',
    "rule 1, an Attribute": 'logger.info(f"hello {user.first_name}")',
    "rule 1, a str-key Subscript": 'logger.info("at %s", row["full_address"])',
    "rule 1, .get(key)": 'logger.warning("pin %s", row.get("latitude"))',
    "rule 1, an extra key": 'logger.info("saved", extra={"phone": 1})',
    "rule 1, an extra value": 'logger.info("saved", extra={"who": user.email})',
    "rule 2, request.get_json()": "logger.info(request.get_json(silent=True))",
    "rule 2, request.json": 'logger.info("body %s", request.json)',
    "rule 2, request.form": 'logger.info("form %s", request.form.get("x"))',
    "rule 2, response.json()": 'logger.debug("got %s", response.json())',
    "rule 2, typed text": 'logger.info(f"typed {update.message.text}")',
    "rule 2, effective typed text": 'logger.info("typed %s", update.effective_message.text[:40])',
    "rule 2, a local from typed text": (
        "async def handle(update):\n"
        "    typed = update.message.text.strip()[:50]\n"
        '    logger.info("typed %s", typed)\n'
    ),
    "rule 2, a local from request.get_json": (
        "def view():\n"
        "    incoming = request.get_json() or {}\n"
        '    logger.info(f"got {incoming}")\n'
    ),
    "rule 3, data": 'logger.debug(f"Request data: {data}")',
    "rule 3, payload": 'logger.info("p %s", payload)',
    "rule 3, body": 'logger.info("b %s", body)',
    "rule 3, params": 'logger.info("q %s", params)',
    "rule 3, fields": 'logger.info("f %s", fields)',
    "rule 3, *_data": 'logger.info("e %s", error_data)',
    "rule 3, *_payload": 'logger.info("w %s", webhook_payload)',
    "rule 3, *_body": 'logger.info("r %s", raw_body)',
    "inside a BoolOp": 'logger.info("p %s", phone or "-")',
    "inside an IfExp": 'logger.info("p %s", phone if ok else None)',
    "inside the % form": 'logger.info("p %s %s" % (order.id, phone))',
    "inside .format()": 'logger.info("p {}".format(phone))',
    "inside str()": 'logger.info("p " + str(phone))',
    "inside json.dumps()": "logger.info(json.dumps(data))",
    "inside loggable_json()": "logger.info(loggable_json(data))",
    "inside dict()": "logger.info(dict(template_data))",
    "inside list()": "logger.info(list(addresses))",
    "an app logger": 'current_app.logger.warning("p %s", phone)',
    "a getLogger receiver": 'logging.getLogger(__name__).error("p %s", phone)',
    "logger.log": 'logger.log(logging.INFO, "p %s", phone)',
}

PASSING = {
    "hide_named": 'logger.debug(f"Request data: {hide_named(data)}")',
    "len": 'logger.info("typed %s chars", len(text))',
    "mask_phone_number": 'logger.info("sent to %s", mask_phone_number(phone))',
    "an id": 'logger.info("order %s", order.id)',
    "a type name": 'logger.error(f"Unexpected structure: {type(data).__name__}")',
    "ALL_CAPS": 'logger.info("radius %s", ADDRESS_DUPLICATE_RADIUS_M)',
    "a telegram id": 'logger.info("user %s", telegram_id)',
    "not a logger": 'printer.info("p %s", phone)',
}


SNIPPETS = [(text, True) for text in FAILING.values()] + [(text, False) for text in PASSING.values()]
SNIPPET_IDS = [f"fails: {name}" for name in FAILING] + [f"passes: {name}" for name in PASSING]


@pytest.mark.parametrize("snippet, flagged", SNIPPETS, ids=SNIPPET_IDS)
def test_the_guard_flags_and_passes_synthetic_snippets(snippet, flagged):
    source = textwrap.dedent(snippet)
    if not flagged:
        assert offending_lines(source) == []
        return
    log_line = next(number for number, text in enumerate(source.splitlines(), 1) if "log" in text.split("(")[0])
    assert offending_lines(source) == [log_line]
