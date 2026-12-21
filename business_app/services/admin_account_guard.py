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

from sqlalchemy import or_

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


def _only_active_one(admins: Iterable[User]) -> Optional[int]:
    active = [admin.id for admin in admins if _is_active_admin(admin)]
    return active[0] if len(active) == 1 else None


def _admin_rows():
    return User.query.filter(User.role == UserRole.ADMIN).order_by(User.id)


def last_active_admin_id() -> Optional[int]:
    """The admin with an active account when exactly one has one, else None. Takes no lock: for a page's answer. A write
    asks `check_leaves_an_active_admin`."""
    return _only_active_one(_admin_rows())


def is_last_active_admin(subject: User) -> bool:
    """True when `subject` is an admin with an active account and no other admin has one (`last_active_admin_id`)."""
    return subject.id == last_active_admin_id()


def lock_account_rows(user_id: int, *, every_admin: bool, nowait: bool = False) -> Optional[User]:
    """THE lock order of an account and the admins' rows: `user_id`'s users row FOR NO KEY UPDATE, read again, with
    every admin's row in the same statement, in id order, when `every_admin`. Returns the fresh account, or None.

    That is the order `check_leaves_an_active_admin` takes them in. A writer that locks an admin's account and may then
    ask that guard takes every admin's row here, with the account's: locked alone first, two admins who switch each
    other off at the same moment would each hold the row the other's guard waits for (E33). `nowait` for a removal,
    which never waits."""
    wanted = [User.id == user_id]
    if every_admin:
        wanted.append(User.role == UserRole.ADMIN)
    rows = (
        User.query.filter(or_(*wanted))
        .order_by(User.id)
        .with_for_update(key_share=True, nowait=nowait)
        .populate_existing()
        .all()
    )
    return next((row for row in rows if row.id == user_id), None)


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
    if _only_active_one(admins) == subject.id:
        raise ConflictError("This is the only active admin", error_code="LAST_ADMIN")
