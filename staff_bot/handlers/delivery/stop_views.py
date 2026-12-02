"""The two screens of one stop: its detail and its Navigate screen.

Each is drawn here once. The driver's tap draws it (`ActiveDeliveryHandler`), and the
"Address changed" alert redraws it in place when the borrowed card shows it
(`address_change.rerender_borrowed_stop`, spec D8b), so the two always draw the same screen.
"""
from typing import Mapping, Optional, Tuple

from telegram import InlineKeyboardMarkup

from staff_bot.handlers.base import BaseHandler
from staff_bot.i18n import i18n
from staff_bot.keyboards.delivery import DeliveryKeyboards
from staff_bot.utils.delivery_snapshot import active_row_id
from staff_bot.utils.formatters import escape_html, format_active_delivery_summary


def stop_detail_view(row: Mapping, language: str, *, joinable: bool = True) -> Tuple[str, InlineKeyboardMarkup]:
    """The stop detail, drawn from the stop's `/delivery/active` row.

    Its status buttons carry the row's address id: a tap answers for the address this
    screen shows (R10), so a redraw after an address change is a fresh screen.

    A row whose `progress_block_code` names a refusal the bot has copy for (the trip guard's
    BOTTLE_SESSION_REQUIRED or BOTTLE_SESSION_CAPACITY_EXCEEDED, the van-stock booking's
    STOCK_NOT_ON_BOARD) reads why under the card, in the words a refused tap would get (with the row's
    `progress_block_details`), and that refusal's own way out replaces the forward step (B-21): ▶️ Open
    trip, with 🤝 Join only when ``joinable`` (the payload's `joinable`, B-18; True when it is missing),
    📊 My trip, or 🚚 Van stock. A stop with no destination coordinates draws no 📍 Navigate (B-22).
    """
    text = format_active_delivery_summary(row, language, include_money=True)
    block_code = row.get('progress_block_code')
    reason = (
        BaseHandler.refusal_copy(language, block_code, row.get("progress_block_details"), html=True)
        if block_code
        else None
    )
    forward_remedy = None
    if reason:
        text += f"\n\n⚠️ {reason}"
        forward_remedy = (
            BaseHandler.remedy_keyboard(language, block_code, {'joinable': joinable}) or InlineKeyboardMarkup([])
        )
    return (
        text,
        DeliveryKeyboards.active_delivery_actions(
            language, active_row_id(row), row.get('status', ''), address_id=row.get('delivery_address_id'),
            forward_remedy=forward_remedy,
            navigable=row.get('destination_latitude') is not None and row.get('destination_longitude') is not None,
        ),
    )


def navigate_view(info: Mapping, language: str) -> Optional[Tuple[str, InlineKeyboardMarkup]]:
    """The Navigate screen, drawn from a `current_delivery` snapshot.

    None when the snapshot has no destination coordinates: there is no route to open.
    """
    destination_lat = info.get('destination_lat')
    destination_lng = info.get('destination_lng')
    if destination_lat is None or destination_lng is None:
        return None
    text = (
        f"📍 {i18n.get('staff.delivery.navigate_text', language)}\n"
        f"{escape_html(info.get('address', ''))}\n"
        f"({destination_lat}, {destination_lng})"
    )
    keyboard = DeliveryKeyboards.navigate_actions(
        language, info.get('delivery_id', 0), destination_lat, destination_lng
    )
    return text, keyboard
