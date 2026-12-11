"""THE rule of the backend reminder kinds: for one person and one kind, send now, wait until X, or never because ...
(spec 2026-12-10 §6, §7.3; contract C-6).

A person is a linked-identity cluster, and every fact here is read across it. A live row is judged against live
rows and live events only: a dry run never blocks, spaces or reminds anyone for real. A dry row is judged as the
same row would be live: the backend kinds' rows and touches it reads are the dry run's own (dry rows against dry
rows), and the facts that have no dry twin (the bot ladders' rows, every real send) are read as they are; so the dry
run sizes what `on` would do, a linked person counted once. Nothing is caught: a fact that cannot be read raises to
the caller, which sends nothing this run (D19, fail closed).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, Sequence, Union

from sqlalchemy import and_, func, or_

from business_app import db
from business_app.models.cart import Cart
from business_app.models.customer_nudge import BACKEND_NUDGE_KINDS, CustomerNudge
from business_app.models.order import Order
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.models.user import User
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.customer_notices import nudge_channel
from business_app.services.onboarding_reminders.config import ACTIVE_NOW_MINUTES, SPACING_HOURS
from business_app.services.onboarding_reminders.recipients import addressee_for
from business_app.services.onboarding_service import OnboardingService
from business_app.services.reorder_reminders.facts import MemberFacts, users_with_live_subscription
from business_app.services.reorder_reminders.settings import ReorderReminderSettingsService
from business_app.utils.timezone_utils import ensure_utc, ensure_utc_or_none
from shared.business_config import ladder_open_bound_hours
from shared.enums import OrderStatus
from shared.send_windows import OUTBOUND, into_window
from shared.validators import is_deliverable_email


@dataclass(frozen=True)
class Allow:
    pass


@dataclass(frozen=True)
class Defer:
    until: datetime


@dataclass(frozen=True)
class Never:
    reason: str  # a NUDGE_CLOSE_REASONS value


Decision = Union[Allow, Defer, Never]

# The onboarding step each backend kind reminds about. The engine's kind specs and candidate filters reuse it.
KIND_STEP = {"registration_closed": "phone", "address": "address", "cart": "checkout"}


def _require_backend_kind(kind: str) -> None:
    if kind not in BACKEND_NUDGE_KINDS:
        raise ValueError(f"Not a backend reminder kind: {kind!r}")


def _rows_of(cluster_ids: Sequence[int], kind: str, dry: bool):
    """The cluster's rows of `kind` that a row in `dry`'s set is judged against: a backend kind's rows of the same
    set; a bot ladder's rows (always live, no dry twin) as they are."""
    in_dry_set = dry and kind in BACKEND_NUDGE_KINDS
    return CustomerNudge.query.filter(
        CustomerNudge.user_id.in_(list(cluster_ids)),
        CustomerNudge.kind == kind,
        CustomerNudge.is_dry_run.is_(in_dry_set),
    )


# The Never reason for a cart the recipient does not hold; `episodes.close_for_never` keys its skipped event on it.
CART_ELSEWHERE = "cart_elsewhere"


def _exists(query) -> bool:
    return db.session.query(query.exists()).scalar()


def _precedence(cluster_ids: Sequence[int], kind: str, exclude_nudge_id: Optional[int], dry: bool) -> Optional[Never]:
    """D13/D14/D23/D25: what an earlier row of the person rules out, first hit wins."""

    def rows(of_kind: str):
        return _rows_of(cluster_ids, of_kind, dry)

    def others(of_kind: str):
        query = rows(of_kind)
        return query.filter(CustomerNudge.id != exclude_nudge_id) if exclude_nudge_id is not None else query

    if kind == "registration_closed":
        if _exists(rows("registration").filter(CustomerNudge.touches_sent >= 1)):
            return Never("reminded_in_bot")
        if _exists(others("registration_closed")):
            return Never("already_reminded")
    elif kind == "address":
        if _exists(rows("address_form").filter(CustomerNudge.touches_sent >= 1)):
            return Never("reminded_in_bot")
        if _exists(others("address")):
            return Never("already_reminded")
        if _exists(rows("cart").filter(CustomerNudge.touches_sent >= 1)):
            return Never("already_reminded")
    return None


def _newest_sent_at(cluster_ids: Sequence[int], dry: bool) -> Optional[datetime]:
    """When the person was last sent any live reminder (reorder, bot ladder or backend kind), as UTC. For a dry row,
    the dry run's own simulated backend touches count as sends too."""
    sent = and_(ReorderReminderEvent.kind == "reminder_sent", ReorderReminderEvent.is_dry_run.is_(False))
    if dry:
        simulated = and_(
            ReorderReminderEvent.kind == "reminder_simulated",
            ReorderReminderEvent.is_dry_run.is_(True),
            ReorderReminderEvent.nudge_id.isnot(None),
        )
        sent = or_(sent, simulated)
    newest = (
        db.session.query(func.max(ReorderReminderEvent.created_at))
        .filter(ReorderReminderEvent.user_id.in_(list(cluster_ids)), sent)
        .scalar()
    )
    return ensure_utc_or_none(newest)


def between_kinds(
    cluster_ids: Sequence[int],
    kind: str,
    now: datetime,
    *,
    exclude_nudge_id: Optional[int] = None,
    dry: bool = False,
) -> Decision:
    """The rules between reminder kinds: the precedence of earlier rows, then D19's spacing (no reminder within
    SPACING_HOURS of any other one to the person; the wait lands inside the outbound window). `dry` judges a dry
    row (module docstring); the default judges a live one against live rows and sends only."""
    _require_backend_kind(kind)
    ruled_out = _precedence(cluster_ids, kind, exclude_nudge_id, dry)
    if ruled_out is not None:
        return ruled_out
    sent_at = _newest_sent_at(cluster_ids, dry)
    spacing = timedelta(hours=SPACING_HOURS)
    if sent_at is not None and sent_at > ensure_utc(now) - spacing:
        return Defer(into_window(OUTBOUND, sent_at + spacing))
    return Allow()


def address_form_open(cluster_ids: Sequence[int], now: datetime) -> bool:
    """The person has the bot's address form open: an open `address_form` row active within the ladder's bound."""
    since = ensure_utc(now) - timedelta(hours=ladder_open_bound_hours())
    return _exists(
        CustomerNudge.query.filter(
            CustomerNudge.user_id.in_(list(cluster_ids)),
            CustomerNudge.kind == "address_form",
            CustomerNudge.status == "open",
            CustomerNudge.last_activity_at > since,
        )
    )


def evaluate(
    user: User, kind: str, now: datetime, *, nudge: Optional[CustomerNudge] = None, dry: bool = False
) -> Decision:
    """The §7.3 rules for `user` and backend `kind` at `now`, in table order: the first that holds closes the
    episode with its reason. Then the defers: the person is in the bot right now, the bot's address form is open,
    or D19's spacing. `nudge` is the row being sent; without it (open time) the send-time rules (no channel to the
    recipient, the cart rules) are skipped, so the row opens and its first due touch closes it. The row's own
    `is_dry_run` (else `dry`, at open time) says which row set the between-kinds rules read. A Support Inbox
    conversation waiting for a staff answer is no rule here (owner decision 2026-12-11): only the question filed through
    this series' own Need help closes it (`taps.NudgeTapService.on_help_question`). Raises on any fact it cannot
    read."""
    _require_backend_kind(kind)
    if nudge is not None:
        dry = bool(nudge.is_dry_run)
    cluster = CustomerLinkService().get_cluster_user_ids(user.id)

    step = OnboardingService.next_step(user)
    if step is None or step.step != KIND_STEP[kind] or (kind == "address" and OnboardingService.has_address(user.id)):
        return Never("completed")
    if OnboardingService.has_ordered(user.id):
        return Never("ordered")
    if users_with_live_subscription(cluster):
        return Never("subscribed")
    recipient = addressee_for(user, kind)
    if _blocked(kind, recipient):
        return Never("blocked")
    if not ReorderReminderSettingsService.effective_for(cluster).enabled:
        return Never("stopped")
    excluded = (
        OnboardingService.outside_reminder_audience(user.id)
        or not CustomerLinkService.is_active(user)
        or recipient is None
    )
    if excluded:
        return Never("excluded")
    if nudge is not None and nudge_channel(db.session.get(User, recipient.user_id), kind) is None:
        # Nothing can carry the touch (no connected bot, no real email; R-REG-closed: no bot). Asked at a touch, as
        # the send would find it, so a dry-run or held-out touch closes where a live one would.
        return Never("excluded")
    between = between_kinds(cluster, kind, now, exclude_nudge_id=nudge.id if nudge is not None else None, dry=dry)
    if isinstance(between, Never):
        return between
    if kind == "cart" and nudge is not None:
        if _cart_kept(user, cluster, _cart_activity_at(user.id)):
            return Never("cart_kept")
        if _cart_elsewhere(user, recipient):
            return Never(CART_ELSEWHERE)

    active_at = _newest_bot_interaction(cluster)
    active_window = timedelta(minutes=ACTIVE_NOW_MINUTES)
    if active_at is not None and active_at > ensure_utc(now) - active_window:
        return Defer(into_window(OUTBOUND, active_at + active_window))
    if kind != "registration_closed" and address_form_open(cluster, now):
        return Defer(into_window(OUTBOUND, ensure_utc(now) + timedelta(hours=1)))
    return between  # Allow, or the spacing Defer


def _blocked(kind: str, recipient: Optional[MemberFacts]) -> bool:
    """R-REG-closed is Telegram only: a block is the end. The other kinds fall through to a real email."""
    if recipient is None or recipient.telegram_blocked_at is None:
        return False
    return kind == "registration_closed" or not is_deliverable_email(recipient.email)


def _cart_activity_at(user_id: int) -> Optional[datetime]:
    updated_at = db.session.query(Cart.updated_at).filter(Cart.user_id == user_id).scalar()
    return ensure_utc_or_none(updated_at)


def _cart_kept(user: User, cluster_ids: Sequence[int], activity_at: Optional[datetime]) -> bool:
    """An order of the person was cancelled after the cart's last activity (a Tax Committee 503 or a marking-code
    cancel leaves the cart in place): the cart is kept on purpose, not abandoned."""
    if activity_at is None:
        return False
    # `Order.user_id` directly: orders has two FKs to users, so never `join(User)`.
    return _exists(
        Order.query.filter(
            Order.user_id.in_(list(cluster_ids)),
            Order.status == OrderStatus.CANCELLED,
            Order.created_at > activity_at,
        )
    )


def _cart_elsewhere(user: User, recipient: MemberFacts) -> bool:
    """The person's recipient is not the account holding the cart."""
    return recipient.user_id != user.id


def _newest_bot_interaction(cluster_ids: Sequence[int]) -> Optional[datetime]:
    newest = db.session.query(func.max(User.last_bot_interaction)).filter(User.id.in_(list(cluster_ids))).scalar()
    return ensure_utc_or_none(newest)
