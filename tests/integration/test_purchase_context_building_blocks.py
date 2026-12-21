"""The pieces PurchaseContext is built from (plan 2026-12-21 Task 6; spec 2026-12-15 §5.3, §7 Phase 2).

- `business_account_contract` is the offer half of `get_business_account_balances` with no balance read
  (`get_balance` can INSERT a prepayment account, plan D-b). The balances are built from it, so the old Bank Transfer
  answer the shadow and the parity script read is the menu's own answer.
- `contracts_at_addresses` is the new coverage rule: the live contract bound to each address of the user, the owner
  being the ADDRESS owner, no person gate, one query; the newest wins and an overlap is logged, like
  `contract_for_delivery`.
- `order_rewards_eligible` is the contract half of tier and AquaCoins; `cluster_has_cod_exempt_member` the admin COD
  flag.
"""

import logging
from datetime import UTC, datetime, timedelta

import pytest

from business_app.models.corporate import (
    CorporateContract,
    CorporateContractAddress,
    CorporateContractStatus,
    CorporatePrepaymentAccount,
)
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.services.loyalty_service import LoyaltyService
from shared.enums import CorporateContractTrackingMode, EntitySubtype
from tests.integration.contract_pricing_factory import make_contract, make_workplace
from tests.integration.reorder_reminder_builders import link
from tests.log_capture import captured_records
from tests.unit._scope_money_helpers import make_user
from tests.zone_address_builders import in_zone_address

pytestmark = pytest.mark.integration

CONTRACT_LOG = logging.getLogger("business_app.services.corporate_contract_service")


def _ids(found):
    return {address_id: contract.id for address_id, contract in found.items()}


# --------------------------------------------------------------------------- business_account_contract


@pytest.fixture
def shapes(db, sample_user, user_address, sample_product):
    """The dev shapes: workplace 44 (bound office, unbound home), grocery 53 with its UNITS contract 5 bound to 21,
    an individual whose own address is bound (the person gate refuses it), and the two no-answer inputs."""
    office_user, office = make_workplace(db)
    office_contract, _ = make_contract(db, office_user, sample_product)  # bound to `office` only
    home = in_zone_address(db, office_user.id, title="Uy")  # added after the binding: unbound
    shop_user, shop = make_workplace(db, subtype=EntitySubtype.GROCERY_STORE)
    make_contract(db, shop_user, sample_product)  # UNITS, bound: dev contract 5
    make_contract(db, sample_user, sample_product)  # an individual's bound address
    db.session.commit()
    return {
        "workplace_bound": (office_user, office.id, office_contract.id),
        "workplace_unbound": (office_user, home.id, None),
        "grocery_units_bound": (shop_user, shop.id, None),
        "individual_bound": (sample_user, user_address.id, None),
        "workplace_no_address": (office_user, None, None),
        "no_user": (None, None, None),
    }


@pytest.mark.parametrize(
    "shape",
    [
        "workplace_bound",
        "workplace_unbound",
        "grocery_units_bound",
        "individual_bound",
        "workplace_no_address",
        "no_user",
    ],
)
def test_business_account_contract_is_the_contract_the_balances_row_is_built_from(shapes, shape):
    user, address_id, expected_id = shapes[shape]
    service = CorporateContractService()

    contract = service.business_account_contract(user, delivery_address_id=address_id)
    rows = service.get_business_account_balances(user, delivery_address_id=address_id)

    assert (contract.id if contract is not None else None) == expected_id
    assert [row["contract"]["id"] for row in rows] == ([expected_id] if expected_id else [])


def test_business_account_contract_never_opens_a_prepayment_account(db, sample_product):
    """An AMOUNT contract has no account (make_contract opens one only for UNITS): `get_balance` would INSERT one."""
    office_user, office = make_workplace(db)
    contract, _ = make_contract(db, office_user, sample_product, tracking_mode=CorporateContractTrackingMode.AMOUNT)
    assert CorporatePrepaymentAccount.query.count() == 0

    found = CorporateContractService().business_account_contract(office_user, delivery_address_id=office.id)

    assert found.id == contract.id
    assert not (db.session.new or db.session.dirty)
    assert CorporatePrepaymentAccount.query.count() == 0


# --------------------------------------------------------------------------- contracts_at_addresses


def test_one_query_answers_every_address_of_the_user(db, sample_product, count_queries):
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product, bind=False)
    home = in_zone_address(db, user.id, title="Uy")
    depot = in_zone_address(db, user.id, title="Ombor")
    CorporateContractService().set_contract_addresses(contract.id, [office.id, depot.id])
    db.session.commit()
    # Read the ids before counting: after the commit the rows are expired, and a refresh would be counted.
    user_id, contract_id, ids = user.id, contract.id, [office.id, home.id, depot.id]
    service = CorporateContractService()

    with count_queries() as counter:
        found = service.contracts_at_addresses(user_id, ids)

    assert _ids(found) == {ids[0]: contract_id, ids[2]: contract_id}
    assert counter.count == 1


def test_an_individuals_bound_address_is_covered_there_is_no_person_gate(db, sample_user, user_address, sample_product):
    contract, _ = make_contract(db, sample_user, sample_product)
    service = CorporateContractService()

    assert _ids(service.contracts_at_addresses(sample_user.id, [user_address.id])) == {user_address.id: contract.id}
    assert service.contract_for_delivery(sample_user.id, user_address.id) is None  # the old rule's person gate


def test_another_users_address_is_never_answered(db, sample_user, sample_product):
    office_user, office = make_workplace(db)
    make_contract(db, office_user, sample_product)

    assert CorporateContractService().contracts_at_addresses(sample_user.id, [office.id]) == {}


def test_the_owner_is_the_address_owner_not_the_contract_owner(db, sample_user, user_address, sample_product):
    """A binding written around CONTRACT_ADDRESS_FOREIGN (pre-flight P13): B's contract on A's address."""
    office_user, _ = make_workplace(db)
    contract, _ = make_contract(db, office_user, sample_product, bind=False)
    db.session.add(CorporateContractAddress(contract_id=contract.id, address_id=user_address.id))
    db.session.commit()
    service = CorporateContractService()

    assert _ids(service.contracts_at_addresses(sample_user.id, [user_address.id])) == {user_address.id: contract.id}
    assert service.contracts_at_addresses(office_user.id, [user_address.id]) == {}


NOT_IN_FORCE = {
    "draft": lambda c: setattr(c, "status", CorporateContractStatus.DRAFT),
    "suspended": lambda c: setattr(c, "status", CorporateContractStatus.SUSPENDED),
    "terminated": lambda c: setattr(c, "status", CorporateContractStatus.TERMINATED),
    "deactivated": lambda c: setattr(c, "is_active", False),
    "ended": lambda c: setattr(c, "end_date", datetime.now(UTC) - timedelta(hours=1)),
    "not_started": lambda c: setattr(c, "start_date", datetime.now(UTC) + timedelta(days=1)),
}


@pytest.mark.parametrize("state", list(NOT_IN_FORCE))
def test_a_contract_not_in_force_covers_nothing(db, sample_product, state):
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product)
    NOT_IN_FORCE[state](contract)
    db.session.commit()

    assert CorporateContractService().contracts_at_addresses(user.id, [office.id]) == {}


def test_at_reads_the_contract_in_force_at_that_instant(db, sample_product):
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product)
    contract.start_date = datetime.now(UTC) + timedelta(days=1)
    db.session.commit()
    service = CorporateContractService()

    assert service.contracts_at_addresses(user.id, [office.id]) == {}
    in_two_days = datetime.now(UTC) + timedelta(days=2)
    assert _ids(service.contracts_at_addresses(user.id, [office.id], at=in_two_days)) == {office.id: contract.id}


@pytest.mark.parametrize("case", ["newer_start_wins", "same_start_higher_id_wins"])
def test_two_live_contracts_at_one_address_the_newest_wins_and_one_error_is_logged(db, sample_product, case):
    """Data written around the overlap refusal (pre-flight P14). The pick is `contract_for_delivery`'s."""
    user, office = make_workplace(db)
    first, _ = make_contract(db, user, sample_product, bind=False)
    second, _ = make_contract(db, user, sample_product, bind=False)
    start = datetime.now(UTC) - timedelta(days=3)
    if case == "newer_start_wins":
        first.start_date, second.start_date, winner = start + timedelta(days=2), start, first
    else:
        first.start_date, second.start_date, winner = start, start, second
    db.session.add_all([CorporateContractAddress(contract_id=c.id, address_id=office.id) for c in (first, second)])
    db.session.commit()
    service = CorporateContractService()

    with captured_records(CONTRACT_LOG) as records:
        found = service.contracts_at_addresses(user.id, [office.id])

    errors = [r for r in records if r.levelno == logging.ERROR]
    assert _ids(found) == {office.id: winner.id}
    assert len(errors) == 1
    assert f"address_id={office.id}" in errors[0].getMessage()
    assert service.contract_for_delivery(user.id, office.id).id == winner.id


# --------------------------------------------------------------------------- the rewards rule and the COD flag


@pytest.mark.parametrize(
    "contract,expected",
    [
        (None, True),
        (CorporateContract(is_loyalty_points_eligible=True), True),
        (CorporateContract(is_loyalty_points_eligible=False), False),
        # The flag alone decides; a placed order's snapshot may be terminated.
        (CorporateContract(is_loyalty_points_eligible=True, status=CorporateContractStatus.TERMINATED), True),
    ],
    ids=["personal", "flagged", "unflagged", "terminated_flagged"],
)
def test_order_rewards_eligible_is_no_contract_or_a_loyalty_flagged_one(db, contract, expected):
    assert LoyaltyService.order_rewards_eligible(contract) is expected


def test_the_admin_cod_flag_is_any_flagged_member_of_the_cluster(db):
    plain, flagged, partner = make_user(db), make_user(db, exempt=True), make_user(db)
    link(db, partner, flagged)
    service = CashCollectionService()

    assert [service.cluster_has_cod_exempt_member(u.id) for u in (plain, flagged, partner)] == [False, True, True]
    # The COD context reads the same helper.
    assert service.get_cod_restriction_context(partner.id)["cod_exempt"] is True
    assert service.get_cod_restriction_context(partner.id)["cod_restriction_reason"] == "customer_is_cod_exempt"
    assert not hasattr(CashCollectionService, "_cluster_has_cod_exempt_member")  # one name, no alias
