"""A refused address, customer or outlet write logs who and why, never the customer's personal data (spec 2026-11-23
§4.5, Q9).

Every route here is driven with the body its client sends, inside a refusal (a possible duplicate, a pin with the
driver, a phone already registered). The refusal's WARNING line (`log_exception`, request body through
`sanitize_request_data`) is read as production's file handlers write it (`log_lines`: the security filter, then the
structured formatter). Personal values are `[REDACTED]`; the title, the city, the district and every id stay readable;
the flags the routes pop (`confirm_duplicate`, `point_source`) are gone from the body they logged.
"""

import json

import pytest

from shared.enums import DeliveryStatus as S
from shared.secret_scrub import REDACTED
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.log_capture import log_lines  # noqa: F401 - a fixture
from tests.integration.test_address_duplicate_guard_e2e import (
    ADMIN_ADDRESSES,
    CREATE,
    LEGACY,
    MOVE,
    OPERATOR_ADDRESSES,
    WEB_EDIT,
    _saved,
)
from tests.integration.test_admin_order_reschedule import _seed, rostered_driver  # noqa: F401 - a fixture

pytestmark = pytest.mark.integration

LINE = "Chilonzor 9-kvartal, 12-uy"
LANDMARK = "Domofon 45"
STREET = "Bunyodkor 7"
# 41.311520 north of the saved pin (41.3111, `user_address`): about 47 m, inside the duplicate radius. JSON writes it
# as 41.31152, the text a leak would show.
NEAR = (41.311520, BASE[1])
LATITUDE_TEXT = "41.31152"
PHONE = "+998901112277"
ADDRESS_VALUES = (LINE, LANDMARK, STREET, LATITUDE_TEXT)


def _refusal(log_lines, *raw_values):  # noqa: F811
    """The one refusal record (`log_exception`'s, the only one carrying `request_data`), after checking that no line
    shows any of `raw_values`. The record reaches the handler from the app logger and the root logger, so its two
    lines are the same."""
    leaks = [line for line in log_lines if any(value in line for value in raw_values)]
    assert leaks == []
    refusals = [record for record in map(json.loads, log_lines) if "request_data" in record]
    assert refusals and all(record == refusals[0] for record in refusals), log_lines
    [record] = refusals[:1]
    assert record["level"] == "WARNING"
    assert record["exception_message"] and REDACTED not in record["exception_message"]
    assert record["message"] == f"Exception in {record['endpoint']} - {record['exception_message']}"
    return record


def _bot_body(point):
    """The customer bot's `_build_address_payload` (telegram_bot/handlers/profile.py), every optional step answered."""
    return {
        "title": "Uy 2",
        "full_address": LINE,
        "street_address": STREET,
        "city": "Toshkent",
        "district": "chilanzar",
        "latitude": point[0],
        "longitude": point[1],
        "apartment_number": "12",
        "floor_number": "3",
        "delivery_instructions": LANDMARK,
        "point_source": "map_pin",
    }


def _admin_body(point):
    """The admin Users page's address form (`handleAddressSubmit`): every field, the pin as numbers."""
    return {
        "title": "Ofis",
        "full_address": LINE,
        "district": "chilanzar",
        "street_address": STREET,
        "floor_number": "3",
        "apartment_number": "12",
        "landmark": LANDMARK,
        "delivery_instructions": "Qo'ng'iroq qiling",
        "is_default": False,
        "latitude": point[0],
        "longitude": point[1],
    }


ADMIN_LOGGED = {
    "title": "Ofis",
    "full_address": REDACTED,
    "district": "chilanzar",
    "street_address": REDACTED,
    "floor_number": REDACTED,
    "apartment_number": REDACTED,
    "landmark": REDACTED,
    "delivery_instructions": REDACTED,
    "is_default": False,
    "latitude": REDACTED,
    "longitude": REDACTED,
}


def test_the_customer_create_refusal_logs_the_bots_body_hidden(
    client, auth_headers, user_address, sample_user, log_lines  # noqa: F811
):
    response = client.post(CREATE, json=_bot_body(NEAR), headers=auth_headers)

    assert response.status_code == 409, response.get_data(as_text=True)
    record = _refusal(log_lines, *ADDRESS_VALUES)
    assert record["request_data"] == {
        "title": "Uy 2",
        "full_address": REDACTED,
        "street_address": REDACTED,
        "city": "Toshkent",
        "district": "chilanzar",
        "latitude": REDACTED,
        "longitude": REDACTED,
        "apartment_number": REDACTED,
        "floor_number": REDACTED,
        "delivery_instructions": REDACTED,
    }
    assert str(record["user_id"]) == str(sample_user.id)


def test_the_customer_edit_refusal_logs_the_wizards_body_hidden_and_no_raw_body_line(
    client, auth_headers, user_address, sample_user, log_lines  # noqa: F811
):
    other = _saved(sample_user, at(500))
    log_lines.clear()
    body = {
        **WEB_EDIT,
        "full_address": LINE,
        "street_address": STREET,
        "landmark": LANDMARK,
        "latitude": NEAR[0],
        "longitude": NEAR[1],
    }

    response = client.put(f"{CREATE}/{other.id}", json=body, headers=auth_headers)

    assert response.status_code == 409, response.get_data(as_text=True)
    record = _refusal(log_lines, *ADDRESS_VALUES)
    assert record["request_data"] == {
        "title": WEB_EDIT["title"],
        "full_address": REDACTED,
        "street_address": REDACTED,
        "district": WEB_EDIT["district"],
        "city": WEB_EDIT["city"],
        "country": WEB_EDIT["country"],
        "floor_number": None,
        "apartment_number": None,
        "delivery_instructions": None,
        "landmark": REDACTED,
        "latitude": REDACTED,
        "longitude": REDACTED,
        "is_default": True,
        "is_business": True,
    }
    assert not [line for line in log_lines if "TEST API" in line]


def test_the_customer_move_refused_with_the_driver_logs_the_pin_hidden(
    client, auth_headers, user_address, sample_user, rostered_driver, local_noon, log_lines  # noqa: F811
):
    _seed(user_address, rostered_driver, S.PICKED_UP, local_noon.date())
    log_lines.clear()

    response = client.post(
        MOVE.format(user_address.id),
        json={"latitude": NEAR[0], "longitude": NEAR[1], "point_source": "map_pin"},
        headers=auth_headers,
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["error_code"] == "ADDRESS_PIN_WITH_DRIVER"
    record = _refusal(log_lines, LATITUDE_TEXT)
    assert record["request_data"] == {"latitude": REDACTED, "longitude": REDACTED}
    assert str(record["user_id"]) == str(sample_user.id)


def test_the_legacy_create_refusal_logs_the_body_hidden(
    client, auth_headers, user_address, sample_user, log_lines  # noqa: F811
):
    response = client.post(
        LEGACY,
        json={"title": "Ofis", "full_address": LINE, "landmark": LANDMARK, "latitude": NEAR[0], "longitude": NEAR[1]},
        headers=auth_headers,
    )

    assert response.status_code == 409, response.get_data(as_text=True)
    record = _refusal(log_lines, LINE, LANDMARK, LATITUDE_TEXT)
    assert record["request_data"] == {
        "title": "Ofis",
        "full_address": REDACTED,
        "landmark": REDACTED,
        "latitude": REDACTED,
        "longitude": REDACTED,
    }


def test_the_admin_create_and_edit_refusals_log_the_form_hidden(
    client, admin_claim_headers, admin_user, user_address, sample_user, log_lines  # noqa: F811
):
    other = _saved(sample_user, at(500))
    log_lines.clear()

    created = client.post(ADMIN_ADDRESSES.format(sample_user.id), json=_admin_body(NEAR), headers=admin_claim_headers)
    create_record = _refusal(log_lines, *ADDRESS_VALUES)
    log_lines.clear()
    edited = client.put(
        f"{ADMIN_ADDRESSES.format(sample_user.id)}/{other.id}", json=_admin_body(NEAR), headers=admin_claim_headers
    )
    edit_record = _refusal(log_lines, *ADDRESS_VALUES)

    assert (created.status_code, edited.status_code) == (409, 409), (created.get_data(), edited.get_data())
    assert create_record["request_data"] == edit_record["request_data"] == ADMIN_LOGGED
    assert str(create_record["user_id"]) == str(edit_record["user_id"]) == str(admin_user.id)


def test_the_operator_address_refusal_logs_the_staff_bots_draft_hidden(
    client, operator_auth_headers, operator_user, user_address, sample_user, log_lines  # noqa: F811
):
    """The staff bot's draft (`manage_address.py`): label, pin, written line, district and the driver's note."""
    body = {
        "title": "Ofis",
        "latitude": NEAR[0],
        "longitude": NEAR[1],
        "full_address": LINE,
        "district": "chilanzar",
        "delivery_notes": LANDMARK,
    }

    response = client.post(OPERATOR_ADDRESSES.format(sample_user.id), json=body, headers=operator_auth_headers)

    assert response.status_code == 409, response.get_data(as_text=True)
    record = _refusal(log_lines, LINE, LANDMARK, LATITUDE_TEXT)
    assert record["request_data"] == {
        "title": "Ofis",
        "latitude": REDACTED,
        "longitude": REDACTED,
        "full_address": REDACTED,
        "district": "chilanzar",
        "delivery_notes": REDACTED,
    }
    assert str(record["user_id"]) == str(operator_user.id)


@pytest.mark.parametrize("password", [None, "S3cret-Pass1"], ids=["the_bots_body", "with_a_password"])
def test_the_operator_customer_refusal_logs_the_phone_and_names_hidden(
    client, operator_auth_headers, operator_user, sample_user, log_lines, password  # noqa: F811
):
    """The staff bot's new-client body (`create_user.py`) with a phone already registered. A password sent along is
    hidden as a secret, as ever."""
    body = {"phone": sample_user.phone, "first_name": "Dilnoza", "last_name": "Karimova", "preferred_language": "uz"}
    if password:
        body["password"] = password

    response = client.post("/api/v1/staff/operator/users", json=body, headers=operator_auth_headers)

    assert response.status_code == 409, response.get_data(as_text=True)
    record = _refusal(log_lines, sample_user.phone, "Dilnoza", "Karimova", *([password] if password else []))
    expected = {"phone": REDACTED, "first_name": REDACTED, "last_name": REDACTED, "preferred_language": "uz"}
    if password:
        expected["password"] = REDACTED
    assert record["request_data"] == expected
    assert str(record["user_id"]) == str(operator_user.id)


def test_the_outlet_create_refusal_logs_the_agents_body_hidden(
    client, sales_agent_auth_headers, sales_agent_user, log_lines  # noqa: F811
):
    """The staff bot's new-outlet body; the second create is a possible duplicate of the first."""
    body = {
        "name": "Bahor market",
        "outlet_type": "grocery_store",
        "contact": {"name": "Olim aka", "phone": PHONE, "role": "owner"},
        "latitude": NEAR[0],
        "longitude": NEAR[1],
        "address_text": LINE,
        "district": "chilanzar",
        "class": "B",
        "notes": "Corner shop",
    }
    first = client.post("/api/v1/staff/sales/outlets", json=body, headers=sales_agent_auth_headers)
    assert first.status_code == 201, first.get_data(as_text=True)
    log_lines.clear()

    response = client.post("/api/v1/staff/sales/outlets", json=body, headers=sales_agent_auth_headers)

    assert response.status_code == 409, response.get_data(as_text=True)
    assert response.get_json()["error_code"] == "SALES_OUTLET_DUPLICATE"
    record = _refusal(log_lines, LINE, PHONE, LATITUDE_TEXT)
    assert record["request_data"] == {
        "name": "Bahor market",
        "outlet_type": "grocery_store",
        "contact": {"name": "Olim aka", "phone": REDACTED, "role": "owner"},
        "latitude": REDACTED,
        "longitude": REDACTED,
        "address_text": REDACTED,
        "district": "chilanzar",
        "class": "B",
        "notes": "Corner shop",
    }
    assert str(record["user_id"]) == str(sales_agent_user.id)


def _urls(log_lines):
    """The `url` field of every captured line that has one."""
    return [record["url"] for record in map(json.loads, log_lines) if record.get("url")]


def test_a_dedupe_lookup_logs_its_url_redacted(client, sales_agent_auth_headers, log_lines):  # noqa: F811
    """The staff bot's pre-create lookup (`new_outlet._fetch_candidates`): its query is a phone and a pin."""
    url = (
        "/api/v1/staff/sales/outlets/dedupe"
        "?name=Baraka+market&phone=%2B998901112233&latitude=41.3115&longitude=69.2797"
    )
    log_lines.clear()

    answered = client.get(url, headers=sales_agent_auth_headers)
    refused = client.get(url, headers={"Authorization": "Bearer not-a-token"})  # a request that fails logs its url

    assert answered.status_code == 200, answered.get_data(as_text=True)
    assert refused.status_code == 401, refused.get_data(as_text=True)
    urls = _urls(log_lines)
    assert urls and all("/outlets/dedupe?" in shown for shown in urls)
    for shown in urls:
        assert "name=Baraka+market" in shown
        assert "phone=[REDACTED]" in shown and "latitude=[REDACTED]" in shown and "longitude=[REDACTED]" in shown
        assert "998901112233" not in shown and "41.3115" not in shown and "69.2797" not in shown
    assert [line for line in log_lines if "998901112233" in line or "41.3115" in line] == []


def test_a_failed_coverage_check_logs_no_address(client, log_lines, monkeypatch):  # noqa: F811
    """`GET /api/public/check-delivery?address=…` with the geocoder down: the WARNING and its `url` carry no address."""
    from business_app.services import maps_service as maps_module

    def _down(self, address, city=None):
        raise RuntimeError("geocoder down")

    monkeypatch.setattr(maps_module.MapsService, "geocode_address", _down)
    log_lines.clear()

    response = client.get("/api/public/check-delivery?address=Chilonzor+9-kvartal&lang=ru")

    assert response.status_code == 200, response.get_data(as_text=True)
    warnings = [record for record in map(json.loads, log_lines) if record["level"] == "WARNING"]
    assert warnings and all("check-delivery geocode failed" in record["message"] for record in warnings)
    assert all("Chilonzor" not in record["message"] for record in warnings)
    assert {record["url"] for record in warnings} == {"http://localhost/api/public/check-delivery?address=[REDACTED]&lang=ru"}
    assert [line for line in log_lines if "Chilonzor" in line or "kvartal" in line] == []
