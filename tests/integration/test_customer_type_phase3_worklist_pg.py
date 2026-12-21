"""The Phase 3 worklist on a migrated Postgres (plan 2026-12-21 Phase 3, Task 8; O1b, R7). It writes nothing; every
row carries ids and codes only; `done` comes from the production rules it imports."""

import csv
import io
import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from flask import current_app
from sqlalchemy import text

import scripts.customer_type_phase3_worklist as worklist
from business_app.models.corporate import CorporateContractAddress, CorporateContractStatus
from business_app.models.order import Order
from business_app.models.product import Product, ProductCategory
from business_app.models.user import User, UserAddress
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.utils.read_only_guard import WriteAttempted, read_only_guard
from shared.enums import EntitySubtype, OrderStatus, UserType
from tests.integration.staff_departure_builders import every_row
from tests.integration.test_contract_address_admin_api import _bank_transfer_subscription
from tests.integration.test_customer_kind_parity_script_pg import _contract, _person

pytestmark = pytest.mark.integration


def _run(**kwargs):
    with read_only_guard():
        return worklist.build_worklist(**kwargs)


def _keys(result, section):
    return {row["key"]: row for row in result["sections"][section]}


def _product(db):
    """One water product, as `sample_product` builds it (tests/conftest.py:825-842); `pg_db` has no such fixture."""
    category = ProductCategory(name="Water", description="Water", is_active=True)
    db.session.add(category)
    db.session.flush()
    product = Product(
        name="Pure Water 19L",
        category_id=category.id,
        size="19L",
        volume=19.0,
        volume_unit="L",
        base_price=Decimal("15000.00"),
        stock_quantity=100,
        is_active=True,
        created_at=datetime.now(UTC),
    )
    db.session.add(product)
    db.session.commit()
    return product


@pytest.fixture
def world(pg_db):
    current_app.config["REDIS_URL"] = os.environ["REDIS_URL"]
    shop, shop_place = _person(pg_db, user_type=UserType.ENTITY, subtype=EntitySubtype.WORKPLACE, company="Shop")
    bound = _contract(pg_db, shop, bind_to=shop_place)
    other_place = UserAddress(
        user_id=shop.id,
        title="Depot",
        full_address="x",
        street_address="x",
        city="Tashkent",
        latitude=41.3,
        longitude=69.2,
    )
    pg_db.session.add(other_place)
    pg_db.session.flush()
    pg_db.session.add(
        Order(
            order_number=f"WL-{uuid4().hex[:8]}",
            user_id=shop.id,
            status=OrderStatus.DELIVERED,
            subtotal=Decimal("1"),
            total_amount=Decimal("1"),
            delivery_address_id=other_place.id,
            order_source="telegram",
            created_at=datetime.now(UTC) - timedelta(days=3),
        )
    )
    nameless, _ = _person(pg_db, user_type=UserType.ENTITY, subtype=None, company="Nameless")
    units = _contract(pg_db, nameless)
    driver, _ = _person(pg_db, user_type=UserType.INDIVIDUAL, staff_roles=["delivery_driver"])
    staffs = _contract(pg_db, driver)
    plain, plain_place = _person(pg_db, user_type=UserType.INDIVIDUAL)
    dormant = _contract(pg_db, plain, bind_to=plain_place)  # P4: an individual's address on a live contract
    bare, _ = _person(pg_db, user_type=UserType.ENTITY, subtype=EntitySubtype.WORKPLACE, company="Bare")  # P6
    product = _product(pg_db)
    pg_db.session.commit()
    at_contract = _bank_transfer_subscription(shop, product, shop_place)  # P12: bound, offered both ways
    off_contract = _bank_transfer_subscription(shop, product, other_place)  # P12: unbound, offered neither way
    return dict(
        shop=shop,
        bound=bound,
        other_place=other_place,
        nameless=nameless,
        units=units,
        staffs=staffs,
        plain=plain,
        plain_place=plain_place,
        dormant=dormant,
        bare=bare,
        product=product,
        at_contract=at_contract,
        off_contract=off_contract,
    )


def test_sections_and_done(pg_db, world):
    result = _run()

    p4 = _keys(result, "p4")[f"p4:{world['dormant'].id}:{world['plain_place'].id}"]
    assert (p4["contract_id"], p4["address_id"], p4["address_owner_id"], p4["owner_user_type"], p4["done"]) == (
        world["dormant"].id,
        world["plain_place"].id,
        world["plain"].id,
        "individual",
        False,
    )
    p5 = _keys(result, "p5")[f"p5:{world['shop'].id}:{world['other_place'].id}"]
    assert (p5["orders"], p5["done"]) == (1, False)
    p6 = _keys(result, "p6")[f"p6:{world['bare'].id}"]
    assert (p6["has_company"], p6["has_tax_id"], p6["done"]) == (True, False, False)
    assert f"p6:{world['shop'].id}" not in _keys(result, "p6")
    p7 = _keys(result, "p7")[f"p7:{world['nameless'].id}"]
    assert (p7["open_contracts"], p7["suggested_subtype"], p7["has_company"], p7["has_tax_id"], p7["done"]) == (
        1,
        "workplace",
        True,
        False,
        False,
    )
    p12 = _keys(result, "p12")
    at, off = p12[f"p12:{world['at_contract'].id}"], p12[f"p12:{world['off_contract'].id}"]
    assert (at["old_offer"], at["new_offer"], at["live_contract_id"], at["done"]) == (
        True,
        True,
        world["bound"].id,
        True,
    )
    assert (off["old_offer"], off["new_offer"], off["live_contract_id"], off["done"]) == (False, False, None, False)
    staff = _keys(result, "staff_owned")[f"staff:{world['staffs'].id}"]
    assert (staff["reason"], staff["live"], staff["done"]) == ("staff", True, False)
    dormant = _keys(result, "staff_owned")[f"staff:{world['dormant'].id}"]
    assert (dormant["reason"], dormant["bound_addresses"]) == ("contact_not_entity", 1)
    legal = _keys(result, "legal")[f"legal:{world['bound'].id}"]
    assert "legal_name_missing" in legal["findings"] and legal["done"] is False
    assert f"staff:{world['units'].id}" not in _keys(result, "staff_owned")
    assert result["counts"]["error"] == 0


def test_binding_the_address_marks_the_p5_row_done(pg_db, world):
    pg_db.session.add(CorporateContractAddress(contract_id=world["bound"].id, address_id=world["other_place"].id))
    pg_db.session.commit()
    assert _keys(_run(), "p5")[f"p5:{world['shop'].id}:{world['other_place'].id}"]["done"] is True


def test_ending_the_staff_contract_marks_it_done_and_previous_rows_gone(pg_db, world):
    first = _run()
    world["staffs"].status = CorporateContractStatus.TERMINATED
    world["nameless"].entity_subtype = EntitySubtype.WORKPLACE
    pg_db.session.commit()

    second = worklist.mark_gone(_run(), first)

    assert _keys(second, "staff_owned")[f"staff:{world['staffs'].id}"]["done"] is True
    gone = _keys(second, "p7")[f"p7:{world['nameless'].id}"]
    assert (gone["done"], gone["gone"]) == (True, True)


def test_a_row_that_raises_is_an_error_row_and_nothing_is_written(pg_db, world):  # Review Focus 5
    """A P13-shaped binding: a Bank Transfer subscription at an address another user owns."""
    stranger, stranger_place = _person(pg_db, user_type=UserType.INDIVIDUAL)
    subscription = _bank_transfer_subscription(world["shop"], world["product"], stranger_place)
    before = every_row(pg_db)

    result = _run()

    assert every_row(pg_db) == before
    row = _keys(result, "p12")[f"p12:{subscription.id}"]
    assert (row["error"], row["done"]) == ("ValidationError", False)
    assert result["counts"]["error"] == 1


def test_main_prints_ids_and_codes_only_and_exits_by_error_count(pg_db, world, capsys):
    assert worklist.main(["--csv"]) == 0
    printed = capsys.readouterr().out
    rows = list(csv.DictReader(io.StringIO(printed)))
    assert rows and set(rows[0]) == {"section", "key", "done", "gone", "error", "detail"}
    for word in ("Shop", "Nameless", "Bare", "Street 1", world["shop"].phone):
        assert word not in printed
    assert json.loads(rows[0]["detail"]) is not None
    assert pg_db.session.execute(text("SELECT 1")).scalar() == 1  # the session is usable after the guard


def test_main_marks_the_previous_runs_fixed_rows_gone(pg_db, world, tmp_path, capsys):
    previous = tmp_path / "previous.json"
    assert worklist.main([]) == 0
    previous.write_text(capsys.readouterr().out)
    world["nameless"].entity_subtype = EntitySubtype.WORKPLACE
    pg_db.session.commit()

    assert worklist.main(["--previous", str(previous)]) == 0

    printed = json.loads(capsys.readouterr().out)
    gone = {row["key"]: row for row in printed["sections"]["p7"]}[f"p7:{world['nameless'].id}"]
    assert (gone["done"], gone["gone"]) == (True, True)
    assert printed["counts"]["p7"]["done"] >= 1


def test_a_user_whose_subscriptions_cannot_be_read_is_one_error_row(pg_db, world, monkeypatch):  # E26, F10
    other, other_place = _person(pg_db, user_type=UserType.ENTITY, subtype=EntitySubtype.WORKPLACE, company="Other")
    other_subscription = _bank_transfer_subscription(other, world["product"], other_place)
    real = CorporateContractService.bank_transfer_subscriptions

    def shop_fails(user_id, **kwargs):
        if user_id == world["shop"].id:
            raise RuntimeError("the read failed")
        return real(user_id, **kwargs)

    monkeypatch.setattr(CorporateContractService, "bank_transfer_subscriptions", staticmethod(shop_fails))
    logged = []
    monkeypatch.setattr(worklist.logger, "warning", lambda *args, **kwargs: logged.append((args, kwargs)))
    before = every_row(pg_db)

    result = _run()

    assert every_row(pg_db) == before
    p12 = _keys(result, "p12")
    failed = p12[f"p12:user:{world['shop'].id}"]
    assert (failed["error"], failed["done"]) == ("RuntimeError", False)
    assert f"p12:{world['at_contract'].id}" not in p12  # the failed user's subscriptions are that one row
    assert f"p12:{other_subscription.id}" in p12  # the next user is still read
    assert result["sections"]["legal"]  # and so is every later section
    assert result["counts"]["error"] == 1
    assert logged == [
        (("customer_type_phase3_worklist_error key=%s", f"p12:user:{world['shop'].id}"), {"exc_info": True})
    ]


def test_main_exits_1_when_a_row_is_an_error_row(pg_db, world, capsys):  # E29
    stranger, stranger_place = _person(pg_db, user_type=UserType.INDIVIDUAL)
    subscription = _bank_transfer_subscription(world["shop"], world["product"], stranger_place)

    assert worklist.main([]) == 1

    printed = json.loads(capsys.readouterr().out)
    assert printed["counts"]["error"] == 1
    assert {row["key"]: row for row in printed["sections"]["p12"]}[f"p12:{subscription.id}"]["error"]


def test_a_read_that_writes_stops_the_run(pg_db, world, monkeypatch):  # E29: never an error row
    def writes(user_id, *_):
        pg_db.session.get(User, user_id).first_name = "Changed"
        pg_db.session.flush()

    monkeypatch.setattr(worklist, "_p7_row", writes)
    before = every_row(pg_db)

    with pytest.raises(WriteAttempted):
        _run()

    assert every_row(pg_db) == before


def test_a_legal_row_whose_findings_do_not_block_is_done(pg_db, world):  # E29, R7
    pg_db.session.execute(
        text(
            "UPDATE corporate_contracts SET legal_name = 'Nameless LLC', legal_form = NULL, tax_id = '123456789' "
            "WHERE id = :id"
        ),
        {"id": world["units"].id},
    )
    pg_db.session.commit()

    row = _keys(_run(), "legal")[f"legal:{world['units'].id}"]

    assert (row["findings"], row["done"]) == (["legal_form_missing"], True)
