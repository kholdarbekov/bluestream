"""The admin user edit and a customer's contracts (plan 2026-12-21 Phase 3, Task 4; O1d, O9, R3), through
PUT /api/v1/admin/users/<id> with the body the Users page builds from the published row (`users_page_save`)."""

import pytest

from business_app import db as _db
from business_app.models.audit import AuditLog
from business_app.models.corporate import CorporateContractStatus
from business_app.models.user import User
from shared.enums import CorporateContractTrackingMode, EntitySubtype, UserType
from tests.integration.contract_pricing_factory import admin_headers, make_contract, make_workplace
from tests.integration.test_admin_user_form_staff_fences import _published, users_page_save

pytestmark = pytest.mark.integration
CODE = "USER_TYPE_CONTRACT_CONFLICT"
ACTIVE, SUSPENDED, TERMINATED = (
    CorporateContractStatus.ACTIVE,
    CorporateContractStatus.SUSPENDED,
    CorporateContractStatus.TERMINATED,
)


def _save(app, admin_user, user, **edits):
    """Users.js: Edit seeds the form from the published row, Save sends it with the admin's edits."""
    headers = admin_headers(app, admin_user)
    body = users_page_save(_published(app, headers, user.id), **edits)
    return app.test_client().put(f"/api/v1/admin/users/{user.id}", json=body, headers=headers)


def _type_rows(user):
    return AuditLog.query.filter_by(
        resource_type="user", resource_id=str(user.id), action="customer_type_changed"
    ).all()


@pytest.fixture
def workplace(db, sample_product):
    user, _office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product)
    return user, contract


def _store(contract, status, is_active):
    contract.status, contract.is_active = status, is_active
    _db.session.commit()


@pytest.mark.parametrize("stored", [(ACTIVE, True), (SUSPENDED, True)])
def test_individual_switch_refused_while_a_contract_is_live(app, admin_user, workplace, stored):
    user, contract = workplace
    _store(contract, *stored)
    resp = _save(app, admin_user, user, user_type="individual")
    body = resp.get_json()
    assert resp.status_code == 400, body
    assert body["errors"] == [
        f"This customer still has live contracts: {contract.contract_number}. End them first "
        '(untick "Contract is active" or terminate them), then change the type.'
    ]
    assert body["data"] == {"error_code": CODE, "details": {"reason": "type_individual", "contract_ids": [contract.id]}}
    _db.session.expire_all()
    stored_user = _db.session.get(User, user.id)
    assert (stored_user.user_type, stored_user.company_name) == (UserType.ENTITY, "Dual Price Co")
    assert _type_rows(user) == []


@pytest.mark.parametrize("stored", [(TERMINATED, True), (ACTIVE, False)])
def test_individual_switch_allowed_once_every_contract_has_ended(app, admin_user, workplace, stored):
    user, contract = workplace
    _store(contract, *stored)
    assert _save(app, admin_user, user, user_type="individual").status_code == 200
    (row,) = _type_rows(user)
    assert row.old_values == {"user_type": "entity", "entity_subtype": "workplace"}
    assert row.new_values == {"user_type": "individual", "entity_subtype": None}


def test_unchanged_individual_with_contracts_saves(app, admin_user, workplace):  # D25 class 2
    user, _contract = workplace
    user.user_type, user.entity_subtype, user.company_name = UserType.INDIVIDUAL, None, None
    _db.session.commit()
    assert _save(app, admin_user, user, user_type="individual").status_code == 200
    assert _type_rows(user) == []


@pytest.mark.parametrize("subtype, is_active", [("grocery_store", True), (None, True), ("grocery_store", False)])
def test_switching_or_clearing_the_subtype_is_refused(app, admin_user, workplace, subtype, is_active):
    """R3: the subtype fence keeps today's set, every contract that is not terminated (a deactivated one too)."""
    user, contract = workplace
    _store(contract, ACTIVE, is_active)
    resp = _save(app, admin_user, user, user_type="entity", entity_subtype=subtype)
    assert resp.status_code == 400
    assert resp.get_json()["errors"] == [
        f"This customer has contracts that are not terminated: {contract.contract_number}. Terminate them first, "
        "then change the business type."
    ]
    assert resp.get_json()["data"]["details"] == {"reason": "subtype_change", "contract_ids": [contract.id]}


def test_a_first_subtype_must_fit_the_contracts(app, admin_user, workplace):  # O9: dev user 47
    user, contract = workplace
    user.entity_subtype = None
    _db.session.commit()
    refused = _save(app, admin_user, user, user_type="entity", entity_subtype="grocery_store")
    assert refused.status_code == 400
    assert refused.get_json()["errors"] == [
        f"Contracts {contract.contract_number} don't fit this business type. Units contracts belong to a workplace, "
        "money contracts to a grocery store."
    ]
    assert refused.get_json()["data"]["details"] == {"reason": "subtype_mode", "contract_ids": [contract.id]}
    assert _save(app, admin_user, user, user_type="entity", entity_subtype="workplace").status_code == 200
    (row,) = _type_rows(user)
    assert (row.old_values["entity_subtype"], row.new_values["entity_subtype"]) == (None, "workplace")


def test_an_amount_contract_fits_a_grocery_store(app, db, admin_user, sample_product):
    user, _office = make_workplace(db, subtype=None)
    make_contract(db, user, sample_product, tracking_mode=CorporateContractTrackingMode.AMOUNT)
    assert _save(app, admin_user, user, user_type="entity", entity_subtype="grocery_store").status_code == 200
    _db.session.expire_all()
    assert _db.session.get(User, user.id).entity_subtype == EntitySubtype.GROCERY_STORE


def test_with_several_contracts_the_individual_switch_lists_only_the_live_ones(app, db, admin_user, sample_product):
    """R3: a deactivated contract does not block the switch, so it is not named; the live ones are, in id order."""
    user, _office = make_workplace(db)
    live, _ = make_contract(db, user, sample_product)
    deactivated, _ = make_contract(db, user, sample_product, bind=False)
    also_live, _ = make_contract(db, user, sample_product, bind=False)
    _store(deactivated, ACTIVE, False)
    resp = _save(app, admin_user, user, user_type="individual")
    body = resp.get_json()
    assert resp.status_code == 400, body
    assert body["data"]["details"] == {"reason": "type_individual", "contract_ids": [live.id, also_live.id]}
    assert f"live contracts: {live.contract_number}, {also_live.contract_number}. End them" in body["errors"][0]
    assert deactivated.contract_number not in body["errors"][0]


def test_a_first_subtype_lists_only_the_contracts_that_do_not_fit(app, db, admin_user, sample_product):  # O9
    user, _office = make_workplace(db, subtype=None)
    units, _ = make_contract(db, user, sample_product, bind=False)
    money, _ = make_contract(db, user, sample_product, tracking_mode=CorporateContractTrackingMode.AMOUNT, bind=False)
    for subtype, misfit, fits in (("grocery_store", units, money), ("workplace", money, units)):
        resp = _save(app, admin_user, user, user_type="entity", entity_subtype=subtype)
        body = resp.get_json()
        assert resp.status_code == 400, body
        assert body["data"]["details"] == {"reason": "subtype_mode", "contract_ids": [misfit.id]}
        assert misfit.contract_number in body["errors"][0] and fits.contract_number not in body["errors"][0]
    assert _type_rows(user) == []
