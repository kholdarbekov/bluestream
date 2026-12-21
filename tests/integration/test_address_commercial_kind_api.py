"""Every address endpoint publishes the address's commercial kind (plan 2026-12-21 Task 8; spec 2026-12-15 §5.4).

`commercial_kind` (personal / workplace / grocery_store) and `business_name` (the bound live contract's `legal_name`)
come from ONE `PurchaseContextService.resolve_many` per request (`serializers/address_kind.address_payloads`), never
from `UserAddress.to_dict()` (ruling R6): addresses embedded in order and subscription payloads stay as they are. No
client reads the keys before Phase 4 (tests/unit/test_commercial_kind_has_no_client_reader.py).

Each route is driven with its client's own call: the customer bot and web lists and writes, the website blueprint, the
staff bot's operator list and add, the admin Users page list, create and edit, the admin Change address options, and
the duplicate 409's candidates.
"""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from business_app.models.user import UserAddress
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.services.purchase_context_service import PurchaseContextService
from shared.customer_kind import PERSONAL, WORKPLACE
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.contract_pricing_factory import customer_headers, make_contract, make_workplace
from tests.integration.test_admin_order_reschedule import _seed, rostered_driver  # noqa: F401  fixture

pytestmark = [pytest.mark.integration, pytest.mark.api]

LEGAL_NAME = "Ofis Servis MChJ"
HOME_PIN = at(2000)  # 2 km north of the office: never a duplicate of it, and not a geocoder fallback point
NEW_PIN = at(800)
BOUND = (WORKPLACE, LEGAL_NAME)
UNBOUND = (PERSONAL, None)


@pytest.fixture
def w(app, db, sample_product):
    user, office = make_workplace(db)
    office.latitude, office.longitude = BASE  # the duplicate guard's base pin
    home = UserAddress(
        user_id=user.id,
        title="Uy",
        full_address="Yunusobod 4-kv",
        city="Tashkent",
        latitude=HOME_PIN[0],
        longitude=HOME_PIN[1],
    )
    db.session.add(home)
    db.session.commit()
    contract, _ = make_contract(db, user, sample_product, bind=False)
    CorporateContractService().set_contract_addresses(contract.id, [office.id])
    contract.legal_name = LEGAL_NAME  # Task 2's column
    db.session.commit()
    return SimpleNamespace(
        user=user,
        office=office,
        home=home,
        contract=contract,
        customer=customer_headers(app, user),
        expected={office.id: BOUND, home.id: UNBOUND},
    )


STAFF_HEADERS = {"admin": "admin_claim_headers", "operator": "operator_auth_headers"}


def _headers(request, w, who):
    return w.customer if who == "customer" else request.getfixturevalue(STAFF_HEADERS[who])


def _kinds(rows):
    return {row["id"]: (row["commercial_kind"], row["business_name"]) for row in rows}


LISTS = {
    "customer": ("/api/v1/auth/addresses", "customer", lambda data: data["addresses"]),
    "web": ("/api/v1/addresses/", "customer", lambda data: data["addresses"]),
    "admin": ("/api/v1/admin/users/{user}/addresses", "admin", lambda data: data["addresses"]),
    "operator": ("/api/v1/staff/operator/users/{user}/addresses", "operator", lambda data: data["items"]),
}


@pytest.mark.parametrize("surface", list(LISTS))
def test_every_address_list_publishes_each_rows_kind(app, request, w, surface):
    url, who, rows_of = LISTS[surface]

    response = app.test_client().get(url.format(user=w.user.id), headers=_headers(request, w, who))

    assert response.status_code == 200, response.get_data(as_text=True)
    kinds = _kinds(rows_of(response.get_json()["data"]))
    assert kinds == w.expected


def _list_queries(app, db, count_queries, url, headers):
    """One list request's SQL statements, from a cold identity map."""
    db.session.commit()
    db.session.expunge_all()
    with count_queries() as counter:
        response = app.test_client().get(url, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return counter.count


@pytest.mark.parametrize("surface", list(LISTS))
def test_an_address_list_costs_the_same_for_two_addresses_or_seven(app, db, request, w, count_queries, surface):
    """R6: the kinds come from ONE resolve_many per request, so a longer list (bound and unbound rows) adds no query.
    A per-row resolve (an N+1 on the bots' address screens) makes the larger count grow."""
    url, who, rows_of = LISTS[surface]
    user_id, office_id, contract_id = w.user.id, w.office.id, w.contract.id  # read before the identity map is cleared
    url, headers = url.format(user=user_id), _headers(request, w, who)
    _list_queries(app, db, count_queries, url, headers)  # warms the settings snapshot and the token's user
    small = _list_queries(app, db, count_queries, url, headers)
    extra = [
        UserAddress(user_id=user_id, title=f"Filial {n}", full_address=f"Filial {n}", city="Tashkent") for n in range(5)
    ]
    db.session.add_all(extra)
    db.session.commit()
    CorporateContractService().set_contract_addresses(contract_id, [office_id, extra[0].id, extra[1].id])
    db.session.commit()

    large = _list_queries(app, db, count_queries, url, headers)

    resolve_many = PurchaseContextService.resolve_many
    with mock.patch.object(PurchaseContextService, "resolve_many", wraps=resolve_many) as spy:
        rows = rows_of(app.test_client().get(url, headers=headers).get_json()["data"])
    assert len(rows) == 7 and sum(row["commercial_kind"] == WORKPLACE for row in rows) == 3
    assert spy.call_count == 1 and sorted(spy.call_args.args[1]) == sorted(row["id"] for row in rows)
    assert small == large


BOUND_SINGLES = {
    "web_get": ("GET", "/api/v1/addresses/{office}", None, "customer"),
    "customer_edit_title": ("PUT", "/api/v1/auth/addresses/{office}", {"title": "Ofis 2"}, "customer"),
    "web_edit_title": ("PUT", "/api/v1/addresses/{office}", {"title": "Ofis 2"}, "customer"),
    "customer_set_default": ("PATCH", "/api/v1/auth/addresses/{office}/set-default", None, "customer"),
    "web_set_default": ("POST", "/api/v1/addresses/{office}/set-default", None, "customer"),
    "admin_edit_title": ("PUT", "/api/v1/admin/users/{user}/addresses/{office}", {"title": "Ofis 2"}, "admin"),
}


@pytest.mark.parametrize("call", list(BOUND_SINGLES))
def test_a_single_bound_address_answer_names_the_business(app, request, w, call):
    method, url, body, who = BOUND_SINGLES[call]

    response = app.test_client().open(
        url.format(user=w.user.id, office=w.office.id), method=method, json=body, headers=_headers(request, w, who)
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _kinds([response.get_json()["data"]["address"]]) == {w.office.id: BOUND}


def _bot_pin(point):
    return {
        "title": "Dacha",
        "full_address": "15, Chilonzor dahasi",
        "city": "Toshkent",
        "latitude": point[0],
        "longitude": point[1],
        "point_source": "map_pin",
    }


def _staff_bot_body(point):
    """manage_address.confirm_address."""
    return {
        "title": "Dacha",
        "full_address": "Amir Temur ko'chasi 108",
        "district": None,
        "delivery_notes": None,
        "latitude": point[0],
        "longitude": point[1],
    }


# The website wizard's create body (tests/fixtures/web_addresses/new_payload.json, held to address-wizard.js by
# tests/integration/test_web_checkout_addresses.py); its pin is kilometres from the office and the home.
WEB_NEW = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures/web_addresses/new_payload.json").read_text("utf-8")
)
ADMIN_FORM = {
    "title": "Dacha",
    "full_address": "Yunusobod 9-kv, 3-uy",
    "latitude": NEW_PIN[0],
    "longitude": NEW_PIN[1],
    "is_default": False,
}  # the Users page address form (adminService.createUserAddress)

PERSONAL_SINGLES = {
    "customer_bot_create": ("/api/v1/auth/addresses", _bot_pin(NEW_PIN), "customer", 201, lambda d: d["address"]),
    "web_wizard_create": ("/api/v1/auth/addresses", WEB_NEW, "customer", 201, lambda d: d["address"]),
    "address_blueprint_create": ("/api/v1/addresses/", WEB_NEW, "customer", 201, lambda d: d["address"]),
    "operator_create": (
        "/api/v1/staff/operator/users/{user}/addresses",
        _staff_bot_body(NEW_PIN),
        "operator",
        201,
        lambda d: d,
    ),
    "admin_create": ("/api/v1/admin/users/{user}/addresses", ADMIN_FORM, "admin", 201, lambda d: d["address"]),
    "customer_move": (
        "/api/v1/auth/addresses/{home}/move",
        {"latitude": at(2015)[0], "longitude": at(2015)[1], "point_source": "map_pin"},
        "customer",
        200,
        lambda d: d["address"],
    ),
}


@pytest.mark.parametrize("call", list(PERSONAL_SINGLES))
def test_a_new_or_moved_unbound_address_is_personal(app, request, w, call):
    url, body, who, status, address_of = PERSONAL_SINGLES[call]

    response = app.test_client().post(
        url.format(user=w.user.id, home=w.home.id), json=body, headers=_headers(request, w, who)
    )

    assert response.status_code == status, response.get_data(as_text=True)
    published = address_of(response.get_json()["data"])
    assert (published["commercial_kind"], published["business_name"]) == UNBOUND


@pytest.mark.parametrize("who", ["customer", "operator"])
def test_a_duplicate_candidate_names_the_business_it_is_bound_to(app, request, w, who):
    url = "/api/v1/auth/addresses" if who == "customer" else f"/api/v1/staff/operator/users/{w.user.id}/addresses"
    body = _bot_pin(at(14)) if who == "customer" else _staff_bot_body(at(14))

    response = app.test_client().post(url, json=body, headers=_headers(request, w, who))

    assert response.status_code == 409, response.get_data(as_text=True)
    assert _kinds(response.get_json()["details"]["candidates"]) == {w.office.id: BOUND}


def test_the_change_address_options_carry_each_addresses_kind(
    app, w, admin_claim_headers, rostered_driver, local_noon  # noqa: F811
):
    order_id = _seed(w.home, rostered_driver, None, local_noon.date()).order_id

    response = app.test_client().get(f"/api/v1/admin/orders/{order_id}/address-options", headers=admin_claim_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _kinds(response.get_json()["data"]["options"]) == w.expected


def test_an_address_inside_an_order_payload_carries_no_kind(app, w, rostered_driver, local_noon):  # noqa: F811
    """R6: the kind is an address-endpoint field; an order keeps its own snapshot (Phase 4 publishes customer_kind)."""
    order_id = _seed(w.office, rostered_driver, None, local_noon.date()).order_id

    response = app.test_client().get(f"/api/v1/orders/{order_id}", headers=w.customer)

    assert response.status_code == 200, response.get_data(as_text=True)
    embedded = response.get_json()["data"]["order"]["delivery_address"]
    assert set(embedded) == set(w.office.to_dict())
    assert "commercial_kind" not in w.office.to_dict()
