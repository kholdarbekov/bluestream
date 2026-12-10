"""Public website links that a Telegram message may carry as a button.

One place for both senders: the customer bot (Aqua Club menu) and the backend (notifications sent straight to the
Bot API), so the "How it works" button is the same link and label wherever it appears. Telegram refuses a URL
button (and a `login_url` button) whose host is not public, and one refused button fails the whole message, so each
builder returns None and the caller leaves the button out.
"""

import os
from typing import Dict, Optional
from urllib.parse import urlparse

_NON_PUBLIC_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}

# DB translation key of the loyalty-guide button label ("How it works"); read by the bot's i18n and the backend's
# get_translation alike.
LOYALTY_GUIDE_BUTTON_KEY = "telegram.loyalty.guide_button"


def public_website_base(*, require_https: bool = False) -> Optional[str]:
    """`COMPANY_WEBSITE` without a trailing slash, or None unless Telegram would accept it in a button.

    Accepts an http(s) URL with a public-looking host: not localhost or loopback, and containing a dot (which
    rejects bare hostnames and docker service names such as ``business_app``). `require_https` narrows it to https."""
    base = os.environ.get("COMPANY_WEBSITE", "https://aqua-element.uz").rstrip("/")
    try:
        parsed = urlparse(base)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    schemes = ("https",) if require_https else ("http", "https")
    if parsed.scheme not in schemes or not host or host in _NON_PUBLIC_HOSTS or "." not in host:
        return None
    return base


def loyalty_guide_url(language: Optional[str]) -> Optional[str]:
    """The public AquaCoins handbook (/loyalty-guide) in `language`, or None when the site is not public.

    The site keeps default-language (uz) URLs clean and marks other languages with ?lang=, matching the frontend's
    own URL convention."""
    base = public_website_base()
    if base is None:
        return None
    path = "/loyalty-guide"
    if language and language != "uz":
        path = f"{path}?lang={language}"
    return f"{base}{path}"


def loyalty_guide_button(label: str, language: Optional[str]) -> Optional[Dict[str, str]]:
    """The "📖 How it works" inline button opening the loyalty guide, or None when the site is not public.

    `label` is the caller's translation of LOYALTY_GUIDE_BUTTON_KEY (each sender reads translations its own way)."""
    url = loyalty_guide_url(language)
    if url is None:
        return None
    return {"text": f"📖 {label}", "url": url}
