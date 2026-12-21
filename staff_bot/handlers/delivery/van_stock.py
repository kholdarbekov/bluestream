"""Van stock in the driver's chat (spec 2026-11-18 §6.13-§6.17, §6.24): the pushes and the answers to them.

`render_stock_event` turns one `/internal/stock-event` push (`shared.staff_constants.STOCK_EVENTS`) into the message
and its buttons. Every figure, name and time is a key the backend published (`business_app/services/van_stock/`:
`StockLoads.announce`, `_count_recorded_payload`, `_handover_payloads`, `VanStockService.case_brief`,
`_decided_payload`, `_incoming_row`, `_outcome`, the timeout run's reminder); every backend value that is a word (a
load's kind, a count's kind, a case's kind and decision, a write-off reason, a transfer's status) is shown through a
seeded key family derived from its shared enum, never printed as sent.

The answers (`VanStockHandler`): ✅ / ❌ on a load, return or correction post `POST /staff/stock/loads/<id>/answer`;
✅ / ❌ on an office count or a handover count post `POST /staff/stock/counts/<id>/answer`; ✍️ on a case opens a
one-message conversation that posts `POST /staff/stock/cases/<id>/explanation`. The backend decides whether an
answer still counts: a second one is 409 `STOCK_ANSWER_STALE`, shown as `staff.error.api.stock_answer_stale`.
`start_explanation` is the reusable entry point (the 🚚 screen's ✍️ uses the same callback).

The 🚚 screen (`render_van_stock_screen`, `VanStockHandler.show_screen`): `GET /staff/stock/mine` drawn as it is
published. The van, who answers for it, each accessory's figures, the last count, the cases waiting for the driver's
explanation, and the buttons the payload publishes (🔄 Give on `can_give`, 📥 on `pending_transfers_in`, 📤 on
`pending_transfers_out`); a driver on no van reads his reason. Give opens the bottle hand-over's entry and 📥 / 📤 the
transfers inbox, so no button is dead.

Transfers between vans (spec 2026-11-18 §6.17, `StockTransferFlow`), drawn on the trip picker
(`BottleCollectionHandler`, which owns the flow and hands it its pickers):
- the Give's van-stock branch: the drivers on another van (`GET /staff/stock/transfers/recipients`, or the join hint
  when there is nobody), then the `stock_send` picker over the van's lines with units free (`GET /staff/stock/mine`,
  each capped at `free`), then Send (`POST /staff/stock/transfers`); the receipt carries the sender's ↩️ Cancel
  (`POST /staff/stock/transfers/<id>/cancel`), as do his reminder and his inbox's 📤 row;
- the receiver's blind count: the `transfer_incoming` push, its reminder and the inbox row carry 🔢 (the `stock_receive`
  picker, one empty box per product the incoming row names, `POST .../answer` `{lines}`) and ❌ Olmadim (asked once,
  then `POST .../answer` `{reject: true}`). Neither the message nor the picker ever shows a number sent.
"""

import logging
import re
from typing import Optional, Tuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

from shared.enums import StockCountKind, StockLoadAnswer, StockWriteOffReason
from shared.staff_constants import (
    RECEIVER_MAY_STILL_REJECT,
    STOCK_CASE_DECISION_KEYS,
    STOCK_CASE_KIND_KEYS,
    STOCK_COPY_FAMILIES,
    STOCK_COUNT_KIND_KEYS,
    STOCK_EVENT_KEYS,
    STOCK_LOAD_KIND_KEYS,
    STOCK_SCREEN_CASE_KEYS,
    STOCK_TRANSFER_CANCELLED_BY_OFFICE_KEY,
    STOCK_TRANSFER_STATUS_KEYS,
    STOCK_WRITE_OFF_REASON_KEYS,
)
from staff_bot.api_client import api_client
from staff_bot.handlers.base import BaseHandler
from staff_bot.i18n import i18n
from staff_bot.keyboards.delivery import DeliveryKeyboards
from staff_bot.keyboards.menu import MenuKeyboards
from staff_bot.permissions import require_auth, require_delivery_driver
from staff_bot.utils import flow_state
from staff_bot.utils.flow_state import (
    STOCK_EXPLANATION_FLOW_KEY,
    STOCK_GIVE_FLOW_KEY,
    STOCK_RECEIVE_PICKER_KEY,
    STOCK_SEND_PICKER_KEY,
)
from staff_bot.utils.formatters import escape_html, format_currency, format_local_date, format_van
from staff_bot.utils.trip_picker import body_lines, count_body, lines_for_stock_count, lines_for_stock_send, new_picker

logger = logging.getLogger(__name__)

# The ✍️ conversation's one state: the next text is the explanation.
STOCK_EXPLANATION_TEXT = 140
# The hand-over conversation's van-stock state: the drivers on another van, one to pick (141 is its water/van-stock
# choice, `bottle_collection.BOTTLE_TRANSFER_KIND_CHOICE`).
STOCK_GIVE_RECEIVER_SELECT = 142

_ANSWER = re.compile(r"^stock_(load|count)_(ok|bad)_(\d+)$")
_EXPLAIN = re.compile(r"^stock_case_explain_(\d+)$")
# The id a van-stock transfer's button carries last: 🔢, ❌ Olmadim and its yes, the sender's ↩️, a recipient's row.
_TRAILING_ID = re.compile(r"_(\d+)$")

# What each tap sends, as the routes read it (`StockLoadAnswerBody`, `StockCountAnswerBody`).
_LOAD_ANSWERS = {"ok": StockLoadAnswer.CORRECT.value, "bad": StockLoadAnswer.NOT_CORRECT.value}
_COUNT_ANSWERS = {"ok": "agree", "bad": "disagree"}

# The reasons a decision's message names: the ones a manager picks for a write-off. "charged" is set only by a
# Charge (spec §6.16), whose decision line and recorded charge already say it.
_WRITE_OFF_REASONS_SHOWN = frozenset(
    member.value for member in StockWriteOffReason if member is not StockWriteOffReason.CHARGED
)

_DAY = "%d.%m"
_DAY_AND_TIME = "%d.%m %H:%M"
_MISSING = "—"


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def _person(name, language: str) -> str:
    return escape_html(name or i18n.get("staff.common.unknown_driver", language))


def _quantity_lines(lines) -> str:
    """A load's lines: `• Qo'l nasosi ×2`."""
    return "\n".join(f"• {escape_html(line.get('product_name'))} ×{line.get('quantity', 0)}" for line in lines or [])


def _count_lines(lines, language: str) -> str:
    """A count's lines: the counted figure, and the record's only where the backend says it differs."""
    rendered = []
    for line in lines or []:
        product = escape_html(line.get("product_name"))
        expected = line.get("expected_if_different")
        if expected is None:
            rendered.append(f"• {product}: {line.get('counted', 0)}")
        else:
            rendered.append(
                i18n.get(
                    "staff.stock.line.counted_expected",
                    language,
                    product=product,
                    counted=line.get("counted", 0),
                    expected=expected,
                )
            )
    return "\n".join(rendered)


def _transfer_lines(lines, language: str) -> str:
    """A transfer's lines: what was sent, and what the receiver counted once he did."""
    rendered = []
    for line in lines or []:
        product = escape_html(line.get("name"))
        if line.get("counted") is None:
            rendered.append(i18n.get("staff.stock.line.sent", language, product=product, sent=line.get("sent", 0)))
        else:
            rendered.append(
                i18n.get(
                    "staff.stock.line.sent_counted",
                    language,
                    product=product,
                    sent=line.get("sent", 0),
                    counted=line["counted"],
                )
            )
    return "\n".join(rendered)


def _product_names(products) -> str:
    return ", ".join(escape_html(product.get("name")) for product in products or [])


def _place(vehicle_names, language: str) -> str:
    """The van a case concerns, a transfer case's two (`from → to`), or the warehouse."""
    names = [escape_html(name) for name in vehicle_names or [] if name]
    return " → ".join(names) if names else i18n.get("staff.stock.warehouse", language)


def _family(prefix: str, value, *, or_unknown: bool = False) -> Optional[str]:
    """`prefix.value` when the backend sent a member of the family's enum (`STOCK_COPY_FAMILIES`, the one mapping the
    keys are seeded from). Otherwise None, or with `or_unknown` the family's neutral `prefix.unknown` line (one of
    `STOCK_UNKNOWN_LINE_FAMILIES`), filled with the same placeholders, so an unknown value still reads as a sentence."""
    if value in {member.value for member in STOCK_COPY_FAMILIES[prefix]}:
        return f"{prefix}.{value}"
    return f"{prefix}.unknown" if or_unknown else None


def _answer_buttons(language: str, kind: str, entity_id) -> InlineKeyboardMarkup:
    """✅ / ❌ under a load (`load`) or a count (`count`)."""
    if kind == "load":
        yes = i18n.get("staff.stock.answer.correct", language)
        no = i18n.get("staff.stock.answer.not_correct", language)
    else:
        yes = i18n.get("staff.stock.answer.agree", language)
        no = i18n.get("staff.stock.answer.disagree", language)
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(yes, callback_data=f"stock_{kind}_ok_{entity_id}"),
                InlineKeyboardButton(no, callback_data=f"stock_{kind}_bad_{entity_id}"),
            ]
        ]
    )


def explain_button(language: str, case_id, suffix: Optional[str] = None) -> InlineKeyboardButton:
    """[ ✍️ Izoh yozish ] for one case: the push's button, and the 🚚 screen's. `suffix` names the case where the
    screen lists more than one, so two buttons never read the same."""
    label = i18n.get("staff.stock.case.explain_button", language)
    return InlineKeyboardButton(
        f"{label} · {suffix}" if suffix else label,
        callback_data=f"stock_case_explain_{case_id}",
    )


def _render_load(payload: dict, language: str):
    kind_key = _family(STOCK_LOAD_KIND_KEYS, payload.get("kind"), or_unknown=True)
    title = i18n.get(
        kind_key,
        language,
        actor=escape_html(payload.get("actor_name") or _MISSING),
        vehicle=format_van(payload.get("vehicle_name"), payload.get("plate_number")),
    )
    text = i18n.get(
        "staff.stock.notify.load_recorded",
        language,
        title=title,
        lines=_quantity_lines(payload.get("lines")),
    )
    return text, _answer_buttons(language, "load", payload.get("load_id"))


def _render_count(payload: dict, language: str):
    kind_key = _family(STOCK_COUNT_KIND_KEYS, payload.get("kind"), or_unknown=True)
    title = i18n.get(
        kind_key,
        language,
        counter=escape_html(payload.get("counter_name") or _MISSING),
        time=format_local_date(payload.get("counted_at"), _DAY_AND_TIME),
        vehicle=format_van(payload.get("vehicle_name"), payload.get("plate_number")),
    )
    text = i18n.get(
        "staff.stock.notify.count_recorded",
        language,
        title=title,
        lines=_count_lines(payload.get("lines"), language),
    )
    return text, _answer_buttons(language, "count", payload.get("count_id"))


def _render_handover_count(payload: dict, language: str):
    """To the outgoing driver: the incoming driver's count of the van he answered for, to agree with or not."""
    title = i18n.get(
        _family(STOCK_COUNT_KIND_KEYS, StockCountKind.HANDOVER.value),
        language,
        incoming=_person(payload.get("incoming_driver_name"), language),
        vehicle=format_van(payload.get("vehicle_name")),
    )
    text = i18n.get(
        "staff.stock.notify.handover_count",
        language,
        title=title,
        lines=_count_lines(payload.get("lines"), language),
    )
    return text, _answer_buttons(language, "count", payload.get("count_id"))


def _render_handover_result(payload: dict, language: str):
    """To the incoming driver: what his count found; the outgoing driver answers it."""
    text = i18n.get(
        "staff.stock.notify.handover_result",
        language,
        vehicle=format_van(payload.get("vehicle_name")),
        outgoing=_person(payload.get("outgoing_driver_name"), language),
        lines=_count_lines(payload.get("lines"), language),
    )
    return text, None


def _case_kind(payload: dict, language: str) -> str:
    key = _family(STOCK_CASE_KIND_KEYS, payload.get("kind"))
    return i18n.get(key, language) if key else _MISSING


def _render_case_opened(payload: dict, language: str):
    """The ✍️ request. A disputed load's cases come as one brief with `lines` (one per product): one message, one ✍️
    on the brief's `case_id`, and the backend writes the one explanation onto every case of the load."""
    if payload.get("lines"):
        text = i18n.get(
            "staff.stock.notify.case_opened_load",
            language,
            kind=_case_kind(payload, language),
            place=_place(payload.get("vehicle_names"), language),
            lines=_quantity_lines(payload["lines"]),
            date=format_local_date(payload.get("discovered_at"), _DAY),
        )
        return text, InlineKeyboardMarkup([[explain_button(language, payload.get("case_id"))]])
    text = i18n.get(
        "staff.stock.notify.case_opened",
        language,
        kind=_case_kind(payload, language),
        place=_place(payload.get("vehicle_names"), language),
        product=escape_html(payload.get("product_name")),
        quantity=payload.get("quantity", 0),
        date=format_local_date(payload.get("discovered_at"), _DAY),
    )
    return text, InlineKeyboardMarkup([[explain_button(language, payload.get("case_id"))]])


def _render_case_decided(payload: dict, language: str):
    """The decision, the reason a write-off carries and any recorded charge (a record, never a deduction)."""
    decision_key = _family(STOCK_CASE_DECISION_KEYS, payload.get("decision"))
    lines = [
        i18n.get(
            "staff.stock.notify.case_decided",
            language,
            decision=i18n.get(decision_key, language) if decision_key else _MISSING,
            kind=_case_kind(payload, language),
            place=_place(payload.get("vehicle_names"), language),
            product=escape_html(payload.get("product_name")),
            quantity=payload.get("quantity", 0),
        )
    ]
    reason = payload.get("reason")
    if reason in _WRITE_OFF_REASONS_SHOWN:
        lines.append(
            i18n.get(
                "staff.stock.case.reason_line",
                language,
                reason=i18n.get(_family(STOCK_WRITE_OFF_REASON_KEYS, reason), language),
            )
        )
    if payload.get("charge_amount") is not None:
        lines.append(
            i18n.get(
                "staff.stock.case.charge_line",
                language,
                amount=format_currency(payload["charge_amount"], language=language),
            )
        )
    return "\n".join(lines), None


def receive_question(sender_name, products, language: str) -> str:
    """ "Aziz sizga 🚚 tovar bermoqda: Qo'l nasosi, Ko'tarish dastagi. Nechta oldingiz?" (spec §6.17): the
    `transfer_incoming` push, and the title of the blind count it opens. Names only, never a number sent."""
    return i18n.get(
        "staff.stock.notify.transfer_incoming",
        language,
        sender=_person(sender_name, language),
        products=_product_names(products),
    )


def _render_transfer_incoming(payload: dict, language: str):
    """To the receiver: who gives which products, with 🔢 (his blind count) and ❌ Olmadim."""
    text = receive_question(payload.get("sender_name"), payload.get("products"), language)
    return text, DeliveryKeyboards.stock_receive_buttons(language, payload.get("id"))


def transfer_outcome_text(payload: dict, language: str) -> str:
    """How a transfer ended, with both numbers (`_outcome`): the push to both drivers, and the reply to the answer
    or the cancel that ended it."""
    return _render_transfer_outcome(payload, language)[0]


def _render_transfer_outcome(payload: dict, language: str):
    """The first line names who ended it: the office when the backend says so (`cancelled_by_office`; a payload without
    the key reads as false), else the status's own sentence."""
    if payload.get("cancelled_by_office"):
        status_key = STOCK_TRANSFER_CANCELLED_BY_OFFICE_KEY
    else:
        status_key = _family(STOCK_TRANSFER_STATUS_KEYS, payload.get("status"), or_unknown=True)
    title = i18n.get(
        status_key,
        language,
        sender=_person(payload.get("sender_name"), language),
        receiver=_person(payload.get("receiver_name"), language),
        from_van=format_van(payload.get("from_vehicle_name")),
        to_van=format_van(payload.get("to_vehicle_name")),
    )
    text = i18n.get(
        "staff.stock.notify.transfer_outcome",
        language,
        title=title,
        lines=_transfer_lines(payload.get("lines"), language),
    )
    return text, None


def _render_transfer_reminder(payload: dict, language: str):
    """Both drivers are reminded; the sender in his own words (`role`), the receiver asked for his count."""
    values = {
        "sender": _person(payload.get("sender_name"), language),
        "receiver": _person(payload.get("receiver_name"), language),
        "time": format_local_date(payload.get("sent_at"), _DAY_AND_TIME),
        "products": _product_names(payload.get("products")),
    }
    transfer_id = payload.get("transfer_id")
    if payload.get("role") == "sender":
        return (
            i18n.get("staff.stock.reminder_to_sender", language, **values),
            InlineKeyboardMarkup([[DeliveryKeyboards.stock_cancel_button(language, transfer_id)]]),
        )
    return (
        i18n.get("staff.stock.notify.transfer_reminder", language, **values),
        DeliveryKeyboards.stock_receive_buttons(language, transfer_id),
    )


def _render_count_closed(payload: dict, language: str):
    """To the driver of a count the office closed without his answer: nothing is left for him to do, so no buttons
    (the count's own ✅ / ❌ now answer it is stale). The office's reason is not sent."""
    text = i18n.get(STOCK_EVENT_KEYS["count_closed"], language, van=format_van(payload.get("vehicle_name")))
    return text, None


_RENDERERS = {
    "load_recorded": _render_load,
    "count_recorded": _render_count,
    "handover_count": _render_handover_count,
    "handover_result": _render_handover_result,
    "case_opened": _render_case_opened,
    "case_decided": _render_case_decided,
    "transfer_incoming": _render_transfer_incoming,
    "transfer_outcome": _render_transfer_outcome,
    "transfer_reminder": _render_transfer_reminder,
    "count_closed": _render_count_closed,
}


def render_stock_event(event: str, payload: dict, language: str) -> Tuple[str, Optional[InlineKeyboardMarkup]]:
    """One van-stock push as `(text, keyboard)`. `event` is one of `STOCK_EVENTS` (the door refuses any other)."""
    return _RENDERERS[event](payload or {}, language)


# --------------------------------------------------------------------------- #
# The 🚚 screen
# --------------------------------------------------------------------------- #


def _screen_title(mine: dict, language: str) -> str:
    """ "🚚 Damas 01A123BC — javobgar: siz", or the name of the driver who answers for the van."""
    vehicle = mine.get("vehicle") or {}
    van = format_van(vehicle.get("name"), vehicle.get("plate_number"))
    if mine.get("is_accountable"):
        return i18n.get("staff.stock.screen.title_mine", language, vehicle=van)
    return i18n.get(
        "staff.stock.screen.title_other",
        language,
        vehicle=van,
        owner=_person(mine.get("accountable_driver_name"), language),
    )


def _screen_line(line: dict, language: str) -> str:
    """One accessory: on board, the units promised to stops under way (only when there are any), and free."""
    values = {
        "product": escape_html(line.get("name")),
        "on_board": line.get("on_board", 0),
        "promised": line.get("promised", 0),
        "free": line.get("free", 0),
    }
    key = "staff.stock.screen.line_promised" if (line.get("promised") or 0) > 0 else "staff.stock.screen.line"
    return i18n.get(key, language, **values)


def _last_count_line(last_count: dict, language: str) -> str:
    matched = last_count.get("matched")
    key = "staff.stock.screen.last_count_matched" if matched else "staff.stock.screen.last_count_differs"
    return i18n.get(key, language, time=format_local_date(last_count.get("counted_at"), _DAY_AND_TIME))


def _case_line(case: dict, language: str) -> str:
    """ "⚠️ 16.11 sanash: Qo'l nasosi −1 — izoh kerak", in the wording of the case's kind; a disputed load's one brief
    (`lines`) names every product on one line."""
    if case.get("lines"):
        return i18n.get(
            "staff.stock.screen.case_load_disputed_lines",
            language,
            date=format_local_date(case.get("discovered_at"), _DAY),
            lines=_quantity_lines_inline(case["lines"]),
        )
    key = _family(STOCK_SCREEN_CASE_KEYS, case.get("kind"), or_unknown=True)
    return i18n.get(
        key,
        language,
        date=format_local_date(case.get("discovered_at"), _DAY),
        product=escape_html(case.get("product_name")),
        quantity=case.get("quantity", 0),
    )


def _explain_suffix(case: dict) -> str:
    """What names one ✍️ among several on the 🚚 screen: its date and its product, or for a disputed load's one brief
    (`lines`) every product of the load, so the button never reads as one product's."""
    date = format_local_date(case.get("discovered_at"), _DAY)
    if case.get("lines"):
        return f"{date} {_quantity_lines_inline(case['lines'], html=False)}"
    return f"{date} {case.get('product_name') or _MISSING}"


def render_van_stock_screen(mine: dict, language: str) -> Tuple[str, InlineKeyboardMarkup]:
    """The 🚚 screen from `GET /staff/stock/mine`, as published: nothing here decides what the driver may do."""
    if mine.get("vehicle"):
        parts = [_screen_title(mine, language)]
        lines = mine.get("lines") or []
        parts += [_screen_line(line, language) for line in lines] or [i18n.get("staff.stock.screen.empty", language)]
        if mine.get("last_count"):
            parts.append(_last_count_line(mine["last_count"], language))
    else:
        # The reason is read exactly as the Delivered refusal reads it (`STOCK_NOT_ON_BOARD`'s detail copy): one
        # sentence per `StockNoVanReason`, and the refusal's neutral copy for a reason the bot does not know.
        icon, label_key, _callback = MenuKeyboards.VAN_STOCK_BUTTON
        reason = BaseHandler.refusal_copy(language, "STOCK_NOT_ON_BOARD", {"reason": mine.get("reason")}, html=True)
        parts = [f"{icon} {i18n.get(label_key, language)}", reason]

    cases = mine.get("cases_needing_explanation") or []
    parts += [_case_line(case, language) for case in cases]
    several = len(cases) > 1
    rows = [
        [explain_button(language, case.get("case_id"), _explain_suffix(case) if several else None)] for case in cases
    ]
    actions = []
    if mine.get("can_give"):
        actions.append(DeliveryKeyboards.hand_over_button(language))
    incoming = mine.get("pending_transfers_in") or 0
    if incoming > 0:
        actions.append(
            InlineKeyboardButton(
                f"📥 {i18n.get('staff.stock.screen.incoming', language, n=incoming)}",
                callback_data="staff_bottle_transfers_pending",
            )
        )
    outgoing = mine.get("pending_transfers_out") or 0
    if outgoing > 0:
        actions.append(
            InlineKeyboardButton(
                f"📤 {i18n.get('staff.stock.screen.outgoing', language, n=outgoing)}",
                callback_data="staff_bottle_transfers_pending",
            )
        )
    if actions:
        rows.append(actions)
    rows.append([InlineKeyboardButton(f"⬅️ {i18n.get('staff.back', language)}", callback_data="staff_cash_hub")])
    return "\n".join(parts), InlineKeyboardMarkup(rows)


# --------------------------------------------------------------------------- #
# The answers
# --------------------------------------------------------------------------- #


class _StockAnswers(BaseHandler):
    """What every answer to a van-stock message shares: which failures are worth repeating, and how a refused tap
    answers."""

    @staticmethod
    def _transient(response) -> bool:
        """A failure worth repeating as it is: no error code (a transport failure) or a 5xx. Anything else (stale,
        not his, invalid) is the backend's final word."""
        return not getattr(response, "error_code", None) or (getattr(response, "status_code", None) or 0) >= 500

    async def _refused(self, query, language: str, response) -> None:
        """A refused answer. A transient failure keeps the buttons so the driver taps again; any other refusal
        (stale, not his) takes them away. The reason is the seeded copy for the code."""
        if not self._transient(response):
            await self._drop_buttons(query)
        await query.message.reply_text(self._resolve_response_error(language, response, html=True), parse_mode="HTML")

    @staticmethod
    async def _drop_buttons(query) -> None:
        """The answered push keeps its text and loses its buttons, so it cannot be answered twice."""
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:  # noqa: BLE001 -- an already-bare message; the reply below still tells the driver
            logger.debug("van-stock push buttons were already gone", exc_info=True)


class VanStockHandler(_StockAnswers):
    """The driver's answers to van-stock pushes."""

    # What the ✍️ conversation's timeout clears.
    FLOW_KEYS = (STOCK_EXPLANATION_FLOW_KEY,)

    @require_auth
    @require_delivery_driver
    async def show_screen(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """🚚 Mashinadagi tovar: the Cash hub's row, and the way out of a `STOCK_NOT_ON_BOARD` refusal. A navigation
        landing, so a half-finished flow (an at-door cash step, an explanation not sent) ends here."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        await flow_state.clear_pending_flows(context, update)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return
        async with api_client as client:
            response = await client.get_my_van_stock(token)
        if not response.success:
            await self._handle_api_response_error(update, response, language)
            return
        text, keyboard = render_van_stock_screen(response.data or {}, language)
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")

    @require_auth
    @require_delivery_driver
    async def answer(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """✅ / ❌ under a load (`stock_load_*`) or a count (`stock_count_*`)."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return
        match = _ANSWER.match(query.data or "")
        if match is None:
            await self._handle_error(update, context)
            return
        kind, verdict, entity_id = match.group(1), match.group(2), int(match.group(3))

        async with api_client as client:
            if kind == "load":
                response = await client.answer_stock_load(token, entity_id, _LOAD_ANSWERS[verdict])
            else:
                response = await client.answer_stock_count(token, entity_id, _COUNT_ANSWERS[verdict])
        if not response.success:
            await self._refused(query, language, response)
            return

        if kind == "count" and verdict == "ok":
            text = i18n.get("staff.stock.answer.count_agreed", language)
        elif kind == "count":
            text = i18n.get("staff.stock.answer.count_disagreed", language)
        elif verdict == "bad":
            text = i18n.get("staff.stock.answer.load_not_correct", language)
        else:
            on_board = (response.data or {}).get("on_board") or []
            text = (
                i18n.get("staff.stock.answer.load_correct", language, on_board=_quantity_lines_inline(on_board))
                if on_board
                else i18n.get("staff.stock.answer.load_correct_empty", language)
            )
        await self._drop_buttons(query)
        await query.message.reply_text(text, parse_mode="HTML")

    @require_auth
    @require_delivery_driver
    async def start_explanation(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """✍️ on a case: ask for the explanation, in one message. The entry point any screen listing a case uses.

        The draft keeps the tapped message (its chat, its id, its keyboard as it was, the tapped callback), so a
        stored explanation takes that ✍️ off it (`_drop_explain_button`)."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        match = _EXPLAIN.match(query.data or "")
        if match is None:
            await self._handle_error(update, context)
            return ConversationHandler.END
        message = query.message
        markup = getattr(message, "reply_markup", None)
        context.user_data[STOCK_EXPLANATION_FLOW_KEY] = {
            "case_id": int(match.group(1)),
            "chat_id": getattr(message, "chat_id", None),
            "message_id": getattr(message, "message_id", None),
            "callback_data": query.data,
            "reply_markup": markup.to_dict() if markup is not None else None,
        }
        await query.message.reply_text(i18n.get("staff.stock.case.explain_prompt", language), parse_mode="HTML")
        return STOCK_EXPLANATION_TEXT

    @require_auth
    @require_delivery_driver
    async def receive_explanation(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """The typed explanation: posted once, as typed; the backend keeps the first one. A transient failure keeps
        the flow open on its case, so the driver sends the same message again; a final refusal ends it."""
        language = await self._get_language(update, context)
        draft = context.user_data.get(STOCK_EXPLANATION_FLOW_KEY)
        if not isinstance(draft, dict):
            await self._answer_gone_flow(update, context, STOCK_EXPLANATION_FLOW_KEY)
            return ConversationHandler.END
        token = await self._get_auth_token(update, context)
        if not token:
            context.user_data.pop(STOCK_EXPLANATION_FLOW_KEY, None)
            await self._handle_auth_error(update, language)
            return ConversationHandler.END

        async with api_client as client:
            response = await client.explain_stock_case(token, draft["case_id"], update.effective_message.text or "")
        if not response.success and self._transient(response):
            await update.effective_message.reply_text(
                self._resolve_response_error(language, response, html=True),
                parse_mode="HTML",
            )
            return STOCK_EXPLANATION_TEXT
        context.user_data.pop(STOCK_EXPLANATION_FLOW_KEY, None)
        if response.success:
            text = i18n.get("staff.stock.case.explained", language)
        else:
            text = self._resolve_response_error(language, response, html=True)
        await update.effective_message.reply_text(text, parse_mode="HTML")
        if response.success:
            await self._drop_explain_button(context, draft)
        return ConversationHandler.END

    @staticmethod
    async def _drop_explain_button(context: ContextTypes.DEFAULT_TYPE, draft: dict) -> None:
        """The stored explanation's ✍️ leaves the message it was tapped on (the push, or the 🚚 screen), every other
        button kept (O21a). Best effort: a message that cannot be edited is logged, never shown to the driver."""
        markup = draft.get("reply_markup")
        if not markup or draft.get("chat_id") is None or draft.get("message_id") is None:
            return
        rows = [
            [button for button in row if button.get("callback_data") != draft.get("callback_data")]
            for row in markup.get("inline_keyboard") or []
        ]
        rows = [row for row in rows if row]
        kept = InlineKeyboardMarkup.de_json({"inline_keyboard": rows}, context.bot) if rows else None
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=draft["chat_id"], message_id=draft["message_id"], reply_markup=kept
            )
        except Exception as exc:  # noqa: BLE001 -- the explanation is stored; a stale ✍️ is cosmetic
            logger.warning("Could not take ✍️ off message %s: %s", draft.get("message_id"), exc)


def _quantity_lines_inline(lines, *, html: bool = True) -> str:
    """Products on one line: `Qo'l nasosi ×2, Ko'tarish dastagi ×3` (`on_board` of the answer, a disputed load's
    screen line). `html=False` for a button label, which Telegram shows as plain text."""
    name = escape_html if html else (lambda value: value or _MISSING)
    return ", ".join(f"{name(line.get('product_name'))} ×{line.get('quantity', 0)}" for line in lines)


# --------------------------------------------------------------------------- #
# Transfers between vans (spec 2026-11-18 §6.17)
# --------------------------------------------------------------------------- #


def _tapped_id(query) -> Optional[int]:
    match = _TRAILING_ID.search(query.data or "")
    return int(match.group(1)) if match else None


class StockTransferFlow(_StockAnswers):
    """The 🚚 Give's van-stock branch, the sender's Cancel, and the receiver's blind count or ❌ Olmadim.

    The pickers are the trip picker's (`pickers`, the `BottleCollectionHandler` that owns this flow): it draws them,
    reads the typed numbers and calls `submit_send` / `submit_receive` on ✅. Nothing here decides who may give, to
    whom or how many: the hub published the Give, the recipients route lists who, `/stock/mine` publishes each
    accessory's `free`, and the backend refuses what it must."""

    # The drafts the hand-over conversation keeps for the van-stock branch, and the receiver's own conversation's.
    GIVE_FLOW_KEYS = (STOCK_GIVE_FLOW_KEY, STOCK_SEND_PICKER_KEY)
    RECEIVE_FLOW_KEYS = (STOCK_RECEIVE_PICKER_KEY,)

    def __init__(self, pickers):
        super().__init__()
        self.pickers = pickers

    # --- The Give --------------------------------------------------------------------------------------------------

    @require_auth
    @require_delivery_driver
    async def start_give(self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str, token: str):
        """The van-stock branch of 🔄 Hand over (the hub published `stock.give`, or the driver chose 🚚): the drivers on
        another van to pick from. Nobody to give to says why (one van: he joins the trip on it), and so does a van
        with nothing free to give. Every draft of another picker was dropped by the entry."""
        query = update.callback_query
        async with api_client as client:
            recipients_response = await client.get_stock_transfer_recipients(token)
        if not recipients_response.success:
            await self._handle_api_response_error(update, recipients_response, language)
            return ConversationHandler.END
        listing = recipients_response.data or {}
        recipients = listing.get("recipients") or []
        if not recipients:
            # With one van there is nobody on another one: the other driver joins the trip on it (`hint`).
            text = (
                i18n.get("staff.stock.give.join_hint", language)
                if listing.get("hint")
                else i18n.get("staff.stock.give.no_recipients", language)
            )
            await query.edit_message_text(
                text,
                reply_markup=DeliveryKeyboards.stock_answered(language),
                parse_mode="HTML",
            )
            return ConversationHandler.END

        async with api_client as client:
            mine_response = await client.get_my_van_stock(token)
        if not mine_response.success:
            await self._handle_api_response_error(update, mine_response, language)
            return ConversationHandler.END
        mine = mine_response.data or {}
        if not lines_for_stock_send(mine):
            await query.edit_message_text(
                i18n.get("staff.stock.give.nothing_free", language),
                reply_markup=DeliveryKeyboards.stock_answered(language),
                parse_mode="HTML",
            )
            return ConversationHandler.END

        context.user_data[STOCK_GIVE_FLOW_KEY] = {
            "receivers": {
                recipient["driver_id"]: recipient.get("name") or i18n.get("staff.common.unknown_driver", language)
                for recipient in recipients
            },
            "mine": {"lines": mine.get("lines") or []},
        }
        await query.edit_message_text(
            i18n.get("staff.stock.give.choose_receiver", language),
            reply_markup=DeliveryKeyboards.stock_recipients(language, recipients),
            parse_mode="HTML",
        )
        return STOCK_GIVE_RECEIVER_SELECT

    @require_auth
    @require_delivery_driver
    async def choose_receiver(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """A driver picked (`staff_give_stock_to_<id>`): the `stock_send` picker over the van's lines with units free,
        each capped at its `free`, under his name. A row left from a Give already over is refused out loud."""
        query = update.callback_query
        language = await self._get_language(update, context)
        flow = context.user_data.get(STOCK_GIVE_FLOW_KEY)
        receiver_id = _tapped_id(query)
        if not isinstance(flow, dict) or receiver_id not in flow["receivers"]:
            await self._refuse_stale_tap(update, language, reply_markup=DeliveryKeyboards.stock_answered(language))
            return ConversationHandler.END
        await self._ack(query)
        # One typed number reaches one picker: every other draft goes, this Give's recipient list stays.
        self.pickers._drop(context, [key for key in self.pickers.PICKER_FLOW_KEYS if key != STOCK_GIVE_FLOW_KEY])
        picker = new_picker("stock_send", lines_for_stock_send(flow["mine"]))
        picker.update(receiver=flow["receivers"][receiver_id], receiver_id=receiver_id)
        context.user_data[STOCK_SEND_PICKER_KEY] = picker
        return await self.pickers._open_picker(update, context, picker)

    @require_auth
    @require_delivery_driver
    async def submit_send(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str, token: str, picker: dict
    ) -> int:
        """The `stock_send` picker's ✅: one Send, every typed line (`POST /staff/stock/transfers`). The receipt
        replaces the picker with the sender's ↩️ Cancel. A transient failure draws the picker again under the reason,
        every number kept; any other refusal ends the Give with the backend's reason."""
        async with api_client as client:
            response = await client.send_stock_transfer(token, picker["receiver_id"], body_lines(picker))
        if not response.success and self._transient(response):
            return await self.pickers._redraw_picker(update, context, language, picker, picker, refusal=response)
        self.pickers._drop(context, self.GIVE_FLOW_KEYS)
        if not response.success:
            await self.pickers._show(
                update,
                f"❌ {self._resolve_response_error(language, response, html=True)}",
                DeliveryKeyboards.stock_answered(language),
            )
            return ConversationHandler.END
        sent = response.data or {}
        await self.pickers._show(
            update,
            i18n.get(
                "staff.stock.give.sent",
                language,
                receiver=_person(sent.get("receiver_name"), language),
                lines=DeliveryKeyboards.stock_sent_lines(sent.get("lines")),
            ),
            DeliveryKeyboards.stock_answered(
                language,
                extra=(DeliveryKeyboards.stock_cancel_button(language, sent.get("id")),),
            ),
        )
        return ConversationHandler.END

    @require_auth
    @require_delivery_driver
    async def cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """↩️ on the receipt, the sender's reminder or his inbox row (`stock_transfer_cancel_<id>`): the transfer is
        taken back while it waits. The message becomes the outcome; a refusal (answered already, not his) says why."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return
        transfer_id = _tapped_id(query)
        if transfer_id is None:
            await self._handle_error(update, context)
            return
        async with api_client as client:
            response = await client.cancel_stock_transfer(token, transfer_id)
        if not response.success:
            await self._refused(query, language, response)
            return
        await query.edit_message_text(
            transfer_outcome_text(response.data or {}, language),
            reply_markup=DeliveryKeyboards.stock_answered(language),
            parse_mode="HTML",
        )

    # --- The receiver -----------------------------------------------------------------------------------------------

    async def _incoming(self, update: Update, language: str, token: str, transfer_id: int) -> Optional[dict]:
        """The transfer's incoming row (`GET /staff/stock/transfers/pending`), or None, answered: a transfer no
        longer waiting for his count is refused as the backend refuses a late answer (`STOCK_ANSWER_STALE`), before
        any question is asked about it."""
        query = update.callback_query
        async with api_client as client:
            response = await client.get_pending_stock_transfers(token)
        if not response.success:
            await self._refused(query, language, response)
            return None
        rows = (response.data or {}).get("incoming") or []
        row = next((row for row in rows if row.get("id") == transfer_id), None)
        if row is None:
            await self._drop_buttons(query)
            await query.message.reply_text(
                self._resolve_api_error_message(language, error_code="STOCK_ANSWER_STALE", html=True),
                parse_mode="HTML",
            )
        return row

    @require_auth
    @require_delivery_driver
    async def start_receive(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """🔢 (`stock_receive_<id>`) on the push, the reminder or the inbox: the message becomes the blind count, one
        empty box per product the transfer's incoming row names, under the question. A lone box is asked at once."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return ConversationHandler.END
        transfer_id = _tapped_id(query)
        row = await self._incoming(update, language, token, transfer_id) if transfer_id is not None else None
        if row is None:
            return ConversationHandler.END
        # One typed number reaches one picker: every other draft goes, an earlier count of a transfer with it.
        self.pickers._drop(context, self.pickers.PICKER_FLOW_KEYS)
        picker = new_picker("stock_receive", lines_for_stock_count(row.get("products")))
        picker.update(transfer_id=transfer_id, sender=row.get("sender_name"), products=row.get("products"))
        context.user_data[STOCK_RECEIVE_PICKER_KEY] = picker
        return await self.pickers._open_picker(update, context, picker)

    @require_auth
    @require_delivery_driver
    async def submit_receive(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str, token: str, picker: dict
    ) -> int:
        """The `stock_receive` picker's ✅: every box, `POST /staff/stock/transfers/<id>/answer` `{lines}`. The answer
        is the outcome, with both numbers now that he has counted. A transient failure draws the picker again under
        the reason; any other refusal (answered or cancelled meanwhile: the stale copy) ends the count, keeping ❌
        Olmadim where the backend's `block_code` refused the count but never a reject (`RECEIVER_MAY_STILL_REJECT`: he
        is on no van, or on the sender's)."""
        async with api_client as client:
            response = await client.answer_stock_transfer(token, picker["transfer_id"], lines=count_body(picker))
        if not response.success and self._transient(response):
            return await self.pickers._redraw_picker(update, context, language, picker, picker, refusal=response)
        self.pickers._drop(context, self.RECEIVE_FLOW_KEYS)
        if response.success:
            await self.pickers._show(
                update,
                transfer_outcome_text(response.data or {}, language),
                DeliveryKeyboards.stock_answered(language),
            )
            return ConversationHandler.END
        reject = DeliveryKeyboards.stock_reject_button(language, picker["transfer_id"])
        # The backend refused the count, never a reject, for these codes (`RECEIVER_MAY_STILL_REJECT`).
        still_rejectable = (
            response.error_code == "STOCK_TRANSFER_BLOCKED"
            and (getattr(response, "details", None) or {}).get("block_code") in RECEIVER_MAY_STILL_REJECT
        )
        await self.pickers._show(
            update,
            f"❌ {self._resolve_response_error(language, response, html=True)}",
            DeliveryKeyboards.stock_answered(language, extra=(reject,) if still_rejectable else ()),
        )
        return ConversationHandler.END

    @require_auth
    @require_delivery_driver
    async def start_reject(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """❌ Olmadim (`stock_receive_reject_<id>`): asked once, naming whose van the units go back to. Nothing is
        posted yet; Back is the inbox, the transfer still waiting."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return
        transfer_id = _tapped_id(query)
        row = await self._incoming(update, language, token, transfer_id) if transfer_id is not None else None
        if row is None:
            return
        await query.edit_message_text(
            i18n.get("staff.stock.receive.reject_confirm", language, sender=_person(row.get("sender_name"), language)),
            reply_markup=DeliveryKeyboards.stock_reject_confirm(language, transfer_id),
            parse_mode="HTML",
        )

    @require_auth
    @require_delivery_driver
    async def confirm_reject(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Yes (`stock_receive_reject_yes_<id>`): `POST .../answer` `{reject: true}`; the units go back to the sending
        van and the office is alerted. A count of this transfer he was typing goes, whatever the backend answers."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        transfer_id = _tapped_id(query)
        if transfer_id is None:
            await self._handle_error(update, context)
            return
        counting = context.user_data.get(STOCK_RECEIVE_PICKER_KEY)
        if isinstance(counting, dict) and counting.get("transfer_id") == transfer_id:
            self.pickers._drop(context, self.RECEIVE_FLOW_KEYS)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return
        async with api_client as client:
            response = await client.answer_stock_transfer(token, transfer_id, reject=True)
        if not response.success:
            await self._refused(query, language, response)
            return
        await query.edit_message_text(
            transfer_outcome_text(response.data or {}, language),
            reply_markup=DeliveryKeyboards.stock_answered(language),
            parse_mode="HTML",
        )

    # --- What the trip picker draws for the two van-stock pickers -------------------------------------------------

    @staticmethod
    def picker_title(language: str, picker: dict) -> str:
        """Above the picker's buttons: whom the Give goes to, or the receiver's question (names only)."""
        if picker["kind"] == "stock_send":
            return i18n.get("staff.stock.give.send_title", language, receiver=escape_html(picker["receiver"]))
        return receive_question(picker.get("sender"), picker.get("products"), language)

    @staticmethod
    def picker_prompt(language: str, kind: str, line: dict, product: str) -> str:
        """A line's typing prompt: the Give's names its cap (the published `free`); the receive's is blind."""
        if kind == "stock_send":
            return i18n.get("staff.trip.send_prompt", language, product=product, max=line["cap"])
        return i18n.get("staff.stock.receive.prompt", language, product=product)
