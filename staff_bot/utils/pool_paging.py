"""The page a pool screen shows, for both pools (the driver's 📦 New orders and the operator's read-only pool).

The page lives in `user_data` under the pool's own key. A fresh menu entry starts at page 1, a page tap keeps the page
it chose, and a page past the end (the pool shrank since the button was drawn) is clamped back into range and fetched
again, so nobody lands on an empty page while page 1 has orders (button audit B-34).
"""
from typing import Awaitable, Callable, Optional, Tuple

from telegram import InlineKeyboardMarkup

from staff_bot.keyboards.common import CommonKeyboards


def effective_page(user_data: dict, key: str, *, reset: bool) -> int:
    """The page to fetch: 1 on a fresh entry (`reset`), else the stored page (1 when missing or not a page)."""
    if reset:
        user_data[key] = 1
    page = user_data.get(key, 1)
    if not isinstance(page, int) or page < 1:
        page = 1
        user_data[key] = 1
    return page


def clamp_page(user_data: dict, key: str, total_pages) -> int:
    """The stored page clamped into `[1, total_pages]` (at least 1), stored back."""
    pages = total_pages if isinstance(total_pages, int) and total_pages >= 1 else 1
    page = user_data.get(key, 1)
    if not isinstance(page, int) or page < 1:
        page = 1
    clamped = min(page, pages)
    user_data[key] = clamped
    return clamped


async def fetch_page(user_data: dict, key: str, fetch: Callable[[int], Awaitable], *, reset: bool) -> Tuple[int, object]:
    """Fetch the effective page; when the answer says it is past the last page, fetch the clamped page instead.

    Returns `(page, response)`; a failed response is returned as it came, for the caller to explain.
    """
    page = effective_page(user_data, key, reset=reset)
    response = await fetch(page)
    if not response.success:
        return page, response
    pages = ((response.data or {}).get('pagination') or {}).get('pages', 1) or 1
    clamped = clamp_page(user_data, key, pages)
    if clamped == page:
        return page, response
    return clamped, await fetch(clamped)


def with_page_row(keyboard: Optional[InlineKeyboardMarkup], language: str, page: int, total_pages, prefix: str):
    """The last card's keyboard with the page row under it (◀️ · page/pages · ▶️) when there is more than one page.

    The row rides on the last card, so no separate "Page x/y" message repeats what its middle button says.
    """
    if not isinstance(total_pages, int) or total_pages <= 1:
        return keyboard
    rows = list(keyboard.inline_keyboard) if keyboard is not None else []
    return InlineKeyboardMarkup(rows + [CommonKeyboards.pagination(language, page, total_pages, prefix)])
