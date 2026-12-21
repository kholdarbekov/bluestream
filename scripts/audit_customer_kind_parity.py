"""Decision parity, offline and read-only (spec 2026-12-15 §7 Phase 2): today's answer next to PurchaseContext's.

For every user who owns an address, at each of their addresses and once with no address, it compares the old and the
new answer of: Bank Transfer offered, the contract for the delivery, COD exempt, tier allowed, loyalty earns and may
order; once per user, link eligibility. Old answers come from the functions that decide today; new answers come from
`customer_kind_shadow.new_answer` (PurchaseContext), and every difference is tagged by
`customer_kind_shadow.classify_expected_diff`, the same classifier the live shadow uses. Three self-checks ride along:
the link rule against its SQL twin, the loyalty rule against the bot's SQL mirror, and `resolve_many` against
`for_delivery`; any difference in them is unexplained.

Run on prod exactly as docs/customer_type_phase2_deploy_runbook.md §7 says: the summary and the stderr log go to a
dated directory outside the repo checkout, the CSV is copied there and then removed from the container
(`$PROD exec -T business_app rm -f /tmp/customer_kind_parity.csv`). The CSV holds user ids: delete the copies once the
owner has signed. In short:

    $PROD exec -T business_app python - < scripts/audit_customer_kind_parity.py \\
      > "$OUT/parity_summary.json" 2> "$OUT/parity_stderr.log"; echo "exit=$?"
    $PROD cp business_app:/tmp/customer_kind_parity.csv "$OUT/customer_kind_parity.csv"
    $PROD exec -T business_app rm -f /tmp/customer_kind_parity.csv

Flags (after `python -`): `--csv PATH` (default /tmp/customer_kind_parity.csv) and `--all` (agreeing rows too).

It writes nothing: every transaction of the sweep is READ ONLY (set as each one begins), any flush, commit or Celery
publish raises `WriteAttempted`, and it is rolled back. It never calls `get_balance` (which may insert a prepayment
account); the Bank Transfer offer is read through `business_account_contract`. It runs inside
`customer_kind_shadow.paused()`, so the old functions it calls record nothing for the shadow. The CSV holds ids, the
account's status, decision names, `true`/`false`, contract ids and tags only: no names, phones or addresses. Only
the summary JSON goes to stdout. Exit 1 means at least one unexplained row (tag `none` or `error:<Exception>`). An
account that fails is one `error:` row and is left out of the later checks; the sweep goes on. Within one account
each PurchaseContext is built once per address (`customer_kind_shadow.memoised()`); `batch_vs_single` still builds
its own.
"""

import sys

if __name__ == "__main__":  # start-up prints and log lines go to stderr; only the summary JSON goes to stdout
    _SUMMARY_OUT, sys.stdout = sys.stdout, sys.stderr

import argparse  # noqa: E402
import csv  # noqa: E402
import dataclasses  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
from collections import Counter, defaultdict  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime  # noqa: E402
from typing import Any, Dict, Iterable, List, Optional, Tuple  # noqa: E402
from unittest.mock import patch  # noqa: E402

from celery import Celery  # noqa: E402
from celery.app.task import Task  # noqa: E402
from sqlalchemy import bindparam, event, text  # noqa: E402

from business_app import db  # noqa: E402
from business_app.models.user import User, UserAddress  # noqa: E402
from business_app.services import customer_kind_shadow  # noqa: E402
from business_app.services.cash_collection_service import CashCollectionService  # noqa: E402
from business_app.services.corporate_contract_service import CorporateContractService  # noqa: E402
from business_app.services.customer_kind_shadow import (  # noqa: E402
    DECISIONS,
    NO_EXPECTED_DIFF,
    classify_expected_diff,
    new_answer,
)
from business_app.services.customer_link_service import CustomerLinkService  # noqa: E402
from business_app.services.loyalty_service import LoyaltyService  # noqa: E402
from business_app.services.order_service import OrderService  # noqa: E402
from business_app.services.purchase_context_service import PurchaseContextService  # noqa: E402
from business_app.utils.timezone_utils import get_utc_now  # noqa: E402
from shared.enums import UserStatus  # noqa: E402
from shared.loyalty_eligibility import LOYALTY_ELIGIBLE_SQL  # noqa: E402

logger = logging.getLogger(__name__)
DEFAULT_CSV = "/tmp/customer_kind_parity.csv"
CSV_COLUMNS = (
    "user_id",
    "status",
    "address_id",
    "decision",
    "old",
    "new",
    "contract_old",
    "contract_new",
    "expected_diff",
)
LINK_DECISION = "link_eligible"
PAIR_DECISIONS = tuple(d for d in DECISIONS if d != LINK_DECISION)
LINK_SQL_TWIN = "link_eligible_sql_twin"  # is_eligible_individual_customer vs eligible_individual_customer_clause
LOYALTY_BOT_MIRROR = "loyalty_bot_mirror"  # is_user_loyalty_eligible vs the bot's LOYALTY_ELIGIBLE_SQL
BATCH_VS_SINGLE = "batch_vs_single"  # resolve_many vs for_delivery
ERROR_DECISION = "error"
UNEXPLAINED_ROWS_SHOWN = 50


class WriteAttempted(RuntimeError):
    """The sweep tried to write a row, commit or publish a Celery task. The run stops; nothing was written."""


def _read_only(session, transaction, connection) -> None:
    """after_begin: every transaction the session opens is READ ONLY (on Postgres the SET must come first)."""
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")


def _begin_read_only() -> None:
    """End the open transaction; the next one begins READ ONLY through `_read_only`."""
    db.session.rollback()


@contextmanager
def read_only_guard():
    """Three locks on one door: every transaction begins READ ONLY (an after_begin listener, so a rollback inside the
    sweep cannot open a read-write one) and refuses raw SQL writes; the session refuses any flush and any commit;
    Celery refuses to publish, through `delay` as well as `apply_async` (the suite stubs `delay` itself,
    conftest.py:483)."""

    def _no_flush(session, flush_context, instances):  # SQLAlchemy dispatches before_flush only when rows are pending
        pending = [
            f"{type(o).__name__}#{getattr(o, 'id', None)}" for o in (*session.new, *session.dirty, *session.deleted)
        ]
        raise WriteAttempted(f"flush of {pending}")  # class and id only: no names in the error

    def _no_commit(session):
        if not session.in_nested_transaction():  # a SAVEPOINT release is not a commit (forbid_commit's rule)
            raise WriteAttempted("commit")

    def _no_publish(*args, **kwargs):
        raise WriteAttempted("celery publish")

    event.listen(db.session, "after_begin", _read_only)
    event.listen(db.session, "before_flush", _no_flush)
    event.listen(db.session, "before_commit", _no_commit)
    try:
        with patch.object(Task, "delay", _no_publish), patch.object(Task, "apply_async", _no_publish), patch.object(
            Celery, "send_task", _no_publish
        ):
            _begin_read_only()
            yield
    finally:
        db.session.rollback()
        event.remove(db.session, "after_begin", _read_only)
        event.remove(db.session, "before_flush", _no_flush)
        event.remove(db.session, "before_commit", _no_commit)


def old_answers(user, address_id: Optional[int], at: datetime) -> Dict[str, Tuple[Any, Optional[int]]]:
    """Today's answer for each pair decision, from the functions that decide today (never `get_balance`). The old
    contract id is the one the live shadow records for the same decision (ruling 17: none for COD and may-order)."""
    contracts = CorporateContractService()
    old_contract = contracts.contract_for_delivery(user.id, address_id, at)
    offer = contracts.business_account_contract(user, delivery_address_id=address_id)
    cod = CashCollectionService().get_cod_restriction_context(user.id, delivery_address_id=address_id)
    rewards = LoyaltyService.is_user_loyalty_eligible(user)
    cid = old_contract.id if old_contract is not None else None
    return {
        "bank_transfer_offered": (offer is not None, offer.id if offer is not None else None),
        "contract_for_delivery": (cid, cid),
        "cod_exempt": (bool(cod["cod_exempt"] or cod["is_grocery_store"]), None),
        "tier_allowed": (rewards, cid),
        "loyalty_earns": (rewards, cid),  # the award gate (order_service.py:3544); the per-line amount is unchanged
        "may_order": (OrderService.customer_order_refusal(user) is None, None),
    }


def _cell(value) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    return "" if value is None else str(value)


def _row(user_id, address_id, decision, old, new, contract_old, contract_new, expected_diff, status=None) -> dict:
    """One report row keyed by CSV_COLUMNS; ids stay raw (None in JSON, "" in the CSV). `collect` fills `status`."""
    return dict(
        zip(
            CSV_COLUMNS,
            (
                user_id,
                status,
                address_id,
                decision,
                _cell(old),
                _cell(new),
                _cell(contract_old),
                _cell(contract_new),
                expected_diff,
            ),
        )
    )


def _compared(decision, user, address_id, old, new, old_cid, new_cid) -> dict:
    expected_diff = (
        ""
        if old == new
        else classify_expected_diff(
            decision,
            user=user,
            address_id=address_id,
            old=old,
            new=new,
            old_contract_id=old_cid,
            new_contract_id=new_cid,
        )
    )
    return _row(user.id, address_id, decision, old, new, old_cid, new_cid, expected_diff)


def _batch_key(context) -> Optional[tuple]:
    if context is None:
        return None
    return (context.contract.id if context.contract else None, dataclasses.replace(context, contract=None))


def compare_user(user, address_ids: List[int], at: datetime) -> List[dict]:
    """Every pair decision at each address and with none (R9), the link decision once, then batch vs single."""
    rows = []
    with customer_kind_shadow.memoised():  # one PurchaseContext per address for the six decisions
        for address_id in [*address_ids, None]:
            old = old_answers(user, address_id, at)
            for decision in PAIR_DECISIONS:
                old_value, old_cid = old[decision]
                new_value, new_cid = new_answer(decision, user_id=user.id, address_id=address_id, order_id=None, at=at)
                rows.append(_compared(decision, user, address_id, old_value, new_value, old_cid, new_cid))
    link_old = CustomerLinkService.is_eligible_individual_customer(user)
    link_new = new_answer(LINK_DECISION, user_id=user.id, address_id=None, order_id=None, at=at)[0]
    rows.append(_compared(LINK_DECISION, user, None, link_old, link_new, None, None))
    batch = PurchaseContextService.resolve_many(user.id, address_ids, at)
    for address_id in address_ids:
        same = _batch_key(batch.get(address_id)) == _batch_key(
            PurchaseContextService.for_delivery(user.id, address_id, at)
        )
        rows.append(
            _row(user.id, address_id, BATCH_VS_SINGLE, None, None, None, None, "" if same else NO_EXPECTED_DIFF)
        )
    return rows


def population() -> Tuple[Dict[int, Optional[str]], List[int]]:
    """({user id: status label} for users who own an address and whose status the enum knows, users skipped for an
    unknown status label). Such a row would raise in the ORM's Enum type, so it is read as text first."""
    known = {s.value for s in UserStatus}
    users, skipped = {}, []
    result = db.session.execute(
        text(
            "SELECT DISTINCT a.user_id, CAST(u.status AS TEXT) FROM addresses a JOIN users u ON u.id = a.user_id "
            "ORDER BY 1"
        )
    )
    for user_id, status in result:
        if status is None or status in known:
            users[user_id] = status
        else:
            skipped.append(user_id)
    return users, skipped


def _error_row(user_id, exc) -> dict:
    """One account's failure: logged with its traceback, the transaction restarted, one unexplained row."""
    logger.warning("customer_kind_parity_error user_id=%s", user_id, exc_info=True)
    _begin_read_only()  # a failed statement aborts the Postgres transaction
    return _row(user_id, None, ERROR_DECISION, None, None, None, None, f"error:{type(exc).__name__}")


def twin_rows(user_ids: Iterable[int]) -> List[dict]:
    """The Python rule (old) against its SQL twin (new), one query per twin; any difference is unexplained. An
    account whose rule raises is one `error:` row; the others go on."""
    ids = list(user_ids)
    if not ids:
        return []
    link_sql = {
        row[0]
        for row in db.session.query(User.id).filter(
            User.id.in_(ids), CustomerLinkService.eligible_individual_customer_clause()
        )
    }
    loyalty_sql = {
        row[0]
        for row in db.session.execute(
            text(f"SELECT u.id FROM users u WHERE u.id IN :ids AND {LOYALTY_ELIGIBLE_SQL}").bindparams(
                bindparam("ids", expanding=True)
            ),
            {"ids": ids},
        )
    }
    rows = []
    for user_id in ids:
        try:
            user = db.session.get(User, user_id)
            checks = (
                (LINK_SQL_TWIN, CustomerLinkService.is_eligible_individual_customer(user), user_id in link_sql),
                (LOYALTY_BOT_MIRROR, LoyaltyService.is_user_loyalty_eligible(user), user_id in loyalty_sql),
            )
        except WriteAttempted:
            raise
        except Exception as exc:  # noqa: BLE001 -- one account's failure is a report row, not the sweep's end
            rows.append(_error_row(user_id, exc))
            continue
        for check, old, new in checks:
            rows.append(_row(user_id, None, check, old, new, None, None, "" if old == new else NO_EXPECTED_DIFF))
    return rows


def _unexplained(row) -> bool:
    return row["expected_diff"] == NO_EXPECTED_DIFF or row["expected_diff"].startswith("error:")


def collect(at: datetime) -> Tuple[List[dict], dict]:
    """Every row of the sweep and its summary. One account's failure is an `error:` row, not the end of the sweep."""
    statuses, skipped = population()
    user_ids = list(statuses)
    rows: List[dict] = []
    failed: set = set()
    pairs = 0
    for user_id in user_ids:
        try:
            user = db.session.get(User, user_id)
            address_ids = [
                row[0]
                for row in db.session.query(UserAddress.id)
                .filter(UserAddress.user_id == user_id)
                .order_by(UserAddress.id)
            ]
            pairs += len(address_ids)
            rows.extend(compare_user(user, address_ids, at))
        except WriteAttempted:
            raise
        except Exception as exc:  # noqa: BLE001 -- one account's failure is a report row, not the sweep's end
            failed.add(user_id)
            rows.append(_error_row(user_id, exc))
    rows.extend(twin_rows(u for u in user_ids if u not in failed))  # a failed account is not swept a second time
    for row in rows:
        row["status"] = statuses.get(row["user_id"])
    by_decision: Dict[str, Dict[str, int]] = defaultdict(lambda: {"compared": 0, "mismatched": 0})
    for row in rows:
        by_decision[row["decision"]]["compared"] += 1
        by_decision[row["decision"]]["mismatched"] += bool(row["expected_diff"])
    unexplained = [row for row in rows if _unexplained(row)]
    summary = {
        "at": at.isoformat(),
        "users": len(user_ids),
        "users_skipped_unknown_status": skipped,
        "pairs": pairs,
        "by_decision": dict(by_decision),
        "by_tag": dict(Counter(row["expected_diff"] for row in rows if row["expected_diff"])),
        "unexplained": len(unexplained),
        "unexplained_rows": unexplained[:UNEXPLAINED_ROWS_SHOWN],
    }
    return rows, summary


def main(argv: Optional[List[str]] = None, *, out=None) -> int:
    """Sweep (inside an app context), write the CSV, print the summary JSON; 1 when any row is unexplained."""
    parser = argparse.ArgumentParser(description="Customer-kind decision parity (read-only).")
    parser.add_argument("--csv", default=DEFAULT_CSV, help="where to write the CSV")
    parser.add_argument("--all", action="store_true", help="write agreeing rows too")
    args = parser.parse_args(argv)
    at = get_utc_now()
    with customer_kind_shadow.paused(), read_only_guard():
        rows, summary = collect(at)
    with open(args.csv, "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(row for row in rows if args.all or row["expected_diff"])
    summary["csv"] = args.csv
    print(json.dumps(summary, indent=2, sort_keys=True), file=out or sys.stdout)
    return 1 if summary["unexplained"] else 0


if __name__ == "__main__":
    from business_app import create_app

    with create_app().app_context():
        status = main(sys.argv[1:], out=_SUMMARY_OUT)
    sys.exit(status)
