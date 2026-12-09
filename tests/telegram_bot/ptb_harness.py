"""Drive the customer bot the way Telegram drives it.

WHY THIS EXISTS
---------------
Every other test in ``tests/telegram_bot/`` calls a handler coroutine directly
with a hand-rolled ``DummyUpdate``. That proves a handler does the right thing
when it is called — it cannot prove the handler is ever CALLED. The whole
wiring layer is invisible to it:

* whether a keyboard's ``callback_data`` matches any registered pattern,
* whether that pattern is registered in the conversation STATE the customer is
  actually parked in,
* what a second handler group does with the same update,
* what happens when Telegram answers a real API call with a real error.

Those are precisely the seams the production defects lived in. So this harness
builds the REAL :class:`telegram.ext.Application` from the real
``WaterBusinessBot._setup_handlers()``, and feeds it real
:class:`telegram.Update` objects through ``process_update``.

THE THREE SEAMS
---------------
Only genuine I/O is faked, and each kind exactly once:

1. :class:`FakeTelegramTransport` — a real ``telegram.request.BaseRequest``.
   Every ``Bot`` method above it is the real one, so ``send_message`` really
   serialises its keyboard and really parses the reply into a ``Message``, and
   a scripted 400 really raises :class:`telegram.error.BadRequest`.
2. ``api_client._make_request`` — the single funnel every backend call passes
   through, so the real ``add_user_address`` / ``get_cart`` / … wrappers and
   their real endpoint paths are exercised.
3. ``db_manager`` — the single funnel for the bot's own SQL.

Everything between those seams is production code.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from telegram import Update
from telegram.ext import Application, ConversationHandler

# Bot modules resolve by bare name; tests/telegram_bot/conftest.py puts
# telegram_bot/ first on sys.path.
import i18n as i18n_module


from tests.integration.address_row_builders import (
    address_row,
    customer_list_row,
    edited_row,
    producer_rows,
    stored_row,
)
from tests.bot_dispatcher_harness import (  # noqa: F401  (re-exported)
    _is_catch_all,
    DEFAULT_CHAT_ID,
    DEFAULT_USER_ID,
    FakeTelegramTransport,
    TelegramCall,
    UpdateFactory,
)


# Every harness `build_bot_harness` built in the running test, so the autouse check in
# tests/telegram_bot/conftest.py can read each one's transport after the test.
BUILT_HARNESSES: list = []

# The failure copy a customer must see. Sent as a second answer to a tap already answered, it reaches nobody;
# `handlers.base.reply_error` is the door that never does that. `harness.error_texts` renders each in uz, ru and en.
ERROR_TEXT_KEYS = (
    "telegram.error_occurred",
    "telegram.error.generic",
    "telegram.error.auth_failed",
    "telegram.products.invalid_action",
    "telegram.registration.invalid_language_selection",
    "telegram.registration.failed_toast",
    "telegram.language.invalid_selection",
    "telegram.language.error_changing",
    "telegram.address.not_found",
    "telegram.orders.missing_info",
    "telegram.unknown_action",
    "telegram.notifications.update_failed",
    "telegram.phone.verification_code_send_failed_toast",
    "telegram.address.set_default_failed_toast",
    "telegram.address.delete_failed_toast",
    "telegram.error.product_error",
)
ERROR_TEXT_LANGUAGES = ("uz", "ru", "en")
# Copy the handler fills with the backend's error (`{error}`), so no rendering here could equal what is sent, and
# rendering it without its value only logs a placeholder WARNING. Not rendered into `error_texts`: the static guard
# (tests/unit/test_bots_answer_taps_only_through_the_ack.py) keeps these keys off the plain ack, and the seeded copy
# starts with "❌", which the late-answer check in tests/telegram_bot/conftest.py catches on its own.
TEMPLATED_ERROR_TEXT_KEYS = frozenset({
    "telegram.address.set_default_failed_toast",
    "telegram.address.delete_failed_toast",
})


# ---------------------------------------------------------------------------
# Seam 2 — the backend
# ---------------------------------------------------------------------------


@dataclass
class BackendCall:
    method: str
    endpoint: str
    data: Optional[dict] = None
    params: Optional[dict] = None
    # The token the real wrapper passed to `_make_request`. Recorded because
    # `_make_request` — the seam — is the code that would have turned it into an
    # `Authorization: Bearer …` header, so a test cannot read the header and
    # would otherwise have no way to prove an authed call was authed.
    user_token: Optional[str] = None
    # Whether the wrapper asked `_make_request` to HMAC-sign the body (`sign=True`). Recorded for
    # the same reason: the signature header is built inside the seam, so this is the only witness.
    sign: bool = False
    # The language the wrapper asked for (`Accept-Language`, built inside the seam), the same way.
    language: Optional[str] = None


class _AddressBook(dict):
    """`FakeBackend.addresses`: saved addresses by id, each in the producer's shape.

    A row is refused the moment a test seeds it (in the test's own line, where no handler's `except Exception` can
    swallow it) unless it has exactly the keys `GET /api/v1/auth/addresses` sends. Build rows with `address_row`.
    """

    _WHERE = "FakeBackend.addresses"

    def __setitem__(self, address_id, row):
        producer_rows([row], self._WHERE)
        super().__setitem__(address_id, row)

    def update(self, *args, **kwargs):
        rows = dict(*args, **kwargs)
        producer_rows(rows.values(), self._WHERE)
        super().update(rows)

    def setdefault(self, address_id, row=None):
        if address_id not in self:
            self[address_id] = row
        return self[address_id]


class FakeBackend:
    """Routes ``api_client._make_request`` against an in-memory backend.

    Patched at ``_make_request`` rather than at the wrapper methods so the real
    ``add_user_address`` / ``create_order`` / … keep running: their endpoint
    paths and payload shapes are part of what these tests are checking.
    """

    def __init__(self):
        self.calls: list[BackendCall] = []
        self.addresses: dict[int, dict] = _AddressBook()
        self.routes: dict[tuple[str, str], Callable[[BackendCall], Any]] = {}
        self._next_address_id = 900
        # Per address id, the `pin_move_refusal` the customer's list serves ("WITH_DRIVER", ...); an instance
        # attribute, so one test's refusal never leaks into the next.
        self.pin_move_refusals: dict[int, Optional[str]] = {}

    # -- routing --------------------------------------------------------------

    def route(self, method: str, endpoint: str, responder):
        """Override or add one endpoint. ``responder`` returns the JSON body."""
        self.routes[(method.upper(), endpoint)] = responder

    async def handle(self, method, endpoint, data=None, params=None, **_kwargs):
        call = BackendCall(
            method.upper(), endpoint, data, params, _kwargs.get("user_token"), bool(_kwargs.get("sign")),
            _kwargs.get("language"),
        )
        self.calls.append(call)

        responder = self.routes.get((call.method, endpoint))
        if responder is not None:
            body = responder(call)
        else:
            body = self._default(call)

        if isinstance(body, _Failure):
            return _api_response(
                False, error=body.error, status_code=body.status_code, data=body.data
            )
        return _api_response(True, data=body)

    def _default(self, call: BackendCall) -> Any:
        method, endpoint = call.method, call.endpoint

        if endpoint == "/api/v1/auth/telegram-login":
            return {
                "data": {
                    "access_token": "test-access-token",
                    "refresh_token": "test-refresh-token",
                    "user": {"id": 398, "telegram_id": DEFAULT_USER_ID},
                }
            }
        if endpoint == "/api/v1/addresses/reverse-geocode":
            return {"data": {"formatted_address": "15, Chilonzor dahasi, Toshkent shahri"}}
        if endpoint == "/api/v1/addresses/geocode":
            return {
                "data": {
                    "latitude": 41.2876,
                    "longitude": 69.2224,
                    "formatted_address": "15, Chilonzor dahasi, Toshkent shahri",
                }
            }
        # The rows are what the real endpoint answers (`UserAddress.to_dict()`, through `address_row`), never the
        # bot's own POST body echoed back: a screen must read the keys the backend sends, `display_label` included.
        if endpoint == "/api/v1/auth/addresses":
            if method == "GET":
                # Checked again on the way out: an in-place edit after seeding can still add a key.
                rows = producer_rows(list(self.addresses.values()), "FakeBackend.addresses")
                return {
                    "data": {
                        "addresses": [customer_list_row(r, self.pin_move_refusals.get(r["id"])) for r in rows]
                    }
                }
            if method == "POST":
                address_id = self._next_address_id
                self._next_address_id += 1
                row = stored_row(address_id, call.data, is_default=not self.addresses)
                self.addresses[address_id] = row
                return {"data": {"address": row}}
        if endpoint.startswith("/api/v1/auth/addresses/") and endpoint.endswith("/move") and method == "POST":
            # The bot's move body carries the pin and nothing else, so the answer is the row with that pin.
            address_id = int(endpoint.split("/")[-2])
            row = self.addresses[address_id]
            moved = edited_row(row, {k: call.data[k] for k in ("latitude", "longitude") if k in call.data})
            row.clear()
            row.update(moved)
            return {"data": {"address": row}}
        if endpoint.startswith("/api/v1/auth/addresses/"):
            address_id = int(endpoint.rsplit("/", 1)[-1])
            if method in {"PUT", "PATCH"}:
                row = self.addresses.setdefault(address_id, address_row(address_id, full_address=""))
                edited = edited_row(row, call.data)
                row.clear()
                row.update(edited)  # in place: a test holding the row sees the edit
                return {"data": {"address": row}}
            if method == "DELETE":
                self.addresses.pop(address_id, None)
                return {"data": {}}
        if endpoint == "/api/v1/cart":
            return {"data": {"items": [], "total_amount": 0}}
        if endpoint == "/api/v1/support/messages":
            return {"data": {"id": 1}}

        return {"data": {}}


# The application loggers `logging_config.setup_logging()` sets to propagate=False when `bot` is imported. pytest's
# caplog captures through propagation to the root logger, so a test process turns it back on (`restore_log_propagation`);
# the bot's production logging is unchanged.
BOT_LOGGERS = ("bot", "handlers", "api_client", "utils", "database", "config")


def restore_log_propagation() -> None:
    for name in BOT_LOGGERS:
        logging.getLogger(name).propagate = True


@dataclass
class _Failure:
    error: str
    status_code: int = 500
    # The full error BODY. `_make_request` surfaces it as `APIResponse.data` on
    # failure (api_client.py "Surface the full error body so callers can read
    # structured fields"), which is how a handler reads `data.error_code`.
    # Without it, no test here can drive an error-code branch.
    data: Optional[dict] = None


def backend_failure(error: str, status_code: int = 500, data: dict = None) -> _Failure:
    """Return this from a :meth:`FakeBackend.route` responder to fail the call."""
    return _Failure(error=error, status_code=status_code, data=data)


def _api_response(success, data=None, error=None, status_code=200):
    from api_client import APIResponse

    return APIResponse(success=success, data=data, error=error, status_code=status_code)


# ---------------------------------------------------------------------------
# Seam 3 — the bot's own SQL
# ---------------------------------------------------------------------------


@dataclass
class FakeDatabase:
    """Serves the handful of queries the bot issues directly.

    Keyed on a distinctive fragment of each query rather than on the full SQL so
    whitespace changes do not silently turn a row into ``None`` — which in this
    codebase means "unknown user", and unknown users get bounced to /start.
    """

    # `None` = not registered yet. Typed loosely on purpose: every other
    # consumer treats this as a row-or-nothing.
    user: object = field(
        default_factory=lambda: {
            "id": 398,
            "telegram_id": str(DEFAULT_USER_ID),
            "first_name": "Kamola",
            "phone": "+998978730111",
            "preferred_language": "uz",
            "role": "customer",
            "status": "active",
            "bot_state": "{}",
            "user_type": "individual",
        }
    )
    loyalty_eligible: bool = True
    executed: list[str] = field(default_factory=list)

    async def connect(self):
        return None

    async def disconnect(self):
        return None

    async def execute(self, query, *args):
        self.executed.append(query)
        if "bot_state" in query and args and self.user is not None:
            self.user["bot_state"] = args[0]
        return "UPDATE 1"

    async def fetchone(self, query, *args):
        if "FROM users" in query:
            # `user=None` is a customer who has not registered yet — the state
            # every brand-new /start begins in, and the one this harness could
            # not express until the signup-after-restart defects were found
            # (tests/telegram_bot/test_signup_journey_after_restart.py).
            return dict(self.user) if self.user is not None else None
        return None

    async def fetchall(self, query, *args):
        if "FROM translations" in query:
            return []
        return []

    async def fetchval(self, query, *args):
        if "telegram_blocked_at" in query:
            # `BotUserRepository.get_telegram_blocked_at`, the recovery middleware's read. Absent
            # from the default row: a customer the backend does not hold as blocked.
            return (self.user or {}).get("telegram_blocked_at")
        if "preferred_language" in query:
            return (self.user or {}).get("preferred_language")
        if "loyalty" in query.lower():
            return self.loyalty_eligible
        if "bot_state" in query:
            # `BotUserRepository.get_user_state` reads this column through
            # `fetchval`; `execute` above already writes it on every
            # `update_user_state` call. Wired to the same dict so a test that
            # arms a flow (concern report, OTP, address-title prompt, ...)
            # and then sends a follow-up update sees the state it just wrote,
            # instead of every customer silently looking permanently unarmed.
            return (self.user or {}).get("bot_state")
        return None


# ---------------------------------------------------------------------------
# Assembling the application
# ---------------------------------------------------------------------------


class FakeTokenManager:
    """Enough of TokenManager for the dedup middleware and get_auth_token."""

    def __init__(self):
        self.redis = None
        self.tokens: dict[int, str] = {}

    async def get_valid_token(self, user_id, *_args, **_kwargs):
        return self.tokens.setdefault(user_id, "test-access-token")

    async def store_tokens(self, user_id, *_args, **_kwargs):
        self.tokens[user_id] = "test-access-token"
        return True

    async def invalidate_tokens(self, user_id):
        self.tokens.pop(user_id, None)
        return True


@dataclass
class BotHarness:
    """One assembled customer bot plus the three seams, ready to be driven."""

    application: Application
    telegram: FakeTelegramTransport
    backend: FakeBackend
    database: FakeDatabase
    # `ERROR_TEXT_KEYS` as this harness's i18n renders them: the seeded copy, or the humanised missing key for a
    # test without a table, exactly as the handlers render them.
    error_texts: frozenset = field(default_factory=frozenset)

    def updates(self, **kwargs) -> "UpdateFactory":
        """An update factory bound to this harness's bot.

        Binding matters: PTB's `Message.reply_text` and friends resolve the bot
        off the object itself, so an Update built with `de_json(..., None)`
        raises "This object has no bot associated with it" the moment a handler
        uses a shortcut — which every handler here does.
        """
        return UpdateFactory(bot=self.application.bot, **kwargs)

    async def send(self, update: Update):
        """Deliver one update exactly as the poller would."""
        await self.application.process_update(update)
        return update

    def conversation_state(self, name: str, chat_id=DEFAULT_CHAT_ID, user_id=DEFAULT_USER_ID):
        """The state the named ConversationHandler has this customer parked in.

        ``None`` means "not in that conversation" — which is what an escaped
        tap or a silently ended flow looks like from the customer's side.
        """
        handler = self.conversation(name)
        return handler._conversations.get((chat_id, user_id))

    def conversation(self, name: str) -> ConversationHandler:
        for group in self.application.handlers.values():
            for handler in group:
                if isinstance(handler, ConversationHandler) and handler.name == name:
                    return handler
        raise AssertionError(f"no ConversationHandler named {name!r} is registered")

    def handlers_matching(self, update: Update, include_catch_alls: bool = False) -> list:
        """Every registered handler, in dispatch order, that claims this update.

        Empty means the tap lands nowhere — the failure mode that shows the
        customer a spinner and then nothing.

        CATCH-ALLS ARE EXCLUDED BY DEFAULT, and that is what makes this useful
        as evidence. Three registered handlers match literally every update: the
        two `TypeHandler(Update, ...)` middlewares (the debug logger at group
        -10 and the callback-dedup guard at -5) and the pattern-less
        `CallbackQueryHandler(debug_callback_handler)` at -1. None of them
        PROCESSES anything. Counting them would make "is this button wired?"
        answer yes for every string, including a button that does not exist —
        which is exactly how a wiring test goes quietly vacuous. Pass
        `include_catch_alls=True` only to assert on the middlewares themselves.

        The flow exit (`flow_exit.FlowExitHandler`, group -3) is excluded the
        same way: it claims every exit gesture (a menu label, /menu, a legacy
        menu callback) and draws nothing, because the destination is drawn in
        group 0. Counting it would keep a menu button looking wired after its
        group-0 handler was deleted.
        """
        from flow_exit import FlowExitHandler

        matched = []
        for group in sorted(self.application.handlers):
            for handler in self.application.handlers[group]:
                if handler.check_update(update) in (None, False):
                    continue
                if not include_catch_alls and (
                    _is_catch_all(handler) or isinstance(handler, FlowExitHandler)
                ):
                    continue
                matched.append((group, handler))
        return matched


async def build_bot_harness(
    monkeypatch, *, translations=None, database=None, strict_entities=False, persistence=None, update_processor=None,
) -> BotHarness:
    """Assemble the real customer bot against the three fake seams.

    `persistence` is what production gives the Application (`flow_persistence.RedisFlowPersistence`): with it the
    conversations are persistent and `application.initialize()` restores what an earlier harness saved, so a
    restart is "shut the old harness down, build a new one on the same store" (tests/telegram_bot/
    test_flows_survive_restart.py). Without it (the default) a harness models a process whose state was lost.

    `update_processor` is the one production gives it (`PerChatSerialUpdateProcessor`), for a test that drives updates
    through it the way the poller does (`application.update_processor.process_update(update, coroutine)`);
    `send` itself calls `process_update` straight.
    """
    import api_client as api_client_module
    import database as database_module
    from telegram.ext import ApplicationBuilder

    telegram = FakeTelegramTransport(strict_entities=strict_entities)
    backend = FakeBackend()
    db = database or FakeDatabase()

    # Seam 3: the bot's own SQL. Patched METHOD BY METHOD on the real
    # `db_manager` instance rather than by rebinding the name: handler
    # singletons are constructed at import time and each captured the real
    # object inside its own `BotUserRepository`, so rebinding the module
    # attribute would leave `profile_handlers.user_repo.db` pointing at the
    # real (unconnected) manager — "RuntimeError: Database not connected".
    for method in ("connect", "disconnect", "execute", "fetchone", "fetchall", "fetchval"):
        monkeypatch.setattr(database_module.db_manager, method, getattr(db, method))

    # Seam 2: the backend, at the single funnel every wrapper method uses.
    monkeypatch.setattr(api_client_module.api_client, "_make_request", backend.handle)
    monkeypatch.setattr(api_client_module.api_client, "start", _noop)
    monkeypatch.setattr(api_client_module.api_client, "aclose", _noop)

    _install_translations(monkeypatch, translations)
    error_texts = frozenset(
        i18n_module.i18n.get(key, language)
        for key in ERROR_TEXT_KEYS
        if key not in TEMPLATED_ERROR_TEXT_KEYS
        for language in ERROR_TEXT_LANGUAGES
    )

    # Importing `bot` runs setup_logging(), which sets the bot's loggers to propagate=False. The conftest's autouse
    # fixture turns propagation back on before each test, but the first harness of a worker imports `bot` after that
    # fixture ran: restored here too, so caplog sees the first test's records as well.
    from bot import WaterBusinessBot
    from login_safe_bot import LoginSafeBot

    restore_log_propagation()

    # The same bot class the production Application uses, so the dispatcher tests exercise its fallbacks.
    builder = ApplicationBuilder().bot(
        LoginSafeBot("424242:TEST-TOKEN", request=telegram, get_updates_request=telegram)
    )
    if persistence is not None:
        builder = builder.persistence(persistence)
    if update_processor is not None:
        builder = builder.concurrent_updates(update_processor)
    application = builder.build()

    water_bot = WaterBusinessBot()
    water_bot.application = application
    water_bot.token_manager = FakeTokenManager()
    application.bot_data["token_manager"] = water_bot.token_manager

    await water_bot._setup_handlers()
    await application.initialize()

    # user_middleware memoises across tests through a module-level cache, and
    # every test here uses the same DEFAULT_USER_ID, so one test's customer row
    # would serve another test's user_middleware for the next 300 seconds.
    #
    # Reach into `.cache` deliberately: `UserCache` (telegram_bot/utils.py:190)
    # exposes get/set/remove and NO `clear`, so the obvious
    # `getattr(user_cache, "clear", lambda: None)()` is a silent no-op that
    # merely looks like a reset — which is what it was here until 2026-08-21.
    import utils as utils_module

    utils_module.user_cache.cache.clear()

    # The callback-dedup middleware falls back to a MODULE-LEVEL dict when
    # Redis is absent, keyed on (user_id, callback_data) for 2 seconds. Two
    # tests tapping the same button inside one pytest process would otherwise
    # have the second tap silently dropped before any handler ran — a green
    # suite hiding a test that never executed.
    from handlers import callback_dedup

    callback_dedup._in_memory_locks.clear()

    # `rate_limiter` connects to whatever `config.redis.url` says. TODAY that
    # already lands on the test-isolated DB because `USE_SECRETS_FALLBACK`
    # defaults on (unset here — this harness runs via plain `docker run`, not
    # `docker compose`, so docker-compose.yml's explicit `USE_SECRETS_FALLBACK=true`
    # never even applies) and `config.py`'s local fallback `get_redis_url()`
    # checks the `REDIS_URL` env var first, which `scripts/precommit-backend-tests.sh`
    # points at DB 15. But that is incidental, not guaranteed: the moment
    # `USE_SECRETS_FALLBACK=false`, `shared.secrets_manager.get_redis_url()`
    # takes over instead, and it ignores `REDIS_URL` entirely — it rebuilds
    # the URL from `REDIS_HOST`/`REDIS_PORT`/`REDIS_DB`, and `.env` sets
    # `REDIS_DB=0`, the DEV STACK'S REAL DATABASE. Pin the actual attribute
    # `RateLimiter`/`OTPRateLimiter` read so isolation holds no matter which
    # of the two `get_redis_url` implementations resolves at import time.
    import config as config_module

    _test_redis_url = os.environ.get('REDIS_URL')
    if _test_redis_url:
        config_module.config.redis.url = _test_redis_url

    # `rate_limiter`/`otp_rate_limiter` are module-level singletons that cache
    # their `redis.asyncio` connection on `._redis` plus a sticky `._redis_available`
    # flag. Each test function gets its own event loop, so a connection opened
    # under a PREVIOUS test's loop fails every pipeline call under this one with
    # "Event loop is closed" — and because `._redis_available` was left True, the
    # ensure-connected check short-circuits straight past reconnecting, straight
    # into that broken pipeline. Fail-closed then denies the request outright, so
    # any handler gated by `rate_limiter.allow_request` (e.g. `_handle_text_message`,
    # `_handle_attachment_message`) silently no-ops for every test after the first
    # one in a file. Force a fresh connection attempt per test.
    utils_module.rate_limiter._redis = None
    utils_module.rate_limiter._redis_available = False
    utils_module.rate_limiter._last_connect_attempt = None
    utils_module.otp_rate_limiter._redis = None
    utils_module.otp_rate_limiter._redis_available = False
    utils_module.otp_rate_limiter._last_connect_attempt = None

    telegram.reset()
    harness = BotHarness(application, telegram, backend, db, error_texts)
    BUILT_HARNESSES.append(harness)
    return harness


async def menu_already_installed(bot: BotHarness, language: str = None) -> None:
    """This customer already has the current keyboard; for journeys that are not about the lazy install.

    Installed through the real `send_menu_keyboard`, so the marker it leaves is exactly the one
    production leaves, and the lazy installer (`menu_keyboard.ensure_menu_keyboard_middleware`)
    finds nothing to do on the journey's first tap.
    """
    from i18n import i18n
    from menu_keyboard import installed_menu_labels, send_menu_keyboard

    lang = language or await i18n.get_user_language(DEFAULT_USER_ID)
    await send_menu_keyboard(
        bot.application.bot, DEFAULT_CHAT_ID, DEFAULT_USER_ID, i18n.get('telegram.main_menu', lang), lang,
    )
    assert await installed_menu_labels(DEFAULT_USER_ID), "needs a registered customer with a phone"
    bot.telegram.reset()


async def _noop(*_args, **_kwargs):
    return None


def _patch_bot_modules(monkeypatch, attribute: str, value):
    """Rebind ``attribute`` in every already-imported bot module that holds it.

    ``from database import db_manager`` copies the reference into each module's
    globals, so patching only the defining module leaves every importer bound
    to the real object.
    """
    for module in list(sys.modules.values()):
        origin = getattr(module, "__file__", None) or ""
        if "/telegram_bot/" not in origin:
            continue
        if hasattr(module, attribute):
            monkeypatch.setattr(module, attribute, value, raising=False)


def _install_translations(monkeypatch, translations):
    """Serve translations from memory instead of the database.

    Only the LOOKUP is faked. The RENDERING is production's own
    ``shared.i18n_rendering.render_translation``, deliberately.

    This stub used to re-implement the rendering rule ("format when the caller
    passed values, otherwise hand back the raw template"), and that hand-rolled
    copy went stale the day production changed: `get()` stopped returning
    unfilled templates, five live call sites broke, and every dispatcher journey
    here kept rendering them correctly because the stub still followed the OLD
    rule. 10,013 green tests, five broken screens. A test fixture that decides
    the same thing production decides is the third expression of a rule CLAUDE.md
    allows one of — so it delegates now, and can only drift if production does.

    Unseeded keys still render as ``humanised_missing_key``, matching production,
    so a test cannot accidentally depend on a key that does not exist.
    """
    from shared.i18n_rendering import render_translation

    table = translations or {}

    def _get(key, language=None, *args, **kwargs):
        normalized = i18n_module.i18n.normalize_language(language)
        value = table.get((normalized, key)) or table.get(key)
        if value is None:
            return i18n_module.i18n.humanised_missing_key(key)
        return render_translation(key, value, args, kwargs)

    monkeypatch.setattr(i18n_module.i18n, "get", _get)
    _patch_bot_modules(monkeypatch, "i18n", i18n_module.i18n)


# ---------------------------------------------------------------------------
# Building real Updates
# ---------------------------------------------------------------------------
