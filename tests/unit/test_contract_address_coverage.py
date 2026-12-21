"""THE coverage rule (spec 2026-12-07 §3): a contract applies only at its bound addresses, at most one live contract
per address at a time, and a placed order keeps the contract it recorded."""

from datetime import UTC, datetime, timedelta

import pytest

from business_app.models.user import UserAddress
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.utils.exceptions import ValidationError
from tests.integration.contract_pricing_factory import make_contract, make_workplace
from tests.unit.test_corporate_contract_service import _create_order_with_item


@pytest.fixture
def svc():
    return CorporateContractService()


def _home(db, user):
    address = UserAddress(user_id=user.id, title="Home", full_address="Home 1", city="Tashkent",
                          latitude=41.35, longitude=69.25)
    db.session.add(address)
    db.session.commit()
    return address


def _bind(db, svc, contract, *addresses):
    svc.set_contract_addresses(contract.id, [a.id for a in addresses])
    db.session.commit()


def test_contract_applies_only_at_bound_address(db, svc, sample_product):
    user, office = make_workplace(db)
    home = _home(db, user)
    contract, _ = make_contract(db, user, sample_product, bind=False)
    _bind(db, svc, contract, office)

    assert svc.contract_for_delivery(user.id, office.id).id == contract.id
    assert svc.contract_for_delivery(user.id, home.id) is None


def test_no_address_means_no_contract(db, svc, sample_product):
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product, bind=False)
    _bind(db, svc, contract, office)

    assert svc.contract_for_delivery(user.id, None) is None


def test_unbound_contract_applies_nowhere(db, svc, sample_product):
    user, office = make_workplace(db)
    make_contract(db, user, sample_product, bind=False)

    assert svc.contract_for_delivery(user.id, office.id) is None
    assert svc.bound_contracts_for_user(user.id) == []


def test_ended_contract_does_not_apply(db, svc, sample_product):
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product, bind=False)
    _bind(db, svc, contract, office)
    contract.end_date = datetime.now(UTC) - timedelta(hours=1)
    db.session.commit()

    assert svc.contract_for_delivery(user.id, office.id) is None


def test_contract_for_order_ignores_bindings_after_placement(db, svc, sample_product):
    user, office = make_workplace(db)
    contract, row = make_contract(db, user, sample_product, bind=False)
    _bind(db, svc, contract, office)
    order = _create_order_with_item(user.id, sample_product.id, 2, row.business_account_unit_price,
                                    contract_id=contract.id, contract_product_price_id=row.id)
    order.contract_id = contract.id
    db.session.commit()

    _bind(db, svc, contract)  # unbind every address

    assert svc.contract_for_order(order).id == contract.id
    contract.is_active = False
    db.session.commit()
    assert svc.contract_for_order(order) is None


def test_overlapping_contract_cannot_share_an_address(db, svc, sample_product):
    user, office = make_workplace(db)
    first, _ = make_contract(db, user, sample_product, bind=False)
    second, _ = make_contract(db, user, sample_product, bank=None, cash=None, bind=False)
    _bind(db, svc, first, office)

    with pytest.raises(ValidationError) as exc:
        svc.set_contract_addresses(second.id, [office.id])
    assert exc.value.error_code == "CONTRACT_ADDRESS_OVERLAP"


def test_renewal_after_old_contract_ends_may_share_address(db, svc, sample_product):
    user, office = make_workplace(db)
    old, _ = make_contract(db, user, sample_product, bind=False)
    old.start_date = datetime.now(UTC) - timedelta(days=400)
    old.end_date = datetime.now(UTC) - timedelta(days=2)
    db.session.commit()
    new, _ = make_contract(db, user, sample_product, bind=False)
    _bind(db, svc, old, office)
    _bind(db, svc, new, office)

    assert svc.contract_for_delivery(user.id, office.id).id == new.id


def test_extending_a_contract_into_its_renewal_is_refused(db, svc, sample_product):
    user, office = make_workplace(db)
    old, _ = make_contract(db, user, sample_product, bind=False)
    old.start_date = datetime.now(UTC) - timedelta(days=400)
    old.end_date = datetime.now(UTC) - timedelta(days=2)
    db.session.commit()
    new, new_row = make_contract(db, user, sample_product, bank=None, cash=None, bind=False)
    new_row.is_active = False  # the product rule (one price per product per account) is not what this tests
    db.session.commit()
    _bind(db, svc, old, office)
    _bind(db, svc, new, office)

    with pytest.raises(ValidationError) as exc:
        svc.update_contract(old.id, {"end_date": None})
    assert exc.value.error_code == "CONTRACT_ADDRESS_OVERLAP"


def test_foreign_address_refused(db, svc, sample_product):
    user, _ = make_workplace(db)
    _other, foreign = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product, bind=False)

    with pytest.raises(ValidationError) as exc:
        svc.set_contract_addresses(contract.id, [foreign.id])
    assert exc.value.error_code == "CONTRACT_ADDRESS_FOREIGN"


def test_set_replaces_the_set(db, svc, sample_product):
    user, office = make_workplace(db)
    home = _home(db, user)
    contract, _ = make_contract(db, user, sample_product, bind=False)
    _bind(db, svc, contract, office, home)
    assert svc.contract_address_ids(contract.id) == sorted([office.id, home.id])

    _bind(db, svc, contract, office)

    assert svc.contract_address_ids(contract.id) == [office.id]
    assert svc.is_contract_address(office.id) and not svc.is_contract_address(home.id)


def test_unbound_contracts_lists_active_contracts_without_addresses(db, svc, sample_product):
    user, office = make_workplace(db)
    bound, _ = make_contract(db, user, sample_product, bind=False)
    _bind(db, svc, bound, office)
    other, _ = make_workplace(db)
    unbound, _ = make_contract(db, other, sample_product, bind=False)

    ids = [contract.id for contract in svc.unbound_contracts()]

    assert unbound.id in ids and bound.id not in ids


def test_the_shadow_classifier_reads_the_one_staff_contact_rule(db, svc, sample_product, monkeypatch):
    from business_app.services.corporate_contract_service import CorporateContractService
    from business_app.services.customer_kind_shadow import classify_expected_diff

    owner, office = make_workplace(db)
    contract, _ = make_contract(db, owner, sample_product)
    asked = []
    monkeypatch.setattr(CorporateContractService, "contact_is_staff",
                        staticmethod(lambda contact: asked.append(contact.id) or True))

    tag = classify_expected_diff("bank_transfer_offered", user=owner, address_id=office.id, old=True, new=False,
                                 old_contract_id=contract.id, new_contract_id=None)

    assert (tag, asked) == ("staff_owned_contract", [owner.id])
