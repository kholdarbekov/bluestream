"""Relabel filed Click receipts still recorded as business account (decision batch 2026-12-02, B5).

Background
----------
A business-account payment that consumes marking codes leaves its `PaymentFiscalization` COMPLETED with
`provider_name = "business_account"`. When the admin then moves the order to Click and the customer pays, the Click
receipt is filed on that same record, but before the B5 fix the filing never rewrote `provider_name`. So a FILED Click
receipt still read `business_account`: `click_receipt_filed` answered False, any requeue could file a second receipt,
and a cash-only product added at the door was wrongly refused. The filing now sets `provider_name = "click"`
(`PaymentFiscalizationService.process_click_fiscalization`); this script relabels the rows filed before the fix.

What it selects
---------------
A fiscalization record that is a filed Click receipt but is labelled business account:

* `provider_name = 'business_account'` and `status = 'completed'`,
* its payment's method is Click,
* `provider_receipt_id` is not empty,
* `request_payload.mode` is not `manual_business_account_consumption` (a Click filing overwrites `request_payload`,
  so a record still carrying that mode is a genuine business-account consumption and is left alone).

It sets those records to `click`, and on their USED `OrderItemMarkingCodeAllocation` ledger rows whose
`event_metadata.provider_receipt_id` is that Click receipt id (and whose `provider_name` reads `business_account`) it
sets `event_metadata.provider_name = "click"`. The business-account consumption's own ledger rows stay as they are.
USED rows of those records that read `business_account` but carry a DIFFERENT receipt id (a record filed twice before
the fix: the first filing's rows, and a duplicate tax receipt) are listed as "needs owner review — earlier filing" in
both the dry run and the apply output. They are never written.

Read-only unless `--apply` is given. Prints ids only (no personal data). Idempotent: a second `--apply` finds nothing.

Run (`scripts/` is not mounted into the container, so pipe it via stdin; arguments after `-` reach the script).
Dry run first, read the list, then apply:

    docker compose exec -T business_app python - < scripts/remediate_ba_click_receipt_provider.py
    docker compose exec -T business_app python - --apply < scripts/remediate_ba_click_receipt_provider.py
"""

from __future__ import annotations

import sys

from business_app import create_app, db
from business_app.models.order import OrderItemMarkingCodeAllocation
from business_app.models.payment import Payment, PaymentFiscalization
from shared.enums import FiscalizationStatus, MarkingCodeLedgerEventType, PaymentMethod

BUSINESS_ACCOUNT = PaymentMethod.BUSINESS_ACCOUNT.value
CLICK = PaymentMethod.CLICK.value
MANUAL_BUSINESS_ACCOUNT_CONSUMPTION = "manual_business_account_consumption"


def find_mislabelled() -> list[PaymentFiscalization]:
    """Every filed Click receipt still labelled business account, by id."""
    candidates = (
        PaymentFiscalization.query.join(Payment, Payment.id == PaymentFiscalization.payment_id)
        .filter(
            PaymentFiscalization.provider_name == BUSINESS_ACCOUNT,
            PaymentFiscalization.status == FiscalizationStatus.COMPLETED,
            Payment.payment_method == PaymentMethod.CLICK,
            PaymentFiscalization.provider_receipt_id.isnot(None),
            PaymentFiscalization.provider_receipt_id != "",
        )
        .order_by(PaymentFiscalization.id)
        .all()
    )
    # The JSON mode test is done here, not in SQL, so it reads the same on PostgreSQL and on the SQLite test DB.
    return [
        record
        for record in candidates
        if (record.request_payload or {}).get("mode") != MANUAL_BUSINESS_ACCOUNT_CONSUMPTION
    ]


def _ledger_rows(
    records: list[PaymentFiscalization],
) -> tuple[list[OrderItemMarkingCodeAllocation], list[OrderItemMarkingCodeAllocation]]:
    """The records' USED ledger rows stamped business account, split in two:

    * to relabel: the rows the record's Click filing wrote, carrying its current Click receipt id;
    * needs owner review (earlier filing): rows carrying ANOTHER non-empty receipt id. A record filed twice before the
      fix holds the second receipt id, so the first filing's rows (and a duplicate tax receipt) show up here. They are
      only listed, never written.

    The record's own business-account consumption rows carry no receipt id and are in neither list."""
    receipt_by_record = {record.id: record.provider_receipt_id for record in records}
    if not receipt_by_record:
        return [], []
    rows = (
        OrderItemMarkingCodeAllocation.query.filter(
            OrderItemMarkingCodeAllocation.payment_fiscalization_id.in_(receipt_by_record),
            OrderItemMarkingCodeAllocation.action == MarkingCodeLedgerEventType.USED,
        )
        .order_by(OrderItemMarkingCodeAllocation.id)
        .all()
    )
    to_relabel, earlier_filing = [], []
    for row in rows:
        metadata = row.event_metadata or {}
        if metadata.get("provider_name") != BUSINESS_ACCOUNT or not metadata.get("provider_receipt_id"):
            continue
        if metadata["provider_receipt_id"] == receipt_by_record[row.payment_fiscalization_id]:
            to_relabel.append(row)
        else:
            earlier_filing.append(row)
    return to_relabel, earlier_filing


def remediate(*, apply: bool) -> dict:
    """Find the mislabelled records and their ledger rows; relabel them `click` and commit only when `apply`.
    `earlier_filing_ledger_row_ids` is read-only output for the owner to review; it is never written."""
    records = find_mislabelled()
    rows, earlier_filing = _ledger_rows(records)
    if apply:
        for record in records:
            record.provider_name = CLICK
        for row in rows:
            # A new dict: the JSON column does not track in-place changes.
            row.event_metadata = {**(row.event_metadata or {}), "provider_name": CLICK}
        db.session.commit()
    return {
        "fiscalization_ids": [record.id for record in records],
        "ledger_row_ids": [row.id for row in rows],
        "earlier_filing_ledger_row_ids": [row.id for row in earlier_filing],
        "applied": apply,
    }


def main() -> None:
    apply = "--apply" in sys.argv[1:]
    app = create_app()
    with app.app_context():
        result = remediate(apply=apply)
        mode = "APPLIED" if result["applied"] else "DRY RUN (nothing written; re-run with --apply)"
        verb = "relabelled" if result["applied"] else "to relabel"
        print(f"{mode}: {len(result['fiscalization_ids'])} fiscalization record(s) {verb} to click")
        print(f"  payment_fiscalizations.id: {result['fiscalization_ids']}")
        print(f"  order_item_marking_code_allocations.id: {result['ledger_row_ids']}")
        print(
            "  needs owner review — earlier filing (left as business_account), order_item_marking_code_allocations.id: "
            f"{result['earlier_filing_ledger_row_ids']}"
        )


if __name__ == "__main__":
    main()
