"""Who may change a role, and who may touch an admin's account (owner, 2026-12-16).

Only an admin gives an account a role (`check_may_assign_roles`), and only an admin edits, blocks or re-roles the
account of an admin (`check_may_change_account`). Managers keep every other staff and customer account. Every admin
door that writes an account's role, staff roles, status, email or phone, or hands out a staff-bot invite for it, asks
here before its first write, so a new door needs one call and the doors cannot disagree. Not covered, because they give
nobody access: clearing a sign-in lockout, and the notification and mute switches.

One active admin always stays (spec 2026-12-16 remove-from-staff §5.1): a write that takes an admin out, to another role
or to a status other than active, asks `check_leaves_an_active_admin` first, whoever makes it, a script included.

The role is read from the users row (`User.is_admin`), never from the request's role claim. A write with no actor
(a script, a job) is not a manager's and is not refused by the two actor checks.
"""

from typing import Iterable, Optional

from business_app import db
from business_app.models.user import User
from business_app.utils.exceptions import ConflictError, ForbiddenError
from shared.enums import UserRole, UserStatus


def is_not_an_admin(actor_user_id: Optional[int]) -> bool:
    """True for a named actor who is not an admin. The id may be the JWT's string identity."""
    if actor_user_id is None:
        return False
    actor = db.session.get(User, int(actor_user_id))
    return actor is None or not actor.is_admin


def check_may_change_account(subject: User, actor_user_id: Optional[int]) -> None:
    """Refuse (403 `ADMIN_ACCOUNT_PROTECTED`) a non-admin writing to an admin's account."""
    if subject.is_admin and is_not_an_admin(actor_user_id):
        raise ForbiddenError("Only an admin can change an admin's account", error_code="ADMIN_ACCOUNT_PROTECTED")


def check_may_assign_roles(actor_user_id: Optional[int]) -> None:
    """Refuse (403 `ROLE_CHANGE_ADMIN_ONLY`) a non-admin giving any account a role, their own included."""
    if is_not_an_admin(actor_user_id):
        raise ForbiddenError("Only an admin can change an account's role", error_code="ROLE_CHANGE_ADMIN_ONLY")


def _is_active_admin(user: User) -> bool:
    return user.is_admin and user.status in (UserStatus.ACTIVE, UserStatus.ACTIVE.value)


def _is_the_only_active_one(subject: User, admins: Iterable[User]) -> bool:
    return [admin.id for admin in admins if _is_active_admin(admin)] == [subject.id]


def _admin_rows():
    return User.query.filter(User.role == UserRole.ADMIN).order_by(User.id)


def is_last_active_admin(subject: User) -> bool:
    """True when `subject` is an admin with an active account and no other admin has one. Takes no lock: for a page's
    answer. A write asks `check_leaves_an_active_admin`."""
    return _is_active_admin(subject) and _is_the_only_active_one(subject, _admin_rows())


def check_leaves_an_active_admin(subject: User) -> None:
    """Refuse (409 `LAST_ADMIN`) a write that takes the only active admin out. Call it only for such a write (a role
    other than admin, or a status other than active) and BEFORE the first write to `subject`: the fresh read discards
    pending edits. It asks nothing of the database unless `subject` is an active admin. Does not commit.

    Every admin row is locked in one statement, in id order, and read again under the locks, so of two admins who take
    each other out at the same moment the second waits, sees the first one's write and is refused.

    Known and accepted: "is he an active admin" is read from `subject` as the caller loaded it, before any lock, so a
    write that loaded him just before someone else made him an admin, while the only other admin is being taken out,
    can still leave none.
    """
    if not _is_active_admin(subject):
        return
    admins = _admin_rows().populate_existing().with_for_update(key_share=True).all()
    if _is_the_only_active_one(subject, admins):
        raise ConflictError("This is the only active admin", error_code="LAST_ADMIN")
