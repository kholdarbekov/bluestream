"""Admin-editable settings (spec docs/superpowers/specs/2026-12-13-admin-settings-page-design.md).

`get_setting("KEY")` is the one read for code outside Flask config (bots, import-time constants, validators);
backend `current_app.config["KEY"]` readers get the same value through `SettingsAwareConfig`. How to add a setting:
`shared/settings/registry.py`.
"""

from shared.settings.groups import GROUPS, GROUPS_BY_ID, RelatedPage, SettingGroup
from shared.settings.registry import REGISTRY
from shared.settings.store import (
    SNAPSHOT_TTL_SECONDS,
    default_value,
    get_override,
    get_setting,
    invalidate,
    set_loader,
    set_snapshot,
)
from shared.settings.types import FLASK_CONFIG, SettingDef, SettingValueError

__all__ = [
    "FLASK_CONFIG",
    "GROUPS",
    "GROUPS_BY_ID",
    "REGISTRY",
    "RelatedPage",
    "SNAPSHOT_TTL_SECONDS",
    "SettingDef",
    "SettingGroup",
    "SettingValueError",
    "default_value",
    "get_override",
    "get_setting",
    "invalidate",
    "set_loader",
    "set_snapshot",
]
