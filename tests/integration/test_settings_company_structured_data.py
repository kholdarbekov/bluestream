"""The company's founding date, logo, office address, map location, office hours and third-party records on the admin
Settings page (spec 2026-12-13, group `company`): saved through PATCH /api/v1/admin/settings the way the admin UI saves
them, then read by their real consumers: the website's Organization and Store JSON-LD (every page; /contact here),
both public feeds' brand `sameAs` (the pages' one list, owner decision 35) and /llms.txt, whose Wikidata line and
Google/Yandex listing links follow the settings (owner decision 34).

With no row each consumer reads what it read before: the config class's value (.env). The per-call-site fallbacks
("Tashkent", "UZ", "" for a region the config class defaults to "Tashkent Region") are gone; the config class is the
one default. A value the website could not publish (a mistyped date, one coordinate without the other, office hours
its parser cannot read) is refused on save, named, and nothing is saved.
"""

import pytest
from bs4 import BeautifulSoup
from flask_jwt_extended import create_access_token

from business_app.models.app_setting import AppSetting
from shared.enums import UserStatus
from shared.settings import REGISTRY, get_setting
from tests.integration.public_page_builders import jsonld

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"

IDENTITY_AND_ADDRESS = {
    "COMPANY_FOUNDING_DATE": "2019-03-08",
    "COMPANY_LOGO_URL": "https://cdn.example.test/structured-logo.png",
    "COMPANY_STREET_ADDRESS": "Settings test street 7",
    "COMPANY_CITY": "Samarkand",
    "COMPANY_REGION": "Samarkand Region",
    "COMPANY_POSTAL_CODE": "140100",
    "COMPANY_COUNTRY_CODE": "KZ",
    "COMPANY_GEO_LATITUDE": "39.6542",
    "COMPANY_GEO_LONGITUDE": "66.9597",
    "COMPANY_OPENING_HOURS": "Mo-Fr 08:30-17:30, Sa 10:00-14:00",
}
RECORDS = {
    "COMPANY_WIKIDATA_ID": "Q4242",
    "COMPANY_WIKIPEDIA_URL": "https://uz.wikipedia.org/wiki/Settings_test",
    "COMPANY_FACEBOOK_URL": "https://www.facebook.com/settings.test",
    "COMPANY_YOUTUBE_URL": "https://www.youtube.com/@settingstest",
    "COMPANY_GOOGLE_BUSINESS_URL": "https://maps.google.com/?cid=4242",
    "COMPANY_YANDEX_BUSINESS_URL": "https://yandex.uz/maps/org/4242",
    "COMPANY_TWOGIS_URL": "https://2gis.uz/tashkent/firm/4242",
}
CHUNK_KEYS = [*IDENTITY_AND_ADDRESS, *RECORDS]
# What llms.txt links for the two listings while their settings are empty: the map searches it always linked.
LLMS_GOOGLE_SEARCH = "- [Google Business Profile](https://www.google.com/maps/search/Aqua+Element+Tashkent) — "
LLMS_YANDEX_SEARCH = "- [Yandex Business listing](https://yandex.uz/maps/?text=Aqua+Element+Tashkent) — "


def _llms_wikidata_line(wikidata_id):
    return f"- [Wikidata {wikidata_id}](https://www.wikidata.org/wiki/{wikidata_id}) — canonical brand entity;"


@pytest.fixture
def admin(app, db, admin_user):
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _client(app):
    return app.test_client(use_cookies=False)


def _patch(app, headers, changes):
    return _client(app).patch(SETTINGS, json={"changes": changes}, headers=headers)


def _structured_data(app):
    """What /contact publishes for search engines: the Organization block and the Store block (None when left out)."""
    app.jinja_env.cache.clear()
    soup = _contact_page(app)
    [organization] = jsonld(soup, "Organization")
    stores = jsonld(soup, "Store")
    return organization, (stores[0] if stores else None)


def _contact_page(app):
    response = _client(app).get("/contact?lang=en", follow_redirects=True)
    assert response.status_code == 200
    return BeautifulSoup(response.get_data(as_text=True), "html.parser")


def _llms_txt(app):
    response = _client(app).get("/llms.txt")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def test_with_no_row_every_value_is_the_config_class_value(app, db):
    assert AppSetting.query.count() == 0
    for key in CHUNK_KEYS:
        assert REGISTRY[key].group == "company"
        assert get_setting(key) == dict.__getitem__(app.config, key), key
        assert app.config[key] == dict.__getitem__(app.config, key), key
    # llms.txt: the configured Wikidata item (none: no line), and the map searches while no listing link is set.
    body = _llms_txt(app)
    wikidata_id = app.config["COMPANY_WIKIDATA_ID"]
    assert (_llms_wikidata_line(wikidata_id) in body) if wikidata_id else ("- [Wikidata " not in body)
    if not app.config["COMPANY_GOOGLE_BUSINESS_URL"]:
        assert LLMS_GOOGLE_SEARCH in body
    if not app.config["COMPANY_YANDEX_BUSINESS_URL"]:
        assert LLMS_YANDEX_SEARCH in body


def test_saved_identity_address_and_hours_reach_the_structured_data_and_a_reset_brings_back_the_env(
    app, db, admin, monkeypatch
):
    # `docker run --env-file` keeps .env's quotes ('"Mo-Sa 09:00-18:00"', which no parser reads); compose strips them.
    # A reset re-checks the value it brings back, so the env value here is the one compose hands the app.
    monkeypatch.setitem(app.config, "COMPANY_OPENING_HOURS", "Mo-Sa 09:00-18:00")
    before = _structured_data(app)
    assert before[1] is None or before[1].get("openingHours", ["Mo-Sa 09:00-18:00"]) == ["Mo-Sa 09:00-18:00"]

    saved = _patch(app, admin, IDENTITY_AND_ADDRESS)
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == []

    organization, store = _structured_data(app)
    assert organization["foundingDate"] == "2019-03-08"
    assert organization["logo"] == organization["image"] == "https://cdn.example.test/structured-logo.png"
    assert store["image"] == "https://cdn.example.test/structured-logo.png"
    assert store["address"] == {
        "@type": "PostalAddress",
        "streetAddress": "Settings test street 7",
        "addressLocality": "Samarkand",
        "addressRegion": "Samarkand Region",
        "postalCode": "140100",
        "addressCountry": "KZ",
    }
    assert store["geo"] == {"@type": "GeoCoordinates", "latitude": "39.6542", "longitude": "66.9597"}
    assert store["openingHours"] == ["Mo-Fr 08:30-17:30", "Sa 10:00-14:00"]

    reset = _client(app).post(RESET, json={"keys": list(IDENTITY_AND_ADDRESS)}, headers=admin)
    assert reset.status_code == 200, reset.get_data(as_text=True)
    assert _structured_data(app) == before


def test_emptied_values_leave_their_parts_out_and_the_logo_falls_back_to_the_site_logo(app, db, admin):
    saved = _patch(
        app,
        admin,
        {
            "COMPANY_FOUNDING_DATE": "",
            "COMPANY_LOGO_URL": "",
            "COMPANY_STREET_ADDRESS": "",
            "COMPANY_GEO_LATITUDE": "",
            "COMPANY_GEO_LONGITUDE": "",
            "COMPANY_OPENING_HOURS": "",
        },
    )
    assert saved.status_code == 200, saved.get_data(as_text=True)

    organization, store = _structured_data(app)
    assert "foundingDate" not in organization
    assert organization["logo"].endswith("/static/images/brand/aqua-element-logo-stacked.png")
    # No street and no map location: no Store block at all, never placeholder identity.
    assert store is None


def test_saved_records_reach_same_as_both_feeds_and_llms_txt(app, db, admin):
    saved = _patch(app, admin, RECORDS)
    assert saved.status_code == 200, saved.get_data(as_text=True)

    organization, _ = _structured_data(app)
    wikidata = "https://www.wikidata.org/wiki/Q4242"
    full_list = [
        get_setting("COMPANY_INSTAGRAM_URL"),
        get_setting("COMPANY_TELEGRAM_CHANNEL_URL"),
        RECORDS["COMPANY_FACEBOOK_URL"],
        RECORDS["COMPANY_YOUTUBE_URL"],
        RECORDS["COMPANY_GOOGLE_BUSINESS_URL"],
        RECORDS["COMPANY_YANDEX_BUSINESS_URL"],
        RECORDS["COMPANY_TWOGIS_URL"],
        RECORDS["COMPANY_WIKIPEDIA_URL"],
        wikidata,
    ]
    assert organization["sameAs"] == full_list
    # /contact's ContactPage names the same #organization, so it publishes the same list, not a subset of it.
    [contact_page] = jsonld(_contact_page(app), "ContactPage")
    assert contact_page["mainEntity"]["sameAs"] == full_list

    # Both feeds publish the pages' full list (owner decision 35), not a subset of it.
    for path in ("/api/public/loyalty.json", "/api/public/products.json"):
        feed = _client(app).get(path)
        assert feed.status_code == 200, feed.get_data(as_text=True)[:300]
        assert feed.get_json()["brand"]["sameAs"] == full_list, path

    # llms.txt follows the settings (owner decision 34): the saved item and the listings themselves.
    body = _llms_txt(app)
    assert _llms_wikidata_line("Q4242") in body
    assert f"- [Google Business Profile]({RECORDS['COMPANY_GOOGLE_BUSINESS_URL']}) — " in body
    assert f"- [Yandex Business listing]({RECORDS['COMPANY_YANDEX_BUSINESS_URL']}) — " in body
    assert LLMS_GOOGLE_SEARCH not in body and LLMS_YANDEX_SEARCH not in body

    # Emptied: no Wikidata line at all, and the map searches come back.
    emptied = {"COMPANY_WIKIDATA_ID": "", "COMPANY_GOOGLE_BUSINESS_URL": "", "COMPANY_YANDEX_BUSINESS_URL": ""}
    assert _patch(app, admin, emptied).status_code == 200
    body = _llms_txt(app)
    assert "- [Wikidata " not in body
    assert LLMS_GOOGLE_SEARCH in body and LLMS_YANDEX_SEARCH in body


@pytest.mark.parametrize(
    ("changes", "key", "error"),
    [
        ({"COMPANY_FOUNDING_DATE": "16.04.2025"}, "COMPANY_FOUNDING_DATE", "Must be empty or a date"),
        ({"COMPANY_FOUNDING_DATE": "2025-02-30"}, "COMPANY_FOUNDING_DATE", "Must be empty or a date"),
        ({"COMPANY_LOGO_URL": "javascript:alert(1)"}, "COMPANY_LOGO_URL", "Must be empty or a web address"),
        ({"COMPANY_LOGO_URL": 'https://x.test/a".png'}, "COMPANY_LOGO_URL", "Must be empty or a web address"),
        ({"COMPANY_POSTAL_CODE": "10004"}, "COMPANY_POSTAL_CODE", "Must be empty or a 6-digit"),
        ({"COMPANY_COUNTRY_CODE": "uz"}, "COMPANY_COUNTRY_CODE", "Must be a two-letter country code"),
        ({"COMPANY_COUNTRY_CODE": ""}, "COMPANY_COUNTRY_CODE", "Must be a two-letter country code"),
        (
            {"COMPANY_GEO_LATITUDE": "91", "COMPANY_GEO_LONGITUDE": "69.2"},
            "COMPANY_GEO_LATITUDE",
            "Must be empty or the latitude",
        ),
        (
            {"COMPANY_GEO_LATITUDE": "41.3", "COMPANY_GEO_LONGITUDE": "east"},
            "COMPANY_GEO_LONGITUDE",
            "Must be empty or the longitude",
        ),
        (
            {"COMPANY_GEO_LATITUDE": "41.3", "COMPANY_GEO_LONGITUDE": ""},
            "COMPANY_GEO_LATITUDE",
            "Set the latitude and the longitude together",
        ),
        (
            {"COMPANY_OPENING_HOURS": "Mo-Fr 09:00-18:00, Saturday 10-14"},
            "COMPANY_OPENING_HOURS",
            'Cannot read "Saturday 10-14"',
        ),
        ({"COMPANY_WIKIDATA_ID": "139719296"}, "COMPANY_WIKIDATA_ID", "Must be empty or a Wikidata item id"),
        ({"COMPANY_FACEBOOK_URL": "facebook.com/x"}, "COMPANY_FACEBOOK_URL", "Must be empty or a web address"),
    ],
)
def test_a_value_the_website_cannot_publish_is_refused_and_nothing_is_saved(app, db, admin, changes, key, error):
    before = {name: get_setting(name) for name in changes}

    response = _patch(app, admin, changes)

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"][key].startswith(error)
    assert AppSetting.query.count() == 0
    assert {name: get_setting(name) for name in changes} == before


def test_one_coordinate_saved_alone_must_still_pair_with_the_other(app, db, admin):
    """Saving only the longitude re-checks the latitude's rule too (depends_on): emptying one of a set pair is refused,
    emptying both together is allowed."""
    assert _patch(app, admin, {"COMPANY_GEO_LATITUDE": "41.3", "COMPANY_GEO_LONGITUDE": "69.2"}).status_code == 200

    refused = _patch(app, admin, {"COMPANY_GEO_LONGITUDE": ""})
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert get_setting("COMPANY_GEO_LONGITUDE") == "69.2"

    emptied = _patch(app, admin, {"COMPANY_GEO_LATITUDE": "", "COMPANY_GEO_LONGITUDE": ""})
    assert emptied.status_code == 200, emptied.get_data(as_text=True)
    assert _structured_data(app)[1] is None or "geo" not in _structured_data(app)[1]
