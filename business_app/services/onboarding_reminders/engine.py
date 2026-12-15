"""The hourly sweep of the backend reminder kinds (spec 2026-12-10 §4, §7, §10.4; contract C-10).

One run, at `now`:
1. Bot-ladder rows nobody answered within the ladder's bound close `expired` (`close_stale_ladder_rows`).
2. Per registered kind, in the order cart, address, registration_closed: the open rows of a mode the kind is no
   longer in close `expired` (`_end_left_modes`): `on` ends the dry run (detail `dry_run_ended`), and `dry_run` or
   `off` ends the live rows (detail `live_ended`; `off` ends the dry rows too). A kind switched back on (the
   runbook's instant rollback, then a re-enable) starts fresh instead of sending the touches that fell due while it
   was off. Nothing more happens for an `off` kind.
3. Open: each SQL candidate is asked `eligibility.evaluate`. `Never` opens nothing; `Allow` or `Defer` opens one row
   (holdout decided once, first touch due inside the outbound window, raised to the `Defer`'s time).
4. Inside the outbound window, due rows: a dry-run or held-out row is handled here (`reminder_simulated` or
   `reminder_skipped` detail `holdout`, then the touch is spent); a live row's touch is queued, at most one per
   person per run (D14, D19): a due row of a person whose touch is already queued this run (an earlier kind in
   `_KIND_ORDER`, or a linked account's row) stays due, and the next run's send-time `evaluate` judges it against
   the touch that went. The dry run needs no such cap: each simulated touch commits before the next row is
   evaluated, so its spacing and precedence already see it (eligibility module docstring).
5. After the commits, each queued touch is published (`_publish`), expiring when the window ends.

What `evaluate` decided is never re-checked here: the recipient is asked only to name the channel a simulated touch
would have used. One person's unreadable facts skip that person (`errors`); a read the run itself needs (the
candidates, the due rows) fails the run closed: it publishes nothing (`failed`, D19).
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from business_app import db
from business_app.models.cart import Cart, CartItem
from business_app.models.customer_nudge import CustomerNudge
from business_app.models.user import User
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.customer_notices import nudge_channel
from business_app.services.onboarding_reminders.config import (
    MODE_DRY_RUN,
    MODE_OFF,
    MODE_ON,
    NudgeConfig,
    current_nudge_config,
    touch_offsets,
)
from business_app.services.onboarding_reminders.eligibility import KIND_STEP, Defer, Never, evaluate
from business_app.services.onboarding_reminders.episodes import advance_touch, close_for_never, close_nudge
from business_app.services.onboarding_reminders.holdout import holdout_for
from business_app.services.onboarding_reminders.ladder_reports import LadderReportService
from business_app.services.onboarding_reminders.recipients import addressee_for
from business_app.services.onboarding_service import OnboardingService
from business_app.services.reorder_reminders.events import record_event_at
from business_app.utils.timezone_utils import ensure_utc, get_utc_now
from shared.enums import UserStatus
from shared.send_windows import OUTBOUND, in_window, into_window, window_end
from shared.settings import get_setting

logger = logging.getLogger(__name__)

# The order kinds are swept in: cart beats address at the same moment (D14), and both run before R-REG-closed.
_KIND_ORDER = ("cart", "address", "registration_closed")


@dataclass(frozen=True)
class _KindSpec:
    kind: str
    step: str  # eligibility.KIND_STEP[kind]
    holdout: bool  # the kind takes part in the holdout (D9: address and cart)
    # (at, dry, cfg) -> (user, anchor_at) pairs, materialised (a list): the run commits between candidates.
    candidates: Callable[[datetime, bool, NudgeConfig], Iterable[Tuple[User, datetime]]]


def _row_of_kind(kind: str, dry: bool):
    """EXISTS: `User` already has a nudge row of `kind` in this mode (dry or live). The once-per-person rule (D25) of
    the registration_closed and address pre-filters is built here, once."""
    return (
        select(CustomerNudge.id)
        .where(
            CustomerNudge.user_id == User.id,
            CustomerNudge.kind == kind,
            CustomerNudge.is_dry_run.is_(dry),
        )
        .exists()
    )


def _registration_closed_candidates(at: datetime, dry: bool, cfg: NudgeConfig) -> List[Tuple[User, datetime]]:
    """R-REG-closed's SQL pre-filter (D13): a connected, unblocked, ACTIVE Telegram account with no phone, idle in the
    bot for over NUDGE_REGISTRATION_CLOSED_IDLE_HOURS (counted from sign-up when the bot never stamped it), inside the
    audience, with no row of the kind in this mode yet. Anchored at the run that first sees them. The decision stays
    `evaluate`'s (next step is the phone, D13/D23)."""
    idle_since = at - timedelta(hours=get_setting("NUDGE_REGISTRATION_CLOSED_IDLE_HOURS"))
    has_row = _row_of_kind("registration_closed", dry)
    users = (
        User.query.filter(
            User.telegram_id.isnot(None),
            User.is_bot_active.is_(True),
            User.telegram_blocked_at.is_(None),
            or_(User.phone.is_(None), User.phone == ""),
            User.status == UserStatus.ACTIVE,
            func.coalesce(User.last_bot_interaction, User.created_at) < idle_since,
            ~OnboardingService.outside_audience_clause(User),
            ~has_row,
        )
        .order_by(User.id)
        .all()
    )
    return [(user, at) for user in users]


def _address_candidates(at: datetime, dry: bool, cfg: NudgeConfig) -> List[Tuple[User, datetime]]:
    """R-ADDR's SQL pre-filter: an ACTIVE customer with a phone, no saved address and no order on any linked account,
    inside the audience, with no row of the kind in this mode yet (once per person, ever, D25). Anchored at the run
    that first sees them. Broader than the decision: `evaluate` (next step is the address) decides."""
    has_row = _row_of_kind("address", dry)
    users = (
        User.query.filter(
            User.status == UserStatus.ACTIVE,
            User.phone.isnot(None),
            User.phone != "",
            ~OnboardingService.has_address_clause(User),
            ~OnboardingService.has_ordered_clause(User),
            ~OnboardingService.outside_audience_clause(User),
            ~has_row,
        )
        .order_by(User.id)
        .all()
    )
    return [(user, at) for user in users]


def _cart_candidates(at: datetime, dry: bool, cfg: NudgeConfig) -> List[Tuple[User, datetime]]:
    """R-CART's SQL pre-filter (§6): an ACTIVE customer with cart lines, the cart's last activity
    (`carts.updated_at`) within `cfg.cart_max_age_hours`, no order on any linked account (D15, D18), inside the
    audience, with no open row of the kind in this mode and none closed at or after that activity (D25, read
    strictly: an edit during an episode never opens another once it closes; this also rules out the anchor's unique
    key). Anchored at the cart's last activity. Broader than the decision: `evaluate` (next step is checkout)
    decides."""
    since = at - timedelta(hours=cfg.cart_max_age_hours)
    cart_rows = select(CustomerNudge.id).where(
        CustomerNudge.user_id == User.id,
        CustomerNudge.kind == "cart",
        CustomerNudge.is_dry_run.is_(dry),
    )
    open_row = cart_rows.where(CustomerNudge.status == "open").exists()
    closed_since_activity = cart_rows.where(CustomerNudge.closed_at >= Cart.updated_at).exists()
    rows = (
        db.session.query(User, Cart.updated_at)
        .join(Cart, Cart.user_id == User.id)
        .filter(
            select(CartItem.id).where(CartItem.cart_id == Cart.id).exists(),
            Cart.updated_at >= since,
            User.status == UserStatus.ACTIVE,
            ~OnboardingService.has_ordered_clause(User),
            ~OnboardingService.outside_audience_clause(User),
            ~open_row,
            ~closed_since_activity,
        )
        .order_by(User.id)
        .all()
    )
    return [(user, ensure_utc(updated_at)) for user, updated_at in rows]


_KIND_SPECS: Dict[str, _KindSpec] = {
    "cart": _KindSpec("cart", KIND_STEP["cart"], holdout=True, candidates=_cart_candidates),
    "address": _KindSpec("address", KIND_STEP["address"], holdout=True, candidates=_address_candidates),
    "registration_closed": _KindSpec(
        "registration_closed",
        KIND_STEP["registration_closed"],
        holdout=False,
        candidates=_registration_closed_candidates,
    ),
}


def run_hourly(now: Optional[datetime] = None) -> dict:
    """One sweep at `now` (default: the wall clock). Returns `{"ladder_rows_expired", "failed", "errors", "kinds":
    {kind: {"mode", "opened", "published", "simulated", "skipped", "closed"}}}`; a kind with no spec yet reports its
    mode only."""
    at = ensure_utc(now) if now is not None else get_utc_now()
    cfg = current_nudge_config()
    result: dict = {"ladder_rows_expired": 0, "failed": False, "errors": 0, "kinds": {}}

    try:
        result["ladder_rows_expired"] = LadderReportService.close_stale_ladder_rows(at)
    except Exception:  # noqa: BLE001 - logged; the run fails closed
        db.session.rollback()
        logger.exception("onboarding_reminders: closing stale ladder rows failed; nothing is published this run")
        result["failed"] = True

    queued: List[Tuple[dict, int, int]] = []
    queued_people: Set[int] = set()  # every account of each person with a live touch queued this run
    for kind in _KIND_ORDER:
        mode = cfg.modes.get(kind, MODE_OFF)
        spec = _KIND_SPECS.get(kind)
        if spec is None:
            result["kinds"][kind] = {"mode": mode}
            continue
        counts = {"mode": mode, "opened": 0, "published": 0, "simulated": 0, "skipped": 0, "closed": 0}
        result["kinds"][kind] = counts
        try:
            counts["closed"] += _end_left_modes(kind, mode, at)
            if mode == MODE_OFF:
                continue
            for nudge_id, touch in _sweep_kind(spec, mode, cfg, at, counts, result, queued_people):
                queued.append((counts, nudge_id, touch))
        except Exception:  # noqa: BLE001 - a read the run needs failed: logged, the run fails closed
            db.session.rollback()
            logger.exception("onboarding_reminders: the %s sweep failed; nothing is published this run", kind)
            result["failed"] = True

    if not result["failed"]:
        expires = window_end(OUTBOUND, at)
        for counts, nudge_id, touch in queued:
            try:
                _publish(nudge_id, touch, expires)
                counts["published"] += 1
            except Exception:  # noqa: BLE001 - one lost publish never stops the rest; the next run re-queues it
                logger.exception("onboarding_reminders: publishing nudge %s touch %s failed", nudge_id, touch)
    logger.info("onboarding_reminders: hourly run %s", result)
    return result


def _sweep_kind(
    spec: _KindSpec, mode: str, cfg: NudgeConfig, at: datetime, counts: dict, result: dict, queued_people: Set[int]
) -> List[Tuple[int, int]]:
    """Steps 3-4 for one kind; returns the live `(nudge_id, touch)` pairs to publish and adds their people to
    `queued_people` (one live touch per person per run). Raises on a run-level read."""
    dry = mode == MODE_DRY_RUN
    for user, anchor in spec.candidates(at, dry, cfg):
        user_id = user.id
        try:
            if _open(spec, user, anchor, dry, cfg, at):
                counts["opened"] += 1
        except Exception:  # noqa: BLE001 - one person's facts never stop the run
            db.session.rollback()
            result["errors"] += 1
            logger.exception("onboarding_reminders: user %s skipped for %s", user_id, spec.kind)

    if not in_window(OUTBOUND, at):
        return []
    live: List[Tuple[int, int]] = []
    for row in _due_rows(spec.kind, dry, at):
        nudge_id, touch = row.id, row.touches_sent + 1
        if not (row.is_dry_run or row.holdout):
            try:
                if _claim_person(row.user_id, queued_people):
                    live.append((nudge_id, touch))
            except Exception:  # noqa: BLE001 - one person's facts never stop the run
                db.session.rollback()
                result["errors"] += 1
                logger.exception("onboarding_reminders: nudge %s touch %s skipped", nudge_id, touch)
            continue
        try:
            _touch_inline(row, touch, at, counts)
        except Exception:  # noqa: BLE001 - one row's facts never stop the run
            db.session.rollback()
            result["errors"] += 1
            logger.exception("onboarding_reminders: nudge %s touch %s skipped", nudge_id, touch)
    return live


def _claim_person(user_id: int, queued_people: Set[int]) -> bool:
    """True, and the person's accounts join `queued_people`, unless a live touch to the person is already queued
    this run (the row then waits for the next run)."""
    cluster = set(CustomerLinkService().get_cluster_user_ids(user_id))
    if cluster & queued_people:
        logger.info("onboarding_reminders: user %s already has a touch queued this run; the next run decides", user_id)
        return False
    queued_people.update(cluster)
    return True


# Which open rows a kind's mode ends (`is_dry_run` values), and the detail each close records.
_ENDED_ROWS = {MODE_ON: (True,), MODE_DRY_RUN: (False,), MODE_OFF: (True, False)}
_ENDED_DETAIL = {True: "dry_run_ended", False: "live_ended"}


def _end_left_modes(kind: str, mode: str, at: datetime) -> int:
    """The open rows of `kind` in a mode it is no longer in close `expired` (`_ENDED_ROWS`, `_ENDED_DETAIL`). Without
    this an open live row would freeze while the kind is off or dry-running, then send its long-overdue touches the
    moment the kind is on again (an R-CART touch about a weeks-old cart; spec §6 "Stale carts"). Commits."""
    rows = CustomerNudge.query.filter(
        CustomerNudge.kind == kind,
        CustomerNudge.status == "open",
        CustomerNudge.is_dry_run.in_(_ENDED_ROWS[mode]),
    ).all()
    for row in rows:
        close_nudge(row, "expired", at, detail=_ENDED_DETAIL[bool(row.is_dry_run)])
    db.session.commit()
    return len(rows)


def _open(spec: _KindSpec, user: User, anchor: datetime, dry: bool, cfg: NudgeConfig, at: datetime) -> bool:
    """Ask `evaluate` (no row yet, so the send-time rules wait for the first touch) and open the row unless it says
    `Never`. False when nothing opened (`Never`, or another writer's row won the unique index)."""
    decision = evaluate(user, spec.kind, at, dry=dry)
    if isinstance(decision, Never):
        return False
    due = into_window(OUTBOUND, ensure_utc(anchor) + timedelta(hours=touch_offsets(spec.kind)[0]))
    if isinstance(decision, Defer):
        due = max(due, decision.until)
    held_out = spec.holdout and holdout_for(user.id, CustomerLinkService().get_cluster_user_ids(user.id), cfg, at)
    row = CustomerNudge(
        user_id=user.id,
        kind=spec.kind,
        anchor_at=ensure_utc(anchor),
        step=spec.step,
        touches_sent=0,
        next_due_at=ensure_utc(due),
        status="open",
        is_dry_run=dry,
        holdout=held_out,
    )
    db.session.add(row)
    record_event_at(at, user_id=user.id, kind="opened", nudge=row)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return False
    return True


def _due_rows(kind: str, dry: bool, at: datetime) -> List[CustomerNudge]:
    return (
        CustomerNudge.query.filter(
            CustomerNudge.kind == kind,
            CustomerNudge.status == "open",
            CustomerNudge.is_dry_run.is_(dry),
            CustomerNudge.next_due_at <= at,
        )
        .order_by(CustomerNudge.id)
        .all()
    )


def _touch_inline(row: CustomerNudge, touch: int, at: datetime, counts: dict) -> None:
    """A dry-run or held-out row's due touch, decided by `evaluate` as a send would be, recorded without a message:
    `reminder_skipped` (holdout) or `reminder_simulated` with the channel it would have used. Commits."""
    user = db.session.get(User, row.user_id)
    decision = evaluate(user, row.kind, at, nudge=row)
    if isinstance(decision, Never):
        close_for_never(row, decision.reason, touch, at)
        counts["closed"] += 1
    elif isinstance(decision, Defer):
        row.next_due_at = ensure_utc(max(ensure_utc(row.next_due_at), decision.until))
    else:
        if row.holdout:
            record_event_at(at, user_id=row.user_id, kind="reminder_skipped", nudge=row, step=touch, detail="holdout")
            counts["skipped"] += 1
        else:
            record_event_at(
                at,
                user_id=row.user_id,
                kind="reminder_simulated",
                nudge=row,
                step=touch,
                channel=_channel(user, row.kind),
            )
            counts["simulated"] += 1
        advance_touch(row, touch, at)
        if row.status == "closed":
            counts["closed"] += 1
    db.session.commit()


def _channel(user: User, kind: str) -> Optional[str]:
    """The channel an allowed send of `kind` would use (`customer_notices.nudge_channel`, the rule `evaluate` already
    required an answer from)."""
    return nudge_channel(db.session.get(User, addressee_for(user, kind).user_id), kind)


def _publish(nudge_id: int, touch: int, expires: datetime) -> None:
    """The one Celery publish seam: `onboarding.send_touch(nudge_id, touch)`, expiring when the send window ends."""
    from business_app.tasks.onboarding_reminder_tasks import send_onboarding_touch

    send_onboarding_touch.apply_async(args=[nudge_id, touch], expires=expires)
