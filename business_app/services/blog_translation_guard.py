"""Only an admin writes a blog article's text (owner, 2026-12-16).

The article page prints that text as HTML, so whoever writes it can run a script in the browser of any reader, a
signed-in admin included. The blog's own routes are admin-only; the translations routes, open to managers, write the
same text (`BlogPost.<field>.<id>` rows) and ask here first.
"""

from typing import Optional

from business_app.services.admin_account_guard import is_not_an_admin
from business_app.utils.exceptions import ForbiddenError

BLOG_KEY_PREFIX = "BlogPost."


def check_may_write_translation(key: str, actor_user_id: Optional[int]) -> None:
    """Refuse (403 `BLOG_TRANSLATION_ADMIN_ONLY`) a non-admin creating, changing or deleting a blog article's text.

    Decided by the row's key, which is what the page reads it by; a row's category can be edited."""
    if str(key).startswith(BLOG_KEY_PREFIX) and is_not_an_admin(actor_user_id):
        raise ForbiddenError("Only an admin can change blog texts", error_code="BLOG_TRANSLATION_ADMIN_ONLY")
