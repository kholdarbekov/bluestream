"""The admin panel's auto-refreshing reads are not held by the general request limit (owner decision 4, 2026-12-14).

Flask-Limiter's fallback limit (RATELIMIT_DEFAULT, Settings > Security > General request limits; 1000/hour in
production) counts per address, and every admin in one office shares one. At today's refresh speeds the support inbox
alone spends about 990 requests an hour, so once the limit counts exactly in Redis (decision 2) the office's admins
would be refused ordinary pages. The reads the admin UI refetches on a timer (each `usePollInterval(...)` /
`refetchInterval` call site in admin_ui/src) are exempt from that one limit; they still need an admin login, and an
ordinary admin route is still held by it.

Flask-Limiter is off in the suite's app (TestingConfig.RATELIMIT_ENABLED), so one test builds a second app with it on
(memory storage, as production counts in Redis), saves a low general limit through the Settings API and drives a poll
and an ordinary admin list past it over HTTP. The rest read the exemption from the real `business_app.limiter` the way
its per-request check reads it (`limit_manager.exemption_scope`), for each URL the admin UI's service calls, resolved
through the app's own URL map to the endpoint that answers it.
"""

from datetime import UTC, datetime

import pytest
from flask_jwt_extended import create_access_token
from flask_limiter import ExemptionScope

from business_app import create_app, limiter
from business_app import db as _db
from business_app.models.user import User
from business_app.utils.password_security import hash_password
from shared.enums import UserRole, UserStatus, UserType
from shared.settings import store
from tests.app_configs import sqlite_app_config

pytestmark = pytest.mark.integration

# (the path the admin UI's service GETs, the page and the setting that times its refetch)
ADMIN_UI_POLLS = [
    ("/api/v1/admin/support/conversations", "SupportInbox: ADMIN_SUPPORT_INBOX_POLL_SECONDS"),
    ("/api/v1/admin/support/conversations/7/messages", "SupportInbox: ADMIN_SUPPORT_THREAD_POLL_SECONDS"),
    ("/api/v1/admin/support/email/conversations", "SupportInbox: ADMIN_SUPPORT_INBOX_POLL_SECONDS"),
    ("/api/v1/admin/support/email/conversations/7/messages", "SupportInbox: ADMIN_SUPPORT_THREAD_POLL_SECONDS"),
    ("/api/v1/admin/dispatch/snapshot", "Dispatch: ADMIN_DISPATCH_POLL_SECONDS"),
    ("/api/v1/admin/dispatch/routes/7/geometry", "Dispatch: the geometry's retry_after_seconds"),
    ("/api/v1/admin/staff/delivery-persons", "DeliveryMap: ADMIN_DELIVERY_MAP_POLL_SECONDS"),
    ("/api/v1/admin/dashboard", "Dashboard: ADMIN_DASHBOARD_POLL_SECONDS"),
    ("/api/v1/admin/translations/completion", "Translations: ADMIN_TRANSLATION_STATS_POLL_SECONDS"),
    ("/api/v1/admin/marking-code-task/stats", "MarkingCodeOperations: ADMIN_MARKING_CODE_STATS_POLL_SECONDS"),
    ("/api/v1/admin/marking-code-task/runs", "MarkingCodeOperations: ADMIN_MARKING_CODE_RUNS_POLL_SECONDS"),
    ("/api/v1/admin/marking-code-task/pool-status", "MarkingCodeOperations: ADMIN_MARKING_CODE_POOL_POLL_SECONDS"),
    ("/api/v1/admin/sales/order-approvals", "AdminLayout badge: ADMIN_NAV_BADGE_POLL_SECONDS"),
    ("/api/v1/admin/driver-expenses", "AdminLayout badge: ADMIN_NAV_BADGE_POLL_SECONDS"),
    ("/api/v1/admin/van-stock/cases", "AdminLayout badge: ADMIN_NAV_BADGE_POLL_SECONDS"),
    ("/api/v1/admin/reorder-reminders/summary", "AdminLayout badge: ADMIN_NAV_BADGE_POLL_SECONDS"),
    ("/api/v1/admin/shared-place-cases", "AdminLayout badge: ADMIN_NAV_BADGE_POLL_SECONDS"),
]


def _endpoint(app, path, method="GET"):
    adapter = app.url_map.bind("localhost")
    endpoint, _ = adapter.match(path, method=method)
    return endpoint


def _scope(app, endpoint):
    return limiter.limit_manager.exemption_scope(app, endpoint, endpoint.rsplit(".", 1)[0])


@pytest.mark.parametrize("path, polled_by", ADMIN_UI_POLLS, ids=[p for p, _ in ADMIN_UI_POLLS])
def test_every_admin_ui_poll_is_exempt_from_the_general_limit(app, path, polled_by):
    scope = _scope(app, _endpoint(app, path))
    assert scope & ExemptionScope.DEFAULT, f"{path} ({polled_by}) is held by RATELIMIT_DEFAULT"


@pytest.mark.parametrize(
    "path, method",
    [
        ("/api/v1/admin/staff/delivery-persons", "POST"),  # the same path's write: not a poll
        ("/api/v1/admin/support/conversations", "POST"),
        ("/api/v1/admin/users", "GET"),  # an ordinary admin list nobody polls
        ("/api/v1/auth/refresh", "POST"),
    ],
)
def test_other_routes_stay_held_by_the_general_limit(app, path, method):
    assert not _scope(app, _endpoint(app, path, method)) & ExemptionScope.DEFAULT


@pytest.mark.parametrize("path", ["/api/v1/admin/support/conversations", "/api/v1/admin/dispatch/snapshot"])
def test_an_exempt_poll_still_needs_an_admin_login(app, db, path):
    assert app.test_client(use_cookies=False).get(path).status_code == 401


@pytest.fixture
def limited_app(app, monkeypatch):
    """An app with Flask-Limiter on, as production runs it, on an in-memory SQLite of its own. `create_app` re-inits the
    process-wide `limiter` (enabled, memory storage) and registers this app's settings loader: both are put back
    after."""
    saved_limiter = dict(vars(limiter))
    monkeypatch.setattr(store, "_loader", store._loader)
    config = sqlite_app_config(app.config["REDIS_URL"])
    config.RATELIMIT_ENABLED = True
    config.RATELIMIT_STORAGE_URI = "memory://"
    try:
        limited = create_app(config)
        with limited.app_context():
            _db.create_all()
            yield limited
            _db.session.remove()
            _db.drop_all()
    finally:
        vars(limiter).clear()
        vars(limiter).update(saved_limiter)


def _admin_headers(limited):
    user = User(
        email="limit-admin@example.com",
        phone="+998901234598",
        password_hash=hash_password("AdminPassword123!"),
        first_name="Limit",
        last_name="Admin",
        user_type=UserType.STAFF,
        role=UserRole.ADMIN,
        status=UserStatus.ACTIVE,
        is_verified=True,
        created_at=datetime.now(UTC),
    )
    _db.session.add(user)
    _db.session.commit()
    token = create_access_token(identity=str(user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def test_an_office_past_the_general_limit_keeps_its_polls_but_not_other_pages(limited_app):
    headers = _admin_headers(limited_app)
    client = limited_app.test_client(use_cookies=False)
    changes = {"changes": {"RATELIMIT_DEFAULT": "100/hour"}}  # the lowest the page accepts
    saved = client.patch("/api/v1/admin/settings", json=changes, headers=headers)
    assert saved.status_code == 200, saved.get_data(as_text=True)

    def statuses(path):
        return [client.get(path, headers=headers).status_code for _ in range(101)]

    polls = statuses("/api/v1/admin/support/conversations")
    ordinary = statuses("/api/v1/admin/users")

    assert set(polls) == {200}, polls[-3:]
    assert ordinary[:100] == [200] * 100 and ordinary[100] == 429, ordinary[-3:]
