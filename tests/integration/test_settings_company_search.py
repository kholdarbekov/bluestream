"""The website's search-engine and analytics settings on the admin Settings page (spec 2026-12-13, group `company`,
section `search`): saved through PATCH /api/v1/admin/settings the way the admin UI saves them, then read by their real
consumers:

* GA4_MEASUREMENT_ID, YANDEX_METRICA_ID and the three *_SITE_VERIFICATION codes: every public page's <head> (/privacy);
* INDEXNOW_ENABLED and INDEXNOW_COUNTDOWN_SECONDS: an admin product edit (PUT /api/v1/admin/products/<id>, as the
  Products modal sends it) requests one IndexNow submission that many seconds out, and the queued marker lives twice
  that (it used to be a separate 120 s constant beside the 60 s countdown; now it cannot fall below the countdown);
  the deploy command `scripts/indexnow_submit.py` obeys the same switch;
* SEO_STATIC_SITEMAP_LASTMOD: /sitemap-static.xml's <lastmod> for the fixed pages.

With no row each consumer reads what it read before: the config class's value (.env) for the first six, 60 s for the
countdown, and the templates' newest file date for the sitemap. A value a page would print into a <script>, a URL or a
meta tag that is not the bare id the service issues is refused on save, named, and nothing is saved.
"""

import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from business_app.models.app_setting import AppSetting
from business_app.utils import indexnow, indexnow_dispatch
from shared.redis_keyspace import RedisKeyspace
from shared.settings import REGISTRY, get_setting
from tests.integration.indexnow_builders import (  # noqa: F401 -- fixtures
    indexnow_redis_fixture as indexnow_redis,
    submission_requests_fixture as submission_requests,
)
from tests.integration.public_page_builders import offer_skus  # noqa: F401 -- fixture
from tests.integration.test_indexnow_trigger import _edit, _named

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
CONFIG_KEYS = [
    "GA4_MEASUREMENT_ID",
    "YANDEX_METRICA_ID",
    "GOOGLE_SITE_VERIFICATION",
    "YANDEX_SITE_VERIFICATION",
    "BING_SITE_VERIFICATION",
    "INDEXNOW_ENABLED",
]
PAGE_IDS = {
    "GA4_MEASUREMENT_ID": "G-SETTINGS42",
    "YANDEX_METRICA_ID": "11223344",
    "GOOGLE_SITE_VERIFICATION": "gOOgle_Token-42",
    "YANDEX_SITE_VERIFICATION": "ab12cd34ef56",
    "BING_SITE_VERIFICATION": "0123456789ABCDEF0123456789ABCDEF",
}
META_NAMES = {
    "GOOGLE_SITE_VERIFICATION": "google-site-verification",
    "YANDEX_SITE_VERIFICATION": "yandex-verification",
    "BING_SITE_VERIFICATION": "msvalidate.01",
}
_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def _client(app):
    return app.test_client(use_cookies=False)


def _patch(app, headers, changes):
    return _client(app).patch(SETTINGS, json={"changes": changes}, headers=headers)


def _head(app):
    """What /privacy (any public page) carries: the analytics scripts and the verification meta tags."""
    app.jinja_env.cache.clear()
    response = _client(app).get("/privacy?lang=en", follow_redirects=True)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    soup = BeautifulSoup(html, "html.parser")
    metas = {
        key: [tag["content"] for tag in soup.find_all("meta", attrs={"name": name})] for key, name in META_NAMES.items()
    }
    return html, metas


def _static_lastmods(app):
    response = _client(app).get("/sitemap-static.xml")
    assert response.status_code == 200
    root = ET.fromstring(response.data)
    return {url.findtext(f"{_NS}lastmod") for url in root.findall(f"{_NS}url")}


def test_with_no_row_every_value_is_todays(app, db):
    assert AppSetting.query.count() == 0
    for key in CONFIG_KEYS:
        assert REGISTRY[key].group == "company"
        assert get_setting(key) == dict.__getitem__(app.config, key), key
        assert app.config[key] == dict.__getitem__(app.config, key), key
    assert app.config["INDEXNOW_ENABLED"] is False  # the tests' config: never reaches IndexNow
    assert get_setting("INDEXNOW_COUNTDOWN_SECONDS") == 60  # the deleted module constant
    assert get_setting("SEO_STATIC_SITEMAP_LASTMOD") == ""
    # The config key never existed: the sitemap read None and fell back to the templates' date, as it still does.
    assert "SEO_STATIC_SITEMAP_LASTMOD" not in app.config


def test_saved_ids_and_codes_reach_every_public_page_and_a_reset_brings_back_the_env(
    app, db, admin_claim_headers, monkeypatch
):
    # The env values a reset brings back, set to ones the page accepts (a reset re-checks the value it restores; the
    # dev .env's prefixed verification values are an owner question).
    for key in META_NAMES:
        monkeypatch.setitem(app.config, key, "")
    monkeypatch.setitem(app.config, "GA4_MEASUREMENT_ID", "")
    monkeypatch.setitem(app.config, "YANDEX_METRICA_ID", "")
    before_html, before_metas = _head(app)
    assert "googletagmanager" not in before_html and "mc.yandex.ru" not in before_html
    assert before_metas == {key: [] for key in META_NAMES}

    saved = _patch(app, admin_claim_headers, PAGE_IDS)
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == []

    html, metas = _head(app)
    assert "https://www.googletagmanager.com/gtag/js?id=G-SETTINGS42" in html
    assert "gtag('config', 'G-SETTINGS42'" in html
    assert 'ym(11223344, "init"' in html
    assert "https://mc.yandex.ru/watch/11223344" in html
    assert metas == {key: [PAGE_IDS[key]] for key in META_NAMES}

    reset = _client(app).post(RESET, json={"keys": list(PAGE_IDS)}, headers=admin_claim_headers)
    assert reset.status_code == 200, reset.get_data(as_text=True)
    assert _head(app)[1] == before_metas
    assert "G-SETTINGS42" not in _head(app)[0]


def test_emptied_ids_load_no_analytics_and_print_no_tags(app, db, admin_claim_headers, monkeypatch):
    monkeypatch.setitem(app.config, "GA4_MEASUREMENT_ID", "G-ENVVALUE1")
    monkeypatch.setitem(app.config, "YANDEX_METRICA_ID", "55667788")
    assert "G-ENVVALUE1" in _head(app)[0]

    saved = _patch(app, admin_claim_headers, {key: "" for key in PAGE_IDS})
    assert saved.status_code == 200, saved.get_data(as_text=True)

    html, metas = _head(app)
    assert "googletagmanager" not in html and "mc.yandex.ru" not in html and "ym(" not in html
    assert metas == {key: [] for key in META_NAMES}


@pytest.mark.parametrize(
    ("key", "value", "error"),
    [
        ("GA4_MEASUREMENT_ID", "G-AB12');alert(1)//", "Must be empty or a Google Analytics 4 measurement id"),
        ("GA4_MEASUREMENT_ID", "UA-123456-1", "Must be empty or a Google Analytics 4 measurement id"),
        ("GA4_MEASUREMENT_ID", "g-ab12cd34", "Must be empty or a Google Analytics 4 measurement id"),
        ("YANDEX_METRICA_ID", "123);alert(1", "Must be empty or a Yandex Metrica counter number"),
        ("YANDEX_METRICA_ID", "0123", "Must be empty or a Yandex Metrica counter number"),
        ("GOOGLE_SITE_VERIFICATION", "google-site-verification=abc123", "Must be empty or the verification code alone"),
        ("YANDEX_SITE_VERIFICATION", "yandex-verification: bc59", "Must be empty or the verification code alone"),
        ("BING_SITE_VERIFICATION", 'abc" onload="x', "Must be empty or the verification code alone"),
        ("INDEXNOW_COUNTDOWN_SECONDS", 9, None),
        ("INDEXNOW_COUNTDOWN_SECONDS", 1801, None),
        ("SEO_STATIC_SITEMAP_LASTMOD", "01.11.2026", "Must be empty or a date written YYYY-MM-DD"),
        ("SEO_STATIC_SITEMAP_LASTMOD", "2026-02-30", "Must be empty or a date written YYYY-MM-DD"),
    ],
)
def test_a_value_the_page_could_not_print_is_refused_and_nothing_is_saved(
    app, db, admin_claim_headers, key, value, error
):
    refused = _patch(app, admin_claim_headers, {key: value})
    assert refused.status_code == 400, refused.get_data(as_text=True)
    errors = refused.get_json()["data"]["errors"]
    assert list(errors) == [key]
    if error:
        assert errors[key].startswith(error)
    assert AppSetting.query.count() == 0


# ---------------------------------------------------------------------------------------------------------------------
# IndexNow: the switch and the wait, through the admin product edit that requests a submission.
# ---------------------------------------------------------------------------------------------------------------------


def test_switched_on_in_settings_a_product_edit_requests_one_submission_after_the_saved_wait(
    app, db, offer_skus, submission_requests, indexnow_redis, admin_claim_headers
):
    p19 = offer_skus.p19
    _named(db, p19)
    client = app.test_client()

    # The tests' config has the switch off: an edit requests nothing.
    assert _edit(client, admin_claim_headers, p19.id, price=17345).status_code == 200
    assert submission_requests == []

    saved = _patch(app, admin_claim_headers, {"INDEXNOW_ENABLED": True, "INDEXNOW_COUNTDOWN_SECONDS": 90})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == []

    assert _edit(client, admin_claim_headers, p19.id, price=17000).status_code == 200
    assert submission_requests == [90]
    marker = RedisKeyspace.indexnow_submit_scheduled()
    assert indexnow_redis.expiries[marker] == 180  # twice the wait: a late worker never lets a second one through

    # Switched off again on the page: the next edit requests nothing.
    indexnow_redis.delete(marker)
    submission_requests.clear()
    assert _patch(app, admin_claim_headers, {"INDEXNOW_ENABLED": False}).status_code == 200
    assert _edit(client, admin_claim_headers, p19.id, price=16000).status_code == 200
    assert submission_requests == []


def test_with_no_row_an_edit_waits_60_seconds_and_the_marker_lives_120(
    app, db, offer_skus, submission_requests, indexnow_redis, admin_claim_headers, monkeypatch
):
    p19 = offer_skus.p19
    _named(db, p19)
    monkeypatch.setitem(app.config, "INDEXNOW_ENABLED", True)  # the env switch, as a deploy with no row has it

    assert _edit(app.test_client(), admin_claim_headers, p19.id, price=17345).status_code == 200

    assert submission_requests == [60]
    assert indexnow_redis.expiries[RedisKeyspace.indexnow_submit_scheduled()] == 120


def test_the_deploy_command_obeys_the_settings_switch(app, db, admin_claim_headers, monkeypatch, capsys):
    from scripts.indexnow_submit import submit_all

    posted = []
    monkeypatch.setattr(
        indexnow.requests,
        "post",
        lambda url, json=None, **kwargs: posted.append(json) or SimpleNamespace(status_code=202),
    )
    monkeypatch.setitem(app.config, "COMPANY_WEBSITE", "https://aqua-element.uz/")

    assert submit_all(dry_run=False) == 2
    assert "Switch it on in the admin Settings page (Company, Search)" in capsys.readouterr().out
    assert posted == []

    assert _patch(app, admin_claim_headers, {"INDEXNOW_ENABLED": True}).status_code == 200
    assert submit_all(dry_run=False) == 0
    assert "HTTP 202" in capsys.readouterr().out
    assert len(posted) == 1 and posted[0]["host"] == "aqua-element.uz"


def test_the_dispatcher_has_no_constant_of_its_own():
    assert not hasattr(indexnow_dispatch, "INDEXNOW_COUNTDOWN_SECONDS")
    assert not hasattr(indexnow_dispatch, "INDEXNOW_SCHEDULED_TTL_SECONDS")


# ---------------------------------------------------------------------------------------------------------------------
# The sitemap's date of the fixed pages.
# ---------------------------------------------------------------------------------------------------------------------


def test_a_saved_sitemap_date_is_every_fixed_pages_lastmod_and_emptying_it_brings_back_the_file_date(
    app, db, admin_claim_headers
):
    file_dates = _static_lastmods(app)
    assert len(file_dates) == 1 and "2026-10-05" not in file_dates  # one date for every fixed page

    saved = _patch(app, admin_claim_headers, {"SEO_STATIC_SITEMAP_LASTMOD": "2026-10-05"})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert _static_lastmods(app) == {"2026-10-05"}

    assert _patch(app, admin_claim_headers, {"SEO_STATIC_SITEMAP_LASTMOD": ""}).status_code == 200
    assert _static_lastmods(app) == file_dates
