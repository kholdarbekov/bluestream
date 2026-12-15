"""Company brand name and contacts on the admin Settings page (spec 2026-12-13, group `company`): COMPANY_NAME,
COMPANY_EMAIL, MAIL_SUPPORT_EMAIL and the address parts, saved through PATCH /api/v1/admin/settings the way the admin
UI saves them, then read by their real consumers: the website's Organization JSON-LD, both public feeds, the
filtration-process page, /llms.txt, and a real email send (the verification email task, only Brevo's HTTP POST faked).
With no row, each consumer reads exactly what it read before (the config class / .env); the per-call-site fallback
literals ("BlueStream", "Bluestream", "Aqua Element") are gone. /llms.txt follows MAIL_SUPPORT_EMAIL (owner decision
34), and the email footer's one-line address is built from the structured address parts (owner decision 39).
"""

import json
import re

import pytest
from flask_jwt_extended import create_access_token
from markupsafe import escape

from business_app.models.app_setting import AppSetting
from business_app.services.email_template_service import EmailTemplateService
from business_app.tasks.notification_tasks import send_verification_email_task
from business_app.utils.company_address import company_address_line
from shared.enums import UserStatus
from shared.settings import get_setting
from tests.notification_send_fakes import BREVO_URL, live_send_path

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
BOT_URL = "https://t.me/company_contacts_test_bot"
NAME, EMAIL, LAB = "Test Brand Co", "hello@brand.test", "lab@brand.test"
ADDRESS_PARTS = {
    "COMPANY_STREET_ADDRESS": "1 Test Street",
    "COMPANY_CITY": "Samarkand",
    "COMPANY_REGION": "Samarkand Region",  # never on the one line: the city names where the office is
    "COMPANY_POSTAL_CODE": "140100",
    "COMPANY_COUNTRY_CODE": "KZ",
}
ADDRESS = "1 Test Street, Samarkand, 140100, Kazakhstan"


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


def _organization(app):
    """The Organization JSON-LD block of the public /contact page, as search engines and AI assistants read it."""
    response = _client(app).get("/contact")
    assert response.status_code == 200
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', response.get_data(as_text=True),
                            re.S):
        data = json.loads(block)
        if data.get("@type") == "Organization":
            return data
    raise AssertionError("no Organization JSON-LD on /contact")


def _feed_brands(app):
    """The brand name each public feed (product feed, loyalty feed) publishes, and the loyalty programme's name."""
    products = _client(app).get("/api/public/products.json").get_json()
    loyalty = _client(app).get("/api/public/loyalty.json").get_json()
    return products["brand"]["name"], loyalty["brand"]["name"], loyalty["name"]


def _llms_txt(app):
    response = _client(app).get("/llms.txt")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def test_the_brand_name_and_email_on_the_website_follow_the_setting(app, db, admin):
    # No row: the config class (.env) values, as today.
    name, email = app.config["COMPANY_NAME"], app.config["COMPANY_EMAIL"]
    assert (get_setting("COMPANY_NAME"), get_setting("COMPANY_EMAIL")) == (name, email)
    organization = _organization(app)
    assert (organization["name"], organization["email"]) == (name, email)
    assert _feed_brands(app) == (name, name, f"{name} — Aqua Club")

    saved = _patch(app, admin, {"COMPANY_NAME": f"  {NAME}  ", "COMPANY_EMAIL": f" {EMAIL} "})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == []

    organization = _organization(app)
    assert (organization["name"], organization["email"]) == (NAME, EMAIL)
    assert _feed_brands(app) == (NAME, NAME, f"{NAME} — Aqua Club")

    reset = _client(app).post(RESET, json={"keys": ["COMPANY_NAME", "COMPANY_EMAIL"]}, headers=admin)
    assert reset.status_code == 200, reset.get_data(as_text=True)
    assert _feed_brands(app) == (name, name, f"{name} — Aqua Club")


def test_the_lab_reports_address_on_the_filtration_page_and_llms_txt_is_the_setting(app, db, admin):
    # No row: the config value (owner decision 34: llms.txt no longer writes its own).
    today = app.config["MAIL_SUPPORT_EMAIL"]
    assert _llms_txt(app).count(f"available on request via {today}.") == 2

    assert _patch(app, admin, {"MAIL_SUPPORT_EMAIL": LAB}).status_code == 200

    body = _llms_txt(app)
    assert body.count(f"available on request via {LAB}.") == 2
    assert today not in body
    process = _client(app).get("/process/11-step-filtration")
    assert process.status_code == 200
    assert f'href="mailto:{LAB}"' in process.get_data(as_text=True)


@pytest.mark.parametrize(
    ("key", "value", "error"),
    [
        ("COMPANY_NAME", "   ", "Must not be empty"),
        ("COMPANY_EMAIL", "info at brand", "Must be an email address"),
        ("MAIL_SUPPORT_EMAIL", "", "Must be an email address"),
    ],
)
def test_a_blank_name_or_a_bad_email_is_refused_and_nothing_is_saved(app, db, admin, key, value, error):
    before = app.config[key]

    response = _patch(app, admin, {key: value})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"] == {key: error}
    assert AppSetting.query.count() == 0
    assert get_setting(key) == before


def test_the_saved_name_email_and_address_are_in_the_next_customer_email(app, db, admin, sample_user, monkeypatch):
    sample_user.email = "customer@example.com"
    sample_user.preferred_language = "en"
    db.session.commit()

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as brevo:
        # No row: the config values (live_send_path sets COMPANY_NAME; email and address parts from the config class).
        name, email = app.config["COMPANY_NAME"], app.config["COMPANY_EMAIL"]
        address = company_address_line(app.config)
        send_verification_email_task.run(sample_user.id, "verify-token-1")
        saved = _patch(app, admin, {"COMPANY_NAME": NAME, "COMPANY_EMAIL": EMAIL, **ADDRESS_PARTS})
        assert saved.status_code == 200, saved.get_data(as_text=True)
        send_verification_email_task.run(sample_user.id, "verify-token-2")

    before_call, after_call = brevo.call_args_list
    assert before_call.args[0] == after_call.args[0] == BREVO_URL
    before, after = before_call.kwargs["json"], after_call.kwargs["json"]

    assert before["subject"].endswith(f" - {name}")
    assert f"<p>{escape(address)}</p>" in before["htmlContent"]  # escaped as the template prints it
    assert f'href="mailto:{email}"' in before["htmlContent"]

    assert after["subject"].endswith(f" - {NAME}")
    assert f"<p>{ADDRESS}</p>" in after["htmlContent"]
    assert f'href="mailto:{EMAIL}"' in after["htmlContent"]
    # The From address is Brevo's sender; the retired MAIL_DEFAULT_SENDER no longer stands behind it.
    assert after["sender"]["email"] == app.config["BREVO_SENDER_EMAIL"]
    assert "MAIL_DEFAULT_SENDER" not in app.config


def test_the_email_address_line_with_no_street_or_postal_code_is_todays_default(app, db, admin):
    """The config class's parts (city Tashkent, country UZ, no street, no postal code) give the line the retired
    one-line setting defaulted to, so a server with no address rows sends the footer it sent before."""
    parts = {
        "COMPANY_STREET_ADDRESS": "",
        "COMPANY_POSTAL_CODE": "",
        "COMPANY_CITY": "Tashkent",
        "COMPANY_COUNTRY_CODE": "UZ",
    }
    assert _patch(app, admin, parts).status_code == 200
    assert EmailTemplateService().get_common_context()["company_address"] == "Tashkent, Uzbekistan"
    assert "COMPANY_ADDRESS" not in app.config
