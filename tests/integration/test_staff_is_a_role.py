"""Staff is a role, not a customer type (spec 2026-12-15 §7 Phase 1, §5.8 corrections 5 and 9).

No admin door writes `users.user_type` any more. A customer promoted through any of the four doors the admin panel
uses, or edited through the three staff edit doors, keeps their own type, subtype and company. So an office contract
holder keeps Bank Transfer at their bound address, and a shop's contract order is still charged at delivery. A brand-new
staff account takes the column default (individual) and is staff by its role.

Each door is driven with the form the admin panel sends (test_role_change_ends_sessions) and an admin role-claim token.
A promotion ends the person's logins, so every customer token is minted after it (`_customer_menu` mints per call).
"""

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from business_app import db as _db
from business_app.models.corporate import CorporatePrepaymentEventType
from business_app.models.delivery import DeliveryPerson
from business_app.models.order import Order
from business_app.models.user import User
from business_app.services.staff_service import StaffService
from shared.enums import EntitySubtype, UserRole, UserType
from tests.integration.contract_pricing_factory import make_contract, make_workplace
from tests.integration.reorder_reminder_builders import delivered_order
from tests.integration.test_contract_address_after_placement import (  # noqa: F401  (grocer is a fixture)
    _deliver,
    _ledger,
    _outstanding,
    _place,
    grocer,
)
from tests.integration.test_contract_address_payment_menu import ADMIN_MENU, BANK_TRANSFER, _codes, _customer_menu
from tests.integration.test_role_change_ends_sessions import (
    DELIVERY_PERSONS,
    OPERATORS,
    SALES_AGENTS,
    _delivery_persons_form,
    _operators_form,
    _sales_agents_form,
    _staff_management_roles,
)

pytestmark = pytest.mark.integration

NEW_PHONE = "+998901234592"
MAP_PINS = "/api/v1/admin/customers/map-pins"


@pytest.fixture
def office_customer(db, sample_product):
    """An office contract holder: a workplace entity whose contract is bound to its only address, the office.
    It has a tax id, so a door that clears one is caught by `_customer_type`."""
    user, office = make_workplace(db)
    user.tax_id = "301234567"
    db.session.commit()
    contract, _row = make_contract(db, user, sample_product)
    return user, office, contract


def _send(app, headers, door, person):
    method, url, body = door(person)
    resp = app.test_client().open(url, method=method, headers=headers, json=body)
    assert resp.status_code in (200, 201), resp.get_data(as_text=True)
    return resp


def _reloaded(user_id):
    _db.session.expire_all()
    return User.query.get(user_id)


def _customer_type(user):
    """What a promotion must keep: the stored type and the legal fields that hang off it."""
    return (user.user_type, user.entity_subtype, user.company_name, user.tax_id)


def _assert_still_an_office_customer(app, admin_claim_headers, user_id, office, before):
    person = _reloaded(user_id)
    admin_menu = app.test_client().get(
        f"{ADMIN_MENU.format(person.id)}?delivery_address_id={office.id}", headers=admin_claim_headers
    )
    assert BANK_TRANSFER in _customer_menu(app, person, office)  # a token minted now, after the promotion
    assert BANK_TRANSFER in _codes(admin_menu)
    assert _customer_type(person) == before
    assert StaffService.is_staff(person) is True


# The edit modals' payloads, for the record each one loaded (admin_ui/src/pages/*.js).
def _delivery_person_edit(person):
    """DeliveryPersons.js handleEditorSubmit, editing: the record's own fields sent back."""
    profile = DeliveryPerson.query.filter_by(user_id=person.id).one()
    return "PUT", f"{DELIVERY_PERSONS}/{profile.id}", {
        "full_name": "Test User",
        "phone": person.phone,
        "email": person.email,
        "vehicle_type": None,
        "vehicle_number": None,
        "working_hours_start": "09:00",
        "working_hours_end": "18:00",
        "is_active": True,
        "is_available": True,
    }


def _operator_edit(person):
    """Operators.js handleSubmit, editing."""
    return "PUT", f"{OPERATORS}/{person.id}", {
        "first_name": "Test",
        "last_name": "User",
        "phone": person.phone,
        "email": person.email,
        "status": "active",
        "staff_roles": ["operator"],
    }


def _sales_agent_edit(person):
    """SalesAgents.js handleEditorSubmit, editing: email is sent, and `openEditModal` fills a never-set
    employment type with "employee"."""
    return "PUT", f"{SALES_AGENTS}/{person.id}", {
        "full_name": "Test User",
        "phone": person.phone,
        "email": person.email,
        "districts": [],
        "weekly_new_outlet_target": None,
        "employment_type": "employee",
        "notes": None,
    }


@pytest.mark.parametrize(
    "door",
    [_delivery_persons_form, _operators_form, _sales_agents_form, _staff_management_roles],
    ids=["delivery_persons_form", "operators_form", "sales_agents_form", "staff_management_roles"],
)
def test_promoting_an_office_customer_keeps_bank_transfer_on_their_bound_address(
    app, db, admin_claim_headers, office_customer, door
):
    """Spec §7 Phase 1 Verify: a customer who has a bound contract is promoted and keeps Bank Transfer there."""
    user, office, _contract = office_customer
    before = _customer_type(user)
    assert before[:2] == (UserType.ENTITY, EntitySubtype.WORKPLACE)
    assert BANK_TRANSFER in _customer_menu(app, user, office)  # the pre-state the promotion must not change

    _send(app, admin_claim_headers, door, user)

    _assert_still_an_office_customer(app, admin_claim_headers, user.id, office, before)


@pytest.mark.parametrize(
    "door",
    [_delivery_persons_form, _operators_form, _sales_agents_form, _staff_management_roles],
    ids=["delivery_persons_form", "operators_form", "sales_agents_form", "staff_management_roles"],
)
def test_a_promoted_office_customer_home_pin_shows_on_the_map(app, db, admin_claim_headers, office_customer, door):
    """Spec §7 Phase 1 Verify: promote a customer who has a bound contract; the map endpoint shows their home pin
    (D13, plan O3). The pin keeps its entity type and subtype, because the promotion no longer writes the type."""
    user, office, _contract = office_customer
    delivered_order(db, user, datetime(2026, 8, 1, 7, 0, tzinfo=timezone.utc), address=office)

    _send(app, admin_claim_headers, door, user)

    resp = app.test_client().get(MAP_PINS, headers=admin_claim_headers)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    pins = [p for p in resp.get_json()["data"]["pins"] if p["kind"] == "address" and p["userId"] == user.id]
    assert [(p["addressId"], p["userType"], p["entitySubtype"]) for p in pins] == [
        (office.id, UserType.ENTITY.value, EntitySubtype.WORKPLACE.value)
    ]
    assert StaffService.is_staff(_reloaded(user.id)) is True


@pytest.mark.parametrize(
    "promote, edit",
    [
        (_delivery_persons_form, _delivery_person_edit),
        (_operators_form, _operator_edit),
        (_sales_agents_form, _sales_agent_edit),
    ],
    ids=["delivery_person_edit", "operator_edit", "sales_agent_edit"],
)
def test_editing_a_promoted_customer_keeps_their_type(app, db, admin_claim_headers, office_customer, promote, edit):
    """The edit doors re-stamped the type on every save (staff_service update_delivery_person / update_operator /
    update_sales_agent). A partial fix that deleted only the create writes fails the last assertion block."""
    user, office, _contract = office_customer
    before = _customer_type(user)
    _send(app, admin_claim_headers, promote, user)
    assert _customer_type(_reloaded(user.id)) == before  # the promotion kept it

    _send(app, admin_claim_headers, edit, _reloaded(user.id))

    _assert_still_an_office_customer(app, admin_claim_headers, user.id, office, before)


@pytest.mark.parametrize(
    "door, role",
    [
        (_delivery_persons_form, UserRole.DELIVERY_DRIVER),
        (_operators_form, UserRole.OPERATOR),
        (_sales_agents_form, UserRole.SALES_AGENT),
    ],
    ids=["delivery_persons_form", "operators_form", "sales_agents_form"],
)
def test_a_new_staff_account_is_typed_individual_and_is_staff(app, db, admin_claim_headers, door, role):
    assert User.query.filter_by(phone=NEW_PHONE).first() is None  # the door creates the account

    _send(app, admin_claim_headers, door, SimpleNamespace(phone=NEW_PHONE))

    _db.session.expire_all()
    created = User.query.filter_by(phone=NEW_PHONE).one()
    assert created.role == role
    assert created.user_type == UserType.INDIVIDUAL  # the column default: no door writes the type
    assert StaffService.is_staff(created) is True


def test_the_first_admin_the_cli_creates_is_typed_individual_and_is_staff(app, db):
    """`AuthService.create_admin_user` (the tenth write) is reached by `scripts/admin_cli.py create-admin`.
    `POST /auth/admin/create-user` cannot reach it: it needs an admin, and the creator refuses once one exists."""
    from scripts.admin_cli import create_admin_user

    created = create_admin_user(app, "+998901234593", "First.Admin@example.com", "FirstAdmin123!", "First", "Admin")

    assert created is not None
    admin = _reloaded(created.id)
    assert admin.role == UserRole.ADMIN
    assert admin.user_type == UserType.INDIVIDUAL
    assert StaffService.is_staff(admin) is True


def test_a_promoted_grocery_owners_delivered_shop_order_still_posts_its_charge(
    app, db, admin_user, admin_claim_headers, delivery_driver, grocer, sample_product
):
    """Dev contract 6: a shop owner made a driver. The promotion used to type them staff, so `is_grocery_store` was
    false and `charge_on_delivery` skipped the shop's in-flight contract order."""
    user, branch, _other, contract = grocer
    order = _place(app, user, branch, sample_product, "cash")  # placed as a shop, on its AMOUNT contract
    assert order.contract_id == contract.id

    _send(app, admin_claim_headers, _delivery_persons_form, user)
    _deliver(order.id, admin_user, delivery_driver)

    owner = _reloaded(user.id)
    assert (owner.user_type, owner.entity_subtype) == (UserType.ENTITY, EntitySubtype.GROCERY_STORE)
    total = Decimal(str(Order.query.get(order.id).total_amount))
    [charge] = _ledger(order.id, CorporatePrepaymentEventType.CHARGE)
    assert (charge.contract_id, Decimal(str(charge.amount))) == (contract.id, total)
    assert _outstanding(contract) == total
