"""The admin summary of the unfinished sign-up / address / checkout reminders (spec §11, contract C-9).

Two sets of figures, `live` (real sends) and `dry_run` (simulated; nothing was sent), each all-time:
what is open, what was sent, how many reminded customers had an order delivered within seven days
(against the holdout), the blocks that followed a send, the stop / help taps and the reasons customers gave.
Read-only: one aggregate query per figure family; the recovered and block figures then fold their
fetched rows in Python (one pass per figure, no query per row).
"""

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Dict, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from business_app import db
from business_app.models.customer_nudge import NUDGE_KINDS, ONBOARDING_STEPS, CustomerNudge
from business_app.models.order import Order, OrderStatus, OrderStatusHistory
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.models.user import User
from business_app.services.reorder_reminders.block_metric import blocks_after_reminder
from business_app.services.reorder_reminders.facts import customer_key_sql
from business_app.utils.timezone_utils import ensure_utc, get_utc_now
from shared.constants import NUDGE_REASON_CODES

# The kinds whose episodes are measured by an order (the others end at a step, not a purchase).
RECOVERED_KINDS = ("address", "cart")
RECOVERY_WINDOW = timedelta(days=7)
_KEY_CHUNK = 500

# The send event of each mode: a dry run records a simulation, never a send.
_SEND_EVENT = {False: "reminder_sent", True: "reminder_simulated"}


def _empty_set() -> dict:
    return {
        "open": {kind: {step: 0 for step in ONBOARDING_STEPS} for kind in NUDGE_KINDS},
        "sent": {kind: 0 for kind in NUDGE_KINDS},
        "recovered_7d": {
            kind: {"treated": 0, "treated_episodes": 0, "holdout": 0, "holdout_episodes": 0} for kind in RECOVERED_KINDS
        },
        "blocks_72h": 0,
        "stop_taps": 0,
        "help_requests": 0,
        "reasons": {code: 0 for code in NUDGE_REASON_CODES},
    }


def _mode(is_dry_run: bool) -> str:
    return "dry_run" if is_dry_run else "live"


def _fill_open(sets: Dict[str, dict]) -> None:
    rows = db.session.execute(
        select(CustomerNudge.is_dry_run, CustomerNudge.kind, CustomerNudge.step, func.count())
        .where(CustomerNudge.status == "open")
        .group_by(CustomerNudge.is_dry_run, CustomerNudge.kind, CustomerNudge.step)
    )
    for is_dry_run, kind, step, n in rows:
        sets[_mode(is_dry_run)]["open"][kind][step] = n


def _fill_sent(sets: Dict[str, dict]) -> None:
    event = ReorderReminderEvent
    for is_dry_run, send_kind in _SEND_EVENT.items():
        rows = db.session.execute(
            select(CustomerNudge.kind, func.count(event.id))
            .join(CustomerNudge, CustomerNudge.id == event.nudge_id)
            .where(event.kind == send_kind, CustomerNudge.is_dry_run == is_dry_run)
            .group_by(CustomerNudge.kind)
        )
        for kind, n in rows:
            sets[_mode(is_dry_run)]["sent"][kind] = n


def _delivered_instants_by_key(keys: set) -> Dict[str, list]:
    """Each customer key's DELIVERED instants (UTC) across every account of its cluster."""
    buyer = aliased(User)
    key = customer_key_sql(buyer)
    delivered: Dict[str, list] = defaultdict(list)
    ordered = sorted(keys)
    for start in range(0, len(ordered), _KEY_CHUNK):
        rows = db.session.execute(
            select(key, OrderStatusHistory.changed_at)
            .select_from(OrderStatusHistory)
            .join(Order, Order.id == OrderStatusHistory.order_id)
            .join(buyer, buyer.id == Order.user_id)
            .where(OrderStatusHistory.new_status == OrderStatus.DELIVERED, key.in_(ordered[start : start + _KEY_CHUNK]))
        )
        for customer, changed_at in rows:
            delivered[customer].append(ensure_utc(changed_at))
    return delivered


def _fill_recovered(sets: Dict[str, dict], now: datetime) -> None:
    """Matured episodes (older than the window) split by holdout; an episode is recovered when a delivered
    order of its customer's cluster landed within the window after the episode opened."""
    member = aliased(User)
    episodes = db.session.execute(
        select(
            CustomerNudge.is_dry_run,
            CustomerNudge.kind,
            CustomerNudge.holdout,
            CustomerNudge.created_at,
            customer_key_sql(member),
        )
        .join(member, member.id == CustomerNudge.user_id)
        .where(CustomerNudge.kind.in_(RECOVERED_KINDS))
    ).all()
    matured = [row for row in episodes if ensure_utc(row.created_at) <= now - RECOVERY_WINDOW]
    delivered = _delivered_instants_by_key({row[4] for row in matured})
    for is_dry_run, kind, holdout, created_at, customer in matured:
        opened = ensure_utc(created_at)
        side = "holdout" if holdout else "treated"
        figures = sets[_mode(is_dry_run)]["recovered_7d"][kind]
        figures[f"{side}_episodes"] += 1
        if any(opened <= at <= opened + RECOVERY_WINDOW for at in delivered[customer]):
            figures[side] += 1


def _fill_blocks(sets: Dict[str, dict]) -> None:
    """Blocks within 72 h after a nudge send (or simulated send) to the same user: the lapsed summary's own rule
    (`block_metric.blocks_after_reminder`), over all time."""
    for is_dry_run, send_kind in _SEND_EVENT.items():
        sets[_mode(is_dry_run)]["blocks_72h"] = blocks_after_reminder(
            sent_kind=send_kind, is_dry_run=is_dry_run, reminder_of=ReorderReminderEvent.nudge_id
        )


def _fill_taps(sets: Dict[str, dict]) -> None:
    event = ReorderReminderEvent
    rows = db.session.execute(
        select(event.is_dry_run, event.kind, event.detail, func.count())
        .where(
            event.kind.in_(("stop", "help_requested", "reason_given")),
            # A stop is a nudge's only when it was linked to one: the lapsed-customer stops share the kind.
            (event.kind != "stop") | (event.nudge_id.isnot(None)),
        )
        .group_by(event.is_dry_run, event.kind, event.detail)
    )
    for is_dry_run, kind, detail, n in rows:
        figures = sets[_mode(is_dry_run)]
        if kind == "stop":
            figures["stop_taps"] += n
        elif kind == "help_requested":
            figures["help_requests"] += n
        elif detail in figures["reasons"]:
            figures["reasons"][detail] += n


def onboarding_reminders_summary(now: Optional[datetime] = None) -> dict:
    """The C-9 admin payload: `{"live": S, "dry_run": S}`."""
    now = now or get_utc_now()
    sets = {"live": _empty_set(), "dry_run": _empty_set()}
    _fill_open(sets)
    _fill_sent(sets)
    _fill_recovered(sets, now)
    _fill_blocks(sets)
    _fill_taps(sets)
    return sets
