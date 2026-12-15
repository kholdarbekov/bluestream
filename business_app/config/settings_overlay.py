"""The Flask side of the admin Settings (spec 2026-12-13 §3): `app.config` serves the admin's overrides.

`SettingsAwareConfig.__getitem__` / `.get` return the override of a registered key when the admin set one, else the
dict value exactly as today (the config class's value, or whatever a test put there). So every existing
`current_app.config["KEY"]` reader — services, Celery tasks, Jinja `config[...]` — becomes live with no per-site
edit. `SettingsAwareFlask` makes Flask build its config with this class.

`load_overrides` is the backend/Celery pull loader (`shared.settings.set_loader`, registered in `create_app`).
"""

from __future__ import annotations

from typing import Any, List, Tuple

from flask import Config, Flask, has_app_context
from sqlalchemy import select
from sqlalchemy.pool import StaticPool

from shared.settings.registry import REGISTRY
from shared.settings.store import get_override


class SettingsAwareConfig(Config):
    """Flask config that answers a registered key with the admin's override when there is one."""

    def __getitem__(self, key: Any) -> Any:
        if key in REGISTRY:
            found, value = get_override(key)
            if found:
                return value
        return super().__getitem__(key)

    def get(self, key: Any, default: Any = None) -> Any:
        if key in REGISTRY:
            found, value = get_override(key)
            if found:
                return value
        return super().get(key, default)


class SettingsAwareFlask(Flask):
    config_class = SettingsAwareConfig


def make_override_loader(app: Flask):
    """The loader `create_app` registers: the override rows, read in the current app context (else `app`'s)."""

    def _load() -> List[Tuple[str, Any]]:
        if has_app_context():
            return load_overrides()
        with app.app_context():
            return load_overrides()

    return _load


def load_overrides() -> List[Tuple[str, Any]]:
    """`(key, value)` for every `app_settings` row, on a connection of its own (never the request's transaction).

    One exception: an in-memory SQLite engine (the test suite) has ONE shared connection (`StaticPool`). A second
    checkout would roll that connection back when it is returned, wiping the test's pending work, so the read goes
    through the session's own connection instead — it sees the same rows either way.
    """
    from business_app import db
    from business_app.models.app_setting import AppSetting

    table = AppSetting.__table__
    statement = select(table.c.key, table.c.value)
    engine = db.engine
    if isinstance(engine.pool, StaticPool):
        return [tuple(row) for row in db.session.connection().execute(statement)]
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(statement)]
