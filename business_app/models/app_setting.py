"""`app_settings`: the admin's overrides of registered settings (spec 2026-12-13 §1).

A row exists only when an admin overrode a setting's default; no row means today's value (env, config class, code
literal), so a deploy with an empty table changes nothing. `key` is a `shared.settings.REGISTRY` key; `value` is the
setting's JSON form (`SettingDef.to_json`). `SettingsService` is the only writer; every process reads the rows
through `shared.settings.store`.
"""

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship

from business_app import db
from business_app.utils.timezone_utils import get_utc_now


class AppSetting(db.Model):
    __tablename__ = "app_settings"

    key = Column(String(100), primary_key=True)
    value = Column(JSON, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=get_utc_now, onupdate=get_utc_now)
    updated_by_id = Column(
        Integer, ForeignKey("users.id", name="fk_app_settings_updated_by_id_users", ondelete="SET NULL"), nullable=True
    )

    updated_by = relationship("User", foreign_keys=[updated_by_id])

    def __repr__(self) -> str:
        return f"<AppSetting {self.key}>"
