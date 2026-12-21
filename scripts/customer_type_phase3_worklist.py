"""The Phase 3 worklist, offline and read-only (plan 2026-12-21 Phase 3, O1b, R7): every review list with a `done` flag.

Sections (each row: `section`, `key`, `done`, `gone`, then ids, codes, counts and booleans only):

- `p4`: bindings on active contracts whose address owner is not an entity. Listed while not fixed (`done: false`).
- `p5`: entity orders with no contract in the last `--days`, by user and address. Done once the address has a
  contract in force (`contracts_at_addresses`).
- `p6`: entity users with no contract. `p7`: entity users with no subtype, with the subtype their open contracts
  share. Both listed while not fixed; `has_company` / `has_tax_id` true keeps the user off the Individual switch (O15).
- `p12`: Bank Transfer subscriptions. Done when Bank Transfer is offered there by the old rule
  (`business_account_contract`) and by the Phase 4 rule (`PurchaseContextService.for_delivery`).
- `staff_owned`: contracts whose contact is staff (`contact_is_staff`) or not an entity, any status, with what is
  still open on them (`contract_end_preview`). Done when not live and nothing is bound or open.
- `legal`: contracts with a stored legal finding (`stored_legal_findings`). Done when no finding blocks.

Every `done` comes from the production rule it imports; this script decides nothing itself. `--previous` takes an
earlier JSON output and lists its rows that are gone now as `done: true, gone: true`.

It writes nothing: it runs inside `read_only_guard` (READ ONLY transactions; any flush, commit or Celery publish
raises `WriteAttempted`) and `customer_kind_shadow.paused()`. A row whose read raises is an `error` row naming the
exception class (a P12 user whose subscriptions cannot be read is one `p12:user:<id>` error row), its traceback is
logged under the row's key, the transaction is restarted (`begin_read_only`) and the run goes on; exit 1 means at
least one error row. Only the document goes to stdout; log lines carry counts and, per error row, its key and
traceback. Run on prod (docs/customer_type_phase3_runbook.md):

    $PROD exec -T business_app python - < scripts/customer_type_phase3_worklist.py > "$OUT/worklist.json"
    $PROD exec -T business_app python - --csv < scripts/customer_type_phase3_worklist.py > "$OUT/worklist.csv"

Flags (after `python -`): `--days N` (P5 window, default 120), `--previous PATH` (an earlier JSON output, a path
inside the container), `--csv` (CSV instead of JSON).
"""

import sys

if __name__ == "__main__":  # start-up prints and log lines go to stderr; only the worklist goes to stdout
    _OUT, sys.stdout = sys.stdout, sys.stderr

import argparse  # noqa: E402
import csv  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple  # noqa: E402

from sqlalchemy import exists, func  # noqa: E402

from business_app import db  # noqa: E402
from business_app.models.corporate import (  # noqa: E402
    CorporateContract,
    CorporateContractAddress,
    CorporateContractStatus,
)
from business_app.models.order import Order  # noqa: E402
from business_app.models.subscription import Subscription  # noqa: E402
from business_app.models.user import User, UserAddress  # noqa: E402
from business_app.services import customer_kind_shadow  # noqa: E402
from business_app.services.corporate_contract_service import (  # noqa: E402
    BANK_TRANSFER_SUBSCRIPTION_STATUSES,
    CorporateContractService,
)
from business_app.services.purchase_context_service import PurchaseContextService  # noqa: E402
from business_app.utils.read_only_guard import WriteAttempted, begin_read_only, read_only_guard  # noqa: E402
from business_app.utils.timezone_utils import get_utc_now  # noqa: E402
from shared.contract_legal import BLOCKING_STORED_FINDINGS, resolve_contract_legal, stored_legal_findings  # noqa: E402
from shared.customer_kind import kind_for_tracking_mode  # noqa: E402
from shared.enums import PaymentMethod, UserType  # noqa: E402

logger = logging.getLogger(__name__)
SECTIONS = ("p4", "p5", "p6", "p7", "p12", "staff_owned", "legal")
CSV_COLUMNS = ("section", "key", "done", "gone", "error", "detail")
_ROW_HEAD = frozenset(CSV_COLUMNS)


def _value(member) -> Any:
    return getattr(member, "value", member)


def _row(section: str, key: str, done: bool, **fields) -> Dict[str, Any]:
    return {"section": section, "key": key, "done": bool(done), "gone": False, **fields}


def _error_row(section: str, key: str, exc: Exception) -> Dict[str, Any]:
    """The row of a read that raised. The traceback goes to the log under the row's key (ids only, never a name), and
    the transaction restarts (Postgres aborts it after a failed statement)."""
    logger.warning("customer_type_phase3_worklist_error key=%s", key, exc_info=True)
    begin_read_only()
    return {"section": section, "key": key, "done": False, "gone": False, "error": type(exc).__name__}


def _rows(section: str, reads: Iterable[Tuple[str, Callable, tuple]]) -> List[Dict[str, Any]]:
    """One row per `(key, read, args)`: `read(*args)` returns `(done, fields)`, or None when the item does not belong
    in the section. A read that raises is an error row (`_error_row`); the keys and args are ids read before any row
    runs, so a restart loses nothing."""
    rows = []
    for key, read, args in reads:
        try:
            result = read(*args)
        except WriteAttempted:
            raise
        except Exception as exc:  # noqa: BLE001 -- one row's failure is an error row, not the run's end
            rows.append(_error_row(section, key, exc))
            continue
        if result is not None:
            done, fields = result
            rows.append(_row(section, key, done, **fields))
    return rows


def _p4() -> List[Dict[str, Any]]:
    bindings = (
        db.session.query(
            CorporateContractAddress.contract_id, CorporateContractAddress.address_id, User.id, User.user_type
        )
        .join(CorporateContract, CorporateContract.id == CorporateContractAddress.contract_id)
        .join(UserAddress, UserAddress.id == CorporateContractAddress.address_id)
        .join(User, User.id == UserAddress.user_id)
        .filter(
            CorporateContract.is_active.is_(True),
            CorporateContract.status == CorporateContractStatus.ACTIVE,
            User.user_type != UserType.ENTITY,
        )
        .order_by(CorporateContractAddress.contract_id, CorporateContractAddress.address_id)
        .all()
    )
    return [
        _row(
            "p4",
            f"p4:{contract_id}:{address_id}",
            False,
            contract_id=contract_id,
            address_id=address_id,
            address_owner_id=owner_id,
            owner_user_type=_value(user_type),
        )
        for contract_id, address_id, owner_id, user_type in bindings
    ]


def _p5_row(user_id: int, address_id: Optional[int], orders: int, at: datetime):
    wanted = [] if address_id is None else [address_id]  # an order with no address is never covered
    covered = address_id in CorporateContractService().contracts_at_addresses(user_id, wanted, at)
    return covered, dict(user_id=user_id, address_id=address_id, orders=orders)


def _p5(days: int, at: datetime) -> List[Dict[str, Any]]:
    groups = (
        db.session.query(Order.user_id, Order.delivery_address_id, func.count(Order.id))
        .join(User, User.id == Order.user_id)  # orders has two FKs to users: pin the customer's
        .filter(
            User.user_type == UserType.ENTITY,
            Order.contract_id.is_(None),
            Order.created_at > at - timedelta(days=days),
        )
        .group_by(Order.user_id, Order.delivery_address_id)
        .order_by(func.count(Order.id).desc(), Order.user_id, Order.delivery_address_id)
        .all()
    )
    return _rows("p5", ((f"p5:{u}:{a}", _p5_row, (u, a, n, at)) for u, a, n in groups))


def _entity_users(*criteria) -> List[Tuple[int, bool, bool]]:
    """(user id, has company name, has tax ID) of entity users matching `criteria`; "has" = stored, not NULL."""
    return [
        (user_id, company is not None, tax_id is not None)
        for user_id, company, tax_id in db.session.query(User.id, User.company_name, User.tax_id)
        .filter(User.user_type == UserType.ENTITY, *criteria)
        .order_by(User.id)
    ]


def _p6() -> List[Dict[str, Any]]:
    users = _entity_users(~exists().where(CorporateContract.user_id == User.id))
    return [
        _row("p6", f"p6:{user_id}", False, user_id=user_id, has_company=has_company, has_tax_id=has_tax_id)
        for user_id, has_company, has_tax_id in users
    ]


def _p7_row(user_id: int, has_company: bool, has_tax_id: bool):
    modes = [
        mode
        for (mode,) in db.session.query(CorporateContract.tracking_mode).filter(
            CorporateContract.user_id == user_id, CorporateContract.status != CorporateContractStatus.TERMINATED
        )
    ]
    kinds = {kind_for_tracking_mode(mode) for mode in modes}
    return False, dict(
        user_id=user_id,
        open_contracts=len(modes),
        suggested_subtype=kinds.pop() if len(kinds) == 1 else None,
        has_company=has_company,
        has_tax_id=has_tax_id,
    )


def _p7() -> List[Dict[str, Any]]:
    users = _entity_users(User.entity_subtype.is_(None))
    return _rows("p7", ((f"p7:{row[0]}", _p7_row, row) for row in users))


def _p12_row(subscription_id: int, user_id: int, status: str, address_id: Optional[int], at: datetime):
    user = db.session.get(User, user_id)
    old_offer = CorporateContractService().business_account_contract(user, delivery_address_id=address_id) is not None
    context = PurchaseContextService.for_delivery(user_id, address_id, at)
    new_offer = bool(context.bank_transfer_offered)
    return old_offer and new_offer, dict(
        subscription_id=subscription_id,
        user_id=user_id,
        status=status,
        address_id=address_id,
        old_offer=old_offer,
        new_offer=new_offer,
        live_contract_id=context.contract.id if context.contract is not None else None,
    )


def _p12(at: datetime) -> List[Dict[str, Any]]:
    user_ids = [
        user_id
        for (user_id,) in db.session.query(Subscription.user_id)
        .filter(
            Subscription.payment_method == PaymentMethod.BUSINESS_ACCOUNT,
            Subscription.status.in_(BANK_TRANSFER_SUBSCRIPTION_STATUSES),
        )
        .distinct()
        .order_by(Subscription.user_id)
    ]
    subscriptions, failed = [], []
    for user_id in user_ids:  # one user whose read raises is one error row, not the run's end
        try:
            subscriptions.extend(
                (s.id, s.user_id, _value(s.status), s.delivery_address_id, at)
                for s in CorporateContractService.bank_transfer_subscriptions(user_id)
            )
        except WriteAttempted:
            raise
        except Exception as exc:  # noqa: BLE001
            failed.append(_error_row("p12", f"p12:user:{user_id}", exc))
    return failed + _rows("p12", ((f"p12:{row[0]}", _p12_row, row) for row in subscriptions))


def _staff_owned_row(contract_id: int):
    contracts = CorporateContractService()
    contract = db.session.get(CorporateContract, contract_id)
    if contracts.contact_is_staff(contract.user):
        reason = "staff"
    elif contract.user.user_type != UserType.ENTITY:
        reason = "contact_not_entity"
    else:
        return None
    live = contracts.is_live_state(contract.is_active, contract.status)
    preview = contracts.contract_end_preview(contract_id)
    bound, orders, reserves = (len(preview[k]) for k in ("bound_address_ids", "open_orders", "open_reserves"))
    return not live and bound == 0 and orders == 0 and reserves == 0, dict(
        contract_id=contract_id,
        contact_user_id=contract.user_id,
        reason=reason,
        live=live,
        bound_addresses=bound,
        open_orders=orders,
        open_reserves=reserves,
        open_order_ids=[order["id"] for order in preview["open_orders"]],
    )


def _legal_row(contract_id: int):
    contract = db.session.get(CorporateContract, contract_id)
    sources = CorporateContractService().contract_legal_sources(contract)  # the one reader of the bank-details INN
    findings = stored_legal_findings(
        contract_name=contract.name,
        legal_name=contract.legal_name,
        legal_form=contract.legal_form,
        tax_id=contract.tax_id,
        bank_details_inn=sources["bank_details_inn"],
    )
    if not findings:
        return None
    return not set(findings) & BLOCKING_STORED_FINDINGS, dict(
        contract_id=contract_id,
        findings=list(findings),
        source_reasons=list(resolve_contract_legal(**sources).review_reasons),
    )


def _counts(sections: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    """Rows and done rows per section; `error` counts this run's error rows (a gone row is the earlier run's)."""
    counts: Dict[str, Any] = {
        name: {"rows": len(rows), "done": sum(1 for row in rows if row["done"])} for name, rows in sections.items()
    }
    counts["error"] = sum(1 for rows in sections.values() for row in rows if "error" in row and not row["gone"])
    return counts


def build_worklist(*, days: int = 120, at: Optional[datetime] = None) -> Dict[str, Any]:
    """Every section, read inside the caller's `read_only_guard`."""
    at = at or get_utc_now()
    contract_ids = [c for (c,) in db.session.query(CorporateContract.id).order_by(CorporateContract.id)]
    sections = {
        "p4": _p4(),
        "p5": _p5(days, at),
        "p6": _p6(),
        "p7": _p7(),
        "p12": _p12(at),
        "staff_owned": _rows("staff_owned", ((f"staff:{c}", _staff_owned_row, (c,)) for c in contract_ids)),
        "legal": _rows("legal", ((f"legal:{c}", _legal_row, (c,)) for c in contract_ids)),
    }
    return {"generated_at": at.isoformat(), "days": days, "sections": sections, "counts": _counts(sections)}


def mark_gone(current: Dict[str, Any], previous: Dict[str, Any]) -> Dict[str, Any]:
    """`current` plus every row of `previous` whose key is gone from its section, as `done: true, gone: true`."""
    sections = {name: list(current["sections"].get(name, [])) for name in SECTIONS}
    for name in SECTIONS:
        keys = {row["key"] for row in sections[name]}
        sections[name].extend(
            {**row, "done": True, "gone": True}
            for row in previous.get("sections", {}).get(name, [])
            if row["key"] not in keys
        )
    return {**current, "sections": sections, "counts": _counts(sections)}


def _cell(value) -> str:
    return str(value).lower() if isinstance(value, bool) else ("" if value is None else str(value))


def to_csv(worklist: Dict[str, Any]) -> str:
    """One line per row, sections in SECTIONS order; `detail` holds the row's other fields as sorted JSON."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    for name in SECTIONS:
        for row in worklist["sections"].get(name, []):
            detail = {k: v for k, v in row.items() if k not in _ROW_HEAD}
            writer.writerow(
                [_cell(row.get(column)) for column in CSV_COLUMNS[:-1]]
                + [json.dumps(detail, sort_keys=True, default=str)]
            )
    return buffer.getvalue()


def main(argv: Optional[List[str]] = None) -> int:
    """Build the worklist (inside an app context), print it; 1 when any row is an error row."""
    parser = argparse.ArgumentParser(description="Customer-type Phase 3 worklist (read-only).")
    parser.add_argument("--days", type=int, default=120, help="P5 window in days")
    parser.add_argument("--previous", help="an earlier JSON output: its rows that are gone now are marked done")
    parser.add_argument("--csv", action="store_true", help="print CSV instead of JSON")
    args = parser.parse_args(argv)
    with customer_kind_shadow.paused(), read_only_guard():
        worklist = build_worklist(days=args.days)
    if args.previous:
        worklist = mark_gone(worklist, json.loads(Path(args.previous).read_text()))
    logger.info("customer_type_phase3_worklist counts=%s", json.dumps(worklist["counts"], sort_keys=True))
    out = globals().get("_OUT", sys.stdout)
    if args.csv:
        out.write(to_csv(worklist))
    else:
        print(json.dumps(worklist, indent=2, sort_keys=True, default=str), file=out)
    return 1 if worklist["counts"]["error"] else 0


if __name__ == "__main__":
    from business_app import create_app

    with create_app().app_context():
        status = main(sys.argv[1:])
    sys.exit(status)
