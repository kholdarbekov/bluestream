"""The Settings page's request limits (shared/settings/defs/security.py, section rate_limits), driven the way people
meet them: the admin saves a count through PATCH /api/v1/admin/settings, then the very next request of the web page or
the customer bot is counted against it, with no restart. The window of each limit stays in its decorator. With no saved
value every endpoint keeps the count its decorator held before the Settings page.
"""

import pytest
import redis
from flask_jwt_extended import create_access_token

from shared.enums import UserStatus
from shared.settings import REGISTRY, get_setting

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
LOGIN = "/api/v1/auth/login"
CHECK_PHONE = "/api/v1/auth/check-phone-availability"
TELEGRAM_REGISTER = "/api/v1/auth/telegram-register"
EXPORT = "/api/v1/auth/export-data"

CLIENT_IP = "127.0.0.1"  # every request of the test client comes from this address
TELEGRAM_ID = 880000991

# The counts the decorators held as literals until the Settings page (business_app/api/auth.py, api/bot.py).
BEFORE_THE_SETTINGS_PAGE = {
    "REGISTER_RATE_LIMIT": 10,
    "LOGIN_RATE_LIMIT": 20,
    "PHONE_SIGNUP_RATE_LIMIT": 3,
    "PHONE_SIGNUP_VERIFY_RATE_LIMIT": 10,
    "PHONE_SIGNUP_RESEND_RATE_LIMIT": 3,
    "SMS_CODE_RATE_LIMIT": 3,
    "PHONE_VERIFY_RATE_LIMIT": 30,
    "VERIFICATION_RESEND_RATE_LIMIT": 5,
    "PASSWORD_RESET_RATE_LIMIT": 5,
    "PHONE_CHANGE_RATE_LIMIT": 5,
    "TELEGRAM_LINK_RATE_LIMIT": 10,
    "BOT_LOGIN_RATE_LIMIT": 100,
    "BOT_SIGNUP_RATE_LIMIT": 30,
    "BOT_PHONE_LINK_CODE_RATE_LIMIT": 5,
    "BOT_PHONE_LINK_VERIFY_RATE_LIMIT": 10,
    "STAFF_CREATE_USER_RATE_LIMIT": 10,
    "ACCOUNT_EXPORT_RATE_LIMIT": 2,
    "BOT_WEB_LINK_RATE_LIMIT": 30,
}


@pytest.fixture
def admin(app, db, admin_user):
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _patch(app, admin, changes):
    return app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": changes}, headers=admin)


def _save(app, admin, changes):
    response = _patch(app, admin, changes)
    assert response.status_code == 200, response.get_data(as_text=True)


def _reset(app, admin, keys):
    response = app.test_client(use_cookies=False).post(RESET, json={"keys": keys}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _redis(app):
    return redis.from_url(app.config["REDIS_URL"])


@pytest.fixture
def fresh_buckets(app):
    """The counters these tests use start empty (the dev Redis DB is shared by the whole run)."""
    keys = [
        f"rate_limit:login:{CLIENT_IP}",
        f"rate_limit:check_phone_availability:telegram:{TELEGRAM_ID}",
        f"rate_limit:telegram_register:telegram:{TELEGRAM_ID}",
    ]
    _redis(app).delete(*keys)
    yield
    _redis(app).delete(*keys)


def _refusal(response, limit):
    assert response.status_code == 429, response.get_json()
    body = response.get_json()
    assert body["error"] == "RATE_LIMIT_EXCEEDED"
    assert body["details"]["limit"] == limit


# --------------------------------------------------------------------------------------------------- zero rows


def test_with_no_saved_value_every_endpoint_keeps_the_count_it_had(app, db, admin):
    for key, count in BEFORE_THE_SETTINGS_PAGE.items():
        assert get_setting(key) == count, key
    response = app.test_client(use_cookies=False).get(SETTINGS, headers=admin)
    rows = {row["key"]: row for row in response.get_json()["data"]["settings"]}
    on_the_page = {key for key, row in rows.items() if row["group"] == "security" and row["section"] == "rate_limits"}
    assert on_the_page == set(BEFORE_THE_SETTINGS_PAGE)
    for key, count in BEFORE_THE_SETTINGS_PAGE.items():
        assert (rows[key]["default_value"], rows[key]["effective_value"], rows[key]["apply"]) == (count, count, "live")


def test_a_count_below_one_or_above_its_maximum_is_refused(app, db, admin):
    too_many = REGISTRY["ACCOUNT_EXPORT_RATE_LIMIT"].max + 1
    response = _patch(app, admin, {"LOGIN_RATE_LIMIT": 0, "ACCOUNT_EXPORT_RATE_LIMIT": too_many})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert set(response.get_json()["data"]["errors"]) == {"LOGIN_RATE_LIMIT", "ACCOUNT_EXPORT_RATE_LIMIT"}
    assert get_setting("LOGIN_RATE_LIMIT") == 20


# --------------------------------------------------------------------------------------------- per address


def test_the_sign_in_page_is_held_to_the_saved_count_from_the_next_attempt(app, db, admin, client, fresh_buckets):
    """login.js's request: two wrong sign-ins answer 401, the third is refused at the saved 2; a reset gives back 20."""

    def sign_in():
        return client.post(LOGIN, json={"identifier": "nobody-here@example.com", "password": "Wrong-password-1"})

    _save(app, admin, {"LOGIN_RATE_LIMIT": 2})

    assert [sign_in().status_code for _ in range(2)] == [401, 401]
    refused = sign_in()
    _refusal(refused, 2)
    assert 0 < refused.get_json()["details"]["retry_after"] <= 3600  # the window stays the decorator's hour

    _reset(app, admin, ["LOGIN_RATE_LIMIT"])
    assert sign_in().status_code == 401  # 4th attempt this hour, under today's 20


# ------------------------------------------------------------------------------------------ per Telegram user


def test_the_bot_sign_up_count_applies_to_each_of_its_endpoints_in_its_own_bucket(
    app, db, admin, signed_bot_post, fresh_buckets
):
    """telegram_bot/api_client.py check_phone_availability and register, signed as the bot signs them: both read
    BOT_SIGNUP_RATE_LIMIT, and spending it on one does not spend the other."""
    _save(app, admin, {"BOT_SIGNUP_RATE_LIMIT": 1})

    first = signed_bot_post(CHECK_PHONE, {"telegram_id": TELEGRAM_ID, "phone": "+998901230001"})
    assert first.status_code != 429, first.get_json()
    _refusal(signed_bot_post(CHECK_PHONE, {"telegram_id": TELEGRAM_ID, "phone": "+998901230001"}), 1)

    # The other endpoint of the same key: its first request is counted in its own bucket, the second is refused.
    other = signed_bot_post(TELEGRAM_REGISTER, {"telegram_id": TELEGRAM_ID})
    assert other.status_code != 429, other.get_json()
    _refusal(signed_bot_post(TELEGRAM_REGISTER, {"telegram_id": TELEGRAM_ID}), 1)


# ----------------------------------------------------------------------------------------------- per account


def test_raising_the_export_count_lets_a_customer_who_spent_today_s_two_download_again(app, db, admin, sample_user):
    """my-account.js's "Download my data": with this hour's two already spent the third is refused at today's 2;
    after the admin saves 4 (the refused try counted too) the same request downloads the file."""
    key = f"rate_limit:export_account_data:{sample_user.id}"
    _redis(app).set(key, 2, ex=3600)
    with app.app_context():
        headers = {"Authorization": f"Bearer {create_access_token(identity=str(sample_user.id))}"}
    browser = app.test_client(use_cookies=False)
    try:
        _refusal(browser.post(EXPORT, headers=headers), 2)

        _save(app, admin, {"ACCOUNT_EXPORT_RATE_LIMIT": 4})

        downloaded = browser.post(EXPORT, headers=headers)
        assert downloaded.status_code == 200, downloaded.get_data(as_text=True)
        assert downloaded.headers["Content-Disposition"].startswith("attachment; filename=account-data-")
    finally:
        _redis(app).delete(key)
