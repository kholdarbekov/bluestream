"""Request bodies of the admin Settings routes (spec 2026-12-13 §6). Values stay `Any` here: each setting's own type
rule (`shared.settings.SettingDef.clean`) coerces and checks them in `SettingsService`, which answers per key."""

from typing import Any, Dict, List

from pydantic import BaseModel, ConfigDict, Field


class SettingsPatch(BaseModel):
    """`PATCH /api/admin/settings`: `{changes: {KEY: value}}`."""

    model_config = ConfigDict(extra="forbid")

    changes: Dict[str, Any] = Field(..., min_length=1)


class SettingsReset(BaseModel):
    """`POST /api/admin/settings/reset`: `{keys: [KEY, ...]}`."""

    model_config = ConfigDict(extra="forbid")

    keys: List[str] = Field(..., min_length=1)
