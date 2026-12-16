"""Converting a try-out never types the customer (spec 2026-12-15 §7 0c/0c', owner rulings D19 and D24).

D19: a try-out with no business outlet (the admin form's) converts to a plain person; the company name stays on
`trial_contact` and `address_snapshot` as the hint for a later contract.
D24 (narrowed by O2): a try-out left at a shop or office outlet is refused, 409 `TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL`,
while that outlet is still approvable, and the admin reads publish `can_convert: false` so the button is not drawn.
Approval is the way through: after it, Convert links the account approval made.
Everything is driven over HTTP with the bodies the admin page and the sales bot send.
"""

from typing import Optional, Tuple

import pytest

from business_app.models.sales import Outlet
from business_app.models.tryout import ProductTryout
from business_app.models.user import User, UserAddress
from business_app.services.sales.outlet_service import APPROVABLE_STAGES
from business_app.services.tryout_service import (
    TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_CODE,
    TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_KEY,
)
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared.enums import EntitySubtype, TryoutOutcome, UserType
from tests.integration.reorder_reminder_builders import link, make_customer
from tests.integration.test_outlet_self_approval import ADMIN_APPROVE_BODY, ADMIN_OUTLETS
from tests.integration.test_staff_sales_outlets_api import BOT_PAYLOAD, OUTLETS
from tests.integration.test_tryout_delivery_zone import ADMIN_TRYOUTS, _admin_form_payload
from tests.zone_address_builders import IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE

pytestmark = pytest.mark.integration


def _save_body(product_id: int, *, phone: str, first_name: str, company_name: Optional[str]) -> dict:
    """The admin Save body, in the zone, with the contact's phone, first name and company overridden."""
    body = _admin_form_payload(product_id, latitude=IN_ZONE_LATITUDE, longitude=IN_ZONE_LONGITUDE)
    body["trial_contact"] = {
        **body["trial_contact"],
        "phone": phone,
        "first_name": first_name,
        "company_name": company_name,
    }
    return body


def _convert(client, headers, product_id: int, *, phone: str, company_name: Optional[str]) -> Tuple[int, dict]:
    created = client.post(
        ADMIN_TRYOUTS,
        json=_save_body(product_id, phone=phone, first_name="Trial", company_name=company_name),
        headers=headers,
    )
    assert created.status_code == 201, created.get_data(as_text=True)
    tryout_id = created.get_json()["data"]["tryout"]["id"]
    converted = client.post(f"{ADMIN_TRYOUTS}/{tryout_id}/convert", json={}, headers=headers)
    assert converted.status_code == 200, converted.get_data(as_text=True)
    return tryout_id, converted.get_json()["data"]["conversion"]


def _field_tryout(client, agent_headers, product_id: int, *, outlet_type: str, phone: str) -> Tuple[int, int]:
    """A sales agent registers an outlet and leaves a try-out there (the outlet moves to `trial`)."""
    created = client.post(
        OUTLETS,
        json={
            **BOT_PAYLOAD,
            "outlet_type": outlet_type,
            "name": "Oasis market",
            "contact": {"name": "Olim aka", "phone": phone, "role": "owner"},
        },
        headers=agent_headers,
    )
    assert created.status_code == 201, created.get_data(as_text=True)
    outlet_id = created.get_json()["data"]["outlet"]["id"]
    left = client.post(
        f"{OUTLETS}/{outlet_id}/tryouts",
        json={"items": [{"product_id": product_id, "quantity": 2}]},
        headers=agent_headers,
    )
    assert left.status_code == 201, left.get_data(as_text=True)
    return outlet_id, left.get_json()["data"]["tryout"]["id"]


def _can_convert(client, headers, tryout_id: int) -> Tuple[bool, bool]:
    """`can_convert` from the one-row read and from that row of the list, the two the Try-outs page draws from."""
    one = client.get(f"{ADMIN_TRYOUTS}/{tryout_id}", headers=headers)
    listed = client.get(ADMIN_TRYOUTS, headers=headers)
    assert one.status_code == 200, one.get_data(as_text=True)
    assert listed.status_code == 200, listed.get_data(as_text=True)
    rows = {row["id"]: row["can_convert"] for row in listed.get_json()["data"]["items"]}
    return one.get_json()["data"]["tryout"]["can_convert"], rows[tryout_id]


def _admin_order(client, headers, user_id: int, product_id: int):
    """`POST /admin/orders` as the admin order modal sends it, to the user's newest address, paid in cash."""
    address = UserAddress.query.filter_by(user_id=user_id).order_by(UserAddress.id.desc()).first()
    assert address is not None
    return client.post(
        "/api/v1/admin/orders",
        json={
            "user_id": user_id,
            "items": [{"product_id": product_id, "quantity": 2}],
            "delivery_address_id": address.id,
            "payment_method": "cash",
        },
        headers=headers,
    )


def test_converting_a_company_tryout_creates_a_plain_person_and_keeps_the_company_as_a_hint(
    client, db, admin_claim_headers, sample_product
):
    """D19: a try-out with no business outlet (the admin form's) converts to a person."""
    tryout_id, conversion = _convert(
        client, admin_claim_headers, sample_product.id, phone="+998901112255", company_name="Oasis market"
    )
    assert conversion["action"] == "created_user"
    user = db.session.get(User, conversion["user"]["id"])
    assert user.user_type == UserType.INDIVIDUAL
    assert (user.company_name, user.tax_id, user.entity_subtype) == (None, None, None)
    tryout = client.get(f"{ADMIN_TRYOUTS}/{tryout_id}", headers=admin_claim_headers).get_json()["data"]["tryout"]
    assert tryout["trial_contact"]["company_name"] == "Oasis market"
    assert tryout["address_snapshot"]["company_name"] == "Oasis market"
    again = client.post(f"{ADMIN_TRYOUTS}/{tryout_id}/convert", json={}, headers=admin_claim_headers)
    assert again.status_code == 200
    assert again.get_json()["data"]["conversion"]["action"] == "already_converted"
    assert db.session.get(User, user.id).user_type == UserType.INDIVIDUAL
    placed = _admin_order(client, admin_claim_headers, user.id, sample_product.id)
    assert placed.status_code == 201, placed.get_data(as_text=True)


@pytest.mark.parametrize("stage", APPROVABLE_STAGES)
@pytest.mark.parametrize("outlet_type", ["grocery_store", "workplace"])
def test_a_shop_or_office_tryout_is_refused_until_its_outlet_is_approved(
    client, db, admin_claim_headers, sales_agent_auth_headers, sample_product, outlet_type, stage
):
    """D24: Convert is not the way a shop or office gets an account; approval is (it makes the contract)."""
    outlet_id, tryout_id = _field_tryout(
        client, sales_agent_auth_headers, sample_product.id, outlet_type=outlet_type, phone="+998901239207"
    )
    db.session.get(Outlet, outlet_id).stage = stage  # `trial` is where the API leaves it; the others are set directly
    db.session.commit()
    assert _can_convert(client, admin_claim_headers, tryout_id) == (False, False)  # the button is not drawn
    users = User.query.count()

    refused = client.post(f"{ADMIN_TRYOUTS}/{tryout_id}/convert", json={}, headers=admin_claim_headers)

    assert refused.status_code == 409, refused.get_data(as_text=True)
    body = refused.get_json()
    assert body["error_code"] == TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_CODE
    assert body["details"] == {"outlet_id": outlet_id}
    assert User.query.count() == users
    assert User.query.filter_by(phone="+998901239207").count() == 0
    tryout = db.session.get(ProductTryout, tryout_id)
    assert (tryout.converted_user_id, tryout.outcome) == (None, TryoutOutcome.PENDING)
    assert db.session.get(Outlet, outlet_id).stage == stage


@pytest.mark.parametrize("outlet_type", ["grocery_store", "workplace"])
def test_a_shop_or_office_tryout_stays_refused_after_its_never_approved_outlet_is_marked_lost(
    client, db, admin_claim_headers, sales_agent_auth_headers, sample_product, outlet_type
):
    """FR-I1 (D24): `lost` is not approvable and has no reopen path, but a shop that was never approved has no
    account to link, so Convert would type the contact as a plain person. Marked lost through the real endpoint."""
    outlet_id, tryout_id = _field_tryout(
        client, sales_agent_auth_headers, sample_product.id, outlet_type=outlet_type, phone="+998901239210"
    )
    lost = client.post(
        f"{ADMIN_OUTLETS}/{outlet_id}/mark-lost",
        json={"reason": "closed", "note": "Shop closed"},
        headers=admin_claim_headers,
    )
    assert lost.status_code == 200, lost.get_data(as_text=True)
    outlet = db.session.get(Outlet, outlet_id)
    assert (outlet.stage, outlet.user_id) == ("lost", None)
    assert "lost" not in APPROVABLE_STAGES
    assert _can_convert(client, admin_claim_headers, tryout_id) == (False, False)
    users = User.query.count()

    refused = client.post(f"{ADMIN_TRYOUTS}/{tryout_id}/convert", json={}, headers=admin_claim_headers)

    assert refused.status_code == 409, refused.get_data(as_text=True)
    assert refused.get_json()["error_code"] == TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_CODE
    assert User.query.count() == users
    assert User.query.filter_by(phone="+998901239210").count() == 0


def test_the_admin_reads_say_why_convert_is_refused(
    client, db, admin_claim_headers, sales_agent_auth_headers, sample_product
):
    """FR-I2: both admin reads publish the refusal code and the backend's text for it (the 409's own text), and
    publish null for a try-out the viewer may convert."""
    outlet_id, tryout_id = _field_tryout(
        client, sales_agent_auth_headers, sample_product.id, outlet_type="grocery_store", phone="+998901239211"
    )
    refused = client.post(f"{ADMIN_TRYOUTS}/{tryout_id}/convert", json={}, headers=admin_claim_headers)
    assert refused.status_code == 409
    one = client.get(f"{ADMIN_TRYOUTS}/{tryout_id}", headers=admin_claim_headers).get_json()["data"]["tryout"]
    listed = client.get(ADMIN_TRYOUTS, headers=admin_claim_headers).get_json()["data"]["items"]
    row = next(item for item in listed if item["id"] == tryout_id)
    for read in (one, row):
        assert read["can_convert"] is False
        assert read["convert_refusal"] == TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_CODE
        assert read["convert_refusal_message"]
        assert read["convert_refusal_message"] == refused.get_json()["message"]
    approved = client.post(
        f"{ADMIN_OUTLETS}/{outlet_id}/approve", json=ADMIN_APPROVE_BODY, headers=admin_claim_headers
    )
    assert approved.status_code == 200, approved.get_data(as_text=True)
    one = client.get(f"{ADMIN_TRYOUTS}/{tryout_id}", headers=admin_claim_headers).get_json()["data"]["tryout"]
    assert (one["can_convert"], one["convert_refusal"], one["convert_refusal_message"]) == (True, None, None)


def test_a_business_outlet_past_the_approvable_stages_does_not_refuse(
    client, db, admin_claim_headers, sales_agent_auth_headers, sample_product
):
    """O2: the refusal ends where approval ends. A business outlet in a stage staff can no longer approve converts."""
    outlet_id, tryout_id = _field_tryout(
        client, sales_agent_auth_headers, sample_product.id, outlet_type="grocery_store", phone="+998901239209"
    )
    outlet = db.session.get(Outlet, outlet_id)
    outlet.stage = "active"
    outlet.user_id = make_customer(db, first_name="Shop").id  # an approved outlet has its account
    db.session.commit()
    assert "active" not in APPROVABLE_STAGES
    assert _can_convert(client, admin_claim_headers, tryout_id) == (True, True)


def test_once_the_outlet_is_approved_its_tryout_converts_to_the_shop_account(
    client, db, admin_claim_headers, sales_agent_auth_headers, sample_product
):
    """O2: approval is the way through. After it, Convert links the account approval made, untouched."""
    outlet_id, tryout_id = _field_tryout(
        client, sales_agent_auth_headers, sample_product.id, outlet_type="grocery_store", phone="+998901239208"
    )
    approved = client.post(
        f"{ADMIN_OUTLETS}/{outlet_id}/approve", json=ADMIN_APPROVE_BODY, headers=admin_claim_headers
    )
    assert approved.status_code == 200, approved.get_data(as_text=True)
    shop_id = db.session.get(Outlet, outlet_id).user_id
    assert _can_convert(client, admin_claim_headers, tryout_id) == (True, True)

    converted = client.post(f"{ADMIN_TRYOUTS}/{tryout_id}/convert", json={}, headers=admin_claim_headers)

    assert converted.status_code == 200, converted.get_data(as_text=True)
    conversion = converted.get_json()["data"]["conversion"]
    assert (conversion["action"], conversion["user"]["id"]) == ("linked_existing_user", shop_id)
    shop = db.session.get(User, shop_id)
    assert (shop.user_type, shop.entity_subtype) == (UserType.ENTITY, EntitySubtype.GROCERY_STORE)


@pytest.mark.parametrize("language", ["en", "uz", "ru"])
def test_the_outlet_approval_refusal_is_seeded_in_three_languages(language):
    value = BACKEND_TRANSLATIONS[TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_KEY][language]
    assert isinstance(value, str) and value.strip()


def test_saving_a_converted_tryout_with_a_company_keeps_the_person_untyped_and_orderable(
    client, db, admin_claim_headers, sample_product
):
    person = make_customer(db, first_name="Ali", email="ali@example.com")
    tryout_id, conversion = _convert(client, admin_claim_headers, sample_product.id, phone=person.phone, company_name=None)
    assert conversion["action"] == "linked_existing_user"
    saved = client.put(
        f"{ADMIN_TRYOUTS}/{tryout_id}",
        headers=admin_claim_headers,
        json=_save_body(sample_product.id, phone=person.phone, first_name="Alisher", company_name="Oasis LLC"),
    )
    assert saved.status_code == 200, saved.get_data(as_text=True)
    db.session.expire_all()
    person = db.session.get(User, person.id)
    assert person.user_type == UserType.INDIVIDUAL
    assert (person.company_name, person.tax_id, person.entity_subtype) == (None, None, None)
    assert person.email == "ali@example.com"
    assert person.first_name == "Alisher"  # the name sync is kept (O3)
    assert saved.get_json()["data"]["tryout"]["trial_contact"]["company_name"] == "Oasis LLC"
    placed = _admin_order(client, admin_claim_headers, person.id, sample_product.id)
    assert placed.status_code == 201, placed.get_data(as_text=True)


def test_saving_a_converted_tryout_without_a_company_keeps_the_entity_classified(
    client, db, admin_claim_headers, sample_product
):
    firm = make_customer(
        db, user_type=UserType.ENTITY, entity_subtype=EntitySubtype.WORKPLACE, company_name="Dual Price Co"
    )
    firm.tax_id = "301234567"
    db.session.commit()
    tryout_id, _ = _convert(client, admin_claim_headers, sample_product.id, phone=firm.phone, company_name=None)
    saved = client.put(
        f"{ADMIN_TRYOUTS}/{tryout_id}",
        headers=admin_claim_headers,
        json=_save_body(sample_product.id, phone=firm.phone, first_name="Bobur", company_name=None),
    )
    assert saved.status_code == 200, saved.get_data(as_text=True)
    db.session.expire_all()
    firm = db.session.get(User, firm.id)
    assert (firm.user_type, firm.entity_subtype) == (UserType.ENTITY, EntitySubtype.WORKPLACE)
    assert (firm.company_name, firm.tax_id) == ("Dual Price Co", "301234567")


def test_saving_a_linked_persons_converted_tryout_with_a_company_is_not_refused(
    client, db, admin_claim_headers, sample_product
):
    person, other = make_customer(db, first_name="Ali"), make_customer(db, first_name="Vali")
    link(db, person, other)
    tryout_id, _ = _convert(client, admin_claim_headers, sample_product.id, phone=person.phone, company_name=None)
    saved = client.put(
        f"{ADMIN_TRYOUTS}/{tryout_id}",
        headers=admin_claim_headers,
        json=_save_body(sample_product.id, phone=person.phone, first_name="Ali", company_name="Oasis LLC"),
    )
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert db.session.get(User, person.id).user_type == UserType.INDIVIDUAL
