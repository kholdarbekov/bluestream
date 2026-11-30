"""Every reason the backend can publish as `phone_order_blocked_reason` (button audit B-36) reads real copy in the
staff bot (`staff.operator.phone_order_blocked.<reason>`), and a reason the bot has no key for reads the generic line.

The bot builds the reason's key with an f-string, which the literal key extractor cannot see, so this guard holds the
three places to one vocabulary: `shared.staff_constants.PHONE_ORDER_BLOCK_REASONS`, the values
`StaffService.phone_order_block` returns, and the seeded rows.
"""
import ast
import importlib.util
import inspect
import textwrap
from pathlib import Path

import pytest

from business_app.services import staff_service
from business_app.services.staff_service import StaffService
from shared.staff_constants import PHONE_ORDER_BLOCK_REASONS
from staff_bot.i18n import Translation

_SEED_PATH = Path(__file__).resolve().parents[2] / "scripts" / "seed_staff_translations.py"
_spec = importlib.util.spec_from_file_location("seed_staff_translations_phone_order_block", _SEED_PATH)
_SEED = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_SEED)

LANGUAGES = ("en", "uz", "ru")
GENERIC_KEY = "staff.operator.phone_order_blocked_generic"


def _returned_reasons() -> set:
    """What `phone_order_block` can return, read off its `return` statements (None aside)."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(StaffService.phone_order_block)))
    reasons = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Return) and node.value is not None:
            value = node.value
            if isinstance(value, ast.Constant):
                if value.value is not None:
                    reasons.add(value.value)
            elif isinstance(value, ast.Name):
                reasons.add(getattr(staff_service, value.id))
            else:
                pytest.fail(f"phone_order_block returns an expression this guard cannot read: {ast.dump(value)}")
    return reasons


def test_every_reason_the_backend_returns_is_in_the_shared_vocabulary():
    reasons = _returned_reasons()
    assert reasons, "phone_order_block returns no reason at all"
    assert reasons <= set(PHONE_ORDER_BLOCK_REASONS)


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("reason", PHONE_ORDER_BLOCK_REASONS)
def test_every_reason_has_seeded_copy(reason, language):
    assert _SEED._curated_value(f"staff.operator.phone_order_blocked.{reason}", language)


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_generic_line_is_seeded(language):
    assert _SEED._curated_value(GENERIC_KEY, language)


def test_the_bot_requires_every_reason_key():
    """`/health` checks the reason keys too: the dynamic family is registered from the same tuple."""
    required = Translation().get_required_staff_keys(force_refresh=True)
    assert {f"staff.operator.phone_order_blocked.{reason}" for reason in PHONE_ORDER_BLOCK_REASONS} | {
        GENERIC_KEY
    } <= required
