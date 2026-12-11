"""Every string the "Unfinished sign-ups" admin page shows is seeded, in three languages (Task 18).

The admin UI reads `t('<key>', '<English default>')`; the DB row is what an admin really sees once seeded. So each
key the page and the menu spell must be seeded with an English value equal to the JSX default (no silent drift
between what the tests render and what production shows) and a non-empty uz and ru value; and no seeded key may be
left unused by the page.
"""

import re
from pathlib import Path

import pytest

from scripts.seed_backend_translations import ADMIN_UI_ONBOARDING_REMINDERS_TRANSLATIONS, BACKEND_TRANSLATIONS

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
SOURCES = (
    REPO / "admin_ui" / "src" / "pages" / "OnboardingReminders.js",
    REPO / "admin_ui" / "src" / "components" / "layout" / "AdminLayout.js",
)
_CALL = re.compile(r"t\(\s*'(ui\.(?:nav\.onboarding_reminders|onboarding_reminders\.[a-z0-9_.]+))',\s*'([^']*)'")
# The page's per-code label fallbacks: `const <FAMILY>_FALLBACKS = new Map([['<code>', '<English>'], ...]);`, each the
# default of `t('ui.onboarding_reminders.<family>.<code>')`.
_FALLBACK_MAP = re.compile(r"const ([A-Z]+)_FALLBACKS = new Map\(\[(.*?)\]\);", re.DOTALL)
_PAIR = re.compile(r"\['([a-z_]+)', '([^']*)'\]")


def _fallbacks() -> dict:
    """`{family: {code: English}}` of the page's fallback maps."""
    page = SOURCES[0].read_text("utf-8")
    return {family.lower(): dict(_PAIR.findall(body)) for family, body in _FALLBACK_MAP.findall(page)}


def _used() -> dict:
    found = {}
    calls = [pair for source in SOURCES for pair in _CALL.findall(source.read_text("utf-8"))]
    calls += [
        (f"ui.onboarding_reminders.{family}.{code}", default)
        for family, labels in _fallbacks().items()
        for code, default in labels.items()
    ]
    for key, default in calls:
        assert found.setdefault(key, default) == default, f"{key} has two different defaults"
    return found


def test_every_code_the_summary_publishes_has_a_seeded_label():
    """The page builds its rows from the payload's keys; each code the backend can publish has its label seeded (a
    new code would still render, labelled by its key, until it is)."""
    from business_app.models.customer_nudge import NUDGE_KINDS, ONBOARDING_STEPS
    from shared.constants import NUDGE_REASON_CODES

    fallbacks = _fallbacks()
    assert set(fallbacks) == {"kind", "step", "reason"}
    assert set(fallbacks["kind"]) == set(NUDGE_KINDS)
    assert set(fallbacks["step"]) == set(ONBOARDING_STEPS)
    assert set(fallbacks["reason"]) == set(NUDGE_REASON_CODES)


def test_the_page_spells_every_key_it_seeds():
    assert set(_used()) == set(ADMIN_UI_ONBOARDING_REMINDERS_TRANSLATIONS)


@pytest.mark.parametrize("key, default", sorted(_used().items()))
def test_each_key_is_seeded_in_three_languages_with_the_jsx_default(key, default):
    row = BACKEND_TRANSLATIONS[key]
    assert row["en"] == default
    assert row["uz"] and row["uz"].strip()
    assert row["ru"] and row["ru"].strip()
