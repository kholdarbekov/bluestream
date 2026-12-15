# Unfinished sign-up, address and checkout reminders (2026-12-10): deploy runbook

Spec: `docs/superpowers/specs/2026-12-10-unfinished-signup-checkout-reminders-design.md` ("Deploy notes" 1–7).
Plan: `docs/superpowers/plans/2026-12-10-unfinished-signup-checkout-reminders.md` ("Deploy" 0–7).

Three migrations, one seed run, two new Celery beat entries, new `.env` knobs, new admin page. No Python
dependency changed. Services touched: `business_app`, `celery_worker`, `celery_beat`, `telegram_bot`, `admin_ui`.

## 0. What ships

- **R-REG: sign-up reminders in the customer bot.** A customer who stops in the registration flow is reminded in
  the bot at 3 h, 24 h and 48 h after their last answer, only 09:00 to 21:00 Tashkent (a reminder due at night goes
  out at 10:00); the flow closes quietly 72 h after the last answer. Switch: `REGISTRATION_REMINDER_MODE=on`
  (the bot's default). The ladder shares the address form's `ADDRESS_REMINDER_*` knobs
  (`shared/business_config.py:622-632`). The `registration_sweep` job runs every 600 s next to the existing
  `address_form_sweep`; both report each ladder step to the backend (`POST /api/v1/bot/reminder-ladder`).
- **R-REG-closed, R-ADDR, R-CART: reminders from the backend.** The hourly Celery sweep `onboarding.run_hourly`
  (beat `nudges-hourly`, minute 35) opens one `customer_nudges` row per person and kind and sends touches at
  +24 h and +72 h after the flow went idle, only inside 09:00–18:00 Tashkent:
  - **R-REG-closed:** a registration that closed without finishing gets **one live message ever, Telegram only**,
    72 h after the customer went idle (never to someone the bot ladder already reminded).
  - **R-ADDR:** phone given, no delivery address yet.
  - **R-CART:** checkout started (cart lines), no order. A cart idle longer than `NUDGE_CART_MAX_AGE_HOURS` is
    not nudged.
  - Each kind has its own switch `off | dry_run | on`. In `dry_run` the sweep writes rows marked `is_dry_run` and
    sends nothing. Leaving a mode closes that mode's open rows at the next sweep (`on` ends the dry run; `off` or
    `dry_run` ends the live rows), so a kind switched back on starts fresh (§11; owner decision D29, 2026-12-11).
  - **Support (owner decision D30, 2026-12-11).** An open or unanswered Support Inbox conversation does not stop or
    hold any backend reminder ("Reminders should work as normal in this case as well"). Only the question a customer
    sends through a backend reminder's *Need help* button ends **that one** series `support` (owner decision D33,
    2026-12-11): the bot sends the reminder's `nudge_id` with that message on `POST /api/v1/support/messages`. Any
    other Support message changes nothing. (As built, the question after a backend reminder's "What stopped you?" →
    phone/location reason counts as a *Need help* question too.) The sign-up and address-form ladders' own *Need
    help* closes nothing.
  - **Who:** self-registered customers only; staff are excluded by `User.is_staff_user` (D32). The phone step means
    a phone the customer verified, the rule `POST /orders` enforces (D28).
- **One Stop switch for every kind ("Reminders").** *Stop reminders* on any reminder (bot ladders, backend
  nudges and reorder reminders) turns off all of them for the whole person (linked accounts included). The switch
  is renamed "Reminders" everywhere (bot settings, website profile, admin Users, Lapsed page).
  - **Bot ladders ask first (`may_send`).** Before each sign-up or address-form reminder the bot asks the backend
    "Stop tapped or bot blocked?". A "no" for **blocked** closes the sign-up or address form at once and reports
    `blocked` (owner decision D34, 2026-12-11), so a blocked customer with a real email gets their R-ADDR/R-CART
    email at its normal time. A "no" for **Reminders switched off** (`stopped`, owner decision D31) sends nothing
    more for that series and is not asked again, but the form stays open until its normal close (72 h after the
    last answer); that close reports `stopped` instead of `expired`. A new answer from the customer starts a fresh
    series. Backend down → the bot sends anyway (fail open).
- **24 h spacing.** No reminder of any kind (reorder reminders included) goes to a person within 24 h of another.
- **20% holdout** on R-ADDR and R-CART (`NUDGE_HOLDOUT_PERCENT`), to measure their effect; a held-out person
  gets a row but no message. Not on R-REG or R-REG-closed.
- **Assist pieces.** *Continue* buttons (back into the exact step), *Need help* (a question that lands in the
  Support Inbox), "What stopped you?" reasons (kept 12 months, purged daily by `nudge-reasons-purge-daily`,
  03:40).
- **Website.** Checkout asks for the phone as a step ("Add your phone so the driver can reach you"; a typed number
  that was never verified also counts as missing, D28, and goes to verify-phone), verify-phone
  offers "Back to checkout" (when it was opened from checkout; from anywhere else a neutral "Continue"), the phone refusal is translated (`api.orders.phone_required`), and a connect-Telegram
  card shows on order confirmation and My account.
- **Admin.** New page *Unfinished sign-ups* (`/onboarding-reminders`; summary
  `GET /api/v1/admin/onboarding-reminders/summary`) shows live and dry-run numbers apart.
- **Separate items (may ship alone, any time).** D22: the dead `payment_reminder` branch in
  `auto_confirm_pending_orders` is deleted (T34). PII: the two registration log lines no longer dump the whole
  `users` row (T35).

## 1. Before the build (read-only, prod)

Run Q1–Q5 below on prod, read-only, so the owner sees the pool sizes before anything is switched on. (They are
copied from Appendix A of the research note, which is not in git; the copy here is the one to run. On 2026-12-11
all five ran read-only against the dev database.)

| Query | What it sizes |
|---|---|
| Q1 | funnel per customer by month of sign-up and source (no phone, phone no address, address no order, live cart) |
| Q2 | live (non-empty) carts by idle bucket, with `has_prior_order` |
| Q3 | orders by month × source × outcome, unpaid-deadline cancels |
| Q4 | sign-up → first non-cancelled order latency, sign-up → first address |
| Q5 | today's recoverable pool by furthest stage and idle age, with Telegram / email reachability |

They run inside a read-only transaction, so nothing can write:

```bash
docker compose exec -T postgres psql -U postgres -d bluestream_db -v ON_ERROR_STOP=1 <<'SQL'
BEGIN READ ONLY;
-- Q1 funnel per customer, by month of signup and source
WITH cust AS (
  SELECT u.id, u.registration_source src,
         date_trunc('month', u.created_at AT TIME ZONE 'Asia/Tashkent')::date mon,
         (u.phone IS NOT NULL) has_phone,
         EXISTS (SELECT 1 FROM addresses a WHERE a.user_id = u.id) has_addr,
         EXISTS (SELECT 1 FROM cart_items ci JOIN carts c ON c.id = ci.cart_id WHERE c.user_id = u.id) live_cart,
         (SELECT min(o.created_at) FROM orders o WHERE o.user_id = u.id AND o.status <> 'cancelled') first_order_at,
         (SELECT min(o.created_at) FROM orders o WHERE o.user_id = u.id AND o.status = 'delivered') first_delivered_at
  FROM users u WHERE u.role = 'customer'
)
SELECT mon, src, count(*) signups,
       count(*) FILTER (WHERE NOT has_phone) no_phone,
       count(*) FILTER (WHERE has_phone AND NOT has_addr) phone_no_addr,
       count(*) FILTER (WHERE has_phone AND has_addr AND first_order_at IS NULL) addr_no_order,
       count(*) FILTER (WHERE first_order_at IS NULL AND live_cart) no_order_live_cart,
       count(*) FILTER (WHERE first_order_at IS NOT NULL) ordered,
       count(*) FILTER (WHERE first_delivered_at IS NOT NULL) delivered
FROM cust GROUP BY ROLLUP (mon, src) ORDER BY mon NULLS LAST, src;

-- Q2 live (non-empty) carts by idle bucket. Non-empty does NOT prove "not yet ordered" (see the rules above).
-- MAX(cart_items.updated_at) is only a lower bound on last activity (§2.4).
WITH per_cart AS (
  SELECT u.id user_id, u.registration_source src,
         EXISTS (SELECT 1 FROM orders o WHERE o.user_id = u.id AND o.status <> 'cancelled') has_prior_order,
         now() - max(ci.updated_at) idle, sum(ci.quantity) units
  FROM carts c JOIN cart_items ci ON ci.cart_id = c.id JOIN users u ON u.id = c.user_id
  WHERE u.role = 'customer'
  GROUP BY u.id, u.registration_source
)
SELECT src, has_prior_order,
       CASE WHEN idle < interval '1 hour'   THEN 'a <1h'
            WHEN idle < interval '24 hours' THEN 'b 1-24h'
            WHEN idle < interval '7 days'   THEN 'c 1-7d'
            WHEN idle < interval '30 days'  THEN 'd 7-30d' ELSE 'e >30d' END idle_bucket,
       count(*) carts, sum(units) units
FROM per_cart GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;

-- Q3 orders by month x source x outcome; unpaid-deadline cancels.
-- The unpaid-cancel test matches the history note text, so it is an approximation too.
WITH oc AS (
  SELECT o.id, o.order_source, o.payment_method, o.status,
         date_trunc('month', o.created_at AT TIME ZONE 'Asia/Tashkent')::date mon,
         EXISTS (SELECT 1 FROM order_status_history h WHERE h.order_id = o.id AND h.new_status = 'cancelled'
                 AND (coalesce(h.notes,'') || coalesce(h.reason,'')) ~* '(not paid|no payment)') unpaid_cancel,
         (SELECT count(*) FROM orders p WHERE p.user_id = o.user_id AND p.created_at < o.created_at) = 0 first_order
  FROM orders o
)
SELECT mon, order_source, count(*) orders,
       count(*) FILTER (WHERE status = 'delivered') delivered,
       count(*) FILTER (WHERE status = 'cancelled') cancelled,
       count(*) FILTER (WHERE unpaid_cancel) cancelled_unpaid_deadline,
       count(*) FILTER (WHERE unpaid_cancel AND first_order) unpaid_cancel_on_first_order,
       count(*) FILTER (WHERE payment_method IN ('click','payme','card')) online
FROM oc GROUP BY ROLLUP (mon, order_source) ORDER BY mon NULLS LAST, order_source;

-- Q4 signup -> first non-cancelled order latency, and signup -> first address
WITH f AS (
  SELECT u.id, u.registration_source src, u.created_at,
         (SELECT min(o.created_at) FROM orders o WHERE o.user_id = u.id AND o.status <> 'cancelled') fo,
         (SELECT min(a.created_at) FROM addresses a WHERE a.user_id = u.id) fa
  FROM users u WHERE u.role = 'customer')
SELECT src,
  count(*) FILTER (WHERE fo IS NOT NULL) with_order,
  count(*) FILTER (WHERE fo - created_at < interval '1 hour') lt_1h,
  count(*) FILTER (WHERE fo - created_at >= interval '1 hour' AND fo - created_at < interval '24 hours') h1_24,
  count(*) FILTER (WHERE fo - created_at >= interval '24 hours' AND fo - created_at < interval '7 days') d1_7,
  count(*) FILTER (WHERE fo - created_at >= interval '7 days') gt_7d,
  percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM fo - created_at) / 3600) FILTER (WHERE fo IS NOT NULL) median_hours,
  percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM fa - created_at) / 3600) FILTER (WHERE fa IS NOT NULL) median_hours_to_first_address
FROM f GROUP BY ROLLUP (src) ORDER BY src NULLS LAST;

-- Q5 today's recoverable pool: customers with no non-cancelled order, by furthest stage and idle age, with reachability.
-- real_email is an APPROXIMATION of is_deliverable_email (shared/validators.py:198).
WITH c AS (
  SELECT u.id, u.registration_source src,
    CASE WHEN u.phone IS NULL THEN '1 no_phone'
         WHEN EXISTS (SELECT 1 FROM carts k JOIN cart_items ci ON ci.cart_id = k.id WHERE k.user_id = u.id) THEN '3 live_cart'
         WHEN NOT EXISTS (SELECT 1 FROM addresses a WHERE a.user_id = u.id) THEN '2 phone_no_address'
         ELSE '4 address_empty_cart' END stage,   -- cart beats address, as in next_step (D14)
    greatest(u.created_at, u.last_bot_interaction, u.last_login) last_seen,
    (u.telegram_id IS NOT NULL AND u.telegram_blocked_at IS NULL) tg_reachable,
    (u.email IS NOT NULL AND u.email !~* '@(bluestream\.local|bot\.internal)$') real_email
  FROM users u
  WHERE u.role = 'customer'
    AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.user_id = u.id AND o.status <> 'cancelled')
)
SELECT stage, src,
  count(*) total,
  count(*) FILTER (WHERE now() - last_seen < interval '3 days') idle_lt3d,
  count(*) FILTER (WHERE now() - last_seen BETWEEN interval '3 days' AND interval '30 days') idle_3_30d,
  count(*) FILTER (WHERE now() - last_seen > interval '30 days') idle_gt30d,
  count(*) FILTER (WHERE tg_reachable) tg_reachable,
  count(*) FILTER (WHERE NOT tg_reachable AND real_email) email_only
FROM c GROUP BY stage, src ORDER BY stage, src;
ROLLBACK;
SQL
```

Notes for reading them: "ordered" means a non-cancelled order; a non-empty cart does not prove "not yet ordered"
(Q2 shows `has_prior_order` next to every cart); Q3's unpaid-cancel test matches the history note text, so it is
an approximation.

The queries count linked accounts separately (no cluster grouping) and `real_email` is an upper bound; read them
as sizes, not exact counts.

## 1a. Get the code; check the starting revision

```bash
git pull
docker compose exec -e FLASK_APP=business_app business_app flask db current   # must print a1c7e5d93b42
```

**Preconditions:**

- `flask db current` must print `a1c7e5d93b42`. If it prints an older revision, `docs/tryout_first_order_deploy_runbook.md`
  has not been deployed yet: deploy it first, then come back here. Do not run `flask db upgrade` from an older
  revision as part of this runbook: it would apply that migration without its seeds, backfill and checks.
- The customer-bot flow-persistence release (commit `fceac1b7`) has been deployed too. It has no migration, so the
  revision check cannot show it. Its runbook, `docs/customer_bot_flow_persistence_deploy_runbook.md`, is not in
  git (it is an untracked file in the owner's dev checkout), so read it there, not on the prod host. The sign-up
  reminders run inside the persisted flows it ships.

## 2. Migrations BEFORE restart

Three revisions, chained after `a1c7e5d93b42`:

| | File | `revision` | `down_revision` | What |
|---|---|---|---|---|
| (a) | `business_app/migrations/versions/20261210_1200_customer_nudges.py` | `c5e2a7d10b93` | `a1c7e5d93b42` | new table `customer_nudges` |
| (b) | `business_app/migrations/versions/20261210_1210_reminder_events_nudge_link.py` | `d6f3b8e21ca4` | `c5e2a7d10b93` | `reorder_reminder_events.nudge_id` + FK, new event kinds, one-parent CHECK |
| (c) | `business_app/migrations/versions/20261210_1220_carts_updated_at_backfill.py` | `e7a4c9f32db5` | `d6f3b8e21ca4` | data only: `carts.updated_at = greatest(own, newest line)` |

**Prod copy first.** Tests run on SQLite with foreign keys off, so a bad FK or partial index would not show there.
Run (a)+(b) on a copy of the prod database and check:

```sql
\d customer_nudges
\d reorder_reminder_events
```

They must list:

- `fk_customer_nudges_user_id` (FK `user_id → users.id`, `ON DELETE RESTRICT`);
- `uq_customer_nudges_one_open` — a **partial** unique index (its line ends in `WHERE …`);
- `uq_customer_nudges_once_ever` — a **partial** unique index (`WHERE …`);
- on `reorder_reminder_events`: `fk_reorder_reminder_events_nudge_id` (`ON DELETE RESTRICT`) and
  `ix_reorder_reminder_events_nudge_created`.

Then on prod:

```bash
docker compose exec -e FLASK_APP=business_app business_app flask db upgrade
docker compose exec -e FLASK_APP=business_app business_app flask db current   # e7a4c9f32db5 (head)
```

(c) moves existing `carts.updated_at` stamps forward to the newest line's stamp; a second run moves nothing.

## 3. Seeds BEFORE restart

All new and rewritten keys are in one file, three languages each:

```bash
docker compose exec -T business_app python - < scripts/seed_backend_translations.py
```

| Group | Keys |
|---|---|
| Bot reminder copy | `telegram.nudge.*` (language line, phone/address/cart bodies, progress, remaining steps, last-touch lines, buttons `telegram.nudge.btn.*`, "What stopped you?" `telegram.nudge.why.*` with the six reason buttons and replies, help prompt, `telegram.nudge.stopped` (names the bot's Profile → Notifications labels through placeholders) and `telegram.nudge.stopped_signup` (the same answer during sign-up, which has no menu yet), `telegram.nudge.all_set`, `telegram.nudge.welcome_coins`) |
| Bot sign-up phone step | `telegram.registration.phone_why`, `telegram.registration.phone_invalid_help`, `telegram.registration.phone_placeholder` |
| Bot rewritten (kept keys) | `telegram.registration.flow_timed_out` (no "timed out", no "Nothing was saved"; the expired link-button alert still uses it), `telegram.reorder_reminder.stop_ok` ("no more reminders from us"), the settings status lines ("Reminders") |
| Backend | `api.orders.phone_required` |
| Website | "Add your phone so the driver can reach you", "Add phone number", "Back to checkout", `web.auth.verify_phone.continue` ("Continue"), the "Reminders" switch, "Reminder setting saved", "Failed to save the reminder setting", rewritten `reorder_unsubscribe.*` values |
| Privacy line | `landing.privacy.service_reminders_purpose` |
| Admin UI | `ui.nav.onboarding_reminders` ("Unfinished sign-ups"), `ui.onboarding_reminders.*` (including `ui.onboarding_reminders.recovered`, "Delivered within 7 days"), `ui.reminders.label`; rewritten values of `ui.users.reorder_reminders_*`, `ui.lapsed.restriction_stopped`, `ui.lapsed.turn_off_title`, `ui.lapsed.turn_off_hint`, new `ui.lapsed.event.*` (continued, help requested, reason given) |

Email templates ship as files with the code, no seed: `business_app/templates/emails/nudge_base.html`,
`business_app/templates/emails/{uz,ru,en}/nudge_address.html` and `nudge_cart.html`; subjects live in
`EmailTemplateService.EMAIL_SUBJECTS["nudge_address" | "nudge_cart"]`.

Dev DB: seeded on 2026-12-11 after the cleanup wave (`telegram.nudge.stopped` reworded with placeholders,
`telegram.nudge.stopped_signup` and `web.auth.verify_phone.continue` added, `ui.onboarding_reminders.recovered`
reworded); prod gets them from the same seed run above.

The bot and the backend load translations at start, so the restarts in §6 must come after the seed. A missing key
shows the key text to a customer.

## 4. Celery

Already in the code; nothing to edit on the host:

- `business_app.tasks.onboarding_reminder_tasks` is in the `include` list (`business_app/tasks/celery_app.py`).
- Beat `nudges-hourly` → `onboarding.run_hourly`, `crontab(minute=35)`, `time_limit` 1800.
- Beat `nudge-reasons-purge-daily` → `onboarding.purge_reasons`, `crontab(hour=3, minute=40)`.
- `onboarding.send_touch` is rate-limited (`10/s`) and runs on the default queue.

Worker and beat must restart (§6). Then check:

```bash
docker compose exec celery_worker celery -A business_app.tasks.celery_app:celery inspect registered | grep "onboarding\."
# onboarding.purge_reasons
# onboarding.run_hourly
# onboarding.send_touch
```

## 5. Prod `.env`

Set before the restarts in §6:

```
NUDGE_REGISTRATION_CLOSED_MODE=dry_run
NUDGE_ADDRESS_MODE=dry_run
NUDGE_CART_MODE=dry_run
REGISTRATION_REMINDER_MODE=on
NUDGE_HOLDOUT_PERCENT=20
NUDGE_CART_MAX_AGE_HOURS=96
NUDGE_HOLDOUT_UNTIL=
```

- `NUDGE_HOLDOUT_UNTIL` stays empty (no end date) until a kind goes `on` (§8).
- **The admin Settings page (2026-12-13) holds every key above** (Settings → Engagement, sections "Onboarding
  reminders" and "Reminders in the bot"; `REORDER_REMINDERS_MODE` under "Reorder reminders"). `.env` is only the
  default a key has while no `app_settings` row holds it: once an admin saves a key on the page, that row wins over
  `.env` in every service and a `.env` edit or recreate changes nothing for it. A saved value applies without a
  restart (the backend at its next run, the customer bot within ~10 s). Before relying on `.env` for any of these
  keys, check which ones the page holds:

  ```sql
  SELECT key, value, updated_at FROM app_settings
  WHERE key LIKE 'NUDGE\_%' OR key LIKE 'ADDRESS\_REMINDER\_%'
     OR key IN ('REGISTRATION_REMINDER_MODE', 'REORDER_REMINDERS_MODE', 'REMINDER_LATER_FLOOR_HOURS',
                'ADDRESS_FORM_CLOSE_HOURS')
  ORDER BY key;
  ```

  A key listed there is changed on the Settings page (or reset there to its `.env` default), never in `.env`.
- A bad value never stops a service; it is logged at ERROR and replaced. Which line you see depends on the value:
  - a mode that is not `off`/`dry_run`/`on`, or a `NUDGE_HOLDOUT_UNTIL` that is not an ISO date →
    `onboarding_reminders: <KEY>='…' is invalid; using …` (an unknown mode reads as `off`, a bad date as no end
    date), logged by the backend (`business_app`, `celery_worker`, `celery_beat`) each time it reads the config;
  - a `NUDGE_CART_MAX_AGE_HOURS` or `NUDGE_HOLDOUT_PERCENT` that is not a whole number (`ninety`, `20%`) →
    `<KEY>='…' is not a valid value; using the default …`, logged once at start (`shared/business_config.py`
    `_lenient`); the default is used and no second line follows;
  - a whole number out of range (`NUDGE_CART_MAX_AGE_HOURS` below 1, `NUDGE_HOLDOUT_PERCENT` outside 0–100) →
    the `onboarding_reminders: … is invalid` line, with the default (cart age) or the nearest bound (holdout).
  - A typo in `REGISTRATION_REMINDER_MODE` reads as `on`.
  After the restarts in §6, `docker compose logs celery_worker business_app | grep -E "is invalid|is not a valid
  value"` must print nothing for a `NUDGE_` key.
- **Check and record prod `REORDER_REMINDERS_MODE`** (`grep -n REORDER_REMINDERS_MODE .env`; unset = `off`). The
  24 h spacing rule reads the reorder engine's live sends, so the owner needs to know whether those are running.

## 6. Restarts, in order

`.env` changes need the container **recreated** (`up -d <svc>`); `docker compose restart` keeps the old environment.
The Python services run the checkout through their bind mounts, so no image rebuild is needed for them; only
`admin_ui` (a React build served by nginx) is rebuilt.

Recreate with the production file set (`scripts/deploy.sh` uses the same pair; use whatever `-f` set you normally
deploy with) and `--no-deps`:

- **Without the production file**, the services lose their production overrides: the gunicorn env,
  `celery_worker`'s `RCLONE_CONFIG` secret, and `telegram_bot`'s `stop_grace_period: 30s`. The bot saves every
  open flow to Redis on shutdown, and a shorter grace can cut that save off.
- **Without `--no-deps`**, compose also brings `postgres`, `redis` and `migrate` in line with the files it was
  given. It can recreate postgres mid-deploy.

```bash
PROD="docker compose -f docker-compose.yml -f docker-compose.production.yml"
$PROD up -d --no-deps business_app                # routes, checkout phone step, verify-phone, Telegram card, admin API
$PROD up -d --no-deps celery_worker celery_beat   # new tasks and beat entries
$PROD up -d --no-deps telegram_bot                # last: it calls the new backend endpoints
$PROD build admin_ui && $PROD up -d --no-deps admin_ui
```

Registration flows open at the moment of deploy keep their old 3-hour timer record: when it fires they close
quietly (no message) and, having had no ladder reminder, may fall to R-REG-closed after 72 h. Accepted (about one a
day); no startup rewrite.

## 7. Checks after deploy (read-only)

Bot log:

```bash
docker compose logs -n 200 telegram_bot | grep -E "sweep .* scheduled|ERROR"
# Registration sweep registration_sweep scheduled: every 600 s, first run in 60 s
# Address-form sweep address_form_sweep scheduled: every 600 s, first run in 60 s
# (no ERROR)
```

Rows (from the first :35 run on):

```bash
docker compose exec -T postgres psql -U postgres -d bluestream_db <<'SQL'
SELECT kind, status, is_dry_run, close_reason, count(*) FROM customer_nudges GROUP BY 1,2,3,4 ORDER BY 1,2,3,4;
SELECT kind, count(*) FROM reorder_reminder_events
WHERE nudge_id IS NOT NULL AND created_at > now() - interval '1 day' GROUP BY 1;
SQL
```

- Backend kinds (`registration_closed`, `address`, `cart`) show only `is_dry_run = t` rows while their modes are
  `dry_run`. Bot kinds (`registration`, `address_form`) are live rows (`is_dry_run = f`) opened by the bot's
  ladder reports.
- No `reminder_sent` event on a dry-run row.

Loki (Grafana): `onboarding.run_hourly` runs once an hour at :35 (Celery `Task onboarding.run_hourly[…] succeeded`),
with no `ERROR` from `onboarding_reminders` and no `ladder report dropped` WARNING from the bot.

Admin: *Unfinished sign-ups* opens and shows the **live** and **dry run** blocks apart (open, sent, recovered in
7 days, blocks in 72 h, Stop taps, help requests, reasons).

## 8. Going live

- Owner decision 2026-12-12: no counsel gate. The owner switches a backend kind to `on` when they choose; a dry run
  first is optional. The privacy line (`landing.privacy.service_reminders_purpose`) should be live on `/privacy` first.
- A kind goes `on` on the Settings page (Settings → Engagement → Onboarding reminders: its mode). In the same
  save set "Hold customers back until" (`NUDGE_HOLDOUT_UNTIL`) = that day + 3 months (ISO date, e.g.
  `2027-03-24`). It applies at the next hourly sweep; no restart. (Editing `.env` instead works only for a key no
  `app_settings` row holds, and then needs `business_app`, `celery_worker`, `celery_beat` recreated with the
  production `-f` set and `--no-deps`, §6; the §5 query shows which keys the page holds.)
- Flipping a kind to `on` starts its live rows fresh: dry-run rows never count toward "once ever" or spacing, and
  open dry-run rows of that kind are closed by the next run.
- R-REG is not gated; the owner may turn it off any time: Settings → Engagement → Reminders in the bot →
  "Sign-up reminders in the bot" = Off (`REGISTRATION_REMINDER_MODE`).

## 9. After R-REG-closed is on live: retire the old script (T37)

Only once `NUDGE_REGISTRATION_CLOSED_MODE=on` in prod and at least one live send exists:

```sql
SELECT count(*) AS live_registration_closed_sends
FROM reorder_reminder_events e JOIN customer_nudges n ON n.id = e.nudge_id
WHERE n.kind = 'registration_closed' AND NOT n.is_dry_run AND e.kind = 'reminder_sent';
```

Expected `≥ 1`. Then delete `scripts/notify_incomplete_registrations.py`. It is a one-off script that was never
committed: it exists only as an untracked file in the owner's dev checkout (`git status` shows it as `??`), and on
the prod host only if it was copied there by hand (`ls scripts/notify_incomplete_registrations.py` in the prod
checkout; nothing to do if it is absent). Delete it in both places. Until then it is the only path for the
phone-less backlog: keep it.

## 10. Owner checks in the dev bot (taps; needs a Telegram account)

Dev stack only. These write to the dev DB: note the pre-state and clean up at the end (step C).

- [ ] **A. Prepare (agent).** Run the §5 query on dev first: a knob below that an `app_settings` row holds ignores
  `.env`; change it on the Settings page instead (and restore it in step C). Save the dev `.env`'s current values of
  the four knobs, then set
  `ADDRESS_REMINDER_OFFSETS_HOURS=0,1,2`, `ADDRESS_REMINDER_MIN_GAP_HOURS=0`, `ADDRESS_REMINDER_WINDOW_START=00:00`,
  `ADDRESS_REMINDER_WINDOW_END=23:59` and `docker compose up -d telegram_bot`. Capture for the owner's dev Telegram
  id: the `users` row (exists? phone?), `max(customer_nudges.id)`, `max(reorder_reminder_events.id)`, the
  `reorder_reminder_settings` row of the cluster.
- [ ] **B1 (owner).** With a Telegram account that has no phone on dev: `/start`, pick a language, stop at the phone
  step. Within about 10 minutes (sweep every 600 s) the phone reminder arrives: progress line, why line, *Need help*
  and *Stop reminders*. Agent checks: an open `registration` row with `touches_sent = 1` and one `reminder_sent`
  event, `step = 1`, `channel = 'telegram'`.
- [ ] **B2 (owner).** Tap *Need help*, type a question: it appears in the admin Support Inbox and the contact
  keyboard is back. Share the contact: registration completes. Agent checks: the `registration` row closed
  `completed`, the activity record gone, no reminder after the next sweep.
- [ ] **B3 (agent, then owner).** With the owner idle ≥ 10 minutes and no `reminder_sent` on the cluster in the last
  24 h (delete B1's events first), a stdin probe run with `-e NUDGE_ADDRESS_MODE=on` inserts one live `address`
  row for that user (`anchor_at = now − 25 h`, `next_due_at = now − 1 min`, `step = 'address'`,
  `touches_sent = 0`, `status = 'open'`, `holdout = false`) and calls `messaging.send_touch(row.id, 1)` → `"sent"`.
  The owner sees the address notice, taps *Add my address* and lands on the add-address prompt; a `continued`
  event is linked to the row.
- [ ] **B4 (owner).** On B3's notice (its buttons stay), tap *Stop reminders* → "Reminders are off…". Agent checks:
  a `stop` event linked to B3's row (`step = 1`) and the setting off
  (`ReorderReminderSettingsService.effective_for`). No second notice can follow (the row is open and once-ever, and
  its `reminder_sent` is under 24 h old).
- [ ] **C. Clean up (agent, same session; list every row).** Delete events `id > e_pre` for the cluster; delete
  `customer_nudges` `id > n_pre` for the cluster (the once-ever index must not block future drives); restore the
  `reorder_reminder_settings` state from A (delete the row if there was none); the `users` row created by B1 stays
  (report its id). Restore the four `.env` knobs, `docker compose up -d telegram_bot`, and confirm in the bot log
  that the defaults are back.

## 11. Rollback

**Instant (no code change, no restart):** on the admin Settings page (Settings → Engagement) set to Off:
"Sign-up reminders in the bot" (`REGISTRATION_REMINDER_MODE`; the bot sends nothing, its 72 h quiet close still
runs), and "Closed sign-up reminder", "No-address reminder", "Unfinished checkout reminder"
(`NUDGE_REGISTRATION_CLOSED_MODE`, `NUDGE_ADDRESS_MODE`, `NUDGE_CART_MODE`). The backend applies them at its next
sweep, the customer bot within ~10 s. Then confirm every switch reads off:

```sql
SELECT key, value FROM app_settings
WHERE key IN ('REGISTRATION_REMINDER_MODE', 'NUDGE_REGISTRATION_CLOSED_MODE', 'NUDGE_ADDRESS_MODE', 'NUDGE_CART_MODE');
-- every listed row reads "off"; a switch with no row reads .env, so check it there too:
-- grep -nE '^(REGISTRATION_REMINDER_MODE|NUDGE_(REGISTRATION_CLOSED|ADDRESS|CART)_MODE)=' .env
```

Setting `.env` to `off` and recreating the services does nothing for a switch the page holds (its row wins over
`.env`). Use it only when the admin UI is unreachable, and then also turn the saved rows off by hand:
`UPDATE app_settings SET value = '"off"' WHERE key IN (…the four keys…);` (the services re-read rows within
seconds), followed by the recreate:

```bash
docker compose -f docker-compose.yml -f docker-compose.production.yml up -d --no-deps business_app celery_worker celery_beat telegram_bot
```

What happens to the episodes open at that moment (owner decision D29, 2026-12-11: no live row is left open while
its kind is off): the next hourly sweep opens nothing, sends nothing and closes every
open row of an `off` kind `expired` (live rows detail `live_ended`, dry-run rows `dry_run_ended`; a kind put back to
`dry_run` closes its live rows the same way). A touch already queued is refused (`failed:mode_off`). So switching a
kind back `on` later starts fresh: no overdue touch about a weeks-old cart or a long-ago sign-up goes out. An R-ADDR
or R-REG-closed customer whose row closed this way is not reminded again (once per person, ever); an R-CART customer
is, only after they touch their cart again.

**Full (one ordered procedure; do not check the old code out first).** The three revision files must be present
when the downgrades run, and the old code must never run on the new schema: its account merge deletes the absorbed
account, which `customer_nudges.user_id` (`ON DELETE RESTRICT`) refuses, so every web↔Telegram link of a customer
with a nudge row would fail.

1. Do the instant rollback above first, and wait for one hourly sweep (or accept that open rows are dropped by the
   downgrade anyway).
2. With the NEW code still checked out, stop the services that read the new tables, then downgrade three times,
   (c) → (b) → (a), through the one-off `migrate` container (the running `business_app` is stopped, so not `exec`):

   ```bash
   PROD="docker compose -f docker-compose.yml -f docker-compose.production.yml"
   $PROD stop business_app celery_worker celery_beat telegram_bot
   $PROD run --rm --no-deps migrate sh -c 'unset PROMETHEUS_MULTIPROC_DIR && exec flask db downgrade'   # e7a4c9f32db5 → d6f3b8e21ca4
   $PROD run --rm --no-deps migrate sh -c 'unset PROMETHEUS_MULTIPROC_DIR && exec flask db downgrade'   # d6f3b8e21ca4 → c5e2a7d10b93
   $PROD run --rm --no-deps migrate sh -c 'unset PROMETHEUS_MULTIPROC_DIR && exec flask db downgrade'   # c5e2a7d10b93 → a1c7e5d93b42
   ```

   Stopping first matters: the new code maps `reorder_reminder_events.nudge_id`, so while it serves, every
   reorder-reminder read and write fails once (b) is down (the Lapsed page, the Users switch, Stop taps,
   `reminders.run_daily`), and the bot's `may_send` fails OPEN, so sign-up reminders would go out even to customers
   who tapped Stop. The site is down for the minute the three downgrades take.
3. Check out the old code, recreate the four services with `$PROD up -d --no-deps business_app celery_worker
   celery_beat telegram_bot` (the bot last), and rebuild `admin_ui` on it
   (`$PROD build admin_ui && $PROD up -d --no-deps admin_ui`).
4. Put the old copy back: after `business_app` runs the old code, re-run the OLD
   `docker compose exec -T business_app python - < scripts/seed_backend_translations.py` from that checkout. It
   rewrites the keys this feature reworded (`telegram.registration.flow_timed_out`,
   `telegram.reorder_reminder.stop_ok`, the "Reminders" labels, ...) to their old text and drops their cached values;
   never a hand-written SQL `UPDATE`. The new keys can stay (nothing in the old code reads them).

- (c) is a data backfill of `carts.updated_at`; its downgrade is a no-op and leaves the values in place (they are
  truer than before).
- (b)'s downgrade **deletes** every `reorder_reminder_events` row with a `nudge_id` and every `continued` /
  `help_requested` / `reason_given` event, then drops the column. Export them first if the history matters.
- (a)'s downgrade drops `customer_nudges` and all its rows.
- Bot state the new bot saved in Redis: the old bot closes a restored flow in a state it does not know (a sign-up
  waiting at the Need-help question), and a sign-up flow open at the rollback keeps the timer record the new bot
  wrote (its 7-day backstop), so it may stay open up to 7 days instead of 3 hours. Harmless; nothing is sent for it.
