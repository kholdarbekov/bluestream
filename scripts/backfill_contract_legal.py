"""One-off backfill (spec 2026-12-15 §7 Phase 2; plan 2026-12-21 Task 3): fill corporate_contracts.legal_name,
legal_form and tax_id from the data that already exists, and print the review list (O2: computed, never stored).

Per contract, through shared.contract_legal.resolve_contract_legal (the dual-write's rule):
  * owner: users.company_name, users.tax_id (corporate_contracts.user_id);
  * outlet: the outlet at the contract's FIRST binding (lowest corporate_contract_addresses.id). Approval creates the
    contract at that outlet's address and binds branches later. Every outlet at a bound address counts towards
    `several_outlets`;
  * bank_details->>'inn': compared, never copied (O3).
Fills ONLY columns that are NULL. A fill that would break the tax-ID CHECK is left out and listed under `skipped`.
Prints ids, field names, counts and reason codes: never a name or a tax ID.

Dry run by default (a READ ONLY transaction). After the deploy, dry run first, then apply (runbook
docs/customer_type_phase2_deploy_runbook.md §6; PROD and OUT are set at the top of the runbook: OUT is a directory
outside the repo checkout):

    PROD="docker compose -f docker-compose.yml -f docker-compose.production.yml"
    OUT="$HOME/customer_type_phase2"
    $PROD exec -T business_app python - < scripts/backfill_contract_legal.py > "$OUT/contract_legal_dry_run.json"
    $PROD exec -T business_app python - --apply < scripts/backfill_contract_legal.py > "$OUT/contract_legal_apply.json"

(`python -` keeps the flags in sys.argv[1:].) Needs DATABASE_URL, which the business_app container sets. Imports
SQLAlchemy and shared.contract_legal only, never business_app (spec §7 rules). Exit 1 when anything failed.
"""

import argparse
import json
import os
import sys
from collections import defaultdict

import sqlalchemy as sa

from shared.contract_legal import resolve_contract_legal, tax_id_conforms

LEGAL_FIELDS = ("legal_name", "legal_form", "tax_id")

_CONTRACTS = sa.text(
    "SELECT c.id, c.name, c.legal_name, c.legal_form, c.tax_id, c.bank_details ->> 'inn' AS bank_details_inn, "
    "u.company_name, u.tax_id AS owner_tax_id "
    "FROM corporate_contracts c JOIN users u ON u.id = c.user_id ORDER BY c.id"
)
_BOUND_OUTLETS = sa.text(
    "SELECT b.contract_id, o.legal_form, o.tax_id "
    "FROM corporate_contract_addresses b JOIN outlets o ON o.address_id = b.address_id "
    "ORDER BY b.contract_id, b.id, o.id"  # R11: the order Task 4's create_contract reads them in
)
# COALESCE: a column set since the plan was read is kept, never overwritten.
_FILL = sa.text(
    "UPDATE corporate_contracts SET legal_name = COALESCE(legal_name, :legal_name), "
    "legal_form = COALESCE(legal_form, :legal_form), tax_id = COALESCE(tax_id, :tax_id) WHERE id = :id"
)
_LEGAL_NAME_NULL = sa.text("SELECT id FROM corporate_contracts WHERE legal_name IS NULL ORDER BY id")


def plan(conn) -> list[dict]:
    """One dict per contract, in id order, holding the proposed values and which columns would be filled."""
    outlets_by_contract = defaultdict(list)
    for row in conn.execute(_BOUND_OUTLETS).mappings():
        outlets_by_contract[row["contract_id"]].append(row)
    rows = []
    for contract in conn.execute(_CONTRACTS).mappings():
        outlets = outlets_by_contract.get(contract["id"], [])
        source = outlets[0] if outlets else {}
        legal = resolve_contract_legal(
            contract_name=contract["name"],
            owner_company_name=contract["company_name"],
            owner_tax_id=contract["owner_tax_id"],
            outlet_legal_form=source.get("legal_form"),
            outlet_tax_id=source.get("tax_id"),
            bank_details_inn=contract["bank_details_inn"],
            outlet_count=len(outlets),
        )
        proposed = {field: getattr(legal, field) for field in LEGAL_FIELDS}
        fill = [f for f in LEGAL_FIELDS if contract[f] is None and proposed[f] is not None]
        skipped = []
        for field in ("legal_form", "tax_id"):
            if field not in fill:
                continue
            pair = {f: proposed[f] if f in fill else contract[f] for f in ("legal_form", "tax_id")}
            if not tax_id_conforms(pair["legal_form"], pair["tax_id"]):
                fill.remove(field)
                skipped.append(field)
        rows.append(
            {
                "id": contract["id"],
                **proposed,
                "fields_to_fill": fill,
                "fields_skipped": skipped,
                "review_reasons": list(legal.review_reasons),
            }
        )
    return rows


def _review(rows: list[dict]) -> list[dict]:
    return [{"contract_id": r["id"], "review_reasons": r["review_reasons"]} for r in rows if r["review_reasons"]]


def review_rows(conn) -> list[dict]:
    """Only contracts with at least one reason; ids and codes, never a value."""
    return _review(plan(conn))


def apply(conn, rows: list[dict]) -> dict:
    """Fill each contract's NULL columns; one contract's refusal never blocks the rest."""
    written = {"contracts_updated": 0, "legal_name": 0, "legal_form": 0, "tax_id": 0, "failed": []}
    for row in rows:
        fill = row["fields_to_fill"]
        if not fill:
            continue
        params = {"id": row["id"], **{f: row[f] if f in fill else None for f in LEGAL_FIELDS}}
        try:
            with conn.begin_nested():
                conn.execute(_FILL, params)
        except sa.exc.DBAPIError as exc:
            # Never str(exc): Postgres quotes the failing row's values.
            written["failed"].append(
                {
                    "contract_id": row["id"],
                    "error": type(exc.orig).__name__,
                    "constraint": getattr(getattr(exc.orig, "diag", None), "constraint_name", None),
                }
            )
            continue
        written["contracts_updated"] += 1
        for field in fill:
            written[field] += 1
    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Fill corporate_contracts legal fields (dry run by default).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="the default: read and print, write nothing")
    mode.add_argument("--apply", action="store_true", help="fill the NULL legal columns")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("FAILED: DATABASE_URL is not set", file=sys.stderr)
        return 1
    engine = sa.create_engine(url)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SET LOCAL lock_timeout = '5s'" if args.apply else "SET TRANSACTION READ ONLY"))
            rows = plan(conn)
            result = {
                "applied": args.apply,
                "contracts": len(rows),
                "to_fill": {f: sum(f in r["fields_to_fill"] for r in rows) for f in LEGAL_FIELDS},
                "fills": [{"contract_id": r["id"], "fields": r["fields_to_fill"]} for r in rows if r["fields_to_fill"]],
                "skipped": [
                    {"contract_id": r["id"], "fields": r["fields_skipped"]} for r in rows if r["fields_skipped"]
                ],
                "review": _review(rows),
            }
            if args.apply:
                result["written"] = apply(conn, rows)
            result["legal_name_null_ids"] = list(conn.execute(_LEGAL_NAME_NULL).scalars())
            if args.apply:
                conn.commit()
            else:
                conn.rollback()
    except sa.exc.SQLAlchemyError as exc:
        print(f"FAILED: {type(exc).__name__}", file=sys.stderr)  # never the message: it can quote a row
        return 1
    finally:
        engine.dispose()
    print(json.dumps(result, indent=2))
    failed = result.get("written", {}).get("failed", [])
    if failed:
        ids = ", ".join(str(f["contract_id"]) for f in failed)
        print(f"FAILED: {len(failed)} contract(s) not filled: {ids}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
