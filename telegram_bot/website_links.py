"""Links from the customer bot to the public website.

Which website address may go in a button is decided once, in `shared.website_links` (the backend's notifications
use the same rule), so the loyalty guide link and the "Open on website" sign-in button agree. A `login_url` button
must also be https (Telegram's rule), hence `require_https`.
"""

from typing import Optional

from shared.telegram_login import login_url
from shared.website_links import public_website_base


def open_on_website_url(target: str) -> Optional[str]:
    """The `login_url` of an "Open on website" button that lands on `target`; None unless the site is https and
    public. `target` must be one the website's sign-in accepts (`shared.telegram_login`), else ValueError."""
    base = public_website_base(require_https=True)
    return login_url(base, target) if base else None
