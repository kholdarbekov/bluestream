"""The Settings page's login lifetimes, session cleanup and upload limits (shared/settings/defs/security.py), driven
the way people meet them: the admin saves through PATCH /api/v1/admin/settings, then a sign-in, the password-reset
sign-out, the cleanup task beat runs, or the support inbox's attachment upload obeys the new value. With no saved
value every one of them behaves as before the Settings page.
"""

import io
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from business_app import redis_client
from business_app.models.user import User, UserSession
from business_app.services.session_cleanup_service import SessionCleanupService
from business_app.tasks import session_tasks
from shared.enums import UserRole, UserStatus
from shared.redis_keyspace import RedisKeyspace
from shared.settings import REGISTRY, get_setting
from tests.integration.test_security_settings import _refused, _reset, _save, admin  # noqa: F401  (admin: a fixture)
from tests.integration.test_session_revocation import _reset_password, sign_in
from tests.integration.test_support_admin_outbound import _admin_headers, _conversation, _fake_telegram, _user
from tests.integration.test_web_password_reset_and_change import OLD_PASSWORD, emailed_reset_links  # noqa: F401
pytestmark = pytest.mark.integration


def _lifetime(token):
    claims = jwt.decode(token, options={"verify_signature": False})
    return claims["exp"] - claims["iat"]


# ------------------------------------------------------------------------------------------------- login lifetimes


def test_a_login_gets_the_saved_access_token_life_and_login_lifetime(app, db, admin, sample_user):
    before = sign_in(app, sample_user.email, OLD_PASSWORD)
    # Zero rows: TestingConfig's 1 h access / 2 h login, as before the Settings page.
    assert (_lifetime(before["access_token"]), _lifetime(before["refresh_token"])) == (3600, 7200)
    assert before["expires_in"] == 3600

    _save(app, admin, {"JWT_ACCESS_TOKEN_EXPIRES": 900, "JWT_REFRESH_TOKEN_EXPIRES": 86400})
    after = sign_in(app, sample_user.email, OLD_PASSWORD)

    assert (_lifetime(after["access_token"]), _lifetime(after["refresh_token"])) == (900, 86400)
    assert after["expires_in"] == 900

    _reset(app, admin, ["JWT_ACCESS_TOKEN_EXPIRES", "JWT_REFRESH_TOKEN_EXPIRES"])
    assert _lifetime(sign_in(app, sample_user.email, OLD_PASSWORD)["access_token"]) == 3600


def test_lifetimes_that_contradict_each_other_are_refused(app, db, admin):
    # The login token must outlive the access token it renews (testing: access 3600 s).
    assert "JWT_REFRESH_TOKEN_EXPIRES" in _refused(app, admin, {"JWT_REFRESH_TOKEN_EXPIRES": 3600})
    assert "JWT_ACCESS_TOKEN_EXPIRES" in _refused(app, admin, {"JWT_ACCESS_TOKEN_EXPIRES": 7200})
    # The bots renew before the access token ends: the early renewal must be shorter than its life.
    assert "TOKEN_REFRESH_BUFFER_SECONDS" in _refused(app, admin, {"TOKEN_REFRESH_BUFFER_SECONDS": 3600})
    assert "JWT_ACCESS_TOKEN_EXPIRES" in _refused(
        app, admin, {"JWT_ACCESS_TOKEN_EXPIRES": 600, "TOKEN_REFRESH_BUFFER_SECONDS": 600}
    )
    _save(app, admin, {"TOKEN_REFRESH_BUFFER_SECONDS": 900})
    assert get_setting("TOKEN_REFRESH_BUFFER_SECONDS") == 900


def test_a_password_reset_cutoff_outlives_any_login_after_the_lifetime_is_shortened(
    app, db, admin, sample_user, emailed_reset_links  # noqa: F811
):
    """A login minted before an admin shortened the lifetime keeps its longer exp; the reset's cut-off must
    outlive it, so it lasts the longest lifetime the page allows."""
    _save(app, admin, {"JWT_REFRESH_TOKEN_EXPIRES": 86400})

    _reset_password(app, sample_user, emailed_reset_links)

    ttl = redis_client.ttl(RedisKeyspace.tokens_valid_after(sample_user.id))
    assert REGISTRY["JWT_REFRESH_TOKEN_EXPIRES"].max - 60 <= ttl <= REGISTRY["JWT_REFRESH_TOKEN_EXPIRES"].max


# ------------------------------------------------------------------------------------------------- session cleanup


def _ended_session(db, user, token, expired_days_ago):
    now = datetime.now(timezone.utc)
    db.session.add(UserSession(
        user_id=user.id, session_token=token, expires_at=now - timedelta(days=expired_days_ago), is_active=False,
        ended_at=now - timedelta(days=expired_days_ago),
    ))
    db.session.commit()


def test_the_daily_cleanup_keeps_ended_sign_ins_for_the_saved_number_of_days(app, db, admin, sample_user):
    _ended_session(db, sample_user, "ended-15-days-ago", 15)

    session_tasks.cleanup_expired_sessions_task.run()
    assert UserSession.query.filter_by(session_token="ended-15-days-ago").count() == 1   # zero rows: kept 30 days

    _save(app, admin, {"SESSION_RECORD_RETENTION_DAYS": 10})
    session_tasks.cleanup_expired_sessions_task.run()

    assert UserSession.query.filter_by(session_token="ended-15-days-ago").count() == 0


def test_the_weekly_cleanup_sets_accounts_inactive_and_clears_bot_state_after_the_saved_days(
    app, db, admin, sample_user
):
    now = datetime.now(timezone.utc)
    sample_user.status = "active"
    sample_user.created_at = now - timedelta(days=300)
    sample_user.last_login = now - timedelta(days=200)
    sample_user.bot_state = '{"awaiting_input": "support_message"}'
    sample_user.is_bot_active = False
    sample_user.last_bot_interaction = now - timedelta(days=100)
    db.session.commit()

    session_tasks.cleanup_inactive_users_task.run()
    db.session.expire_all()
    # Zero rows: 365 days without sign-in, 180 days out of the bot — neither reached.
    assert (UserStatus(sample_user.status), sample_user.bot_state is None) == (UserStatus.ACTIVE, False)

    _save(app, admin, {"INACTIVE_USER_AFTER_DAYS": 150, "BOT_STATE_RETENTION_DAYS": 60})
    session_tasks.cleanup_inactive_users_task.run()
    db.session.expire_all()

    assert (UserStatus(sample_user.status), sample_user.bot_state is None) == (UserStatus.INACTIVE, True)


def _accounts_without_a_sign_in_for_400_days():
    """Four staff accounts, one per way to be staff, and one plain customer. Returns their ids by name."""
    long_ago = datetime.now(timezone.utc) - timedelta(days=400)
    accounts = {
        "driver": {"role": UserRole.DELIVERY_DRIVER},
        "operator_by_staff_roles": {"role": UserRole.CUSTOMER, "staff_roles": ["operator"]},
        "admin": {"role": UserRole.ADMIN},
        "manager": {"role": UserRole.MANAGER},
        "customer": {"role": UserRole.CUSTOMER},
    }
    return {
        name: _user(
            email=f"long_away_{name}@example.com", status="active", last_login=long_ago, created_at=long_ago, **fields
        ).id
        for name, fields in accounts.items()
    }


def test_the_weekly_cleanup_never_switches_off_staff(app, db):
    ids = _accounts_without_a_sign_in_for_400_days()

    session_tasks.cleanup_inactive_users_task.run()
    db.session.expire_all()

    assert {name: UserStatus(db.session.get(User, user_id).status) for name, user_id in ids.items()} == {
        "driver": UserStatus.ACTIVE,
        "operator_by_staff_roles": UserStatus.ACTIVE,
        "admin": UserStatus.ACTIVE,
        "manager": UserStatus.ACTIVE,
        "customer": UserStatus.INACTIVE,
    }


def test_the_cleanup_count_leaves_staff_out(app, db):
    _accounts_without_a_sign_in_for_400_days()

    assert SessionCleanupService().get_cleanup_statistics()["users_needing_cleanup"] == 1


def test_the_daily_cleanup_clears_unused_email_verification_tokens_after_the_saved_days(app, db, admin, sample_user):
    sample_user.created_at = datetime.now(timezone.utc) - timedelta(days=4)
    sample_user.email_verified_at = None
    sample_user.email_verification_token = "never-used"
    db.session.commit()

    session_tasks.cleanup_orphaned_data_task.run()
    db.session.expire_all()
    assert sample_user.email_verification_token == "never-used"   # zero rows: 7 days

    _save(app, admin, {"EMAIL_VERIFICATION_TOKEN_RETENTION_DAYS": 3})
    session_tasks.cleanup_orphaned_data_task.run()
    db.session.expire_all()

    assert sample_user.email_verification_token is None


# --------------------------------------------------------------------------------------------------------- uploads


def _attach(app, admin_user, conversation_id, filename, size):
    return app.test_client().post(
        f"/api/v1/admin/support/conversations/{conversation_id}/attachment",
        headers=_admin_headers(admin_user),
        data={"file": (io.BytesIO(b"\xff\xd8\xff" + b"x" * size), filename)},
        content_type="multipart/form-data",
    )


def test_the_support_inbox_accepts_an_upload_up_to_the_saved_largest_upload(app, db, admin, monkeypatch):
    staff = _user(email="upload_admin@example.com", role=UserRole.ADMIN)
    conversation_id = _conversation("upload_customer@example.com")
    _fake_telegram(monkeypatch)
    two_mb = 2 * 1024 * 1024

    assert _attach(app, staff, conversation_id, "photo.jpg", two_mb).status_code == 413   # zero rows: testing's 1 MB

    _save(app, admin, {"MAX_CONTENT_LENGTH": 3 * 1024 * 1024})
    sent = _attach(app, staff, conversation_id, "photo.jpg", two_mb)
    assert sent.status_code == 200, sent.get_data(as_text=True)

    _reset(app, admin, ["MAX_CONTENT_LENGTH"])
    assert _attach(app, staff, conversation_id, "photo.jpg", two_mb).status_code == 413


def test_the_support_inbox_and_the_admin_ui_follow_the_saved_file_types(app, db, admin, monkeypatch):
    staff = _user(email="types_admin@example.com", role=UserRole.ADMIN)
    conversation_id = _conversation("types_customer@example.com")
    _fake_telegram(monkeypatch)
    client = app.test_client(use_cookies=False)

    # Zero rows: the config class's list, published to the admin UI's file picker as well.
    published = client.get("/api/v1/admin/settings/client", headers=admin).get_json()["data"]
    assert published["ALLOWED_EXTENSIONS"] == ["png", "jpg", "jpeg", "gif", "pdf", "doc", "docx"]
    assert _attach(app, staff, conversation_id, "photo.jpg", 10).status_code == 200

    _save(app, admin, {"ALLOWED_EXTENSIONS": ["png", "pdf"]})

    refused = _attach(app, staff, conversation_id, "photo.jpg", 10)
    assert refused.status_code == 400
    assert "Allowed types: pdf, png" in refused.get_data(as_text=True)
    assert _attach(app, staff, conversation_id, "scan.pdf", 10).status_code == 200
    published = client.get("/api/v1/admin/settings/client", headers=admin).get_json()["data"]
    assert published["ALLOWED_EXTENSIONS"] == ["png", "pdf"]


def test_file_types_outside_images_and_documents_or_none_at_all_are_refused(app, db, admin):
    assert "ALLOWED_EXTENSIONS" in _refused(app, admin, {"ALLOWED_EXTENSIONS": ["png", "html"]})
    assert "ALLOWED_EXTENSIONS" in _refused(app, admin, {"ALLOWED_EXTENSIONS": []})
