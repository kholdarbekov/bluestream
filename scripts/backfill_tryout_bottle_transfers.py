"""One-off backfill (spec 2026-12-08 §1.8): move the trial bottles of try-outs converted BEFORE the first-order
transfer existed onto the customer's normal bottle balance.

Per converted try-out that still has trial bottles out (and has not been moved already):
  * moved, in a transaction of its own under the try-out's lock (one failure never blocks the rest), with
    `TryoutService.tryout_place_address_id` + `transfer_trial_bottles_to_customer`;
  * EXCEPT when the account may already have been settled by hand: a shared-place case on any of its orders, or any
    `RETURN_ON_DELIVERY` / `STANDALONE_COLLECTION` bottle row since `converted_at`. Those are reported under
    `skipped_maybe_settled` and never written (no double +N); the admin decides.
Unconverted handed-off try-outs whose phone already has an order are reported under
`report_unconverted_with_orders`, never written.

Dry run by default; the result is JSON on stdout. Run on prod dry run first, then apply:

    docker compose exec -T business_app python - < scripts/backfill_tryout_bottle_transfers.py            # dry run
    docker compose exec -T business_app python - --apply < scripts/backfill_tryout_bottle_transfers.py    # write

(`python -` keeps the flags in `sys.argv[1:]`.) Idempotent: a moved try-out has a `TRANSFER` row and is skipped.
"""

import json
import sys
from decimal import Decimal
from typing import Dict, List

SETTLING_EVENTS = ("RETURN_ON_DELIVERY", "STANDALONE_COLLECTION")


def _settled_reasons(tryout) -> List[str]:
    """Why this converted account may already have been settled by hand (empty = safe to move)."""
    from business_app.models.bottle import BottleLedger
    from business_app.models.order import Order
    from business_app.models.shared_place_case import SharedPlaceCase
    from shared.enums import BottleLedgerEventType

    user_id = tryout.converted_user_id
    reasons: List[str] = []
    has_case = (
        SharedPlaceCase.query.join(Order, SharedPlaceCase.order_id == Order.id).filter(Order.user_id == user_id).first()
    )
    if has_case is not None:
        reasons.append("shared_place_case")
    returns = BottleLedger.query.filter(
        BottleLedger.user_id == user_id,
        BottleLedger.event_type.in_([BottleLedgerEventType[name] for name in SETTLING_EVENTS]),
    )
    if tryout.converted_at is not None:
        returns = returns.filter(BottleLedger.occurred_at >= tryout.converted_at)
    if returns.first() is not None:
        reasons.append("bottle_return_since_conversion")
    return reasons


def _row(tryout, **extra) -> Dict:
    return {"tryout_id": tryout.id, "tryout_number": tryout.tryout_number, "user_id": tryout.converted_user_id, **extra}


def plan_backfill() -> Dict[str, List[dict]]:
    """What the backfill would do. Reads only."""
    from sqlalchemy.orm import selectinload

    from business_app.models.order import Order
    from business_app.models.tryout import ProductTryout
    from business_app.models.user import User
    from business_app.services.tryout_service import TryoutService
    from business_app.utils.validators import normalize_phone_number
    from shared.enums import TryoutOutcome, TryoutStatus

    plan: Dict[str, List[dict]] = {"transfer": [], "skipped_maybe_settled": [], "report_unconverted_with_orders": []}

    converted = (
        ProductTryout.query.options(selectinload(ProductTryout.bottle_ledger_entries))
        .filter(ProductTryout.converted_user_id.isnot(None))
        .order_by(ProductTryout.id)
        .all()
    )
    for tryout in converted:
        if TryoutService._was_transferred(tryout):
            continue
        outstanding = TryoutService.get_outstanding_bottles_by_product(tryout)
        units = sum(outstanding.values(), Decimal("0"))
        if units <= 0:
            continue
        reasons = _settled_reasons(tryout)
        if reasons:
            plan["skipped_maybe_settled"].append(_row(tryout, units=float(units), reasons=reasons))
        else:
            plan["transfer"].append(_row(tryout, units=float(units)))

    unconverted = (
        ProductTryout.query.filter(
            ProductTryout.converted_user_id.is_(None),
            ProductTryout.outcome == TryoutOutcome.PENDING,
            ProductTryout.status != TryoutStatus.CANCELLED,
            ProductTryout.handoff_completed_at.isnot(None),
            ProductTryout.first_order_id.is_(None),
        )
        .order_by(ProductTryout.id)
        .all()
    )
    for tryout in unconverted:
        phone = normalize_phone_number(tryout.trial_contact.phone)
        user = User.query.filter_by(phone=phone).first() if phone else None
        if user is not None and Order.query.filter(Order.user_id == user.id).first() is not None:
            plan["report_unconverted_with_orders"].append(
                {"tryout_id": tryout.id, "tryout_number": tryout.tryout_number, "user_id": user.id}
            )
    return plan


def _apply_one(row: dict) -> dict:
    """Move one try-out in its own transaction under its lock; the lock is taken before the book is re-read."""
    from business_app import db
    from business_app.models.tryout import ProductTryout
    from business_app.services.tryout_service import TryoutService
    from business_app.utils.transactions import atomic_transaction

    with atomic_transaction():
        TryoutService._lock_tryout(row["tryout_id"])
        tryout = (
            ProductTryout.query.filter(ProductTryout.id == row["tryout_id"]).populate_existing().one()
        )
        db.session.expire(tryout, ["bottle_ledger_entries", "tasks"])
        address_id = TryoutService.tryout_place_address_id(tryout, row["user_id"])
        moved = TryoutService.transfer_trial_bottles_to_customer(tryout, row["user_id"], address_id, None)
    return {**row, "address_id": address_id, "moved_units": float(moved)}


def run(apply: bool = False) -> Dict:
    """Plan, and with `apply` write each `transfer` row. Returns the plan plus `moved` / `failed` (apply only)."""
    from business_app import db

    plan = plan_backfill()
    result: Dict = {"applied": bool(apply), **plan, "moved": [], "failed": []}
    if not apply:
        return result
    for row in plan["transfer"]:
        try:
            result["moved"].append(_apply_one(row))
        except Exception as exc:  # one try-out failing must not block the rest
            db.session.rollback()
            result["failed"].append({**row, "error": f"{type(exc).__name__}: {exc}"})
    result["transfer"] = plan_backfill()["transfer"]
    return result


def main(argv: List[str]) -> int:
    """Run (inside an app context), print the JSON result; exit status 1 when any try-out failed, so it is not missed."""
    result = run(apply="--apply" in argv)
    print(json.dumps(result, indent=2, default=str))
    if result["failed"]:
        ids = ", ".join(str(row["tryout_id"]) for row in result["failed"])
        print(f"FAILED: {len(result['failed'])} try-out(s) not moved: {ids}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    from business_app import create_app

    app = create_app()
    with app.app_context():
        sys.exit(main(sys.argv[1:]))
