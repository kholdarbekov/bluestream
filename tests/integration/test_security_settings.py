"""The Settings page's security values (shared/settings/defs/security.py), driven the way people meet them: the admin
saves through PATCH /api/v1/admin/settings, then the customer's own request (sign-up, password change, sign-in, code
send, phone change, forgot password) or the email/SMS task obeys the new value. With no saved value every one of them
behaves as before the Settings page.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
import redis
from flask_jwt_extended import create_access_token

from business_app.models.user import UserSession
from business_app.services.email_template_service import get_email_template_service
from business_app.tasks import notification_tasks
from shared import business_config
from shared.enums import UserStatus
from shared.settings import get_setting
from tests.integration.test_auth_attempt_counters import (
    INIT_URL,
    LOGIN_URL,
    NEW_PHONE as SIGN_UP_PHONE,
    PASSWORD,
    WEB_HEADERS,
    WRONG,
    _phone_keys,
    _verify,
)
from tests.integration.test_web_auth_verify import NEW_PHONE, _browser, _post
from tests.integration.test_web_password_reset_and_change import FORGOT_URL, emailed_reset_links  # noqa: F401
from tests.integration.test_web_phone_signup_e2e import captured_sms  # noqa: F401

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"


@pytest.fixture
def admin(app, db, admin_user):
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _save(app, admin, changes):
    response = app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": changes}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


def _refused(app, admin, changes):
    response = app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": changes}, headers=admin)
    assert response.status_code == 400, response.get_data(as_text=True)
    return response.get_json()["data"]["errors"]


def _reset(app, admin, keys):
    response = app.test_client(use_cookies=False).post(RESET, json={"keys": keys}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _redis(app):
    return redis.from_url(app.config["REDIS_URL"])


def _change_password(app, user, new):
    """account-security.js's request."""
    browser, csrf = _browser(app, user)
    return _post(browser, csrf, "/auth/change-password", {"current_password": PASSWORD, "new_password": new})


def _errors(response):
    return " ".join(response.get_json().get("errors") or [])


# ------------------------------------------------------------------------------------------------------- passwords


def test_the_saved_minimum_length_is_what_the_password_change_and_the_sign_up_page_enforce(app, db, admin,
                                                                                          sample_user):
    assert get_setting("PASSWORD_MIN_LENGTH") == business_config.PASSWORD_MIN_LENGTH == 8   # zero rows: today's 8
    _save(app, admin, {"PASSWORD_MIN_LENGTH": 12})

    refused = _change_password(app, sample_user, "Aquaelemen1")    # 11 characters: refused; 12 is fine
    assert refused.status_code == 400
    assert "password must be at least 12 characters long" in _errors(refused)
    accepted = _change_password(app, sample_user, "Aquaelement1")
    assert accepted.status_code == 200, accepted.get_json()
    # The sign-up page's checklist reads the same rule.
    page = app.test_client().get("/register?lang=en", follow_redirects=True).get_data(as_text=True)
    assert 'data-min-length="12"' in page

    _reset(app, admin, ["PASSWORD_MIN_LENGTH"])
    page = app.test_client().get("/register?lang=en", follow_redirects=True).get_data(as_text=True)
    assert 'data-min-length="8"' in page


def test_the_phone_sign_up_form_refuses_a_password_shorter_than_the_saved_minimum(app, db, admin):
    _save(app, admin, {"PASSWORD_MIN_LENGTH": 12})

    payload = {"phone": SIGN_UP_PHONE, "otp_code": "123456", "first_name": "New", "password": "Short1Pass"}
    response = app.test_client().post("/api/v1/auth/phone/register/verify", headers=WEB_HEADERS,
                                      data=json.dumps(payload))

    assert response.status_code == 400, response.get_json()
    assert "String should have at least 12 characters" in json.dumps(response.get_json())


def test_a_word_added_to_the_blocklist_is_refused_as_too_common(app, db, admin, sample_user):
    _save(app, admin, {"PASSWORD_BLOCKLIST": [*get_setting("PASSWORD_BLOCKLIST"), "Aquaelement1"]})

    refused = _change_password(app, sample_user, "AQUAelement1")   # matched ignoring case

    assert refused.status_code == 400
    assert "password is too common and weak" in _errors(refused)
    assert _change_password(app, sample_user, "Aquaelement2").status_code == 200


# --------------------------------------------------------------------------------------------------------- sign-in


def _login(app, identifier, password):
    return app.test_client().post(LOGIN_URL, headers=WEB_HEADERS,
                                  data=json.dumps({"identifier": identifier, "password": password}))


def test_production_shows_five_wrong_passwords_and_a_thirty_minute_lock(app, db, admin, monkeypatch):
    """Owner decision 10 (2026-12-14): with no saved value the page shows the config class's numbers, and
    production.py's are 5 tries and 1800 s (still editable on the page)."""
    from business_app.config.production import ProductionConfig

    assert (ProductionConfig.MAX_LOGIN_ATTEMPTS, ProductionConfig.LOCKOUT_DURATION) == (5, 1800)
    for key in ("MAX_LOGIN_ATTEMPTS", "LOCKOUT_DURATION"):  # the app as production builds it
        monkeypatch.setitem(app.config, key, getattr(ProductionConfig, key))

    response = app.test_client(use_cookies=False).get(SETTINGS, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)
    rows = {row["key"]: row for row in response.get_json()["data"]["settings"]}
    keys = ("MAX_LOGIN_ATTEMPTS", "LOCKOUT_DURATION")
    shown = {key: (rows[key]["default_value"], rows[key]["effective_value"]) for key in keys}
    assert shown == {"MAX_LOGIN_ATTEMPTS": (5, 5), "LOCKOUT_DURATION": (1800, 1800)}
    assert (get_setting("MAX_LOGIN_ATTEMPTS"), get_setting("LOCKOUT_DURATION")) == (5, 1800)


def test_the_saved_attempts_and_lock_length_lock_the_account(app, db, admin, sample_user):
    # Zero rows: the config class's own values (production.py 5 / 1800; this is TestingConfig's).
    assert get_setting("MAX_LOGIN_ATTEMPTS") == dict.__getitem__(app.config, "MAX_LOGIN_ATTEMPTS")
    _save(app, admin, {"MAX_LOGIN_ATTEMPTS": 2, "LOCKOUT_DURATION": 900})

    assert _login(app, sample_user.email, WRONG).status_code == 401
    assert _login(app, sample_user.email, WRONG).status_code == 401

    assert _login(app, sample_user.email, PASSWORD).status_code == 423
    from shared.redis_keyspace import RedisKeyspace

    assert 890 <= _redis(app).ttl(RedisKeyspace.sign_in_lockout(sample_user.id)) <= 900


def test_a_sign_in_record_counts_as_active_for_the_saved_hours(app, db, admin, sample_user):
    _save(app, admin, {"SESSION_RECORD_ACTIVE_HOURS": 2})

    assert _login(app, sample_user.email, PASSWORD).status_code == 200

    record = UserSession.query.filter_by(user_id=sample_user.id).order_by(UserSession.id.desc()).first()
    expires_at = record.expires_at.replace(tzinfo=record.expires_at.tzinfo or timezone.utc)
    assert abs(expires_at - (datetime.now(timezone.utc) + timedelta(hours=2))) < timedelta(minutes=1)


def _session_records(app, user):
    """The user's session records in Redis, each with the client to read it."""
    r = _redis(app)
    return {key: r for key in r.keys(f"session:{user.id}:*")}


def _clear_session_records(app, user):
    for key, r in _session_records(app, user).items():
        r.delete(key)


def test_a_sign_ins_session_record_lives_the_saved_least_time(app, db, admin, sample_user):
    """TestingConfig's login lasts 2 h, so the record's life is the setting alone (7 days with no saved value,
    production's login lifetime: owner decision 19)."""
    _clear_session_records(app, sample_user)
    assert _login(app, sample_user.email, PASSWORD).status_code == 200
    ((key, r),) = _session_records(app, sample_user).items()
    assert 7 * 86400 - 60 <= r.ttl(key) <= 7 * 86400

    _save(app, admin, {"SESSION_RECORD_MIN_LIFETIME_DAYS": 10})
    r.delete(key)
    assert _login(app, sample_user.email, PASSWORD).status_code == 200
    ((key, r),) = _session_records(app, sample_user).items()
    assert 10 * 86400 - 60 <= r.ttl(key) <= 10 * 86400


def test_the_daily_cleanup_drops_ended_session_records_older_than_the_saved_least_time(app, db, admin, sample_user):
    from business_app.tasks.session_tasks import cleanup_expired_sessions_task

    _clear_session_records(app, sample_user)
    assert _login(app, sample_user.email, PASSWORD).status_code == 200
    ((key, r),) = _session_records(app, sample_user).items()
    # Five days on: the login has ended (its refresh token's recorded exp is past).
    record = json.loads(r.get(key))
    record["created_at"] = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    record["refresh_expires_at"] = (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()
    r.set(key, json.dumps(record), keepttl=True)

    cleanup_expired_sessions_task.run()
    assert r.exists(key), "5 days is inside the default 7"

    # Ten days on: past the default 7, kept while the saved least time is 30, cleaned once it is back to 7.
    record["created_at"] = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    r.set(key, json.dumps(record), keepttl=True)
    _save(app, admin, {"SESSION_RECORD_MIN_LIFETIME_DAYS": 30})
    cleanup_expired_sessions_task.run()
    assert r.exists(key), "10 days is inside the saved 30"

    _reset(app, admin, ["SESSION_RECORD_MIN_LIFETIME_DAYS"])
    cleanup_expired_sessions_task.run()
    assert not r.exists(key)


def test_a_session_record_least_time_under_a_week_is_refused(app, db, admin):
    assert get_setting("SESSION_RECORD_MIN_LIFETIME_DAYS") == 7
    assert set(_refused(app, admin, {"SESSION_RECORD_MIN_LIFETIME_DAYS": 6})) == {"SESSION_RECORD_MIN_LIFETIME_DAYS"}


# --------------------------------------------------------------------------------------------- codes and SMS sender


def _signed_in_with_another_number(db, user):
    user.phone, user.phone_verified_at = "+998901234567", None
    db.session.commit()


def test_the_saved_code_life_and_sender_are_what_the_send_otp_request_uses(app, db, admin, sample_user,
                                                                            captured_sms):
    _signed_in_with_another_number(db, sample_user)
    _save(app, admin, {"OTP_EXPIRY_SECONDS": 120, "ESKIZ_FROM": "AquaEl"})
    browser, csrf = _browser(app, sample_user)

    sent = _post(browser, csrf, "/auth/send-otp", {"phone": "+998 90 765 43 21"})

    assert sent.status_code == 200, sent.get_json()
    assert sent.get_json()["data"]["expires_in"] == sent.get_json()["data"]["resend_available_in"] == 120
    assert 115 <= _redis(app).ttl(f"sms_verification:{sample_user.id}") <= 120
    assert captured_sms.send_sms.call_args.kwargs["from_whom"] == "AquaEl"
    assert captured_sms.send_sms.call_args.kwargs["mobile_phone"] == NEW_PHONE.lstrip("+")
    # The number waits for its code for PENDING_PHONE_TTL_SECONDS (default 1800), never less than the code lives.
    assert 1795 <= _redis(app).ttl(f"pending_phone:{sample_user.id}") <= 1800


def test_with_no_saved_sender_the_sms_goes_from_the_configured_one(app, db, sample_user, captured_sms):
    _signed_in_with_another_number(db, sample_user)
    browser, csrf = _browser(app, sample_user)

    assert _post(browser, csrf, "/auth/send-otp", {"phone": "+998 90 765 43 21"}).status_code == 200

    assert captured_sms.send_sms.call_args.kwargs["from_whom"] == app.config["ESKIZ_FROM"]
    assert get_setting("ESKIZ_FROM") == dict.__getitem__(app.config, "ESKIZ_FROM")


def test_the_phone_change_holds_the_new_number_for_the_saved_wait_and_says_so(app, db, admin, sample_user):
    _signed_in_with_another_number(db, sample_user)
    _save(app, admin, {"PENDING_PHONE_TTL_SECONDS": 900})
    browser, csrf = _browser(app, sample_user)

    changed = _post(browser, csrf, "/auth/change-phone", {"new_phone": NEW_PHONE})

    assert changed.status_code == 200, changed.get_json()
    assert changed.get_json()["data"]["expires_in"] == 900
    assert 895 <= _redis(app).ttl(f"pending_phone:{sample_user.id}") <= 900


def test_a_code_may_never_outlive_the_requests_it_confirms(app, db, admin):
    message = ("Must not be longer than the new phone number wait (1800 s) or the bot account-link wait (600 s)")
    assert _refused(app, admin, {"OTP_EXPIRY_SECONDS": 900}) == {"OTP_EXPIRY_SECONDS": message}
    # Saving a window below today's 300 s code life re-runs the code's rule.
    assert _refused(app, admin, {"PHONE_LINK_TTL_SECONDS": 300, "OTP_EXPIRY_SECONDS": 400}) == {
        "OTP_EXPIRY_SECONDS": "Must not be longer than the new phone number wait (1800 s) or the bot account-link "
        "wait (300 s)"
    }
    _save(app, admin, {"PHONE_LINK_TTL_SECONDS": 1200, "OTP_EXPIRY_SECONDS": 900})
    assert (get_setting("PHONE_LINK_TTL_SECONDS"), get_setting("OTP_EXPIRY_SECONDS")) == (1200, 900)
    # Resetting the link wait to its 600 s would leave the 900 s code longer than it: refused.
    response = app.test_client(use_cookies=False).post(RESET, json={"keys": ["PHONE_LINK_TTL_SECONDS"]}, headers=admin)
    assert response.status_code == 400, response.get_data(as_text=True)


def test_a_sign_up_resend_wait_may_never_outlast_the_code(app, db, admin):
    """A wait longer than the code would leave the customer holding an expired code with no way to ask for another."""
    message = "Must not be longer than the sign-up code life (180 s)"
    assert _refused(app, admin, {"PHONE_OTP_RESEND_COOLDOWN": 181}) == {"PHONE_OTP_RESEND_COOLDOWN": message}
    _save(app, admin, {"PHONE_OTP_RESEND_COOLDOWN": 180})
    # Shortening the code below the saved wait re-runs the wait's rule.
    assert _refused(app, admin, {"PHONE_OTP_EXPIRY": 120}) == {
        "PHONE_OTP_RESEND_COOLDOWN": "Must not be longer than the sign-up code life (120 s)"
    }
    _save(app, admin, {"PHONE_OTP_EXPIRY": 600, "PHONE_OTP_RESEND_COOLDOWN": 600})
    assert (get_setting("PHONE_OTP_EXPIRY"), get_setting("PHONE_OTP_RESEND_COOLDOWN")) == (600, 600)


def test_the_phone_sign_up_code_follows_the_saved_life_wait_and_attempts(app, db, admin):
    _save(app, admin, {"PHONE_OTP_EXPIRY": 240, "PHONE_OTP_RESEND_COOLDOWN": 90, "PHONE_OTP_MAX_ATTEMPTS": 2,
                       "PHONE_OTP_LOCKOUT_DURATION": 900})
    r = _redis(app)
    counter, lock, stored_code = _phone_keys()

    started = app.test_client().post(INIT_URL, json={"phone": SIGN_UP_PHONE, "preferred_language": "ru"})

    assert started.status_code == 200, started.get_json()
    data = started.get_json()["data"]
    assert (data["expires_in"], data["resend_available_in"]) == (240, 90)
    assert 235 <= r.ttl(stored_code) <= 240
    code = r.get(stored_code).decode()
    wrong = "000000" if code != "000000" else "111111"
    assert _verify(app, wrong).status_code == 400
    assert not r.exists(lock)
    _verify(app, wrong)                 # the second wrong code locks the number
    assert 895 <= r.ttl(lock) <= 900


def test_with_no_saved_values_the_phone_sign_up_code_keeps_todays_policy(app, db):
    started = app.test_client().post(INIT_URL, json={"phone": SIGN_UP_PHONE, "preferred_language": "ru"})

    assert started.status_code == 200, started.get_json()
    data = started.get_json()["data"]
    assert (data["expires_in"], data["resend_available_in"]) == (180, 60)


# ----------------------------------------------------------------------------------------------------- email links


def _captured_template_data(monkeypatch):
    captured = []
    service = MagicMock()
    service.send_notification.side_effect = lambda user_id, kind, channels, data: captured.append(data)
    monkeypatch.setattr(notification_tasks, "NotificationService", lambda: service)
    return captured


def test_the_reset_link_lives_as_long_as_saved_and_both_emails_say_so(app, db, admin, sample_user, monkeypatch,
                                                                       emailed_reset_links):
    _save(app, admin, {"VERIFICATION_LINK_TTL_HOURS": 48})

    asked = app.test_client().post(FORGOT_URL, headers=WEB_HEADERS, data=json.dumps({"identifier": sample_user.email}))

    assert asked.status_code == 200, asked.get_json()
    token = emailed_reset_links[-1][1]
    assert 48 * 3600 - 5 <= _redis(app).ttl(f"verification:password_reset:{token}") <= 48 * 3600

    captured = _captured_template_data(monkeypatch)
    notification_tasks.send_password_reset_email_task.run(sample_user.id, token)
    notification_tasks.send_verification_email_task.run(sample_user.id, "verify-token")
    reset_data, verify_data = captured
    templates = get_email_template_service()
    for language in ("en", "uz", "ru"):
        reset_html = templates.render_template("password_reset", language, reset_data)
        verify_html = templates.render_template("email_verification", language, verify_data)
        assert re.search(r"\b48\b", reset_html) and re.search(r"\b48\b", verify_html), language
        assert not re.search(r"\b24\b", verify_html.split("verify-token")[-1]), language


def test_with_no_saved_value_the_links_live_a_day(app, db, sample_user, emailed_reset_links):
    app.test_client().post(FORGOT_URL, headers=WEB_HEADERS, data=json.dumps({"identifier": sample_user.email}))

    token = emailed_reset_links[-1][1]
    assert 86400 - 5 <= _redis(app).ttl(f"verification:password_reset:{token}") <= 86400
