"""REAL POSTGRES: two drivers opening a trip on one van at once (spec 2026-11-18 §6.18, §6.20).

Every open takes the active accessories' product rows, then the DeliveryPerson rows, then the trips table, then the
van's row (`VanStockTripOpen.lock_vehicle`), and only then checks `vehicle_busy` (`VanStockService.open_block`). The
van's row serializes two opens on one van even before any accessory exists (no product row to queue on); with an
accessory they already queue on its row. Either way the second open waits for the first, then reads its trip and is
refused `vehicle_busy`: never a second open trip on the van, never a 500 from the partial unique index, never a 40P01.

A van is taken out of service only while it has no stock business (`VehicleService`, `vehicle_holds_stock`): an open
trip is one. The deactivation (`POST /admin/vehicles/<id>/deactivate`, and `PUT /admin/vehicles/<id>` with
`is_active: false`) locks the van's row the way the open does before it checks, so the two serialize on that row:
behind an open it reads the open trip and is refused VEHICLE_HOLDS_STOCK `open_trip`; behind a deactivation the open
reads the van inactive and is refused `vehicle_inactive`.

The interleaving is forced as test_bottle_transfer_races_pg_e2e.py forces its own (`double_tap`): the first open is
held right after `open_block` returns (its locks taken), the second starts only then and must wait on a lock the
first holds. Celery publishing (`enqueued`) is the only thing faked.
"""

import pytest

from business_app.models.bottle import DriverBottleSession
from business_app.models.vehicle import Vehicle
from business_app.services.van_stock_service import VanStockService
from shared.enums import DriverBottleSessionStatus, UserRole, UserType
from tests.integration._van_stock_helpers import make_accessory, make_van
from tests.integration.pg_race_harness import admin_bearer, bearer, double_tap, make_user
from tests.integration.test_bottle_transfer_races_pg_e2e import OPEN_SESSION
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import trip_driver

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

VANS = "/api/v1/admin/vehicles"


def _opens_on(van_id, headers):
    """The staff bot's Load ✅ on the van, with no water (a trip on a van may load none)."""
    return lambda client: client.post(
        OPEN_SESSION, json={"lines": [], "vehicle_id": van_id, "handover_lines": None}, headers=headers
    )


def _takes_out_of_service(van_id, headers, how):
    """The admin vans list: the Deactivate button, or the edit form saved with Active unticked."""
    if how == "deactivate":
        return lambda client: client.post(f"{VANS}/{van_id}/deactivate", headers=headers)
    return lambda client: client.put(f"{VANS}/{van_id}", json={"is_active": False}, headers=headers)


@pytest.mark.parametrize("accessory", [False, True])
def test_two_opens_on_one_van_serialize_and_the_second_is_vehicle_busy(
    pg_app, pg_db, monkeypatch, enqueued, accessory  # noqa: F811
):
    ali = trip_driver(pg_db, "Ali", telegram_id="900000191")
    vali = trip_driver(pg_db, "Vali", telegram_id="900000192")
    if accessory:
        make_accessory(pg_db)
    van_id = make_van(pg_db).id
    ali_id, vali_id = ali.id, vali.id
    ali_headers, vali_headers = bearer(ali), bearer(vali)

    (first_status, first_body), (second_status, second_body) = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        held_method="open_block",
        first_tap=_opens_on(van_id, ali_headers),
        second_tap=_opens_on(van_id, vali_headers),
        owner=VanStockService,
    )

    assert first_status == 201, first_body
    assert first_body["data"]["vehicle"]["id"] == van_id
    assert second_status == 409, second_body
    assert (second_body["error_code"], second_body["details"]) == (
        "BOTTLE_SESSION_VEHICLE_BLOCKED",
        {"block_code": "vehicle_busy"},
    )
    pg_db.session.expire_all()
    open_on_van = DriverBottleSession.query.filter_by(vehicle_id=van_id, status=DriverBottleSessionStatus.OPEN).all()
    assert [s.driver_user_id for s in open_on_van] == [ali_id]
    assert DriverBottleSession.query.filter_by(driver_user_id=vali_id).count() == 0


@pytest.mark.parametrize("how", ["deactivate", "edit"])
@pytest.mark.parametrize("first", ["open", "deactivation"])
def test_an_open_and_the_vans_deactivation_serialize(pg_app, pg_db, monkeypatch, enqueued, first, how):  # noqa: F811
    ali = trip_driver(pg_db, "Ali", telegram_id="900000193")
    admin = make_user(pg_db, "+998901251901", role=UserRole.ADMIN, user_type=UserType.STAFF)
    van_id = make_van(pg_db).id
    ali_id = ali.id
    opens = _opens_on(van_id, bearer(ali))
    takes_out = _takes_out_of_service(van_id, admin_bearer(admin), how)

    # Each side is held right after it has locked the van's row: the open in `open_block`, the deactivation in
    # `vehicle_holds_stock`.
    held_method = "open_block" if first == "open" else "vehicle_holds_stock"
    (first_status, first_body), (second_status, second_body) = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        held_method=held_method,
        first_tap=opens if first == "open" else takes_out,
        second_tap=takes_out if first == "open" else opens,
        owner=VanStockService,
    )

    pg_db.session.expire_all()
    van = pg_db.session.get(Vehicle, van_id)
    trips = DriverBottleSession.query.filter_by(driver_user_id=ali_id).all()
    if first == "open":
        assert first_status == 201, first_body
        assert second_status == 409, second_body
        assert (second_body["error_code"], second_body["details"]) == ("VEHICLE_HOLDS_STOCK", {"reason": "open_trip"})
        assert van.is_active is True
        assert [(t.vehicle_id, t.status) for t in trips] == [(van_id, DriverBottleSessionStatus.OPEN)]
    else:
        assert first_status == 200, first_body
        assert second_status == 409, second_body
        assert (second_body["error_code"], second_body["details"]) == (
            "BOTTLE_SESSION_VEHICLE_BLOCKED",
            {"block_code": "vehicle_inactive"},
        )
        assert van.is_active is False
        assert trips == []
