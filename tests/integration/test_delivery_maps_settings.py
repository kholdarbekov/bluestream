"""The maps, road-engine and road-time cache settings on the admin Settings page reach the code that uses them
(spec 2026-12-13, group `delivery`).

Each case saves through `PATCH /api/v1/admin/settings` with an admin token, the way the page does, then drives the real
consumer: the address lookup endpoint (`POST /addresses/reverse-geocode`), the dispatch map's road line
(`GET /admin/dispatch/routes/<id>/geometry`) and the distance matrix the route engine prices routes with
(`MapsService.get_distance_matrix`). A deploy with no saved rows keeps today's values.

Faked, as external I/O only: the HTTP calls to Nominatim / Google / OSRM, and the matrix's Redis write (to read the
lifetime it was given).
"""

from unittest.mock import MagicMock

import pytest

from business_app.services import maps_service as maps_module
from business_app.services.maps_service import MapsService
from business_app.utils import distance_matrix as dm
from business_app.utils import http_client as http_client_module
from business_app.utils.helpers import calculate_distance
from shared.redis_keyspace import RedisKeyspace
from shared.settings import REGISTRY, get_setting
from tests.integration.test_admin_dispatch_route_geometry import _delivery, _get, _road, _route
from tests.unit.test_maps_service_osrm_selfhosted import _OSRM_PAYLOAD, _fake_response

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
REVERSE = "/api/v1/addresses/reverse-geocode"

# Keys whose today's value is the config class's (env, else the shipped value).
CONFIG_KEYS = (
    "MAPS_PROVIDER",
    "OSRM_PUBLIC_FALLBACK_ENABLED",
    "LEGACY_MATRIX_PROVIDERS_ENABLED",
    "MATRIX_CACHE_TTL_STATIC_SECONDS",
    "MATRIX_CACHE_TTL_TRAFFIC_SECONDS",
    "MATRIX_LIVE_ORIGIN_TTL_SECONDS",
)
# Keys that were code literals: the literal moved into the def.
LITERAL_KEYS = {
    "AVG_CITY_SPEED_KMH": 25.0,
    "GEOMETRY_CACHE_TTL_SECONDS": 900,
    "GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS": 60,
}

DRIVER_AT = (41.300, 69.250)
STOPS = [(41.310, 69.270), (41.320, 69.280)]


def _client(app):
    return app.test_client(use_cookies=False)


def _saved(app, headers, changes):
    response = _client(app).patch(SETTINGS, json={"changes": changes}, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)


def _refused(app, headers, changes):
    response = _client(app).patch(SETTINGS, json={"changes": changes}, headers=headers)
    assert response.status_code == 400, response.get_data(as_text=True)
    return response.get_json()["data"]["errors"]


def test_with_no_saved_rows_every_setting_keeps_today_s_value(app, db, admin_claim_headers):
    response = _client(app).get(SETTINGS, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    rows = {row["key"]: row for row in response.get_json()["data"]["settings"]}

    for key in CONFIG_KEYS:
        today = dict.__getitem__(app.config, key)
        row = rows[key]
        assert row["group"] == "delivery" and REGISTRY[key].apply == "live", key
        assert (row["default_value"], row["effective_value"], row["override_value"]) == (today, today, None), key
    for key, literal in LITERAL_KEYS.items():
        row = rows[key]
        assert (row["default_value"], row["effective_value"], row["override_value"]) == (literal, literal, None), key
        assert get_setting(key) == literal, key
    assert rows["MAPS_PROVIDER"]["choices"] == ["google", "yandex", "osm"]
    # The shipped base values (no env in the test run sets them).
    assert (app.config["MATRIX_CACHE_TTL_STATIC_SECONDS"], app.config["MATRIX_CACHE_TTL_TRAFFIC_SECONDS"]) == (
        86400,
        1800,
    )
    assert app.config["MATRIX_LIVE_ORIGIN_TTL_SECONDS"] == 120
    assert (app.config["OSRM_PUBLIC_FALLBACK_ENABLED"], app.config["LEGACY_MATRIX_PROVIDERS_ENABLED"]) == (
        False,
        False,
    )


def test_out_of_range_and_unknown_values_are_refused(app, db, admin_claim_headers):
    assert "MAPS_PROVIDER" in _refused(app, admin_claim_headers, {"MAPS_PROVIDER": "here"})
    assert "AVG_CITY_SPEED_KMH" in _refused(app, admin_claim_headers, {"AVG_CITY_SPEED_KMH": 0})
    assert "GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS" in _refused(
        app, admin_claim_headers, {"GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS": 1}
    )


def test_a_lookup_service_whose_api_key_is_not_configured_is_refused(app, db, admin_claim_headers, monkeypatch):
    monkeypatch.setitem(app.config, "GOOGLE_MAPS_API_KEY", None)
    monkeypatch.setitem(app.config, "YANDEX_MAPS_API_KEY", "")
    for provider, key_name in (("google", "GOOGLE_MAPS_API_KEY"), ("yandex", "YANDEX_MAPS_API_KEY")):
        errors = _refused(app, admin_claim_headers, {"MAPS_PROVIDER": provider})
        assert key_name in errors["MAPS_PROVIDER"], provider
    assert get_setting("MAPS_PROVIDER") == app.config["MAPS_PROVIDER"]

    # OpenStreetMap needs no key; a configured key lets its provider be chosen.
    _saved(app, admin_claim_headers, {"MAPS_PROVIDER": "osm"})
    monkeypatch.setitem(app.config, "YANDEX_MAPS_API_KEY", "test-yandex-key")
    _saved(app, admin_claim_headers, {"MAPS_PROVIDER": "yandex"})
    assert get_setting("MAPS_PROVIDER") == "yandex"


def test_the_saved_lookup_service_is_the_one_an_address_lookup_calls(
    app, db, admin_claim_headers, auth_headers, monkeypatch
):
    monkeypatch.setitem(app.config, "MAPS_PROVIDER", "osm")  # this environment's .env value
    monkeypatch.setitem(app.config, "GOOGLE_MAPS_API_KEY", "test-google-key")
    calls = []

    def fake_get(url, *args, **kwargs):
        calls.append(url)
        response = MagicMock()
        response.raise_for_status.return_value = None
        if "googleapis.com" in url:
            response.json.return_value = {
                "status": "OK",
                "results": [{"formatted_address": "Amir Temur 1, Tashkent", "address_components": []}],
            }
        else:
            response.json.return_value = {"display_name": "Amir Temur 1, Toshkent", "address": {}}
        return response

    monkeypatch.setattr(maps_module.requests, "get", fake_get)
    point = {"latitude": 41.3111, "longitude": 69.2797}

    assert _client(app).post(REVERSE, json=point, headers=auth_headers).status_code == 200
    assert calls[-1].startswith("https://nominatim.openstreetmap.org/")

    _saved(app, admin_claim_headers, {"MAPS_PROVIDER": "google"})
    response = _client(app).post(REVERSE, json=point, headers=auth_headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    assert calls[-1] == "https://maps.googleapis.com/maps/api/geocode/json"
    assert len(calls) == 2


def test_the_saved_switch_lets_the_dispatch_map_draw_from_the_public_osrm_server(
    app, db, admin_claim_headers, admin_auth_headers, delivery_driver, sample_user, monkeypatch
):
    monkeypatch.setitem(app.config, "OSRM_BASE_URL", "")  # our engine is down / switched off
    requested = MagicMock(return_value=_fake_response(_OSRM_PAYLOAD))
    monkeypatch.setattr(http_client_module.requests, "request", requested)
    delivery = _delivery(
        db, sample_user, order_number="ORD-SET-OSRM", lat=41.31, lng=69.25, driver_id=delivery_driver.id
    )
    _route(db, delivery_driver.id, [delivery.id])

    off = _get(_client(app), admin_auth_headers, delivery_driver.id)
    assert (off["geometry"], off["approximate"]) == (None, True)
    requested.assert_not_called()

    _saved(app, admin_claim_headers, {"OSRM_PUBLIC_FALLBACK_ENABLED": True})
    on = _get(_client(app), admin_auth_headers, delivery_driver.id)
    assert on["approximate"] is False and on["geometry"]
    assert requested.call_args.kwargs["url"].startswith("https://router.project-osrm.org/route/v1/driving/")


def test_the_saved_map_line_lifetimes_are_what_the_dispatch_map_caches_and_publishes(
    app, db, admin_claim_headers, admin_auth_headers, delivery_driver, sample_user
):
    from business_app import redis_client

    def cached_ttls():
        keys = redis_client.keys(RedisKeyspace.dispatch_route_geometry(delivery_driver.id, "*"))
        ttls = [redis_client.ttl(key) for key in keys]
        for key in keys:
            redis_client.delete(key)
        return ttls

    _saved(
        app,
        admin_claim_headers,
        {"GEOMETRY_CACHE_TTL_SECONDS": 120, "GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS": 15},
    )
    drawn = _delivery(db, sample_user, order_number="ORD-SET-GEO1", lat=41.31, lng=69.25, driver_id=delivery_driver.id)
    _route(db, delivery_driver.id, [drawn.id])

    with _road():
        assert _get(_client(app), admin_auth_headers, delivery_driver.id)["retry_after_seconds"] is None
    [ttl] = cached_ttls()
    assert 15 < ttl <= 120

    with _road(geometry=None):
        missing = _get(_client(app), admin_auth_headers, delivery_driver.id)
    assert missing["retry_after_seconds"] == 15
    [ttl] = cached_ttls()
    assert 0 < ttl <= 15


def test_the_saved_speed_prices_a_trip_no_road_engine_answers(app, db, admin_claim_headers, monkeypatch):
    monkeypatch.setitem(app.config, "OSRM_BASE_URL", "")
    points = [DRIVER_AT, STOPS[0]]
    km = calculate_distance(*DRIVER_AT, *STOPS[0])

    matrix, source = MapsService().get_distance_matrix(points, use_cache=False)
    assert source == dm.STRAIGHT_LINE_SOURCE
    assert matrix[(0, 1)]["duration_minutes"] == pytest.approx(km / 25.0 * 60.0)

    _saved(app, admin_claim_headers, {"AVG_CITY_SPEED_KMH": 50})
    matrix, _ = MapsService().get_distance_matrix(points, use_cache=False)
    assert matrix[(0, 1)]["duration_minutes"] == pytest.approx(km / 50.0 * 60.0)


def test_the_saved_road_time_lifetimes_are_the_ones_the_matrix_is_cached_for(
    app, db, admin_claim_headers, monkeypatch
):
    monkeypatch.setitem(app.config, "OSRM_BASE_URL", "http://osrm:5000")
    n = len(STOPS) + 1
    table = {
        "code": "Ok",
        "distances": [[0.0 if i == j else 1500.0 for j in range(n)] for i in range(n)],
        "durations": [[0.0 if i == j else 240.0 for j in range(n)] for i in range(n)],
    }
    monkeypatch.setattr(dm, "request_with_retry", lambda **kwargs: _fake_response(table))
    monkeypatch.setattr(dm, "_cache_get_json", lambda key: None)
    written = {}
    monkeypatch.setattr(dm, "_cache_set_json", lambda key, payload, ttl: written.__setitem__(key, ttl))
    static_key = dm._static_key(STOPS, traffic=True)
    live_key = dm._live_key(DRIVER_AT, STOPS, traffic=True)

    assert MapsService().get_distance_matrix([DRIVER_AT] + STOPS)[1] == "osrm_selfhosted"
    assert (written[static_key], written[live_key]) == (86400, 120)

    _saved(
        app,
        admin_claim_headers,
        {"MATRIX_CACHE_TTL_STATIC_SECONDS": 3600, "MATRIX_LIVE_ORIGIN_TTL_SECONDS": 30},
    )
    written.clear()
    MapsService().get_distance_matrix([DRIVER_AT] + STOPS)
    assert (written[static_key], written[live_key]) == (3600, 30)
