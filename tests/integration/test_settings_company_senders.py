"""Who the company's messages come from, on the admin Settings page (spec 2026-12-13, group `company`).

* STAFF_BOT_USERNAME: the staff bot the one-time invite links open (POST /api/v1/admin/staff/invite-link, which the
  Staff and Sales agents pages call). It had no config key, only the inline fallback "blue_stream_group_staff_bot",
  which is now the def's default.
* BREVO_SENDER_EMAIL / BREVO_SENDER_NAME: the From of every email, driven through a real send (the verification email
  task, only Brevo's HTTP POST faked).

Each is saved through PATCH /api/v1/admin/settings the way the admin UI saves it. With no row, each consumer reads
exactly what it read before.
"""

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.app_setting import AppSetting
from business_app.tasks.notification_tasks import send_verification_email_task
from shared.enums import UserStatus
from shared.settings import get_setting
from tests.notification_send_fakes import live_send_path

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
INVITE = "/api/v1/admin/staff/invite-link"
BOT_URL = "https://t.me/company_senders_test_bot"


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


@pytest.fixture
def driver(db, sample_user):
    """A staff member to invite: the invite endpoint refuses a user with no staff role."""
    sample_user.staff_roles = ["delivery_driver"]
    db.session.commit()
    return sample_user


def _invite(app, headers, user):
    response = _client(app).post(INVITE, json={"user_id": user.id, "role": "delivery_driver"}, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def test_the_staff_invite_link_opens_the_staff_bot_the_setting_names(app, db, admin, driver):
    # No row: the bot the endpoint always used.
    assert get_setting("STAFF_BOT_USERNAME") == "blue_stream_group_staff_bot"
    before = _invite(app, admin, driver)
    assert before["bot_username"] == "blue_stream_group_staff_bot"
    assert before["invite_link"].startswith("https://t.me/blue_stream_group_staff_bot?start=staff_invite_")

    saved = _patch(app, admin, {"STAFF_BOT_USERNAME": " aqua_staff_test_bot "})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == []

    after = _invite(app, admin, driver)
    assert after["bot_username"] == "aqua_staff_test_bot"
    assert after["invite_link"] == f"https://t.me/aqua_staff_test_bot?start=staff_invite_{after['invite_token']}"

    reset = _client(app).post(RESET, json={"keys": ["STAFF_BOT_USERNAME"]}, headers=admin)
    assert reset.status_code == 200, reset.get_data(as_text=True)
    assert _invite(app, admin, driver)["bot_username"] == "blue_stream_group_staff_bot"


@pytest.mark.parametrize(
    "value",
    ["@aqua_staff_test_bot", "https://t.me/aqua_staff_test_bot", "aqua_staff", "aqua staff bot", "", "1aqua_bot"],
)
def test_a_staff_bot_value_that_is_not_a_bare_bot_username_is_refused(app, db, admin, value):
    response = _patch(app, admin, {"STAFF_BOT_USERNAME": value})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"] == {
        "STAFF_BOT_USERNAME": "Must be the bot's username without @, ending in bot, such as blue_stream_group_staff_bot"
    }
    assert AppSetting.query.count() == 0


def test_the_email_sender_address_and_name_follow_the_settings(app, db, admin, sample_user, monkeypatch):
    sample_user.email = "customer@example.com"
    sample_user.preferred_language = "en"
    db.session.commit()

    config = {"BREVO_SENDER_NAME": "Config Sender"}
    with live_send_path(app, monkeypatch, bot_url=BOT_URL, extra_config=config) as brevo:
        # No row: the config values (.env / config class), as today.
        send_verification_email_task.run(sample_user.id, "verify-token-1")
        saved = _patch(
            app, admin, {"BREVO_SENDER_EMAIL": " news@brand.test ", "BREVO_SENDER_NAME": " Brand Team "}
        )
        assert saved.status_code == 200, saved.get_data(as_text=True)
        send_verification_email_task.run(sample_user.id, "verify-token-2")
        # An empty sender name falls back to the brand name.
        assert _patch(app, admin, {"BREVO_SENDER_NAME": "", "COMPANY_NAME": "Brand Co"}).status_code == 200
        send_verification_email_task.run(sample_user.id, "verify-token-3")

    senders = [call.kwargs["json"]["sender"] for call in brevo.call_args_list]
    assert senders == [
        {"name": "Config Sender", "email": "noreply@aqua-element.uz"},
        {"name": "Brand Team", "email": "news@brand.test"},
        {"name": "Brand Co", "email": "news@brand.test"},
    ]


def test_a_sender_address_that_is_not_an_email_is_refused(app, db, admin):
    before = get_setting("BREVO_SENDER_EMAIL")

    response = _patch(app, admin, {"BREVO_SENDER_EMAIL": "noreply at brand"})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"] == {"BREVO_SENDER_EMAIL": "Must be an email address"}
    assert AppSetting.query.count() == 0
    assert get_setting("BREVO_SENDER_EMAIL") == before
