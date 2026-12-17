"""Canonical user-type helpers."""

from typing import Any, Iterable, Optional

from shared.enums import UserType
from shared.enums import EntitySubtype
from shared.staff_constants import STAFF_ROLES

LEGACY_ENTITY_BUSINESS_TYPES = {
    "business",
    "corporation",
    "small_business",
    "non_profit",
    "government",
}

STAFF_ROLE_VALUES = frozenset(STAFF_ROLES)

VALID_USER_TYPE_VALUES = (
    UserType.INDIVIDUAL.value,
    UserType.ENTITY.value,
    UserType.STAFF.value,
)


def _normalize_enum_or_string(value: Any) -> Optional[str]:
    if value is None:
        return None
    if hasattr(value, "value"):
        return str(value.value).strip().lower()
    if isinstance(value, str):
        normalized = value.strip().lower()
        return normalized or None
    return str(value).strip().lower() or None


def _normalize_staff_roles(staff_roles: Any) -> list[str]:
    if not staff_roles:
        return []
    if isinstance(staff_roles, str):
        return [staff_roles.strip().lower()] if staff_roles.strip() else []
    if isinstance(staff_roles, Iterable):
        normalized = []
        for role in staff_roles:
            normalized_role = _normalize_enum_or_string(role)
            if normalized_role and normalized_role not in normalized:
                normalized.append(normalized_role)
        return normalized
    return []


def normalize_user_type(
    value: Any,
    *,
    role: Any = None,
    staff_roles: Any = None,
    legacy_business_type: Any = None,
) -> str:
    """Resolve canonical user type from stored value plus legacy signals."""
    normalized_value = _normalize_enum_or_string(value)
    normalized_role = _normalize_enum_or_string(role)
    normalized_staff_roles = _normalize_staff_roles(staff_roles)
    normalized_legacy_business_type = _normalize_enum_or_string(legacy_business_type)

    if normalized_value in VALID_USER_TYPE_VALUES:
        return normalized_value
    if normalized_role in STAFF_ROLE_VALUES or any(role in STAFF_ROLE_VALUES for role in normalized_staff_roles):
        return UserType.STAFF.value
    if normalized_legacy_business_type in LEGACY_ENTITY_BUSINESS_TYPES:
        return UserType.ENTITY.value
    return UserType.INDIVIDUAL.value


def is_entity_user_type(
    value: Any,
    *,
    role: Any = None,
    staff_roles: Any = None,
    legacy_business_type: Any = None,
) -> bool:
    return (
        normalize_user_type(
            value,
            role=role,
            staff_roles=staff_roles,
            legacy_business_type=legacy_business_type,
        )
        == UserType.ENTITY.value
    )


def infer_non_staff_user_type(value: Any) -> str:
    """The customer type for admin input and for the map and analytics payloads (Task 5, O4).

    `entity` or `individual`, never the retired `staff`."""
    normalized = _normalize_enum_or_string(value)
    if normalized in LEGACY_ENTITY_BUSINESS_TYPES or normalized == UserType.ENTITY.value:
        return UserType.ENTITY.value
    return UserType.INDIVIDUAL.value


def has_legacy_staff_type(user: Any) -> bool:
    """True when the row's stored ``user_type`` is the retired value ``'staff'``.

    It answers "is this row's customer type the retired value", never "is this person staff":
    staff-ness is ``StaffService.is_staff`` (roles only). The admin user form freezes such a row's
    type and legal data (Phase 1, O8/O9). It goes away with the column (spec Phase 6/7)."""
    return _normalize_enum_or_string(getattr(user, "user_type", None)) == UserType.STAFF.value


def customer_type_without_staff(user: Any) -> str:
    """The customer type a person has once the retired stored value ``'staff'`` is off the row (spec 2026-12-16 R9).

    `entity` when the row has a business subtype, else `individual`. Any other stored type is returned as it is."""
    if not has_legacy_staff_type(user):
        return normalize_user_type(user.user_type)
    return UserType.ENTITY.value if normalize_entity_subtype(user.entity_subtype) else UserType.INDIVIDUAL.value


VALID_ENTITY_SUBTYPE_VALUES = (
    EntitySubtype.WORKPLACE.value,
    EntitySubtype.GROCERY_STORE.value,
)


def normalize_entity_subtype(value: Any) -> Optional[str]:
    """Coerce input into a canonical entity_subtype string or None."""
    normalized = _normalize_enum_or_string(value)
    if normalized in VALID_ENTITY_SUBTYPE_VALUES:
        return normalized
    return None


def is_grocery_store_subtype(value: Any) -> bool:
    return normalize_entity_subtype(value) == EntitySubtype.GROCERY_STORE.value


def is_workplace_subtype(value: Any) -> bool:
    return normalize_entity_subtype(value) == EntitySubtype.WORKPLACE.value
