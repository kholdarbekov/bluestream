"""The admin page's fixture against the summary the backend builds (unfinished-reminders Task 18).

`tests/fixtures/admin_onboarding_reminders/summary.json` (`SUMMARY_FIXTURE`) is written by
`tests/integration/test_admin_onboarding_reminders_summary_api.py` from its seeded scenario; the admin UI's Vitest
renders the page from it. Here the summary is built for the same small scenario by the service itself: every key
path the fixture holds must still be in what `onboarding_reminders_summary` returns, so a renamed or dropped figure
fails here before the page reads a key the backend no longer sends.
"""

import json

import pytest

from business_app.services.onboarding_reminders.summary import onboarding_reminders_summary
from tests.integration.nudge_builders import NOW, SUMMARY_FIXTURE, summary_scenario


def _missing(expected, actual, path="summary"):
    """The key paths of `expected` that `actual` lacks."""
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            yield path
            return
        for key, value in expected.items():
            if key not in actual:
                yield f"{path}.{key}"
            else:
                yield from _missing(value, actual[key], f"{path}.{key}")


@pytest.mark.contract
def test_onboarding_reminders_summary_matches_admin_fixture(db):
    summary_scenario(db)
    built = json.loads(json.dumps(onboarding_reminders_summary(now=NOW)))
    assert list(_missing(json.loads(SUMMARY_FIXTURE.read_text("utf-8")), built)) == []
