"""What a customer does to an unfinished sign-up / address / checkout nudge (contract C-9).

* `own_nudge`         — the caller's own live nudge a Stop button names (by id, or by bot ladder);
* `NudgeTapService.record` — a button the customer pressed on a nudge (continued, help, reason, later, declined);
* `on_help_question` — the question filed through a backend nudge's *Need help* closes that one series (`support`).
  Any other Support message closes nothing (owner decision 2026-12-11).

A nudge is reached through the caller's linked accounts, never by id alone: another customer's row
reads as missing. `on_help_question` commits itself and never raises, so support capture never
depends on it.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from business_app import db
from business_app.models.customer_nudge import BACKEND_NUDGE_KINDS, BOT_LADDER_KINDS, CustomerNudge
from business_app.serializers.onboarding_serializers import NudgeTapPayload
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.onboarding_reminders.episodes import close_nudge
from business_app.services.reorder_reminders.events import record_event_at
from business_app.utils.timezone_utils import ensure_utc, get_utc_now
from shared.send_windows import OUTBOUND, into_window
from shared.settings import get_setting

logger = logging.getLogger(__name__)


def own_nudge(user_id: int, *, nudge_id: Optional[int] = None, ladder: Optional[str] = None) -> Optional[CustomerNudge]:
    """The caller's live (not dry-run) nudge, or None.

    `nudge_id` names the row itself, kept only when its user is on the caller's cluster. `ladder`
    names a bot ladder: the caller's own open row of that kind, else the caller's latest one."""
    if ladder is not None and ladder not in BOT_LADDER_KINDS:
        raise ValueError(f"Not a bot ladder kind: {ladder!r}")
    live = CustomerNudge.query.filter(CustomerNudge.is_dry_run.is_(False))
    if nudge_id is not None:
        row = live.filter(CustomerNudge.id == nudge_id).first()
        if row is None or row.user_id not in CustomerLinkService().get_cluster_user_ids(user_id):
            return None
        return row
    if ladder is not None:
        own = live.filter(CustomerNudge.user_id == user_id, CustomerNudge.kind == ladder)
        return (
            own.filter(CustomerNudge.status == "open").order_by(CustomerNudge.id.desc()).first()
            or own.order_by(CustomerNudge.id.desc()).first()
        )
    return None


def _tap_detail(payload: NudgeTapPayload) -> Optional[str]:
    if payload.action == "reason_given":
        return payload.reason
    return "declined" if payload.action == "declined" else None


class NudgeTapService:
    @staticmethod
    def record(user_id: int, payload: NudgeTapPayload, now: Optional[datetime] = None) -> dict:
        """Record one tap on the caller's nudge (or on the caller alone when it names none of theirs).

        `declined` closes an open backend-kind row; a bot ladder is never closed here (its own
        closed/declined report does, spec 10.6). `later` pushes a backend row's next touch to at least
        REMINDER_LATER_FLOOR_HOURS (Settings page) after the tap, never earlier than it was. Commits."""
        at = ensure_utc(now) if now is not None else get_utc_now()
        nudge = own_nudge(user_id, nudge_id=payload.nudge_id, ladder=payload.ladder)
        is_open_backend = nudge is not None and nudge.status == "open" and nudge.kind in BACKEND_NUDGE_KINDS
        if payload.action == "declined" and is_open_backend:
            close_nudge(nudge, "declined", at, actor_user_id=user_id)
        elif payload.action == "declined" and nudge is not None and nudge.status != "open":
            pass  # closed is terminal: no second `closed` event, no second close
        else:
            record_event_at(
                at,
                user_id=user_id,
                kind="closed" if payload.action == "declined" else payload.action,
                nudge=nudge,
                detail=_tap_detail(payload),
                step=(nudge.touches_sent or None) if nudge is not None else None,
                actor_user_id=user_id,
            )
            if payload.action == "later" and is_open_backend and nudge.next_due_at is not None:
                later_floor = timedelta(hours=get_setting("REMINDER_LATER_FLOOR_HOURS"))
                floor = into_window(OUTBOUND, at + later_floor).astimezone(timezone.utc)
                nudge.next_due_at = max(ensure_utc(nudge.next_due_at), floor)
        db.session.commit()
        return {
            "recorded": True,
            "nudge_id": nudge.id if nudge is not None else None,
            "next_due_at": (
                ensure_utc(nudge.next_due_at).isoformat() if nudge is not None and nudge.next_due_at else None
            ),
        }

    @staticmethod
    def on_help_question(user_id: int, nudge_id: int, now: Optional[datetime] = None) -> bool:
        """The question filed through the *Need help* of backend nudge `nudge_id` closes that one series (`support`,
        owner decision 2026-12-11): only when it is the caller's own (`own_nudge`: their cluster, live), open, and a
        backend kind. Another customer's row, a closed, dry-run or bot-ladder row, or a gone id closes nothing; no
        other series of the person is touched. Returns whether it closed one. Never raises: a failure rolls back and
        counts as False."""
        try:
            at = ensure_utc(now) if now is not None else get_utc_now()
            row = own_nudge(user_id, nudge_id=nudge_id)
            if row is None or row.status != "open" or row.kind not in BACKEND_NUDGE_KINDS:
                return False
            close_nudge(row, "support", at, actor_user_id=user_id)
            db.session.commit()
            return True
        except Exception:  # noqa: BLE001 - a nudge failure must never touch support capture
            db.session.rollback()
            logger.exception("nudges: the Need help close failed for user %s, nudge %s", user_id, nudge_id)
            return False
