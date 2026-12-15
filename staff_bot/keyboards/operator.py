"""
Operator-related keyboards for Staff Bot
"""
from datetime import date, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from typing import Dict, List, Optional

from staff_bot.i18n import i18n
from staff_bot.utils.accessories import OUT_OF_STOCK_KEY, accessory_name

# The tap a saved address the delivery zone refuses answers (`CreateOrderHandler.address_outside_zone`): an alert,
# nothing else. It carries no id, so it never matches the picker's `^staff_op_addr_\d+$` (zone-refusal plan
# 2026-12-14 §3).
ADDRESS_OUTSIDE_ZONE_CALLBACK = "staff_op_addr_out"


class OperatorKeyboards:
    """Keyboards for operator flows"""

    @staticmethod
    def user_found(
        language: str, user_id: int, *, with_back: bool = True, can_place_phone_order: bool = True
    ) -> InlineKeyboardMarkup:
        """Actions for a found client user.

        📦 Create order for is drawn only when the backend's `can_place_phone_order` allows it (B-36; the order flow
        still refuses a stale tap). A card in a list of several has no Back (`with_back=False`): the list carries one
        (B-35).
        """
        rows = []
        if can_place_phone_order:
            rows.append([InlineKeyboardButton(
                f"📦 {i18n.get('staff.operator.create_order_for', language)}",
                callback_data=f"staff_op_order_{user_id}"
            )])
        rows.append([InlineKeyboardButton(
            f"📍 {i18n.get('staff.operator.manage_addresses', language)}",
            callback_data=f"staff_op_addresses_{user_id}"
        )])
        if with_back:
            rows.append([InlineKeyboardButton(
                f"⬅️ {i18n.get('staff.back', language)}",
                callback_data="staff_back_to_main"
            )])
        return InlineKeyboardMarkup(rows)

    @staticmethod
    def user_not_found(language: str) -> InlineKeyboardMarkup:
        """Options when user is not found"""
        return InlineKeyboardMarkup([
            [InlineKeyboardButton(
                f"👤 {i18n.get('staff.operator.create_user', language)}",
                callback_data="staff_op_create_user"
            )],
            [InlineKeyboardButton(
                f"🔍 {i18n.get('staff.operator.search_again', language)}",
                callback_data="staff_search_client"
            )],
            [InlineKeyboardButton(
                f"⬅️ {i18n.get('staff.back', language)}",
                callback_data="staff_back_to_main"
            )]
        ])

    @staticmethod
    def product_list(language: str, products: List[Dict], cart: Dict[int, int]) -> InlineKeyboardMarkup:
        """Product selection for order creation.

        `cart` maps product id -> quantity in the basket. A product in it reads "· {n}" (B-38); ✅ Done selecting is
        drawn only once the cart has a line (B-37; a stale Done tap still gets "No items selected yet.").

        An accessory (the row's `is_accessory`) reads with `ACCESSORIES_ICON`; a row the handler stamped
        `OUT_OF_STOCK_KEY` (the price list's published `phone_orderable: false`) reads "❌ Out of stock" in place of
        its price (spec 2026-11-18 §6.20).
        """
        keyboard = []
        for product in products:
            name = accessory_name(
                product.get("name") or i18n.get("staff.common.not_available", language),
                product.get("is_accessory"),
            )
            if product.get(OUT_OF_STOCK_KEY):
                offer = f"❌ {i18n.get('staff.order.out_of_stock', language)}"
            else:
                offer = f"{product.get('price', 0):,.0f} {i18n.get('staff.currency.uzs', language)}"
            in_cart = cart.get(product['id'])
            keyboard.append([InlineKeyboardButton(
                f"{name} - {offer}" + (f" · {in_cart}" if in_cart else ""),
                callback_data=f"staff_op_product_{product['id']}"
            )])

        if cart:
            keyboard.append([InlineKeyboardButton(
                f"✅ {i18n.get('staff.operator.done_selecting', language)}",
                callback_data="staff_op_products_done"
            )])
        keyboard.append([InlineKeyboardButton(
            f"❌ {i18n.get('staff.cancel', language)}",
            callback_data="staff_back_to_main"
        )])

        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def quantity_selection(language: str, product_id: int, *, in_cart: bool = False) -> InlineKeyboardMarkup:
        """The quantity grid: the number tapped becomes the product's line (B-38). A product already in the cart
        also gets 0, which removes its line; ⬅️ Back returns to the product list with the cart unchanged."""
        keyboard = [
            [
                InlineKeyboardButton(str(qty), callback_data=f"staff_op_qty_{product_id}_{qty}")
                for qty in row
            ]
            for row in ([1, 2, 3, 4, 5], [6, 8, 10, 15, 20])
        ]
        if in_cart:
            keyboard.append([InlineKeyboardButton("🗑 0", callback_data=f"staff_op_qty_{product_id}_0")])
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_op_qty_back"
        )])
        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def address_name(addr: Dict, language: str) -> str:
        """A saved address as the operator's address picker and duplicate screen name it: the backend's name for it
        (its title, else its street line), else the word for an address."""
        return addr.get('display_label') or i18n.get('staff.operator.address', language)

    @staticmethod
    def address_button(addr: Dict, language: str, label: str) -> InlineKeyboardButton:
        """One saved address offered to an order, the picker's and the duplicate screen's "Use" alike.

        In the delivery zone (the backend's `in_delivery_zone`, `UserAddress.to_dict()`): `📍 {label}` sending
        `staff_op_addr_<id>`. Refused by it (`in_delivery_zone is False`): `🚫 {name} — {outside delivery area}`
        sending `ADDRESS_OUTSIDE_ZONE_CALLBACK`, whose tap only explains, because the backend refuses an order
        there. The bot reads the field, never the coordinates; a row without it is offered as before.
        """
        if addr.get('in_delivery_zone') is False:
            tag = i18n.get('staff.operator.address_outside_zone_tag', language)
            return InlineKeyboardButton(
                f"🚫 {OperatorKeyboards.address_name(addr, language)} — {tag}",
                callback_data=ADDRESS_OUTSIDE_ZONE_CALLBACK,
            )
        return InlineKeyboardButton(f"📍 {label}", callback_data=f"staff_op_addr_{addr['id']}")

    @staticmethod
    def address_list(language: str, addresses: List[Dict], user_id: int) -> InlineKeyboardMarkup:
        """Address selection for order; each row is `address_button`."""
        keyboard = [
            [OperatorKeyboards.address_button(addr, language, OperatorKeyboards.address_name(addr, language))]
            for addr in addresses
        ]

        keyboard.append([InlineKeyboardButton(
            f"➕ {i18n.get('staff.operator.add_address', language)}",
            callback_data=f"staff_op_add_addr_{user_id}"
        )])
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_back_to_main"
        )])

        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def address_duplicate(language: str, candidates: List[Dict], *, offer_use: bool) -> InlineKeyboardMarkup:
        """The add-address flow's possible-duplicate screen: the saved rows the backend named, then Create anyway
        and Back.

        "Use" sends the order picker's own `staff_op_addr_<id>`, so it is drawn only while the operator is placing
        an order for this customer (`offer_use`): the create-order conversation, parked at its address step, is
        what claims that tap. Outside an order nothing would. Each "Use" is `address_button`, so a saved row the
        delivery zone refuses is the same tagged, refused button as in the picker.
        """
        keyboard = []
        if offer_use:
            use = i18n.get('staff.operator.address_duplicate_use', language)
            for addr in candidates:
                keyboard.append([OperatorKeyboards.address_button(
                    addr, language, f"{use}: {OperatorKeyboards.address_name(addr, language)[:24]}",
                )])

        keyboard.append([InlineKeyboardButton(
            f"➕ {i18n.get('staff.operator.address_duplicate_create_anyway', language)}",
            callback_data="staff_op_dup_create"
        )])
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_op_dup_back"
        )])

        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def payment_methods(language: str, methods: List[Dict]) -> InlineKeyboardMarkup:
        """Payment method selection."""
        emoji_map = {
            'cash': '💵',
            'payme': '💳',
            'click': '💳',
            'business_account': '🏦',
        }
        default_emoji = '💳'
        keyboard = []
        for method in methods:
            method_code = method.get('method')
            if not method_code:
                continue
            label = i18n.get(f'staff.operator.payment_{method_code}', language)
            emoji = emoji_map.get(method_code, default_emoji)
            keyboard.append([
                InlineKeyboardButton(
                    f"{emoji} {label}",
                    callback_data=f"staff_op_pay_{method_code}"
                )
            ])

        keyboard.append([InlineKeyboardButton(
            f"❌ {i18n.get('staff.cancel', language)}",
            callback_data="staff_back_to_main"
        )])
        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def order_confirm(language: str) -> InlineKeyboardMarkup:
        """Order confirmation"""
        return InlineKeyboardMarkup([
            [InlineKeyboardButton(
                f"✅ {i18n.get('staff.operator.confirm_order', language)}",
                callback_data="staff_op_confirm_order"
            )],
            [InlineKeyboardButton(
                f"❌ {i18n.get('staff.cancel', language)}",
                callback_data="staff_back_to_main"
            )]
        ])

    @staticmethod
    def redispatch_card(
        delivery_id: int, origin: int, language: str, *, block_code: Optional[str] = None
    ) -> Optional[InlineKeyboardMarkup]:
        """A failed delivery's card: a list card (`origin=0`) or the failure alert (`origin=1`).

        `origin` rides in every date-step callback, so Back can redraw the card
        a tap came from without asking the backend (F12).

        `block_code` is the row's published `redispatch_block_code` (`StaffService.failed_delivery_card`): when the
        backend would refuse a new date (ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE: the order's address is outside the
        delivery zone), there is no 📅 Pick a new date; the card names the reason instead
        (`redispatch.redispatch_block_line`). A list card left with no button has no keyboard (None).
        """
        rows = []
        if block_code is None:
            rows.append([InlineKeyboardButton(
                f"📅 {i18n.get('staff.redispatch.button', language)}",
                callback_data=f"staff_redispatch_do_{delivery_id}_{origin}"
            )])
        if origin == 1:
            rows.append([InlineKeyboardButton(
                f"📋 {i18n.get('staff.redispatch.all_failed', language)}",
                callback_data="staff_redispatch_failed_new"
            )])
        return InlineKeyboardMarkup(rows) if rows else None

    @staticmethod
    def redispatch_date_step(
        delivery_id: int, origin: int, min_date: date, max_date: date, language: str
    ) -> InlineKeyboardMarkup:
        """[Today] [Tomorrow] / [Pick a day] / [Back], from the bounds the backend
        published for this delivery, never from the bot's clock (F12). Tomorrow
        is left out when the backend allows only one day, Pick a day when it
        allows no more than two."""
        first_row = [InlineKeyboardButton(
            f"{i18n.get('staff.redispatch.today', language)} · {min_date:%d.%m}",
            callback_data=f"staff_redispatch_on_{delivery_id}_{min_date:%Y%m%d}"
        )]
        tomorrow = min_date + timedelta(days=1)
        if tomorrow <= max_date:
            first_row.append(InlineKeyboardButton(
                f"{i18n.get('staff.redispatch.tomorrow', language)} · {tomorrow:%d.%m}",
                callback_data=f"staff_redispatch_on_{delivery_id}_{tomorrow:%Y%m%d}"
            ))
        rows = [first_row]
        # 🗓 Pick a day only when its grid adds a day the first row lacks (B-39). The bounds are the backend's
        # Tashkent-local days, so their difference is in local days; the stale tap still draws the grid.
        if (max_date - min_date).days >= 2:
            rows.append([InlineKeyboardButton(
                f"🗓 {i18n.get('staff.redispatch.pick_day', language)}",
                callback_data=f"staff_redispatch_pick_{delivery_id}_{origin}"
            )])
        rows.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.redispatch.back', language)}",
            callback_data=f"staff_redispatch_back_{delivery_id}_{origin}"
        )])
        return InlineKeyboardMarkup(rows)

    @staticmethod
    def redispatch_day_grid(
        delivery_id: int, origin: int, min_date: date, max_date: date, language: str
    ) -> InlineKeyboardMarkup:
        """Every day the backend allows, first to last, three to a row as `dd.mm`.

        Back returns to the date step, which reads the bounds again.
        """
        days = [min_date + timedelta(days=offset) for offset in range((max_date - min_date).days + 1)]
        rows = [
            [
                InlineKeyboardButton(
                    f"{day:%d.%m}",
                    callback_data=f"staff_redispatch_on_{delivery_id}_{day:%Y%m%d}"
                )
                for day in days[start:start + 3]
            ]
            for start in range(0, len(days), 3)
        ]
        rows.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.redispatch.back', language)}",
            callback_data=f"staff_redispatch_do_{delivery_id}_{origin}"
        )])
        return InlineKeyboardMarkup(rows)
