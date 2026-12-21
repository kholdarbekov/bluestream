"""PurchaseContext: THE answer for a delivery being placed and for a placed order (plan 2026-12-21 Task 7; spec
2026-12-15 §5.1, §5.3, rulings R9, R10). Phase 2: only the shadow and the parity script read it.

The kind comes from the contract bound to the ADDRESS (owner = address owner, no person gate). The person
contributes only the phone (may order) and the cluster's admin COD flag. Every field is checked over the dev shapes:
an individual, a workplace's office and its unbound home, a shop (AMOUNT), the legacy grocery UNITS contract (dev
contract 5 → workplace + Bank Transfer until Phase 3b, D9), an admin-flagged cluster, no phone, no address, a
foreign address; and an order whose contract has since been terminated.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from business_app.models.corporate import CorporateContractStatus
from business_app.models.order import Order
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.services.purchase_context_service import (
    COD_CAPPED,
    COD_EXEMPT,
    COD_EXEMPT_ADMIN_FLAG,
    COD_EXEMPT_SHOP_CONTRACT,
    REFUSAL_PHONE_REQUIRED,
    PurchaseContext,
    PurchaseContextService,
)
from business_app.utils.exceptions import NotFoundError, ValidationError
from shared.customer_kind import GROCERY_STORE, PERSONAL, WORKPLACE
from shared.enums import CorporateContractTrackingMode, EntitySubtype, OrderStatus
from tests.integration.contract_pricing_factory import make_contract, make_workplace
from tests.integration.reorder_reminder_builders import link
from tests.integration.staff_departure_builders import every_row, forbid_commit
from tests.unit._scope_money_helpers import make_address, make_user
from tests.zone_address_builders import in_zone_address

pytestmark = pytest.mark.integration

OFFICE_NAME, SHOP_NAME, LEGACY_NAME = "Ofis Servis MChJ", "Baraka Market", "Eski Do'kon"


def _bound(db, user, product, legal_name, **kwargs):
    contract, _ = make_contract(db, user, product, **kwargs)
    contract.legal_name = legal_name  # Task 2's column; make_contract builds the row directly
    db.session.commit()
    return contract


@pytest.fixture
def w(db, sample_user, user_address, sample_product):
    office_user, office = make_workplace(db)
    office_contract = _bound(db, office_user, sample_product, OFFICE_NAME)  # UNITS, bound to `office`
    office_home = in_zone_address(db, office_user.id, title="Uy")  # unbound
    shop_user, shop = make_workplace(db, subtype=EntitySubtype.GROCERY_STORE)
    shop_contract = _bound(db, shop_user, sample_product, SHOP_NAME, tracking_mode=CorporateContractTrackingMode.AMOUNT)
    legacy_user, legacy = make_workplace(db, subtype=EntitySubtype.GROCERY_STORE)
    legacy_contract = _bound(db, legacy_user, sample_product, LEGACY_NAME)  # dev contract 5: grocery owner, UNITS
    flagged, partner = make_user(db, exempt=True), make_user(db)
    link(db, partner, flagged)
    partner_home = make_address(db, partner)
    phoneless = make_user(db)
    phoneless.phone = None
    phoneless_home = make_address(db, phoneless)
    db.session.commit()
    return SimpleNamespace(**locals())


def _ctx(kind, contract=None, *, may_order=True, bank=False, cod=(COD_CAPPED, None), rewards=True):
    return PurchaseContext(
        kind=kind,
        business_name=contract.legal_name if contract is not None else None,
        contract=contract,
        may_order=may_order,
        refusal_code=None if may_order else REFUSAL_PHONE_REQUIRED,
        bank_transfer_offered=bank,
        cod_policy=cod[0],
        cod_exempt_reason=cod[1],
        tier_discount_allowed=rewards,
        loyalty_earns=rewards,
    )


SHAPES = {
    "individual_unbound": lambda w: ((w.sample_user, w.user_address.id), _ctx(PERSONAL)),
    "workplace_units_bound": lambda w: (
        (w.office_user, w.office.id),
        _ctx(WORKPLACE, w.office_contract, bank=True, rewards=False),
    ),
    "shop_amount_bound": lambda w: (
        (w.shop_user, w.shop.id),
        _ctx(GROCERY_STORE, w.shop_contract, cod=(COD_EXEMPT, COD_EXEMPT_SHOP_CONTRACT), rewards=False),
    ),
    "legacy_grocery_units_bound": lambda w: (
        (w.legacy_user, w.legacy.id),
        _ctx(WORKPLACE, w.legacy_contract, bank=True, rewards=False),
    ),
    "entity_unbound_address": lambda w: ((w.office_user, w.office_home.id), _ctx(PERSONAL)),
    "admin_flag_cluster": lambda w: (
        (w.partner, w.partner_home.id),
        _ctx(PERSONAL, cod=(COD_EXEMPT, COD_EXEMPT_ADMIN_FLAG)),
    ),
    "no_phone": lambda w: ((w.phoneless, w.phoneless_home.id), _ctx(PERSONAL, may_order=False)),
    "no_address_shop_owner": lambda w: ((w.shop_user, None), _ctx(PERSONAL)),  # R9; capped at home (D6)
}


@pytest.mark.parametrize("shape", list(SHAPES))
def test_for_delivery_answers_every_field_of_each_shape(w, shape):
    (user, address_id), expected = SHAPES[shape](w)

    assert PurchaseContextService.for_delivery(user.id, address_id) == expected


def test_the_admin_flag_wins_over_a_shop_contract(db, w):
    w.shop_user.cod_debt_check_exempt = True
    db.session.commit()

    context = PurchaseContextService.for_delivery(w.shop_user.id, w.shop.id)

    assert (context.kind, context.cod_policy, context.cod_exempt_reason) == (
        GROCERY_STORE,
        COD_EXEMPT,
        COD_EXEMPT_ADMIN_FLAG,
    )


def test_a_loyalty_flagged_contract_keeps_tier_and_aquacoins(db, w):
    w.office_contract.is_loyalty_points_eligible = True
    db.session.commit()

    context = PurchaseContextService.for_delivery(w.office_user.id, w.office.id)

    assert (context.tier_discount_allowed, context.loyalty_earns) == (True, True)


def test_at_is_the_instant_the_contract_is_read_at(w):
    before_it_started = datetime.now(UTC) - timedelta(days=3)  # make_contract starts it a day ago

    assert PurchaseContextService.for_delivery(w.office_user.id, w.office.id, at=before_it_started) == _ctx(PERSONAL)


def test_a_foreign_address_is_refused_by_the_order_rule_in_both_entry_points(w):
    with pytest.raises(ValidationError) as single:
        PurchaseContextService.for_delivery(w.sample_user.id, w.office.id)
    with pytest.raises(ValidationError) as batch:
        PurchaseContextService.resolve_many(w.sample_user.id, [w.user_address.id, w.office.id])

    assert (single.value.error_code, single.value.message) == ("INVALID_DELIVERY_ADDRESS", "Invalid delivery address")
    assert (batch.value.error_code, batch.value.message) == (single.value.error_code, single.value.message)


def test_an_unknown_user_is_not_found(w):
    with pytest.raises(NotFoundError):
        PurchaseContextService.for_delivery(999999, None)


def test_resolve_many_is_for_delivery_for_each_address(w):
    ids = [w.office.id, w.office_home.id]

    assert PurchaseContextService.resolve_many(w.office_user.id, ids) == {
        address_id: PurchaseContextService.for_delivery(w.office_user.id, address_id) for address_id in ids
    }
    assert PurchaseContextService.resolve_many(w.office_user.id, []) == {}


def _queries(db, count_queries, user_id, ids):
    db.session.commit()
    db.session.expunge_all()  # a cold identity map for both runs, so only the shape of the work is counted
    with count_queries() as counter:
        PurchaseContextService.resolve_many(user_id, ids)
    return counter.count


def test_resolve_many_costs_the_same_for_one_address_or_six(db, w, count_queries):
    extra = [in_zone_address(db, w.office_user.id, title=f"Filial {n}") for n in range(4)]
    CorporateContractService().set_contract_addresses(w.office_contract.id, [w.office.id, extra[0].id, extra[1].id])
    user_id, one = w.office_user.id, [w.office.id]
    six = [w.office.id, w.office_home.id, *(a.id for a in extra)]

    small, large = _queries(db, count_queries, user_id, one), _queries(db, count_queries, user_id, six)

    # user, owned ids, contracts, cluster canonical id, cluster members: nothing per address
    assert small == large
    assert large <= 5


# --------------------------------------------------------------------------- for_order


def _order_at(db, user, address, contract):
    order = Order(
        order_number=f"PC-{uuid4().hex[:10]}",
        user_id=user.id,
        status=OrderStatus.PENDING,
        subtotal=Decimal("27000.00"),
        total_amount=Decimal("27000.00"),
        delivery_address_id=address.id,
        order_source="telegram",
    )
    CorporateContractService.stamp_contract(order, contract)  # Task 5: the one writer
    db.session.add(order)
    db.session.commit()
    return order


def test_a_placed_office_order_keeps_its_kind_after_the_contract_ends_but_loses_bank_transfer(db, w):
    order = _order_at(db, w.office_user, w.office, w.office_contract)
    assert PurchaseContextService.for_order(order) == _ctx(WORKPLACE, w.office_contract, bank=True, rewards=False)

    w.office_contract.status = CorporateContractStatus.TERMINATED
    CorporateContractService().set_contract_addresses(w.office_contract.id, [])  # and the address unbound
    db.session.commit()

    assert PurchaseContextService.for_order(order) == _ctx(WORKPLACE, w.office_contract, bank=False, rewards=False)
    assert PurchaseContextService.for_delivery(w.office_user.id, w.office.id) == _ctx(PERSONAL)  # new business


def test_a_placed_shop_order_stays_cod_exempt_while_its_contract_is_suspended(db, w):
    order = _order_at(db, w.shop_user, w.shop, w.shop_contract)
    w.shop_contract.status = CorporateContractStatus.SUSPENDED
    db.session.commit()

    assert PurchaseContextService.for_order(order) == _ctx(
        GROCERY_STORE, w.shop_contract, cod=(COD_EXEMPT, COD_EXEMPT_SHOP_CONTRACT), rewards=False
    )


def test_an_order_with_no_contract_is_personal(db, w):
    order = _order_at(db, w.office_user, w.office_home, None)

    assert PurchaseContextService.for_order(order) == _ctx(PERSONAL)


# --------------------------------------------------------------------------- reads only


def test_no_entry_point_writes_or_commits(db, w):
    order = _order_at(db, w.shop_user, w.shop, w.shop_contract)
    before = every_row(db)

    with forbid_commit(db):
        PurchaseContextService.for_delivery(w.office_user.id, w.office.id)
        PurchaseContextService.for_delivery(w.shop_user.id, None)
        PurchaseContextService.resolve_many(w.legacy_user.id, [w.legacy.id])
        PurchaseContextService.for_order(order)
        assert not (db.session.new or db.session.dirty or db.session.deleted)

    assert every_row(db) == before
