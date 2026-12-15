"""uz/ru copy of the admin Settings page's registry strings, one module per settings group (spec 2026-12-13 §7).

English is never written here: it is the registry's (`shared/settings/groups.py`, `shared/settings/defs/<group>.py`),
so the seeded English can never drift from what the page falls back to. Each module holds, for its group:

    GROUP    = {"uz": {"label": ..., "description": ...}, "ru": {...}}
    LINKS    = {<related page slug>: {"uz": ..., "ru": ...}}            # group.<id>.link.<slug>
    SECTIONS = {<def section>: {"uz": ..., "ru": ...}}                   # section.<group>.<slug>
    SETTINGS = {<KEY>: {"uz": {"label": ..., "description": ...[, "warning": ...]}, "ru": {...}}}

A new def needs its entry in SETTINGS (and SECTIONS for a new section) before scripts/seed_ui_settings_translations.py
runs; tests/unit/test_settings_ui_translation_seed.py says which are missing.
"""

from ui_settings_translations import (
    bots,
    company,
    delivery,
    engagement,
    orders,
    payments,
    sales_staff,
    security,
    system,
)

BY_GROUP = {
    "company": company,
    "orders": orders,
    "payments": payments,
    "delivery": delivery,
    "engagement": engagement,
    "sales_staff": sales_staff,
    "security": security,
    "bots": bots,
    "system": system,
}
