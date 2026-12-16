"""D13 / spec §6.11 row 1: a staff member is never linked, grouped, suggested, or given an individual outlet.

Staff is a role (`StaffService.is_staff`). It is never the stored type. Two shapes are driven:
- a customer promoted through the admin's Delivery persons form (`POST /api/v1/admin/staff/delivery-persons`);
- the dev 66/67 shape (typed individual, role customer, a driver role written onto the row, never promoted).
Each refusal goes through the door the admin panel or the staff bot calls. A promotion keeps the customer type, so
the promoted tests prove that the role rule alone keeps the person out. The rule is never restated: every predicate
check imports `StaffService.is_staff` or `CustomerLinkService.is_eligible_individual_customer`.
"""
from itertools import count

import pytest
from flask import current_app

from business_app.models.customer_link import AddressGroup, CustomerLinkEvent
from business_app.models.sales import Outlet
from business_app.models.shared_place_case import SharedPlaceCase
from business_app.models.user import User, UserAddress
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.shared_place.candidates import find_candidates
from business_app.services.staff_service import StaffService
from business_app.tasks.customer_link_tasks import reconcile_customer_link_invariants
from shared.enums import EntitySubtype, UserRole, UserType
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.reorder_reminder_builders import make_customer
from tests.integration.shared_place_builders import customer, driver, empties_at, pinned_address, stop_for
from tests.integration.test_role_change_ends_sessions import _delivery_persons_form
from tests.integration.test_shared_place_detection import _driver_delivers
from tests.integration.test_staff_sales_outlets_api import BOT_PAYLOAD, OUTLETS
from tests.unit.test_outlet_dedupe import FAR, PIN
from tests.unit.test_staff_member_parity import sql_null_staff_roles

pytestmark = pytest.mark.integration

LINK = "/api/v1/admin/users/{}/link"
LINK_SUGGESTIONS = "/api/v1/admin/users/{}/link-suggestions"
PLACE_GROUPS = "/api/v1/admin/place-groups"
GROUP_ADDRESSES = "/api/v1/admin/place-groups/{}/addresses"
ESTATE = "/api/v1/admin/place-group-suggestions"
FOR_CUSTOMER = "/api/v1/admin/users/{}/place-group-suggestions"
_PHONES = count(1)


def _person(db, first_name, **kwargs):
    """A customer with a valid +998 90 mobile: the staff doors look a person up by E.164 phone."""
    return make_customer(db, first_name=first_name, phone=f"+998908810{next(_PHONES):03d}", **kwargs)


def _promote(db, headers, person):
    """The admin's Delivery persons form, typed with the customer's phone: the door attaches the driver role."""
    method, url, body = _delivery_persons_form(person)
    resp = current_app.test_client().open(url, method=method, headers=headers, json=body)
    assert resp.status_code == 201, resp.get_json()
    db.session.expire_all()
    promoted = db.session.get(User, person.id)
    assert promoted.role == UserRole.CUSTOMER and "delivery_driver" in promoted.staff_roles
    assert StaffService.is_staff(promoted) is True
    return promoted


def _data(http, url, headers, **params):
    resp = http.get(url, headers=headers, query_string=params)
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["data"]


def _link_suggestion_ids(http, headers, user_id):
    return [row["user_id"] for row in _data(http, LINK_SUGGESTIONS.format(user_id), headers)["suggestions"]]


def _estate_rows(http, headers, kind):
    return [row["address_ids"] for row in _data(http, ESTATE, headers, kind=kind)]


def _refused(resp, code):
    assert resp.status_code == 400, resp.get_json()
    assert resp.get_json()["data"]["error_code"] == code


def _link(http, headers, primary, secondary):
    return http.post(LINK.format(primary.id), json={"secondaryUserId": secondary.id, "reason": "r"}, headers=headers)


def _group(http, headers, addresses):
    return http.post(PLACE_GROUPS, json={"addressIds": [a.id for a in addresses], "reason": "r"}, headers=headers)


def _individual_outlet(person, point):
    """The staff bot's 🔗 Link on a private customer: an individual outlet joined to the account."""
    return {
        **BOT_PAYLOAD,
        "name": f"{person.first_name} uyi",
        "outlet_type": "individual",
        "class": "C",
        "contact": {"name": person.first_name, "phone": person.phone, "role": "owner"},
        "latitude": point[0],
        "longitude": point[1],
        "link_user_id": person.id,
    }


def test_a_promoted_customer_is_refused_for_linking_both_ways(app, db, admin_claim_headers):
    http = app.test_client()
    kamola, dilshod = _person(db, "Kamola"), _person(db, "Dilshod")
    assert CustomerLinkService.is_eligible_individual_customer(kamola) is True
    kamola = _promote(db, admin_claim_headers, kamola)
    events = CustomerLinkEvent.query.count()

    for primary, secondary in ((dilshod, kamola), (kamola, dilshod)):
        _refused(_link(http, admin_claim_headers, primary, secondary), "CUSTOMER_LINK_NOT_INDIVIDUAL")

    db.session.expire_all()
    assert db.session.get(User, kamola.id).canonical_customer_id is None
    assert db.session.get(User, dilshod.id).canonical_customer_id is None
    assert CustomerLinkEvent.query.count() == events


def test_a_promoted_customer_is_not_a_link_suggestion(app, db, admin_claim_headers):
    http = app.test_client()
    kamola, dilshod = _person(db, "Kamola"), _person(db, "Dilshod")
    pinned_address(db, dilshod, *BASE)
    pinned_address(db, kamola, *at(3))
    assert _link_suggestion_ids(http, admin_claim_headers, dilshod.id) == [kamola.id]

    _promote(db, admin_claim_headers, kamola)

    assert _link_suggestion_ids(http, admin_claim_headers, dilshod.id) == []


def test_a_promoted_customer_is_not_a_place_suggestion_in_either_arm(app, db, admin_claim_headers):
    http = app.test_client()
    assert app.config["PLACE_SUGGESTION_RADIUS_M"] > 3 and app.config["ADDRESS_DUPLICATE_RADIUS_M"] > 14
    kamola, dilshod = _person(db, "Kamola"), _person(db, "Dilshod")
    home = pinned_address(db, kamola, *BASE)
    neighbour = pinned_address(db, dilshod, *at(3))
    near, far = pinned_address(db, kamola, *at(1000)), pinned_address(db, kamola, *at(1014))
    assert _estate_rows(http, admin_claim_headers, "shared_place") == [sorted([home.id, neighbour.id])]
    assert _estate_rows(http, admin_claim_headers, "same_customer") == [[near.id, far.id]]

    _promote(db, admin_claim_headers, kamola)

    assert _estate_rows(http, admin_claim_headers, "shared_place") == []
    assert _estate_rows(http, admin_claim_headers, "same_customer") == []
    assert _data(http, FOR_CUSTOMER.format(kamola.id), admin_claim_headers)["suggestions"] == []


def test_a_promoted_customer_cannot_create_or_join_a_place_group(app, db, admin_claim_headers):
    http = app.test_client()
    kamola, dilshod, erkin = _person(db, "Kamola"), _person(db, "Dilshod"), _person(db, "Erkin")
    k_addr, d_addr, e_addr = (pinned_address(db, u, *at(3 * i)) for i, u in enumerate((kamola, dilshod, erkin)))
    assert CustomerLinkService.is_eligible_individual_customer(kamola) is True
    _promote(db, admin_claim_headers, kamola)
    groups = AddressGroup.query.count()

    _refused(_group(http, admin_claim_headers, [d_addr, k_addr]), "PLACE_GROUP_ENTITY_MEMBER")
    assert AddressGroup.query.count() == groups

    created = _group(http, admin_claim_headers, [d_addr, e_addr])
    assert created.status_code == 201, created.get_json()
    group_id = created.get_json()["data"]["place_group_id"]
    joined = http.post(GROUP_ADDRESSES.format(group_id), json={"addressIds": [k_addr.id], "reason": "r"},
                       headers=admin_claim_headers)
    _refused(joined, "PLACE_GROUP_ENTITY_MEMBER")
    db.session.expire_all()
    assert db.session.get(UserAddress, k_addr.id).address_group_id is None


def test_a_promoted_customer_place_is_not_a_shared_place_candidate(app, db, admin_claim_headers):
    kamola = _person(db, "Kamola")
    home = pinned_address(db, kamola, *at(14))
    empties_at(home, 8)
    jasur = customer(db, "Jasur")
    door = pinned_address(db, jasur, *BASE)
    assert [c.to_json()["ref"] for c in find_candidates(door).candidates] == [{"kind": "address", "id": home.id}]
    _promote(db, admin_claim_headers, kamola)
    drv = driver(db, "Botir")
    order, delivery = stop_for(jasur, door, drv, quantity=1)

    response = _driver_delivers(drv, delivery, 3)

    assert response.status_code == 200, response.get_json()
    [case] = SharedPlaceCase.query.all()
    assert (case.order_id, case.candidates, case.empty_reason) == (order.id, [], "none_eligible")


def test_a_staff_roles_individual_like_dev_66_67_is_refused_everywhere(
    app, db, admin_claim_headers, sales_agent_auth_headers
):
    """Linkable, suggested and outlet-linkable today. D13 makes this person staff, so every door now refuses."""
    http = app.test_client()
    pulat = _person(db, "Pulat", staff_roles=["delivery_driver"])
    assert StaffService.is_staff(pulat) is True
    dilshod, erkin = _person(db, "Dilshod"), _person(db, "Erkin")
    p_home = pinned_address(db, pulat, *BASE)
    d_addr, e_addr = pinned_address(db, dilshod, *at(3)), pinned_address(db, erkin, *at(6))
    for metres in (1000, 1014):  # two pins of Pulat's own, a same-customer pair if he were eligible
        pinned_address(db, pulat, *at(metres))
    events, groups = CustomerLinkEvent.query.count(), AddressGroup.query.count()

    for primary, secondary in ((dilshod, pulat), (pulat, dilshod)):
        _refused(_link(http, admin_claim_headers, primary, secondary), "CUSTOMER_LINK_NOT_INDIVIDUAL")
    assert CustomerLinkEvent.query.count() == events

    assert _link_suggestion_ids(http, admin_claim_headers, dilshod.id) == [erkin.id]  # the control is offered
    assert _estate_rows(http, admin_claim_headers, "shared_place") == [sorted([d_addr.id, e_addr.id])]
    assert _estate_rows(http, admin_claim_headers, "same_customer") == []
    assert _data(http, FOR_CUSTOMER.format(pulat.id), admin_claim_headers)["suggestions"] == []

    _refused(_group(http, admin_claim_headers, [d_addr, p_home]), "PLACE_GROUP_ENTITY_MEMBER")
    assert AddressGroup.query.count() == groups
    created = _group(http, admin_claim_headers, [d_addr, e_addr])
    assert created.status_code == 201, created.get_json()
    joined = http.post(GROUP_ADDRESSES.format(created.get_json()["data"]["place_group_id"]),
                       json={"addressIds": [p_home.id], "reason": "r"}, headers=admin_claim_headers)
    _refused(joined, "PLACE_GROUP_ENTITY_MEMBER")

    refused = http.post(OUTLETS, json=_individual_outlet(pulat, FAR), headers=sales_agent_auth_headers)
    assert refused.status_code == 409, refused.get_data(as_text=True)
    assert refused.get_json()["error_code"] == "SALES_APPROVAL_PHONE_TAKEN"

    db.session.expire_all()
    assert db.session.get(User, pulat.id).canonical_customer_id is None
    assert {a.address_group_id for a in UserAddress.query.filter_by(user_id=pulat.id)} == {None}
    assert Outlet.query.filter_by(user_id=pulat.id).count() == 0


def test_a_customer_with_null_staff_roles_stays_linkable_and_suggested(app, db, admin_claim_headers):
    """Review Focus 1: a SQL-NULL staff_roles must not turn the staff test NULL and drop an ordinary customer."""
    http = app.test_client()
    nodira, dilshod = _person(db, "Nodira"), _person(db, "Dilshod")
    sql_null_staff_roles(db, nodira)
    n_addr, d_addr = pinned_address(db, nodira, *BASE), pinned_address(db, dilshod, *at(3))

    assert _link_suggestion_ids(http, admin_claim_headers, dilshod.id) == [nodira.id]
    assert _estate_rows(http, admin_claim_headers, "shared_place") == [sorted([n_addr.id, d_addr.id])]
    linked = _link(http, admin_claim_headers, dilshod, nodira)
    assert linked.status_code == 201, linked.get_json()
    grouped = _group(http, admin_claim_headers, [n_addr, d_addr])
    assert grouped.status_code == 201, grouped.get_json()
    assert reconcile_customer_link_invariants()["grocery_or_entity_members"] == []


def test_a_member_promoted_after_linking_or_grouping_is_reported(app, db, admin_claim_headers):
    """Promotion neither refuses nor undoes a link or a group. The nightly task reports the member and changes
    nothing."""
    http = app.test_client()
    kamola, dilshod, pulat = _person(db, "Kamola"), _person(db, "Dilshod"), _person(db, "Pulat")
    sql_null_staff_roles(db, dilshod)  # an ordinary customer, like 15 of 30 on dev
    addresses = [pinned_address(db, u, *at(3 * i)) for i, u in enumerate((kamola, dilshod, pulat))]
    linked = _link(http, admin_claim_headers, dilshod, kamola)
    assert linked.status_code == 201, linked.get_json()
    grouped = _group(http, admin_claim_headers, addresses)
    assert grouped.status_code == 201, grouped.get_json()
    group_id = grouped.get_json()["data"]["place_group_id"]
    assert reconcile_customer_link_invariants()["grocery_or_entity_members"] == []

    _promote(db, admin_claim_headers, kamola)          # through the staff door
    pulat = db.session.get(User, pulat.id)
    pulat.staff_roles = ["delivery_driver"]            # the dev 66/67 shape: written onto the row, no door
    db.session.commit()

    assert reconcile_customer_link_invariants()["grocery_or_entity_members"] == sorted([kamola.id, pulat.id])
    db.session.expire_all()
    canonical = db.session.get(User, dilshod.id).canonical_customer_id
    assert canonical is not None and db.session.get(User, kamola.id).canonical_customer_id == canonical
    assert sorted(a.id for a in UserAddress.query.filter_by(address_group_id=group_id)) == sorted(
        a.id for a in addresses
    )


def test_an_individual_outlet_cannot_link_a_staff_account(app, db, admin_claim_headers, sales_agent_auth_headers):
    http = app.test_client()
    kamola = _person(db, "Kamola")
    linked = http.post(OUTLETS, json=_individual_outlet(kamola, PIN), headers=sales_agent_auth_headers)
    assert linked.status_code == 201, linked.get_data(as_text=True)
    assert linked.get_json()["data"]["outlet"]["user_id"] == kamola.id
    _promote(db, admin_claim_headers, kamola)

    refused = http.post(OUTLETS, json=_individual_outlet(kamola, FAR), headers=sales_agent_auth_headers)

    assert refused.status_code == 409, refused.get_data(as_text=True)
    assert refused.get_json()["error_code"] == "SALES_APPROVAL_PHONE_TAKEN"
    assert Outlet.query.filter_by(user_id=kamola.id).count() == 1


def test_a_workplace_outlet_still_links_a_promoted_workplace_owner(
    app, db, admin_claim_headers, sales_agent_auth_headers
):
    """O5: only the individual arm refuses staff. A staff member who owns an office keeps its outlet."""
    http = app.test_client()
    bobur = _person(db, "Bobur", user_type=UserType.ENTITY, entity_subtype=EntitySubtype.WORKPLACE,
                    company_name="Acme")
    bobur = _promote(db, admin_claim_headers, bobur)
    body = {
        **BOT_PAYLOAD,
        "name": "Acme office",
        "outlet_type": "workplace",
        "contact": {"name": "Bobur", "phone": bobur.phone, "role": "owner"},
        "link_user_id": bobur.id,
    }

    linked = http.post(OUTLETS, json=body, headers=sales_agent_auth_headers)

    assert linked.status_code == 201, linked.get_data(as_text=True)
    assert linked.get_json()["data"]["outlet"]["user_id"] == bobur.id
