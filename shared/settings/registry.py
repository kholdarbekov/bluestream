"""`REGISTRY`: every admin-editable setting, assembled from `shared/settings/defs/*` (spec 2026-12-13 §2).

How to add a setting
====================

1. Append a `SettingDef` to `DEFS` in `shared/settings/defs/<group>.py`:

       SettingDef(
           key="MAX_CART_ITEMS",                        # the existing env/config name
           group="orders", section="limits", type="int",
           default=lambda: business_config.MAX_CART_ITEMS,   # today's value, from its existing SSOT
           label="...", description="...",              # English; the i18n fallback, byte-equal to the seed
           unit="items", min=1, max=500,
           services=("business_app", "telegram_bot"),   # who reads it
       )

   * `default` is a zero-arg callable returning today's value, or `FLASK_CONFIG` to keep the raw
     `current_app.config[KEY]` (per-environment config-class values; backend/Celery readers only).
   * A value bound once at process start: `apply="restart", restart_services=("staff_bot", ...)`.
   * A value Celery beat builds its schedule from (a crontab time, an interval): `beat_reload=True` with
     "celery_beat" in `services` and `apply="live"`; read it in `make_celery` through `beat_settings(app)`
     (business_app/tasks/celery_app.py). `DBBackedScheduler` restarts beat when it changes, so no one restarts by
     hand. Beat starts from `-S business_app.tasks.db_scheduler:DBBackedScheduler` (every compose file + Dockerfile).
   * A Flask-Limiter limit string (`limiter.limit(setting_limit("KEY"))`, business_app/utils/rate_limiting.py) or the
     `rate_limit` / `rate_limit_by_telegram_id` decorators' numbers (`rate_limit("MAX_KEY", "WINDOW_KEY")`) resolve
     per request; a limit string def uses `validate=rate_limit_string` (shared/settings/validators.py).
   * A phone number shown to customers (company lines): `validate=phone_number` (shared/settings/validators.py).
   * A rule spanning two settings: `validate=lambda value, effective: "message" or None` (`effective` maps every key
     to its post-save value) plus `depends_on=("OTHER_KEY", ...)`, the keys the rule reads. A def's bounds check and
     `validate` run only when that def is in the save/reset, or when one of its `depends_on` keys is; never on
     unrelated saves, so one out-of-range .env value cannot block the page. List every key the rule reads: one left
     out lets a save of that key break the rule unnoticed. Reuse the existing parser for the rule
     (`ReminderConfig.from_mapping`, `NudgeConfig`, the hh:mm helpers), never a copy of it.
   * `warning=` for dangerous knobs (shown before save); `client=True` to publish it on
     `GET /api/admin/settings/client` for the admin UI.

2. Make every reader go through the store:
   * backend `current_app.config["KEY"]` readers need nothing: `SettingsAwareConfig` serves the override —
     unless they copy it once into a long-lived object (`self.x = current_app.config["KEY"]` in a service
     `__init__`, a module-level constant): turn that copy into a property / call-time read
     (see `OrderService.min_order_amount`);
   * a `FLASK_CONFIG` default may not list a bot in `services` (asserted below): the bots have no Flask config;
   * import-time readers (`from shared.business_config import KEY`, bots, validators) call
     `shared.settings.get_setting("KEY")` at the point of use, not at import.

3. Delete per-call-site fallback literals for the key, add the uz/ru labels
   (`scripts/ui_settings_translations/<group>.py`), and test through `PATCH /api/admin/settings`.
"""

from __future__ import annotations

from typing import Dict

from shared.settings.defs import GROUP_MODULES
from shared.settings.groups import GROUPS_BY_ID
from shared.settings.types import FLASK_CONFIG, SettingDef

_BOTS = {"telegram_bot", "staff_bot"}


def _assemble(modules=GROUP_MODULES) -> Dict[str, SettingDef]:
    """The registry from `modules` (each with `DEFS`); `ValueError` names the first def that breaks a rule."""
    registry: Dict[str, SettingDef] = {}
    for module in modules:
        for definition in module.DEFS:
            if definition.key in registry:
                raise ValueError(f"setting {definition.key} is registered twice")
            if definition.group not in GROUPS_BY_ID:
                raise ValueError(f"setting {definition.key} names unknown group {definition.group!r}")
            if definition.default is FLASK_CONFIG and _BOTS & set(definition.services):
                raise ValueError(f"setting {definition.key}: the bots have no Flask config; give it a code default")
            if definition.group != module.__name__.rsplit(".", 1)[-1]:
                raise ValueError(f"setting {definition.key} (group {definition.group}) sits in {module.__name__}")
            registry[definition.key] = definition
    # After every def is in: a key may depend on one registered in a later group.
    for definition in registry.values():
        unknown = [key for key in definition.depends_on if key not in registry]
        if unknown:
            raise ValueError(f"setting {definition.key} depends_on unregistered {unknown}")
    return registry


REGISTRY: Dict[str, SettingDef] = _assemble()
