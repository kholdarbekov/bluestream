"""Who is former staff: the one rule, its SQL twin, the refusals every other door gives, and Return to staff's own (spec
2026-12-16 §5.8, §5.9, §6.1, §6.5).

A person is former staff while they have an open `StaffDeparture` (`returned_at` is NULL). Return to staff closes it,
and is the only way back. Their role is not asked: that is `StaffService.is_staff`.

The driver and the agent list ask something else, `left_role_clause`: who was removed and does not work in that role.
"""

from typing import Any, Iterable, Optional, Set, Union

from sqlalchemy import and_, not_, select
from sqlalchemy.sql.elements import ColumnElement

from business_app import db
from business_app.models.staff_departure import StaffDeparture
from business_app.models.user import User
from business_app.utils.exceptions import ConflictError, ForbiddenError
from shared.enums import UserRole

# The reasons about who asks (403). Every other one is about the person asked for (409).
_ABOUT_THE_ACTOR = ("self", "admin_only")


def open_departure(user_id: int) -> Optional[StaffDeparture]:
    """The departure the person has not returned from, or None. There is at most one."""
    return StaffDeparture.query.filter(
        StaffDeparture.user_id == user_id, StaffDeparture.returned_at.is_(None)
    ).one_or_none()


def is_former_staff(user_id: int) -> bool:
    return open_departure(user_id) is not None


def former_staff_clause(model=User) -> ColumnElement[bool]:
    """SQL twin of `is_former_staff`. Two-valued, so a negation keeps everyone else. `model` takes an alias."""
    return (
        select(StaffDeparture.id)
        .where(StaffDeparture.user_id == model.id, StaffDeparture.returned_at.is_(None))
        .correlate(model)
        .exists()
    )


def left_role_clause(profile, role: str) -> ColumnElement[bool]:
    """SQL: the `User` has a row in `profile`, the role's profile table, does not hold `role`, and was removed from
    staff at least once, back in another role or not. A left-over profile of somebody never removed does not count.
    Two-valued, like `former_staff_clause`."""
    from business_app.services.staff_service import StaffService  # it imports this module

    return and_(
        select(profile.id).where(profile.user_id == User.id).correlate(User).exists(),
        not_(StaffService.staff_role_member_filter(role)),
        select(StaffDeparture.id).where(StaffDeparture.user_id == User.id).correlate(User).exists(),
    )


def user_ids_matching(clause: ColumnElement[bool], user_ids: Iterable[int]) -> Set[int]:
    """Those of `user_ids` whose `User` matches `clause`, in one query."""
    return {user_id for (user_id,) in db.session.query(User.id).filter(User.id.in_(list(user_ids)), clause)}


def refuse_former_staff(user: User) -> None:
    """Refuse (409 `STAFF_FORMER`) a write that would half bring a former staff member back."""
    if is_former_staff(user.id):
        name = user.person_label
        raise ConflictError(
            f"{name} is former staff. Use Return to staff",
            error_code="STAFF_FORMER",
            details={"user_id": user.id, "name": name},
        )


def refuse_role_change(user: User, new_role: str) -> None:
    """Refuse (409) giving `users.role` the value `new_role` by hand, from the Users page's bulk action or the command
    line: to former staff any role (`STAFF_FORMER`), to current staff the customer role (`STAFF_ROLE_NEEDS_REMOVAL`,
    `details.roles`: every staff role they hold, admin and manager included), which would leave what they hold behind.
    """
    # Imported here: both import this module.
    from business_app.services.staff_departure.service import StaffDepartureService
    from business_app.services.staff_service import StaffService

    refuse_former_staff(user)
    if new_role == UserRole.CUSTOMER.value and StaffService.is_staff(user):
        raise ConflictError(
            f"{user.person_label} is staff. Use Remove from staff",
            error_code="STAFF_ROLE_NEEDS_REMOVAL",
            details={"roles": StaffDepartureService.held_roles(user)},
        )


def return_refused(reason: str, **details: Any) -> Union[ForbiddenError, ConflictError]:
    """The `STAFF_RETURN_REFUSED` to raise when a person may not be given a staff role back; `details.reason` is
    `reason`, next to what else is given. 403 when this actor may not, 409 when nobody may now."""
    refusal = ForbiddenError if reason in _ABOUT_THE_ACTOR else ConflictError
    return refusal(
        "You cannot return this person to staff",
        error_code="STAFF_RETURN_REFUSED",
        details={"reason": reason, **details},
    )
