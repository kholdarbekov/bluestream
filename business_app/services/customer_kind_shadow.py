"""THE customer-kind shadow (spec 2026-12-15 Phase 2; R1, O4, O6).

A choke point records its old answer with `record` (pure Python, on flask.g). `flush` runs when the app context
closes: it works out the new per-address answer, tags an expected difference, and logs one line per (decision, user,
address, order), then one `customer_kind_shadow_flush` line with its own wall time. It never raises and never commits;
customers see no answer change, but a request's client waits for the flush (it runs before gunicorn sends the body),
and the Flask request histogram never counts it, so `duration_ms` is the shadow's latency signal (runbook §8).
"""

import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterator, Optional

from flask import current_app, g, has_app_context

from business_app import db
from business_app.models.corporate import CorporateContract
from business_app.models.order import Order
from business_app.models.user import User
from business_app.utils.exceptions import ValidationError
from business_app.utils.user_types import has_legacy_staff_type
from shared.enums import CorporateContractTrackingMode

logger = logging.getLogger(__name__)

DECISIONS = (
    "bank_transfer_offered",
    "contract_for_delivery",
    "cod_exempt",
    "tier_allowed",
    "loyalty_earns",
    "may_order",
    "link_eligible",
)
EXPECTED_DIFF_TAGS = (
    "grocery_units_contract",
    "entity_unbound_address",
    "shop_owner_home",
    "null_subtype",
    "dormant_binding",
    "staff_owned_contract",
    "foreign_address",
    "non_eligible_contract_here",
    "entity_link_phase5",
)
NO_EXPECTED_DIFF = "none"
SETTING_KEY = "CUSTOMER_KIND_SHADOW_ENABLED"  # the live Settings kill switch
REFUSED = "refused"  # the logged `new` of a refused answer (refusal = the error code)
# A record(old=...) sentinel: flush resolves it with LoyaltyService.is_user_loyalty_eligible(user) at teardown.
PERSON_LOYALTY_RULE = object()
MAX_RECORDS_PER_CONTEXT = 500  # above it: counted as dropped, one customer_kind_shadow_truncated line
FLUSH_BUDGET_SECONDS = 2.0  # flush's wall-clock budget; records left when it is spent count as dropped

_clock = time.monotonic  # the one clock `flush` reads (a test patches it)
_LOYALTY = ("tier_allowed", "loyalty_earns")
_RECORDS = "_customer_kind_shadow_records"
_DROPPED = "_customer_kind_shadow_dropped"
_PAUSED = "_customer_kind_shadow_paused"
_CONTEXTS = "_customer_kind_shadow_contexts"
_LINE = (
    "customer_kind_shadow decision=%s match=%s old=%s new=%s user_id=%s address_id=%s order_id=%s contract_old=%s "
    "contract_new=%s expected_diff=%s site=%s"
)
_FLUSH_LINE = "customer_kind_shadow_flush records=%s dropped=%s duration_ms=%s"


@dataclass(frozen=True)
class _Record:
    decision: str
    site: str
    user_id: int
    old: Any
    address_id: Optional[int]
    order_id: Optional[int]
    contract_id: Optional[int]
    at: Optional[datetime]


def _id(value) -> Optional[int]:
    return int(value) if value is not None else None


def _text(value) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def _error(decision, site) -> None:
    """The error line; called inside an `except` block, so `exc_info` carries the exception."""
    logger.warning(
        "customer_kind_shadow_error decision=%s site=%s",
        decision,
        site,
        exc_info=True,
        extra={"event": "customer_kind_shadow_error", "decision": decision, "site": site},
    )


def _rollback() -> None:
    try:
        db.session.rollback()
    except Exception:  # noqa: BLE001 -- the shadow never raises; close_db discards the session anyway
        pass


@contextmanager
def paused() -> Iterator[None]:
    """Nothing is recorded inside it (the parity sweep, Task 11). Per app context: a counter on flask.g."""
    setattr(g, _PAUSED, g.get(_PAUSED, 0) + 1)
    try:
        yield
    finally:
        setattr(g, _PAUSED, g.get(_PAUSED, 1) - 1)


def record(
    decision: str,
    *,
    site: str,
    user_id: int,
    old: Any,
    address_id: Optional[int] = None,
    order_id: Optional[int] = None,
    contract_id: Optional[int] = None,
    at: Optional[datetime] = None,
) -> None:
    """Keep the old answer for the flush. No query, never raises; the first record of a key wins."""
    try:
        if not has_app_context() or g.get(_PAUSED, 0) or not current_app.config.get(SETTING_KEY):
            return
        if decision not in DECISIONS:
            raise ValueError(f"unknown customer_kind_shadow decision {decision!r}")
        key = (decision, int(user_id), _id(address_id), _id(order_id))
        records = g.setdefault(_RECORDS, {})
        if key in records:
            return
        if len(records) >= MAX_RECORDS_PER_CONTEXT:
            setattr(g, _DROPPED, g.get(_DROPPED, 0) + 1)
            return
        records[key] = _Record(decision, site, key[1], old, key[2], key[3], _id(contract_id), at)
    except Exception:  # noqa: BLE001 -- a shadow never breaks the request it watches
        _error(decision, site)


def flush() -> None:
    """Compute, classify and log every record of this app context, then one `customer_kind_shadow_flush` line with
    the flush's wall time (`duration_ms`, from its first statement to its last). Never raises; never commits."""
    if not has_app_context():
        return
    records = g.pop(_RECORDS, None)
    dropped = g.pop(_DROPPED, 0)
    if not records:
        return
    started = _clock()
    try:
        db.session.rollback()  # a failed request's transaction is not reused; close_db would discard it anyway
        pending = list(records.values())
        with memoised():
            for index, rec in enumerate(pending):
                if _clock() - started >= FLUSH_BUDGET_SECONDS:
                    dropped += len(pending) - index
                    break
                _compare_and_log(rec)
        if dropped:
            logger.warning(
                "customer_kind_shadow_truncated dropped=%s",
                dropped,
                extra={"event": "customer_kind_shadow_truncated", "dropped": dropped},
            )
    except Exception:  # noqa: BLE001
        _error("flush", "teardown")
    finally:
        _rollback()
        _log_flush(len(records), dropped, started)


def _log_flush(kept: int, dropped: int, started: float) -> None:
    """The per-flush line: how many records this context kept, how many it dropped, and the flush's wall time."""
    try:
        duration_ms = int(round((_clock() - started) * 1000))
        logger.info(
            _FLUSH_LINE,
            kept,
            dropped,
            duration_ms,
            extra={
                "event": "customer_kind_shadow_flush",
                "records": kept,
                "dropped": dropped,
                "duration_ms": duration_ms,
            },
        )
    except Exception:  # noqa: BLE001 -- the shadow never raises
        pass


def _compare_and_log(rec: _Record) -> None:
    from business_app.services.loyalty_service import LoyaltyService

    try:
        refusal = None
        try:
            new, new_contract = new_answer(
                rec.decision, user_id=rec.user_id, address_id=rec.address_id, order_id=rec.order_id, at=rec.at
            )
        except ValidationError as exc:
            new, new_contract, refusal = REFUSED, None, exc.error_code
        user = db.session.get(User, rec.user_id)
        old = LoyaltyService.is_user_loyalty_eligible(user) if rec.old is PERSON_LOYALTY_RULE else rec.old
        match = refusal is None and new == old
        tag = (
            NO_EXPECTED_DIFF
            if match
            else classify_expected_diff(
                rec.decision,
                user=user,
                address_id=rec.address_id,
                old=old,
                new=new,
                old_contract_id=rec.contract_id,
                new_contract_id=new_contract,
                refusal=refusal,
            )
        )
    except Exception:  # noqa: BLE001
        _rollback()
        _error(rec.decision, rec.site)
        return
    line_fields = {
        "event": "customer_kind_shadow",
        "decision": rec.decision,
        "match": match,
        "old": _text(old),
        "new": _text(new),
        "user_id": rec.user_id,
        "address_id": rec.address_id,
        "order_id": rec.order_id,
        "contract_old": rec.contract_id,
        "contract_new": new_contract,
        "expected_diff": tag,
        "site": rec.site,
        "refusal": refusal,
    }
    logger.log(
        logging.INFO if match else logging.WARNING,
        _LINE,
        rec.decision,
        _text(match),
        line_fields["old"],
        line_fields["new"],
        rec.user_id,
        rec.address_id,
        rec.order_id,
        rec.contract_id,
        new_contract,
        tag,
        rec.site,
        extra=line_fields,
    )


@contextmanager
def memoised() -> Iterator[None]:
    """Inside it `new_answer` builds one PurchaseContext per key: the flush wraps its records, the parity sweep one
    account. The answers are the same: one key reads the same rows. Per app context (flask.g); nests."""
    previous = g.get(_CONTEXTS)
    setattr(g, _CONTEXTS, {})
    try:
        yield
    finally:
        if previous is None:
            g.pop(_CONTEXTS, None)
        else:
            setattr(g, _CONTEXTS, previous)


def _memo(key, build):
    """One PurchaseContext per key inside `memoised()`; a raising `build` is not memoised."""
    contexts = g.get(_CONTEXTS) if has_app_context() else None
    if contexts is None:
        return build()
    if key not in contexts:
        contexts[key] = build()
    return contexts[key]


def new_answer(
    decision: str, *, user_id: int, address_id: Optional[int], order_id: Optional[int], at: Optional[datetime]
) -> tuple[Any, Optional[int]]:
    """(the per-address answer, the new contract id). Raises the refusal (`ValidationError`) for a foreign address."""
    from business_app.services.purchase_context_service import COD_EXEMPT, PurchaseContextService

    if decision == "link_eligible":
        from business_app.services.customer_link_service import CustomerLinkService

        return CustomerLinkService.is_eligible_customer_by_role(db.session.get(User, user_id)), None
    if decision in _LOYALTY and order_id is not None:  # the award: the order's own snapshot
        context = _memo(("order", order_id), lambda: PurchaseContextService.for_order(db.session.get(Order, order_id)))
    else:
        context = _memo(
            ("delivery", user_id, address_id, at), lambda: PurchaseContextService.for_delivery(user_id, address_id, at)
        )
    contract_id = context.contract.id if context.contract is not None else None
    answers = {
        "bank_transfer_offered": context.bank_transfer_offered,
        "contract_for_delivery": contract_id,
        "cod_exempt": context.cod_policy == COD_EXEMPT,
        "tier_allowed": context.tier_discount_allowed,
        "loyalty_earns": context.loyalty_earns,
        "may_order": context.may_order,
    }
    return answers[decision], contract_id


def _mode(contract) -> Any:
    return getattr(contract.tracking_mode, "value", contract.tracking_mode)


def classify_expected_diff(
    decision: str,
    *,
    user,
    address_id: Optional[int],
    old: Any,
    new: Any,
    old_contract_id: Optional[int],
    new_contract_id: Optional[int],
    refusal: Optional[str] = None,
) -> str:
    """The owner-approved tag (O4) of a difference, or NO_EXPECTED_DIFF. First match wins: this order is the rule."""
    from business_app.services.staff_service import StaffService

    if refusal is None and old == new:
        return NO_EXPECTED_DIFF
    if refusal is not None or user is None:
        return "foreign_address" if refusal == "INVALID_DELIVERY_ADDRESS" else NO_EXPECTED_DIFF
    if decision == "link_eligible":
        return "entity_link_phase5" if (old, new) == (False, True) and user.is_entity_user else NO_EXPECTED_DIFF
    contract_id = new_contract_id if new_contract_id is not None else old_contract_id
    contract = db.session.get(CorporateContract, contract_id) if contract_id is not None else None
    owner = db.session.get(User, contract.user_id) if contract is not None else None
    if owner is not None:
        if StaffService.is_staff(owner) or has_legacy_staff_type(owner):
            return "staff_owned_contract"
        if not owner.is_entity_user:
            return "dormant_binding"
        if owner.is_grocery_store and _mode(contract) == CorporateContractTrackingMode.UNITS.value:
            return "grocery_units_contract"
    if user.is_entity_user and user.normalized_entity_subtype is None:
        return "null_subtype"
    if decision == "cod_exempt" and (old, new) == (True, False) and new_contract_id is None and user.is_grocery_store:
        return "shop_owner_home"
    if decision in _LOYALTY and user.is_entity_user:
        if (old, new) == (False, True) and new_contract_id is None:
            return "entity_unbound_address"
        if (old, new) == (True, False) and new_contract_id is not None and not contract.is_loyalty_points_eligible:
            return "non_eligible_contract_here"
    return NO_EXPECTED_DIFF


def init_customer_kind_shadow(app) -> None:
    """Flush at every app-context exit (request, Celery task, script). Registered after close_db, so it runs first."""

    @app.teardown_appcontext
    def flush_customer_kind_shadow(_exc):
        # Flask stops at the first teardown hook that raises, so close_db and the rest would not run: never raise.
        try:
            flush()  # the module global, looked up at call time
        except Exception:  # noqa: BLE001
            _error("flush", "teardown_hook")
