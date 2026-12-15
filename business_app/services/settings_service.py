"""The admin Settings page's reads and writes (spec 2026-12-13 §5). The only writer of `app_settings`.

* `list_settings()`: every registered setting with its metadata, default, override, effective value and source.
* `update(changes, actor)`: coerce + range/choice check each value, run the cross-field rules the change touches on
  the merged view, upsert the rows (an override equal to the default is stored anyway: an explicit pin), then
  refresh this process's snapshot and write ONE `SETTINGS_CHANGED` audit row.
* `reset(keys, actor)`: delete the rows, so those settings read their defaults again (same rule scope as update).

Rule scope: a def's bounds check and `validate` run when the def is in the change set, or when a key in its
`depends_on` is. Never on unrelated saves, so one out-of-range .env value cannot block the whole page. A lowered
order limit is also checked against the ACTIVE or PAUSED subscriptions it would break (`_subscription_errors`).

Both writes answer `restart_required`: the services to restart for the restart-bound settings whose value changed.
Every refusal is a `SettingsValidationError` carrying `{KEY: sentence}`.

Audit shape: `old_values=[{"setting": K, "before": v}]`, `new_values=[{"setting": K, "after": v}]`. Never a dict
keyed by setting name: the audit sanitizer redacts any dict key containing "key", "token", "secret" ... so
`{"CACHE_KEY_TTL": 5}` would be logged as `[REDACTED]`.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Mapping, Optional

from business_app import db
from business_app.models.app_setting import AppSetting
from business_app.models.audit import AuditEventType, AuditSeverity
from business_app.utils.audit_logger import audit_logger
from business_app.utils.exceptions import ValidationError
from business_app.utils.transactions import transactional
from shared.settings import GROUPS, REGISTRY, SettingDef, SettingValueError, default_value, invalidate

SOURCE_OVERRIDE = "override"
SOURCE_ENVIRONMENT = "environment"
SOURCE_DEFAULT = "default"

UNKNOWN_SETTING = "Unknown setting"


class SettingsValidationError(ValidationError):
    """A save refused: `field_errors` maps each refused key to the sentence shown next to it."""

    def __init__(self, field_errors: Mapping[str, str]):
        self.field_errors = dict(field_errors)
        super().__init__(
            "Some settings were not saved",
            validation_errors=[f"{key}: {message}" for key, message in self.field_errors.items()],
            error_code="SETTINGS_INVALID",
        )


class SettingsService:
    """Stateless; every method reads the registry and the `app_settings` rows."""

    # ── reads ─────────────────────────────────────────────────────────────

    @classmethod
    def list_settings(cls) -> Dict[str, Any]:
        """`{groups: [...], settings: [...]}` in registry order (group, then the def's place in its module)."""
        rows = cls._rows()
        return {
            "groups": [cls._group_row(group) for group in GROUPS],
            "settings": [cls._setting_row(definition, rows.get(key)) for key, definition in REGISTRY.items()],
        }

    @staticmethod
    def client_values() -> Dict[str, Any]:
        """`{KEY: effective value}` for the `client=True` settings: what the admin UI reads once at boot."""
        from shared.settings import get_setting

        return {key: definition.to_json(get_setting(key)) for key, definition in REGISTRY.items() if definition.client}

    # ── writes ────────────────────────────────────────────────────────────

    @classmethod
    def update(cls, changes: Mapping[str, Any], actor) -> Dict[str, Any]:
        """Save `changes` (`{KEY: value}`) as overrides. `SettingsValidationError` refuses the whole save."""
        errors: Dict[str, str] = {}
        cleaned: Dict[str, Any] = {}
        for key, raw in _registry_order(changes.items()):
            definition = REGISTRY.get(key)
            if definition is None:
                errors[key] = UNKNOWN_SETTING
                continue
            try:
                cleaned[key] = definition.clean(raw)
            except SettingValueError as exc:
                errors[key] = str(exc)
        if errors:
            raise SettingsValidationError(errors)
        if not cleaned:
            return {"changed": [], "restart_required": []}

        before = cls._effective_values()
        after = {**before, **cleaned}
        errors = cls._refusals(cleaned, before, after)
        if errors:
            raise SettingsValidationError(errors)

        cls._upsert(cleaned, actor)
        return cls._after_write("update_settings", list(cleaned), before, after)

    @classmethod
    def reset(cls, keys: Iterable[str], actor) -> Dict[str, Any]:
        """Delete the overrides of `keys`: they read their defaults again. Unknown keys refuse the reset."""
        keys = [key for key, _ in _registry_order((key, None) for key in dict.fromkeys(keys))]
        errors = {key: UNKNOWN_SETTING for key in keys if key not in REGISTRY}
        if errors:
            raise SettingsValidationError(errors)
        overridden = cls._rows()
        keys = [key for key in keys if key in overridden]  # resetting a setting with no override changes nothing
        if not keys:
            return {"changed": [], "restart_required": []}

        before = cls._effective_values()
        after = {**before, **{key: default_value(REGISTRY[key]) for key in keys}}
        errors = cls._refusals(keys, before, after)
        if errors:
            raise SettingsValidationError(errors)
        cls._delete(keys)
        return cls._after_write("reset_settings", keys, before, after)

    # ── internals ─────────────────────────────────────────────────────────

    @staticmethod
    @transactional
    def _upsert(cleaned: Mapping[str, Any], actor) -> None:
        actor_id = getattr(actor, "id", None)
        existing = {row.key: row for row in AppSetting.query.filter(AppSetting.key.in_(list(cleaned))).all()}
        for key, value in cleaned.items():
            row = existing.get(key) or AppSetting(key=key)
            row.value = REGISTRY[key].to_json(value)
            row.updated_by_id = actor_id
            db.session.add(row)

    @staticmethod
    @transactional
    def _delete(keys: List[str]) -> None:
        AppSetting.query.filter(AppSetting.key.in_(keys)).delete(synchronize_session=False)

    @classmethod
    def _after_write(cls, action: str, keys: List[str], before: Mapping[str, Any], after: Mapping[str, Any]):
        """After the commit: this process reads the new values at once, one audit row, the restart list."""
        invalidate()
        audit_logger.log_event(
            event_type=AuditEventType.SETTINGS_CHANGED,
            action=action,
            severity=AuditSeverity.MEDIUM,
            resource_type="app_settings",
            description=f"Admin settings {'reset' if action == 'reset_settings' else 'changed'}: {', '.join(keys)}",
            old_values=[{"setting": key, "before": REGISTRY[key].to_json(before[key])} for key in keys],
            new_values=[{"setting": key, "after": REGISTRY[key].to_json(after[key])} for key in keys],
        )
        changed = [key for key in keys if before[key] != after[key]]
        restart = sorted(
            {
                service
                for key in changed
                if REGISTRY[key].apply == "restart"
                for service in REGISTRY[key].restart_services
            }
        )
        return {"changed": changed, "restart_required": restart}

    @classmethod
    def _effective_values(cls) -> Dict[str, Any]:
        """Every registered key's value now, from the rows themselves (not this process's snapshot)."""
        rows = cls._rows()
        values = {}
        for key, definition in REGISTRY.items():
            override = cls._clean_override(definition, rows.get(key))
            values[key] = override if override is not _NO_OVERRIDE else default_value(definition)
        return values

    @classmethod
    def _refusals(cls, changed: Iterable[str], before: Mapping[str, Any], after: Mapping[str, Any]) -> Dict[str, str]:
        """Every `{KEY: sentence}` that refuses the save: the defs' own rules, then the checks against saved rows."""
        changed = set(changed)
        return {**_subscription_errors(changed, before, after), **cls._rule_errors(changed, after)}

    @staticmethod
    def _rule_errors(changed: Iterable[str], effective: Mapping[str, Any]) -> Dict[str, str]:
        """`{KEY: sentence}` from the defs the change touches: the changed keys (already range-checked when saved;
        a reset key takes its default) and the defs whose `depends_on` names one of them, whose own unchanged value
        is range-checked too before their rule runs."""
        changed = set(changed)
        errors = {}
        for key, definition in REGISTRY.items():
            if key not in changed:
                if not changed.intersection(definition.depends_on):
                    continue
                try:
                    definition.check(effective[key])
                except SettingValueError as exc:
                    errors[key] = str(exc)
                    continue
            if definition.validate is None:
                continue
            message = definition.validate(effective[key], effective)
            if message:
                errors[key] = message
        return errors

    @staticmethod
    def _rows() -> Dict[str, AppSetting]:
        return {row.key: row for row in AppSetting.query.all()}

    @staticmethod
    def _clean_override(definition: SettingDef, row: Optional[AppSetting]):
        """A row's value as the store would read it; `_NO_OVERRIDE` for no row or one that no longer validates."""
        if row is None:
            return _NO_OVERRIDE
        try:
            return definition.clean(row.value)
        except SettingValueError:
            return _NO_OVERRIDE

    @staticmethod
    def _group_row(group) -> Dict[str, Any]:
        return {
            "id": group.id,
            "label": group.label,
            "description": group.description,
            "related_pages": [{"slug": p.slug, "label": p.label, "path": p.path} for p in group.related_pages],
        }

    @classmethod
    def _setting_row(cls, definition: SettingDef, row: Optional[AppSetting]) -> Dict[str, Any]:
        default = definition.to_json(default_value(definition))
        override = cls._clean_override(definition, row)
        if row is not None:
            source = SOURCE_OVERRIDE
        elif definition.key in os.environ:
            source = SOURCE_ENVIRONMENT
        else:
            source = SOURCE_DEFAULT
        return {
            "key": definition.key,
            "group": definition.group,
            "section": definition.section,
            "type": definition.type,
            "label": definition.label,
            "description": definition.description,
            "unit": definition.unit,
            "min": definition.min,
            "max": definition.max,
            "choices": list(definition.choices) if definition.choices is not None else None,
            "apply": definition.apply,
            "restart_services": list(definition.restart_services),
            "services": list(definition.services),
            "warning": definition.warning,
            "client": definition.client,
            "default_value": default,
            "override_value": row.value if row is not None else None,
            "effective_value": definition.to_json(override) if override is not _NO_OVERRIDE else default,
            "source": source,
            "updated_at": row.updated_at.isoformat() if row is not None and row.updated_at else None,
            "updated_by": cls._actor_name(row.updated_by) if row is not None else None,
        }

    @staticmethod
    def _actor_name(user) -> Optional[str]:
        if user is None:
            return None
        return user.full_name or user.email or user.phone


_NO_OVERRIDE = object()
_POSITION = {key: index for index, key in enumerate(REGISTRY)}

# The order limits an ACTIVE or PAUSED subscription's billing order must fit: (setting, the
# `SubscriptionService.live_subscriptions_over_order_limits` argument it is, what the subscriptions hold).
_SUBSCRIPTION_ORDER_LIMITS = (
    ("MAX_ORDER_ITEMS", "max_products", "more products than this"),
    ("MAX_QUANTITY_PER_ITEM", "max_quantity", "a larger quantity of one product than this"),
)
# The refusal names at most this many subscriptions (oldest first), then "and N more", so the alert under the field
# stays readable however many subscriptions a lowered limit would break.
_SUBSCRIPTIONS_NAMED = 20


def _subscription_errors(changed, before: Mapping[str, Any], after: Mapping[str, Any]) -> Dict[str, str]:
    """An order limit lowered below what an ACTIVE or PAUSED subscription holds is refused, naming those subscriptions:
    each of their billing orders (a paused one's once it is resumed) would otherwise be refused every day, and the
    customer is not told (owner decision 7, 2026-12-14; paused added by its 2b follow-up 1). It reads the database,
    so it lives here rather than in the def's `validate` (shared/ never queries it). A Reset that lowers a limit to
    its default is refused the same way. Raising a limit, or saving it unchanged, is never refused."""
    from business_app.services.subscription_service import SubscriptionService

    errors = {}
    for key, argument, holding in _SUBSCRIPTION_ORDER_LIMITS:
        if key not in changed or after[key] >= before[key]:
            continue
        over = SubscriptionService.live_subscriptions_over_order_limits(**{argument: after[key]})
        if over:
            names = ", ".join(_subscription_name(subscription) for subscription in over[:_SUBSCRIPTIONS_NAMED])
            if len(over) > _SUBSCRIPTIONS_NAMED:
                names += f" and {len(over) - _SUBSCRIPTIONS_NAMED} more"
            errors[key] = f"Active or paused subscriptions hold {holding}; edit them first: {names}"
    return errors


def _subscription_name(subscription) -> str:
    """`#<id> <customer name> (<phone>)`, the parts the customer has."""
    user = subscription.user
    parts = [f"#{subscription.id}"]
    if user is not None and user.full_name:
        parts.append(user.full_name)
    if user is not None and user.phone:
        parts.append(f"({user.phone})")
    return " ".join(parts)


def _registry_order(pairs):
    """`(key, value)` pairs in registry order (unknown keys last), so the audit row and the answers read the same
    whatever order the client's JSON had."""
    return sorted(pairs, key=lambda pair: _POSITION.get(pair[0], len(_POSITION)))
