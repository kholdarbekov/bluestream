"""Who is held out of the address and checkout reminders, to measure what they change (spec 2026-12-10 §11, D9).

A person is decided once: the earliest live address/cart row of their cluster carries the answer, and every later
row copies it, so a later link never re-deals them. A person with no such row is hashed. The engine stores the
answer on the row when it opens it and never recomputes it.
"""

from datetime import datetime
from hashlib import sha256
from typing import Sequence, Tuple

from business_app.models.customer_nudge import CustomerNudge
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.onboarding_reminders.config import NudgeConfig
from business_app.utils.local_windows import local_date

HOLDOUT_SALT = "onboarding-holdout-v1:"

# The kinds the holdout applies to (D9): R-REG-closed and the bot ladders are never held out.
_HOLDOUT_KINDS = ("address", "cart")


def person_key(key: Tuple[str, int]) -> str:
    """A `CustomerLinkService.customer_keys_by_user` key as the hashed text: "user:42", "canonical:7"."""
    return f"{key[0]}:{key[1]}"


def is_held_out(person_key: str, percent: int) -> bool:
    """The person's sha256 bucket (0..99) falls below `percent`."""
    return int(sha256((HOLDOUT_SALT + person_key).encode()).hexdigest(), 16) % 100 < percent


def holdout_for(user_id: int, cluster_ids: Sequence[int], cfg: NudgeConfig, now: datetime) -> bool:
    """Whether a new address/cart row of `user_id` is held out: never after `cfg.holdout_until` (local day), else
    the earliest live address/cart row of the cluster decides, else the hash of the person's key."""
    if cfg.holdout_until is not None and local_date(now) > cfg.holdout_until:
        return False
    first = (
        CustomerNudge.query.filter(
            CustomerNudge.user_id.in_(list(cluster_ids)),
            CustomerNudge.kind.in_(_HOLDOUT_KINDS),
            CustomerNudge.is_dry_run.is_(False),
        )
        .order_by(CustomerNudge.created_at, CustomerNudge.id)
        .first()
    )
    if first is not None:
        return bool(first.holdout)
    key = CustomerLinkService().customer_keys_by_user([user_id])[user_id]
    return is_held_out(person_key(key), cfg.holdout_percent)
