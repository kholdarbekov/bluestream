"""The decision-parity script (spec 2026-12-15 §7 Phase 2) on a migrated Postgres. It writes nothing, even where
today's menu read would insert a prepayment account. Every difference in a dev-shaped world carries an owner-approved
tag. One unexplained difference fails the run.

Old answers come from the production functions the script calls. New answers come from PurchaseContext through the
shadow's new_answer. Tags come from classify_expected_diff. Nothing here restates a rule."""

import csv
import io
import json
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from flask import current_app
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import scripts.audit_customer_kind_parity as parity
from business_app.models.corporate import (
    CorporateContract,
    CorporateContractAddress,
    CorporateContractStatus,
    CorporatePrepaymentAccount,
)
from business_app.models.user import User, UserAddress
from business_app.services.customer_kind_shadow import NO_EXPECTED_DIFF, SETTING_KEY
from business_app.tasks.audit_tasks import cleanup_old_audit_logs_task
from shared.enums import CorporateContractTrackingMode, EntitySubtype, UserRole, UserStatus, UserType
from tests.integration.customer_kind_shadow_builders import SHADOW_LOGGER
from tests.integration.staff_departure_builders import every_row, forbid_commit
from tests.log_capture import captured_records

pytestmark = pytest.mark.integration
F, T = "false", "true"


def _person(db, *, user_type, subtype=None, staff_roles=None, company=None):
    """One account with a phone and one address (every dev account that owns an address has a phone)."""
    user = User(
        email=f"parity-{uuid4().hex[:8]}@example.com",
        phone=f"+99895{uuid4().int % 10_000_000:07d}",
        password_hash="x" * 60,
        first_name="Parity",
        last_name="Case",
        user_type=user_type,
        entity_subtype=subtype,
        company_name=company,
        role=UserRole.CUSTOMER,
        staff_roles=staff_roles or [],
        status=UserStatus.ACTIVE,
        is_verified=True,
        created_at=datetime.now(UTC),
    )
    db.session.add(user)
    db.session.flush()
    address = UserAddress(
        user_id=user.id,
        title="Place",
        full_address="Street 1",
        street_address="Street 1",
        city="Tashkent",
        latitude=41.31,
        longitude=69.28,
        is_default=True,
    )
    db.session.add(address)
    db.session.commit()
    return user, address


def _contract(db, owner, *, bind_to=None, prepayment_account=True, started_days_ago=30):
    """An active UNITS contract, not loyalty-eligible (like dev contracts 1-6), bound to `bind_to` when given."""
    contract = CorporateContract(
        user_id=owner.id,
        contract_number=f"P-{uuid4().hex[:10]}",
        name="Parity contract",
        status=CorporateContractStatus.ACTIVE,
        start_date=datetime.now(UTC) - timedelta(days=started_days_ago),
        currency="UZS",
        is_active=True,
        tracking_mode=CorporateContractTrackingMode.UNITS,
    )
    db.session.add(contract)
    db.session.flush()
    if prepayment_account:
        db.session.add(CorporatePrepaymentAccount(contract_id=contract.id, is_active=True))
    if bind_to is not None:
        db.session.add(CorporateContractAddress(contract_id=contract.id, address_id=bind_to.id))
    db.session.commit()
    return contract


@pytest.fixture
def world(pg_db):
    # pg_app is built without the suite's REDIS_URL (precedent test_outlet_pin_lock_order_pg.py:52-54).
    current_app.config["REDIS_URL"] = os.environ["REDIS_URL"]
    grocery, shop = _person(pg_db, user_type=UserType.ENTITY, subtype=EntitySubtype.GROCERY_STORE, company="Shop")
    shop_contract = _contract(pg_db, grocery, bind_to=shop)  # dev 53 / address 21 / contract 5 (P3)
    workplace, office = _person(pg_db, user_type=UserType.ENTITY, subtype=EntitySubtype.WORKPLACE, company="Office")
    _contract(pg_db, workplace)  # dev 44 / contract 4: bound nowhere
    unassigned, unassigned_home = _person(pg_db, user_type=UserType.ENTITY, company="No subtype")  # dev 47 (P7)
    covered, covered_office = _person(pg_db, user_type=UserType.ENTITY, subtype=EntitySubtype.WORKPLACE, company="Cov")
    covered_contract = _contract(pg_db, covered, bind_to=covered_office, prepayment_account=False)  # D-b: P15
    individual, home = _person(pg_db, user_type=UserType.INDIVIDUAL)
    driver, driver_home = _person(pg_db, user_type=UserType.INDIVIDUAL, staff_roles=["delivery_driver"])  # dev 66/67
    return SimpleNamespace(
        grocery=grocery,
        shop=shop,
        shop_contract=shop_contract,
        workplace=workplace,
        office=office,
        unassigned=unassigned,
        unassigned_home=unassigned_home,
        covered=covered,
        covered_office=covered_office,
        covered_contract=covered_contract,
        individual=individual,
        home=home,
        driver=driver,
        driver_home=driver_home,
    )


def _run(tmp_path, *flags):
    out, path = io.StringIO(), tmp_path / "parity.csv"
    code = parity.main(["--csv", str(path), *flags], out=out)
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    return code, json.loads(out.getvalue()), reader.fieldnames, rows


def key(user, address, decision, old, new):
    return (str(user.id), str(address.id) if address is not None else "", decision, old, new)


def test_the_sweep_writes_nothing_even_where_the_menu_read_would(pg_db, world, tmp_path):
    before = every_row(pg_db)

    with forbid_commit(pg_db):
        code, summary, _, rows = _run(tmp_path, "--all")

    assert every_row(pg_db) == before
    assert CorporatePrepaymentAccount.query.filter_by(contract_id=world.covered_contract.id).count() == 0
    assert (summary["users"], summary["pairs"], summary["users_skipped_unknown_status"]) == (6, 6, [])
    assert len(rows) == sum(d["compared"] for d in summary["by_decision"].values())  # --all writes agreeing rows too


def test_with_the_shadow_on_the_sweep_logs_no_shadow_line(pg_db, world, tmp_path, monkeypatch):
    """main runs the sweep inside customer_kind_shadow.paused(): the old functions it calls record nothing, so the
    script's own context exit (its teardown flush) computes nothing a second time and prints no shadow line."""
    app = current_app._get_current_object()
    monkeypatch.setitem(app.config, SETTING_KEY, True)

    with captured_records(SHADOW_LOGGER) as records:
        with app.app_context():  # its exit runs the teardown flush, as the script's create_app().app_context() does
            code, _, _, _ = _run(tmp_path)

    assert code == 0
    assert [r.getMessage() for r in records if r.getMessage().startswith("customer_kind_shadow")] == []


def test_the_guard_refuses_a_row_a_commit_a_raw_write_and_a_publish(pg_db, world):
    before = every_row(pg_db)

    with parity.read_only_guard():
        pg_db.session.add(CorporatePrepaymentAccount(contract_id=world.covered_contract.id, is_active=True))
        with pytest.raises(parity.WriteAttempted):
            pg_db.session.flush()
    with parity.read_only_guard():
        with pytest.raises(parity.WriteAttempted):
            pg_db.session.commit()
    with parity.read_only_guard():
        with pytest.raises(DBAPIError, match="read-only transaction"):
            pg_db.session.execute(text("UPDATE users SET first_name = 'X' WHERE id = :id"), {"id": world.individual.id})
    with parity.read_only_guard():
        with pytest.raises(parity.WriteAttempted):
            cleanup_old_audit_logs_task.delay()

    assert every_row(pg_db) == before


def test_dev_shaped_differences_carry_their_owner_approved_tags(pg_db, world, tmp_path):
    w = world

    code, summary, header, rows = _run(tmp_path)

    assert header == [
        "user_id",
        "status",
        "address_id",
        "decision",
        "old",
        "new",
        "contract_old",
        "contract_new",
        "expected_diff",
    ]
    tags = {(r["user_id"], r["address_id"], r["decision"], r["old"], r["new"]): r["expected_diff"] for r in rows}
    entities = (w.grocery, w.workplace, w.unassigned, w.covered)
    assert set(tags) == {
        key(w.grocery, w.shop, "bank_transfer_offered", F, T),
        key(w.grocery, w.shop, "cod_exempt", T, F),
        key(w.grocery, None, "cod_exempt", T, F),
        *(key(p, None, d, F, T) for p in entities for d in ("tier_allowed", "loyalty_earns", "link_eligible")),
        *(
            key(p, a, d, F, T)
            for p, a in ((w.workplace, w.office), (w.unassigned, w.unassigned_home))
            for d in ("tier_allowed", "loyalty_earns")
        ),
        key(w.unassigned, w.unassigned_home, "may_order", F, T),
        key(w.unassigned, None, "may_order", F, T),
    }  # 21 rows; the individual, the driver and the covered workplace's office agree on everything
    assert tags[key(w.grocery, w.shop, "bank_transfer_offered", F, T)] == "grocery_units_contract"  # D9/P3
    assert tags[key(w.grocery, w.shop, "cod_exempt", T, F)] == "grocery_units_contract"
    assert tags[key(w.grocery, None, "cod_exempt", T, F)] == "shop_owner_home"  # D6
    assert tags[key(w.workplace, w.office, "tier_allowed", F, T)] == "entity_unbound_address"  # D2/D3/P5
    assert tags[key(w.workplace, w.office, "loyalty_earns", F, T)] == "entity_unbound_address"
    assert tags[key(w.unassigned, w.unassigned_home, "may_order", F, T)] == "null_subtype"  # D16/P7
    assert tags[key(w.unassigned, None, "may_order", F, T)] == "null_subtype"
    assert {tags[key(p, None, "link_eligible", F, T)] for p in entities} == {"entity_link_phase5"}
    assert not [t for t in tags.values() if t == NO_EXPECTED_DIFF or t.startswith("error:")]
    bank_row = next(r for r in rows if r["decision"] == "bank_transfer_offered")
    assert (bank_row["contract_old"], bank_row["contract_new"]) == (
        "",
        str(w.shop_contract.id),
    )  # grocery: no offer today
    assert (code, summary["unexplained"], summary["unexplained_rows"]) == (0, 0, [])
    assert {r["status"] for r in rows} == {"active"}  # ruling 21: the owner reads each account's status here


def test_one_unexplained_difference_fails_the_run(pg_db, world, tmp_path, monkeypatch):
    real = parity.old_answers

    def refuses_the_individual_at_home(user, address_id, at):
        answers = real(user, address_id, at)
        if user.id == world.individual.id and address_id == world.home.id:
            answers["may_order"] = (False, answers["may_order"][1])
        return answers

    monkeypatch.setattr(parity, "old_answers", refuses_the_individual_at_home)

    code, summary, _, rows = _run(tmp_path)

    expected = {
        "user_id": world.individual.id,
        "status": "active",
        "address_id": world.home.id,
        "decision": "may_order",
        "old": F,
        "new": T,
        "contract_old": "",
        "contract_new": "",
        "expected_diff": NO_EXPECTED_DIFF,
    }
    assert code == 1
    assert (summary["unexplained"], summary["unexplained_rows"]) == (1, [expected])
    assert [r for r in rows if r["expected_diff"] == NO_EXPECTED_DIFF] == [
        {k: ("" if v is None else str(v)) for k, v in expected.items()}
    ]


def test_a_rollback_inside_the_guard_still_opens_a_read_only_transaction(pg_db, world):
    """Every transaction begins READ ONLY, not only the first: a rollback (an error row's recovery, a service's own
    rollback) cannot open a read-write one."""
    before = every_row(pg_db)

    with parity.read_only_guard():
        pg_db.session.rollback()
        with pytest.raises(DBAPIError, match="read-only transaction"):
            pg_db.session.execute(text("UPDATE users SET first_name = 'X' WHERE id = :id"), {"id": world.individual.id})
        pg_db.session.rollback()
        with pytest.raises(DBAPIError, match="read-only transaction"):
            pg_db.session.execute(text("DELETE FROM addresses WHERE id = :id"), {"id": world.home.id})

    assert every_row(pg_db) == before


def test_an_account_that_keeps_failing_is_one_error_row_and_the_sweep_goes_on(pg_db, world, tmp_path, monkeypatch):
    """The failure recurs in the twin check too: the account is one `error:` row, is not swept a second time, and
    every other account is still compared and written."""
    real = parity.CustomerLinkService.is_eligible_individual_customer

    def breaks_for_the_driver(user):
        if user.id == world.driver.id:
            raise RuntimeError("boom")
        return real(user)

    monkeypatch.setattr(parity.CustomerLinkService, "is_eligible_individual_customer", breaks_for_the_driver)

    with captured_records(parity.logger) as records:
        code, summary, _, rows = _run(tmp_path, "--all")

    driver = [r for r in rows if r["user_id"] == str(world.driver.id)]
    assert [(r["decision"], r["expected_diff"], r["status"]) for r in driver] == [
        ("error", "error:RuntimeError", "active")
    ]
    assert code == 1 and summary["unexplained"] == 1
    assert [r.getMessage() for r in records] == [f"customer_kind_parity_error user_id={world.driver.id}"]
    swept = {r["user_id"] for r in rows if r["decision"] == parity.LINK_SQL_TWIN}
    assert swept == {str(u.id) for u in (world.grocery, world.workplace, world.unassigned, world.covered)} | {
        str(world.individual.id)
    }


def test_a_legacy_staff_typed_customer_is_the_one_untagged_link_row(pg_db, world, tmp_path):
    """Ruling 21: stored type `staff`, role customer, no staff role. link_eligible false→true, tagged none (the
    owner signs it by id, runbook §7); the status column shows the account's status."""
    legacy, _ = _person(pg_db, user_type=UserType.STAFF)

    code, summary, _, rows = _run(tmp_path)

    mine = [r for r in rows if r["user_id"] == str(legacy.id)]
    assert [(r["decision"], r["old"], r["new"], r["expected_diff"], r["status"]) for r in mine] == [
        ("link_eligible", F, T, NO_EXPECTED_DIFF, "active")
    ]
    assert code == 1 and [r["user_id"] for r in summary["unexplained_rows"]] == [legacy.id]


def test_a_binding_whose_owners_differ_is_a_row_not_a_crash(pg_db, world, tmp_path):
    """Pre-flight P13 (must be 0 in production): the workplace's contract bound to the individual's home."""
    _contract(pg_db, world.workplace, bind_to=world.home)

    code, summary, _, rows = _run(tmp_path, "--all")

    at_home = [r for r in rows if r["address_id"] == str(world.home.id)]
    assert {r["decision"] for r in at_home} >= set(parity.PAIR_DECISIONS)
    assert not [r for r in rows if r["decision"] == parity.ERROR_DECISION]
    assert summary["pairs"] == 6


def test_an_address_with_two_live_contracts_compares_the_newest(pg_db, world, tmp_path):
    """Pre-flight P14 (must be 0 in production): both rules pick the newest live contract, so they agree."""
    newer = _contract(pg_db, world.grocery, bind_to=world.shop, started_days_ago=5)

    code, summary, _, rows = _run(tmp_path, "--all")

    [row] = [r for r in rows if r["address_id"] == str(world.shop.id) and r["decision"] == "contract_for_delivery"]
    assert (row["old"], row["new"], row["expected_diff"]) == (str(newer.id), str(newer.id), "")
    assert not [r for r in rows if r["decision"] == parity.ERROR_DECISION]
