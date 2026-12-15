"""Admin Settings-page values as a bot process sees them, for tests (spec 2026-12-13 §3).

A bot has no pull loader: its snapshot is only what `shared.settings.bot_sync` pushes from the `app_settings` rows.
`push_settings` drops any loader a Flask app registered in this test process and pushes `overrides` the same way, so
`get_setting` answers with them; the autouse `reset_settings_snapshot` (tests/conftest.py) forgets them after the test.
"""

from shared.settings import store


def push_settings(monkeypatch, **overrides) -> None:
    """Make `overrides` ({KEY: value}) the snapshot every `get_setting` in this test reads."""
    monkeypatch.setattr(store, "_loader", None)
    store.set_snapshot(overrides)
