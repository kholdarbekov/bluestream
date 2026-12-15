"""The `orders` group's delivery date and time settings on the admin Settings page (spec 2026-12-13, group `orders`).

MAX_SCHEDULE_HORIZON_DAYS and CHECKOUT_WINDOWS are saved through `PATCH /api/v1/admin/settings` the way the admin UI
saves them (an admin role CLAIM), then the consumers' real routes answer by them: `GET /orders/statuses` (the admin
date pickers' bounds), `PATCH /admin/orders/<id>/schedule` (the reschedule write guard and its sentence), the website
checkout page's data and its order (`POST /orders/` with checkout.js's body), and `GET /admin/settings/client` (the
admin order forms' window presets). With no row every one answers exactly as before the Settings page existed.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from shared import business_config
from shared.settings import get_setting
from tests.integration.test_web_checkout_flow import (  # noqa: F401 - flow_copy is a fixture
    _address,
    _call,
    _get,
    _island,
    _order_body,
    _verified_browser,
    flow_copy,
)

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
CLIENT = "/api/v1/admin/settings/client"
STATUSES = "/api/v1/orders/statuses"

TZ = ZoneInfo("Asia/Tashkent")
# 10:30 in Tashkent: a morning that ends at 11:00 is still open today; one that ends at 10:00 is not.
FROZEN_LOCAL = datetime(2026, 9, 24, 10, 30, tzinfo=TZ)
TODAY = FROZEN_LOCAL.date()

# What `delivery_window.CHECKOUT_WINDOWS` held before it became a setting.
TODAYS_WINDOWS = [
    {"key": "anytime", "start": None, "end": None},
    {"key": "morning", "start": "09:00", "end": "12:00"},
    {"key": "afternoon", "start": "12:00", "end": "18:00"},
    {"key": "evening", "start": "18:00", "end": "21:00"},
]
EARLY_WINDOWS = [
    {"key": "anytime", "start": None, "end": None},
    {"key": "morning", "start": "08:00", "end": "11:00"},
    {"key": "evening", "start": "17:00", "end": "20:00"},
]


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client(use_cookies=False)


@pytest.fixture
def frozen_business_clock(monkeypatch):
    # `local_windows` binds its own copy of `local_now`, so freeze both.
    monkeypatch.setattr("business_app.utils.delivery_window.local_now", lambda: FROZEN_LOCAL)
    monkeypatch.setattr("business_app.utils.local_windows.local_now", lambda: FROZEN_LOCAL)
    return FROZEN_LOCAL


def save(client, admin, changes):
    return client.patch(SETTINGS, json={"changes": changes}, headers=admin)


def saved(client, admin, changes):
    response = save(client, admin, changes)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


def reset(client, admin, keys):
    response = client.post(RESET, json={"keys": keys}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def published_last_day(client):
    response = client.get(STATUSES)
    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.get_json()["data"]
    assert data["schedule_min_date"] == TODAY.isoformat()
    return date.fromisoformat(data["schedule_max_date"])


def reschedule(client, admin, order, day):
    """RescheduleOrderModal's PATCH body: the date key always present."""
    return client.patch(f"/api/v1/admin/orders/{order.id}/schedule", json={"delivery_date": day.isoformat()},
                        headers=admin)


# --- Zero rows: today's values ---------------------------------------------------------------------------------------


def test_with_no_row_the_horizon_and_the_windows_are_the_ones_the_code_used_before(
    client, db, admin_claim_headers, frozen_business_clock
):
    assert get_setting("MAX_SCHEDULE_HORIZON_DAYS") == business_config.MAX_SCHEDULE_HORIZON_DAYS
    assert get_setting("CHECKOUT_WINDOWS") == TODAYS_WINDOWS
    assert published_last_day(client) == TODAY + timedelta(days=business_config.MAX_SCHEDULE_HORIZON_DAYS)

    response = client.get(CLIENT, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()["data"]["CHECKOUT_WINDOWS"] == TODAYS_WINDOWS


# --- MAX_SCHEDULE_HORIZON_DAYS --------------------------------------------------------------------------------------


def test_the_saved_horizon_is_published_to_the_pickers_and_enforced_by_the_reschedule(
    client, db, admin_claim_headers, sample_order, user_address, frozen_business_clock
):
    # The order's address is inside the delivery zone: an order the zone refuses is never rescheduled (zone refusal
    # plan 2026-12-14 §4.8, owner decision 5), and this test asks only the saved horizon.
    sample_order.delivery_address_id = user_address.id
    db.session.commit()
    saved(client, admin_claim_headers, {"MAX_SCHEDULE_HORIZON_DAYS": 5})

    last_day = published_last_day(client)
    assert last_day == TODAY + timedelta(days=5)

    refused = reschedule(client, admin_claim_headers, sample_order, last_day + timedelta(days=1))
    assert refused.status_code == 400, refused.get_data(as_text=True)
    body = refused.get_json()
    assert body["data"]["error_code"] == "ORDER_RESCHEDULE_BEYOND_HORIZON"
    assert "more than 5 days ahead" in refused.get_data(as_text=True)
    db.session.refresh(sample_order)
    assert sample_order.delivery_date is None

    accepted = reschedule(client, admin_claim_headers, sample_order, last_day)
    assert accepted.status_code == 200, accepted.get_data(as_text=True)
    db.session.refresh(sample_order)
    assert sample_order.delivery_date == last_day

    # Reset: the env/code default is back on both the published bound and the guard.
    reset(client, admin_claim_headers, ["MAX_SCHEDULE_HORIZON_DAYS"])
    assert published_last_day(client) == TODAY + timedelta(days=business_config.MAX_SCHEDULE_HORIZON_DAYS)


def test_the_website_checkout_offers_and_the_order_enforces_the_saved_horizon(
    app, db, admin_claim_headers, sample_user, sample_product, flow_copy, frozen_business_clock  # noqa: F811
):
    admin_client = app.test_client(use_cookies=False)
    saved(admin_client, admin_claim_headers, {"MAX_SCHEDULE_HORIZON_DAYS": 3})
    address = _address(db, sample_user)
    browser, csrf = _verified_browser(app, db, sample_user)

    soup, _html = _get(browser, "/checkout", "ru")
    last_day = TODAY + timedelta(days=3)
    assert soup.select_one("#delivery-date")["max"] == last_day.isoformat()
    assert _island(soup)["schedule"]["max_date"] == last_day.isoformat()

    too_far = (last_day + timedelta(days=1)).isoformat()
    order = _call(browser, csrf, "POST", "/orders/?lang=ru", _order_body(sample_product, 10, address.id, too_far))
    assert order.status_code == 400, order.get_data(as_text=True)
    body = order.get_json()
    assert body["data"]["error_code"] == "SCHEDULE_BEYOND_HORIZON"
    assert body["errors"] == ["delivery_date cannot be more than 3 days in the future"]

    order = _call(browser, csrf, "POST", "/orders/?lang=ru",
                  _order_body(sample_product, 10, address.id, last_day.isoformat()))
    assert order.status_code == 201, order.get_data(as_text=True)


@pytest.mark.parametrize("value", [0, 91])
def test_a_horizon_outside_its_bounds_is_refused(client, db, admin_claim_headers, value):
    response = save(client, admin_claim_headers, {"MAX_SCHEDULE_HORIZON_DAYS": value})
    assert response.status_code == 400, response.get_data(as_text=True)
    assert list(response.get_json()["data"]["errors"]) == ["MAX_SCHEDULE_HORIZON_DAYS"]
    assert get_setting("MAX_SCHEDULE_HORIZON_DAYS") == business_config.MAX_SCHEDULE_HORIZON_DAYS


# --- CHECKOUT_WINDOWS -----------------------------------------------------------------------------------------------


def test_the_saved_windows_are_the_checkout_tiles_and_the_admin_presets(
    app, db, admin_claim_headers, sample_user, flow_copy, frozen_business_clock  # noqa: F811
):
    admin_client = app.test_client(use_cookies=False)
    saved(admin_client, admin_claim_headers, {"CHECKOUT_WINDOWS": EARLY_WINDOWS})
    _address(db, sample_user)
    browser, _csrf = _verified_browser(app, db, sample_user)

    soup, _html = _get(browser, "/checkout", "uz")
    windows = _island(soup)["schedule"]["windows"]
    # At 10:30 the 08:00-11:00 morning is still open today (the old 09:00-12:00 one would be too, a 10:00 end not).
    assert [(w["key"], w["start"], w["end"], w["open_today"]) for w in windows] == [
        ("anytime", None, None, True),
        ("morning", "08:00", "11:00", True),
        ("evening", "17:00", "20:00", True),
    ]

    published = admin_client.get(CLIENT, headers=admin_claim_headers)
    assert published.get_json()["data"]["CHECKOUT_WINDOWS"] == EARLY_WINDOWS

    saved(admin_client, admin_claim_headers,
          {"CHECKOUT_WINDOWS": [{"key": "anytime", "start": None, "end": None},
                                {"key": "morning", "start": "08:00", "end": "10:00"}]})
    soup, _html = _get(browser, "/checkout", "uz")
    assert [(w["key"], w["open_today"]) for w in _island(soup)["schedule"]["windows"]] == [
        ("anytime", True), ("morning", False)
    ]

    reset(admin_client, admin_claim_headers, ["CHECKOUT_WINDOWS"])
    soup, _html = _get(browser, "/checkout", "uz")
    assert [(w["key"], w["start"], w["end"]) for w in _island(soup)["schedule"]["windows"]] == [
        (w["key"], w["start"], w["end"]) for w in TODAYS_WINDOWS
    ]


@pytest.mark.parametrize(
    "windows, message",
    [
        ([{"key": "morning", "start": "09:00", "end": "12:00"}],
         'The "anytime" window (no preference) must stay in the list'),
        ([{"key": "anytime", "start": None, "end": None}, {"key": "night", "start": "21:00", "end": "23:00"}],
         "A window key must be one of ['anytime', 'morning', 'afternoon', 'evening'] (the names the pages have words "
         "for)"),
        ([{"key": "anytime", "start": None, "end": None}, {"key": "morning", "start": "9:00", "end": "12:00"}],
         'The window "morning" needs a start and an end as HH:MM'),
        # Arabic-Indic digits pass str.isdigit but not the checkout page's time.fromisoformat.
        ([{"key": "anytime", "start": None, "end": None},
          {"key": "morning", "start": "09:\u0660\u0660", "end": "12:00"}],
         'The window "morning" needs a start and an end as HH:MM'),
        ([{"key": "anytime", "start": None, "end": None}, {"key": "evening", "start": "21:00", "end": "18:00"}],
         'The window "evening" must start before it ends'),
        ([{"key": "anytime", "start": None, "end": None}, {"key": "anytime", "start": None, "end": None}],
         'The window "anytime" is listed twice'),
        ([{"key": "anytime", "start": "09:00", "end": None}], '"anytime" has no start or end (both null)'),
        ([{"key": "anytime", "start": None}], 'Each window must be an object with exactly "key", "start" and "end"'),
        ([], 'Must be a list of windows, each {"key", "start", "end"}'),
    ],
)
def test_a_window_list_the_pages_cannot_offer_is_refused(client, db, admin_claim_headers, windows, message):
    response = save(client, admin_claim_headers, {"CHECKOUT_WINDOWS": windows})
    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"] == {"CHECKOUT_WINDOWS": message}
    assert get_setting("CHECKOUT_WINDOWS") == TODAYS_WINDOWS
