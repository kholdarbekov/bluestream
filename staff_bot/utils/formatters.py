"""
Message formatters for Staff Bot
Format order details, delivery status, addresses, etc. for Telegram messages.
"""
import html
from decimal import Decimal, InvalidOperation
from typing import Callable, Dict, Any, List, Optional
from datetime import datetime
from shared.staff_constants import SALES_PAY_PERIOD_STATUSES
from shared.telegram_answered_callbacks import telegram_length
from staff_bot.i18n import i18n

# Telegram's own ceiling for one message. Past it `sendMessage` and `editMessageText` raise a 400,
# and a push's retries raise identically, so every long screen and push here fits itself under
# this one number (the earnings summary and lists, the morning digest, the approval push).
TELEGRAM_TEXT_LIMIT = 4096


def fit_text(compose: Callable[[int], str], max_cut: int, *, limit: int = TELEGRAM_TEXT_LIMIT) -> str:
    """The one rule for a screen that cuts its rows to fit one message: `compose(cut)` for the smallest `cut` in
    `0..max_cut` whose text is within `limit` (`telegram_length`, Telegram's own count; the HTML tags are counted
    too, which only ever errs on the side of fitting), and `compose(max_cut)` when none is. `compose`
    decides which rows a cut drops and how it counts them; this decides only how many go."""
    for cut in range(max_cut + 1):
        text = compose(cut)
        if telegram_length(text) <= limit:
            return text
    return compose(max_cut)


# One literal key per `FAILED_DELIVERY_REASONS` code, so no key is built at
# runtime. test_every_failure_reason_has_exactly_one_seeded_label keeps the two
# lists equal.
_REASON_KEYS = {
    'customer_unavailable': 'staff.delivery.reason.customer_unavailable',
    'wrong_address': 'staff.delivery.reason.wrong_address',
    'customer_refused': 'staff.delivery.reason.customer_refused',
    'product_damaged': 'staff.delivery.reason.product_damaged',
    'other': 'staff.delivery.reason.other',
}


def escape_html(value: Any) -> str:
    """Escape dynamic text inserted into Telegram HTML-formatted messages."""
    if value is None:
        return ''
    return html.escape(str(value), quote=False)


# Backward-compatible internal alias.
def _escape(value: Any) -> str:
    return escape_html(value)


def format_van(name: Any, plate: Any = None, *, html_text: bool = True) -> str:
    """A van as every staff screen names it, "Damas 01A123BC": the backend's name and plate number, "—" when it named
    neither; HTML-escaped for a message, raw (`html_text=False`) for a button. THE van-name formatter of the staff bot
    (the van-stock pushes and 🚚 screen, the Load picker's van line and van list, the opened trip, the join list)."""
    text = " ".join(str(part) for part in (name, plate) if part) or "—"
    return escape_html(text) if html_text else text


def format_vehicle(vehicle: Optional[Dict[str, Any]], *, html_text: bool = True) -> str:
    """`format_van` of a published van (`{id, name, plate_number}`, a Load screen `vehicles` row)."""
    vehicle = vehicle or {}
    return format_van(vehicle.get("name"), vehicle.get("plate_number"), html_text=html_text)


def format_number(value) -> str:
    """A figure grouped in thousands with no currency ("1,001", "12,500,000"): tier bounds, unit
    counts, a tier's rate, net and amount. Whole, as money is printed; '0' for a missing figure,
    and anything unreadable is echoed, never raised. `format_currency` groups through it, so a
    count and a sum on one card cannot be grouped two ways."""
    if value is None:
        return '0'
    try:
        return f"{float(value):,.0f}"
    except (ValueError, TypeError):
        return str(value)


def format_currency(amount, currency: Optional[str] = None, language: str = 'en') -> str:
    """Format currency amount"""
    if currency is None:
        currency = i18n.get('staff.currency.uzs', language)
    return f"{format_number(amount)} {currency}"


def format_quantity(value: Any) -> str:
    """Format integer-like quantities without a trailing decimal part."""
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return str(value)

    text = format(quantity.normalize(), 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text or '0'


def _empties_amount(language: str, line: dict, n) -> str:
    """The returnable line's empties as one amount line, named by the product they belong to, the way the trip picker
    names them ("♻️ 19 litrlik suv (bo'sh idish): N", spec 2026-11-25 §16.2 R2): never a bare "Bo'sh idish", so the
    line still says whose empties they are when the product's own line is left out (its figure is 0)."""
    return i18n.get(
        'staff.trip.empties_amount', language,
        product=i18n.get('staff.trip.empties_label', language, product=escape_html(line.get('product_name'))),
        n=escape_html(n),
    )


def format_trip_amounts(language: str, lines, *, field: str) -> List[str]:
    """One HTML line per trip line whose `field` is not 0 ("💧 {product}: {n}"), each followed by its own empties'
    (`_empties_amount`) when the line carries `empties` whose `field` is not 0: the empties are the returnable line's
    (spec 2026-11-25 §16.2). Every number is the backend's, as published (spec 2026-11-25 §7.1: `loaded` on a trip
    just opened or already open, `on_board` on a colleague's, `transferable` on the send screen); the empties publish
    no `loaded`, so a load's amounts never name them.
    """
    amounts = []
    for line in lines or []:
        if line.get(field):
            amounts.append(i18n.get(
                'staff.trip.line_amount', language,
                product=escape_html(line.get('product_name')), n=escape_html(line.get(field)),
            ))
        empties = line.get('empties')
        if empties and empties.get(field):
            amounts.append(_empties_amount(language, line, empties.get(field)))
    return amounts


def format_trip_on_board(language: str, lines) -> List[str]:
    """A colleague's truck on the co-driver screens (the joinable list, the join confirm, the membership): one HTML
    line per trip line with what is on board and what is still free, the returnable line followed by its empties on
    board (spec 2026-11-25 §16.2). Every number is the backend's `on_board` / `free`, as published."""
    on_board = []
    for line in lines or []:
        on_board.append(i18n.get(
            'staff.bottles.unit_on_truck', language,
            product=escape_html(line.get('product_name')), n=escape_html(line.get('on_board') or 0),
            free=escape_html(line.get('free') or 0),
        ))
        empties = line.get('empties')
        if empties is not None:
            on_board.append(_empties_amount(language, line, empties.get('on_board') or 0))
    return on_board


# The trip screen's figures sit under their line's title, indented as the spec draws them.
_TRIP_FIGURES_INDENT = "   "


def _trip_mark(discrepancy) -> str:
    """✅ for a line that came back exactly, ⚠️ for one with bottles missing or extra."""
    return "✅" if discrepancy == 0 else "⚠️"


def _trip_figure(value) -> str:
    return escape_html(value or 0)


def _trip_sent_received(language: str, block: dict) -> str:
    return i18n.get(
        'staff.trip.line_sent_received', language,
        sent=_trip_figure(block.get('transferred_out')), received=_trip_figure(block.get('transferred_in')),
    )


def _trip_empties(language: str, empties: dict) -> str:
    """The returnable line's empties: collected and on board, then sent and received when one is not 0, every label
    after the line's own in lower case, as one line reads."""
    figure = i18n.get(
        'staff.trip.line_empties', language,
        collected=_trip_figure(empties.get('collected')), on_board=_trip_figure(empties.get('on_board')),
    )
    if empties.get('transferred_out') or empties.get('transferred_in'):
        sent_received = i18n.get(
            'staff.trip.empties_sent_received', language,
            sent=_trip_figure(empties.get('transferred_out')), received=_trip_figure(empties.get('transferred_in')),
        )
        figure = f"{figure} · {sent_received}"
    return figure


def _trip_returned(language: str, line: dict) -> List[str]:
    """A closed line's return and discrepancy, nothing while it has none. The returnable line's are full and empty
    bottles together (spec 2026-11-25 §16.1), and it says so."""
    if line.get('returned') is None:
        return []
    key = 'staff.trip.line_returned_full_and_empty' if line.get('returnable') else 'staff.trip.line_returned'
    return [i18n.get(
        key, language,
        returned=_trip_figure(line.get('returned')), d=_trip_figure(line.get('discrepancy')),
        mark=_trip_mark(line.get('discrepancy')),
    )]


def format_trip_screen(language: str, session: dict) -> str:
    """The trip ("📊 Mening reysim", and above the close picker), spec 2026-11-25 §16.7, in HTML.

    One block per trip line, every line by the same template (title; loaded and delivered; sent and received, left
    out when both are 0; on board and free; the returnable line's empties; returned and discrepancy once closed).
    Every number is the backend's `lines`, as published: the bot adds nothing up.
    """
    status = session.get('status') or 'open'
    ref = (session.get('session_ref') or '')[:8]
    text = [i18n.get(
        'staff.trip.screen_header', language, ref=escape_html(ref),
        status=escape_html(i18n.get(f'staff.delivery.bottle_session_status.{status}', language)),
    )]
    for line in session.get('lines') or []:
        figures = [i18n.get(
            'staff.trip.line_loaded_delivered', language,
            loaded=_trip_figure(line.get('loaded')), delivered=_trip_figure(line.get('delivered')),
        )]
        if line.get('transferred_out') or line.get('transferred_in'):
            figures.append(_trip_sent_received(language, line))
        figures.append(i18n.get(
            'staff.trip.line_on_board_free', language,
            on_board=_trip_figure(line.get('on_board')), free=_trip_figure(line.get('free')),
        ))
        if line.get('empties') is not None:
            figures.append(_trip_empties(language, line['empties']))
        figures += _trip_returned(language, line)
        text.append(i18n.get('staff.trip.line_title', language, product=escape_html(line.get('product_name'))))
        text += [_TRIP_FIGURES_INDENT + figure for figure in figures]
    return "\n".join(text)


def format_trip_close_result(language: str, session: dict) -> List[str]:
    """The answer to a close (spec 2026-11-25 §16.7): the trip's reference, then each line's return and
    discrepancy as the backend published them on the closed trip, the returnable line's full and empty together."""
    result = [i18n.get(
        'staff.trip.closed_header', language, ref=escape_html((session.get('session_ref') or '')[:8]),
    )]
    for line in session.get('lines') or []:
        if line.get('returned') is None:
            continue
        result.append(i18n.get(
            'staff.trip.closed_line_returnable' if line.get('returnable') else 'staff.trip.closed_line',
            language, product=escape_html(line.get('product_name')),
            returned=_trip_figure(line.get('returned')), d=_trip_figure(line.get('discrepancy')),
            mark=_trip_mark(line.get('discrepancy')),
        ))
    return result


def format_transfer_lines(language: str, lines, *, field: str, html: bool = True) -> str:
    """A transfer's lines on one line, joined with " · ", the number of each being its `field` as the backend
    published it (`declared` or `confirmed` on a transfer, `transferable` on the send screen's lines). `html=False`
    for a button label.

    A water line reads "{product} {n}". The returnable line carries its empties nested (`empties`, spec 2026-11-25
    §16.2 R2): its full bottles read "{product} (to'la) {n}" and its empties right after it "{product} (bo'sh idish)
    {n}", by the same template, and the `kind: "empty"` entry beside them (the old bot's alias) is not read. Lines with
    no nested `empties` (a push queued before the deploy) read as before: the `kind: "empty"` entry by its own word,
    and a `full` line with no `product_name` (queued before the backend named it) by the old full-bottles fragment.
    A line the backend says was not asked (`asked` False) is left out; a line from before `asked` was published is
    left out only when both its `declared` and its `field` are 0, so a count of 0 on a declared line still shows what
    was short (spec 2026-11-25 §7.1, pre-flight ruling 21). The nested empties follow the same rule.
    """
    safe = escape_html if html else str
    lines = lines or []
    nested = any('empties' in line for line in lines)

    def shown(figures: dict) -> bool:
        asked = figures.get('asked')
        return not (asked is False or (asked is None and not figures.get('declared') and not figures.get(field)))

    def fragment(key: str, n, **values) -> str:
        return i18n.get(key, language, n=safe(n or 0), **values)

    fragments = []
    for line in lines:
        if line.get('kind') == 'empty':
            if not nested and shown(line):
                fragments.append(fragment('staff.delivery.transfer_line_empty', line.get(field)))
            continue
        name = line.get('product_name')
        empties = line.get('empties') if isinstance(line.get('empties'), dict) else None
        if shown(line):
            if line.get('kind') == 'full' and not name:
                fragments.append(fragment('staff.delivery.transfer_line_full', line.get(field)))
            else:
                label = safe(name)
                if empties is not None:
                    label = i18n.get('staff.trip.line_full', language, product=label)
                fragments.append(fragment('staff.delivery.transfer_line_product', line.get(field), product=label))
        if empties is not None and shown(empties):
            if name:
                fragments.append(fragment(
                    'staff.delivery.transfer_line_product', empties.get(field),
                    product=i18n.get('staff.trip.empties_label', language, product=safe(name)),
                ))
            else:
                fragments.append(fragment('staff.delivery.transfer_line_empty', empties.get(field)))
    return " · ".join(fragments)


def get_cod_cash_projection(payload: Dict[str, Any]) -> Dict[str, float]:
    """Extract reserved COD prepayment and expected cash-to-collect values from payload."""
    reserved_prepayment = float(payload.get('cod_reserved_prepayment_amount') or 0)

    # An unpaid Click order settled in cash re-prices onto the CASH rail when the driver confirms
    # (spec 2026-10-09 §6.3), so the figure to collect is the server's `cash_settlement_amount`
    # whenever it publishes one. Explicit zeros are kept (no chained `or`).
    expected_cash_to_collect_raw = payload.get('cash_settlement_amount')
    if expected_cash_to_collect_raw is None:
        expected_cash_to_collect_raw = payload.get('expected_cash_to_collect')
    if expected_cash_to_collect_raw is None:
        expected_cash_to_collect_raw = payload.get('outstanding_amount')
    if expected_cash_to_collect_raw is None:
        expected_cash_to_collect_raw = payload.get('total_amount')
    expected_cash_to_collect = float(expected_cash_to_collect_raw or 0)
    if reserved_prepayment < 0:
        reserved_prepayment = 0.0
    if expected_cash_to_collect < 0:
        expected_cash_to_collect = 0.0
    return {
        'cod_reserved_prepayment_amount': reserved_prepayment,
        'expected_cash_to_collect': expected_cash_to_collect,
    }


def has_cash_due(payload: Dict[str, Any]) -> bool:
    """True when the driver must collect cash at this door — ANY payment rail.

    SSOT shared by the order-card formatters, the orders pool and the
    delivery-completion cash prompt (``status_update``).

    Reads the server-computed ``expected_cash_to_collect``, which
    ``StaffService.get_cod_collection_projection`` makes truthful for every rail
    (plan 2026-08-08-open-receivable-ssot).

    🔴 THIS REPLACED ``is_unsettled_electronic``, WHICH RE-DERIVED THE DECISION
    BOT-SIDE from a hardcoded status set ``{'completed', 'paid',
    'partially_paid'}``. Classifying ``partially_paid`` as settled is what hid
    the unpaid delta of an order edited upward at the door: prod order 961 had
    30 000 outstanding on a Click payment and this module printed
    "To collect now: 0 (no cash)" over it. The set had also drifted from the
    backend's own ``_OFFLINE_SETTLEABLE_STATUSES`` — ``'paid'`` existed only here.

    Do not reintroduce a bot-side status set. The backend owns this decision.
    """
    try:
        return float(payload.get('expected_cash_to_collect') or 0) > 0
    except (TypeError, ValueError):
        return False


def format_paid_and_due_lines(
    payload: Dict[str, Any], language: str, *, include_zero_due: bool = True,
) -> list:
    """`Paid` and `Cash to collect` lines under the total: Total = Paid + To collect.

    Both figures are the server's (`amount_paid`, `expected_cash_to_collect`)
    and add up to the total by construction; balance still reserved against
    the order is named inside the paid line. The paid line is omitted for a
    non-cash order with nothing paid yet, and for a payload without
    `amount_paid`. `include_zero_due=False` drops a `To collect: 0` line, for a
    caller that says "paid in full" on a line of its own.
    """
    cod = get_cod_cash_projection(payload)
    to_collect = cod['expected_cash_to_collect']
    try:
        paid = float(payload['amount_paid'])
    except (KeyError, TypeError, ValueError):
        paid = None

    lines = []
    if paid is not None and (paid > 0 or payload.get('payment_method') == 'cash'):
        paid_line = (
            f"🧾 {i18n.get('staff.delivery.paid_label', language)}: "
            f"{format_currency(paid, language=language)}"
        )
        reserved = cod['cod_reserved_prepayment_amount']
        if reserved > 0:
            from_balance = i18n.get(
                'staff.delivery.paid_from_balance', language,
                amount=format_currency(reserved, language=language),
            )
            paid_line += f" ({from_balance})"
        lines.append(paid_line)
    if to_collect > 0 or include_zero_due:
        lines.append(
            f"💵 {i18n.get('staff.delivery.cash_to_collect_now', language)}: "
            f"{format_currency(to_collect, language=language)}"
        )
    return lines


def format_prior_debt_lines(payload: Dict[str, Any], language: str) -> list:
    """The customer's earlier delivered debt line (📒), or [].

    The figure, its count and its scope are published by the backend
    (``customer_prior_debt_*``); the bot only renders them. Empty when the key
    is missing, not a number, or not positive, so a customer with no prior debt
    gets a byte-identical card.
    """
    try:
        amount = float(payload.get('customer_prior_debt_amount') or 0)
    except (TypeError, ValueError):
        return []
    if amount <= 0:
        return []
    return [
        f"📒 {i18n.get('staff.delivery.prior_debt', language)}: "
        f"{format_currency(amount, language=language)}"
        f" ({payload.get('customer_prior_debt_count') or 0})"
    ]


def format_place_cod_lines(payload: Dict[str, Any], language: str) -> list:
    """Place-group COD block for a delivery payload (spec 8), or [].

    A "place" is a grouped delivery address — one physical workplace reached
    from several phone numbers. When this order ships to one, the driver must
    see the WHOLE place's open COD total, not just this customer's slice, so
    they know what is collectable at the door. SSOT shared by the order card
    and the at-door cash prompt (``status_update``).

    Returns an empty list for ungrouped addresses (``is_place_grouped`` false /
    absent) and for grouped places with nothing outstanding, so an ungrouped
    customer's card is byte-identical to today's.
    """
    if not payload.get('is_place_grouped'):
        return []
    try:
        place_total = float(payload.get('place_outstanding_cod_total') or 0)
    except (TypeError, ValueError):
        return []
    if place_total <= 0:
        return []

    label = payload.get('place_group_label') or ''
    line = (
        f"🏢 {i18n.get('staff.delivery.place_cod_total', language)}: "
        f"{format_currency(place_total, language=language)}"
        f" ({payload.get('place_active_cod_debt_count') or 0})"
    )
    if label:
        line += f" — {escape_html(label)}"
    return [line]


def format_money_block(
    order: Dict[str, Any],
    language: str,
    *,
    include_place_lines: bool = False,
) -> list:
    """Paid / to-collect lines for an order card, or [].

    SSOT for the order-card money block, shared by :func:`format_order_card` and
    the orders-pool renderer. The pool used to carry a THIRD hand-rolled copy of
    these lines, so widening the formatter silently left the pool on the old
    `payment == 'cash'` gate (plan 2026-08-08-open-receivable-ssot).

    Gated on `has_cash_due` — the server-computed figure — rather than on the
    payment rail. `or payment == 'cash'` is retained so a fully-paid COD
    order still shows its block with the "paid in full" flag, which is
    existing behaviour drivers rely on. That flag replaces the `To collect: 0`
    line, which would say the same thing twice.
    """
    payment = order.get('payment_method', '')
    if not (has_cash_due(order) or payment == 'cash'):
        return []

    lines = format_paid_and_due_lines(order, language, include_zero_due=False)
    if include_place_lines:
        lines.extend(format_place_cod_lines(order, language))
    if get_cod_cash_projection(order)['expected_cash_to_collect'] <= 0:
        lines.append(f"✅ {i18n.get('staff.delivery.cash_already_collected', language)}")
    return lines


def format_delivery_window_line(order: Dict[str, Any], language: str) -> str:
    """The `🕐 ...` delivery-window line for an order card, or `''`.

    SSOT for turning the backend's `delivery_window` payload
    (``{start, end, kind, label}`` — see
    ``business_app/utils/delivery_window.py``) into a localized driver-facing
    line. Shared by :func:`format_order_card`,
    ``StaffWebhookServer._format_new_order_message``, and
    ``OrdersPoolHandler.view_order_details`` — all three used to render the
    legacy `time_slot` string raw and unlocalized, which is exactly the
    English-leak class this project keeps rediscovering (see
    `has_cash_due`'s docstring for the same failure mode in the money block).

    MUST branch on `kind`, never on the backend's English `label` — `label`
    is a log/fallback string, and shipping it here is how English leaks into
    a driver's Uzbek or Russian card. Returns `''` for an `anytime` window
    (no line at all) and for a payload without a `delivery_window`.
    """
    window = order.get('delivery_window') or {}
    window_kind = window.get('kind')
    if not window_kind or window_kind == 'anytime':
        return ''

    if window_kind == 'until':
        window_time = window.get('end')
    elif window_kind == 'between':
        window_time = f"{window.get('start')}-{window.get('end')}"
    else:
        window_time = window.get('start')

    return f"🕐 {i18n.get(f'staff.delivery.window.{window_kind}', language, time=window_time)}"


# The accept refusals the backend publishes per driver (`DeliveryAssignmentService.accept_block`: `accept_block_code` on
# a pool row, `accept_block_codes` on the new-order push) that take Accept away, each with the line saying why (button
# audit B-14, B-16). Any other code, or none, keeps Accept: the accept endpoint still answers it. BOTTLE_SESSION_REQUIRED's
# line is chosen by `format_accept_block_line` from the remedies drawn under it.
ACCEPT_BLOCK_LINE_KEYS = {
    'BOTTLE_SESSION_REQUIRED': 'staff.delivery.push_needs_trip',
    'STAFF_DRIVER_COD_BLOCKED': 'staff.error.api.driver_cod_blocked',
}


def format_accept_block_line(
    accept_block_code: Optional[str], language: str, *, joinable: bool = True, pool: bool = False,
) -> Optional[str]:
    """Why this driver gets no Accept (`ACCEPT_BLOCK_LINE_KEYS`), or None when Accept stays.

    The trip line names only the remedies drawn under it: "open or join" while 🤝 Join is drawn (`joinable`, B-18),
    else "open"; and `pool` (the 📦 New orders header, above every card) speaks of the pool's orders, not "this
    order"."""
    if accept_block_code == 'BOTTLE_SESSION_REQUIRED':
        if pool:
            text = (
                i18n.get('staff.delivery.pool_needs_trip', language) if joinable
                else i18n.get('staff.delivery.pool_needs_trip_open', language)
            )
        else:
            text = (
                i18n.get('staff.delivery.push_needs_trip', language) if joinable
                else i18n.get('staff.delivery.push_needs_trip_open', language)
            )
        return f"⚠️ {text}"
    key = ACCEPT_BLOCK_LINE_KEYS.get(accept_block_code) if accept_block_code else None
    return f"⚠️ {i18n.get(key, language)}" if key else None


def format_order_card(order: Dict[str, Any], language: str) -> str:
    """
    Format order details as a compact card for Telegram message.
    Used in order pool, active deliveries, and history.
    """
    number = order.get('order_number') or i18n.get('staff.common.not_available', language)
    customer_name = _escape(order.get('customer_name', ''))
    customer_phone = _escape(order.get('customer_phone', ''))
    district = _escape(order.get('district', ''))
    address = _escape(order.get('address', ''))
    window_line = format_delivery_window_line(order, language)
    total = format_currency(order.get('total_amount'), language=language)
    payment = order.get('payment_method', '')
    item_count = order.get('item_count', 0)
    delivery_notes = _escape(order.get('delivery_notes', ''))

    lines = [
        f"📦 <b>#{number}</b>",
    ]

    if customer_name:
        lines.append(f"👤 {customer_name}")
    if customer_phone:
        lines.append(f"📞 {customer_phone}")
    if district:
        lines.append(f"📍 {district}")
    if address:
        lines.append(f"    {address}")
    if window_line:
        lines.append(window_line)

    payment_label = i18n.get(f'staff.delivery.payment.{payment}', language) if payment else ''
    if payment_label:
        lines.append(f"💰 {total} ({payment_label})")
    else:
        lines.append(f"💰 {total}")
    lines.extend(format_money_block(order, language, include_place_lines=True))
    # A one-product order names it ("19 litrlik suv ×2"); a count says nothing more.
    item_labels = format_delivery_item_labels(order)
    if len(item_labels) == 1 and item_count <= 1:
        lines.append(f"📝 {item_labels[0]}")
    else:
        lines.append(f"📝 {item_count} {i18n.get('staff.items', language)}")

    if delivery_notes:
        lines.append(f"💬 {delivery_notes}")

    return '\n'.join(lines)


def format_delivery_item_labels(delivery: Dict[str, Any]) -> List[str]:
    """`["19 litrlik suv ×3", "Stakan ×1"]` — the ONE rule for how an order
    line reads on a driver's screen.

    Two surfaces render these: the compact order card (one label per line,
    :func:`format_active_delivery_summary`) and the route card's all-stops
    list (comma-joined onto a single line). Both needed to agree on which
    payload field holds the name (`product_name`, or `name` on the cached
    `current_delivery` snapshot), that a nameless line is dropped rather
    than shown as a bare quantity, and that the quantity goes through
    :func:`format_quantity` — `int()` would truncate a 1.5-unit line to 1.
    Written out twice those rules drift silently, so they live here.

    Labels come back HTML-escaped, ready to drop into a Telegram
    HTML-parse-mode message.
    """
    labels = []
    for item in delivery.get('items') or []:
        name = escape_html(item.get('product_name') or item.get('name') or '')
        if not name:
            continue
        labels.append(f"{name} ×{format_quantity(item.get('quantity', 1))}")
    return labels


def format_active_delivery_summary(
    delivery: Dict[str, Any],
    language: str,
    *,
    include_money: bool = True,
    position: Optional[int] = None,
) -> str:
    """Compact order card shared by the active-delivery list, detail view, and
    the status-change confirm/updated briefs.

    Field order: order# — status, customer name, phone, address (+instructions),
    items, then (when include_money) the money block; optional delivery notes
    trail on every surface. Missing fields are skipped, so the same function
    renders a full card or a partial `current_delivery` snapshot without error.

    Args:
        delivery: delivery/order dict (from get_active_deliveries or the cached
            current_delivery snapshot).
        language: UI language code.
        include_money: when False, omit the total/collected/to-collect block
            (the status-change brief).
        position: optional 0-based route position; when an int, prefixes the
            header with "{position+1}. " (list view only).
    """
    lines = []

    order_num = escape_html(
        delivery.get('order_number') or i18n.get('staff.common.not_available', language)
    )
    status_text = format_delivery_status(delivery.get('status', ''), language)
    position_prefix = f"{position + 1}. " if isinstance(position, int) else ""
    lines.append(f"🚚 <b>{position_prefix}#{order_num}</b> — {status_text}")

    customer_name = escape_html(delivery.get('customer_name', ''))
    if customer_name:
        lines.append(f"👤 {customer_name}")
    customer_phone = escape_html(delivery.get('customer_phone', ''))
    if customer_phone:
        lines.append(f"📞 {customer_phone}")

    district = escape_html(delivery.get('district', ''))
    if district:
        lines.append(f"📍 {district}")
    address = escape_html(delivery.get('address', ''))
    if address:
        lines.append(f"    {address}")
    # Structured door details from the customer bot. Most addresses carry
    # neither, so both collapse into ONE line that is omitted entirely when
    # empty — drivers read this card on a phone.
    door_parts = []
    apartment = escape_html(delivery.get('apartment_number', ''))
    if apartment:
        door_parts.append(f"{i18n.get('staff.delivery.apartment_label', language)} {apartment}")
    floor = escape_html(delivery.get('floor_number', ''))
    if floor:
        door_parts.append(f"{i18n.get('staff.delivery.floor_label', language)} {floor}")
    if door_parts:
        lines.append(f"    🏢 {', '.join(door_parts)}")

    instructions = escape_html(delivery.get('delivery_instructions', ''))
    if instructions:
        lines.append(f"    📝 {instructions}")

    for label in format_delivery_item_labels(delivery):
        lines.append(f"📦 {label}")

    if include_money:
        total = format_currency(delivery.get('total_amount'), language=language)
        payment = delivery.get('payment_method', '')
        payment_label = (
            i18n.get(f'staff.delivery.payment.{payment}', language) if payment else ''
        )
        total_line = f"💰 {i18n.get('staff.delivery.total_label', language)}: {total}"
        if payment_label:
            total_line += f" ({payment_label})"
        lines.append(total_line)

        # One money block for every rail (plan 2026-08-08-open-receivable-ssot).
        # There used to be three arms — cash / unsettled-electronic / nothing —
        # and a part-paid card order fell into the third and was told
        # "To collect now: 0 (no cash)" over a real debt. `payment == 'cash'` is
        # retained so a fully-paid COD order still shows its paid and
        # to-collect lines, which drivers rely on.
        if has_cash_due(delivery) or payment == 'cash':
            lines.extend(format_paid_and_due_lines(delivery, language))
        else:
            lines.append(
                f"💵 {i18n.get('staff.delivery.cash_to_collect_now', language)}: "
                f"{format_currency(0, language=language)} "
                f"({i18n.get('staff.delivery.no_cash_note', language)})"
            )
        lines.extend(format_prior_debt_lines(delivery, language))

    notes = escape_html(delivery.get('delivery_notes', ''))
    if notes:
        lines.append(f"💬 {notes}")

    return '\n'.join(lines)


def format_delivery_status(status: str, language: str) -> str:
    """Format delivery status with emoji"""
    status_map = {
        'assigned': ('📋', 'staff.delivery.status.assigned'),
        'picked_up': ('📦', 'staff.delivery.status.picked_up'),
        'in_transit': ('🚚', 'staff.delivery.status.in_transit'),
        'arrived': ('📍', 'staff.delivery.status.arrived'),
        'delivered': ('✅', 'staff.delivery.status.delivered'),
        'failed': ('❌', 'staff.delivery.status.failed'),
    }

    emoji, key = status_map.get(status, ('❓', f'staff.delivery.status.{status}'))
    return f"{emoji} {i18n.get(key, language)}"


def format_fail_reason(reason: str, language: str) -> str:
    """A failure reason in the reader's language (F9).

    One wording for the operator's failed-deliveries list and the failure
    alert, so both name a reason the same way. The backend accepts only
    the codes `_REASON_KEYS` covers. A row written before that check is
    shown as it was stored.
    """
    key = _REASON_KEYS.get(reason)
    if key is not None:
        return i18n.get(key, language)
    return escape_html(reason)


def format_delivery_stats(stats: Dict[str, Any], language: str) -> str:
    """Format delivery performance stats"""
    def _to_float(value: Any, default: float = 0.0) -> float:
        try:
            if value is None:
                return default
            return float(value)
        except (TypeError, ValueError):
            return default

    total = int(_to_float(stats.get('total_deliveries', 0), 0))
    completed = int(_to_float(stats.get('completed_deliveries', stats.get('delivered', 0)), 0))
    failed = int(_to_float(stats.get('failed_deliveries', stats.get('failed', 0)), 0))
    avg_time_val = stats.get('avg_delivery_time_minutes')
    avg_time = _to_float(avg_time_val, 0.0)
    rating = _to_float(stats.get('avg_rating', 0), 0.0)
    cash_collected = format_currency(stats.get('total_cash_collected', 0), language=language)

    lines = [
        f"📊 <b>{i18n.get('staff.stats.title', language)}</b>",
        "",
        f"📦 {i18n.get('staff.stats.total', language)}: {total}",
        f"✅ {i18n.get('staff.stats.completed', language)}: {completed}",
        f"❌ {i18n.get('staff.stats.failed', language)}: {failed}",
        f"⏱ {i18n.get('staff.stats.avg_time', language)}: {avg_time:.0f} {i18n.get('staff.unit.minutes', language)}",
    ]

    if rating > 0:
        lines.append(f"⭐ {i18n.get('staff.stats.rating', language)}: {rating:.1f}/5")

    lines.append(f"💵 {i18n.get('staff.stats.cash', language)}: {cash_collected}")

    return '\n'.join(lines)


def format_local_time(dt: Optional[datetime] = None, with_seconds: bool = False) -> str:
    """HH:MM (or HH:MM:SS) in the business display timezone (Asia/Tashkent).

    The route card stamps this so freshness is visible without being
    announced (route-UX spec §6.3).

    `with_seconds` exists for DRIVER-TAP renders only (tap-feedback spec
    §4.2). A minute-granular stamp is byte-identical for a full minute, so
    every repeat tap hashed to the same render signature and
    `render_route_card` returned early having made no Telegram call at all
    -- the bot looked frozen. Seconds make a tap's edit genuinely different
    content. The default stays False so every existing caller is
    byte-identical, and in particular so the WEBHOOK path keeps its
    signature idempotence: duplicate silent pushes must remain free.
    """
    from zoneinfo import ZoneInfo

    from shared.constants import DISPLAY_TIMEZONE

    from datetime import timezone as _tz
    moment = dt or datetime.now(_tz.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_tz.utc)
    fmt = "%H:%M:%S" if with_seconds else "%H:%M"
    return moment.astimezone(ZoneInfo(DISPLAY_TIMEZONE)).strftime(fmt)


def format_local_date(value: Any, fmt: str = '%d.%m.%Y') -> str:
    """A backend date/datetime rendered in the business display timezone, or ''.

    The sibling of :func:`format_local_time`, and for the same reason: the
    backend answers in UTC (`_iso(...)` in
    ``business_app/serializers/sales_serializers.py``) and the reader is
    standing in Tashkent. A visit closed at 00:30 local is stamped 19:30Z the
    day before, so a date sliced off the ISO string — or formatted without
    converting — is wrong for every evening of every day.

    Accepts the three shapes the sales payloads actually carry: a tz-aware
    datetime string, a bare ``YYYY-MM-DD`` (a ``Date`` column such as
    ``agent_next_visit_at``), and a real ``date``/``datetime`` object. A naive
    datetime is read as UTC, matching every other timestamp this bot receives.

    Returns ``''`` for None and for anything unparseable, so the caller gates
    its whole line on the result instead of guarding the parse itself.
    """
    from datetime import date as _date, timezone as _tz
    from zoneinfo import ZoneInfo

    from shared.constants import DISPLAY_TIMEZONE

    if value is None or value == '':
        return ''

    moment = value
    if isinstance(moment, str):
        try:
            # A bare `YYYY-MM-DD` is parsed as a DATE first. Read as a datetime it
            # becomes midnight UTC and is then converted, which moves it to the day
            # before under any display timezone behind UTC -- correct today only
            # because Tashkent is ahead of it.
            moment = (
                _date.fromisoformat(moment)
                if 'T' not in moment and ' ' not in moment
                else datetime.fromisoformat(moment)
            )
        except ValueError:
            return ''
    # `datetime` subclasses `date`, so it must be tested first or every
    # timestamp would take the naive branch and skip the conversion.
    if isinstance(moment, datetime):
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=_tz.utc)
        return moment.astimezone(ZoneInfo(DISPLAY_TIMEZONE)).strftime(fmt)
    if isinstance(moment, _date):
        return moment.strftime(fmt)
    return ''


# ---- Sales-agent pay (compensation spec §7.2, §7.5) ---------------------------------------
#
# One home for how pay money reads, shared by the My earnings screens and the two pay pushes,
# so a figure cannot look one way on the summary and another in the push that links to it.
# Every figure is the backend's: nothing below adds one or compares it against a rule. Pay
# amounts arrive whole; a tier's net is order money and prints to the whole UZS, as every sum here.

# U+2212, the true minus. A hyphen-minus in front of a grouped figure reads as a dash.
MINUS_SIGN = '−'


def signed_currency(value, language: str) -> str:
    """`+` or `−` (U+2212), then `format_currency` of the absolute amount.

    For money whose sign is the news: a correction from an earlier month, a bonus, an
    adjustment, a carried shortfall. Zero reads `+0`.
    """
    amount = float(value or 0)
    sign = MINUS_SIGN if amount < 0 else '+'
    return f"{sign}{format_currency(abs(amount), language=language)}"


def signed_deduction(amount, language: str) -> str:
    """A deduction the backend publishes as a positive amount (a penalty), with its minus."""
    return signed_currency(-float(amount or 0), language)


def format_pay_amount(value, language: str) -> str:
    """A figure that is normally positive (base, commission, variable, total): plain, or
    through `signed_currency` once it is below zero. Nothing below the paid total is floored
    (C1), so a negative variable pay is printed with its minus, never hidden."""
    if value is not None and float(value) < 0:
        return signed_currency(value, language)
    return format_currency(value, language=language)


def format_pay_month(month: Optional[str]) -> str:
    """A pay month as the wire carries it ("2026-10") as the agent reads it ("10.2026").

    Through `format_local_date`, the date SSOT: the first of the month is a bare date, so no
    timezone can move it. '' for a missing month, so the caller gates its line on the result.
    """
    if not month:
        return ''
    return format_local_date(f"{month}-01", '%m.%Y')


def format_pay_status(status, language: str) -> str:
    """A pay month's published status in the agent's words ("Under review", "Paid"); '' for a
    value the family lacks. One reading for the My earnings screens and their buttons."""
    if status not in SALES_PAY_PERIOD_STATUSES:
        return ''
    return i18n.get(f'staff.sales.earnings.status.{status}', language)


def format_pay_carry_in(carry_in: Optional[Dict[str, Any]], language: str) -> Optional[str]:
    """The carried-in row, labelled by its published `source`, or None when nothing came in.

    `owed` is a balance the agent owed after leaving, netted here (I-28); anything else is
    last month's shortfall carried forward (C1). Which one it is was decided by the backend's
    `carry_in_view` and is never re-derived from amounts here.
    """
    carry_in = carry_in or {}
    amount = carry_in.get('amount')
    if amount is None or float(amount) >= 0:
        return None
    month = format_pay_month(carry_in.get('from_month'))
    if carry_in.get('source') == 'owed':
        label = i18n.get('staff.sales.earnings.owed_in', language, month=month)
    else:
        label = i18n.get('staff.sales.earnings.carry_in', language, month=month)
    return f"{label}: {signed_currency(amount, language)}"


def format_pay_balance_note(carry_out, owed, language: str) -> Optional[str]:
    """The sentence under a total that a paid 0 would otherwise hide, or None.

    A negative `carry_out` is a shortfall approval moves into next month; a positive `owed`
    is one the agent owes because employment does not continue (C1, I-26). The backend never
    publishes both; `{amount}` is the absolute value, as the copy reads.
    """
    if carry_out is not None and float(carry_out) < 0:
        return i18n.get(
            'staff.sales.earnings.carry_note', language,
            amount=format_currency(abs(float(carry_out)), language=language),
        )
    if owed is not None and float(owed) > 0:
        return i18n.get(
            'staff.sales.earnings.owed_note', language,
            amount=format_currency(owed, language=language),
        )
    return None


def format_pay_product_name(names: Optional[Dict[str, Any]], language: str) -> str:
    """A product's published name (`product_name {en, uz, ru}`) in the agent's language, else
    English, escaped for the HTML message (§7.2). The one reading of it for the tier rows, the
    late rows and the credited-order units."""
    names = names or {}
    return escape_html(names.get(language) or names.get('en'))


def _tier_range(tier: Dict[str, Any]) -> str:
    """"501–1,000", or "1,001+" for the open-ended top tier: built from the published bounds,
    the one string §5.1 leaves to the clients. The `–` and the `+` are glyphs (§8.5)."""
    start = format_number(tier.get('from_unit'))
    end = tier.get('to_unit')
    return f"{start}+" if end is None else f"{start}–{format_number(end)}"


def _tier_rate(mode: Optional[str], value, language: str) -> str:
    """A next tier's rate in words: "2,000 UZS per unit", or "2.5%" (the published value)."""
    if mode == 'percent':
        return f"{format_quantity(value)}%"
    return i18n.get('staff.sales.earnings.per_unit', language, amount=format_currency(value, language=language))


def format_pay_tiers(product: Dict[str, Any], language: str, *, with_next: bool) -> List[str]:
    """One product's commission as the summary and the approval push print it (§7.2, §7.5):

        "   19L: 700 units · 800,000 UZS"
        "      501–1,000: 200 × 1,500 = 300,000"       (a per-unit tier)
        "      1+: 2% of 12,500,000 = 250,000"          (a percent tier)
        "      🎯 next tier from unit 1,001 (2,000 UZS per unit): 301 more units"

    One row per published tier, all of which hold units. A tier whose `amount` differs from its
    `amount_full` holds an order paid on less money (D-Q3), so the row keeps "units × rate =
    amount_full" true and adds what it counted (V5-B10). The 🎯 row is drawn only `with_next`
    and only when the backend published a next tier (an open estimate's, §5.2). Every figure is
    a field; the range string is the one thing built here. The first row is always the product
    line, which is all a card short of room keeps (§7.2 "Length").
    """
    name = format_pay_product_name(product.get('product_name'), language)
    units = i18n.get('staff.sales.earnings.units', language, count=format_number(product.get('units')))
    lines = [f"   {name}: {units} · {format_currency(product.get('total'), language=language)}"]
    for tier in product.get('tiers') or []:
        if tier.get('mode') == 'percent':
            rate = i18n.get('staff.sales.earnings.tier_percent', language,
                            value=format_quantity(tier.get('value')), net=format_number(tier.get('net')))
        else:
            rate = f"{format_number(tier.get('units'))} × {format_number(tier.get('value'))}"
        line = f"      {_tier_range(tier)}: {rate} = {format_number(tier.get('amount_full'))}"
        if tier.get('amount') != tier.get('amount_full'):
            counted = i18n.get('staff.sales.earnings.tier_scaled', language, amount=format_number(tier.get('amount')))
            line = f"{line} · {counted}"
        lines.append(line)
    next_tier = product.get('next_tier') if with_next else None
    if next_tier:
        hint = i18n.get('staff.sales.earnings.next_tier', language,
                        from_unit=format_number(next_tier.get('from_unit')),
                        rate=_tier_rate(next_tier.get('mode'), next_tier.get('value'), language),
                        count=format_number(next_tier.get('units_to_go')))
        lines.append(f"      🎯 {hint}")
    return lines


def format_user_card(user: Dict[str, Any], language: str) -> str:
    """Format user details card (for operator)"""
    name = _escape(f"{user.get('first_name', '')} {user.get('last_name', '')}".strip())
    if not name:
        name = i18n.get('staff.common.not_available', language)
    phone = _escape(user.get('phone', ''))
    address_count = user.get('address_count', 0)
    order_count = user.get('order_count', 0)

    lines = [
        f"👤 <b>{name}</b>",
        f"📞 {phone}",
        f"📍 {address_count} {i18n.get('staff.addresses', language)}",
        f"📦 {order_count} {i18n.get('staff.orders', language)}",
    ]

    return '\n'.join(lines)
