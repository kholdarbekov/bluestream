"""The admin panel's own values on the Settings page (group `system`, section `admin_panel`, spec 2026-12-13 §8).

Page sizes, refresh cadences, the dashboard's starting period, the customer map's colour thresholds and the product
image limit are read by the admin UI (the dashboard period also by the backend's analytics defaults:
test_system_analytics_settings.py): the backend publishes them on `GET /api/v1/admin/settings/client`, the
request the admin UI makes when it opens (hooks/useClientSettings.js). Each test saves the way the Settings page does
(`PATCH /api/v1/admin/settings` with an admin token) and reads them back the way the admin UI does, with the token of
a role that is not an admin. With no override rows the admin UI gets the values it had hard-coded.
"""

import pytest

from shared.settings import get_setting
from tests.integration.test_admin_settings_api import CLIENT, RESET, _client, _patch, admin, manager  # noqa: F401

pytestmark = pytest.mark.integration

TODAYS_VALUES = {
    "ADMIN_DEFAULT_PAGE_SIZE": 20,
    "ADMIN_NAV_BADGE_POLL_SECONDS": 60,
    "ADMIN_BACKGROUND_REFRESH_SECONDS": 30,
    "ADMIN_DASHBOARD_POLL_SECONDS": 30,
    "ADMIN_DASHBOARD_DEFAULT_DAYS": 30,
    "ADMIN_DISPATCH_POLL_SECONDS": 30,
    "ADMIN_DELIVERY_MAP_POLL_SECONDS": 30,
    "ADMIN_SUPPORT_INBOX_POLL_SECONDS": 15,
    "ADMIN_SUPPORT_THREAD_POLL_SECONDS": 8,
    "ADMIN_MARKING_CODE_STATS_POLL_SECONDS": 15,
    "ADMIN_MARKING_CODE_RUNS_POLL_SECONDS": 10,
    "ADMIN_MARKING_CODE_POOL_POLL_SECONDS": 30,
    "ADMIN_TRANSLATION_STATS_POLL_SECONDS": 3600,
    "ADMIN_CUSTOMER_MAP_GREEN_DAYS": 14,
    "ADMIN_CUSTOMER_MAP_RED_DAYS": 30,
}


def _published(app, headers):
    response = _client(app).get(CLIENT, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def _saved(app, headers, changes):
    response = _patch(app, headers, changes)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


def test_zero_rows_publish_the_values_the_admin_ui_had_hard_coded(app, db, manager):  # noqa: F811
    assert {key: get_setting(key) for key in TODAYS_VALUES} == TODAYS_VALUES
    published = _published(app, manager)
    assert {key: published[key] for key in TODAYS_VALUES} == TODAYS_VALUES
    # The product photo picker reads the server's upload limit (production 10 MB), published as the backend has it.
    assert published["MAX_CONTENT_LENGTH"] == app.config["MAX_CONTENT_LENGTH"]


def test_a_saved_value_reaches_the_admin_ui_of_every_staff_role(app, db, admin, manager):  # noqa: F811
    saved = _saved(
        app,
        admin,
        {
            "ADMIN_DEFAULT_PAGE_SIZE": 50,
            "ADMIN_DASHBOARD_POLL_SECONDS": 0,
            "ADMIN_SUPPORT_THREAD_POLL_SECONDS": 12,
            "ADMIN_CUSTOMER_MAP_GREEN_DAYS": 7,
            "MAX_CONTENT_LENGTH": 5 * 1024 * 1024,
        },
    )
    # The page asks no restart: the admin UI reads them when it is next opened.
    assert saved.get_json()["data"]["restart_required"] == []

    published = _published(app, manager)
    assert published["ADMIN_DEFAULT_PAGE_SIZE"] == 50
    assert published["ADMIN_DASHBOARD_POLL_SECONDS"] == 0
    assert published["ADMIN_SUPPORT_THREAD_POLL_SECONDS"] == 12
    assert published["ADMIN_CUSTOMER_MAP_GREEN_DAYS"] == 7
    # The product photo picker's limit is the server's own upload limit (owner decision 40b), not a second number.
    assert published["MAX_CONTENT_LENGTH"] == 5 * 1024 * 1024
    assert "ADMIN_PRODUCT_IMAGE_MAX_MB" not in published
    assert published["ADMIN_DISPATCH_POLL_SECONDS"] == 30          # untouched ones keep today's value

    reset = _client(app).post(RESET, json={"keys": ["ADMIN_DEFAULT_PAGE_SIZE"]}, headers=admin)
    assert reset.status_code == 200, reset.get_data(as_text=True)
    assert _published(app, manager)["ADMIN_DEFAULT_PAGE_SIZE"] == 20


@pytest.mark.parametrize(
    "changes, refused_key",
    [
        ({"ADMIN_DEFAULT_PAGE_SIZE": 101}, "ADMIN_DEFAULT_PAGE_SIZE"),         # over the backend's per_page cap
        ({"ADMIN_DEFAULT_PAGE_SIZE": 4}, "ADMIN_DEFAULT_PAGE_SIZE"),
        ({"ADMIN_DASHBOARD_POLL_SECONDS": 45}, "ADMIN_DASHBOARD_POLL_SECONDS"),  # not one of the selector's choices
        # Faster polls than today's busiest pages would push one admin past RATELIMIT_DEFAULT (1000/hour) and 429.
        ({"ADMIN_SUPPORT_THREAD_POLL_SECONDS": 7}, "ADMIN_SUPPORT_THREAD_POLL_SECONDS"),
        ({"ADMIN_SUPPORT_INBOX_POLL_SECONDS": 14}, "ADMIN_SUPPORT_INBOX_POLL_SECONDS"),
        ({"ADMIN_NAV_BADGE_POLL_SECONDS": 59}, "ADMIN_NAV_BADGE_POLL_SECONDS"),
        ({"ADMIN_BACKGROUND_REFRESH_SECONDS": 29}, "ADMIN_BACKGROUND_REFRESH_SECONDS"),
        ({"ADMIN_DISPATCH_POLL_SECONDS": 14}, "ADMIN_DISPATCH_POLL_SECONDS"),
        ({"ADMIN_DELIVERY_MAP_POLL_SECONDS": 14}, "ADMIN_DELIVERY_MAP_POLL_SECONDS"),
        ({"ADMIN_MARKING_CODE_STATS_POLL_SECONDS": 14}, "ADMIN_MARKING_CODE_STATS_POLL_SECONDS"),
        ({"ADMIN_MARKING_CODE_RUNS_POLL_SECONDS": 9}, "ADMIN_MARKING_CODE_RUNS_POLL_SECONDS"),
        ({"ADMIN_TRANSLATION_STATS_POLL_SECONDS": 59}, "ADMIN_TRANSLATION_STATS_POLL_SECONDS"),
    ],
)
def test_values_the_admin_ui_cannot_use_are_refused(app, db, admin, changes, refused_key):  # noqa: F811
    refused = _patch(app, admin, changes)

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert list(refused.get_json()["data"]["errors"]) == [refused_key]
    assert get_setting(refused_key) == TODAYS_VALUES[refused_key]


def test_the_customer_map_keeps_green_below_red(app, db, admin, manager):  # noqa: F811
    # Raising "recent" past today's "no recent order" (30) alone is refused on the red row, which the rule sits on.
    refused = _patch(app, admin, {"ADMIN_CUSTOMER_MAP_GREEN_DAYS": 30})
    assert refused.status_code == 400
    assert list(refused.get_json()["data"]["errors"]) == ["ADMIN_CUSTOMER_MAP_RED_DAYS"]
    assert _patch(app, admin, {"ADMIN_CUSTOMER_MAP_RED_DAYS": 14}).status_code == 400

    # Moving both in one save is fine.
    _saved(app, admin, {"ADMIN_CUSTOMER_MAP_GREEN_DAYS": 45, "ADMIN_CUSTOMER_MAP_RED_DAYS": 90})
    published = _published(app, manager)
    assert (published["ADMIN_CUSTOMER_MAP_GREEN_DAYS"], published["ADMIN_CUSTOMER_MAP_RED_DAYS"]) == (45, 90)
