"""Who may change a role, and who may touch an admin's account (owner, 2026-12-16).

Only an admin gives an account a role (`check_may_assign_roles`), and only an admin edits, blocks or re-roles the
account of an admin (`check_may_change_account`). Managers keep every other staff and customer account. Every admin
door that writes an account's role, staff roles, status, email or phone, or hands out a staff-bot invite for it, asks
here before its first write, so a new door needs one call and the doors cannot disagree. Not covered, because they give
nobody access: clearing a sign-in lockout, and the notification and mute switches.

The role is read from the users row (`User.is_admin`), never from the request's role claim. A write with no actor
(a script, a job) is not a manager's and is not refused.
"""

from typing import Optional

from business_app import db
from business_app.models.user import User
from business_app.utils.exceptions import ForbiddenError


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
