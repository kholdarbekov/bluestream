"""SEC-002: lint test that every staff-bot handler carries a role-guard decorator.

Telegram callback queries can be replayed by a user whose staff role has been
revoked since the conversation started. The defense is a require_* decorator
on EVERY state-mutating handler so each call re-checks the role from
``context.user_data['staff_roles']``.

This test AST-walks ``staff_bot/handlers/`` and fails if any async handler
function (signature: ``(self_or_update, [context], ...)``) is missing one of
the guard decorators. Auth-flow handlers that legitimately run pre-login are
declared in ``ALLOWLIST`` below — extending the allowlist requires a code
review and a justification comment.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterable, List, Tuple

# Decorator names that count as a valid guard. Adding a new one (e.g. for a
# new role) requires updating this set.
GUARD_DECORATORS = {
    "require_role",
    "require_delivery_driver",
    "require_operator",
    "require_sales_agent",
    "require_any_staff_role",
    "require_auth",
}

# Handlers that legitimately have no guard. Each entry MUST be justified —
# typically an entry-point that runs before the user is authenticated.
ALLOWLIST: set[Tuple[str, str]] = {
    # /start command — entry point, runs before any auth state exists.
    ("staff_bot/handlers/start.py", "start"),
    # Language picker shown during the /start conversation, before auth.
    ("staff_bot/handlers/start.py", "language_selected"),
    # /cancel inside the start ConversationHandler.
    ("staff_bot/handlers/start.py", "cancel"),
    # `BottleCollectionHandler.picker_callbacks`' inner closure: it binds one picker kind and only awaits the method
    # it wraps (`pick_line`, `type_picker_number`, `back_to_picker`, `confirm_picker`), each of which carries
    # @require_auth and @require_delivery_driver, so every call re-checks the role there
    # (test_the_picker_closure_only_wraps_guarded_handlers below pins that).
    ("staff_bot/handlers/delivery/bottle_collection.py", "bound"),
    # `BottleCollectionHandler.type_into_live_picker`: the global text router's call for EVERY staff member's stray
    # text. It only looks for a live trip picker in the caller's own `user_data` and, when one is found, awaits the
    # guarded `_type_into_driver_picker` (@require_auth + @require_delivery_driver); with none it answers False and
    # the text falls through to the main menu, so an operator or a sales agent is never told "not allowed" for
    # typing (test_the_text_router_hook_only_reaches_a_guarded_method below pins that).
    ("staff_bot/handlers/delivery/bottle_collection.py", "type_into_live_picker"),
}

REPO_ROOT = Path(__file__).resolve().parents[2]
HANDLERS_DIR = REPO_ROOT / "staff_bot" / "handlers"


def _decorator_names(decorators: Iterable[ast.expr]) -> List[str]:
    """Extract the decorator name (e.g. 'require_role' from @require_role(...))."""
    names: List[str] = []
    for d in decorators:
        if isinstance(d, ast.Call):
            f = d.func
            if isinstance(f, ast.Attribute):
                names.append(f.attr)
            elif isinstance(f, ast.Name):
                names.append(f.id)
        elif isinstance(d, ast.Name):
            names.append(d.id)
        elif isinstance(d, ast.Attribute):
            names.append(d.attr)
    return names


def _is_handler_function(node: ast.AST) -> bool:
    """Heuristic: async function whose first arg is ``update`` or ``self``."""
    if not isinstance(node, ast.AsyncFunctionDef):
        return False
    args = node.args.args
    if not args:
        return False
    arg_names = [a.arg for a in args]
    return arg_names[0] in ("update", "self") and (
        "update" in arg_names or "context" in arg_names
    )


def _walk_handler_files() -> List[Tuple[str, ast.AsyncFunctionDef]]:
    """Yield (relative_path, function_node) for every handler in staff_bot/handlers/."""
    found: List[Tuple[str, ast.AsyncFunctionDef]] = []
    for path in sorted(HANDLERS_DIR.rglob("*.py")):
        if path.name.startswith("__"):
            continue
        rel = str(path.relative_to(REPO_ROOT))
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if _is_handler_function(node):
                found.append((rel, node))
    return found


def test_every_staff_handler_has_role_guard() -> None:
    """Every staff handler must carry a require_* decorator (or be allowlisted)."""
    unguarded: List[str] = []

    for rel_path, node in _walk_handler_files():
        # Skip private helpers (convention: leading underscore = internal use).
        if node.name.startswith("_"):
            continue
        if (rel_path, node.name) in ALLOWLIST:
            continue
        decs = set(_decorator_names(node.decorator_list))
        if not (decs & GUARD_DECORATORS):
            unguarded.append(f"  {rel_path}:{node.lineno}  {node.name}  decorators={sorted(decs)}")

    assert not unguarded, (
        "SEC-002: the following staff-bot handlers are missing a require_* "
        "guard decorator. Either add the appropriate decorator OR justify "
        "the exception by adding the (path, name) tuple to ALLOWLIST in this "
        "test (with a comment explaining why).\n\n"
        + "\n".join(unguarded)
    )


def test_allowlist_entries_are_real() -> None:
    """Every ALLOWLIST entry must point to an actually-existing handler.

    Catches bitrot: a handler is renamed/deleted, the allowlist entry is left
    behind, and a future handler accidentally inherits the exemption.
    """
    handlers_by_path: dict[str, set[str]] = {}
    for rel_path, node in _walk_handler_files():
        handlers_by_path.setdefault(rel_path, set()).add(node.name)

    stale: List[str] = []
    for rel_path, name in ALLOWLIST:
        if rel_path not in handlers_by_path:
            stale.append(f"  ALLOWLIST entry ({rel_path}, {name}) — file doesn't exist")
        elif name not in handlers_by_path[rel_path]:
            stale.append(f"  ALLOWLIST entry ({rel_path}, {name}) — function doesn't exist in that file")

    assert not stale, (
        "ALLOWLIST contains entries that no longer match any handler. Remove "
        "them so the allowlist accurately reflects intentional exceptions:\n\n"
        + "\n".join(stale)
    )


def test_the_picker_closure_only_wraps_guarded_handlers() -> None:
    """The allowlisted `bound` closure is exempt only because every method `picker_callbacks` binds is guarded."""
    path = HANDLERS_DIR / "delivery" / "bottle_collection.py"
    tree = ast.parse(path.read_text())
    methods = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)}
    (factory,) = [
        node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "picker_callbacks"
    ]
    bound_methods = [
        call.args[0].attr
        for call in ast.walk(factory)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "bind"
        and call.args
        and isinstance(call.args[0], ast.Attribute)
    ]

    assert sorted(bound_methods) == ["back_to_picker", "confirm_picker", "pick_line", "type_picker_number"]
    unguarded = [
        name for name in bound_methods if not set(_decorator_names(methods[name].decorator_list)) & GUARD_DECORATORS
    ]
    assert not unguarded, unguarded


def test_the_text_router_hook_only_reaches_a_guarded_method() -> None:
    """The allowlisted `type_into_live_picker` is exempt only because the one handler it awaits is guarded."""
    path = HANDLERS_DIR / "delivery" / "bottle_collection.py"
    tree = ast.parse(path.read_text())
    methods = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)}
    awaited = [
        node.value.func.attr
        for node in ast.walk(methods["type_into_live_picker"])
        if isinstance(node, ast.Await) and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
    ]

    assert awaited == ["_type_into_driver_picker"]
    assert {"require_auth", "require_delivery_driver"} <= set(
        _decorator_names(methods["_type_into_driver_picker"].decorator_list)
    )
