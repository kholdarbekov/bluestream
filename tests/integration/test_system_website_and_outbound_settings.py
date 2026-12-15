"""Website values, outside-service waits and the support-file browser cache on the Settings page (group `system`,
sections `website`, `outbound_requests`, `caches`; spec 2026-12-13 §8).

Each test saves the way the admin UI does (`PATCH /api/v1/admin/settings` with an admin token), then drives the real
consumer: a website page's data island (what the page scripts read as `AE.settings`), the support attachment proxy an
admin opens, the Telegram and email sends of the notification service, IndexNow and Slack. Only the outbound HTTP is
faked. With no override rows every consumer does what it did before the page existed.
"""

import json
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from bs4 import BeautifulSoup

from business_app.services.notification_service import NotificationService
from business_app.tasks.notification_tasks import send_delivery_rescheduled_notification_task
from business_app.utils.slack_alerts import send_slack_alert
from shared.settings import REGISTRY, default_value, get_setting
from shared.settings.defs.system import WEBSITE_SETTING_KEYS
from tests.integration.test_admin_settings_api import _client, _patch, admin  # noqa: F401  (fixture)
from tests.integration.test_support_attachment_proxy import _photo_message
from tests.notification_send_fakes import BREVO_URL
from tests.unit.test_delivery_rescheduled_notification import (  # noqa: F401  (fixture)
    TELEGRAM_URL,
    _connect_telegram,
    _dated_order,
    live_send,
)
from tests.unit.test_indexnow_client import URLS, _on, posts  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
# The admin UI's jsdom harnesses of the website scripts give base.html's `settings` from this file.
WEBSITE_FIXTURE = REPO / "tests" / "fixtures" / "website_settings.json"

TODAYS_VALUES = {
    "WEB_PAYMENT_PENDING_POLL_SECONDS": 6,
    "WEB_PAYMENT_PENDING_POLL_ATTEMPTS": 20,
    "WEB_ORDER_TRACKING_REFRESH_SECONDS": 30,
    "WEB_ORDERS_PAGE_SIZE": 10,
    "WEB_LOYALTY_HISTORY_PAGE_SIZE": 20,
    "WEB_SUBSCRIPTION_HISTORY_PAGE_SIZE": 5,
    "EMAIL_API_TIMEOUT_SECONDS": 30,
    "TELEGRAM_API_TIMEOUT_SECONDS": 15,
    "TELEGRAM_MEDIA_UPLOAD_TIMEOUT_SECONDS": 60,
    "TELEGRAM_FILE_DOWNLOAD_TIMEOUT_SECONDS": 30,
    "INDEXNOW_TIMEOUT_SECONDS": 10,
    "SLACK_ALERT_TIMEOUT_SECONDS": 5,
    "ATTACHMENT_BROWSER_CACHE_SECONDS": 3600,
}


def test_zero_rows_keep_todays_values(app):
    assert {key: get_setting(key) for key in TODAYS_VALUES} == TODAYS_VALUES


def _saved(app, admin, changes):  # noqa: F811
    response = _patch(app, admin, changes)
    assert response.status_code == 200, response.get_data(as_text=True)


# ── Website ───────────────────────────────────────────────────────────────


def _page_settings(app, path="/about?lang=en"):
    response = _client(app).get(path)
    assert response.status_code == 200, response.get_data(as_text=True)[:300]
    soup = BeautifulSoup(response.get_data(as_text=True), "html.parser")
    return json.loads(soup.select_one("script#base-page-data").string)["settings"]


def test_every_website_page_carries_the_saved_values(app, db, admin):  # noqa: F811
    assert _page_settings(app) == {key: TODAYS_VALUES[key] for key in WEBSITE_SETTING_KEYS}

    changes = {key: TODAYS_VALUES[key] + 1 for key in WEBSITE_SETTING_KEYS}
    _saved(app, admin, changes)

    assert _page_settings(app) == changes


def test_a_page_size_past_what_the_list_apis_return_is_refused(app, db, admin):  # noqa: F811
    response = _patch(app, admin, {"WEB_ORDERS_PAGE_SIZE": 51})
    assert response.status_code == 400, response.get_data(as_text=True)
    assert get_setting("WEB_ORDERS_PAGE_SIZE") == 10


def test_each_website_setting_is_read_by_a_page_script():
    """`AE.settings.<KEY>` in a shipped page script: a key renamed on one side only shows here."""
    pages = REPO / "business_app" / "static" / "js" / "pages"
    scripts = "\n".join(path.read_text(encoding="utf-8") for path in pages.glob("*.js"))
    for key in WEBSITE_SETTING_KEYS:
        assert f"AE.settings.{key}" in scripts, key


def test_the_js_harness_fixture_is_the_registry_defaults():
    saved = json.loads(WEBSITE_FIXTURE.read_text(encoding="utf-8"))
    assert saved == {key: default_value(REGISTRY[key]) for key in WEBSITE_SETTING_KEYS}


# ── Support attachment proxy: Telegram waits and the browser cache ────────


def _fake_telegram_files(monkeypatch):
    """Telegram's getFile and file download, recording each call's `timeout`."""
    timeouts = []

    def fake_get(url, *args, **kwargs):
        timeouts.append(("getFile" if "/getFile" in url else "download", kwargs.get("timeout")))
        response = MagicMock(status_code=200)
        if "/getFile" in url:
            response.json.return_value = {"ok": True, "result": {"file_path": "photos/file_9.jpg"}}
        else:
            response.iter_content = lambda chunk_size=8192: iter([b"JPEG"])
            response.headers = {"Content-Length": "4"}
        return response

    monkeypatch.setattr("business_app.services.telegram_file_proxy.requests.get", fake_get)
    return timeouts


def test_the_attachment_proxy_waits_and_lets_the_browser_keep_the_file_as_saved(
    app, db, admin, monkeypatch  # noqa: F811
):
    monkeypatch.setitem(app.config, "TELEGRAM_BOT_TOKEN", "123:proxy-settings")
    timeouts = _fake_telegram_files(monkeypatch)

    def open_attachment(name):
        # A fresh file id each run: Telegram's file path is cached in Redis per file id.
        file_id = f"{name}-{uuid.uuid4().hex[:8]}"
        message = _photo_message(f"{file_id}@example.com", file_id=file_id)
        response = _client(app).get(f"/api/v1/admin/support/messages/{message.id}/attachment", headers=admin)
        assert response.status_code == 200, response.get_data(as_text=True)
        return response

    today = open_attachment("settings-file-today")
    assert today.headers["Cache-Control"] == "private, max-age=3600"
    assert timeouts == [("getFile", 15), ("download", 30)]

    _saved(
        app,
        admin,
        {
            "TELEGRAM_API_TIMEOUT_SECONDS": 7,
            "TELEGRAM_FILE_DOWNLOAD_TIMEOUT_SECONDS": 11,
            "ATTACHMENT_BROWSER_CACHE_SECONDS": 120,
        },
    )
    timeouts.clear()

    saved = open_attachment("settings-file-saved")
    assert saved.headers["Cache-Control"] == "private, max-age=120"
    assert timeouts == [("getFile", 7), ("download", 11)]


# ── Notification sends ────────────────────────────────────────────────────


def test_a_customer_message_waits_for_telegram_as_saved(app, db, admin, sample_user, live_send):  # noqa: F811
    _connect_telegram(db, sample_user, language="en")
    order, _ = _dated_order(db, sample_user)
    _saved(app, admin, {"TELEGRAM_API_TIMEOUT_SECONDS": 21})

    send_delivery_rescheduled_notification_task.run(order.id)

    assert live_send.call_args.args == (TELEGRAM_URL,)
    assert live_send.call_args.kwargs["timeout"] == 21


def test_an_email_waits_for_brevo_as_saved(app, db, admin, sample_user, live_send):  # noqa: F811
    sample_user.preferred_language = "en"
    db.session.commit()
    order, _ = _dated_order(db, sample_user)
    _saved(app, admin, {"EMAIL_API_TIMEOUT_SECONDS": 45})

    send_delivery_rescheduled_notification_task.run(order.id)

    assert live_send.call_args.args == (BREVO_URL,)
    assert live_send.call_args.kwargs["timeout"] == 45


def test_support_media_and_map_pins_wait_for_telegram_as_saved(app, db, admin, sample_user, monkeypatch):  # noqa: F811
    monkeypatch.setitem(app.config, "TELEGRAM_BOT_TOKEN", "123:support-settings")
    sample_user.telegram_id = "810000077"
    db.session.commit()
    answer = MagicMock(status_code=200)
    answer.json.return_value = {"ok": True, "result": {"message_id": 7, "photo": [{"file_id": "f-1"}]}}

    def sends():
        with patch("business_app.services.notification_service.requests.post", return_value=answer) as post:
            service = NotificationService()
            service.send_user_telegram_media(sample_user, b"JPEG", "a.jpg", "image/jpeg")
            service.send_user_telegram_location(sample_user, 41.31, 69.28)
        return [(call.args[0].rsplit("/", 1)[-1], call.kwargs["timeout"]) for call in post.call_args_list]

    assert sends() == [("sendPhoto", 60), ("sendLocation", 15)]

    _saved(app, admin, {"TELEGRAM_MEDIA_UPLOAD_TIMEOUT_SECONDS": 90, "TELEGRAM_API_TIMEOUT_SECONDS": 9})

    assert sends() == [("sendPhoto", 90), ("sendLocation", 9)]


# ── IndexNow and Slack ────────────────────────────────────────────────────


def test_indexnow_waits_as_saved(app, db, admin, monkeypatch, posts):  # noqa: F811
    from business_app.utils.indexnow import submit_urls

    _on(app, monkeypatch)
    _saved(app, admin, {"INDEXNOW_TIMEOUT_SECONDS": 25})

    assert submit_urls(URLS) == 202
    assert posts[-1][3] == {"timeout": 25}


def test_a_slack_alert_waits_as_saved(app, db, admin, monkeypatch):  # noqa: F811
    monkeypatch.setitem(app.config, "SLACK_ALERTS_WEBHOOK_URL", "https://hooks.slack.test/T/B/settings")
    _saved(app, admin, {"SLACK_ALERT_TIMEOUT_SECONDS": 12})

    with patch("business_app.utils.slack_alerts.requests.post") as post:
        assert send_slack_alert("disk almost full") is True

    assert post.call_args.kwargs["timeout"] == 12


def test_a_wait_past_its_bound_is_refused(app, db, admin):  # noqa: F811
    response = _patch(app, admin, {"SLACK_ALERT_TIMEOUT_SECONDS": 61, "EMAIL_API_TIMEOUT_SECONDS": 0})
    assert response.status_code == 400, response.get_data(as_text=True)
    assert (get_setting("SLACK_ALERT_TIMEOUT_SECONDS"), get_setting("EMAIL_API_TIMEOUT_SECONDS")) == (5, 30)
