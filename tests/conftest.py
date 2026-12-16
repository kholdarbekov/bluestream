"""
Test configuration and fixtures for BlueStream test suite
"""
import pytest
import os
import sys
import redis
from datetime import datetime, UTC
from decimal import Decimal
from unittest.mock import Mock, MagicMock
import asyncio
from contextlib import contextmanager
from typing import Dict, Any, Optional
from urllib.parse import urlparse
import requests

# Set required environment variables for testing
os.environ.setdefault('DB_PASSWORD', 'test_password')
os.environ.setdefault('SECRET_KEY', 'test-secret-key-for-testing-32-chars-long')
os.environ.setdefault('JWT_SECRET_KEY', 'test-jwt-secret-key-for-testing')
# Bot↔backend HMAC secrets are now required at startup (no SECRET_KEY/JWT
# fallback — see config validation in telegram_bot/config.py and
# staff_bot/config.py). Tests that import bot modules would fail collection
# without these, so seed distinct test values here. Each is a separate
# trust boundary in production; using different strings in tests guards
# against any accidental cross-domain reuse creeping back in.
os.environ.setdefault('BOT_WEBHOOK_SECRET', 'test-bot-webhook-secret')
os.environ.setdefault('WEBHOOK_SECRET', 'test-staff-webhook-secret')
# Force testing mode even when docker-compose service env defaults to production.
os.environ['FLASK_ENV'] = 'testing'
os.environ['TESTING'] = 'true'

# Hermetic containment (2026-07-08 staff-bot broadcast incident): @shared_task
# resolves through Celery's *current app*. In a pytest process that never
# imports business_app.tasks.celery_app, that is Celery's DEFAULT app, which
# reads CELERY_BROKER_URL straight from the environment — under the docker
# test runner that was .env's live broker (redis DB 0), so test-triggered
# .delay() calls became real tasks: the dev celery_worker executed them
# against the dev DB and the staff bot broadcast "new order" Telegram messages
# to every delivery person, once per test run. Pin every broker and
# outbound-webhook knob to an inert value BEFORE any business_app / bot module
# can snapshot it at import time. Unroutable hosts use RFC 2606 `.invalid` so
# an unmocked call fails fast instead of reaching the live compose services.
os.environ['CELERY_BROKER_URL'] = 'memory://'
os.environ['CELERY_RESULT_BACKEND'] = 'cache+memory://'
os.environ['STAFF_BOT_WEBHOOK_URL'] = 'http://staff-bot-must-be-mocked.invalid'
os.environ['BOT_WEBHOOK_URL'] = 'http://telegram-bot-must-be-mocked.invalid'
os.environ['BUSINESS_APP_URL'] = 'http://api-must-be-mocked.invalid'

# Tests never report to the real Sentry and never post to the real Slack alerts channel (owner rule 2026-11-10).
# The docker test runners pass the real `.env`, whose SENTRY_DSN is the production project, and both bots call
# `sentry_sdk.init` at IMPORT time whenever that variable is set (staff_bot/bot.py, telegram_bot/bot.py): every
# run that imported a bot sent its errors and performance traces to production ("Sentry is attempting to send 2
# pending events"). The runners now blank both with `-e` (the outer layer); a pytest started any other way still
# gets these two. Layer 1: blank both destinations before any module can read them. Blank, not deleted, so a
# dotenv-style loader that never overrides an existing key cannot bring the real value back.
os.environ['SENTRY_DSN'] = ''
os.environ['SLACK_WEBHOOK_URL'] = ''


def _without_sentry_dsn(get_options):
    """Wrap sentry_sdk's client-option builder so the client it configures has no DSN."""

    def get_options_without_dsn(*args, **kwargs):
        options = get_options(*args, **kwargs)
        options['dsn'] = None
        return options

    return get_options_without_dsn


# Layer 2: no Sentry client this process builds can send, whatever DSN it is handed. Every client, whether made
# by `sentry_sdk.init` or by `sentry_sdk.Client(...)` directly, takes its options from
# `sentry_sdk.client.get_options` (sentry-sdk 2.x). With no DSN, the client builds no transport, so nothing leaves
# the process: not a DSN passed explicitly, positionally, or read back from an environment a test monkeypatched.
# A test that patches `sentry_sdk.init` itself replaces the whole call, which is equally inert. If an upgrade
# renames the seam, fail here instead of letting the guard lapse in silence.
import sentry_sdk.client as _sentry_client  # noqa: E402

if not callable(getattr(_sentry_client, 'get_options', None)):
    raise RuntimeError(
        "tests/conftest.py: sentry_sdk.client.get_options is gone (sentry-sdk upgrade?); "
        "move the no-DSN guard to the new seam so tests still cannot report to Sentry"
    )
_sentry_client.get_options = _without_sentry_dsn(_sentry_client.get_options)


def _force_nonzero_redis_db(url: str) -> str:
    """Rewrite a redis URL so it can never point at DB 0 (the live broker).

    The autouse ``reset_redis_state`` fixture calls ``flushdb()`` on whatever
    ``REDIS_URL`` resolves to; ``.env``'s value is the compose stack's DB 0,
    so a pytest run without the runner script's DB-15 override would wipe the
    live Celery broker and app cache. URLs without an explicit DB segment, or
    with DB 0, are forced to DB 15.
    """
    scheme_split = url.split('://', 1)
    if len(scheme_split) != 2:
        return url
    scheme, rest = scheme_split
    host_part, sep, db = rest.rpartition('/')
    if sep and db.isdigit() and int(db) != 0:
        return url
    if not sep:
        host_part = rest
    return f"{scheme}://{host_part}/15"


def _per_worker_redis_url(base_url: str) -> str:
    """Allocate a unique Redis DB per pytest-xdist worker (TST-006).

    With ``-n auto``, multiple workers run in parallel against the same Redis
    instance. The autouse ``reset_redis_state`` fixture calls ``flushdb()``,
    which would wipe other workers' setup state if every worker shared one DB.
    Map ``gwN`` to ``DB (15 - N mod 15)`` so workers stay isolated within
    Redis's default 16-DB range. DBs 0-2 belong to the live compose stack
    (app + broker, telegram_bot, staff_bot), so at most 12 workers are safe —
    scripts/backend-test-workers.sh caps the runner's worker count there. Falls back to ``base_url`` for
    the master process or unrecognised worker names.
    """
    worker = os.environ.get('PYTEST_XDIST_WORKER', 'master')
    if not worker.startswith('gw'):
        return base_url
    try:
        worker_num = int(worker[2:])
    except ValueError:
        return base_url
    db_index = 15 - (worker_num % 15)
    scheme_split = base_url.split('://', 1)
    if len(scheme_split) != 2:
        return base_url
    scheme, rest = scheme_split
    host_part = rest.rsplit('/', 1)[0] if '/' in rest else rest
    return f"{scheme}://{host_part}/{db_index}"


# Applied to the ENVIRONMENT, not only to `app.config`, and before business_app
# is imported below.
#
# `business_app/__init__.py` builds its module-level `redis_client` at import
# time straight from `os.environ['REDIS_URL']`, and that client — not
# `app.config['REDIS_URL']` — is what application code actually reads and
# writes (the dispatch geometry cache, rate limiters, counters). Mapping only
# the config left the two pointing at different databases: every worker's app
# wrote to the shared DB 15 while `reset_redis_state` dutifully flushed a
# per-worker DB that nothing used. Cached values therefore survived across
# tests AND leaked between concurrently running workers, which is exactly the
# cross-test contamination TST-006 exists to prevent — it surfaced as
# order-dependent failures in the dispatch geometry tests, where one test's
# cached provider response was served to another.
os.environ['REDIS_URL'] = _per_worker_redis_url(
    _force_nonzero_redis_db(os.environ.get('REDIS_URL', 'redis://redis:6379/15'))
)

# Add project root to Python path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from business_app import create_app
from business_app.models.user import User
from business_app.models.product import Product, ProductCategory
from business_app.models.order import Order
from business_app.models.payment import Payment
from business_app.models.delivery import DeliveryPerson
from shared.enums import UserRole, UserStatus, UserType, OrderStatus, PaymentStatus, PaymentMethod
from business_app.utils.password_security import hash_password
from tests.app_configs import sqlite_app_config


@pytest.fixture(scope='session')
def app():
    """Create Flask app for testing"""
    base_redis_url = os.environ.get('REDIS_URL', 'redis://redis:6379/15')
    app = create_app(sqlite_app_config(_per_worker_redis_url(base_redis_url)))

    with app.app_context():
        yield app


# Every client handed out by the session-scoped `client` fixture, so the
# autouse `reset_test_client_cookies` fixture below can empty their shared
# cookie jars between tests without taking a fixture dependency (which would
# force `app` to be built — and blow up with ScopeMismatch in the files that
# override `app` as function-scoped).
_SHARED_TEST_CLIENTS = []


@pytest.fixture
def signed_bot_post(app, client):
    """POST to a bot-only route the way the customer bot does.

    Serialises compact JSON (the same bytes are signed and sent) and signs it
    with the production helper, under the header ``verify_webhook_signature``
    reads. Pass ``signature=`` to send a different value (e.g. a wrong one).
    """
    import json

    from business_app.utils.bot_webhook import _get_webhook_signature

    def _post(path, payload, signature=None):
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if signature is None:
            signature = _get_webhook_signature(body, app.config["BOT_WEBHOOK_SECRET"])
        return client.post(
            path,
            data=body,
            headers={"Content-Type": "application/json", "X-Bot-Webhook-Signature": signature},
        )

    return _post


@pytest.fixture(scope='session')
def client(app):
    """Create test client"""
    test_client = app.test_client()
    _SHARED_TEST_CLIENTS.append(test_client)
    return test_client


@pytest.fixture(scope='session')
def runner(app):
    """Create test CLI runner"""
    return app.test_cli_runner()


@pytest.fixture(scope='function')
def db(app):
    """Create database tables for each test"""
    from business_app import db as _db

    with app.app_context():
        _db.create_all()
        yield _db
        _db.session.remove()
        _db.drop_all()


class _QueryCounter:
    """Context manager returned by the `count_queries` fixture.

    Usage:
        def test_admin_orders_no_n_plus_one(client, count_queries, ...):
            with count_queries() as counter:
                client.get('/api/admin/orders?page=1&per_page=50')
            assert counter.count <= 15  # N+1 guard (ARCH-009)
    """

    def __init__(self):
        self.count = 0
        self.statements: list = []
        self._engine = None
        self._listener = None

    def _on_execute(self, conn, cursor, statement, parameters, context, executemany):
        self.count += 1
        self.statements.append(statement)

    def __enter__(self):
        from sqlalchemy import event
        from business_app import db as _db

        self._engine = _db.engine
        self._listener = self._on_execute
        event.listen(self._engine, 'before_cursor_execute', self._listener)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        from sqlalchemy import event

        if self._engine is not None and self._listener is not None:
            event.remove(self._engine, 'before_cursor_execute', self._listener)
        return False


@pytest.fixture
def count_queries():
    """Factory that yields a SQL query counter (ARCH-009 N+1 regression guard)."""
    return _QueryCounter


@pytest.fixture(autouse=True)
def reset_redis_state(app):
    """Keep Redis-backed counters/sessions isolated between tests.

    TST-005: flush is the **pre-test invariant** — every test starts against
    an empty DB regardless of what the previous test left behind. The
    post-yield flush is belt-and-suspenders for the next test if this one
    crashed mid-fixture. Ordering must not matter.
    """
    redis_url = app.config.get('REDIS_URL')

    def _safe_flush():
        try:
            redis.from_url(redis_url).flushdb()
        except Exception:
            # Tests should continue even if Redis is unavailable.
            pass

    _safe_flush()
    yield
    _safe_flush()


@pytest.fixture(autouse=True)
def reset_settings_snapshot():
    """No test inherits another's admin setting overrides (spec 2026-12-13 §3).

    The settings store keeps a process-wide snapshot of the `app_settings` rows for 10 s and keeps the last good one
    when a read fails, so a row a previous test wrote would otherwise keep answering. Also forgets that the "no table"
    INFO line was logged (a test without the `db` fixture has no table). Takes no fixture argument, like
    `reset_test_client_cookies`.
    """
    from shared.settings.store import reset_snapshot

    reset_snapshot()
    yield
    reset_snapshot()


@pytest.fixture(autouse=True)
def reset_test_client_cookies():
    """Keep the SESSION-scoped test client's cookie jar isolated between tests.

    `client` is `scope='session'`, so ONE werkzeug cookie jar is shared by
    every test on the worker. Any request to a `frontend.*` page makes the app
    persist the resolved language into the Flask session cookie
    (`business_app/__init__.py`: `session['language'] = lang`), and that cookie
    then outranks the JWT user's `preferred_language` in the `before_request`
    language chain (Session is priority 2, User DB preference is priority 3)
    for EVERY later request on the worker.

    One `client.get('/loyalty-guide?lang=ru')` therefore rendered every
    subsequent API response in Russian whatever the caller's language — a
    cross-FILE failure that only appears when xdist happens to schedule the two
    files onto the same worker (2026-09-14: 7 failures in
    tests/integration/test_place_i18n_render_e2e.py). JWT/auth cookies leak the
    same way, and `test_coverage_page.py` / `test_dual_sku_schema.py` already
    carry per-file function-scoped `client` overrides to dodge this.

    Same contract as `reset_redis_state`: clearing is the **pre-test
    invariant** — every test starts with an empty jar regardless of what the
    previous test left behind — and the post-yield clear is belt-and-suspenders
    for the next test if this one crashed mid-fixture. Ordering must not
    matter. Deliberately takes NO fixture argument: requesting `client` here
    would force the session-scoped `app` to be built for every test and raise
    ScopeMismatch in files that override `app` as function-scoped.
    """

    def _clear():
        for test_client in _SHARED_TEST_CLIENTS:
            # werkzeug >= 2.3 stores cookies in `_cookies`; older releases used
            # `cookie_jar`. Support both so a dependency bump cannot silently
            # restore the leak.
            jar = getattr(test_client, "_cookies", None)
            if jar is None:
                jar = getattr(test_client, "cookie_jar", None)
            if jar is not None:
                jar.clear()

    _clear()
    yield
    _clear()


@contextmanager
def celery_default_app_current():
    """Make Celery's default app current on this thread for the block, then put back the app that was current.

    Uses Celery's own calls: `celery._state.get_current_app()` (which also creates the default app on first use, the
    one the hermetic block above points at `memory://`) and `Celery.set_current()`.
    """
    from celery import _state as celery_state

    previous = celery_state.get_current_app()
    celery_state.default_app.set_current()
    try:
        yield
    finally:
        previous.set_current()


@pytest.fixture(autouse=True)
def celery_default_app_is_current():
    """Every test starts with Celery's DEFAULT app as the main thread's current app, whatever ran before it.

    Celery keeps its current app per thread (`celery._state._tls`). Importing `business_app.tasks.celery_app` builds
    the business app (`celery = make_celery()`), and `Celery.__init__` makes it current on the importing thread.
    Several unit modules import it with `create_app` patched to the session SQLite `app` (e.g. the module-scoped
    `celery_app_module` in tests/unit/test_order_tasks_abandoned.py), so for the rest of that xdist worker every
    `@shared_task` a test called directly on the main thread resolved through its Proxy to the business app's task.
    That task's `ContextTask.__call__` (business_app/tasks/celery_app.py) wraps the call in `with app.app_context()`:
    Flask-SQLAlchemy scopes its session to the app context, so the task body ran in a session of its own, which the
    context's teardown then removed. What the task handed back was detached, or the task ran against another app's
    database. In a worker that never imported the module, the same call was a plain function call on the default
    app. So a test's result depended on which modules ran before it in its worker. It bit three tests:
    - tests/integration/test_click_payment_deadline.py::TestTheSweepDecidesOnLockedRows::
      test_a_click_payment_that_lands_while_the_sweep_cancels_waits_and_is_refused and
      test_a_click_payment_that_completed_before_the_sweep_locked_the_order_keeps_it (the sweep ran on the dropped
      SQLite tables instead of `pg_app`'s Postgres);
    - tests/integration/test_order_skip_cancel_decline.py::
      test_a_skipped_date_the_missed_runs_pass_is_not_reported_as_passed (DetachedInstanceError on the
      SubscriptionLog the billing run handed to `subscription_notices.deliver`).

    The previous current app is put back after the test. A test that needs the business Celery app (beat schedule,
    routing, `ContextTask` itself) uses the `celery` object from `business_app.tasks.celery_app` directly, never
    "current". The default app is not made eager, and its broker stays the hermetic `memory://`. Pinned by
    tests/unit/test_celery_current_app_isolation.py. Takes no fixture argument, like `reset_test_client_cookies`.
    """
    with celery_default_app_current():
        yield


@pytest.fixture(autouse=True)
def block_external_side_effects(celery_default_app_is_current, monkeypatch):
    """
    Prevent any real-world side effects during tests.

    Guards against:
    - Outbound HTTP requests (email/SMS/telegram providers), through `requests` or httpx
    - Celery task queue publishing via `.delay()`/`.apply_async()`
    - Real notification delivery paths

    Asks for `celery_default_app_is_current` before `monkeypatch`, so `monkeypatch` is undone while the default app is
    still current. A `@shared_task` is a Proxy onto the CURRENT app's task: undone after the previous app was put back,
    a fake set on `task.delay` stayed on the default app's task for every later test in the worker. Pinned by
    tests/unit/test_celery_current_app_isolation.py.
    """
    import httpx
    from celery.app.task import Task
    from business_app.services.notification_service import NotificationService

    def _blocked_http_request(_self, method, url, *args, **kwargs):
        parsed = urlparse(str(url))
        host = (parsed.hostname or "").lower()
        raise RuntimeError(
            f"Outbound HTTP blocked during tests: {method} {url} (host={host or 'unknown'})"
        )

    # httpx (eskiz_sms, both bots' API clients, PTB) is refused at its network transport, below the client, so a
    # client built on httpx.MockTransport (how tests stand in for a server) still answers.
    def _blocked_httpx_request(_self, request):
        _blocked_http_request(None, request.method, request.url)

    async def _blocked_httpx_async_request(_self, request):
        _blocked_http_request(None, request.method, request.url)

    def _mock_async_publish(_self, *args, **kwargs):
        result = Mock()
        result.id = "mock-task-id"
        result.status = "MOCKED"
        return result

    # Signature MUST mirror NotificationService.send_notification exactly. It had
    # drifted (no template_override / campaign_id) while three production callers
    # -- campaign sends, driver reconciliation, staff alerts -- pass them, so every
    # one of those raised TypeError inside the service's per-channel try/except and
    # was silently swallowed under test.
    def _mock_send_notification(_self, user_id, notification_type, channels=None,
                                template_data=None, priority='normal',
                                template_override=None, campaign_id=None,
                                email_headers=None, language=None):
        if channels:
            response = {}
            for channel in channels:
                channel_name = channel.value if hasattr(channel, 'value') else str(channel)
                response[channel_name] = {'success': True, 'mocked': True}
            return response
        return {'mocked': {'success': True, 'mocked': True}}

    def _mock_send_sms_to_phone(_self, phone, notification_type, template_key,
                                template_data, language='uz'):
        return {
            'success': True,
            'mocked': True,
            'phone': phone,
            'template_key': template_key,
            'language': language
        }

    monkeypatch.setattr(requests.sessions.Session, 'request', _blocked_http_request, raising=True)
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', _blocked_httpx_request, raising=True)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', _blocked_httpx_async_request, raising=True)
    monkeypatch.setattr(Task, 'delay', _mock_async_publish, raising=True)
    monkeypatch.setattr(Task, 'apply_async', _mock_async_publish, raising=True)
    monkeypatch.setattr(NotificationService, 'send_notification', _mock_send_notification, raising=True)
    monkeypatch.setattr(NotificationService, 'send_sms_to_phone', _mock_send_sms_to_phone, raising=True)


@pytest.fixture(autouse=True)
def no_eta_recompute_publish(request, monkeypatch):
    """No test publishes a real recompute of the capacity-aware ETA plan (honest-ETA Phase 2, R15).

    `_publish_recompute` (business_app/utils/eta_recompute_dispatch.py) is the ONE place a recompute is published,
    and a commit that touches the plan's inputs reaches it through the after-commit drain whenever the kill switch
    ETA_SHADOW_ENGINE_ENABLED is on. For every test it is a no-op instead: the call is checked against the real seam's
    signature, so a caller that drifts from it still fails, and is then dropped.

    Two ways back to a publish:
    - a test that records what is published binds its own recorder to the seam (`recompute_requests` in
      tests/integration/eta_plan_builders.py); its monkeypatch comes after this autouse one, so it wins;
    - a test that drives the real seam down to `Task.apply_async` carries `@pytest.mark.real_eta_publish`, and this
      fixture leaves the seam alone (`Task.apply_async` stays blocked by `block_external_side_effects` unless the test
      records it itself).
    """
    if request.node.get_closest_marker("real_eta_publish") is not None:
        return
    import inspect

    from business_app.utils import eta_recompute_dispatch

    signature = inspect.signature(eta_recompute_dispatch._publish_recompute)

    def _no_publish(*args, **kwargs):
        signature.bind(*args, **kwargs)  # TypeError on a call the real seam would refuse

    monkeypatch.setattr(eta_recompute_dispatch, '_publish_recompute', _no_publish)


# The values the honest-ETA spec's worked numbers are stated in (spec 2026-11-03 §4.8 S2): the S2 promise "by tap +
# off-road minutes + headroom x Google's drive time" and the headroom it learns. `spec_tunables` pins them per test so a
# deployed override cannot move them; tests/unit/test_delivery_eta_service.py pins the shipped defaults against these.
SPEC_TUNABLES = {
    "ETA_POSITION_MAX_AGE_SECONDS": 600,
    "ETA_OFF_ROAD_MINUTES": 5,
    "ETA_HEADROOM_SEED": 1.3,
    "ETA_HEADROOM_MIN_LEGS": 30,
    "ETA_HEADROOM_PRIOR_LEGS": 20,
    "ETA_STALE_DOOR_ALLOWANCE_MINUTES": 30,
    "ETA_STALE_DEPOT_ALLOWANCE_MINUTES": 20,
}


@pytest.fixture
def spec_tunables(app, monkeypatch):
    """The ETA tunables at the spec's values (`SPEC_TUNABLES`) for one test."""
    for name, value in SPEC_TUNABLES.items():
        monkeypatch.setitem(app.config, name, value)


@pytest.fixture
def mock_redis():
    """Mock Redis client"""
    mock = MagicMock()
    mock.get.return_value = None
    mock.set.return_value = True
    mock.setex.return_value = True
    mock.incr.return_value = 1
    mock.expire.return_value = True
    mock.delete.return_value = 1
    mock.ttl.return_value = 300
    mock.exists.return_value = 0
    return mock


@pytest.fixture
def sample_user(db):
    """Create a sample user for testing"""
    user = User(
        email='test@example.com',
        phone='+998901234567',
        password_hash=hash_password('TestPassword123!'),
        password_set_at=datetime.now(UTC),  # a website customer: the password is one they chose
        first_name='Test',
        last_name='User',
        user_type=UserType.INDIVIDUAL,
        role=UserRole.CUSTOMER,
        is_verified=True,
        created_at=datetime.now(UTC)
    )
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def user_address(db, sample_user):
    """A delivery address inside the Tashkent polygon, owned by sample_user."""
    from business_app.models.user import UserAddress

    address = UserAddress(
        user_id=sample_user.id,
        full_address="1 Test St, Tashkent",
        street_address="1 Test St",
        city="Tashkent",
        latitude=41.3111,
        longitude=69.2797,
        is_default=True,
    )
    db.session.add(address)
    db.session.commit()
    return address


@pytest.fixture
def second_sample_user(db):
    """A second individual customer — the coworker in the place-group scenarios.

    The phone deliberately avoids '+998901234568', which `admin_user` already
    owns: `users.phone` is UNIQUE, so any test combining `place` (which pulls
    this fixture in) with `admin_auth_headers` would otherwise die at setup
    with an IntegrityError before reaching its assertions.
    """
    from business_app.models.user import User
    from shared.enums import UserRole, UserType
    from business_app.utils.password_security import hash_password

    user = User(
        email='coworker@example.com',
        phone='+998901234570',
        password_hash=hash_password('TestPassword123!'),
        password_set_at=datetime.now(UTC),  # a website customer: the password is one they chose
        first_name='Co',
        last_name='Worker',
        user_type=UserType.INDIVIDUAL,
        role=UserRole.CUSTOMER,
        is_verified=True,
    )
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def place(db, sample_user, second_sample_user):
    """Two coworkers' 'work' addresses grouped as ONE physical place.

    This is the spec's scenario: address_group "office" holding two members
    whose bottles are one pool, not a 6/1 split.
    """
    from business_app.models.customer_link import AddressGroup
    from business_app.models.user import UserAddress

    group = AddressGroup(label="office")
    db.session.add(group)
    db.session.flush()
    a1 = UserAddress(user_id=sample_user.id, title="work", address_group_id=group.id,
                     full_address="1 Office St, Tashkent", street_address="1 Office St",
                     city="Tashkent", latitude=41.2746, longitude=69.2061)
    a2 = UserAddress(user_id=second_sample_user.id, title="work", address_group_id=group.id,
                     full_address="1 Office St, Tashkent", street_address="1 Office St",
                     city="Tashkent", latitude=41.2745, longitude=69.2062)
    db.session.add_all([a1, a2])
    db.session.commit()
    return {"group": group, "a1": a1, "a2": a2}


@pytest.fixture
def seeded_orders_for_map(db, sample_user, second_sample_user):
    """One DELIVERED order per map user.

    `customer_map_service` INNER-joins its `last_order` subquery, so a customer
    who has never placed a non-cancelled order produces no pin at all — without
    this fixture a map assertion silently has nothing to assert against.
    """
    from business_app.models.order import Order
    from shared.enums import OrderStatus

    orders = []
    for user in (sample_user, second_sample_user):
        order = Order(
            user_id=user.id,
            status=OrderStatus.DELIVERED,
            total_amount=Decimal("50000.00"),
        )
        db.session.add(order)
        orders.append(order)
    db.session.commit()
    return orders


@pytest.fixture
def admin_user(db):
    """Create an admin user for testing"""
    user = User(
        email='admin@example.com',
        phone='+998901234568',
        password_hash=hash_password('AdminPassword123!'),
        first_name='Admin',
        last_name='User',
        user_type=UserType.STAFF,
        role=UserRole.ADMIN,
        is_verified=True,
        created_at=datetime.now(UTC)
    )
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def delivery_driver(db):
    """Create a delivery driver for testing"""
    user = User(
        email='driver@example.com',
        phone='+998901234569',
        password_hash=hash_password('DriverPassword123!'),
        first_name='Delivery',
        last_name='Driver',
        user_type=UserType.STAFF,
        role=UserRole.DELIVERY_DRIVER,
        is_verified=True,
        created_at=datetime.now(UTC)
    )
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def second_delivery_driver(db):
    """A second, independent delivery driver for tests that move a stop
    between two drivers. Includes a matching active DeliveryPerson row so
    it can stand in for a real assignment target, unlike the bare-User
    `delivery_driver` fixture.

    The phone deliberately avoids '+998901234570', which `second_sample_user`
    already owns: `users.phone` is UNIQUE, so any test combining both fixtures
    would otherwise die at setup with an IntegrityError before reaching its
    assertions (the same hazard `second_sample_user`'s own docstring documents).
    """
    user = User(
        email='driver2@example.com',
        phone='+998901234572',
        password_hash=hash_password('DriverPassword123!'),
        first_name='Second',
        last_name='Driver',
        user_type=UserType.STAFF,
        role=UserRole.DELIVERY_DRIVER,
        is_verified=True,
        created_at=datetime.now(UTC)
    )
    db.session.add(user)
    db.session.flush()
    person = DeliveryPerson(
        user_id=user.id,
        full_name="Second Driver",
        phone="+998901234572",
        is_active=True,
        is_available=True,
    )
    db.session.add(person)
    db.session.commit()
    return user


@pytest.fixture
def driver_with_location(db, delivery_driver):
    """`delivery_driver` with a fresh, real DeliveryPerson.current_location —
    the hard precondition RouteOptimizationService.optimize_for_driver needs
    before it will produce a sequence. Shared by route-optimization unit
    tests and the staff-API integration tests that exercise the same driver.
    """
    person = DeliveryPerson.query.filter_by(user_id=delivery_driver.id).first()
    if person is None:
        person = DeliveryPerson(
            user_id=delivery_driver.id,
            full_name="Route Driver",
            phone="+998901112233",
            is_active=True,
            is_available=True,
        )
        db.session.add(person)
    person.current_location_lat = 41.30
    person.current_location_lng = 69.24
    person.last_location_update = datetime.now(UTC)
    db.session.commit()
    return delivery_driver


@pytest.fixture
def loaded_today(app, db, monkeypatch):
    """`loaded_today(driver_id)`: the driver loaded bottles earlier in today's plan day, as every driver on the job has.

    A route starts where the ETA plan's car stands (`supply.leg_start_for_driver`, route-engine audit D2), and a car
    that has not loaded today goes to the depot first, whatever position it shares. So a test that means "the route
    starts from the driver" needs a driver who has loaded. The load is two hours ago, or at the plan day's 05:00 start
    if that is later, and the loading allowance is 0, so a load in the day's first minutes is never "still loading":
    nothing here depends on the wall clock. No depot stamp: the driver keeps the position the test gave them.
    """
    from datetime import timedelta

    from business_app.models.bottle import DriverBottleSession
    from business_app.utils.local_windows import work_day_bounds, work_day_of
    from shared.enums import DriverBottleSessionStatus

    monkeypatch.setitem(app.config, "ETA_LOADING_ALLOWANCE_MINUTES", 0)

    def load(driver_id: int) -> DriverBottleSession:
        now = datetime.now(UTC)
        session = DriverBottleSession(
            driver_user_id=driver_id,
            bottles_loaded=20,
            status=DriverBottleSessionStatus.OPEN,
            loaded_by_user_id=driver_id,
            started_at=max(work_day_bounds(work_day_of(now))[0], now - timedelta(hours=2)),
        )
        db.session.add(session)
        db.session.commit()
        return session

    return load


@pytest.fixture
def working_driver(driver_with_location, loaded_today):
    """`driver_with_location`, on the job: loaded today, so its routes start from its fresh position."""
    loaded_today(driver_with_location.id)
    return driver_with_location


@pytest.fixture
def sample_category(db):
    """Create a sample product category for testing."""
    category = ProductCategory(
        name='Water',
        description='Water products',
        is_active=True
    )
    db.session.add(category)
    db.session.commit()
    return category


@pytest.fixture
def sample_product(db, sample_category):
    """Create a sample product for testing"""
    product = Product(
        name='Pure Water 19L',
        description='Premium pure water in 19L bottle',
        category_id=sample_category.id,
        size='19L',
        volume=19.0,
        volume_unit='L',
        base_price=Decimal('15000.00'),
        stock_quantity=100,
        min_stock_level=10,
        max_stock_level=500,
        is_active=True,
        created_at=datetime.now(UTC)
    )
    db.session.add(product)
    db.session.commit()
    return product


@pytest.fixture
def sample_order(db, sample_user, sample_product):
    """Create a sample order for testing"""
    order = Order(
        user_id=sample_user.id,
        order_number='ORD-TEST-001',
        status=OrderStatus.PENDING,
        subtotal=Decimal('15000.00'),
        delivery_fee=Decimal('3000.00'),
        discount_amount=Decimal('0.00'),
        loyalty_discount=Decimal('0.00'),
        total_amount=Decimal('18000.00'),
        delivery_notes='Test order',
        created_at=datetime.now(UTC)
    )
    db.session.add(order)
    db.session.commit()
    return order


@pytest.fixture
def sample_payment(db, sample_order):
    """Create a sample payment for testing"""
    payment = Payment(
        order_id=sample_order.id,
        user_id=sample_order.user_id,
        payment_method=PaymentMethod.CARD,
        amount=sample_order.total_amount,
        currency='UZS',
        status=PaymentStatus.PENDING,
        payment_id='test_payment_123',
        provider_transaction_id='test_tx_456',
        created_at=datetime.now(UTC)
    )
    db.session.add(payment)
    db.session.commit()
    return payment


@pytest.fixture
def auth_token(app, sample_user):
    """Create a valid JWT access token for a regular user."""
    from flask_jwt_extended import create_access_token

    with app.app_context():
        return create_access_token(identity=str(sample_user.id))


@pytest.fixture
def admin_token(app, admin_user):
    """Create a valid JWT access token for an admin user."""
    from flask_jwt_extended import create_access_token

    with app.app_context():
        return create_access_token(identity=str(admin_user.id))


@pytest.fixture
def auth_headers(auth_token):
    """Create authentication headers for API testing"""
    return {
        'Authorization': f'Bearer {auth_token}',
        'Content-Type': 'application/json'
    }


@pytest.fixture
def admin_auth_headers(admin_token):
    """Create admin authentication headers for API testing"""
    return {
        'Authorization': f'Bearer {admin_token}',
        'Content-Type': 'application/json'
    }


@pytest.fixture
def admin_claim_headers(app, admin_user, db):
    """Headers for routes behind ``manager_or_higher_required``, which reads the role
    CLAIM and cross-checks the DB row — the plain ``admin_auth_headers`` are a 403 there."""
    from flask_jwt_extended import create_access_token

    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


@pytest.fixture
def manager_user(db):
    """A MANAGER. Phone +998901239002 sits outside the conftest sequence (568-577) and the
    sales modules' 573-576; the reschedule tests, where this fixture started, took it first."""
    user = User(
        email='sales-manager@example.com',
        phone='+998901239002',
        password_hash=hash_password('ManagerPassword123!'),
        first_name='Malika',
        last_name='Menejer',
        user_type=UserType.STAFF,
        role=UserRole.MANAGER,
        is_verified=True,
        created_at=datetime.now(UTC),
    )
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def manager_claim_headers(app, manager_user):
    """A MANAGER's headers for routes that read the role CLAIM and cross-check the DB row
    (`manager_or_higher_required`, `super_admin_required`, `validate_admin_action`)."""
    from flask_jwt_extended import create_access_token

    with app.app_context():
        token = create_access_token(identity=str(manager_user.id), additional_claims={"role": "manager"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


@pytest.fixture
def operator_user(db):
    """Create an operator user for testing.

    Phone +998901234571 fills the one gap left in the admin/driver phone
    sequence (568 admin_user, 569 delivery_driver, 570 second_sample_user,
    572 second_delivery_driver/driver2's DeliveryPerson) — `users.phone` is
    UNIQUE, so reusing any of those would fail fixture setup with an
    IntegrityError before a test combining this with them ever reached its
    assertions.
    """
    user = User(
        email='operator@example.com',
        phone='+998901234571',
        password_hash=hash_password('OperatorPassword123!'),
        first_name='Operator',
        last_name='User',
        user_type=UserType.STAFF,
        role=UserRole.OPERATOR,
        is_verified=True,
        created_at=datetime.now(UTC)
    )
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def operator_token(app, operator_user):
    """Create a valid JWT access token for an operator user."""
    from flask_jwt_extended import create_access_token

    with app.app_context():
        return create_access_token(identity=str(operator_user.id))


@pytest.fixture
def operator_auth_headers(operator_token):
    """Create operator authentication headers for API testing"""
    return {
        'Authorization': f'Bearer {operator_token}',
        'Content-Type': 'application/json'
    }


@pytest.fixture
def driver_token(app, delivery_driver):
    """Create a valid JWT access token for a delivery-driver user."""
    from flask_jwt_extended import create_access_token

    with app.app_context():
        return create_access_token(identity=str(delivery_driver.id))


@pytest.fixture
def driver_auth_headers(driver_token):
    """Create delivery-driver authentication headers for API testing"""
    return {
        'Authorization': f'Bearer {driver_token}',
        'Content-Type': 'application/json'
    }


@pytest.fixture
def sales_agent_user(db):
    """A sales agent with an active profile. Phone +998901234577 follows the fixture
    phone sequence (573-576 are used by the sales test modules)."""
    from business_app.models.sales import SalesAgentProfile

    user = User(
        phone='+998901234577',
        password_hash=hash_password('AgentPassword123!'),
        first_name='Sardor',
        last_name='Agent',
        user_type=UserType.STAFF,
        role=UserRole.SALES_AGENT,
        is_verified=True,
        created_at=datetime.now(UTC),
    )
    user.staff_roles = ['sales_agent']
    db.session.add(user)
    db.session.flush()
    db.session.add(SalesAgentProfile(user_id=user.id, districts=['chilanzar']))
    db.session.commit()
    return user


@pytest.fixture
def sales_agent_token(app, sales_agent_user):
    """Create a valid JWT access token for a sales-agent user."""
    from flask_jwt_extended import create_access_token

    with app.app_context():
        return create_access_token(identity=str(sales_agent_user.id))


@pytest.fixture
def sales_agent_auth_headers(sales_agent_token):
    """Create sales-agent authentication headers for API testing"""
    return {'Authorization': f'Bearer {sales_agent_token}', 'Content-Type': 'application/json'}


# Mock services for testing
@pytest.fixture
def mock_payment_service():
    """Mock payment service"""
    mock = MagicMock()
    mock.process_payment.return_value = {
        'success': True,
        'payment_id': 'test_payment_123',
        'transaction_id': 'test_tx_456',
        'status': 'completed'
    }
    return mock


@pytest.fixture
def mock_inventory_service():
    """Mock inventory service"""
    mock = MagicMock()
    mock.check_availability.return_value = True
    mock.reserve_stock.return_value = True
    mock.release_stock.return_value = True
    mock.update_stock.return_value = True
    return mock


@pytest.fixture
def mock_delivery_service():
    """Mock delivery service"""
    mock = MagicMock()
    mock.calculate_delivery_fee.return_value = Decimal('3000.00')
    mock.estimate_delivery_time.return_value = '2 hours'
    return mock


@pytest.fixture
def mock_notification_service():
    """Mock notification service"""
    mock = MagicMock()
    mock.send_notification.return_value = True
    mock.send_email.return_value = True
    mock.send_sms.return_value = True
    return mock


# Test data fixtures
@pytest.fixture
def valid_order_data():
    """Valid order data for testing"""
    return {
        'items': [
            {
                'product_id': 1,
                'quantity': 2,
                'unit_price': '15000.00'
            }
        ],
        'delivery_address': {
            'address_line1': '123 Test Street',
            'city': 'Tashkent',
            'latitude': 41.2995,
            'longitude': 69.2401
        },
        'delivery_time_slot_id': 1,
        'notes': 'Test order notes',
        'payment_method': 'card'
    }


@pytest.fixture
def valid_payment_data():
    """Valid payment data for testing"""
    return {
        'amount': '18000.00',
        'currency': 'UZS',
        'payment_method': 'card',
        'card_token': 'test_card_token_123',
        'return_url': 'https://example.com/payment/return',
        'callback_url': 'https://example.com/payment/callback'
    }


@pytest.fixture
def valid_user_data():
    """Valid user registration data for testing"""
    return {
        'email': 'newuser@example.com',
        'phone': '+998901234570',
        'password': 'SecureP@ssw0rd123',
        'first_name': 'New',
        'last_name': 'User',
        'language': 'en'
    }


# Security testing fixtures
@pytest.fixture
def malicious_payloads():
    """Common malicious payloads for security testing"""
    return {
        'sql_injection': [
            "'; DROP TABLE users; --",
            "1' OR '1'='1",
            "admin'--",
            "' UNION SELECT * FROM users--"
        ],
        'xss': [
            "<script>alert('xss')</script>",
            "javascript:alert('xss')",
            "<img src=x onerror=alert('xss')>",
            "';alert('xss');//"
        ],
        'path_traversal': [
            "../../../etc/passwd",
            "..\\..\\..\\windows\\system32\\config\\sam",
            "%2e%2e%2f%2e%2e%2f%2e%2e%2fetc%2fpasswd",
            "....//....//....//etc//passwd"
        ],
        'command_injection': [
            "; ls -la",
            "| cat /etc/passwd",
            "&& rm -rf /",
            "`whoami`"
        ]
    }


# Performance testing fixtures
@pytest.fixture
def performance_test_data():
    """Data for performance testing"""
    return {
        'concurrent_users': 100,
        'requests_per_user': 10,
        'max_response_time': 2.0,  # seconds
        'target_throughput': 1000,  # requests per minute
    }


# Async testing support
@pytest.fixture(scope='session')
def event_loop():
    """Create an event loop for async tests"""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


# Database transaction fixtures
@pytest.fixture
def db_transaction(db):
    """Provide database transaction that can be rolled back"""
    connection = db.engine.connect()
    transaction = connection.begin()

    # Configure session to use this connection
    db.session.configure(bind=connection)

    yield db

    # Rollback transaction
    transaction.rollback()
    connection.close()
    db.session.remove()


# Test categories
@pytest.fixture
def test_categories():
    """Define test categories for organization"""
    return {
        'critical': ['payment', 'order', 'auth', 'security'],
        'high': ['inventory', 'delivery', 'loyalty'],
        'medium': ['notification', 'subscription', 'reporting'],
        'low': ['ui', 'logging', 'caching']
    }


# ---------------------------------------------------------------------------
# Loyalty notification spies
# ---------------------------------------------------------------------------


def install_loyalty_notification_spies(monkeypatch):
    """Install signature-enforcing spies for LoyaltyService's notification senders.

    Loyalty tests used to silence these with ``lambda *a, **k: None``, which
    accepts ANY call. That is how the tier-upgrade notification shipped for
    months sending a payload its template could not render: every test stayed
    green because the stub swallowed the call unexamined.

    These spies bind each call against the REAL signature (so a payload or
    signature drift raises here, not in Telegram) and record it, so a test can
    assert what the customer would actually have been sent.

    Usage::

        def test_x(loyalty_notification_spy, ...):
            ...
            assert loyalty_notification_spy.tier_upgrade.calls == [
                ((user_id,), {"tier": "Silver", "tier_config_id": 2, "balance": 600})
            ]
    """
    import inspect
    from types import SimpleNamespace

    from business_app.services.loyalty_service import LoyaltyService

    spies = SimpleNamespace()

    def _make_spy(real):
        signature = inspect.signature(real)
        calls = []

        def _spy(self, *args, **kwargs):
            signature.bind(self, *args, **kwargs)  # TypeError on signature drift
            calls.append((args, kwargs))
            return None

        _spy.calls = calls
        return _spy

    for attr, alias in (
        ("_send_points_notification", "earned"),
        ("_send_tier_upgrade_notification", "tier_upgrade"),
        ("_send_points_expiry_notification", "points_expired"),
    ):
        spy = _make_spy(getattr(LoyaltyService, attr))
        monkeypatch.setattr(LoyaltyService, attr, spy)
        setattr(spies, alias, spy)

    return spies


@pytest.fixture
def loyalty_notification_spy(monkeypatch):
    """Fixture wrapper around :func:`install_loyalty_notification_spies`."""
    return install_loyalty_notification_spies(monkeypatch)
