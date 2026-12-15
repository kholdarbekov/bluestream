"""The delivery-zone, map-centre and address/place settings on the admin Settings page reach the code that uses them
(spec 2026-12-13, group `delivery`).

Each case saves through `PATCH /api/v1/admin/settings` with an admin token, the way the page does, then drives the real
consumer: the website's geo config and public delivery check, the coverage page's JSON-LD, the customer address
routes (create, move), the admin's shared-place case screen, the admin cash collection, and the staff bot's place
total (the bot reads the rows through `shared.settings.bot_sync`, as it does in production). A deploy with no saved
rows keeps today's values.

Faked, as external I/O only: the bot's database read (it returns the real `app_settings` rows) and the cash engine
behind the admin collection route (the route's forwarding is what the gate decides).
"""

import asyncio
import json
from datetime import timedelta
from unittest.mock import Mock

import pytest

from business_app import db as _db
from business_app.models.app_setting import AppSetting
from business_app.utils.timezone_utils import ensure_utc
from shared import business_config, constants
from shared.enums import DeliveryStatus as S
from shared.enums import OrderStatus, UserRole
from shared.settings import REGISTRY, get_setting, store
from shared.settings.bot_sync import SELECT_OVERRIDES, load_settings_snapshot
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.shared_place_builders import BASE_LAT, BASE_LNG, customer, pinned_address
from tests.integration.test_address_duplicate_guard_e2e import bot_pin_body, put_url, uy  # noqa: F401 -- fixtures
from tests.integration.test_admin_order_reschedule import _seed, rostered_driver  # noqa: F401 -- fixture
from tests.integration.test_shared_place_admin_review_api import _delivered, _detail
from tests.unit.test_cod_collection_access_api import _manager_headers
from tests.unit.test_staff_bot_place_cod_attribution import customer_statement

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
CLIENT = "/api/v1/admin/settings/client"
GEO_CONFIG = "/api/v1/addresses/geo-config"
CHECK_DELIVERY = "/api/public/check-delivery"
ADDRESSES = "/api/v1/auth/addresses"
COLLECTIONS = "/api/v1/admin/staff/cash-reconciliation/collections"

# Keys whose today's value is the config class's (business_config copied into base.py).
CONFIG_KEYS = (
    "PLACE_SUGGESTION_RADIUS_M",
    "SHARED_PLACE_CANDIDATE_RADIUS_M",
    "SHARED_PLACE_DRIVER_ANSWER_WINDOW_S",
    "ADDRESS_DUPLICATE_RADIUS_M",
    "ADDRESS_MOVE_MAX_M",
)

# A small square around Samarkand: far outside the shipped Tashkent zone.
SAMARKAND = (39.65, 66.96)
SAMARKAND_ZONE = [[39.60, 66.90], [39.70, 66.90], [39.70, 67.02], [39.60, 67.02]]
# A zone moved to another city is saved with its map centre (the zone must hold the centre).
SAMARKAND_CENTRE = {"MAP_CENTER_LATITUDE": SAMARKAND[0], "MAP_CENTER_LONGITUDE": SAMARKAND[1]}


def _client(app):
    return app.test_client(use_cookies=False)


def _saved(app, headers, changes):
    response = _client(app).patch(SETTINGS, json={"changes": changes}, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)


def _reset(app, headers, keys):
    response = _client(app).post(RESET, json={"keys": keys}, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)


def _refused(app, headers, changes):
    response = _client(app).patch(SETTINGS, json={"changes": changes}, headers=headers)
    assert response.status_code == 400, response.get_data(as_text=True)
    return response.get_json()["data"]["errors"]


def _refused_reset(app, headers, keys):
    response = _client(app).post(RESET, json={"keys": keys}, headers=headers)
    assert response.status_code == 400, response.get_data(as_text=True)
    return response.get_json()["data"]["errors"]


def _geo(app):
    response = _client(app).get(GEO_CONFIG)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def _deliverable(app, point):
    response = _client(app).get(CHECK_DELIVERY, query_string={"lat": point[0], "lng": point[1]})
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["is_deliverable"]


def _bot_reads_the_rows(monkeypatch):
    """The staff/customer bot's own read: `load_settings_snapshot` over its pool, here the real rows as asyncpg returns
    a json column (its text). A bot process has no pull loader."""

    class Pool:
        async def fetchall(self, query, *args):
            assert query == SELECT_OVERRIDES
            return [{"key": row.key, "value": json.dumps(row.value)} for row in AppSetting.query.all()]

    monkeypatch.setattr(store, "_loader", None)
    assert asyncio.run(load_settings_snapshot(Pool())) is True


# --------------------------------------------------------------------------- #
# No saved rows
# --------------------------------------------------------------------------- #


def test_with_no_saved_rows_every_setting_keeps_today_s_value(app, db, admin_claim_headers):
    response = _client(app).get(SETTINGS, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    rows = {row["key"]: row for row in response.get_json()["data"]["settings"]}

    for key in CONFIG_KEYS:
        today = dict.__getitem__(app.config, key)
        assert today == getattr(business_config, key), key
        row = rows[key]
        assert (row["group"], REGISTRY[key].apply) == ("delivery", "live"), key
        assert (row["default_value"], row["effective_value"], row["override_value"]) == (today, today, None), key
    shipped = {
        "TASHKENT_POLYGON": constants.TASHKENT_POLYGON,
        "MAP_CENTER_LATITUDE": constants.TASHKENT_COORDINATES["latitude"],
        "MAP_CENTER_LONGITUDE": constants.TASHKENT_COORDINATES["longitude"],
        "PLACE_COD_COLLECTION_ENABLED": business_config.PLACE_COD_COLLECTION_ENABLED,
    }
    for key, today in shipped.items():
        row = rows[key]
        assert (row["default_value"], row["effective_value"], row["override_value"]) == (today, today, None), key
        assert get_setting(key) == today, key
    assert app.config["PLACE_COD_COLLECTION_ENABLED"] is business_config.PLACE_COD_COLLECTION_ENABLED

    geo = _geo(app)
    assert geo["center"] == {"latitude": 41.2995, "longitude": 69.2401}
    assert geo["polygon"] == constants.TASHKENT_POLYGON
    assert (_deliverable(app, BASE), _deliverable(app, SAMARKAND)) == (True, False)
    published = _client(app).get(CLIENT, headers=admin_claim_headers).get_json()["data"]
    assert (published["MAP_CENTER_LATITUDE"], published["MAP_CENTER_LONGITUDE"]) == (41.2995, 69.2401)


def test_a_broken_zone_or_an_out_of_range_value_is_refused(app, db, admin_claim_headers):
    for zone in (
        SAMARKAND_ZONE[:2],
        {"points": SAMARKAND_ZONE},
        [[39.6, 66.9], [39.7, 66.9], [39.7]],
        [[39.6, 66.9], [39.7, 66.9], [39.7, "67.0"]],
        [[39.6, 66.9], [39.7, 66.9], [91.0, 67.0]],
        [[39.6, 66.9], [39.7, 66.9], [39.7, True]],
    ):
        assert "TASHKENT_POLYGON" in _refused(app, admin_claim_headers, {"TASHKENT_POLYGON": zone}), zone
    assert "MAP_CENTER_LATITUDE" in _refused(app, admin_claim_headers, {"MAP_CENTER_LATITUDE": 91})
    assert "ADDRESS_MOVE_MAX_M" in _refused(app, admin_claim_headers, {"ADDRESS_MOVE_MAX_M": 5})
    # The place-suggestion sweep runs in the request; past 100 m the admin's panel would crawl.
    assert "PLACE_SUGGESTION_RADIUS_M" in _refused(app, admin_claim_headers, {"PLACE_SUGGESTION_RADIUS_M": 101})
    assert "SHARED_PLACE_DRIVER_ANSWER_WINDOW_S" in _refused(
        app, admin_claim_headers, {"SHARED_PLACE_DRIVER_ANSWER_WINDOW_S": 10}
    )
    assert AppSetting.query.count() == 0
    assert _geo(app)["polygon"] == constants.TASHKENT_POLYGON


def test_a_zone_that_does_not_hold_the_map_centre_is_refused(app, db, admin_claim_headers):
    # The shipped zone pasted in GeoJSON [longitude, latitude] order: every number is in range (69 is a valid
    # latitude), so only the map-centre check stops a zone that would refuse every pin.
    swapped = [[lng, lat] for lat, lng in constants.TASHKENT_POLYGON]
    errors = _refused(app, admin_claim_headers, {"TASHKENT_POLYGON": swapped})
    assert "[latitude, longitude]" in errors["TASHKENT_POLYGON"]
    # A zone moved alone to another city, and a map centre moved alone out of the zone, are refused alike.
    assert "TASHKENT_POLYGON" in _refused(app, admin_claim_headers, {"TASHKENT_POLYGON": SAMARKAND_ZONE})
    assert "TASHKENT_POLYGON" in _refused(app, admin_claim_headers, SAMARKAND_CENTRE)
    assert AppSetting.query.count() == 0
    assert _geo(app)["polygon"] == constants.TASHKENT_POLYGON
    assert (_deliverable(app, BASE), _deliverable(app, SAMARKAND)) == (True, False)


# --------------------------------------------------------------------------- #
# The delivery zone and the map centre
# --------------------------------------------------------------------------- #


def test_the_saved_zone_is_the_one_every_surface_checks_and_draws(
    app, db, admin_claim_headers, auth_headers, monkeypatch
):
    _saved(app, admin_claim_headers, {"TASHKENT_POLYGON": SAMARKAND_ZONE, **SAMARKAND_CENTRE})

    # The website's maps and the public delivery check.
    assert _geo(app)["polygon"] == SAMARKAND_ZONE
    assert (_deliverable(app, SAMARKAND), _deliverable(app, BASE)) == (True, False)
    # The coverage page's GeoShape JSON-LD.
    page = _client(app).get("/coverage")
    assert page.status_code == 200
    assert "39.6,66.9 39.7,66.9 39.7,67.02 39.6,67.02" in page.get_data(as_text=True)
    # A customer's new pin: refused inside Tashkent, saved inside the new zone.
    refused = _client(app).post(ADDRESSES, json=bot_pin_body(BASE), headers=auth_headers)
    assert refused.status_code == 400, refused.get_data(as_text=True)
    saved = _client(app).post(ADDRESSES, json=bot_pin_body(SAMARKAND), headers=auth_headers)
    assert saved.status_code == 201, saved.get_data(as_text=True)
    # The bots check a shared pin with the same rule, from the rows they read themselves.
    _bot_reads_the_rows(monkeypatch)
    assert (constants.is_within_tashkent(*SAMARKAND), constants.is_within_tashkent(*BASE)) == (True, False)


def test_resetting_the_zone_brings_back_the_shipped_one(app, db, admin_claim_headers):
    _saved(app, admin_claim_headers, {"TASHKENT_POLYGON": SAMARKAND_ZONE, **SAMARKAND_CENTRE})
    # Reset alone, the shipped zone would not hold the Samarkand centre.
    assert "TASHKENT_POLYGON" in _refused_reset(app, admin_claim_headers, ["TASHKENT_POLYGON"])
    _reset(app, admin_claim_headers, ["TASHKENT_POLYGON", "MAP_CENTER_LATITUDE", "MAP_CENTER_LONGITUDE"])

    assert _geo(app)["polygon"] == constants.TASHKENT_POLYGON
    assert (_deliverable(app, BASE), _deliverable(app, SAMARKAND)) == (True, False)


def test_the_saved_map_centre_is_where_the_website_and_admin_maps_open(app, db, admin_claim_headers):
    _saved(app, admin_claim_headers, {"MAP_CENTER_LATITUDE": 41.33, "MAP_CENTER_LONGITUDE": 69.3})

    assert _geo(app)["center"] == {"latitude": 41.33, "longitude": 69.3}
    published = _client(app).get(CLIENT, headers=admin_claim_headers).get_json()["data"]
    assert (published["MAP_CENTER_LATITUDE"], published["MAP_CENTER_LONGITUDE"]) == (41.33, 69.3)
    # Only the view moves: the delivery zone stays.
    assert _geo(app)["polygon"] == constants.TASHKENT_POLYGON


# --------------------------------------------------------------------------- #
# Addresses: the duplicate radius and the pin-move cap
# --------------------------------------------------------------------------- #


def test_the_saved_duplicate_radius_decides_when_a_customer_is_asked(
    app, db, admin_claim_headers, auth_headers, uy  # noqa: F811
):
    assert app.config["ADDRESS_DUPLICATE_RADIUS_M"] == 50
    asked = _client(app).post(ADDRESSES, json=bot_pin_body(at(30)), headers=auth_headers)
    assert asked.status_code == 409, asked.get_data(as_text=True)
    assert asked.get_json()["error_code"] == "ADDRESS_POSSIBLE_DUPLICATE"

    _saved(app, admin_claim_headers, {"ADDRESS_DUPLICATE_RADIUS_M": 20})

    saved = _client(app).post(ADDRESSES, json=bot_pin_body(at(30)), headers=auth_headers)
    assert saved.status_code == 201, saved.get_data(as_text=True)


def test_the_saved_move_cap_decides_how_far_a_delivered_to_pin_moves(
    app, db, admin_claim_headers, auth_headers, uy, rostered_driver, local_noon, put_url  # noqa: F811
):
    _seed(uy, rostered_driver, S.DELIVERED, local_noon.date(), order_status=OrderStatus.DELIVERED)
    assert app.config["ADDRESS_MOVE_MAX_M"] == 150
    target = {"latitude": at(120)[0], "longitude": at(120)[1]}

    _saved(app, admin_claim_headers, {"ADDRESS_MOVE_MAX_M": 100})
    refused = _client(app).put(put_url(uy.id), json=target, headers=auth_headers)
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["error_code"] == "ADDRESS_MOVE_TOO_FAR"

    _reset(app, admin_claim_headers, ["ADDRESS_MOVE_MAX_M"])
    allowed = _client(app).put(put_url(uy.id), json=target, headers=auth_headers)
    assert allowed.status_code == 200, allowed.get_data(as_text=True)


# --------------------------------------------------------------------------- #
# Places: the driver's answer window and place cash collection
# --------------------------------------------------------------------------- #


def test_the_saved_answer_window_decides_when_a_case_stops_waiting_for_the_driver(app, db, admin_claim_headers):
    u = customer(db, "Jasur")
    case, *_ = _delivered(db, u, pinned_address(db, u, BASE_LAT, BASE_LNG))
    case.created_at = ensure_utc(case.created_at) - timedelta(minutes=6)
    _db.session.commit()
    assert _detail(case.id, admin_claim_headers)["driver_status"] == "awaiting"  # 15 min today

    _saved(app, admin_claim_headers, {"SHARED_PLACE_DRIVER_ANSWER_WINDOW_S": 300})

    assert _detail(case.id, admin_claim_headers)["driver_status"] == "no_answer"


def test_switching_place_collection_off_reaches_the_admin_route_and_the_staff_bot(
    app, db, admin_claim_headers, admin_user, sample_user, monkeypatch
):
    posted = Mock(return_value=Mock(id=1, driver_cash_session_id=None, to_dict=lambda: {"id": 1}))
    monkeypatch.setattr(
        "business_app.services.cash_collection_service.CashCollectionService.post_collection", posted
    )
    from staff_bot.handlers.delivery.cash_collection import CashCollectionHandler

    def collect():
        response = _client(app).post(
            COLLECTIONS,
            headers=_manager_headers(app, admin_user.id, UserRole.ADMIN.value),
            json={
                "customer_id": sample_user.id,
                "amount": 40000,
                "source": "standalone_meeting",
                "notes": "Office paid in cash",
                "delivery_address_id": 44,
            },
        )
        assert response.status_code == 201, response.get_data(as_text=True)
        return posted.call_args.kwargs["delivery_address_id"]

    _saved(app, admin_claim_headers, {"PLACE_COD_COLLECTION_ENABLED": True})
    assert collect() == 44
    with monkeypatch.context() as bot:
        _bot_reads_the_rows(bot)
        assert CashCollectionHandler._resolved_place(customer_statement()) == (42, 35000.0)

    _saved(app, admin_claim_headers, {"PLACE_COD_COLLECTION_ENABLED": False})
    assert collect() is None
    _bot_reads_the_rows(monkeypatch)
    assert CashCollectionHandler._resolved_place(customer_statement()) == (42, 0.0)
