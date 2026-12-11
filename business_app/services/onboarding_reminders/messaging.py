"""Send one touch of a backend reminder kind (spec 2026-12-10 §7.3, §8, §10.5; contract C-10).

The hourly run decided a touch was due and published it; minutes may pass before this runs. So the rule is asked
again with the clock at send time, in a pinned order: the row exists and this touch was not sent yet; the row is
still live at this touch; the kind's mode is `on`; the send window is open and the touch is due (a Later tap may
have moved it). Then the row is locked and reloaded, and under the lock `already_sent` and the row's liveness and
due time are asked again (a copy that held the lock first may have closed the row or spent the touch). Then
`eligibility.evaluate` decides: `Never` closes the row with its reason, `Defer` moves the touch, `Allow` sends. The
recipient is decided inside `evaluate` only; here `recipients.addressee_for`, the same rule `evaluate` judged, just
addresses the allowed send.

At most one `reminder_sent` per (nudge, touch): a redelivered task finds it before sending, and a copy racing the
original finds it under the row lock (`SELECT ... FOR UPDATE`) that every writer here takes. Telegram covers a send
still in flight with the bot route's request-id dedup (`notice_id = nudge-<id>-<touch>`). The lock is taken again
before each write after the send, because `customer_notices._send_telegram` commits when the bot answers 410.

Those commits (and the email path's own) free the row lock while the email is still being sent, so a copy racing
the original can pass every check and reach the email too. Email is covered by the reorder engine's own claim rule
(`reorder_reminders.messaging.claim_email_once`) on a Redis key per (nudge, touch), taken after the copy is built and
just before Brevo is called (`_claim_email`). A copy that finds the claim sends nothing, records nothing and answers
`failed:already_claimed`: the touch is another copy's to record.
"""

import logging
from datetime import datetime
from typing import Callable, Dict, Optional

from business_app import db
from business_app.models.customer_nudge import CustomerNudge
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.models.user import User
from business_app.services.cart_service import CartService
from business_app.services.customer_notices import send_nudge
from business_app.services.loyalty_service import LoyaltyService
from business_app.services.onboarding_reminders.config import MODE_ON, current_nudge_config, touch_offsets
from business_app.services.onboarding_reminders.eligibility import Defer, Never, evaluate
from business_app.services.onboarding_reminders.episodes import advance_touch, close_for_never, close_nudge
from business_app.services.onboarding_reminders.recipients import addressee_for
from business_app.services.onboarding_service import OnboardingService
from business_app.services.reorder_reminders.events import record_event_at
from business_app.services.reorder_reminders.messaging import claim_email_once
from business_app.utils.exceptions import NotFoundError, ValidationError
from business_app.utils.timezone_utils import ensure_utc, ensure_utc_or_none, get_utc_now
from shared.i18n_rendering import reminder_language
from shared.redis_keyspace import RedisKeyspace
from shared.send_windows import OUTBOUND, in_window

logger = logging.getLogger(__name__)

SENT = "sent"
ALREADY_SENT = "already_sent"
DEFERRED = "deferred"
NO_CHANNEL = "no_channel"
_NOT_ACTIVE = "failed:not_active"
_EMAIL_FAILED = "email_failed"


def _cart_facts(nudge: CustomerNudge, user: User, language: str) -> dict:
    """R-CART's facts: the lines of `user`'s cart (the account holding it) in the order they were added, named in
    `language`, and the live estimate's total (`CartService.calculate_cart_estimate`, the checkout's own quote).
    None when the estimate refuses the cart (an inactive product, the order floor, ...): the reminder goes without
    the total line."""
    cart = CartService().get_cart_by_user_id(user.id)
    lines = sorted(cart.cart_items, key=lambda line: line.id) if cart else []
    try:
        estimate = CartService().calculate_cart_estimate(
            user.id, [{"product_id": line.product_id, "quantity": line.quantity} for line in lines]
        )
        estimate_total = estimate["pricing"]["final_total"]
    except (ValidationError, NotFoundError, ValueError) as exc:
        logger.info("onboarding_reminders: nudge %s has no cart estimate: %s", nudge.id, exc)
        estimate_total = None
    return {
        "items": [{"name": line.product.localized_name(language), "quantity": line.quantity} for line in lines],
        "estimate_total": estimate_total,
    }


# Each kind's own facts beside the envelope (nudge, user whose step it is, the reminder language).
_KIND_FACTS: Dict[str, Callable[[CustomerNudge, User, str], dict]] = {
    "registration_closed": lambda nudge, user, language: {
        "welcome_coins": LoyaltyService.welcome_bonus_remaining(user.id)
    },
    "cart": _cart_facts,
}


def send_touch(nudge_id: int, touch: int, now: Optional[datetime] = None) -> str:
    """Re-check, then send touch `touch` of nudge `nudge_id`. Returns "sent", "already_sent", "deferred",
    "closed:<reason>", "failed:<detail>" or "no_channel". `RetryableNoticeError` (the bot was unreachable)
    propagates: the task retries, and nothing was recorded."""
    at = ensure_utc(now) if now is not None else get_utc_now()
    nudge = db.session.get(CustomerNudge, nudge_id)
    if nudge is None:
        logger.warning("onboarding_reminders: a send for missing nudge %s touch %s", nudge_id, touch)
        return "failed:nudge_missing"
    if _already_sent(nudge_id, touch):
        return ALREADY_SENT
    refusal = _refusal(nudge, touch, at)
    if refusal is not None:
        return refusal

    if not _lock_unsent(nudge, touch):
        return ALREADY_SENT
    stale = _row_refusal(nudge, touch, at)
    if stale is not None:
        db.session.commit()  # frees the lock; nothing recorded
        return stale
    user = db.session.get(User, nudge.user_id)
    decision = evaluate(user, nudge.kind, at, nudge=nudge)
    if isinstance(decision, Never):
        close_for_never(nudge, decision.reason, touch, at)
        db.session.commit()
        return f"closed:{decision.reason}"
    if isinstance(decision, Defer):
        nudge.next_due_at = max(ensure_utc(nudge.next_due_at), ensure_utc(decision.until))
        db.session.commit()
        return DEFERRED

    recipient = db.session.get(User, addressee_for(user, nudge.kind).user_id)
    language = reminder_language(recipient.preferred_language)
    outcome = send_nudge(
        nudge,
        recipient,
        touch,
        _facts(nudge, user, touch, language),
        notice_id=f"nudge-{nudge.id}-{touch}",
        claim_email=lambda: _claim_email(nudge.id, touch),
    )
    if outcome in ("telegram", "email"):
        return _record_sent(nudge, touch, outcome, at)
    if outcome == _EMAIL_FAILED:
        return _record_failed(nudge, touch, at)
    if outcome == NO_CHANNEL:
        return _record_no_channel(nudge, touch, recipient, at)
    # Nothing recorded here: another copy owns this touch's email and records it (already_claimed), or a
    # deployment fault the run's next publish retries. Either way, commit to free the lock.
    db.session.commit()
    return f"failed:{outcome}"


def _refusal(nudge: CustomerNudge, touch: int, at: datetime) -> Optional[str]:
    """Steps 2-4 of the pinned order; None when the touch may go ahead. Writes nothing."""
    if not _live_at(nudge, touch):
        return _NOT_ACTIVE
    if current_nudge_config().modes.get(nudge.kind) != MODE_ON:
        return "failed:mode_off"
    if not in_window(OUTBOUND, at) or not _due(nudge, at):
        return DEFERRED
    return None


def _row_refusal(nudge: CustomerNudge, touch: int, at: datetime) -> Optional[str]:
    """The row's own part of `_refusal`, asked again on the row reloaded under the lock: a copy that held the lock
    first may have closed it, spent this touch (an email is never retried) or moved it. Writes nothing."""
    if not _live_at(nudge, touch):
        return _NOT_ACTIVE
    if not _due(nudge, at):
        return DEFERRED
    return None


def _live_at(nudge: CustomerNudge, touch: int) -> bool:
    """The row is open, really sends (not a dry run, not held out) and `touch` is its next touch."""
    return nudge.status == "open" and not nudge.is_dry_run and not nudge.holdout and nudge.touches_sent + 1 == touch


def _due(nudge: CustomerNudge, at: datetime) -> bool:
    due = ensure_utc_or_none(nudge.next_due_at)
    return due is not None and due <= at


def _facts(nudge: CustomerNudge, user: User, touch: int, language: str) -> dict:
    """The payload's facts: the touch, whether it is the last, the step the person is on and the steps left, then
    the kind's own facts."""
    step = OnboardingService.next_step(user)
    facts = {
        "nudge_id": nudge.id,
        "touch": touch,
        "last_touch": touch == len(touch_offsets(nudge.kind)),
        "step": step.step,
        "remaining": list(step.remaining),
    }
    kind_facts = _KIND_FACTS.get(nudge.kind)
    if kind_facts is not None:
        facts.update(kind_facts(nudge, user, language))
    return facts


def _claim_email(nudge_id: int, touch: int) -> bool:
    """Claim the ONE email of (nudge, touch) by the reorder engine's rule (`claim_email_once`: SET NX with its TTL,
    never released, fails OPEN). False when another copy of this touch mailed it, or is mailing it now."""
    key = RedisKeyspace.onboarding_reminders_email_claim(nudge_id, touch)
    return claim_email_once(key, f"onboarding reminder nudge {nudge_id} touch {touch}")


def _already_sent(nudge_id: int, touch: int) -> bool:
    return (
        db.session.query(ReorderReminderEvent.id)
        .filter(
            ReorderReminderEvent.nudge_id == nudge_id,
            ReorderReminderEvent.kind == "reminder_sent",
            ReorderReminderEvent.step == touch,
        )
        .first()
        is not None
    )


def _lock_unsent(nudge: CustomerNudge, touch: int) -> bool:
    """Lock the row (`SELECT ... FOR UPDATE`), reloading `nudge` from it (`populate_existing`: the state read before
    the lock may be stale), and ask `_already_sent` again under the lock. A copy racing this one waits here for the
    other to commit, then finds its `reminder_sent`: False, the transaction is ended and the caller records nothing.
    True leaves the lock held for the caller's write and commit. SQLite renders no FOR UPDATE; there the re-checks
    are what the tests pin."""
    db.session.query(CustomerNudge).populate_existing().with_for_update().filter(CustomerNudge.id == nudge.id).one()
    if _already_sent(nudge.id, touch):
        db.session.commit()
        return False
    return True


def _record_sent(nudge: CustomerNudge, touch: int, channel: str, at: datetime) -> str:
    """Record the sent touch, at most once per (nudge, touch), and advance the row."""
    if not _lock_unsent(nudge, touch):
        return ALREADY_SENT
    record_event_at(at, user_id=nudge.user_id, kind="reminder_sent", nudge=nudge, step=touch, channel=channel)
    advance_touch(nudge, touch, at)
    db.session.commit()
    return SENT


def _record_failed(nudge: CustomerNudge, touch: int, at: datetime) -> str:
    """The one email attempt failed: the touch is spent (an email is never retried, it could arrive twice)."""
    if not _lock_unsent(nudge, touch):
        return ALREADY_SENT
    record_event_at(at, user_id=nudge.user_id, kind="reminder_failed", nudge=nudge, step=touch, detail=_EMAIL_FAILED)
    advance_touch(nudge, touch, at)
    db.session.commit()
    return f"failed:{_EMAIL_FAILED}"


def _record_no_channel(nudge: CustomerNudge, touch: int, recipient: User, at: datetime) -> str:
    """Nothing could carry the touch: the row closes `blocked` when the recipient blocked the bot (the send may
    just have found it), else `excluded`."""
    if not _lock_unsent(nudge, touch):
        return ALREADY_SENT
    close_nudge(nudge, "blocked" if recipient.telegram_blocked_at is not None else "excluded", at)
    db.session.commit()
    return NO_CHANNEL
