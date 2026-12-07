"""Route card for the staff bot (route-UX plan 2026-08-11, Phase 3).

ONE long-lived message per driver per shift, edited in place. This module
holds the pure view builders (this task) and the render/update mechanics
(Task 5). It reads ONLY backend-published fields — `route_summary`,
`is_next`, `route_position`, the webhook's materiality booleans — and never
re-derives a routing decision (CLAUDE.md SSOT).
"""
import logging
import os
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError, TimedOut

from shared.constants import DISPLAY_TIMEZONE
from staff_bot.api_client import api_client
from staff_bot.i18n import i18n
from staff_bot.utils import route_card_state
from staff_bot.utils.delivery_snapshot import active_row_id
from staff_bot.utils.formatters import (
    escape_html,
    format_active_delivery_summary,
    format_delivery_item_labels,
    format_local_time,
    telegram_length,
)
from staff_bot.utils.render_signature import compute_render_signature

logger = logging.getLogger(__name__)


class RenderOutcome(str, Enum):
    """What actually happened to the card on this render.

    Replaces a bare bool that collapsed nine distinct outcomes into one
    indistinguishable silence (tap-feedback spec §4.4). `str` mixin so
    existing log lines and any JSON serialization keep working.
    """

    RENDERED = "rendered"   # edited, created or reposted
    NOOP = "noop"           # already showing exactly this
    BLOCKED = "blocked"     # borrowed by a detail view -- intentional, not a failure
    FAILED = "failed"       # a Telegram-side failure this function swallowed
    # The card took back a borrowed screen of the stop an order cancel just took
    # off the list (`dropped_delivery_id`), and now shows this render.
    GAVE_WAY = "gave_way"


def card_is_current(outcome: Optional[RenderOutcome]) -> bool:
    """Does the card now show this render: drawn, already showing it, or drawn over a screen
    that gave way? The one narrowing of a `RenderOutcome` to the webhook's bool."""
    return outcome in (RenderOutcome.RENDERED, RenderOutcome.NOOP, RenderOutcome.GAVE_WAY)


def open_route_card_keyboard(language: str) -> InlineKeyboardMarkup:
    """The one "Open route card" button: the head-change alert's, and what a cancelled stop's
    screen on another message is left with."""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            f"🚚 {i18n.get('staff.route.open_route_card', language)}",
            callback_data="staff_route_view_next",
        )
    ]])


_KEYCAPS = {1: "1️⃣", 2: "2️⃣", 3: "3️⃣", 4: "4️⃣", 5: "5️⃣",
            6: "6️⃣", 7: "7️⃣", 8: "8️⃣", 9: "9️⃣", 10: "🔟"}
NAV_URL_MAX_STOPS = 5
# Telegram rejects a message body over 4096 UTF-16 units outright, so the
# all-stops view budgets itself below that and drops per-stop detail rather
# than let a long route fail to render at all. The margin absorbs the header's
# HTML tags, which count toward the limit as sent.
ALL_VIEW_MAX_CHARS = 3900
_STOP_DETAIL_INDENT = "      "


def _stop_number_label(n: int) -> str:
    return _KEYCAPS.get(n, str(n))


def _header_line(payload: Dict[str, Any], language: str, with_seconds: bool = False) -> str:
    """`🚚 Stop N of M · finish ~HH:MM · updated HH:MM` — every number comes
    from the backend's route_summary; a missing summary (older backend)
    degrades to the plain active-count line instead of crashing."""
    summary = payload.get("route_summary") or {}
    items = payload.get("items") or []
    parts = []
    total = summary.get("stops_total_today")
    done = summary.get("stops_completed_today")
    if total and done is not None:
        parts.append(
            f"<b>{i18n.get('staff.route.card_header', language, current=int(done) + 1, total=int(total))}</b>"
        )
    else:
        parts.append(
            f"<b>{i18n.get('staff.delivery.active_count', language, count=len(items))}</b>"
        )
    finish_eta = summary.get("finish_eta")
    if finish_eta:
        try:
            finish_local = format_local_time(datetime.fromisoformat(finish_eta))
            parts.append(i18n.get('staff.route.finish_by', language, time=finish_local))
        except (TypeError, ValueError):
            pass
    parts.append(i18n.get('staff.route.updated_at', language,
                          time=format_local_time(with_seconds=with_seconds)))
    return "🚚 " + " · ".join(parts)


def build_multi_stop_nav_url(items: List[Dict[str, Any]], limit: int = NAV_URL_MAX_STOPS) -> Optional[str]:
    """Multi-stop Yandex Maps route from the driver's current position.

    Leading `~` = "from my location". Inline buttons accept only
    http/https/tg:// — a yandexnavi:// deep link is NOT allowed here."""
    coords = []
    for item in items:
        lat = item.get("destination_latitude")
        lng = item.get("destination_longitude")
        if lat is None or lng is None:
            continue
        coords.append(f"{lat},{lng}")
        if len(coords) >= limit:
            break
    if not coords:
        return None
    return "https://yandex.ru/maps/?rtext=~" + "~".join(coords) + "&rtt=auto"


def build_next_view(payload: Dict[str, Any], language: str, with_seconds: bool = False) -> Tuple[str, InlineKeyboardMarkup]:
    items = payload.get("items") or []
    summary = payload.get("route_summary") or {}
    head = items[0]
    head_id = active_row_id(head)
    is_committed = (
        summary.get("committed_delivery_id") is not None
        and summary.get("committed_delivery_id") == head_id
    )

    lines = [_header_line(payload, language, with_seconds), ""]
    if is_committed:
        lines.append(f"▶️ <b>{i18n.get('staff.route.current_stop', language)}</b>")
    else:
        lines.append(f"📍 <b>{i18n.get('staff.route.suggested_next', language)}</b>")

    # ETA line gated purely on the backend's own `eta_suppressed` flag
    # (Plan 2 SSOT) — never on `location_status`. The backend already knows
    # whether the driver's position was fresh enough to trust when it
    # computed (or withheld) these numbers; re-deriving that here from
    # `location_status` would be a second place deciding the same question,
    # and the two can legitimately disagree (e.g. a still-valid cached ETA
    # from a moment ago vs. a location read that just went stale). Read
    # defensively (`.get`) so an older backend that never publishes
    # `eta_suppressed` degrades to "not suppressed" rather than crashing.
    if not head.get("eta_suppressed"):
        eta = head.get("eta_minutes_from_current_location")
        km = head.get("distance_km_to_next")
        eta_parts = []
        if eta is not None:
            eta_parts.append(f"⏱ {i18n.get('staff.delivery.eta_minutes', language, minutes=int(eta))}")
        if km is not None:
            eta_parts.append(f"📏 {i18n.get('staff.delivery.distance_km', language, km=km)}")
        if eta_parts:
            lines.append(" · ".join(eta_parts))

    lines.append(format_active_delivery_summary(head, language, include_money=True))
    text = "\n".join(lines)

    if is_committed:
        primary = InlineKeyboardButton(
            f"📋 {i18n.get('staff.route.open_stop', language)}",
            callback_data=f"staff_view_active_{head_id}",
        )
    else:
        primary = InlineKeyboardButton(
            f"▶️ {i18n.get('staff.route.start_this_stop', language)}",
            callback_data=f"staff_view_active_{head_id}",
        )
    row1 = [primary]
    nav_url = build_multi_stop_nav_url(items)
    if nav_url:
        row1.append(InlineKeyboardButton(
            f"🗺 {i18n.get('staff.route.navigate_all', language)}", url=nav_url
        ))
    # B-20: read off the backend's `route_summary`. "All stops (1)" lists the one stop already on this card, and 🧭
    # changes nothing on a route dispatch locked (`route_locked`) or with one stop. A summary without `remaining`
    # (an older backend) keeps both; the optimize tap still explains a lock set after this render.
    remaining = summary.get("remaining")
    row2 = []
    if remaining != 1:
        row2.append(InlineKeyboardButton(
            f"📋 {i18n.get('staff.route.all_stops_button', language, count=len(items))}",
            callback_data="staff_route_view_all",
        ))
    if not summary.get("route_locked") and (remaining is None or remaining >= 2):
        # One tap: the backend optimizes from the driver's stored position and
        # only asks for a fresh location when that position is stale or absent.
        # `request_location` cannot live on an inline button, which is why the
        # location step is a fallback rather than this button's job.
        #
        # 🧭, not 🔄: this RE-RUNS the backend route optimizer, a different
        # action from the plain 🔄 Refresh below (which only re-renders). Two
        # distinct actions must not share an icon (task-5 review correction).
        row2.append(InlineKeyboardButton(
            f"🧭 {i18n.get('staff.delivery.optimize_routes_button', language)}",
            callback_data="staff_optimize_routes",
        ))
    row3 = [InlineKeyboardButton(
        f"🔄 {i18n.get('staff.route.refresh', language)}",
        callback_data="staff_route_refresh",
    )]
    return text, InlineKeyboardMarkup([row for row in (row1, row2, row3) if row])


def build_all_view(payload: Dict[str, Any], language: str, with_seconds: bool = False) -> Tuple[str, InlineKeyboardMarkup]:
    items = payload.get("items") or []
    summary = payload.get("route_summary") or {}
    committed_id = summary.get("committed_delivery_id")

    lines = [
        f"🚚 <b>{i18n.get('staff.route.all_stops_header', language, count=len(items))}</b>"
        f" · {i18n.get('staff.route.updated_at', language, time=format_local_time(with_seconds=with_seconds))}",
        "",
    ]
    # Two passes: build every stop's row plus its OPTIONAL detail lines, then
    # spend the remaining character budget on detail from the top down. The
    # rows themselves are never dropped -- a stop missing from the text while
    # its number button still sits on the keyboard is a card that lies.
    rows: List[Tuple[str, List[str]]] = []
    for pos, item in enumerate(items, start=1):
        marker = "▶️ " if active_row_id(item) == committed_id and committed_id is not None else "  "
        number = escape_html(item.get("order_number") or "")
        place = escape_html(item.get("district") or item.get("address") or "")
        detail = []
        customer = escape_html(item.get("customer_name") or "")
        if customer:
            detail.append(f"{_STOP_DETAIL_INDENT}👤 {customer}")
        # Comma-joined onto ONE line: a driver planning a route needs to know
        # this is the three-bottle drop, not to scroll a per-product list.
        # Labels come from the same SSOT the detail card renders.
        item_labels = format_delivery_item_labels(item)
        if item_labels:
            detail.append(f"{_STOP_DETAIL_INDENT}📦 {', '.join(item_labels)}")
        rows.append((f"{marker}{pos}. #{number}  {place}", detail))

    # Telegram hard-rejects a message over 4096 chars, and the failure mode is
    # the WHOLE card going stale, not a truncated one -- so a 40-stop route
    # must degrade rather than overflow. Detail is kept as a contiguous
    # LEADING run (`break`, not `continue`): the stops a driver reads first
    # are the ones worth the budget, and a gappy list where stop 30 has detail
    # because it happened to be shorter than stop 12 reads as a bug.
    #
    # This budgets the DETAIL only; the stop rows themselves are always
    # emitted. A route long enough that the bare rows alone exceed the limit
    # (~90+ stops) would still overflow, exactly as it did before this view
    # carried any detail -- bounding that means dropping stops from a list
    # whose number buttons still promise them, which is a separate call.
    #
    # `chars_used` / `detail_chars`, NOT `used` / `cost`: this counts
    # CHARACTERS, and `cost` is a money word that trips the show-vs-settle
    # scanner (tests/unit/test_show_vs_settle_invariant.py). The fix there is
    # to stop the name claiming to be money, never a LEDGER entry -- that
    # guard's whole value is that it stays sharp for real money arithmetic.
    # Counted as Telegram counts (`telegram_length`: an emoji outside the BMP, 📦, is two units).
    chars_used = sum(telegram_length(line) + 1 for line in lines) + sum(telegram_length(r) + 1 for r, _ in rows)
    detailed_through = 0
    for _stop_row, stop_detail in rows:
        detail_chars = sum(telegram_length(line) + 1 for line in stop_detail)
        if chars_used + detail_chars > ALL_VIEW_MAX_CHARS:
            break
        chars_used += detail_chars
        detailed_through += 1

    for index, (stop_row, stop_detail) in enumerate(rows):
        lines.append(stop_row)
        if index < detailed_through:
            lines.extend(stop_detail)
    text = "\n".join(lines)

    keyboard: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for pos, item in enumerate(items, start=1):
        row.append(InlineKeyboardButton(
            _stop_number_label(pos), callback_data=f"staff_view_active_{active_row_id(item)}"
        ))
        if len(row) == 5:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
    keyboard.append([
        InlineKeyboardButton(
            f"🔄 {i18n.get('staff.route.refresh', language)}",
            callback_data="staff_route_refresh",
        ),
        InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}", callback_data="staff_route_view_next"
        ),
    ])
    return text, InlineKeyboardMarkup(keyboard)


def build_empty_view(payload: Dict[str, Any], language: str, with_seconds: bool = False) -> Tuple[str, InlineKeyboardMarkup]:
    text = (
        f"🚚 {i18n.get('staff.route.all_done', language)}\n"
        f"{i18n.get('staff.route.updated_at', language, time=format_local_time(with_seconds=with_seconds))}"
    )
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"🔄 {i18n.get('staff.route.refresh', language)}",
                callback_data="staff_route_refresh",
            ),
            # The action a driver with no work is actually reaching for.
            # `staff_new_orders_unified` is already registered at
            # bot.py:508 -> StaffBot._route_new_orders, so this needs no
            # new wiring and respects the operator/driver role split.
            InlineKeyboardButton(
                f"📦 {i18n.get('staff.menu.new_orders', language)}",
                callback_data="staff_new_orders_unified",
            ),
        ],
        [InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}", callback_data="staff_back_to_main"
        )],
    ])
    return text, keyboard


# --- card mechanics (Task 5) -------------------------------------------------

# SUPERSEDED (tap-feedback spec §4.2): the repost decision is now
# `gap > state["echoes_deleted"] + 1`, computed in `render_route_card`.
# NOTHING READS THIS CONSTANT ANY MORE. It is kept only because
# ROUTE_CARD_REPOST_GAP_MESSAGES is a live environment variable on the
# production host, and retiring a prod-facing knob belongs in its own
# change. Setting it has no effect; do not reach for it when debugging a
# buried card -- look at `echoes_deleted` in the card state instead.
def _repost_gap_messages() -> int:
    """Parse ROUTE_CARD_REPOST_GAP_MESSAGES defensively -- a malformed env
    value must degrade to the default, not take the whole bot down at
    import time (fix round 1, M5)."""
    raw = os.environ.get("ROUTE_CARD_REPOST_GAP_MESSAGES", "6")
    try:
        return int(raw)
    except (TypeError, ValueError):
        logger.warning("Invalid ROUTE_CARD_REPOST_GAP_MESSAGES=%r; using default 6", raw)
        return 6


ROUTE_CARD_REPOST_GAP_MESSAGES = _repost_gap_messages()


def local_date_str() -> str:
    """Today's date in the display timezone -- the card's SHIFT scope."""
    return datetime.now(ZoneInfo(DISPLAY_TIMEZONE)).strftime("%Y-%m-%d")


def is_current_borrow(state: Optional[dict], today: str) -> bool:
    """Is this card borrowed by a detail view *for the current shift*?

    SSOT for a predicate two paths need: `refresh_card_from_webhook`'s cheap
    pre-check (which skips a token fetch and an HTTP round trip on the
    common path) and `render_route_card`'s authoritative in-lock recheck,
    both through `borrow_blocks_push`.
    Written out twice it drifted silently -- each site had a test, neither
    asserted the two agreed, so an edit to one left the suite green.

    The `card_date` half is not decoration: without it a borrow that
    survives midnight blocks the shift rollover and the driver keeps
    yesterday's card all day (final-review I3). A borrow only wins while
    it belongs to today.
    """
    return bool(
        state
        and state.get("view") == route_card_state.VIEW_BORROWED
        and state.get("card_date") == today
    )


def borrow_shows_stop(state: Optional[dict], delivery_id: Optional[int]) -> bool:
    """Does the borrowed card show one of this stop's screens: its detail, Navigate, or a status
    confirm / at-door prompt?

    Read from the screen `route_card_state.note_borrowed_screen` recorded. A borrow that noted
    no screen (left by a bot from before status screens were noted) never matches.
    """
    screen = (state or {}).get("borrowed_screen") or {}
    return delivery_id is not None and screen.get("delivery_id") == delivery_id


def borrow_blocks_push(state: Optional[dict], today: str, dropped_delivery_id: Optional[int]) -> bool:
    """A borrow of the current shift that does not show the dropped stop: a webhook push leaves
    the card alone (BLOCKED). With no dropped stop (every push but an order cancel's), any
    current borrow blocks. SSOT for the pre-check in `refresh_card_from_webhook` and the
    in-lock check in `render_route_card`."""
    return is_current_borrow(state, today) and not borrow_shows_stop(state, dropped_delivery_id)


async def _get_user_language(telegram_id: int) -> str:
    """Seam for tests; the webhook path has no context.user_data."""
    return await i18n.get_user_language(int(telegram_id))


def build_view(payload: Dict[str, Any], language: str, view: str,
               with_seconds: bool = False) -> Tuple[str, InlineKeyboardMarkup]:
    """Public because the tap path's failure fallback (spec §4.4) needs the
    same text without going through the card's state machine."""
    if not (payload.get("items") or []):
        return build_empty_view(payload, language, with_seconds)
    if view == route_card_state.VIEW_ALL:
        return build_all_view(payload, language, with_seconds)
    return build_next_view(payload, language, with_seconds)


_build = build_view


async def _create_card(bot, chat_id, text, keyboard, old_state, pin=True):
    """Send a fresh card (silent), pin it (silent), delete the old one.

    Delete-then-send-then-pin is 1 send + 1 best-effort pin, matching the
    ~1 msg/sec per-chat budget; the delete is fire-and-forget cleanup of a
    message Telegram no longer needs to know about, not a rate-limited op
    in the same sense.

    `bot.send_message` is deliberately NOT wrapped here -- the caller
    (`render_route_card`) wraps the whole call so a send failure (e.g. the
    driver blocked the bot) is handled in exactly one place rather than
    swallowed at two layers (fix round 1, I4).

    `pin=False` (review round 1, I2): when `route_card_state` has no Redis
    to persist to, we cannot durably remember "this driver already has a
    pinned card" across a bot restart -- a restart mid-outage would pin yet
    another one, on top of whichever earlier ones were never unpinned. A
    driver's chat accumulating stray pins is worse than one unpinned
    message sitting in history, so the caller skips pinning entirely for as
    long as `route_card_state.is_enabled()` is False.
    """
    if old_state and old_state.get("message_id"):
        try:
            await bot.delete_message(
                chat_id=old_state.get("chat_id", chat_id),
                message_id=old_state["message_id"],
            )
        except Exception as exc:  # noqa: BLE001 -- deleted/too old is expected
            logger.debug("route card old-message delete skipped: %s", exc)
    sent = await bot.send_message(
        chat_id=chat_id, text=text, reply_markup=keyboard,
        parse_mode="HTML", disable_notification=True,
    )
    if pin:
        try:
            await bot.pin_chat_message(
                chat_id=chat_id, message_id=sent.message_id, disable_notification=True
            )
        except Exception as exc:  # noqa: BLE001 -- pinning is best-effort; a
            # failed pin (missing admin rights) must never abort card creation.
            logger.debug("route card pin skipped: %s", exc)
    return sent


async def render_route_card(
    bot,
    *,
    telegram_id: int,
    chat_id: int,
    language: str,
    payload: Dict[str, Any],
    view: Optional[str] = None,
    reference_message_id: Optional[int] = None,
    respect_borrowed: bool = False,
    session_hint: Optional[Dict[str, Any]] = None,
    force: bool = False,
    dropped_delivery_id: Optional[int] = None,
) -> "RenderOutcome":
    """THE single read-modify-write path for the route card. Both the PTB
    handlers (driver taps a button) and the aiohttp webhook server (backend
    pushes an update) funnel through here in the same process, so the whole
    body is serialized per driver by `route_card_state.get_lock` -- this IS
    the render-lock/concurrency answer, the successor of the old per-user
    `context.user_data` render lock (active_delivery.py:32-39).

    session_hint (review round 1, I2): an OPTIONAL, caller-owned mutable
    dict -- in practice `context.user_data`-scoped, so it lives only as
    long as this bot process does. It is a last-resort stand-in for Redis
    state, consulted ONLY when `route_card_state.load` returns None, and
    kept warm (mutated in place, same shape as real state) on every
    success regardless of whether Redis was actually used this call. Redis
    remains the sole source of truth per Task 3's decision -- this dict is
    never read when real state exists and never itself persisted. Its only
    job is to stop a Redis outage from turning "one card per driver" into
    "one new pinned card per tap": without it, `state` is unconditionally
    None on every call while Redis is down, so every tap would hit the
    create branch. With it, the FIRST call in a fresh process still
    creates (unpinned -- see `_create_card`), but every call after that
    edits the same message in place, same as healthy Redis would. The
    bound this leaves is "one send per bot-process restart during an
    outage", not "one send per tap" -- restarts lose the hint like they
    lose everything else in `user_data`, which is an accepted, documented
    trade-off, not a bug.

    respect_borrowed: when True (the webhook path), a card currently
    BORROWED (showing a stop detail / at-door flow) is left untouched --
    editing it would yank the driver's screen out from under them. This is
    re-tested HERE, on state freshly loaded *inside* the per-driver lock, so
    a driver's tap racing a webhook push always wins the race (fix round 1,
    I1: a borrowed check made before acquiring the lock is a TOCTOU race --
    a caller's own pre-check, if any, is only a best-effort short-circuit,
    never the authority). The driver's own tap always passes
    respect_borrowed=False -- a driver is always allowed to update their
    own screen, and doing so naturally clears any stale borrowed flag
    because this function always writes a real view on success.

    The borrowed short-circuit ONLY holds for the SAME shift the borrow was
    set in (FINAL review, I3): it additionally requires
    `state["card_date"] == today`, so a card borrowed at the end of one
    shift cannot block the rollover-create on a later day -- the rollover
    branch below always wins once the date has moved on. This matters now
    that C1 (this same review) makes `mark_borrowed`'s write actually
    survive a concurrent render instead of being clobbered; without this
    date guard a reliable borrow would strand the card indefinitely instead
    of just racily.

    dropped_delivery_id (owner, 2026-10-22): the stop an order cancel just
    took off the driver's list. A borrow showing one of that stop's screens
    (`borrow_shows_stop`) no longer protects anything, so a webhook render
    takes it back: the card is drawn over it, the borrow is released and its
    note dropped, as a driver's own tap would, and the outcome is GAVE_WAY.
    When that screen sits on another message than the card (a stop opened
    from the "Address changed" alert), that message keeps its text and its
    live buttons give way to the one Open-route-card button, best-effort.
    Decided here, inside the lock, for the same reason as the borrowed check
    itself: a tap onto another screen during the push's fetch forgets the
    noted screen (`mark_borrowed`), and wins.

    force (tap-feedback spec §4.2): this render was asked for by the DRIVER,
    not pushed by the backend. Two effects, both deliberate: the header is
    stamped with seconds so the content genuinely differs from the previous
    render, and the content-signature short-circuit below is skipped
    entirely. Without this a repeat tap inside the same wall-clock minute
    made no Telegram call at all and the bot read as frozen. Webhook pushes
    always pass force=False and keep their idempotence: two identical
    pushes still collapse to one edit.

    Returns a `RenderOutcome`. RENDERED = the card now shows this render.
    NOOP = it already did. Two ways there: the common one is the
    content-signature short-circuit skipping the Telegram call entirely
    (unforced renders only -- force always skips this short-circuit, see
    above); the other is Telegram itself replying "message is not
    modified" to an edit we did attempt (e.g. a stale `content_sig` left
    behind by a state-save race). A NOOP of that second kind on a FORCED
    render is a red flag, not routine: force's whole point is a seconds
    stamp that guarantees the content differs, so Telegram confirming no
    change means something upstream broke -- most likely
    `staff.route.updated_at` losing its `{time}` placeholder, which makes
    str.format silently drop the kwarg and turns every render
    byte-identical. BLOCKED = the card is borrowed by a detail view and was
    deliberately left alone. FAILED = a Telegram-side failure this function
    swallowed rather than raising -- the driver blocked the bot, flood
    control, a transient network error, an unrecognized edit failure. Only
    the caller knows whether a FAILED render is worth telling the driver
    about, which is the whole reason this is no longer a bool. A bug in our
    own code (e.g. a TypeError building the text) still propagates.

    At most ONE send or ONE edit per call, except the one documented
    recovery: an edit that fails because the message is genuinely gone
    falls through to a fresh create (1 edit + 1 send) -- the brief's own
    prescribed recovery. `disable_notification` is always True on every
    send here: creation and repost are the only sends this function issues,
    and neither should ping the driver -- editMessageText (the "otherwise"
    branch) never notifies at all, which is the entire point of a single
    long-lived card.
    """
    async with route_card_state.get_lock(telegram_id):
        state = await route_card_state.load(telegram_id)

        if state is None and session_hint and session_hint.get("message_id"):
            # Redis has nothing for this driver right now -- never
            # configured, still erroring, or genuinely this driver's first
            # render ever. Borrow the caller's session-scoped hint as a
            # stand-in; see the session_hint paragraph above.
            state = dict(session_hint)

        def _keep_hint_warm(s: Dict[str, Any]) -> None:
            if session_hint is not None:
                session_hint.clear()
                session_hint.update(s)

        today = local_date_str()

        # FINAL review, I3: a borrow only blocks a render for the SAME
        # shift it was set in. Computed `today` up front (it used to be
        # computed further down, after this check) so the borrowed
        # short-circuit can also see `card_date`. Without the
        # `card_date == today` guard, a card borrowed at end of shift (any
        # at-door flow the driver walked away from without tapping ⬅️ Back)
        # would short-circuit here forever -- every webhook push the
        # following day returns False right here, before ever reaching the
        # rollover branch below, and the pinned card is stuck showing
        # yesterday's cash prompt until the 48h TTL evicts it. Letting
        # rollover win is correct regardless: a card whose `card_date` is
        # not today is by definition not showing anything the driver is
        # CURRENTLY mid-flow in, so there is nothing left to protect.
        # This only bites now that C1 (the same review) makes a borrow
        # actually survive a concurrent render instead of being clobbered
        # -- fixing C1 without this turns the race into a stuck card.
        if respect_borrowed and borrow_blocks_push(state, today, dropped_delivery_id):
            return RenderOutcome.BLOCKED

        # Past the check above, a current borrow is one showing the dropped stop: take it back.
        taken_screen = (
            state.pop("borrowed_screen", None)
            if respect_borrowed and is_current_borrow(state, today)
            else None
        )

        async def _done(outcome: RenderOutcome, *card_message_ids) -> RenderOutcome:
            if taken_screen is None:
                return outcome
            await _strip_taken_screen(bot, taken_screen, card_message_ids, language)
            return RenderOutcome.GAVE_WAY

        if view is None:
            stored = (state or {}).get("view")
            view = stored if stored in (route_card_state.VIEW_NEXT, route_card_state.VIEW_ALL) \
                else route_card_state.VIEW_NEXT

        text, keyboard = build_view(payload, language, view, with_seconds=force)
        sig = compute_render_signature(text, keyboard)

        # 1. No card for today: no state, no message_id, or a stale shift.
        need_create = (
            state is None
            or not state.get("message_id")
            or state.get("card_date") != today
        )
        # 2. Card exists but is buried under other chat traffic. Only a tap
        # carries a reference_message_id -- webhook edits pass None and can
        # never repost (an edit adds no message, so it cannot bury anything,
        # and this keeps the webhook path inside the per-chat send budget).
        #
        # The threshold is `echoes_deleted + 1`, not a fixed constant
        # (tap-feedback spec §4.2). Private-chat message ids are per-chat
        # monotonic and a DELETED message still consumed its id, so a raw
        # gap cannot distinguish "four messages buried the card" from "the
        # driver tapped four times and we deleted all four echoes". The
        # counter is exactly that correction: the card is provably still
        # the last visible message when every id between it and the tap was
        # one we removed ourselves. `+ 1` accounts for the current tap,
        # which is itself about to be deleted.
        echoes_deleted = int((state or {}).get("echoes_deleted") or 0)
        need_repost = (
            not need_create
            and reference_message_id is not None
            and (reference_message_id - int(state["message_id"])) > echoes_deleted + 1
        )

        if not need_create and not need_repost:
            # 3. Otherwise: edit in place. Skip entirely on a true no-op --
            # Telegram rejects an identical edit_message_text outright.
            # A forced (driver-tap) render never takes this branch: the
            # driver is owed a visible change, and the seconds stamp above
            # means the edit is never actually identical anyway.
            if not force and state.get("content_sig") == sig and state.get("view") == view:
                _keep_hint_warm(state)
                return await _done(RenderOutcome.NOOP, state["message_id"])
            try:
                await bot.edit_message_text(
                    chat_id=state.get("chat_id", chat_id),
                    message_id=state["message_id"],
                    text=text, reply_markup=keyboard, parse_mode="HTML",
                )
                state.update({"view": view, "content_sig": sig})
                await route_card_state.save(telegram_id, state)
                _keep_hint_warm(state)
                return await _done(RenderOutcome.RENDERED, state["message_id"])
            except BadRequest as exc:
                reason = str(exc).lower()
                if "not modified" in reason:
                    # Telegram already shows this exact content -- not a
                    # failure (e.g. a prior `save` failed and left a stale
                    # content_sig, so this edit was a genuine no-op).
                    # Persist the signature so we stop retrying and return.
                    #
                    # NOOP, not RENDERED: nothing on the driver's screen
                    # changed. A *forced* render reaching here is a red flag
                    # -- the seconds stamp is supposed to make every driver
                    # tap genuinely different content, so "not modified"
                    # means something upstream broke (most likely
                    # `staff.route.updated_at` losing its `{time}`
                    # placeholder, which makes str.format drop the kwarg and
                    # every render byte-identical). Reporting RENDERED here
                    # would hide precisely the regression this plan exists
                    # to prevent.
                    if force:
                        logger.warning(
                            "route card: forced render for %s drew 'not modified' -- "
                            "the seconds stamp should make every driver tap differ. "
                            "Check that the `staff.route.updated_at` translation still "
                            "contains its {time} placeholder; without it str.format "
                            "drops the kwarg and every render is byte-identical.",
                            telegram_id,
                        )
                    state.update({"view": view, "content_sig": sig})
                    await route_card_state.save(telegram_id, state)
                    _keep_hint_warm(state)
                    return await _done(RenderOutcome.NOOP, state["message_id"])
                message_gone = (
                    "message to edit not found" in reason
                    or "message can't be edited" in reason
                    or "message_id_invalid" in reason
                    or "message identifier is not specified" in reason
                )
                if not message_gone:
                    # Unrecognized BadRequest -- do NOT delete a working
                    # pinned card over an error we don't understand. Leave
                    # it alone this round; the next render tries again.
                    logger.warning(
                        "route card edit failed with unrecognized BadRequest for %s: %s",
                        telegram_id, exc,
                    )
                    return RenderOutcome.FAILED
                logger.debug("route card message gone (%s); sending fresh", exc)
                # fall through to _create_card below -- this IS the case
                # the delete+resend fallback exists for.
            except RetryAfter as exc:
                # Flood control -- reposting now would make it worse.
                logger.debug("route card edit rate-limited for %s: %s", telegram_id, exc)
                return RenderOutcome.FAILED
            except (NetworkError, TimedOut) as exc:
                # Transient -- leave the card alone this round rather than
                # deleting a perfectly good pinned message over a blip.
                logger.debug("route card edit hit a transient error for %s: %s", telegram_id, exc)
                return RenderOutcome.FAILED
            except Forbidden as exc:
                # Driver blocked the bot / kicked it -- a repost can't
                # succeed either. Nothing to do but wait for them to come
                # back; the next render attempt will hit the same wall.
                logger.info("route card edit forbidden for %s (blocked?): %s", telegram_id, exc)
                return RenderOutcome.FAILED
            except TelegramError as exc:  # noqa: BLE001 -- catch-all for any
                # other Telegram-side failure not enumerated above; never
                # let it turn into a delete+resend storm.
                logger.warning("route card edit failed unexpectedly for %s: %s", telegram_id, exc)
                return RenderOutcome.FAILED

        try:
            sent = await _create_card(
                bot, chat_id, text, keyboard, state,
                pin=route_card_state.is_enabled(),
            )
        except TelegramError as exc:
            # Driver blocked the bot, chat gone, rate-limited, etc. Don't
            # save state -- the next event retries a fresh create instead
            # of editing against a message that was never sent.
            logger.warning("route card create failed for %s: %s", telegram_id, exc)
            return RenderOutcome.FAILED

        new_state = {
            "chat_id": sent.chat_id,
            "message_id": sent.message_id,
            "card_date": today,
            "view": view,
            "content_sig": sig,
            # A fresh card is by definition the last message in the chat,
            # so nothing below it has been deleted yet.
            "echoes_deleted": 0,
            # Alert throttle survives reposts/rollover (Task 9).
            "last_alert_at": (state or {}).get("last_alert_at"),
            "last_alert_message_id": (state or {}).get("last_alert_message_id"),
        }
        await route_card_state.save(telegram_id, new_state)
        _keep_hint_warm(new_state)
        # The old card was deleted by the create, so neither card message is "another" message.
        return await _done(RenderOutcome.RENDERED, (state or {}).get("message_id"), sent.message_id)


async def _strip_taken_screen(bot, screen: Dict[str, Any], card_message_ids, language: str) -> None:
    """A taken-back screen drawn on another message than the card keeps its text, and its live
    buttons give way to the Open-route-card button. Best-effort: an edit never notifies, and a
    refusal (the message is gone, too old, already plain) never fails the card refresh."""
    if screen.get("message_id") in card_message_ids:
        return
    try:
        await bot.edit_message_reply_markup(
            chat_id=screen.get("chat_id"),
            message_id=screen.get("message_id"),
            reply_markup=open_route_card_keyboard(language),
        )
    except TelegramError as exc:  # BadRequest included
        logger.debug("route card: the given-way screen kept its buttons: %s", exc)


async def refresh_card_from_webhook(
    bot_app,
    telegram_id: int,
    *,
    language: Optional[str] = None,
    reference_message_id: Optional[int] = None,
    dropped_delivery_id: Optional[int] = None,
) -> Optional["RenderOutcome"]:
    """Webhook-side silent card refresh. Returns the render's outcome, BLOCKED
    when the cheap pre-check below skipped it, or None when it was skipped
    before any render could be tried (see `render_route_card`'s return
    contract; `update_card_for_driver` narrows this to a bool).

    Skips before any network work when there is no token manager wired up,
    no valid token (logged-out driver), the active-deliveries API call
    fails, or -- as a CHEAP pre-check only -- the card looked borrowed at
    load time. That pre-check is a best-effort short-circuit to avoid a
    wasted backend round-trip for the common case (driver mid-interaction);
    it is NOT the authoritative borrowed check.
    `render_route_card(respect_borrowed=True)` re-tests the flag on state
    loaded inside its own per-driver lock, which is what actually prevents
    a driver's tap from racing this call (fix round 1, I1) -- a tap that
    borrows the card between this pre-check and the lock acquisition still
    wins.

    FINAL review, I3: this pre-check now also requires `card_date == today`
    before treating the card as borrowed, mirroring
    `render_route_card`'s own (now date-aware) guard. Without this, fixing
    ONLY `render_route_card` would have been cosmetic for the real bug: this
    is the ONE function every production webhook push actually calls, and
    it used to return False here -- on `view` alone -- before ever reaching
    `render_route_card`. A card borrowed at the end of one shift would still
    have silently blocked every following day's webhook pushes forever
    (until a driver's own tap, which alone reaches `render_route_card`
    directly with `respect_borrowed=False`), even after the deeper fix.
    Two places were deciding the same "is this borrow still current"
    question with two different answers -- this makes the cheap check a
    true (if approximate) mirror of the authoritative one instead of a
    stricter, silently-conflicting duplicate.

    Reading the token manager off `bot_app.bot_data` (rather than importing
    a global) keeps this callable from both `Application.bot_data` and the
    lightweight test double used here.

    Creates the card on first contact -- that is what makes the card
    'appear immediately with the accepted stops' (spec §9a): accept ->
    optimize(trigger=accept) -> silent webhook -> this function.

    reference_message_id (Task 8 fix round 1, M2): pure passthrough to
    `render_route_card`'s repost-when-buried heuristic. Defaults to None,
    so every existing caller is unaffected -- every webhook caller,
    including Task 9's `send_head_change_alert`, passes None here (Task 9
    fix round 2, item 2: threading the alert's OWN message id through was
    tried and reverted -- Telegram message ids are monotonic, so a freshly
    sent alert always has a higher id than an existing card, which
    re-enabled a repost on every buried card on top of the alert send: 2
    sends + delete + pin per event instead of 1. The alert's own "Open
    route card" button is what handles a buried card on this path, not a
    repost). Kept as a real parameter (not deleted) because the driver-tap
    path (`active_delivery.py`'s `show_active_deliveries` -> `render_route_card`
    directly, not through this function) still has a genuine reference
    message and legitimately uses the repost heuristic.

    dropped_delivery_id (owner, 2026-10-22): the stop an order cancel just
    took off the driver's list, from the push's `delivery_id`. A card
    borrowed by one of that stop's screens is not skipped: the render takes
    the borrow back and answers GAVE_WAY (`render_route_card`, which
    re-decides inside the lock). The pre-check below asks the same
    `borrow_blocks_push` the in-lock check does.
    """
    state = await route_card_state.load(telegram_id)
    if borrow_blocks_push(state, local_date_str(), dropped_delivery_id):
        return RenderOutcome.BLOCKED
    token_manager = (getattr(bot_app, "bot_data", None) or {}).get("token_manager")
    if token_manager is None:
        return None
    token = await token_manager.get_valid_token(int(telegram_id), api_client)
    if not token:
        return None
    async with api_client as client:
        response = await client.get_active_deliveries(token)
    if not getattr(response, "success", False):
        logger.warning("route card webhook refresh: API failed for %s", telegram_id)
        return None
    payload = response.data if isinstance(response.data, dict) else {"items": response.data or []}
    if language is None:
        language = await _get_user_language(telegram_id)
    return await render_route_card(
        bot_app.bot, telegram_id=int(telegram_id), chat_id=int(telegram_id),  # private chat: chat_id == user id
        language=language, payload=payload,
        view=None, reference_message_id=reference_message_id,
        respect_borrowed=True, dropped_delivery_id=dropped_delivery_id,
    )


async def update_card_for_driver(
    bot_app,
    telegram_id: int,
    *,
    language: Optional[str] = None,
    reference_message_id: Optional[int] = None,
) -> bool:
    """`refresh_card_from_webhook`, narrowed to a bool: False when skipped, or
    when the render did not happen.

    Deliberately narrowed: staff_bot/webhook_server.py returns this straight
    out of an HTTP handler, and tests/staff_bot/test_route_updated_sound_gate.py
    asserts on True/False. The enum's extra resolution is only useful to the
    DRIVER-TAP caller, which reaches render_route_card directly, and to an
    order cancel's push, which calls `refresh_card_from_webhook` itself.
    """
    return card_is_current(await refresh_card_from_webhook(
        bot_app, telegram_id, language=language, reference_message_id=reference_message_id,
    ))


# --- head-change alert (Task 9) ----------------------------------------------

def _alert_min_interval_seconds() -> int:
    """Parse ROUTE_ALERT_MIN_INTERVAL_SECONDS defensively -- same posture as
    `_repost_gap_messages`: a malformed env value degrades to the documented
    default instead of taking the whole bot down at import time."""
    raw = os.environ.get("ROUTE_ALERT_MIN_INTERVAL_SECONDS", "300")
    try:
        return int(raw)
    except (TypeError, ValueError):
        logger.warning("Invalid ROUTE_ALERT_MIN_INTERVAL_SECONDS=%r; using default 300", raw)
        return 300


ROUTE_ALERT_MIN_INTERVAL_SECONDS = _alert_min_interval_seconds()


def _alert_is_capped(state: Optional[Dict[str, Any]]) -> bool:
    """True iff the LAST alert is still inside the throttle window, i.e. a
    new alert must be delivered silently and supersede it.

    `age < ROUTE_ALERT_MIN_INTERVAL_SECONDS` (strictly less than) is the
    boundary: an age exactly equal to the interval means the window has
    fully elapsed, so that case pings again, not stays silent. A malformed
    or missing `last_alert_at` (no prior alert, or state predating this
    field) degrades to "not capped" -- silence-by-default would mean a
    genuinely new head-change alert never pings on a driver's very first
    one, which defeats the point of a SOUNDED alert.
    """
    raw = (state or {}).get("last_alert_at")
    if not raw:
        return False
    try:
        last = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - last).total_seconds()
    return age < ROUTE_ALERT_MIN_INTERVAL_SECONDS


async def send_head_change_alert(bot_app, *, telegram_id: int) -> None:
    """The ONLY sounded message this plan sends -- Plan 1's backend gate
    (`sound=True`) has already decided the driver's *next* stop changed
    while they are driving and this is worth interrupting them for. Every
    other update flows through Task 8's silent `update_card_for_driver`
    (editMessageText, no notification, ever).

    Capped by ROUTE_ALERT_MIN_INTERVAL_SECONDS (default 300s, env-overridable):
    outside the window this pings (`disable_notification=False`); inside it,
    a new alert is still sent (so the driver's chat always shows a CURRENT
    pointer to what changed) but silently, and the previous alert message is
    deleted first so the chat never accumulates a stack of superseded
    "next stop changed" notices. The delete is best-effort -- Telegram's
    `deleteMessage` only works within 48h, and a message the driver already
    dismissed is simply gone -- so any failure there is swallowed and must
    never block the new alert from going out.

    The card itself is refreshed on every call via `update_card_for_driver`
    (Task 8) -- never re-implemented here (CLAUDE.md SSOT: one function
    owns "fetch active deliveries, respect borrowed, render"). A borrowed
    card (driver mid-detail-view) is protected by THAT function's own
    guarantee, not by anything here -- this alert is a distinct message, so
    it still fires regardless; only the card *edit* is skipped when
    borrowed. `reference_message_id` is always passed as `None` (fix round
    2, item 2) -- see that fix note below for why.

    `bot_app` (fix round 1, Critical/Important): takes the Application
    wrapper, matching `update_card_for_driver`'s own first parameter, NOT a
    raw Bot. An earlier revision took `bot` and passed it straight through
    to `update_card_for_driver` in the `bot_app` slot -- that function reads
    `bot_app.bot_data` for the token manager and `bot_app.bot` for its own
    Telegram calls, neither of which a raw `telegram.Bot` has, so the
    card-refresh half of this function would have silently never worked in
    production (masked in tests that mock the delegate entirely, or that
    happen to hit a short-circuit -- like a borrowed card -- before
    `bot_data` is ever touched). `bot = bot_app.bot` below recovers the raw
    Bot this function's own Telegram calls need.

    Fix round 2, item 1 (CRITICAL): the state save below used to write back
    the WHOLE blob this function read at the top, across three awaits
    (language lookup, an optional delete, the send) with no lock. A driver's
    tap landing in that window (`route_card_state.mark_borrowed`) got
    silently overwritten by that stale blob the instant this function saved
    -- reviewer-probed: `final stored view: next` after a borrow, card edited
    despite it. Fixed by taking `route_card_state.get_lock(telegram_id)` --
    the SAME per-driver lock `render_route_card` holds for its own
    read-modify-write -- and reloading fresh state *inside* the lock,
    immediately before saving, merging in only this function's own two
    fields (`last_alert_at`, `last_alert_message_id`) instead of the whole
    object. The lock is released (the `async with` block ends) before
    `update_card_for_driver` is called -- `asyncio.Lock` is NOT reentrant
    and that delegate acquires this same lock internally via
    `render_route_card`; holding it across that call would deadlock.

    Fix round 2, item 2 (Important): `reference_message_id` is always
    `None`. Threading the alert's own message id through used to re-enable
    `render_route_card`'s repost-when-buried heuristic on this path, which
    (Telegram ids being monotonic -- a freshly-sent alert always has a
    HIGHER id than an existing card) meant a buried card would get a full
    repost (send + pin) on top of the alert send: 2 sends + delete + pin per
    event. The alert already carries an "Open route card" button, so a
    buried card is handled by that pointer, not by a repost -- restores the
    single-send-per-event invariant `render_route_card`'s own "webhook edits
    pass None and can never repost" comment documents.

    Fix round 2, item 4 (Important): the language lookup is now guarded. An
    unguarded `_get_user_language` failure (a DB blip) used to raise BEFORE
    any Telegram call, silently dropping the entire sounded event -- no
    alert, no card refresh, contradicting this docstring's old "never
    raises" claim. Falls back to `i18n.fallback_language` (a static config
    value, no DB access) so a DB blip degrades to a language-fallback rather
    than losing the one message class this plan allows to ping. The trailing
    `update_card_for_driver` call keeps ITS OWN existing raise-on-I/O-failure
    contract (token manager / API fetch) -- identical to the silent branch
    elsewhere in this codebase, and already tolerated by the webhook
    handler's outer try/except -- but by the time that call runs, the alert
    itself has already been attempted, so that class of failure never costs
    the sounded message.

    Fix round 3 (FINAL review, I2): the cap decision (`_alert_is_capped`)
    used to be computed from `state` loaded at the very top of this
    function, OUTSIDE any lock, with the lock only wrapping the later
    merge-and-save. Two sounded events handled concurrently for the same
    driver (distinct `event_id`s, so the webhook's dedup at
    `webhook_server.py:297` does not collapse them -- e.g. a dispatcher's
    multi-save, or accept + auto-assign racing) could both read the same
    `last_alert_at`, both compute `capped=False`, and both ping. The
    decision, the supersede-delete, the send, and the save are now ONE
    critical section under `get_lock(telegram_id)`: a second concurrent
    caller blocks until the first has both decided AND recorded its own
    alert, then re-reads state fresh and correctly sees itself as capped.
    This is not a new pattern -- `render_route_card`'s own docstring already
    holds this same per-driver lock across its Telegram edit call ("the
    whole body is serialized per driver... this IS the
    render-lock/concurrency answer"); this fix just applies that same
    posture to the alert's decide-then-send. As before, the lock is
    released before `update_card_for_driver` is called below -- holding it
    across that call would deadlock, since that delegate reacquires this
    same lock internally via `render_route_card`.
    """
    bot = bot_app.bot
    try:
        language = await _get_user_language(telegram_id)
    except Exception as exc:  # noqa: BLE001 -- a DB blip on language lookup
        # must not swallow the one message class this plan allows to ping.
        logger.warning("head-change alert: language lookup failed for %s: %s", telegram_id, exc)
        language = i18n.fallback_language

    keyboard = open_route_card_keyboard(language)

    # Fix round 3, I2: decide + supersede-delete + send + save as ONE
    # critical section -- see the docstring note above. Everything that
    # reads or writes the alert-throttle state now happens inside this
    # single lock acquisition.
    sent = None
    async with route_card_state.get_lock(telegram_id):
        state = await route_card_state.load(telegram_id) or {}
        chat_id = state.get("chat_id") or telegram_id
        capped = _alert_is_capped(state)
        previous_alert_message_id = state.get("last_alert_message_id")
        if capped and previous_alert_message_id:
            try:
                await bot.delete_message(chat_id=chat_id, message_id=previous_alert_message_id)
            except Exception as exc:  # noqa: BLE001 -- already gone / past the 48h
                # window / any other delete failure must never block the new
                # alert below.
                logger.debug("superseded head-change alert delete skipped: %s", exc)

        try:
            sent = await bot.send_message(
                chat_id=chat_id,
                text=f"⚠️ {i18n.get('staff.route.head_changed_alert', language)}",
                reply_markup=keyboard,
                disable_notification=capped,
            )
        except Exception as exc:  # noqa: BLE001 -- a single recipient's send
            # failure (blocked bot, etc.) must not crash the caller.
            logger.warning("head-change alert send failed for %s: %s", telegram_id, exc)

        if sent is not None:
            # Merge-only-our-fields, reloading fresh immediately before
            # saving (fix round 2, item 1) -- still correct and cheap even
            # though nothing can mutate `state` out from under us while we
            # hold this lock; kept for defense in depth against a future
            # writer added inside this same critical section.
            fresh_state = await route_card_state.load(telegram_id) or {}
            fresh_state["last_alert_at"] = datetime.now(timezone.utc).isoformat()
            fresh_state["last_alert_message_id"] = sent.message_id
            await route_card_state.save(telegram_id, fresh_state)

    await update_card_for_driver(
        bot_app, telegram_id,
        language=language,
        reference_message_id=None,  # fix round 2, item 2 -- see docstring
    )
