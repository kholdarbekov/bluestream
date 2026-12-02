"""The outlet's Move pin, end to end (spec 2026-11-23 §4.3, Q4 part 2): `PUT /api/v1/admin/sales/outlets/<id>/pin`
moves the outlet's pin and the pin of the address it holds together, through the one locked pin write
(`AddressPinService` with `outlet=` and `OUTLET_REASON`). The driver carrying an order there is told, the history and
the audit name the outlet, the duplicate question is asked, the zone is enforced, a prospect without an address moves
only its own pin, and a manager may not move the pin of an outlet on his own plan.

Driven through the HTTP routes the admin UI and the staff bot call, with the bodies they send. The post-commit seams
(`address_fanout`) and the audit sink (`audit_events`) are recorded against their real signatures.
"""

import pytest
from sqlalchemy import update

from business_app import db
from business_app.models.order import OrderEditHistory
from business_app.models.sales import Outlet
from business_app.models.user import UserAddress
from business_app.services.address_pin_service import AddressPinService
from business_app.services.sales.outlet_service import OutletService
from business_app.utils.audit_logger import AuditEventType, AuditSeverity
from shared.enums import DeliveryStatus as S
from shared.enums import UserRole
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.sales_pay_builders import claim_headers, make_outlet, staff_agent, utc_at
from tests.integration.test_address_duplicate_guard_e2e import (  # noqa: F401  fixture `uy`
    ADMIN_ADDRESSES,
    _saved,
    _stored_pin,
    uy,
)
from tests.integration.test_address_move_origin import _anchor, _deliver, w  # noqa: F401  fixture `w`
from tests.integration.test_admin_order_address_change import address_fanout  # noqa: F401  fixture
from tests.integration.test_admin_order_reschedule import (  # noqa: F401  fixtures
    _seed,
    audit_events,
    rostered_driver,
)
from tests.integration.test_outlet_held_address_pin import (  # noqa: F401  fixture
    _outlet_pin,
    _pin_moved_audits,
    operator_claim_headers,
    outlet_held,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  fixture

pytestmark = pytest.mark.integration

OUTLET = "/api/v1/admin/sales/outlets/{}"
MOVE_PIN = OUTLET + "/pin"


def _pin_body(point, **extra):
    """The Move pin modal's body: the picked point as plain numbers."""
    return {"latitude": point[0], "longitude": point[1], **extra}


def _history_reasons(order_id):
    return [row.reason for row in OrderEditHistory.query.filter_by(order_id=order_id)]


def _outlet_pin_audits(audit_events):  # noqa: F811
    """The audit rows of a Move pin that moved only the outlet's pin (a prospect, or the heal)."""
    return [event for event in audit_events if event["action"] == "outlet_pin_moved"]


def _outlet_pin_audit(outlet_id, actor_id, before, after, pin_moved_m, address_id=None):
    """The whole `audit_logger.log_event` call an outlet-only pin move makes, as bound by `audit_events`."""
    return {
        "event_type": AuditEventType.USER_UPDATED,
        "action": "outlet_pin_moved",
        "severity": AuditSeverity.MEDIUM,
        "resource_type": "outlet",
        "resource_id": str(outlet_id),
        "description": None,
        "old_values": {"latitude": before[0], "longitude": before[1]},
        "new_values": {"latitude": after[0], "longitude": after[1]},
        "success": True,
        "error_message": None,
        "duration_ms": None,
        "additional_data": {
            "actor_id": actor_id,
            "outlet_id": outlet_id,
            "address_id": address_id,
            "pin_moved_m": pin_moved_m,
        },
    }


# --------------------------------------------------------------------------- #
# Both pins move, and everyone is told
# --------------------------------------------------------------------------- #


def test_move_pin_moves_both_pins_and_tells_the_driver(
    client,
    admin_claim_headers,
    admin_user,
    uy,  # noqa: F811
    sample_user,
    rostered_driver,  # noqa: F811
    local_noon,
    address_fanout,  # noqa: F811
    audit_events,  # noqa: F811
):
    outlet = outlet_held(uy, sample_user)
    seeded = _seed(uy, rostered_driver, S.PICKED_UP, local_noon.date())

    response = client.put(MOVE_PIN.format(outlet.id), json=_pin_body(at(100)), headers=admin_claim_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    moved = response.get_json()["data"]["outlet"]
    assert (moved["latitude"], moved["longitude"]) == pytest.approx(at(100))
    assert _stored_pin(uy.id) == pytest.approx(at(100))
    assert _outlet_pin(outlet.id) == pytest.approx(at(100))
    driver_calls = address_fanout.calls["driver"]
    assert len(driver_calls) == 1
    assert driver_calls[0]["driver_id"] == rostered_driver.id
    assert driver_calls[0]["payload"]["pin_moved_m"] == 100
    assert _history_reasons(seeded.order_id) == [AddressPinService.OUTLET_REASON] == ["admin moved the outlet pin"]
    audits = _pin_moved_audits(audit_events)
    assert len(audits) == 1
    assert audits[0]["resource_id"] == str(uy.id)
    assert audits[0]["additional_data"] == {
        "user_id": sample_user.id,
        "actor_id": admin_user.id,
        "pin_moved_m": 100,
        "order_ids": [seeded.order_id],
        "outlet_id": outlet.id,
    }
    assert _outlet_pin_audits(audit_events) == []  # the address audit names the outlet: one row per move
    # The Users page and the outlet drawer read the same pin.
    rows = client.get(ADMIN_ADDRESSES.format(sample_user.id), headers=admin_claim_headers).get_json()["data"]
    row = next(row for row in rows["addresses"] if row["id"] == uy.id)
    card = client.get(OUTLET.format(outlet.id), headers=admin_claim_headers).get_json()["data"]["outlet"]
    assert (row["latitude"], row["longitude"]) == (card["latitude"], card["longitude"])
    assert (card["latitude"], card["longitude"]) == pytest.approx(at(100))


def test_move_pin_asks_the_duplicate_question(client, admin_claim_headers, uy, sample_user):  # noqa: F811
    outlet = outlet_held(uy, sample_user)
    _saved(sample_user, at(500))

    asked = client.put(MOVE_PIN.format(outlet.id), json=_pin_body(at(514)), headers=admin_claim_headers)

    assert asked.status_code == 409, asked.get_data(as_text=True)
    body = asked.get_json()
    assert body["error_code"] == "ADDRESS_POSSIBLE_DUPLICATE"
    assert body["details"]["move_address_id"] is None
    assert _stored_pin(uy.id) == BASE
    assert _outlet_pin(outlet.id) == BASE

    confirmed = client.put(
        MOVE_PIN.format(outlet.id), json=_pin_body(at(514), confirm_duplicate=True), headers=admin_claim_headers
    )

    assert confirmed.status_code == 200, confirmed.get_data(as_text=True)
    assert _stored_pin(uy.id) == pytest.approx(at(514))
    assert _outlet_pin(outlet.id) == pytest.approx(at(514))


def test_move_pin_out_of_the_zone_moves_nothing(
    client, admin_claim_headers, uy, sample_user, address_fanout, audit_events  # noqa: F811
):
    outlet = outlet_held(uy, sample_user)

    response = client.put(
        MOVE_PIN.format(outlet.id), json={"latitude": 51.5, "longitude": 0.12}, headers=admin_claim_headers
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    # The outlet writes' zone code: the admin UI's pin modal explains it, so the interceptor does not toast it too.
    assert response.get_json()["error_code"] == "SALES_OUTLET_OUTSIDE_ZONE"
    assert _stored_pin(uy.id) == BASE
    assert _outlet_pin(outlet.id) == BASE
    assert address_fanout.calls["driver"] == []
    assert _pin_moved_audits(audit_events) == []


def test_move_pin_on_a_prospect_moves_only_the_outlet(
    client, admin_claim_headers, admin_user, uy, address_fanout, audit_events  # noqa: F811
):
    """The prospect's geofence decides its verified visits and so pay: the move is audited on the outlet."""
    prospect = make_outlet(db, onboarded_by=None, created_at=utc_at(2026, 9, 1, 9), stage="prospect", pin=BASE)
    addresses_before = [(row.id, row.latitude, row.longitude) for row in UserAddress.query.order_by(UserAddress.id)]

    response = client.put(MOVE_PIN.format(prospect.id), json=_pin_body(at(100)), headers=admin_claim_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()["data"]["outlet"]["address_id"] is None
    assert _outlet_pin(prospect.id) == pytest.approx(at(100))
    addresses_after = [(row.id, row.latitude, row.longitude) for row in UserAddress.query.order_by(UserAddress.id)]
    assert addresses_after == addresses_before
    assert address_fanout.calls["driver"] == []
    assert _pin_moved_audits(audit_events) == []
    assert _outlet_pin_audits(audit_events) == [
        _outlet_pin_audit(prospect.id, admin_user.id, BASE, at(100), 100)
    ]


def test_move_pin_on_a_prospect_out_of_the_zone_moves_nothing(client, admin_claim_headers, audit_events):  # noqa: F811
    prospect = make_outlet(db, onboarded_by=None, created_at=utc_at(2026, 9, 1, 9), stage="prospect", pin=BASE)

    response = client.put(
        MOVE_PIN.format(prospect.id), json={"latitude": 51.5, "longitude": 0.12}, headers=admin_claim_headers
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["error_code"] == "SALES_OUTLET_OUTSIDE_ZONE"
    assert _outlet_pin(prospect.id) == BASE
    assert _outlet_pin_audits(audit_events) == []


def test_a_prospect_adopted_while_the_move_waited_moves_its_new_address_too(
    admin_user, uy, sample_user, address_fanout  # noqa: F811
):
    """The caller read the outlet as a prospect; an approval that adopted `uy` committed before the move took the
    outlet's lock. The move reads the outlet again under that lock, so it takes the held path: both pins move."""
    outlet = make_outlet(db, onboarded_by=None, created_at=uy.created_at, user=sample_user, pin=BASE)
    stale = db.session.get(Outlet, outlet.id)
    assert stale.address_id is None
    db.session.execute(
        update(Outlet)
        .where(Outlet.id == outlet.id)
        .values(address_id=uy.id)
        .execution_options(synchronize_session=False)
    )
    assert stale.address_id is None  # the caller's copy is still the prospect it loaded

    OutletService.move_pin(stale, *at(100), admin_user.id, confirm_duplicate=False)

    assert _outlet_pin(outlet.id) == pytest.approx(at(100))
    assert _stored_pin(uy.id) == pytest.approx(at(100))


def test_move_pin_to_the_address_point_heals_a_drifted_outlet(
    client,
    admin_claim_headers,
    admin_user,
    uy,  # noqa: F811
    sample_user,
    rostered_driver,  # noqa: F811
    local_noon,
    address_fanout,  # noqa: F811
    audit_events,  # noqa: F811
):
    """The reachable no-op: the address already sits at the target while the outlet's pin has drifted from it. The
    address does not move, so nobody is told and the order and the address record nothing; the outlet takes the
    address's pin (the no-op branch of the locked pin write), which moves its geofence, so the outlet's audit row
    records that. The reverse (the outlet already at the target, the address elsewhere) is a real
    move of the address and goes through the duplicate question like any other."""
    outlet = outlet_held(uy, sample_user, pin=at(80))
    seeded = _seed(uy, rostered_driver, S.PICKED_UP, local_noon.date())

    response = client.put(MOVE_PIN.format(outlet.id), json=_pin_body(BASE), headers=admin_claim_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    healed = response.get_json()["data"]["outlet"]
    assert (healed["latitude"], healed["longitude"]) == BASE
    assert _outlet_pin(outlet.id) == BASE
    assert _stored_pin(uy.id) == BASE
    assert address_fanout.calls["driver"] == []
    assert _history_reasons(seeded.order_id) == []
    assert _pin_moved_audits(audit_events) == []
    assert _outlet_pin_audits(audit_events) == [
        _outlet_pin_audit(outlet.id, admin_user.id, at(80), BASE, 80, address_id=uy.id)
    ]


def test_move_pin_works_on_a_lost_outlet(client, admin_claim_headers, uy, sample_user):  # noqa: F811
    outlet = make_outlet(db, onboarded_by=None, created_at=uy.created_at, user=sample_user, stage="lost", pin=BASE)
    outlet.address_id = uy.id
    db.session.commit()

    response = client.put(MOVE_PIN.format(outlet.id), json=_pin_body(at(100)), headers=admin_claim_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _stored_pin(uy.id) == pytest.approx(at(100))
    assert _outlet_pin(outlet.id) == pytest.approx(at(100))
    rows = client.get(ADMIN_ADDRESSES.format(sample_user.id), headers=admin_claim_headers).get_json()["data"]
    row = next(row for row in rows["addresses"] if row["id"] == uy.id)
    # A lost outlet still holds its address, so the Users page still sends the admin to the outlet.
    assert row["pin_move_refusal"] == "OUTLET"
    assert row["pin_outlet"] == {"id": outlet.id, "name": outlet.name}


# --------------------------------------------------------------------------- #
# Who may move it
# --------------------------------------------------------------------------- #


def test_a_manager_cannot_move_the_pin_of_an_outlet_on_his_own_plan(
    app, client, uy, sample_user, manager_claim_headers, audit_events  # noqa: F811
):
    mansur = staff_agent(db, phone="+998901238411", first_name="Mansur", role=UserRole.MANAGER)
    outlet = outlet_held(uy, sample_user)
    outlet.assigned_agent_user_id = mansur.id
    db.session.commit()

    refused = client.put(
        MOVE_PIN.format(outlet.id), json=_pin_body(at(100)), headers=claim_headers(app, mansur, "manager")
    )

    assert refused.status_code == 403, refused.get_data(as_text=True)
    body = refused.get_json()
    assert body["error_code"] == "SALES_PAY_SELF_DECISION"
    assert body["details"] == {"agent_user_id": mansur.id}
    assert _stored_pin(uy.id) == BASE
    assert _outlet_pin(outlet.id) == BASE
    assert _pin_moved_audits(audit_events) == []

    allowed = client.put(MOVE_PIN.format(outlet.id), json=_pin_body(at(100)), headers=manager_claim_headers)

    assert allowed.status_code == 200, allowed.get_data(as_text=True)
    assert _stored_pin(uy.id) == pytest.approx(at(100))
    assert _outlet_pin(outlet.id) == pytest.approx(at(100))


def test_operators_and_agents_cannot_move_outlet_pins(
    client,
    operator_claim_headers,  # noqa: F811
    sales_agent_user,
    sales_agent_auth_headers,
    uy,  # noqa: F811
    sample_user,
):
    outlet = outlet_held(uy, sample_user)
    outlet.assigned_agent_user_id = sales_agent_user.id
    db.session.commit()

    by_operator = client.put(MOVE_PIN.format(outlet.id), json=_pin_body(at(100)), headers=operator_claim_headers)

    assert by_operator.status_code == 403, by_operator.get_data(as_text=True)
    assert _outlet_pin(outlet.id) == BASE

    # The agent's outlet edit carries no pin: the coordinates are dropped, the notes land.
    by_agent = client.put(
        f"/api/v1/staff/sales/outlets/{outlet.id}",
        json={"notes": "x", "latitude": 41.4, "longitude": 69.3},
        headers=sales_agent_auth_headers,
    )

    assert by_agent.status_code == 200, by_agent.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(Outlet, outlet.id).notes == "x"
    assert _outlet_pin(outlet.id) == BASE
    assert _stored_pin(uy.id) == BASE


# --------------------------------------------------------------------------- #
# The move is a staff correction: the customer's move cap is measured from it
# --------------------------------------------------------------------------- #


def test_move_pin_records_the_staff_anchor(w, uy, sample_user):  # noqa: F811
    _deliver(w, uy)
    outlet = outlet_held(uy, sample_user)

    response = w.client.put(MOVE_PIN.format(outlet.id), json=_pin_body(at(400)), headers=w.admin)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _stored_pin(uy.id) == pytest.approx(at(400))
    assert _anchor(uy.id) == _stored_pin(uy.id)
    assert db.session.get(UserAddress, uy.id).move_anchor_at is not None
