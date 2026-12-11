"""Builders for the unfinished sign-up / address / checkout reminder suites (plan 2026-12-10, Phase 3 onwards).

THE builders module of the nudge build: the nudge row, its events, a cart with lines and a waiting Support
conversation are made here, and later tasks extend this module rather than copy a builder into a test file.
It reuses `reorder_reminder_builders` for customers, links, addresses, orders and subscriptions.

As there, every instant is WRITTEN in UTC (`_utc`), the form the real writers store: SQLite drops the offset and
hands the column back naive, which every reader takes as UTC (`ensure_utc`).
"""

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import pytest

from business_app.models.cart import Cart, CartItem
from business_app.models.customer_nudge import CustomerNudge
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.models.support import SupportConversation, SupportConversationStatus, SupportMessageDirection
from business_app.models.user import User
from business_app.services.onboarding_reminders.eligibility import KIND_STEP
from business_app.services.reorder_reminders.events import record_event_at
from business_app.utils.timezone_utils import ensure_utc
from tests.integration.reorder_reminder_builders import TASHKENT, _utc, make_pump

# Friday 11 December 2026, 11:00 local: inside the 09:00-18:00 outbound window.
NOW = datetime(2026, 12, 11, 11, 0, tzinfo=TASHKENT)

# What the admin page's Vitest renders: the summary of `summary_scenario`, written by the summary API test.
SUMMARY_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "admin_onboarding_reminders" / "summary.json"

# The onboarding step each kind is stuck at (the row's `step` column): the backend kinds' from the engine's own
# map, plus the two bot-ladder kinds.
_STEP_BY_KIND = {**KIND_STEP, "registration": "phone", "address_form": "address"}


def make_nudge(
    db,
    user: User,
    kind: str,
    *,
    status: str = "open",
    touches_sent: int = 0,
    is_dry_run: bool = False,
    holdout: bool = False,
    anchor_at: Optional[datetime] = None,
    next_due_at: Optional[datetime] = None,
    last_activity_at: Optional[datetime] = None,
    close_reason: Optional[str] = None,
    closed_at: Optional[datetime] = None,
    created_at: Optional[datetime] = None,
) -> CustomerNudge:
    """One nudge row of `user` in `kind`, as its writer leaves it. The anchor defaults to 30 hours before `NOW`
    and `created_at` to the anchor. A closed row gets `closed_at` (default anchor + 1 h) and `close_reason`
    (default "expired"), so `ck_customer_nudges_closed` holds. Commits."""
    anchor = anchor_at or NOW - timedelta(hours=30)
    closed = status == "closed"
    row = CustomerNudge(
        user_id=user.id,
        kind=kind,
        anchor_at=_utc(anchor),
        step=_STEP_BY_KIND[kind],
        touches_sent=touches_sent,
        next_due_at=_utc(next_due_at),
        status=status,
        close_reason=(close_reason or "expired") if closed else close_reason,
        is_dry_run=is_dry_run,
        holdout=holdout,
        last_activity_at=_utc(last_activity_at),
        closed_at=_utc(closed_at or anchor + timedelta(hours=1)) if closed else _utc(closed_at),
        created_at=_utc(created_at or anchor),
    )
    db.session.add(row)
    db.session.commit()
    return row


def sent_event(
    db, user: User, when: datetime, *, nudge=None, episode=None, kind: str = "reminder_sent", step: int = 1
) -> ReorderReminderEvent:
    """A reminder event at `when` on `user`, through `record_event_at` (the one writer), channel telegram.
    It takes its parent's mode (a dry-run nudge gives a dry-run event). Commits."""
    event = record_event_at(
        _utc(when), user_id=user.id, kind=kind, nudge=nudge, episode=episode, step=step, channel="telegram"
    )
    db.session.commit()
    return event


def blocked_event(db, user: User, when: datetime) -> ReorderReminderEvent:
    """The customer blocked the bot at `when`, through the one writer (`TelegramReachabilityService.mark_blocked`,
    which puts the instant in the payload the block figures read); reported at the same instant. Commits."""
    from business_app.services.telegram_reachability_service import TelegramReachabilityService

    assert TelegramReachabilityService.mark_blocked(user, source="my_chat_member", at=_utc(when))
    event = ReorderReminderEvent.query.filter_by(user_id=user.id, kind="blocked").order_by(ReorderReminderEvent.id.desc()).first()
    event.created_at = _utc(when)
    db.session.commit()
    return event


def cart_lines(db, user: User, *, at: datetime, quantity: int = 2) -> Cart:
    """One line of a new pump product in `user`'s cart, the cart's last activity stamped at `at` explicitly
    (the stamp `CartService._touch` leaves). Commits."""
    product = make_pump(db)
    cart = Cart.query.filter_by(user_id=user.id).first()
    if cart is None:
        cart = Cart(user_id=user.id)
        db.session.add(cart)
        db.session.flush()
    db.session.add(CartItem(cart_id=cart.id, product_id=product.id, quantity=quantity))
    cart.updated_at = _utc(at)
    db.session.commit()
    return cart


def support_waiting(db, user: User, *, at: datetime) -> SupportConversation:
    """The conversation the Support inbox leaves after a customer message: OPEN, the customer wrote last."""
    conversation = SupportConversation(
        user_id=user.id,
        status=SupportConversationStatus.OPEN,
        last_message_at=_utc(at),
        last_message_preview="Hello?",
        last_message_direction=SupportMessageDirection.INBOUND,
    )
    db.session.add(conversation)
    db.session.commit()
    return conversation


def nudge_state(row: CustomerNudge) -> Tuple[str, Optional[str], Optional[datetime]]:
    """`(status, close_reason, closed_at as UTC)` of the row, re-read from the database."""
    fresh = CustomerNudge.query.filter_by(id=row.id).populate_existing().one()
    return fresh.status, fresh.close_reason, ensure_utc(fresh.closed_at) if fresh.closed_at else None


def nudge_events(row: CustomerNudge) -> List[ReorderReminderEvent]:
    """The row's events, oldest first."""
    return (
        ReorderReminderEvent.query.filter(ReorderReminderEvent.nudge_id == row.id)
        .order_by(ReorderReminderEvent.created_at, ReorderReminderEvent.id)
        .all()
    )


def event_tuples(row: CustomerNudge) -> List[Tuple[str, Optional[str], Optional[int], Optional[str]]]:
    """`(kind, detail, step, channel)` of `nudge_events(row)`."""
    return [(e.kind, e.detail, e.step, e.channel) for e in nudge_events(row)]


LADDER_URL = "/api/v1/bot/reminder-ladder"


def signed_post(app, client, body, url: str = LADDER_URL):
    """POST `body` the way the bot does: the HMAC over the exact bytes, in `X-Bot-Webhook-Signature`."""
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    signature = hmac.new(app.config["BOT_WEBHOOK_SECRET"].encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return client.post(url, data=raw, headers={"Content-Type": "application/json", "X-Bot-Webhook-Signature": signature})


def ok_data(response) -> dict:
    """The `data` of a 200 success envelope."""
    assert response.status_code == 200, response.get_data(as_text=True)
    body = response.get_json()
    assert body["success"] is True
    return body["data"]


@pytest.fixture(name="nudge_clock")
def nudge_clock_fixture(monkeypatch) -> Callable[[datetime], datetime]:
    """`nudge_clock(when)` freezes the wall clock the ladder reports, the nudge taps and the reorder-reminder
    actions read (`get_utc_now` in each) and returns `when` as UTC. A test module imports `nudge_clock_fixture` to use it."""
    from business_app.services.onboarding_reminders import ladder_reports, taps
    from business_app.services.reorder_reminders import actions

    def freeze(when: datetime) -> datetime:
        frozen = when.astimezone(timezone.utc)
        for module in (ladder_reports, taps, actions):
            monkeypatch.setattr(module, "get_utc_now", lambda: frozen)
        return frozen

    return freeze


def summary_scenario(db) -> dict:
    """The admin summary's seeded day (NOW): a live address row open, a live cart row ordered 3 days after its
    reminder, a holdout cart row with no order, a dry-run address row with a simulated reminder, one `price`
    reason, one stop tap, one block 10 h after a send, and one help request. Episodes are 8 days old except the
    live address row (1 day). Returns the users and rows by name."""
    from tests.integration.reorder_reminder_builders import delivered_order, make_customer

    old = NOW - timedelta(days=8)
    users = {name: make_customer(db, telegram=True) for name in ("addr", "cart", "holdout", "dry")}
    rows = {
        "addr": make_nudge(db, users["addr"], "address", anchor_at=NOW - timedelta(days=1)),
        "cart": make_nudge(db, users["cart"], "cart", status="closed", close_reason="ordered", touches_sent=1, anchor_at=old),
        "holdout": make_nudge(db, users["holdout"], "cart", status="closed", close_reason="expired", holdout=True, anchor_at=old),
        "dry": make_nudge(db, users["dry"], "address", is_dry_run=True, touches_sent=1, anchor_at=old),
    }
    send = sent_event(db, users["cart"], old + timedelta(days=1), nudge=rows["cart"])
    sent_event(db, users["dry"], old + timedelta(days=1), nudge=rows["dry"], kind="reminder_simulated")
    delivered_order(db, users["cart"], old + timedelta(days=3))
    sent_event(db, users["cart"], old + timedelta(days=1, hours=1), nudge=rows["cart"], kind="reason_given").detail = "price"
    sent_event(db, users["addr"], NOW - timedelta(hours=2), nudge=rows["addr"], kind="stop")
    sent_event(db, users["addr"], NOW - timedelta(hours=1), nudge=rows["addr"], kind="help_requested")
    blocked_event(db, users["cart"], send.created_at + timedelta(hours=10))
    db.session.commit()
    return {"users": users, "rows": rows}
