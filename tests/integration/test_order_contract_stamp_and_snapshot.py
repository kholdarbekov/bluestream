"""The order's contract: one writer, one status-free reader (spec 2026-12-15 §5.1 rules 6-7, §5.3; plan Task 5).

`stamp_contract` writes `orders.contract_id` and nothing else. `order_snapshot_contract` reads it whatever the
contract's status today, so ending a contract never turns a placed shop order into a personal one; the gated
`contract_for_order` stays the answer for new business. Driven through POST /api/v1/orders/ (placement stamps),
the Contracts page's edit (PUT /api/v1/admin/corporate/contracts/<id>) and the Change address window.
"""

from decimal import Decimal

import pytest

from business_app import db as _db
from business_app.models.order import Order, OrderEditHistory
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.services.order_address_change_service import OrderAddressChangeService
from shared.enums import OrderStatus
from tests.integration.contract_pricing_factory import admin_headers, make_contract, make_workplace
from tests.integration.test_contract_address_move import _address, _move, _option, _place, _reload

pytestmark = pytest.mark.integration

EFFECT_KEYS = {"changes", "new_payment_method", "new_total"}


@pytest.fixture
def world(db, sample_product):
    """A workplace whose contract is bound to its office; its home is personal."""
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product)
    return user, office, _address(user, "Home", 41.32), contract


def _edit(app, admin, contract, **changes):
    """The Contracts page's edit body (`buildContractPayload`, no `address_ids`), with `changes` on top."""
    body = {
        "user_id": contract.user_id,
        "contract_number": contract.contract_number,
        "name": contract.name,
        "status": "active",
        "start_date": contract.start_date.date().isoformat(),
        "currency": "UZS",
        "notes": "",
        "is_active": True,
        "is_loyalty_points_eligible": False,
        "allows_debt": False,
        "bank_details": {"account_number": "", "bank_name": "", "mfo": "", "inn": ""},
        **changes,
    }
    return app.test_client().put(
        f"/api/v1/admin/corporate/contracts/{contract.id}", json=body, headers=admin_headers(app, admin)
    )


def test_stamp_contract_writes_the_id_and_runs_no_sql(app, world, count_queries):
    user, _office, _home, contract = world
    contract_id = contract.id  # loads the expired row before counting
    order = Order(
        order_number="ORD-STAMP-1",
        user_id=user.id,
        status=OrderStatus.PENDING,
        subtotal=Decimal("0.00"),
        total_amount=Decimal("0.00"),
        order_source="web",
    )

    with count_queries() as counter:
        CorporateContractService.stamp_contract(order, contract)
        stamped = order.contract_id
        CorporateContractService.stamp_contract(order, None)

    assert (stamped, order.contract_id) == (contract_id, None)
    assert counter.count == 0
    assert order not in _db.session  # a stamp never adds the order


@pytest.mark.parametrize(
    "ended",
    [{"status": "terminated"}, {"status": "suspended"}, {"is_active": False}],
    ids=["terminated", "suspended", "deactivated"],
)
def test_the_snapshot_outlives_the_contract(app, world, sample_product, admin_user, ended):
    user, office, _home, contract = world
    order = _place(app, user, office, sample_product, "cash")
    assert order.contract_id == contract.id  # placement stamped it (W1)

    edited = _edit(app, admin_user, contract, **ended)
    assert edited.status_code == 200, edited.get_data(as_text=True)

    order = _reload(order.id)
    assert CorporateContractService.contract_for_order(order) is None  # new business: gated, as before
    snapshot = CorporateContractService.order_snapshot_contract(order)
    assert snapshot is not None and snapshot.id == contract.id


def test_the_snapshot_of_a_personal_order_or_no_order_is_none(app, world, sample_product):
    user, _office, home, _contract = world
    order = _place(app, user, home, sample_product, "cash")

    assert order.contract_id is None
    assert CorporateContractService.order_snapshot_contract(order) is None
    assert CorporateContractService.order_snapshot_contract(None) is None


def test_the_move_quote_carries_the_contract_it_names_and_publishes_ids_only(app, world, sample_product, admin_user):
    user, office, home, contract = world
    at_home = _place(app, user, home, sample_product, "cash")
    at_office = _place(app, user, office, sample_product, "business_account")
    for order, address, expected in ((at_home, office, contract.id), (at_home, home, None), (at_office, home, None)):
        quote = OrderAddressChangeService.quote_move(order, address)
        assert quote.new_contract_id == expected
        assert (quote.new_contract.id if quote.new_contract is not None else None) == expected

    option = _option(app, admin_user, at_home, office)
    assert set(option["contract_effect"]) == EFFECT_KEYS
    moved = _move(app, admin_user, at_home, office)
    assert moved.status_code == 200, moved.get_data(as_text=True)

    assert _reload(at_home.id).contract_id == contract.id  # W3 stamped it
    history = OrderEditHistory.query.filter_by(order_id=at_home.id).order_by(OrderEditHistory.id.desc()).first()
    assert (history.diff["contract_before"], history.diff["contract_after"]) == (None, contract.id)
    assert set(history.diff["contract_effect"]) == EFFECT_KEYS
