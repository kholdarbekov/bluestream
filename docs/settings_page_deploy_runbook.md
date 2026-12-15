# Admin Settings page (2026-12-13): deploy runbook

Spec: `docs/superpowers/specs/2026-12-13-admin-settings-page-design.md`. What is on the page and what is not:
`docs/settings_exclusions.md`.

One migration (`3f8b6d2a9c41`). Four seeds. Services touched: `business_app`, `celery_worker`, `celery_beat`,
`telegram_bot`, `staff_bot`, `admin_ui`. One Python dependency removed (`Flask-Mail`); none added.

**Zero rows, today's values, plus the owner's decisions.** The release ships with zero rows in `app_settings`. Each
setting's default is the value used before: the `.env` variable, then the config class, then the code literal. On
2026-12-14 the owner accepted every recommendation in `docs/settings_owner_decisions.md`. Those decisions do change
behaviour at deploy, and §0b lists the changes. Anything else changes only when an admin saves a value on the page.

## 0. What ships

- **Admin → Settings.** One page holds 539 settings in 9 groups (Company, Orders, Payments, Delivery, Engagement,
  Sales and staff, Security, Bots, System). Each row shows:
  - the effective value and its default;
  - where the value comes from: `override` (saved on the page), `environment` (set in `.env`) or `default` (code);
  - when it applies, and who last changed it.
- **Admins only.** The menu item, the page and `GET /api/v1/admin/settings` need the ADMIN role. A manager, operator,
  driver or sales agent sees no menu item; the `/settings` URL redirects to the dashboard and the API answers 403.
  A save or reset also needs an active admin account.
- **Saving.** A save stores one `app_settings` row per changed setting, and **Reset** deletes the row. A save is all
  or nothing: when one value is refused, the page shows the reason beside that field and saves nothing.
- **Off the page.** Secrets, credentials, hostnames and infrastructure stay in `.env` (`docs/settings_exclusions.md`
  §2).
- **The bots read the overrides themselves.** At start-up, and every 10 s after, each bot reads `app_settings`
  through its own database pool (`shared/settings/bot_sync.py`).
- **`celery_beat` rebuilds its schedule** when an admin changes a schedule value: `DBBackedScheduler` exits and
  Docker restarts it (§7).
- **Some copy no longer states a number.** These numbers are now settings, so the old wording could go stale:
  - Staff bot: "This cash session is 7+ days old" is now "has been open too long" (4 keys,
    `seed_staff_translations.py`).
  - Admin Outlets page, visits drawer: "The latest 20 visits in the last 90 days" now reads its two numbers from
    the settings (`visits.drawer_window`, `seed_ui_sales_translations.py`).

## 0b. What the owner will notice after the deploy (owner decisions, 2026-12-14)

- **Request limits.**
  - The general limit is now exact: counted in Redis (`LIMITS:*` keys in the `REDIS_URL` database) and shared by
    every worker. If Redis is down, requests go through.
  - Auto-refreshing admin pages (support inbox, dispatch, dashboard, menu counters) and payment callbacks are exempt.
  - SMS-code sends and checks are counted per account, not per address.
- **Payment callbacks.**
  - Over its limit, a Click or Payme callback gets "503, try again later" instead of a final 429.
  - The per-address count restarts at deploy: new key `bs:webhook:address_rate:<ip>`; the old
    `rate_limit:payment_webhook:<ip>` keys expire within 60 s.
- **Sign-in.**
  - Production locks an account after 5 wrong passwords, for 30 minutes (was 3 tries, 1 hour).
  - "Your sessions" lists old sign-ins for at least 7 days (was 30).
  - Staff invite links always last as long as the setting says.
- **Removed.** These now answer 404: `POST /api/v1/orders/emergency` and `GET /api/v1/orders/delivery-slots`.
  `GET /api/v1/delivery/zones` returns only `coverage_info`, and that holds only the flat fee
  (`max_delivery_distance` is gone).
- **Delivery zone only (owner decision 2026-12-14).** `DELIVERY_RADIUS_KM` is removed. An order's delivery is created
  only for an address inside the delivery zone (`TASHKENT_POLYGON`), whatever its distance from the centre. An
  address outside it is refused there with the zone's "outside our delivery area" message, and so is one with no pin
  (as before). §1e counts the old addresses outside the zone that open orders or subscriptions still use.
  If the Pi's `.env` says `DELIVERY_RADIUS_KM=20`, orders to the zone's outer part (20 to 31 km out) now reach the
  drivers.
- **Drivers.**
  - An admin can reassign to a driver whatever the driver already holds. The driver form has no limit field.
  - Navigation links open yandex.uz.
- **The Settings page refuses more mistakes.**
  - Lowering an order limit below what an active or paused subscription holds.
  - A stock hold shorter than the auto-confirm wait plus its check interval.
  - A staff basket limit below the order limit.
  - In production, an empty Click or Payme callback address list.
- **13 settings left the page (552 to 539).** Removed:
  - the four emergency-order settings, `PAYMENT_TIMEOUT_MINUTES` and the two review settings;
  - the two "Your usual" counts, `COMPANY_ADDRESS`, `STAFF_MAX_ACTIVE_DELIVERIES` and `ADMIN_PRODUCT_IMAGE_MAX_MB`;
  - `DELIVERY_RADIUS_KM` (the delivery zone is the only coverage rule).

  The four website list sizes moved to System > Website. `STAFF_BOT_TELEGRAM_RETRY_ATTEMPTS` is now
  `STAFF_BOT_TELEGRAM_MAX_RETRIES` (still 2 tries).
- **Payments.**
  - Payment logs are kept 5 years (was 365 days).
  - Payment links no longer carry an expiry time.
  - A failed receipt shows its real 60 s retry, and nothing once the last retry has failed.
- **Customers.**
  - "AquaCoins expire soon" goes out once per batch, with the real days left (only if its template exists).
  - The bot's loyalty screen names the saved tier window, and the downgrade message uses the same words (seed first, §4).
  - With no loyalty program, the guide shows 50 / 25 bonus.
  - Emails in a language we don't write fall back to Uzbek.
- **Website.**
  - Featured and popular product lists refresh as soon as an admin saves a product.
  - `/llms.txt` reads the support email and Wikidata id from settings.
  - The feeds and `/contact` publish every brand link.
  - The email footer address is built from the address parts.
- **Admin and bots.**
  - The product photo picker allows up to the server's limit (10 MB in production).
  - The health check warns at 85% (was 80%).
  - The staff bot makes 4 tries per backend call at `BUSINESS_API_MAX_RETRIES=3` (was 3) and sends 5% / 1% of
    traces / profiles to Sentry.
  - Both bots hold the token-refresh lock for 30 s.

## 1. Pre-checks on the Pi (read-only)

### 1a. Where the database is

```bash
docker compose exec -e FLASK_APP=business_app business_app flask db current
```

- **`7c2e9a4d1f60 (head)`**: the route-engine release is migrated. Go on to 1b.
- **`e7a4c9f32db5`**: the route-engine release (commit `e05f580f`) has not been migrated yet. The upgrade in §3
  applies its migration too, and that migration builds the unique index `uq_delivery_routes_driver_route_date`. First
  do that release's pre-check (`docs/route_engine_concurrency_deploy_runbook.md` §1). The query must return 0 rows:

  ```bash
  docker compose exec -T postgres psql -U postgres -d bluestream_db -c "SELECT delivery_person_id, route_date, COUNT(*) FROM delivery_routes GROUP BY 1, 2 HAVING COUNT(*) > 1;"
  ```

  Then follow that runbook's §2 and §3 as well (its seeds and checks).

### 1b. `.env` keys the new code no longer reads

These keys were read by the old code and are ignored by the new code:

```bash
grep -nE '^(MAIL_DEFAULT_SENDER|BREVO_SENDER_EMAIL|LOYALTY_POINTS_RATIO)=' .env
```

| What the grep shows | Effect | What to do |
|---|---|---|
| `MAIL_DEFAULT_SENDER` set, `BREVO_SENDER_EMAIL` not set | Email sent from `MAIL_DEFAULT_SENDER`. Now it is sent from `BREVO_SENDER_EMAIL`'s default, `noreply@aqua-element.uz`. | After the deploy, save the old address on Settings → Company (Brevo sender email), or add `BREVO_SENDER_EMAIL=<it>` to `.env` before §5. |
| `LOYALTY_POINTS_RATIO` set and not `250` | It applied only when no loyalty program is active. The fallback is now a fixed 250. | Nothing, if the Loyalty programs page has an active program. |
| Anything else | No effect. | Nothing. |

The company address and the `/llms.txt` identity lines now come from settings (Decisions 34 and 39). Check the
values they read:

```bash
grep -nE '^(COMPANY_ADDRESS|COMPANY_STREET_ADDRESS|COMPANY_CITY|COMPANY_POSTAL_CODE|COMPANY_COUNTRY_CODE|COMPANY_WIKIDATA_ID|MAIL_SUPPORT_EMAIL|COMPANY_GOOGLE_BUSINESS_URL|COMPANY_YANDEX_BUSINESS_URL)=' .env
```

| What the grep shows | Effect | What to do |
|---|---|---|
| `COMPANY_ADDRESS` set | It is now ignored. The email footer is built as street, city, postal code, country from `COMPANY_STREET_ADDRESS`, `COMPANY_CITY`, `COMPANY_POSTAL_CODE` and `COMPANY_COUNTRY_CODE` (defaults: no street, `Tashkent`, no postal code, `UZ`, which prints "Tashkent, Uzbekistan"). | Set the four parts so they match the old line, in `.env` before §5 or on Settings → Company (Address) after the deploy. Then delete the `COMPANY_ADDRESS` line. |
| `COMPANY_WIKIDATA_ID` missing or empty | `/llms.txt` used to print `Q139719296` whatever the `.env` said. Now it leaves the Wikidata line out. | Add `COMPANY_WIKIDATA_ID=Q139719296` before §5, or set it on Settings → Company after the deploy. |
| `MAIL_SUPPORT_EMAIL` missing, or not `support@aqua-element.uz` | `/llms.txt` used to print `support@aqua-element.uz` whatever the `.env` said. Now it prints this value. A missing line gives `support@aqua-element.uz`. | Make sure it is `support@aqua-element.uz` (the repo templates hold a placeholder). |
| `COMPANY_GOOGLE_BUSINESS_URL` / `COMPANY_YANDEX_BUSINESS_URL` missing or empty | `/llms.txt` keeps linking the Google/Yandex map searches, as today. | Nothing. Once set, `/llms.txt` links the business listings instead. |

The website footer's `@handles` now come from the Instagram, Telegram channel and bot links. Before, they were
fixed literals. Check them in §6.

### 1c. Payment callback address lists

```bash
grep -nE '^(CLICK_CALLBACK_ALLOWLIST|PAYME_WEBHOOK_IPS)=' .env
```

No repo template sets either key. An empty or missing value means Click or Payme callbacks are accepted from any
address today; the signature check still runs. Nothing changes at deploy. Afterwards the live server refuses to save an
empty list on Settings → Payments → Callbacks, or to Reset a saved list back to an empty `.env` value
(`docs/settings_owner_decisions.md` Decision 5, pre-deploy check 12). If the grep shows nothing, enter Click's and
Payme's published callback addresses there after §6.

### 1d. Limits the new rules check

```bash
grep -nE '^(RATE_LIMIT_REQUESTS|PASSWORD_MIN_LENGTH|MAX_ORDER_ITEMS|BASKET_ITEMS_MAX|BUSINESS_API_MAX_RETRIES)=' .env
```

| What the grep shows | What to do |
|---|---|
| `RATE_LIMIT_REQUESTS` missing, not like `1000/hour`, or below 1000/hour | Fix it before §5. The limit is now exact (§0b), so a low value locks admins out sooner. |
| `PASSWORD_MIN_LENGTH=10` | Change it to 8 (owner decision 11), or save 8 on Settings → Security after the deploy. |
| `MAX_ORDER_ITEMS` above `BASKET_ITEMS_MAX` (both default to 50) | Raise `BASKET_ITEMS_MAX`. Otherwise every save of either key is refused. |
| `BUSINESS_API_MAX_RETRIES` | Nothing, if 4 staff-bot tries at 3 is fine (owner decisions doc 2b, question 5). |

### 1e. Saved addresses outside the delivery zone

The delivery range is gone (§0b): a delivery is now created only for an address inside the zone. An address saved
before the zone guard existed can lie outside it; the old range let such an address through when it was close enough
to the centre, the new code refuses its delivery. Count them, read-only:

```bash
docker compose exec -T business_app python - <<'PY' 2>/dev/null | tail -n 1
from business_app import create_app, db
from business_app.models.delivery import Delivery
from business_app.models.order import Order
from business_app.models.subscription import Subscription
from business_app.models.user import UserAddress
from shared.constants import is_within_tashkent
from shared.enums import OrderStatus, SubscriptionStatus

app = create_app()
with app.app_context():
    pinned = UserAddress.query.filter(UserAddress.latitude.isnot(None), UserAddress.longitude.isnot(None)).all()
    out = [a.id for a in pinned if not is_within_tashkent(float(a.latitude), float(a.longitude))]
    orders = (
        Order.query.outerjoin(Delivery, Delivery.order_id == Order.id)
        .filter(
            Delivery.id.is_(None),
            Order.delivery_address_id.in_(out),
            Order.status.notin_([OrderStatus.DELIVERED, OrderStatus.CANCELLED, OrderStatus.RETURNED]),
        )
        .count()
    )
    subs = Subscription.query.filter(
        Subscription.delivery_address_id.in_(out),
        Subscription.status.in_([SubscriptionStatus.ACTIVE, SubscriptionStatus.PAUSED, SubscriptionStatus.TRIAL]),
    ).count()
    print(f"outside the zone: {len(out)} addresses {out[:50]}; open orders without a delivery: {orders}; live subscriptions: {subs}")
    db.session.rollback()
PY
```

If open orders or live subscriptions use one of these addresses, their deliveries will be refused with the zone's
"outside our delivery area" message: ask those customers for a new pin (or fix the pin on the address) before or
right after the deploy. Addresses no order or subscription uses need nothing. The dev stack shows 1 address, 0 and 0.

## 2. Back up, then pull

```bash
docker compose exec -T postgres pg_dump -U postgres -d bluestream_db -Fc > before_settings_page.dump
git pull
```

`business_app`, `celery_worker`, `celery_beat`, `telegram_bot` and `staff_bot` run the checkout through their bind
mounts (`./business_app`, `./shared`, `./telegram_bot`, `./staff_bot` in `docker-compose.yml`). The running
processes keep the code they loaded until §5. **Do §3 and §4 straight after the pull.**

## 3. Migration (`3f8b6d2a9c41`, revises `7c2e9a4d1f60`): before any restart

```bash
docker compose exec -e FLASK_APP=business_app business_app flask db upgrade
docker compose exec -e FLASK_APP=business_app business_app flask db current     # 3f8b6d2a9c41 (head)
```

The upgrade creates the table `app_settings`:

| Column | Type | Notes |
|---|---|---|
| `key` | varchar(100) | Primary key `pk_app_settings` |
| `value` | json | |
| `updated_at` | timestamptz | |
| `updated_by_id` | integer | FK `fk_app_settings_updated_by_id_users` → `users.id`, `ON DELETE SET NULL` |

It writes no rows.

Run it before the restart for a clean start. The new code survives a missing table: each read fails, logs
`Settings snapshot load failed; keeping the last good one`, and uses the defaults. The Settings page, however, would
answer 500. The old code never touches the table.

## 4. Seeds: before the restarts

Each seed runs inside `business_app` and reads the new code through the bind mount.

The settings seed imports its own package (`scripts/ui_settings_translations/`). `scripts/` is neither in the image
nor mounted, so copy the folder in. Do not pipe this seed over stdin:

```bash
docker compose exec -T business_app rm -rf /tmp/scripts
docker compose cp scripts business_app:/tmp/scripts
docker compose exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/seed_ui_settings_translations.py
```

Expect `Seeded 4095 ui_settings translation rows (1365 keys x 3 languages).` The seed is an idempotent upsert. If a
setting has no uz/ru copy, the seed stops with `MissingTranslation` before writing anything.

The backend seed adds the loyalty tier-window wording (owner decision 31): 8 keys
`telegram.loyalty.qualifying_window.{months,days}.{one,few,many,other}` x 3 languages. They replace
`telegram.loyalty.qualifying_12m`, which the seed leaves in place. Run it **before** `business_app`, `celery_worker`
and `telegram_bot` restart. Without it the bot's loyalty screen and the tier-downgrade message show the raw key.

The other two seeds change existing values only (no new keys). Pipe all three as usual:

```bash
docker compose exec -T business_app python - < scripts/seed_backend_translations.py    # loyalty tier-window rows
docker compose exec -T business_app python - < scripts/seed_staff_translations.py      # 4 cash-session lines
docker compose exec -T business_app python - < scripts/seed_ui_sales_translations.py   # visits.drawer_window
```

## 5. Rebuild and restart the app services

Prod runs `docker-compose.yml` + `docker-compose.production.yml` (`docs/routing_engine_deploy_rollback.md` §3).
Pass both files and `--no-deps`:

- Without the production file, a service loses its production overrides: the gunicorn env, the worker's
  `rclone_conf` secret, and `telegram_bot`'s `stop_grace_period: 30s`.
- Without `--no-deps`, compose also recreates `postgres`, `redis` and `migrate`.

```bash
PROD="docker compose -f docker-compose.yml -f docker-compose.production.yml"
$PROD up -d --build --no-deps business_app
$PROD up -d --build --no-deps celery_worker celery_beat
$PROD up -d --build --no-deps staff_bot
$PROD up -d --build --no-deps telegram_bot
$PROD build admin_ui && $PROD up -d --no-deps admin_ui
```

Notes:

- **Why `--build`.** `requirements.txt` dropped `Flask-Mail`, and the `Dockerfile`'s `celery_beat` stage `CMD` now
  names the scheduler. The base layer reinstalls the requirements once, and every Python image reuses it, so expect
  a long first build on the Pi.
  - The feature itself needs only the restart. Nothing imports `Flask-Mail` any more, and the code comes from the
    bind mounts.
  - If the Pi is short on time, `$PROD up -d --force-recreate --no-deps <service>` (no `--build`) works too. Rebuild
    later.
- **`celery_beat` already runs the right scheduler on prod.**
  - `docker-compose.yml` has had `-S business_app.tasks.db_scheduler:DBBackedScheduler` on the beat command since
    before this release, and `docker-compose.production.yml` does not override the command.
  - This release adds the same flag to `docker-compose.secrets.yml` and to the `Dockerfile`'s `CMD`. Prod does not
    use the first, and compose overrides the second.
- **Restart `business_app` and `celery_worker` together.** Both read the settings through `shared/settings`.
- **`admin_ui` goes last.** It calls the new `GET /api/v1/admin/settings/client` at start-up. The compose change for
  it only drops `REACT_APP_*` variables that the Vite bundle never read.

## 6. Checks after the deploy

**Database (read-only).** Expect `3f8b6d2a9c41`, then `0`:

```bash
docker compose exec -T postgres psql -U postgres -d bluestream_db -tAc "SELECT version_num FROM alembic_version; SELECT count(*) FROM app_settings;"
```

**What the API serves (read-only, no token needed):**

```bash
docker compose exec -T business_app python - <<'PY' 2>/dev/null | tail -1
from collections import Counter
from business_app import create_app
from business_app.services.settings_service import SettingsService
app = create_app()
with app.app_context():
    rows = SettingsService.list_settings()["settings"]
    print(len(rows), dict(Counter(r["source"] for r in rows)))
PY
```

Expect `539 {'environment': N, 'default': 539-N}` with **no `override`**. N counts the registered keys set in `.env`;
the dev stack shows 36.

**Admin UI:**

1. Sign in as an admin. The menu shows **Settings**.
   - The page loads its 9 groups.
   - No row is marked as saved.
   - Switch the language to uz and ru: the labels are translated.
   - In DevTools, `GET /api/v1/admin/settings` answers 200.
2. Sign in as a manager. There is no Settings item, and opening `/settings` lands on the dashboard.
3. Open any other admin page as before. It loads normally; it read `/admin/settings/client` at start-up.

**Logs.** Expect no output:

```bash
docker compose logs --since 15m business_app celery_worker celery_beat telegram_bot staff_bot | grep "Settings snapshot load failed"
```

**Beat runs the DB scheduler:**

```bash
docker compose logs --since 15m celery_beat | grep -E "scheduler ->|DBBackedScheduler"
#     . scheduler -> business_app.tasks.db_scheduler.DBBackedScheduler
# ... DBBackedScheduler: loaded marking-code schedule version=... cron=...
```

**Translations.** Expect at least 1368 rows for each language:

```bash
docker compose exec -T postgres psql -U postgres -d bluestream_db -c "SELECT language, count(*) FROM translations WHERE category = 'ui_settings' GROUP BY 1;"
```

**Website.** The footer still shows the Instagram, Telegram channel and bot `@handles` (§1b).

**Optional: one save and reset on prod.** This writes two audit rows and one `app_settings` row, which the reset
deletes.

1. On Settings → System, change "Menu counters refresh" (`ADMIN_NAV_BADGE_POLL_SECONDS`) and Save.
2. Press Reset on that row.
3. Check the database. The first query should show `reset_settings` and `update_settings` (newest first); the
   second should return 0:

   ```bash
   docker compose exec -T postgres psql -U postgres -d bluestream_db -c "SELECT created_at, action, description FROM audit_logs WHERE action IN ('update_settings','reset_settings') ORDER BY id DESC LIMIT 5;" -c "SELECT count(*) FROM app_settings;"
   ```

## 7. What the owner should know

- **A saved value wins over `.env`.** Reset deletes the row, and the setting returns to its `.env` or code default.
  Secrets and hostnames stay in `.env` only.
- **Most values apply within about 10 s.** Every process (`business_app`, the Celery worker, both bots) re-reads the
  overrides at least every 10 s. No restart is needed.
- **Admin-panel constants apply on the next page load.** These are page sizes, poll intervals and similar
  (`client` settings), and the admin UI reads them once when it opens.
- **18 settings apply only after a restart.** Their row names the services, and after a save the page lists them.
  Restart those services:

  ```bash
  docker compose restart <service>
  ```

  A plain restart is enough: the value comes from the database, not from `.env`.

  | Settings | Services to restart |
  |---|---|
  | The five Celery task rate limits (`*_TASK_RATE`) | `celery_worker` |
  | Customer-bot conversation timeouts, `USER_DATA_TTL_SECONDS`, `REMINDER_LADDER_SWEEP_INTERVAL_SECONDS` | `telegram_bot` |
  | `STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS` | `staff_bot` |
  | `LOG_LEVEL`, `LOG_MAX_BYTES`, `LOG_BACKUP_COUNT` | `business_app celery_worker celery_beat` |
  | `BOT_LOG_LEVEL` | `telegram_bot staff_bot` |

- **58 schedule values restart beat on their own.** These are crontab times and intervals of scheduled jobs. Beat
  checks them on each schedule sync (every 3 to 5 minutes), exits, and Docker starts it again with the new schedule.
  The log shows:

  ```
  DBBackedScheduler: admin settings changed (<KEY>), exiting for reload
  ```

- **Every save and every reset is audited.** Each writes one `audit_logs` row with event type `settings_changed`,
  action `update_settings` or `reset_settings`, the keys, and their before and after values (query in §6). Each
  `app_settings` row also records `updated_by_id` and `updated_at`.
- **A rate limit saved too low can always be undone.** The settings routes are exempt from the general rate limit.

## 8. Optional: tidy `.env` (after the release has settled)

`.env.example` and `production.env.example` dropped keys that nothing reads now.

- **Wait until you will not roll back (§9).** The old code still reads `MAIL_DEFAULT_SENDER`, `LOYALTY_POINTS_RATIO`,
  `PAYMENT_TIMEOUT_MINUTES`, `EMERGENCY_DELIVERY_FEE`, `STAFF_MAX_ACTIVE_DELIVERIES`, `DELIVERY_RADIUS_KM` and
  `COMPANY_ADDRESS`.
- To make the containers forget a deleted key, recreate them; `docker compose restart` keeps the old environment:

  ```bash
  PROD="docker compose -f docker-compose.yml -f docker-compose.production.yml"
  $PROD up -d --force-recreate --no-deps business_app celery_worker celery_beat telegram_bot staff_bot
  ```

Safe to delete if present (the new code reads none of them):

- `TELEGRAM_ADMIN_CHAT_ID`, `MAIL_DEFAULT_SENDER`, `COMPANY_PINFL`
- `COMPANY_INSTAGRAM_HANDLE`, `COMPANY_TELEGRAM_CHANNEL_HANDLE`, `COMPANY_TELEGRAM_BOT_HANDLE`
- `CLICK_DELIVERY_FISCAL_NAME`, `CLICK_DELIVERY_FISCAL_BARCODE`, `CLICK_DELIVERY_FISCAL_SPIC`,
  `CLICK_DELIVERY_FISCAL_PACKAGE_CODE`, `CLICK_DELIVERY_FISCAL_UNITS`, `CLICK_DELIVERY_FISCAL_VAT_PERCENT`
- `MAX_DELIVERY_TIME_HOURS`, `LOYALTY_POINTS_RATIO`, `LOYALTY_REDEMPTION_RATIO`, `REFERRAL_BONUS_POINTS`,
  `COD_RECONCILIATION_CUTOFF_LOCAL`, `FREE_DELIVERY_THRESHOLD`, `SUBSCRIPTION_TRIAL_DAYS`, `SUBSCRIPTION_BILLING_DAY`,
  `PAYMENT_TIMEOUT_MINUTES`
- `EMERGENCY_DELIVERY_FEE`, `STAFF_MAX_ACTIVE_DELIVERIES`, `COMPANY_ADDRESS` (copy its text into the address parts
  first, §1b)
- `DELIVERY_RADIUS_KM` (owner decision 2026-12-14: the delivery zone is the only coverage rule)
- `JWT_ACCESS_TOKEN_EXPIRES`, `JWT_REFRESH_TOKEN_EXPIRES` (each config class sets its own lifetimes; old and new code
  both ignore these lines)
- `ENABLE_VOICE_MESSAGES`, `ENABLE_LOCATION_SHARING`, `ENABLE_SUBSCRIPTIONS`, `ENABLE_LOYALTY_PROGRAM`,
  `ENABLE_ADMIN_PANEL`
- `RATE_LIMIT_ENABLED`, `RATE_LIMIT_WINDOW`, `ANALYTICS_ENABLED`, `PERFORMANCE_MONITORING`, `METRICS_ENABLED`
- `ADMIN_CHAT_IDS`, `CELERY_TASK_SERIALIZER`, `CELERY_ACCEPT_CONTENT`, `CELERY_RESULT_SERIALIZER`, `CELERY_TIMEZONE`

**Keep** these: the code still reads them, as the default of a Settings row or as config.

- `COMPANY_INSTAGRAM_URL`, `COMPANY_TELEGRAM_CHANNEL_URL`
- `RATE_LIMIT_REQUESTS`, `MAX_UPLOAD_SIZE`
- `MAX_LOGIN_ATTEMPTS`, `LOCKOUT_DURATION` (development reads them; production uses its own 5 / 1800)
- `API_PREFIX`, `API_DOCS_URL`, `DEFAULT_LANGUAGE`

## 9. Rollback

**The code can always be rolled back.** The old code never reads `app_settings`, so with or without rows it behaves
as before this release. Saved overrides simply stop applying.

1. Check out the previous commit. Recreate the §5 services, and rebuild `admin_ui`, with the same commands.
   - Keep the `.env` keys from §8 until then.
   - No beat change is needed: the old `docker-compose.yml` already ran `DBBackedScheduler`.
2. Optional: drop the table. The downgrade drops it with every saved value in it, so export the rows first, then
   empty and drop:

   ```bash
   docker compose exec -T postgres psql -U postgres -d bluestream_db -c "COPY (SELECT key, value, updated_at, updated_by_id FROM app_settings) TO STDOUT WITH CSV HEADER" > app_settings_before_rollback.csv
   docker compose exec -T postgres psql -U postgres -d bluestream_db -c "DELETE FROM app_settings;"
   docker compose exec -e FLASK_APP=business_app business_app flask db downgrade 7c2e9a4d1f60
   docker compose exec -e FLASK_APP=business_app business_app flask db current     # 7c2e9a4d1f60
   ```

   Downgrade to `7c2e9a4d1f60` exactly. A lower target also undoes the route-engine index.

**Translations.**

- The `ui_settings` rows can stay; nothing else reads them.
- The staff bot's "open too long" lines can stay. They read correctly with the old code.
- **Re-run `seed_ui_sales_translations.py` from the old checkout.** The new `visits.drawer_window` row holds
  `{{shown}}` and `{{days}}`, which the old Outlets page does not fill in, so it would show them literally. The seed
  overwrites the value:

  ```bash
  docker compose exec -T business_app python - < scripts/seed_ui_sales_translations.py
  ```

- Re-run `seed_staff_translations.py` the same way only if you want the old "7+ days" wording back.
- The old customer bot reads `telegram.loyalty.qualifying_12m`. The backend seed never deleted it, so it still works.
- The old code counts the general request limits in memory again, and its per-address webhook counter starts again
  from zero. The `LIMITS:*` keys in Redis expire on their own.
