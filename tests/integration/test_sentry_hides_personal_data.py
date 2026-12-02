"""A customer's personal data never reaches Sentry (spec 2026-11-23 §4.5, Q9): the typed address of a request whose
geocoder failed, and the name and email Sentry's own `user` section can carry. Ids stay readable (owner answer Q9-a).

The backend events go through a real Sentry client with production's options and business_app.utils.sentry's hooks,
recorded by a transport that never leaves the process (`sentry_sent`).
"""

import json

import pytest
import requests

from business_app.services import maps_service as maps_module
from shared.secret_scrub import REDACTED, scrub_event
from tests.integration.test_sentry_keeps_secrets_out import _frame_of, sentry_sent  # noqa: F401  fixture

pytestmark = pytest.mark.integration

TYPED = "Chilonzor 9-kvartal, 12-uy"
GEOCODE = "/api/v1/addresses/geocode"


@pytest.fixture
def geocoder_unreachable(app, monkeypatch):
    """Google's geocoder does not answer: `requests.get` raises the ConnectionError requests raises then, whose text
    names the URL it asked, query and all (the address and the API key)."""
    monkeypatch.setitem(app.config, "MAPS_PROVIDER", "google")
    monkeypatch.setitem(app.config, "GOOGLE_MAPS_API_KEY", "AIzaFakeKeyForTests0123456789")
    asked = []

    def _get(url, params=None, **kwargs):
        prepared = requests.Request("GET", url, params=params).prepare()
        asked.append(prepared.url)
        raise requests.ConnectionError(
            f"HTTPSConnectionPool(host='maps.googleapis.com', port=443): Max retries exceeded with url: "
            f"{prepared.path_url} (Caused by NewConnectionError('Failed to establish a new connection: "
            f"[Errno 111] Connection refused'))"
        )

    monkeypatch.setattr(maps_module.requests, "get", _get)
    return asked


def test_a_geocoder_failure_event_hides_the_typed_address(
    client, auth_headers, sample_user, sentry_sent, geocoder_unreachable
):
    response = client.post(GEOCODE, headers=auth_headers, json={"address": TYPED})

    assert response.status_code == 503, response.get_json()
    [asked] = geocoder_unreachable
    encoded = asked.split("address=", 1)[1].split("&", 1)[0]  # the address as the URL carries it
    [event] = [event for event in sentry_sent.payloads("event") if event.get("logger") == "business_app"]
    assert event["logentry"]["message"].startswith(f"Geocoding failed for user {sample_user.id}: ")
    assert event["request"]["data"] == {"address": REDACTED}
    reported = json.dumps(sentry_sent.payloads("event") + sentry_sent.payloads("transaction"))
    assert TYPED not in reported and encoded not in reported
    assert _frame_of(event, "geocode_address")["vars"]["user_id"] == repr(str(sample_user.id))


def test_the_user_section_keeps_only_ids():
    event = {"user": {"id": "5", "username": "ali_t", "email": "a@b.uz", "ip_address": "1.2.3.4"}}

    assert scrub_event(event)["user"] == {
        "id": "5",
        "username": REDACTED,
        "email": REDACTED,
        "ip_address": "1.2.3.4",
    }
