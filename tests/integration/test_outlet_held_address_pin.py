"""The staff OUTLET rule, end to end (spec 2026-11-23 §4.3, Q4): an address a business outlet holds keeps its pin with
the outlet's, so the admin Users page may not move it, for any staff role. Only the outlet path moves it
(`AddressPinService` with `outlet=`): the try-out conversion's first pin here, and the outlet's Move pin later.

Driven through the HTTP routes the clients call, with the bodies they send: the admin form's edit body
(`Users.js handleAddressSubmit`), the bot's pin body and the admin try-out form. The post-commit seams
(`address_fanout`) and the audit sink (`audit_events`) are recorded against their real signatures.
"""

import pytest
from flask_jwt_extended import create_access_token

from business_app import db
from business_app.models.order import OrderEditHistory
from business_app.models.sales import Outlet
from business_app.models.user import User, UserAddress
from business_app.services.address_pin_service import AddressPinService
from business_app.utils.exceptions import ConflictError
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared.enums import DeliveryStatus as S
from shared.enums import UserStatus
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.sales_pay_builders import make_outlet
from tests.integration.test_address_duplicate_guard_e2e import (
    ADMIN_ADDRESSES,
    CREATE,
    _converted,
    _saved,
    _stored_pin,
    admin_body,
    bot_pin_body,
)
from tests.integration.test_admin_order_address_change import address_fanout  # noqa: F401  fixture
from tests.integration.test_admin_order_reschedule import (  # noqa: F401  fixtures
    _seed,
    audit_events,
    rostered_driver,
)
from tests.unit._scope_money_helpers import make_place_group

pytestmark = pytest.mark.integration

STAFF_HEADERS = {
    "admin": "admin_claim_headers",
    "manager": "manager_claim_headers",
    "operator": "operator_claim_headers",
}


@pytest.fixture
def operator_claim_headers(app, operator_user):
    """An operator's headers with the role CLAIM `staff_or_higher_required` reads (the shared
    `operator_auth_headers` carry none, a 403 here)."""
    operator_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(operator_user.id), additional_claims={"role": "operator"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


@pytest.fixture
def uy(user_address):
    """The customer's saved address at the base pin, titled "Uy"."""
    user_address.title = "Uy"
    db.session.commit()
    return user_address


def outlet_held(address, user, *, pin=BASE):
    """An outlet of `user` holding `address`, its own pin at `pin` (None: pinless)."""
    outlet = make_outlet(db, onboarded_by=None, created_at=address.created_at, user=user, pin=pin)
    outlet.address_id = address.id
    db.session.commit()
    return outlet


def ADMIN_FORM_EDIT(row, point):  # noqa: N802  a body, named like the other recorded bodies
    """The body `Users.js handleAddressSubmit` sends for an edit: the form's fields from the row (with a new
    landmark), and the map picker's point."""
    return {
        "title": row.title,
        "full_address": row.full_address,
        "district": row.district,
        "street_address": row.street_address,
        "floor_number": row.floor_number,
        "apartment_number": row.apartment_number,
        "landmark": "blue gate",
        "delivery_instructions": row.delivery_instructions,
        "is_default": row.is_default,
        "latitude": point[0],
        "longitude": point[1],
    }


def _outlet_pin(outlet_id):
    db.session.expire_all()
    outlet = db.session.get(Outlet, outlet_id)
    return (outlet.latitude, outlet.longitude)


def _details(body):
    """The refusal's own details: the 400 envelope also carries `validation_errors`, which is not the rule's."""
    return {key: value for key, value in body["details"].items() if key != "validation_errors"}


def _pin_moved_audits(audit_events):  # noqa: F811
    return [event for event in audit_events if event["action"] == "address_pin_moved"]


# --------------------------------------------------------------------------- #
# The Users page refuses
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("role", list(STAFF_HEADERS))
def test_a_users_page_pin_edit_of_an_outlet_held_address_is_refused(
    request,
    client,
    uy,
    sample_user,
    rostered_driver,  # noqa: F811
    local_noon,
    address_fanout,  # noqa: F811
    audit_events,  # noqa: F811
    role,
):
    headers = request.getfixturevalue(STAFF_HEADERS[role])
    outlet = outlet_held(uy, sample_user)
    seeded = _seed(uy, rostered_driver, S.PICKED_UP, local_noon.date())
    url = f"{ADMIN_ADDRESSES.format(sample_user.id)}/{uy.id}"

    refused = client.put(url, json=admin_body(at(100)), headers=headers)
    confirmed = client.put(url, json=admin_body(at(100), confirm_duplicate=True), headers=headers)

    assert refused.status_code == 400, refused.get_data(as_text=True)
    body = refused.get_json()
    assert body["error_code"] == "ADDRESS_PIN_OUTLET"
    assert _details(body) == {"reason": "OUTLET", "outlet_id": outlet.id, "outlet_name": outlet.name}
    assert body["message"] == BACKEND_TRANSLATIONS["api.admin.addresses.error.pin_outlet"]["en"]
    assert _stored_pin(uy.id) == BASE
    assert _outlet_pin(outlet.id) == BASE
    assert db.session.get(UserAddress, uy.id).title == "Uy"
    assert address_fanout.calls["driver"] == []
    assert OrderEditHistory.query.filter_by(order_id=seeded.order_id).count() == 0
    assert _pin_moved_audits(audit_events) == []
    assert confirmed.status_code == 400, confirmed.get_data(as_text=True)
    assert confirmed.get_json()["error_code"] == "ADDRESS_PIN_OUTLET"
    assert _stored_pin(uy.id) == BASE


def test_a_first_pin_on_a_pinless_outlet_held_address_is_refused(client, admin_claim_headers, sample_user):
    pinless = _saved(sample_user, None, title="Do'kon")
    outlet = outlet_held(pinless, sample_user, pin=None)

    response = client.put(
        f"{ADMIN_ADDRESSES.format(sample_user.id)}/{pinless.id}", json=admin_body(at(100)), headers=admin_claim_headers
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["error_code"] == "ADDRESS_PIN_OUTLET"
    assert _stored_pin(pinless.id) == (None, None)
    assert _outlet_pin(outlet.id) == (None, None)


def test_the_admin_form_saves_everything_but_the_pin(client, admin_claim_headers, uy, sample_user):
    """The form resends the stored point on every edit; the map picker's sub-metre wobble is no move either."""
    outlet_held(uy, sample_user)
    url = f"{ADMIN_ADDRESSES.format(sample_user.id)}/{uy.id}"

    resent = client.put(url, json=ADMIN_FORM_EDIT(uy, BASE), headers=admin_claim_headers)

    assert resent.status_code == 200, resent.get_data(as_text=True)
    assert resent.get_json()["data"]["address"]["landmark"] == "blue gate"
    assert _stored_pin(uy.id) == BASE

    nudged = client.put(url, json={**ADMIN_FORM_EDIT(uy, at(0.5)), "landmark": "red gate"}, headers=admin_claim_headers)

    assert nudged.status_code == 200, nudged.get_data(as_text=True)
    assert nudged.get_json()["data"]["address"]["landmark"] == "red gate"
    assert _stored_pin(uy.id) == BASE


def test_the_admin_form_resending_the_stored_point_as_strings_is_a_plain_write(
    client, admin_claim_headers, uy, sample_user
):
    outlet_held(uy, sample_user)
    body = {**ADMIN_FORM_EDIT(uy, BASE), "latitude": str(BASE[0]), "longitude": str(BASE[1])}

    response = client.put(f"{ADMIN_ADDRESSES.format(sample_user.id)}/{uy.id}", json=body, headers=admin_claim_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()["data"]["address"]["landmark"] == "blue gate"
    assert _stored_pin(uy.id) == BASE


def test_the_admin_rows_publish_the_staff_rule_and_the_write_agrees(
    client,
    admin_claim_headers,
    sample_user,
    second_sample_user,
    rostered_driver,  # noqa: F811
    local_noon,
    address_fanout,  # noqa: F811
):
    plain = _saved(sample_user, at(0, 3000))
    held = _saved(sample_user, at(0, 4000))
    shared = _saved(sample_user, at(0, 5000))
    driving = _saved(sample_user, at(0, 6000))
    outlet = outlet_held(held, sample_user, pin=at(0, 4000))
    make_place_group(db, shared, _saved(second_sample_user, at(0, 5000)))
    _seed(driving, rostered_driver, S.PICKED_UP, local_noon.date())

    listed = client.get(ADMIN_ADDRESSES.format(sample_user.id), headers=admin_claim_headers)

    assert listed.status_code == 200, listed.get_data(as_text=True)
    published = {
        row["id"]: (row["pin_move_refusal"], row["pin_outlet"]) for row in listed.get_json()["data"]["addresses"]
    }
    assert published == {
        plain.id: (None, None),
        held.id: ("OUTLET", {"id": outlet.id, "name": outlet.name}),
        shared.id: (None, None),
        driving.id: (None, None),
    }
    for i, address in enumerate((plain, held, shared, driving)):
        response = client.put(
            f"{ADMIN_ADDRESSES.format(sample_user.id)}/{address.id}",
            json=admin_body(at(700 + i * 400)),
            headers=admin_claim_headers,
        )
        if published[address.id][0] is None:
            assert response.status_code == 200, (address.id, response.get_data(as_text=True))
        else:
            assert response.status_code == 400, (address.id, response.get_data(as_text=True))
            assert response.get_json()["error_code"] == "ADDRESS_PIN_OUTLET"


# --------------------------------------------------------------------------- #
# The outlet path: the try-out conversion's first pin, and a stale outlet
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("outlet_pin", [None, at(50)], ids=["pinless_outlet", "pinned_outlet"])
def test_a_tryout_first_pin_on_an_outlet_held_address(
    client,
    admin_claim_headers,
    sample_user,
    sample_product,
    rostered_driver,  # noqa: F811
    local_noon,
    address_fanout,  # noqa: F811
    outlet_pin,
):
    """A try-out point may be a geocoder guess: an outlet that has a pin keeps it, and the address takes it."""
    pinless = _saved(sample_user, None, full_address="Guruh uyi 5")
    outlet = outlet_held(pinless, sample_user, pin=outlet_pin)
    # An open order to the address, so the first pin leaves a history row to read the reason from.
    seeded = _seed(pinless, rostered_driver, None, local_noon.date())

    response = _converted(client, admin_claim_headers, sample_user, sample_product, point=at(300), line="Guruh uyi 5")

    assert response.status_code == 200, response.get_data(as_text=True)
    if outlet_pin is None:
        assert _stored_pin(pinless.id) == pytest.approx(at(300))
        assert _outlet_pin(outlet.id) == pytest.approx(at(300))
    else:
        assert _stored_pin(pinless.id) == pytest.approx(at(50))
        assert _outlet_pin(outlet.id) == at(50)
    reasons = [row.reason for row in OrderEditHistory.query.filter_by(order_id=seeded.order_id)]
    assert reasons == [AddressPinService.ADMIN_REASON] == ["admin edited the address pin"]
    assert AddressPinService.OUTLET_REASON not in reasons


def test_the_customer_outlet_refusal_is_unchanged(client, auth_headers, uy, sample_user):
    outlet_held(uy, sample_user)

    response = client.put(f"{CREATE}/{uy.id}", json=bot_pin_body(at(100)), headers=auth_headers)

    assert response.status_code == 400, response.get_data(as_text=True)
    body = response.get_json()
    assert body["error_code"] == "ADDRESS_PIN_OUTLET"
    assert _details(body) == {"reason": "OUTLET"}
    assert body["message"] == BACKEND_TRANSLATIONS["api.addresses.error.pin_outlet"]["en"]
    assert _stored_pin(uy.id) == BASE


@pytest.mark.parametrize("target", ["moved", "same_point"])
def test_an_outlet_unlinked_while_the_move_waited_is_a_409(admin_user, uy, sample_user, target):
    outlet = outlet_held(uy, sample_user, pin=at(80))
    outlet.address_id = None
    db.session.commit()
    point = at(100) if target == "moved" else BASE
    fields = {"latitude": point[0], "longitude": point[1]}

    with pytest.raises(ConflictError) as refused:
        AddressPinService.apply_pin_change(
            db.session.get(UserAddress, uy.id),
            fields,
            actor=db.session.get(User, admin_user.id),
            customer_rules=False,
            outlet=db.session.get(Outlet, outlet.id),
        )

    assert type(refused.value) is ConflictError
    assert refused.value.error_code == "OUTLET_ADDRESS_CHANGED"
    assert refused.value.message == BACKEND_TRANSLATIONS["api.admin.outlets.error.address_changed"]["en"]
    assert _stored_pin(uy.id) == BASE
    assert _outlet_pin(outlet.id) == at(80)
