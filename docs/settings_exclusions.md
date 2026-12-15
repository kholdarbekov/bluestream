# Settings page: what is on it, what is not, and why

The admin Settings page edits tunable values. A saved value is stored as an override row in the `app_settings`
table. With no rows, every value is exactly what it was before (per environment), because each setting's default
is today's env var or code value.

This file is for the owner and for future maintainers. It lists:

1. what the page covers;
2. every value kept off the page on purpose, and why;
3. values removed because nothing read them;
4. duplicate copies merged into one key;
5. how to add a new setting.

A value in section 2 keeps its env var or code value exactly as before. Design spec:
`docs/superpowers/specs/2026-12-13-admin-settings-page-design.md`.

## 1. What the Settings page covers

There are **539 settings in 9 groups** (recounted 2026-12-14, after the owner-decision changes and the removal of `DELIVERY_RADIUS_KM`). The counts come from the code (`shared/settings/defs/<group>.py`,
assembled into `REGISTRY` in `shared/settings/registry.py`). To recount:

    docker compose exec -T business_app python -c "from collections import Counter; from shared.settings.registry import REGISTRY; print(len(REGISTRY), Counter(d.group for d in REGISTRY.values()))"

| Group | Settings | Sections | What it holds | Linked admin pages |
|---|---:|---:|---|---|
| Company | 37 | 5 | Company name and contacts, website and search-engine ids, mail sender, bot and social links, opening hours | Translations |
| Orders | 21 | 10 | Minimum order, item and quantity limits, "Your usual" reorder suggestions, delivery fees, scheduling horizon, edit and cancel windows, add-ons, subscriptions, checkout | Delivery time slots, Price changes |
| Payments | 32 | 9 | Payment reconciliation, Click and Payme options and callback addresses, cash-on-delivery limits and reminders, fiscalization, the sales-agent pay limit | Marking codes |
| Delivery | 83 | 15 | Route engine and dispatch, delivery-time estimates, driver location, warehouse, maps, address checks | Dispatch, Delivery time slots |
| Engagement | 48 | 11 | Reorder reminders, lapsed customers, unfinished sign-up/address/checkout reminders, segments, loyalty rules not on the Loyalty programs page, campaigns and bulk sends | Loyalty programs, Lapsed customers, Onboarding reminders |
| Sales and staff | 47 | 11 | Sales agents and their working week, staff bot limits, van stock, driver expenses, bottles | Sales pay, Van stock |
| Security | 86 | 14 | Password policy, sign-in attempts and lockout, session lifetimes, one-time codes, phone rules, rate limits, upload sizes | none |
| Bots | 47 | 8 | Customer and staff bot flow timeouts, page sizes, retries, the reminder ladders the bots run | Translations |
| System | 138 | 21 | Scheduled job times, backup and audit-log retention, logging, analytics jobs, cache lifetimes, admin dashboard constants, website list sizes | none |
| **Total** | **539** | **104** | | |

Moved on 2026-12-14 (owner decision 37): the four server-rendered website list sizes (shop, blog, the account page's
recent orders and active subscriptions) went from Company > Website lists to System > Website. They are still not
sent to the browser. The Company section "Website lists" is gone.

## 2. Kept off the page on purpose

Each row below stays where it was: an env var, a config class value, or a code constant. Rows are grouped by
reason. Where several names share one reason, they share one row.

### 2.1 Secrets and credentials

Never shown or edited on a web page. They stay in `.env` or Docker secrets (`shared/secrets_manager.py`).

| Name | Why |
|---|---|
| `SECRET_KEY`, `JWT_SECRET_KEY`, `CSRF_SECRET_KEY` | Signing keys. A change logs everyone out and breaks the bots' token checks. |
| `BOT_WEBHOOK_SECRET`, `WEBHOOK_SECRET` | HMAC secrets between the backend and the bots. A mismatch silently drops bot messages. |
| `TELEGRAM_BOT_TOKEN`, `STAFF_BOT_TOKEN` (legacy `STAFF_TELEGRAM_BOT_TOKEN`) | Bot tokens. A new customer token also breaks stored Support Inbox file ids. |
| `DB_PASSWORD` / `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | Database and Redis passwords. |
| `PAYME_SECRET_KEY`, `PAYME_SECRET_KEY_WITH_BILLING` | Payme webhook keys. |
| `CLICK_SECRET_KEY`, `CLICK_SHOP_SECRET_KEY`, `CLICK_MERCHANT_API_TOKEN`, `CLICK_MERCHANT_API_PASSWORD`, `CLICK_MERCHANT_API_SECRET_KEY`, `CLICK_MERCHANT_API_SECRET` | Click signing and merchant API credentials. |
| `CLICK_MERCHANT_API_USER_ID`, `CLICK_MERCHANT_API_USERNAME`, `CLICK_MERCHANT_API_USER` | Click merchant API login. |
| `PAYME_MERCHANT_ID`, `PAYME_MERCHANT_ID_WITH_BILLING`, `CLICK_MERCHANT_ID`, `CLICK_SERVICE_ID`, `CLICK_SHOP_MERCHANT_ID`, `CLICK_SHOP_SERVICE_ID` | Gateway identity, loaded through `get_secret`. A wrong value breaks every payment and signature check. |
| `TAX_COMMITTEE_API_TOKEN`, `TAX_COMMITTEE_BUSINESS_PLACE_ID` | Regulator credentials and the regulator-issued place id. A wrong id stalls marking-code utilisation. |
| `GOOGLE_MAPS_API_KEY`, `YANDEX_MAPS_API_KEY`, `GOOGLE_ROUTES_API_KEY` | Map and routing API keys. (The `MAPS_PROVIDER` setting refuses a provider whose key is missing.) |
| `BREVO_API_KEY` | Email provider key. |
| `ESKIZ_EMAIL`, `ESKIZ_PASSWORD`, `ESKIZ_TOKEN` | SMS provider login. |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | S3 credentials (storage is local today). |
| `SLACK_WEBHOOK_URL` (`SLACK_ALERTS_WEBHOOK_URL`), `SENTRY_DSN` | Alert and error-tracking endpoints that carry a secret. |
| `FLOWER_BASIC_AUTH`, `MONITORING_BASIC_AUTH`, `GRAFANA_PASSWORD` | Monitoring logins. |
| `BACKUP_RCLONE_REMOTE` | Must name a remote in the host's `rclone.conf` (a credentials file). A wrong name silently stops off-site backups. |
| `SENDGRID_API_KEY`, `SENDGRID_FROM_EMAIL`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`, `STRIPE_SECRET_KEY`, `FCM_SERVER_KEY`, `TELEGRAM_PROVIDER_TOKEN`, `ENCRYPTION_KEY` | Old credentials the app no longer reads. Left in env templates; still secrets, so never on the page. |

### 2.2 Startup and bootstrap values

These are read when a process starts, often before the database (which holds the settings) is reachable. Or they
must match something outside the app (docker-compose, nginx, the host).

| Name | Why |
|---|---|
| `FLASK_ENV` / `APP_ENV` / `ENVIRONMENT` | The environment selector. It picks the whole config class. |
| `DEBUG` / `FLASK_DEBUG` | Production and staging refuse to boot with debug on. |
| `DATABASE_URL`, `DB_USER`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `POSTGRES_HOST/PORT/DB/USER` | Needed to reach the database that holds the settings. |
| `REDIS_URL`, `REDIS_HOST/PORT/DB`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `RATELIMIT_STORAGE_URI` | Redis and broker connections. (`RATELIMIT_STORAGE_URI` was misspelled `_URL`, which Flask-Limiter never read; fixed by owner decision 2, 2026-12-14, so the general limits now count in Redis.) |
| `USE_SECRETS_FALLBACK` | Decides where every secret is read from. |
| `DISPLAY_TIMEZONE`, `DISPLAY_TIMEZONE_OFFSET`, `VITE_TIMEZONE_OFFSET`, the `'Asia/Tashkent'` / `'+05:00'` literals | One business timezone. Celery beat, the day boundaries, container TZ and the fiscal payload all use it, much of it built at import. |
| `COMPANY_WEBSITE`, `ADMIN_UI_BASE_URL`, nginx `server_name` | Domains. They must equal the nginx server name, TLS certificate, cookie domain and the Click/Payme return URLs. |
| `BUSINESS_APP_URL`, `BOT_WEBHOOK_URL`, `STAFF_BOT_WEBHOOK_URL`, `WEBHOOK_URL`, `WEBHOOK_PORT`, `WEBHOOK_SERVER_PORT`, `STAFF_WEBHOOK_SERVER_PORT`, `STAFF_BOT_MODE`, `WEBHOOK_ALLOWED_NETWORKS`, `BUSINESS_API_SSL_VERIFY`, `BUSINESS_API_SSL_CERT_PATH` | Internal service addresses, ports and TLS checks (docker topology). |
| `CORS_ORIGINS` | Applied once at boot; security-sensitive. |
| `STORAGE_TYPE`, `UPLOAD_FOLDER`, `AWS_S3_BUCKET`, `AWS_REGION`, `BACKUP_LOCAL_DIR`, `LOG_FILE`, `PROMETHEUS_MULTIPROC_DIR` | File paths and storage backend. They must match volume mounts. |
| `OSRM_BASE_URL` | Address of the self-hosted road engine container. |
| `PAYME_TEST_MODE`, `CLICK_TEST_MODE` | Gateway sandbox switches. Production refuses `True`. |
| `DB_POOL_SIZE`, `SQLALCHEMY_ENGINE_OPTIONS`, bots' `DatabaseConfig.pool_timeout`, `DatabaseManager.POOL_MIN_SIZE`, customer bot `httpx.Limits`, `RedisFlowPersistence` pool and flush interval | Connection pools, fixed when the pool is built. |
| `TELEGRAM_BOT_CONCURRENT_UPDATES`, `STAFF_BOT_CONCURRENT_UPDATES`, `CELERY_WORKER_CONCURRENCY`, `CELERY_WORKER_MAX_MEMORY_PER_CHILD`, `MAX_TASKS_PER_CHILD`, `GUNICORN_*` | Process sizing for the Pi, set on the compose command line or at build. |
| `CELERY` dict (`result_expires`, prefetch, `acks_late`, compression, `task_always_eager`, default priority), worker queues and `task_routes`, global `task_time_limit`, per-task time limits and retries, beat scheduler file | Celery reads these when the worker starts. Queues must equal the worker `-Q` list. |
| `BUSINESS_API_TIMEOUT`, `TELEGRAM_POLLING_TIMEOUT`, `TELEGRAM_POLL_INTERVAL`, `TELEGRAM_BOOTSTRAP_RETRIES`, `TELEGRAM_DROP_PENDING_UPDATES`, `TELEGRAM_REQUEST_*`, `TELEGRAM_GET_UPDATES_*` (and the `STAFF_` copies), `ResilientHTTPXRequest` retry defaults | Bot transport, fixed when the bot's HTTP client is built. |
| `SENTRY_ENVIRONMENT`, `SENTRY_RELEASE`, `SENTRY_TRACES_SAMPLE_RATE`, `SENTRY_PROFILES_SAMPLE_RATE`, `SENTRY_SEND_DEFAULT_PII`, `SENTRY_DEBUG`, `APP_VERSION` | Sentry starts before the database. PII sending is a privacy decision. |
| `API_PREFIX`, `API_DOCS_URL`, `SWAGGER`, `SWAGGER_UI_ENABLED`, Swagger contact block, `CACHE_TYPE` | Route structure and API docs, fixed when blueprints register. |
| `JINJA_FORCE_AUTO_RELOAD`, `JINJA_DISABLE_CACHE`, `FLASK_PROFILER`, `DEBUG_TB_*`, `BASE_URL`, `DISABLE_TOKEN_CACHE`, `STAFF_SKIP_SCHEMA_CHECK` | Developer tools and debug escape hatches. |
| `COMPOSE_PROFILES`, `FLOWER_*`, `CE_LOG_LEVEL`, `GF_*`, Prometheus retention | Monitoring and compose settings. |
| `DATA_SOURCE_URI`, `DATA_SOURCE_USER`, `DATA_SOURCE_PASS_FILE` (Postgres exporter), `REDIS_ADDR` (Redis exporter), `FLASK_APP`, `POSTGRES_INITDB_ARGS`, `RCLONE_CONFIG`, `TZ`, the `*_FILE` secret paths, `CELERY_WORKER_MAX_TASKS_PER_CHILD` | Compose plumbing: exporter connections, container paths and process flags read when a container starts. |
| `API_REDOC_URL` | A line in `.env` that nothing reads (the ReDoc address is not configurable). |

### 2.3 Security switches

Turning one of these the wrong way removes a protection. They stay in code or env.

| Name | Why |
|---|---|
| `JWT_ALGORITHM`, `JWT_TOKEN_LOCATION`, JWT cookie names, `JWT_COOKIE_SECURE/DOMAIN/SAMESITE/PATH`, JWT CSRF options | Token and cookie plumbing. A wrong domain or SameSite logs everyone out. Production asserts `COOKIE_SECURE`. |
| `SESSION_COOKIE_SECURE/HTTPONLY/SAMESITE/NAME`, `PERMANENT_SESSION_LIFETIME` | Cookie flags (checked at startup). The Flask session only holds the website language and CSRF state. |
| `WTF_CSRF_ENABLED`, `WTF_CSRF_SSL_STRICT`, `WTF_CSRF_CHECK_DEFAULT` | CSRF enforcement switches. |
| `CONTENT_SECURITY_POLICY`, `CSP_*`, `SECURITY_HEADERS`, HSTS max-age, `X-Frame-Options`, `Referrer-Policy` | Security headers. HSTS preload is hard to undo. |
| `BCRYPT_ROUNDS`, `PasswordSecurity` `DEFAULT_ROUNDS/MIN_ROUNDS/MAX_ROUNDS`, `PASSWORD_REHASH_ON_LOGIN` | Password-hash cost. |
| `RATELIMIT_ENABLED` | Kill switch for brute-force protection; a test toggle. (The rate limits themselves are on the page.) |
| `TELEGRAM_RATE_LIMIT_ENABLED`, `TELEGRAM_RATE_LIMIT_FAIL_MODE` (customer bot, `telegram_bot/config.py`) | The bot's flood-limit kill switch and its fail-open mode while Redis is down; `open` also lifts the bot's SMS code limit. Same reason as `RATELIMIT_ENABLED`. (The bot's limits, windows and Redis retry pause are on the page.) |
| `MAX_NEXT_PATH_LENGTH`, `ALLOWED_TIMEZONES` | Guards on the `?next=` redirect and the user timezone header. |
| `PAYMENT_CALLBACK_ADDRESS_LISTS_REQUIRED` (True only in `ProductionConfig`) | Whether a save or reset may empty the Click/Payme callback address lists `CLICK_CALLBACK_ALLOWLIST` / `PAYME_WEBHOOK_IPS` (owner decision 5). A page switch would undo the protection. |
| `OTP_CODE_LENGTH` | Built into the bot's OTP regex at import and into request validation; codes in flight would break. |
| `_DEFAULT_REGION`, `_UZ_COUNTRY_CODE` (phone rules) | Change how every stored phone number is read. |
| `TelegramLoginService.FUTURE_SKEW_SECONDS`, `PER_TELEGRAM_ID_WINDOW_SECONDS` | A clock-drift allowance (protocol detail) and a rate-limit window kept in code like every other window. The policy values beside them are on the page. |
| Delivery photo resize 1920x1080 / quality 85 | Image-processing parameters. The real caps (`MAX_CONTENT_LENGTH`, `DELIVERY_PHOTO_MAX_BYTES`) are on the page; the per-type ceilings `FileValidator.MAX_FILE_SIZES` were deleted (owner decision 41), so every file type is held to `MAX_CONTENT_LENGTH`. |
| Staff webhook per-endpoint token buckets, `StaffBot.RECOVERY_RETRY_COOLDOWN_SECONDS`, `BaseHandler.MIN_TOKEN_TTL_SECONDS` | Anti-flood and anti-abuse plumbing on signed internal endpoints and token handling. |

### 2.4 Build-time admin UI values

Baked into the admin UI bundle when it is built, or used before anyone logs in.

| Name | Why |
|---|---|
| `VITE_API_URL` | API base path. Needs a rebuild. |
| `VITE_SENTRY_DSN`, `VITE_TINYMCE_API_KEY`, `VITE_MAPS_API_KEY` | Keys baked into the bundle. |
| `VITE_SENTRY_ENVIRONMENT`, `VITE_SENTRY_RELEASE`, Sentry `tracesSampleRate` | Sentry starts before login. |
| `VITE_WEBSOCKET_URL` / `REACT_APP_WEBSOCKET_URL`, WebSocket reconnect policy | For a WebSocket the backend never serves. Removing the dead client is a separate cleanup. |
| i18next `fallbackLng` / `supportedLngs` | Loaded before login. The language list is structural. |
| Admin API timeout, CSRF retry, support attachment timeout | Set on the axios instance at import, before settings can be fetched. |

### 2.5 Values with their own admin page

These already live in the database and have a page. The Settings group header links to the page; the value is
never copied onto the Settings page.

| Name | Where to edit it |
|---|---|
| Delivery time slots (`DeliveryTimeSlot` rows, each slot's `max_orders`) | Delivery time slots (`/delivery-time-slots`) |
| Loyalty earn rate (`uzs_per_point`), sign-up / referral / birthday bonus, points expiry, minimum redemption, surprise bonus, tier ladder (`LoyaltyTierConfig`), streak rules | Loyalty programs (`/loyalty/programs`) |
| Loyalty rewards catalogue (`LoyaltyReward`) | Loyalty rewards (`/loyalty/rewards`) |
| One customer's reorder reminder opt-in (`ReorderReminderSetting`) | Users (`/users`), audited |
| Marking-code pool: schedule, targets, trend window, runway, safety multiplier, low-water ratio, API chunk size, Tax Committee utilisation switch and delay for the pool task, per-product overrides (`ProductFiscalProfile`), the `pre-register-marking-codes` beat entry | Marking codes (`/marking-codes`) |
| Sales pay plans, versions, rates, base salary, penalty types and amounts | Sales pay (`/sales/compensation`) |
| One price change's reminder lead and courtesy days | Price changes (`/price-changes`). The starting values for a new change are settings. |
| Per-product price rules (`PriceRule`) | Products (`/products`) |
| Notification templates | Notifications (`/notifications`) |
| All customer, bot and admin copy | Translations (`/translations`) |
| Blog posts, including the bot links inside them | Blog (`/blog`) |

### 2.6 Locks, de-duplication windows and task time limits

These are timing values that keep two runs from clashing, or must stay longer than a task limit or a retry window.
A wrong value causes double sends or stuck work, with no business benefit.

| Name | Why |
|---|---|
| `ETA_RECOMPUTE_LOCK_SECONDS` | Must equal the recompute task's `time_limit` (a decorator argument bound at import). |
| `ETA_RECOMPUTE_SCHEDULED_TTL_SECONDS`, `ETA_RECOMPUTE_COUNTDOWN_SECONDS` | The "already queued" marker and the delay that merges recompute requests. |
| Route re-plan queue `TURN_TTL_SECONDS`, `PARKED_TTL_SECONDS`, `DRAIN_DELAY_AFTER_FAILURE_SECONDS`; `ROUTE_WRITE_ATTEMPTS` | Turn and retry mechanics of concurrent route writers. |
| `BACKUP_TASK_TIME_LIMIT_SECONDS`; reminder, onboarding and price-change run locks and retry base | Lock TTLs paired with task time limits. |
| `MARKING_CODE_REPLENISH_LOCK_TTL`, `MARKING_CODE_REPLENISH_DEDUP_TTL` | Must outlive the replenish task's time limit; merges bursts of triggers. |
| `BOTTLE_SCOPE_LOCK_TIMEOUT_MS`, `UNMARK_LOCK_TIMEOUT_MS` | Postgres lock timeouts sized from measured lock times on the Pi. |
| `WEBHOOK_CLAIM_PROVISIONAL_TTL_SECONDS`, `WEBHOOK_DEDUP_TTL_SECONDS`, `WEBHOOK_DEDUP_PROVISIONAL_TTL_SECONDS`, `CONFIRMATION_REDISPATCH_FLOOR` | Payment webhook idempotency. Too short sends a second "payment confirmed" message. |
| `STAFF_WEBHOOK_DEDUP_TTL_SECONDS`, customer bot webhook `_dedup_ttl_seconds` and fallback TTL, `callback_dedup` `_DEDUP_TTL_SECONDS` | Bot webhook and double-tap de-duplication. Must outlast the backend's retries. |
| `REORDER_REMINDER_CLAIM_TTL_SECONDS`, `REPUBLISH_AFTER` | Reorder send claim and stuck-send retry. The gap and snooze settings are capped by the claim life. |
| Both bots' token refresh lock `REFRESH_LOCK_TTL_SECONDS` (30 s, `shared/bot_token_recovery.py`); staff `TokenManager` `REFRESH_WAIT_POLL_SECONDS`, `REFRESH_WAIT_MAX_POLLS` | Stop a double token refresh. (One 30 s value for both bots: owner decision 40g.) |
| `STOCK_ZERO_ALERT_KEY_TTL_HOURS`, `_CALLS_COUNTER_TTL_SECONDS`, `_MTI_FAILING_ALERT_TTL_SECONDS` | Redis keys that carry a date; the TTL only has to outlive that day. |
| `location_nudge` `STATE_TTL_SECONDS` and `CHECK_CACHE_SECONDS`, `new_order_pushes` `PUSHES_TTL_SECONDS`, `route_card_state` `STATE_TTL_SECONDS` | Redis housekeeping. The route card TTL follows Telegram's 48 h delete window. |
| IndexNow deactivated window, retries and retry delay | Celery retry arguments; the window must cover the countdown plus every retry. |
| `HEARTBEAT_KEY`, worker health-check staleness | Must equal the compose health check and the Prometheus alert. The heartbeat cadence itself is a setting. |
| `_FAIL_ALERT_COOLDOWN_SECONDS` (`OTPRateLimiter`), `_NETWORK_ERROR_LOG_COOLDOWN_SECONDS`, OSRM log throttle | Log and alert noise throttles. |
| `UserCache.MAX_SIZE`, `UserCache.CLEANUP_INTERVAL`, i18n `_missing_key_log_limit`, bot token recovery `MAX_ENTRIES`, `MARKDOWN_MAX_HTML_BYTES`, `reminder_ladder` `SWEEP_FIRST_SECONDS` | In-process memory bounds and start-up staggering. |
| Prometheus collector cache TTLs | Must stay below the scrape interval in the monitoring YAML. |

### 2.7 Fixed by an outside system (gateway, regulator, Telegram)

| Name | Why |
|---|---|
| `PAYME_TIMEOUT_MS` | Payme protocol: the 12-hour transaction window. The Payme link expiry now derives from it. |
| `PAYME_ENDPOINT_URL`, `CLICK_CHECKOUT_URL`, `CLICK_MERCHANT_API_URL` / `CLICK_ENDPOINT_URL`, `CLICK_MERCHANT_STATUS_URL` / `REFUND_URL` / `FISCALIZATION_URL` / `OFD_DATA_URL` / `SUBMIT_QRCODE_URL`, `CLICK_MERCHANT_API_*_PATH`, `TAX_COMMITTEE_API_URL`, Brevo API URL, OpenStreetMap tile URL | Vendor endpoints and paths. A wrong path breaks status, refund or fiscalization calls. The tile URL must match the CSP allow-list. |
| `TAX_COMMITTEE_PRODUCT_GROUP`, `TAX_COMMITTEE_RELEASE_TYPE`, `TAX_COMMITTEE_MANUFACTURER_COUNTRY` | Regulator payload values. A wrong value is rejected. |
| Click `status_by_mti` Tashkent dates, Tax Committee `'+05:00'` | The gateway's day and the regulator's wire format. |
| `OTP_SMS_TEMPLATES` | Eskiz-moderated closed allow-list. Editing breaks moderation. |
| `ESKIZ_FRESH_TOKEN_RETRY_DELAY_SECONDS` | Workaround for how Eskiz stamps token times. |
| OUTBOUND send window (09:00-18:00), `RUN_TIME_EARLIEST`, `RUN_TIME_LATEST` | Regulator rule PP-265. |
| `TELEGRAM_TEXT_LIMIT`, `ALL_VIEW_MAX_CHARS`, `DIGEST_TEXT_LIMIT`, `_PLACE_ITEM_LIMIT`, `AgentDigestService.UNVISITED_LIMIT` / `DUE_SECTION_LIMIT`, `AGENT_STATEMENTS_SIZE`, `EARNINGS_PAGE_SIZE` | Keep messages under Telegram's 4096-character and keyboard limits. Bigger values make sends fail. |
| `TELEGRAM_MAX_PHOTO_BYTES`, `MAX_DOWNLOAD_BYTES`, `FILE_PATH_TTL_SECONDS`, `MAX_CAPTION_LENGTH`, `ANSWERED_CALLBACK_IDS_MAX`, `CALLBACK_ANSWER_MAX_CHARS` | Telegram file, caption and callback limits. |
| `WEB_LINK_START_PREFIX`, `STAFF_INVITE_START_PREFIX`, `ORDER_START_PREFIX`, `SUBSCRIPTION_START_PREFIX` | The Telegram `/start` link format. A change breaks links already sent. |
| `display_labels.CURRENCY`, `'UZS'` in `formatMoney.js` | Gateways and fiscalization are UZS-only. |

### 2.8 Structural: vocabularies, formats, column widths

Changing these needs code, translations or a migration, not a setting.

| Name | Why |
|---|---|
| `LANGUAGES`, `SUPPORTED_LANGUAGES`, `LocalizationConfig.supported_languages`, public offer / email language lists, `FALLBACK_CHAIN`, `ITEM_NAME_FALLBACK`, `Language` rows | A new language needs seeded copy. The list order also sets the language buttons. |
| `TIMEZONE`, `USE_TZ`, `DATETIME_FORMAT`, `DATE_FORMAT`, `TIME_FORMAT`, `ISO_DATETIME_FORMAT` | Storage is UTC. Templates pass their own formats. |
| `ORDER_SOURCE_PREFIXES`, `SELF_SERVICE_ORDER_SOURCES` | Order-number format and the channels that may order by themselves (also the tier-discount rule). |
| `ETA_STAGE_*`, `ETA_ATTRIBUTION_GOOGLE`, `ORDER_DISPLAY_AWAITING_NEW_DATE`, `ORDER_STATUS_ICONS`, `SUBSCRIPTION_STATUS_ICONS`, `DEFAULT_STATUS_ICON`, `ACCESSORIES_ICON` | Wire-format strings and status icons woven into copy. |
| `DRIVER_EXPENSE_CATEGORIES`, `DRIVER_EXPENSE_NOTE_REQUIRED_CATEGORIES`, `FAILED_DELIVERY_REASONS`, `RECONCILIATION_RISK_FLAGS`, `SALES_EVENTS`, `BOTTLE_EVENTS`, `STOCK_EVENTS`, `SALES_PAY_*` vocabularies, `STOCK_*_KEYS`, `NUDGE_REASON_CODES`, `NEXT_VISIT_CHOICES`, `STATS_PERIOD_CHOICES`, bot enumerations (visit outcomes, pay methods, photo kinds, callback prefixes, error codes) | Codes stored on rows, tied to translations, buttons and DB constraints. |
| `STAFF_BOT_ROLES` | Staff-bot permission structure. |
| `CUSTOMER_SELECTABLE_METHODS`, `ORDER_PAYMENT_METHODS`, `LEGACY_ELECTRONIC_REPEAT_ALIASES`, `PAYMENT_METHOD_ALIASES` | Payment method membership shared by the menus and the order write guard. A new method needs provider code. |
| `PAYMENT_METHOD_CATALOG` (min/max amount, fee, display) | Display metadata nothing enforces. A setting would show a limit that limits nothing. |
| `PLACEHOLDER_EMAIL_DOMAINS`, `GENERATED_TELEGRAM_NAME` | Values already stored on user rows; a change breaks detection. |
| `TASHKENT_DISTRICTS` | District keys are stored on address and outlet rows. |
| `TASHKENT_COORDINATES` | Recognises the old default point stored on unpinned addresses, and is the origin of the distance stored on each delivery (`Delivery.distance_km`, which a pool row's ETA reads; it is not a coverage check). The map centre is the `MAP_CENTER_LATITUDE` / `MAP_CENTER_LONGITUDE` settings. |
| `LOYALTY_ELIGIBLE_SQL`, `LOYALTY_GUIDE_BUTTON_KEY`, loyalty streak "active" window (2 x window) | A SQL mirror of a rule, a translation key name, and the definition of "consecutive". |
| `MIN_PHONE_DIGITS` | Search routing rule shared by backend and staff bot search. |
| `_SEARCH_DAYS`, `_MAX_ORDERS_PER_RUN`, `_END_OF_DELIVERY_DAY`, `MIN_PLACE_GROUP_ADDRESSES`, `_BRANCH_MODE_MIN_OUTLETS`, `REGISTRATION_CLOSED_OFFSETS_HOURS` | Loop bounds and definitions (a group needs two addresses; a chain needs two outlets). |
| `ADDRESS_DETAIL_MAX_LENGTH`, support capture limits, `MAX_ATTACHMENT_FILE_NAME_LENGTH`, `MAX_NOTES`, `REASON_MAX`, `BACKEND_REASON_MAX_CHARS`, `PLAN_NAME_MAX_LENGTH`, `ADJUSTMENT_REASON_MAX_LENGTH`, `PENALTY_TEXT_MAX_LENGTHS`, van stock `NOTE_MAX_LENGTH` / `EXPLANATION_MAX_LENGTH`, place label 1-100 and note 1000, admin free-text caps, `SALES_PAY_REASON_MIN_LENGTH`, prepayment payout `REASON_MIN_LENGTH`, `quantity_input._MAX_DIGITS`, `DUPLICATE_BUTTON_LABEL_MAX` | Mirror DB column widths, serializer limits or button width. |
| `MAX_BOTTLES_PER_SESSION`, `BOTTLE_RETURN_COLUMN_CEILING` | A typo guard bound at import and a storage bound. |
| `NUDGE_MAX_TOUCHES` (2), `ADDRESS_REMINDER_MAX_COUNT` (5) (`shared/business_config.py`) | How many touches the bots can render. The customer bot's webhook server refuses any other nudge count, and the address ladder validator (`ADDRESS_REMINDER_OFFSETS_HOURS`) is bounded by the second. A higher number needs new bot screens and copy. |
| Admin inventory adjust cap 10000 (`POST /admin/inventory/<id>/adjust`) | A typo guard on one stock adjustment. |
| `MAX_TIERS`, `MAX_FROM_UNIT`, `MAX_PRODUCT_SCHEDULES`, `MAX_GATE_BANDS`, `MAX_PER_UNIT_RATE`, `MAX_GATE_MIN_VISITS_DUE`, `MAX_BONUS_WINDOW_DAYS`, `MAX_PRIOR_CUSTOMER_LOOKBACK_DAYS`, `PRICE_CHANGE_MAX_COURTESY_DAYS`, `MAX_REMINDERS_CEILING` | Sanity ceilings on values typed on other pages or the Settings page. |
| `DEFAULT_PAGE_SIZE` / `MAX_PAGE_SIZE` (backend), `ProductService.max_per_page` (100), admin `MAX_PAGE_SIZE` / `EXPORT_PAGE_SIZE` / `BULK_LOAD_PAGE_SIZE`, `fetchAllPages` page size, `AgentDigestService.DUE_PAGE_SIZE`, staff catalogue fetch `per_page`, bot subscriptions `per_page=50`, website subscriptions `LIST_URL per_page=50` | API contract and fetch-all bounds. The admin list page size is the `ADMIN_DEFAULT_PAGE_SIZE` setting. |
| staff `BusinessAPIConfig` `auth/delivery/operator_endpoint` | Route contract with the backend. |
| `_BOTTOM_MENU_ROW_SIZES`, sales `GRID_COLUMNS` | Keyboard layout that must match the button count. |
| Form numeric bounds, support composer file types, admin phone regex | Client copies of backend rules. |

### 2.9 Model data and definitions

| Name | Why |
|---|---|
| `ETA_CYCLE_SEED_POINTS`, `ETA_DEPOT_LEG_SEED`, `ETA_WINDOW_SEEDS` | Seeds the weekly fit replaces. |
| `ETA_CYCLE_BIN_EDGES_KM`, `eta_plan` calibration bands, `eta_plan` report bands | Stored fits are keyed by these bins. A change orphans history and changes the go-live gate. |
| `delivery_eta_service` headroom constants | Statistical filters of the learned headroom. |
| `EtaModelFit` rows | Computed by the weekly fit. |
| `WORK_DAY_START_HOUR` | The 05:00 plan-day boundary. A change would split or double-count a day. |
| `BLOCK_AFTER_REMINDER`, `_METRICS_WINDOW`, onboarding `RECOVERY_WINDOW` | Metric windows named in page copy and API fields (`metrics_30d`, `recovered_7d`). |
| Analytics period names (week 7, month 30, quarter 90, year 365), daily/weekly report windows, analytics preset buttons | Definitions of the words, not choices. |
| Admin API query defaults: `GET /admin/audit-logs/security-alerts` look-back 24 h, `GET /admin/marking-code-task/stats` 7 days | Defaults of a query parameter the caller can send. They decide what a list shows first, not how the business runs. |
| `AnalyticsService.get_sales_analytics` / `get_customer_analytics` 90-day no-dates fallbacks | A quarter, not the dashboard period: every caller (`/api/v1/analytics/*`, the business reports) sends its own dates, so they never apply today. Merging them onto `ADMIN_DASHBOARD_DEFAULT_DAYS` (30) would change zero-rows behaviour. |
| `ROUTE_EXACT_SOLVER_MAX_STOPS`, `route_solver` restarts / move budget / seed / passes, `MAX_PRECHECK_ROUNDS` | Solver effort. Run time grows fast; benchmark on the Pi first (`scripts/benchmark_route_solver.py`). |
| `_OSRM_SELFHOSTED_TIMEOUT_SECONDS`, `_OSRM_SELFHOSTED_RETRY_CONFIG`, `_MIN_REAL_CELL_RATIO`, `MAPS_REQUEST_TIMEOUT`, backend HTTP retry and circuit-breaker defaults, staff webhook HTTP timeout and push retries, bot product image download timeout, `shared_place` `QUESTION_FETCH_TIMEOUT_S` | Transport timeouts and retries sized against task time limits. A high map timeout once hung the optimize task. |
| `address_guard` `PIN_CHANGED_TOLERANCE_M`, `MAX_CANDIDATES` | A float-noise epsilon and the length of a prompt list. |
| `CLICK_FISCALIZATION_TASK_RETRY_DELAY_SECONDS` (60 s, `payment_fiscalization_service.py`) | One constant for the fiscalization tasks' Celery retry delay and the failed receipt's `next_retry_at` admins see (owner decision 41); cleared once the last retry has failed. A retry policy sized against the task limits, kept in code. |
| support `PREVIEW_LEN`, `MERGE_PREVIEW_MAX_ENTRIES`, deliberate per-panel sizes (loyalty members 10, bottle ledger 50, suggestions 20, marking codes 25), react-query `staleTime`, admin map zooms, website map fallback and zooms, toast and skeleton timings, payment-pending first-check and redirect pauses, `HISTORY_MORE_PAGES` | Layout and presentation details. |
| `van_stock_service._lawyer_note` one-month threshold | Follows a reported legal rule. |

### 2.10 Content, not settings

| Name | Why |
|---|---|
| `DELIVERY_STATEMENT`, `DELIVERY_STATEMENT_REVIEWED_ON`, `DELIVERY_COVERAGE_SUMMARY`, `DELIVERY_COVERAGE_REGION_NOTE` | Native-reviewed public copy in three languages, pinned by tests. Owner question raised on the coverage text. |
| `WELL_DEPTH_METRES`, `TREATMENT_STAGES`, `MINERAL_PROFILE` | Product facts also written into seeded translations. |
| `llms.txt` districts, bottle sizes, stage prose, site URLs; the Google/Yandex map-search links (`frontend/routes.py` constants) | Public content and domain literals. The map searches are only the fallback: once `COMPANY_GOOGLE_BUSINESS_URL` / `COMPANY_YANDEX_BUSINESS_URL` are set, `/llms.txt` links the listings, and it reads the support email and Wikidata id from settings (owner decision 34). |
| Brand and presentation literals (theme colour, font, share endpoints) | Design decisions. |
| `scripts/seed_blog_milestone_2.py` `DEFAULT_LANGUAGE` | The language that seed's own article is written in. |
| customer bot referral link `https://t.me/<bot.username>` | Built from the running bot's own name. |

### 2.11 Outside the app

| Name | Why |
|---|---|
| OSRM container image tag, `--max-table-size`, memory; OSRM map source (`PBF_URL`) | Docker-compose settings. Map upgrades stay manual (`scripts/prepare_osrm_data.sh`). |
| nginx rate-limit zones, body size, timeouts, workers, cache expiry | Need an nginx reload. |
| Postgres and Redis server tuning (`redis/redis.conf`), container resource limits, log rotation | Server and compose settings. |
| Prometheus alert thresholds, Alertmanager timings, Loki retention, scrape intervals | Monitoring YAML. |
| Script-only toggles: `INDEXNOW_DRY_RUN`, `D9_CSV`, `D9_DAYS`, `VERIFY_ORDER_NUMBER`, `VERIFY_PAYMENT_ID` | Per-run inputs of one-off scripts. |

### 2.12 Kept as they are (owner decisions and open questions)

Today's behaviour is kept. The owner decided the first row on 2026-12-14; the others are still open questions.

| Name | Why |
|---|---|
| `TAX_COMMITTEE_UTILISATION_ENABLED`, `TAX_COMMITTEE_UTILISATION_DELAY_SECONDS` | Payment-time utilisation still follows these env values. The Marking codes page fields with the same names drive only the pool task. Owner decision 12: keep the split for now and unify it later as its own change. |
| `NotificationChannel` `rate_limit_per_hour`, `priority`, `requires_confirmation`, `provider_settings` | Unread DB columns. Dropping them needs a migration. |
| Health endpoint version string `'1.0.0'` | Should report the release. |

### 2.13 Code values the owner took off the page (2026-12-14)

| Name | Why |
|---|---|
| `QUICK_REORDER_DEFAULT_COUNT` (5) and `QUICK_REORDER_MAX_COUNT` (10), `business_app/services/cart_service.py`: how many "Your usual" suggestions `GET /orders/quick-reorder` lists when the caller names no `limit`, and the most it may ask for | Owner decision 33: they were the settings `REORDER_SUGGESTION_DEFAULT_COUNT` / `_MAX_COUNT`, but the customer bot always asks for one, so neither number changes anything anyone sees. Add them back with a website or partner app. The history window stays a setting. |
| `ReviewService` `auto_approve_threshold` (3) and `max_photos` (5), `business_app/services/review_service.py` | Owner decision 24: they were the settings `REVIEW_AUTO_APPROVE_THRESHOLD` / `REVIEW_MAX_PHOTOS` (and the Engagement section "Product reviews"). No client posts product reviews, and `POST /api/v1/products/<id>/reviews` saves the review and then answers 500 (`ReviewSerializer` reads `pros` / `cons`, which reviews lack; so at HEAD too). Put them back on the page with a review feature. |

## 3. Removed because nothing read them

Each name below was checked with grep: no reader is left in the backend, bots, admin UI, scripts or env templates.
Some still appear in tests that assert they are gone.

### Bots

| Name | Where it lived |
|---|---|
| Customer `BusinessAPIConfig` endpoint fields (`auth/products/orders/payments/delivery/subscriptions/loyalty/analytics_endpoint`) | `telegram_bot/config.py` |
| `TimezoneConfig` (default timezone, display formats) | `telegram_bot/config.py`, `staff_bot/config.py` |
| `FeatureConfig` (19 `enable_*` flags), the `ENABLE_*` lines, and the unused `is_business_hours()` that read it | `telegram_bot/config.py`, `telegram_bot/utils.py`, `telegram_bot/.env.example` |
| `PaymentConfig` (the bot's copy of the Payme/Click keys) and its env lines | `telegram_bot/config.py`, `telegram_bot/.env.example` (the backend still reads these keys) |
| `SecurityConfig.jwt_expiry_hours`, `jwt_refresh_expiry_days`, `max_login_attempts`, `login_lockout_duration`, `encrypt_personal_data`, `encryption_key` (and the bot's `ENCRYPTION_KEY` read) | `telegram_bot/config.py`, `staff_bot/config.py` |
| `SentryConfig` (Sentry starts from env in `bot.py`) | both bot `config.py` files |
| `DatabaseConfig.max_overflow`, `pool_recycle` | both bot `config.py` files |
| `RedisConfig` `socket_timeout`, `socket_connect_timeout`, `encoding`, `decode_responses` | both bot `config.py` files |
| Staff `TelegramConfig.rate_limit_enabled/requests/window`; customer `TelegramConfig.support_chat_id` | `staff_bot/config.py`, `telegram_bot/config.py` |
| `STAFF_NEW_ORDER_NOTIFY`, `STAFF_LOCATION_INTERVAL`, `STAFF_POOL_REFRESH`, the staff bot's env read of `STAFF_MAX_ACTIVE_DELIVERIES`, and the `StaffConfig` class | `staff_bot/config.py`, `staff_bot/logging_config.py`. The later Settings key of the same name (default limit for a new driver) is gone too: see Sales and staff below. |
| `ROUTE_CARD_REPOST_GAP_MESSAGES` and `_repost_gap_messages()` | `staff_bot/handlers/delivery/route_card.py` |

### Company and email

| Name | Where it lived |
|---|---|
| `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USE_TLS`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_BACKEND`, `MAIL_FILE_PATH`, `MAIL_SUBJECT_PREFIX`, `MAIL_SUPPRESS_SEND` | `business_app/config/*.py`. Brevo sends every email. |
| The unused Flask-Mail extension (`Mail()`, `mail.init_app`) and its `Flask-Mail` pin | `business_app/__init__.py`, `requirements.txt`, `mypy.ini` |
| `COMPANY_PINFL` | `.env.example` |
| `SUPPORT_PHONE` / the `support_contact` template field (always empty) | `business_app/tasks/notification_tasks.py` |

### Orders and subscriptions

| Name | Where it lived |
|---|---|
| `FREE_DELIVERY_THRESHOLD` | `production.env.example` (untracked `.env.*` copies are listed below) |
| `SUBSCRIPTION_BILLING_DAY` and `SubscriptionService.billing_day` | `business_app/config/base.py`, `subscription_service.py`, `production.env.example` |
| `SUBSCRIPTION_FAILED_PAYMENT_MAX_ATTEMPTS` | `shared/business_config.py`, `business_app/config/base.py` |
| `SUBSCRIPTION_TRIAL_DAYS` | `production.env.example` |
| The express 2-hour slot filter (a branch no caller reached) | `DeliveryService.get_available_time_slots` |
| `auto_confirm_order_task` and `OrderService._schedule_auto_confirmation` (it carried a second, 10-minute auto-confirm delay) | `business_app/tasks/order_tasks.py`, `business_app/services/order_service.py` |
| `OrderValidator` class | `business_app/utils/validators.py` |
| `validate_quantity(max_qty=100)` | `staff_bot/utils/validators.py` |
| `send_order_followup` (3 days) and `cleanup_old_orders` (730 days; it set a column the model does not have) | `business_app/tasks/order_tasks.py` |
| The emergency-order feature (owner decision 6, 2026-12-14): `POST /api/v1/orders/emergency` (it saved the order, then crashed on a delivery writer that never existed), `OrderService.validate_user_emergency_order_access`, its 30 s auto-assign countdown, the settings `EMERGENCY_DELIVERY_FEE` (never charged), `EMERGENCY_DELIVERY_HOURS`, `EMERGENCY_ORDER_DAILY_LIMIT` and `EMERGENCY_ORDER_RATE_LIMIT` (Security), and the never-queued task `send_emergency_notification` (no message could be waiting, so no shim is kept). `orders.is_urgent` and `DeliveryType.EMERGENCY` stay: old rows still render, and the admin priority flag reads `is_urgent`. | `business_app/api/orders.py`, `business_app/services/order_service.py`, `shared/settings/defs/orders.py`, `shared/settings/defs/security.py`, `shared/business_config.py`, `business_app/config/base.py`, `business_app/tasks/notification_tasks.py` |
| `DELIVERY_ZONES`, the zone fee table (0 / 3000 / 5000, never charged), and the `delivery_zones` list and emergency fields of `GET /api/v1/delivery/zones` (owner decision 41). The route keeps `coverage_info` (the flat fee; its delivery range went on 2026-12-14, see Delivery below). | `business_app/utils/constants.py`, `DeliveryService.get_delivery_zones` / `_get_delivery_zone`, `MapsService.get_delivery_zones` |
| `GET /api/v1/orders/delivery-slots` and its fixed "20 per slot" (`DeliveryService.get_available_time_slots`, `_check_slot_capacity`, `serialize_delivery_slot`; owner decision 41). Each slot's own `max_orders` on Delivery time slots is the one capacity rule. | `business_app/api/orders.py`, `business_app/services/delivery_service.py`, `business_app/serializers/order_serializers.py` |
| The old `order_validators.py` (`OrderInputValidator` and helpers, no production importer; its limits contradicted the live rules) and its tests (owner decision 41) | `business_app/utils/order_validators.py` |
| `AssignDeliveryRequest` (an unused serializer; owner decision 41) | `business_app/serializers/delivery_serializers.py` |

### Delivery

| Name | Where it lived |
|---|---|
| `DELIVERY_RADIUS_KM` (Settings > Delivery, "Delivery range from the city centre"). It was read, but removed on owner decision 2026-12-14: the delivery zone `TASHKENT_POLYGON` is the only delivery-zone rule. A circle cannot describe the zone; at 50 km it refused nothing, at 20 km it refused orders to the zone's outer part after checkout. Delivery creation now checks the address against the zone instead (an address with no pin is refused there, as before), `max_delivery_distance` left `GET /api/v1/delivery/zones`, and the unused helper `is_within_delivery_radius` went too. A Pi `.env` line for it is now inert. | `shared/settings/defs/delivery.py`, `scripts/ui_settings_translations/delivery.py`, `business_app/config/base.py`, `.env.example`, `production.env.example`, `DeliveryService.max_delivery_distance`, `business_app/api/delivery.py`, `business_app/utils/helpers.py` |

### Payments

| Name | Where it lived |
|---|---|
| `CLICK_DELIVERY_FISCAL_NAME`, `_BARCODE`, `_SPIC`, `_PACKAGE_CODE`, `_UNITS`, `_VAT_PERCENT` | commented lines in `.env.example` |
| `COD_RECONCILIATION_CUTOFF_LOCAL` | `business_app/config/base.py`, `.env.example`, `production.env.example` |
| Celery rate limits for `process_payment_webhook` (60/m) and `send_emergency_notification` (10/m). Nothing ever queues these tasks. | `business_app/tasks/celery_app.py` |
| The never-queued task `process_payment_webhook` itself (owner decision 41, 2026-12-14). Nothing ever published it, so no shim is kept. | `business_app/tasks/payment_tasks.py` |
| `PAYMENT_TIMEOUT_MINUTES` (Click link lifetime, 60) and its "reconcile after < link lifetime" rule (owner decision 25, 2026-12-14). It only stamped `payments.payment_link_expires_at`, which nothing acted on; Click and Payme links no longer stamp it and the admin payment API no longer shows it (the column stays for old rows). A Pi `.env` line for it is now inert. | `shared/settings/defs/payments.py`, `business_app/config/base.py` |
| The per-method `min_amount` / `max_amount` / `processing_fee` figures of `GET /payments/methods` (owner decision 41). None was ever enforced or read by a client. | `shared/payment_methods.py`, `PaymentMethodInfoSchema` |
| `Payment.is_expired()` and `PaymentLinkSchema` (with its `expires_at`), unused once `PAYMENT_TIMEOUT_MINUTES` went (owner decision 25) | `business_app/models/payment.py`, `business_app/serializers/payment_serializers.py` |

### Engagement

| Name | Where it lived |
|---|---|
| `REFERRAL_BONUS_POINTS` | `.env.example`, `production.env.example` |
| `LOYALTY_REDEMPTION_RATIO` | `production.env.example` |
| `LoyaltyService.get_action_points`, with its engagement-action points table (social share 50, review 100, survey 75, app install 100, newsletter 25). No production caller; its tests moved onto the real referral and birthday getters (owner decision 41). | `business_app/services/loyalty_service.py` |
| `ReviewService.update_review` and `review_edit_window_hours` (24 h). No route called it (owner decision 41). | `business_app/services/review_service.py` |
| The "rate your delivery" task `request_delivery_feedback_task`, its 60-minute delay and its `.delay()` call. It always failed with a `TypeError`, so it never sent anything; there was no beat entry, setting or template (owner decision 13). No task-name shim: only a message queued in the last moment before the deploy could arrive, and it would be dropped with one "unregistered task" log line. | `business_app/tasks/delivery_tasks.py` |

### Sales and staff

| Name | Where it lived |
|---|---|
| The driver delivery limit (owner decision 16, 2026-12-14): the admin reassign's cap, the setting `STAFF_MAX_ACTIVE_DELIVERIES` ("Default delivery limit for a new driver"), the driver form's limit field and the assign dialog's "count/limit" (`useDriverDeliveryLimit`). Self-claim never had a cap, so both paths now follow one rule. The `delivery_persons.max_concurrent_deliveries` column stays (no migration): old rows keep their value, the admin driver API still returns it, and nothing writes or enforces it. | `business_app/services/admin_delivery_service.py`, `business_app/services/staff_service.py`, `business_app/models/delivery.py`, `shared/settings/defs/sales_staff.py`, `admin_ui/src/hooks/useDriverDeliveryLimit.js`, `admin_ui/src/pages/DeliveryPersons.js`, `admin_ui/src/components/AssignDeliveryModal.js` |
| `STAFF_NOTIFICATION_TYPES` | `shared/staff_constants.py` |
| `InventoryService.min_stock_level_percentage` (read a config key nothing defined) | `business_app/services/inventory_service.py` |

### Security

| Name | Where it lived |
|---|---|
| `validate_password_strength` and `_WEAK_PASSWORD_PATTERNS` (a third copy of the 8-character rule) | `shared/validators.py` |
| `SecurityValidator.validate_password_strength`, `SecurityValidator.WEAK_PASSWORDS` and the `validate_password_strength` route decorator (stricter checks no route used; owner decision 41, 2026-12-14) | `business_app/utils/security_validators.py` |
| `SecurityValidator.VALID_LANGUAGES`, `VALID_CURRENCIES`, `VALID_TIMEZONES` | `business_app/utils/security_validators.py` |
| `FileValidator.MAX_FILE_SIZES` and `_get_max_file_size`, per-type ceilings above the real limit; every file is now held to `MAX_CONTENT_LENGTH` (owner decision 41) | `business_app/utils/file_validation.py` |
| `SessionCleanupService.orphaned_data_threshold` | `business_app/services/session_cleanup_service.py` |
| Whole module `file_upload_security.py` | `business_app/config/` |
| `MAX_FILE_SIZE`, `ALLOWED_IMAGE_EXTENSIONS` | `business_app/utils/constants.py` |
| `RATE_LIMIT_ENABLED`, `RATE_LIMIT_WINDOW` | `production.env.example`; the wrongly named copies in `telegram_bot/.env.example` now point to Settings > Bots |
| `RATE_LIMITS` table, `RateLimitDecorators`, `get_user_identifier` | `business_app/utils/rate_limiting.py` |
| `SendNotificationRequest`, `BulkNotificationRequest` (unused copies of recipient caps) | `business_app/serializers/notification_serializers.py` |
| `PhoneRegistrationInitResponse` | `business_app/serializers/auth_serializers.py` |
| Flask config copies of `PASSWORD_MIN_LENGTH`, `OTP_EXPIRY_SECONDS`, `PHONE_OTP_EXPIRY`, `PHONE_OTP_RESEND_COOLDOWN`, `PHONE_OTP_MAX_ATTEMPTS`, `PHONE_OTP_LOCKOUT_DURATION` (the settings themselves remain) | `business_app/config/base.py`, `production.py`, `staging.py`, `testing.py` |
| Ignored lines `MAX_LOGIN_ATTEMPTS=5`, `LOCKOUT_DURATION=1800`, `JWT_ACCESS_TOKEN_EXPIRES`, `JWT_REFRESH_TOKEN_EXPIRES` (the production config sets its own values) | `production.env.example` |

### System

| Name | Where it lived |
|---|---|
| `TELEGRAM_ADMIN_CHAT_ID` | `business_app/config/base.py`, `.env.example` |
| `ADMIN_CHAT_IDS` | `production.env.example`, `telegram_bot/.env.example` |
| `BABEL_DEFAULT_LOCALE`, `BABEL_DEFAULT_TIMEZONE` (Flask-Babel is not installed) | `business_app/config/base.py`, `cli/timezone_commands.py` |
| `CELERY_TIMEZONE`, `CELERY_TASK_SERIALIZER`, `CELERY_ACCEPT_CONTENT`, `CELERY_RESULT_SERIALIZER` | `production.env.example` |
| `TWO_FACTOR_REQUIRED` | `business_app/config/production.py` |
| `FEATURE_FLAGS` (`ALLOW_REGISTRATION`, `ALLOW_PAYMENTS`, `MAINTENANCE_MODE`), its print and its env warnings | `production.py`, `testing.py`, `cli/config.py`, `utils/env_validator.py` |
| `MAX_DELIVERY_TIME_HOURS` | `base.py`, `.env.example`, `production.env.example` |
| `API_PREFIX`, `API_DOCS_URL` env lines (the config hard-codes both) | `production.env.example` |
| `CACHE_DEFAULT_TIMEOUT` (the Flask-Caching object is never used) | `base.py`, `production.py`, `testing.py` |
| `METRICS_ENABLED`, `METRICS_ENDPOINT`, `HEALTH_CHECK_ENABLED`, `HEALTH_CHECK_ENDPOINT`, `ANALYTICS_ENABLED`, `PERFORMANCE_MONITORING` | config classes and `production.env.example` |
| `AUDIT_LOG_ENABLED`, `AUDIT_LOG_ARCHIVE_ENABLED`, `AUDIT_LOG_ARCHIVE_FORMAT`, and `archive_old_audit_logs_task` | `base.py`, `business_app/tasks/audit_tasks.py` |
| `ENABLE_VOICE_MESSAGES`, `ENABLE_LOCATION_SHARING`, `ENABLE_SUBSCRIPTIONS`, `ENABLE_LOYALTY_PROGRAM`, `ENABLE_ADMIN_PANEL` | `production.env.example`, `telegram_bot/.env.example` |
| `DEFAULTS` dict | `business_app/utils/constants.py` |
| `generate_product_performance_analysis`, `update_geographic_analytics` | `business_app/tasks/analytics_tasks.py` |
| `cleanup_old_analytics_data`, `generate_subscription_churn_prediction` and its helper `_calculate_subscription_churn_risk`. Never in the beat schedule and never queued, so no shim (owner decision 41). | `business_app/tasks/analytics_tasks.py`, `business_app/tasks/subscription_tasks.py` |
| `ProductService.default_per_page` and `cache_ttl` (never read; `max_per_page` stays), and the unused `BulkActionRequestSchema` (owner decision 41) | `business_app/services/product_service.py`, `business_app/serializers/admin_serializers.py` |
| `TranslationService.cache_timeout` (marked deprecated) | `business_app/utils/translations.py` |
| Website session monitor (`validateSession`, `startSessionMonitoring`; it could never start) | `business_app/static/js/pages/base.js` |
| `REACT_APP_ENVIRONMENT`, `REACT_APP_TIMEZONE_OFFSET`, `REACT_APP_API_URL`, `REACT_APP_APP_NAME`, `REACT_APP_VERSION` | admin UI blocks of the docker-compose files |
| `VITE_ENABLE_ANALYTICS`, `VITE_ENABLE_NOTIFICATIONS`, `VITE_ENABLE_EXPORT`, `VITE_APP_NAME`, `VITE_VERSION` | `admin_ui/.env.example`, `docker-compose.secrets.yml` |
| `CURRENCY`, `POLL_INTERVALS`, `UI_DELAYS` | `admin_ui/src/utils/constants.js` |
| `is_business_hours` and `get_next_business_day` (09:00-21:00 in UTC hours) | `business_app/utils/helpers.py` |
| `QueryProfiler` / `profile_query` and its own 1.0 s slow-query check (a second copy of the rule now in `SLOW_QUERY_THRESHOLD_SECONDS`) | `business_app/utils/query_optimization.py` |

### Dead lines left in untracked env files

The repo does not track these files, so they were not edited. The lines do nothing and can be deleted by hand:

* `.env`: `TELEGRAM_ADMIN_CHAT_ID`, `MAIL_DEFAULT_SENDER`, `COMPANY_PRICE_RANGE`, `MAX_DELIVERY_TIME_HOURS`,
  `LOYALTY_POINTS_RATIO`, `REFERRAL_BONUS_POINTS`, `SUBSCRIPTION_TRIAL_DAYS`, `SUBSCRIPTION_BILLING_DAY`,
  `CELERY_TIMEZONE`, the five `ENABLE_*` lines, `RATE_LIMIT_ENABLED`, `RATE_LIMIT_WINDOW`.
* `.env.production`: `TELEGRAM_ADMIN_CHAT_ID`, `MAIL_DEFAULT_SENDER`, `FREE_DELIVERY_THRESHOLD`,
  `SQLALCHEMY_POOL_SIZE`, `SQLALCHEMY_MAX_OVERFLOW`.
* `.env.development`: `MAIL_BACKEND`, `MAIL_FILE_PATH`, `MAIL_DEFAULT_SENDER`, `FREE_DELIVERY_THRESHOLD`.
* `.env.staging`: `MAIL_BACKEND`, `MAIL_SUBJECT_PREFIX`, `MAIL_DEFAULT_SENDER`, `TELEGRAM_ADMIN_CHAT_ID`,
  `FREE_DELIVERY_THRESHOLD`.
* `admin_ui/.env.production`: `VITE_SECURE_COOKIES`, `VITE_SESSION_TIMEOUT`.
* The production host's env, if set: `ROUTE_CARD_REPOST_GAP_MESSAGES`, `STAFF_MAX_ACTIVE_DELIVERIES`,
  `EMERGENCY_DELIVERY_FEE`, `PAYMENT_TIMEOUT_MINUTES`, `COMPANY_ADDRESS` (copy its text into the address parts first;
  deploy runbook §1b). The full list is pre-deploy check 11 in `docs/settings_owner_decisions.md`.

## 4. Merged duplicates

Two or more copies of one rule became one key. With zero rows the kept key has the same value the copies had.

| Old name or copy | Kept key |
|---|---|
| `COMPANY_ADDRESS` (the one-line email-footer address) | Built from `COMPANY_STREET_ADDRESS`, `COMPANY_CITY`, `COMPANY_POSTAL_CODE`, `COMPANY_COUNTRY_CODE` by `company_address_line` (`business_app/utils/company_address.py`; owner decision 39). The setting and its env lines in `.env.example`, `production.env.example` and `scripts/deploy-secrets.sh` are gone. |
| `_identity_record_links` (the feeds' four-link subset) and `/contact`'s own `sameAs` set | `_brand_same_as_links` in `business_app/frontend/routes.py`: one list for the pages, `products.json`, `loyalty.json` and `/contact` (owner decision 35) |
| `COMPANY_INSTAGRAM_HANDLE` | `COMPANY_INSTAGRAM_URL` (the handle is worked out from the URL) |
| `COMPANY_TELEGRAM_CHANNEL_HANDLE` | `COMPANY_TELEGRAM_CHANNEL_URL` (same) |
| `COMPANY_TELEGRAM_BOT_HANDLE` | `COMPANY_TELEGRAM_BOT_URL` (same) |
| `TELEGRAM_BOT_USERNAME` as the Payme return link, with its stale `'BlueStreamWaterBot'` fallback | `COMPANY_TELEGRAM_BOT_URL`. The env var now only seeds that URL's default. |
| `MAIL_DEFAULT_SENDER` | `BREVO_SENDER_EMAIL` |
| `INDEXNOW_SCHEDULED_TTL_SECONDS` | `INDEXNOW_COUNTDOWN_SECONDS` (the TTL is 2 x the countdown, so 120 s at zero rows) |
| `LOCATION_FRESH_DEFAULT_SECONDS` | `DRIVER_LOCATION_FRESH_SECONDS` |
| `LOCATION_MAX_ACCURACY_DEFAULT_METERS` | `DRIVER_LOCATION_MAX_ACCURACY_METERS` |
| `_TRAFFIC_TTL_DEFAULT`, `_STATIC_TTL_DEFAULT`, `_LIVE_ORIGIN_TTL_DEFAULT` (`distance_matrix.py`) | `MATRIX_CACHE_TTL_TRAFFIC_SECONDS`, `MATRIX_CACHE_TTL_STATIC_SECONDS`, `MATRIX_LIVE_ORIGIN_TTL_SECONDS` |
| `COMMITTED_STOP_MAX_AGE_HOURS` inline fallback 12 (never applied) | `COMMITTED_STOP_MAX_AGE_HOURS` (48) |
| Inline fallbacks of `ROUTE_OPTIMIZE_DEBOUNCE_SECONDS`, `ROUTE_OPTIMIZE_MIN_MOVE_METERS`, `ROUTE_SERVICE_TIME_MINUTES`, `DRIVER_LOCATION_NUDGE_SECONDS`, `ROUTE_DIVERSION_MIN_GAIN_MINUTES` | the same keys |
| `location_nudge.MAX_BACKOFF_EXPONENT` | `DRIVER_LOCATION_NUDGE_MAX_DOUBLINGS` |
| `NOTE_MAX_CHARS` aliases (backend and staff bot) | `SHARED_PLACE_DRIVER_NOTE_MAX_CHARS` |
| Admin delivery "due within 2 h" literal | `DELIVERY_PRIORITY_SOON_HOURS` |
| Admin map centre literals (`OperationsMap.jsx` `CENTER`, `DeliveryMap.js` `DEFAULT_CENTER`) | `MAP_CENTER_LATITUDE`, `MAP_CENTER_LONGITUDE` |
| `DEFAULT_EDIT_WINDOW_HOURS` | `ORDER_EDIT_WINDOW_HOURS` |
| `DEFAULT_CASH_EDIT_WINDOW_HOURS` | `CASH_EDIT_WINDOW_HOURS` |
| `CartService.standard_delivery_fee` (a cached copy) | `DEFAULT_DELIVERY_FEE` |
| The price-change switch's private clear of the featured/popular product caches | `clear_cached_product_lists()` (`product_service.py`), also called by every admin product write (owner decision 27) |
| `CHECKOUT_WINDOWS` tuple (`delivery_window.py`) and the admin UI `WINDOW_PRESETS` copy | `CHECKOUT_WINDOWS` |
| "Your usual" quick-reorder history copies: `GET /orders/quick-reorder`'s 90 days, `CartService.get_quick_reorder_suggestions`'s default, and the customer bot's `period_days=90` on every call (`telegram_bot/api_client.py`) | `REORDER_SUGGESTION_HISTORY_DAYS`. A value the client sends still wins. The counts (5 listed, at most 10) are code values again: §2.13. |
| Website shop page size 12 and the empty-search fallback's `.limit(12)` | `WEB_CATALOGUE_PAGE_SIZE` |
| Order anomaly "more than 3 orders an hour" literal | `ORDER_ANOMALY_MAX_ORDERS_PER_HOUR` |
| `PriceChange` model `DEFAULT_REMINDER_LEAD_DAYS` / `DEFAULT_COURTESY_DAYS` and the admin form's `INITIAL_*` copies | `PRICE_CHANGE_DEFAULT_REMINDER_LEAD_DAYS`, `PRICE_CHANGE_DEFAULT_COURTESY_DAYS` |
| `CLICK_TIMEOUT_SECONDS` config attribute | `CLICK_MERCHANT_API_TIMEOUT_SECONDS` (the old env name is still read as a fallback) |
| `CLICK_WEBHOOK_IPS` (defined nowhere) | `CLICK_CALLBACK_ALLOWLIST` |
| Payme payment-link 12-hour literal | derived from `PAYME_TIMEOUT_MS` (env, see 2.7) |
| `PaymentFiscalizationService.OFD_RETRY_DELAY_SECONDS` / `OFD_RETRY_MAX_ATTEMPTS` | `CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS`, `CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS` |
| Failed receipt's `next_retry_at` +5 min and the fiscalization tasks' own retry delay | `CLICK_FISCALIZATION_TASK_RETRY_DELAY_SECONDS` (60 s, code; §2.9; owner decision 41) |
| `ADMIN_PRODUCT_IMAGE_MAX_MB` (5 MB, the admin photo picker's own limit) | `MAX_CONTENT_LENGTH` (the server's real upload limit, 10 MB in production), now published to the admin UI (owner decision 40b) |
| Tax Committee 180-day expiry fallback and the `Product.expire_days` column default | `TAX_COMMITTEE_DEFAULT_EXPIRE_DAYS` (a product's own value still wins) |
| `CashCollectionService.COD_ACTIVE_DEBT_LIMIT` class copy | `COD_ACTIVE_DEBT_LIMIT` |
| Driver reconciliation "7 days" and "2 mismatches" literals | `DRIVER_CASH_MISMATCH_WINDOW_DAYS`, `DRIVER_CASH_MISMATCH_MIN_SESSIONS` |
| `MARKING_CODE_TREND_WINDOW_DAYS`, `_RUNWAY_DAYS`, `_SAFETY_MULTIPLIER`, `_TARGET_MIN`, `_TARGET_MAX`, `_LOW_WATER_RATIO`, `_UTILISATION_BATCH_SIZE` env seed copies | the Marking codes page row (`/marking-codes`); the model defaults equal the old env defaults |
| `LOYALTY_POINTS_RATIO` | `LoyaltyProgram.uzs_per_point` on Loyalty programs (`/loyalty/programs`) |
| Loyalty inline fallbacks 250 / 365 / 50 / 25 (service, cart, website, guide page, admin create), the admin create endpoint's surprise literals, and the Loyalty programs page's "Create Program" form values | one model default per `LoyaltyProgram` column. `LoyaltyProgram.new_program_defaults()` reads them off the columns; the admin create endpoint fills a missing field from it, and `GET /admin/loyalty/programs` publishes it as `meta.new_program_defaults`, which the form starts from. With no program or an empty referral/birthday field, the grants and the public guide both use `program_bonus()` (50 / 25; owner decision 15) |
| `send_windows.IN_CONVERSATION` (an import-time copy) | `ADDRESS_REMINDER_WINDOW_START`, `ADDRESS_REMINDER_WINDOW_END`, `ADDRESS_REMINDER_NIGHT_SEND` |
| Staff earnings `LIST_CAP`, `PIPELINE_SIZE`, `AGENT_PENALTIES_SIZE` | `SALES_PAY_LIST_SHOWN` |
| `ORDER_QTY_CHOICES` (an alias of `STOCK_QTY_CHOICES`) | `SALES_STOCK_QTY_CHOICES` |
| Visits page `DEFAULT_WINDOW_DAYS` and the sales report routes' default 7 days | `SALES_REPORT_DEFAULT_DAYS` (the page keeps 7 only as a fallback until settings load) |
| `REFRESH_TOKEN_LIFETIME_DAYS` and `TokenManager.REFRESH_TOKEN_LIFETIME_DAYS` (a second, disagreeing refresh lifetime in the bots) | `JWT_REFRESH_TOKEN_EXPIRES` (bots now trust the token's own expiry) |
| `AuthService.PHONE_OTP_*` class copies | `PHONE_OTP_EXPIRY`, `PHONE_OTP_RESEND_COOLDOWN`, `PHONE_OTP_MAX_ATTEMPTS`, `PHONE_OTP_LOCKOUT_DURATION` |
| Customer bot `RateLimiter._FAIL_ALERT_COOLDOWN_SECONDS` | `REDIS_FAILURE_ALERT_COOLDOWN_SECONDS` |
| Customer bot token-refresh lock `ex=10` and the staff `TokenManager` class copy (30) | `REFRESH_LOCK_TTL_SECONDS` = 30 in `shared/bot_token_recovery.py` (§2.6; owner decision 40g) |
| Per-site `DEFAULT_LANGUAGE` fallbacks (`'uz'` / `'en'`), the bots' `LocalizationConfig.default_language`, the env read in `shared/i18n_rendering.py`, and `EmailTemplateService.DEFAULT_LANGUAGE = 'en'` (email fallback for unsupported codes; owner decision 40d) | `DEFAULT_LANGUAGE` |
| Bots' `LocalizationConfig.fallback_language` | `FALLBACK_LANGUAGE` |
| Bots' `BusinessAPIConfig.max_retries` and the API clients' copies | `BUSINESS_API_MAX_RETRIES`. Both bots now read it as retries after the first try (owner decision 40f), so the staff bot makes one more call than before. |
| `STAFF_BOT_TELEGRAM_RETRY_ATTEMPTS` (total tries, default 2) | `STAFF_BOT_TELEGRAM_MAX_RETRIES` (retries after the first, default 1): renamed to count like `BUSINESS_API_MAX_RETRIES`; still 2 tries at zero rows |
| Analytics "inactive customer 30 days" copies (serializer default, `Analytics.js`) | `ANALYTICS_INACTIVE_CUSTOMER_DAYS` |
| Loyalty tier window wording: the bot's fixed `telegram.loyalty.qualifying_12m` ("Last 12 months") and the downgrade message's `_LOYALTY_TIER_WINDOW_LABELS` | `tier_window_period()` (`loyalty_service.py`), published as `qualifying_window` on `GET /api/v1/loyalty/points`; both render the seeded `telegram.loyalty.qualifying_window.*` rows (owner decision 31) |
| Demand forecast 30-day copies (incl. the admins' forecast notice "30 days" and its `/ 30` daily average) | `DEMAND_FORECAST_DAYS` |
| Admin analytics' 30-day no-dates defaults (`/admin/payments/analytics`, `/reviews/analytics`, `/delivery-routes/analytics`, `/reports/generate`, `AdminLoyaltyService.get_analytics`, `AnalyticsService` `default_period_days` / delivery analytics / business report) | `ADMIN_DASHBOARD_DEFAULT_DAYS` (`AnalyticsService.default_period_start`) |
| Revenue forecast 90-day copies (`adminService.getRevenueForecast`, `api/analytics.py`) | `REVENUE_FORECAST_DAYS` |
| Audit-log cleanup values in the beat kwargs and the task signature | `AUDIT_LOG_RETENTION_DAYS`, `AUDIT_LOG_BATCH_SIZE`, `AUDIT_LOG_PRESERVE_CRITICAL` |
| `PER_PAGE = 20` copies (van stock tabs, grouped addresses, driver expenses, bottle tracking, subscriptions, sales agents, operators) and the `DEFAULT_PAGE_SIZE` export | `ADMIN_DEFAULT_PAGE_SIZE` |
| 19 `conversation_timeout=300` literals in the staff bot | `STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS` |

Not merged, on purpose: `BASKET_ITEMS_MAX` stays its own setting (Sales and staff). It was briefly merged into
`MAX_ORDER_ITEMS`; that was reverted to keep today's behaviour. Owner decision 17 (2026-12-14) keeps it separate and
adds a rule: it can never be saved below `MAX_ORDER_ITEMS`.

## 5. How to add a new setting

1. Read the docstring at the top of `shared/settings/registry.py`. It is the full recipe: where the `SettingDef`
   goes (`shared/settings/defs/<group>.py`), how to keep today's value as the default, `apply="restart"`,
   beat schedules, rate-limit strings, two-setting rules (`validate` + `depends_on`), warnings, and publishing to
   the admin UI with `client=True`.
2. Make every reader go through the store (`get_setting("KEY")` at the point of use, or `current_app.config`
   in the backend), and delete any per-call-site fallback literal.
3. Add the Uzbek and Russian label, description and warning in `scripts/ui_settings_translations/<group>.py`.
   The seed stops if a registered setting has no uz/ru copy.
4. Seed the translations. `scripts/` is not in the image, so copy it in first:

       docker compose exec -T business_app rm -rf /tmp/scripts
       docker compose cp scripts business_app:/tmp/scripts
       docker compose exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/seed_ui_settings_translations.py

   Run the same three lines on production after deploy.
5. Test it through `PATCH /api/v1/admin/settings` and then the real reader, as the docstring says.
6. If you decide a value must NOT be a setting, add a row to section 2 of this file with the reason.
