# Try-out first order + driver-linked bottle adjustment (2026-12-08): deploy runbook

Spec: `docs/superpowers/specs/2026-12-08-tryout-first-order-and-driver-adjustment-design.md`. Plan: `docs/superpowers/plans/2026-12-08-tryout-first-order-and-driver-adjustment.md`.

## 0. What ships

- **A try-out customer's first order picks up the trial bottles.** When an account places its first order ever (customer bot, website, admin "create order", operator phone order), every handed-off, pending try-out whose contact phone is the account's:
  - moves its trial bottles still out onto the customer's normal bottle balance: one `bottle_ledger` row `tryout_transfer +N` and one try-out ledger row `transfer` per product;
  - has its open pickup task cancelled ("Bottles moved to customer balance"), so the try-out closes;
  - records the order as its first order (`product_tryouts.first_order_id`).
- The bottles go to the order's address when it is the try-out's place, else to the account's address that matches the try-out (added as a non-default address when there is none).
- **A try-out without an outlet is converted by that order.** No admin click. An outlet try-out is not converted (agent pay): the Tryouts page tags it "First order placed — ready to approve".
- **A manual Convert, and a hand-off after a Convert, move the bottles too.** The rule is the same whatever comes first.
- **An account that already had an order** (any status) is never touched. When such an order finds open try-outs on the phone, `business_app` logs one INFO line, `[TRYOUT] first-order hook skipped: …` (ids only). Those try-outs wait for the admin's Convert.
- **The driver's door prompt** names the try-out bottles: "At this address: 2, of which 2 are try-out bottles". The bot reads the new `tryout_bottles_in_balance` field of `GET /staff/delivery/active`.
- **A cancelled pickup task stays cancelled.** Accept, Assign, Record pickup and the admin's Complete on it answer 409 `TRYOUT_TASK_CANCELLED`. The staff bot reads `staff.error.api.tryout_task_cancelled`: "These bottles were moved to the customer's balance. Collect them with the customer's order."
- **The shared-place case screen no longer lists a try-out whose bottles moved to the balance.** Its "+N" hint would book them twice. Older cases, settled by hand, still list theirs.
- **Admin Adjust Balance can name a driver** on an open trip (his own, or one he co-drives):
  - +N counts N delivered on that trip; −N counts N empties collected.
  - A closed or reopened trip is refused (`BOTTLE_ADJUSTMENT_NO_OPEN_TRIP`), and so is a fractional N with a driver (`BOTTLE_ADJUSTMENT_FRACTIONAL_WITH_DRIVER`).
  - The ledger row shows the driver's name: his full name, else his phone.
- Admin Bottle Tracking ledger: `tryout_transfer` rows ("Try-out transfer", linked to the try-out). Customer bot bottle history: "Try-out bottles".

## 1. Pull

```bash
git pull
```

No Python dependency changed. `business_app`, `celery_worker`, `celery_beat`, `staff_bot` and `telegram_bot` run the checkout through their bind mounts, so they need a restart (§4), not a rebuild. Only `admin_ui` is rebuilt (§5).

The running processes keep the code they loaded (Gunicorn `preload_app`) until §4. **Do §2 straight after the pull**, before anything else.

## 2. Migration (`a1c7e5d93b42`, revises `f6eead9f82b3`) — BEFORE any restart

**Back up first:**

```bash
docker compose exec -T postgres pg_dump -U postgres -d bluestream_db -Fc > before_tryout_first_order.dump
```

```bash
docker compose exec -e FLASK_APP=business_app business_app flask db current     # f6eead9f82b3 (head)
docker compose exec -e FLASK_APP=business_app business_app flask db upgrade
docker compose exec -e FLASK_APP=business_app business_app flask db current     # a1c7e5d93b42 (head)
```

The upgrade does the following:
- It adds `tryout_transfer` to the native enum `bottle_ledger_event_type`, and `transfer` to `tryout_bottle_ledger_event_type`, outside the transaction (the repo's `autocommit_block` pattern).
- It adds `product_tryouts.first_order_id`: a nullable FK to `orders.id`, `ON DELETE SET NULL`, named `fk_product_tryouts_first_order_id`, and indexed `ix_product_tryouts_first_order_id`.

**Why before the restart:**
- The new code maps `product_tryouts.first_order_id`. Restarted before the migration, every try-out read fails: the Tryouts page, the staff bot's try-out lists, and the shared-place case detail. The first-order hook also logs a WARNING on every order.
- The old code runs safely on the migrated schema. It ignores the new column, and nothing writes the new enum values until the new code runs.

## 3. Seeds — before the restarts

The seeds run inside `business_app` and read the new code through the bind mount:

```bash
docker compose exec -T business_app python - < scripts/seed_staff_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_bottle_tracking_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_tryouts_translations.py
docker compose exec -T business_app python - < scripts/seed_bottle_ledger_translations.py
```

Rows from this change:

| Seed file | New keys | New rows |
|---|---|---|
| `seed_staff_translations.py` | 2 | 6 |
| `seed_ui_bottle_tracking_translations.py` | 7 | 21 |
| `seed_ui_tryouts_translations.py` | 3 | 9 |
| `seed_bottle_ledger_translations.py` | 1 | 3 |

The new keys:
- Staff bot (`category='staff_bot'`):
  - `staff.delivery.bottles_return_prompt_tryout`
  - `staff.error.api.tryout_task_cancelled`
- Admin Bottle Tracking (`ui_bottle_tracking`):
  - `event_tryout_transfer`
  - `ledger_driver`
  - `adjust_driver_label`, `adjust_driver_help`, `adjust_driver_none`, `adjust_driver_trip`, `adjust_driver_co_driver`
- Admin Tryouts (`ui_tryouts`): `first_order`, `first_order_ready_to_approve`, `ledger_event_transfer`
- Customer bot: `telegram.bottles.event.tryout_transfer`

`staff_bot`'s `/health` answers 503 until the staff seed has run, so run the seed before restarting it.

## 4. Restarts

```bash
docker compose restart business_app
docker compose restart celery_worker celery_beat
docker compose restart staff_bot
docker compose restart telegram_bot
```

- `celery_beat` loads the same models: restart it with the worker so the two stay on one code version.
- `telegram_bot` changed no code. The restart reloads its translations, for the new "Try-out bottles" history label.

Check:
- `docker compose logs -n 100 business_app` shows no `UndefinedColumn` for `first_order_id`.
- `docker compose logs -n 100 staff_bot` shows no missing-translation warning, and its `/health` answers 200.

## 5. Admin UI

```bash
docker compose build admin_ui
docker compose up -d --no-deps admin_ui
```

## 6. Backfill: try-outs converted before this release (prod data; the owner decides)

`scripts/backfill_tryout_bottle_transfers.py` moves the trial bottles of try-outs converted before Convert moved them. It needs the migration (§2). It is idempotent: a moved try-out has a `transfer` row and is skipped.

1. **Dry run.** The default, which writes nothing. It prints JSON on stdout:

   ```bash
   docker compose exec -T business_app python - < scripts/backfill_tryout_bottle_transfers.py > tryout_backfill_dry_run.json
   ```

   - `transfer`: converted try-outs with trial bottles still out, which `--apply` moves, each with `units`.
   - `skipped_maybe_settled`: never written. The account may already have been settled by hand: a shared-place case on any of its orders (`shared_place_case`), or a return or collection row since the conversion (`bottle_return_since_conversion`). The admin settles these on the try-out by hand if needed.
   - `report_unconverted_with_orders`: never written. These are handed-off, unconverted try-outs whose phone already has an order. The admin decides whether to Convert.

   Dev run: one converted try-out, skipped (`bottle_return_since_conversion`). The prod count is unknown until this run.

2. **The owner reviews the `transfer` list.** Every row on it gets `+units` on that customer's balance.

3. **Apply:**

   ```bash
   docker compose exec -T business_app python - --apply < scripts/backfill_tryout_bottle_transfers.py > tryout_backfill_apply.json; echo "exit=$?"
   ```

   - Each try-out moves in its own transaction under its lock, so one failure never blocks the rest.
   - `moved` lists what was written, with `address_id` and `moved_units`.
   - **Exit status 1** means at least one try-out failed. Stderr names them (`FAILED: N try-out(s) not moved: …`), and `failed` carries each error. Fix the cause (for example, a try-out address that has to be added to the account and is refused by the delivery-zone check), then re-run `--apply`: only what is left moves.
   - After a clean apply, the `transfer` list in the output (re-planned after the writes) is empty.

## 7. Read-only checks

```sql
-- The migration (a1c7e5d93b42), both enum values, the column, its FK and index:
SELECT version_num FROM alembic_version;
SELECT t.typname, e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid
 WHERE (t.typname = 'bottle_ledger_event_type' AND e.enumlabel = 'tryout_transfer')
    OR (t.typname = 'tryout_bottle_ledger_event_type' AND e.enumlabel = 'transfer');            -- 2 rows
SELECT column_name, data_type, is_nullable FROM information_schema.columns
 WHERE table_name = 'product_tryouts' AND column_name = 'first_order_id';                        -- integer, YES
SELECT conname FROM pg_constraint WHERE conname = 'fk_product_tryouts_first_order_id';           -- 1 row
SELECT indexname FROM pg_indexes WHERE indexname = 'ix_product_tryouts_first_order_id';          -- 1 row

-- Transfers so far. Right after §6, bottle_rows = the number of `moved` rows of the apply.
SELECT count(*) AS bottle_rows FROM bottle_ledger WHERE event_type = 'tryout_transfer';
SELECT count(*) AS tryout_rows, count(DISTINCT tryout_id) AS tryouts
  FROM tryout_bottle_ledger WHERE event_type = 'transfer';                                       -- tryouts = bottle_rows

-- Every bottle-side transfer has its try-out side (must be empty):
SELECT b.id FROM bottle_ledger b
 WHERE b.event_type = 'tryout_transfer'
   AND NOT EXISTS (SELECT 1 FROM tryout_bottle_ledger l
                    WHERE l.event_type = 'transfer'
                      AND (l.entry_metadata::jsonb ->> 'bottle_ledger_id')::int = b.id);
```

In the days after the deploy, watch `business_app` for the two hook lines:
- `[TRYOUT] first-order hook failed tryout=… order=…` (WARNING). The order stands, but that try-out is never handled automatically. Convert it by hand.
- `[TRYOUT] first-order hook skipped: not the account's first order …` (INFO). The phone already had an order. Convert by hand if the try-out belongs to that account.

```bash
docker compose logs --since 24h business_app | grep "\[TRYOUT\] first-order hook"
```

## 8. Known limits (owner decisions and builder's calls)

- **A cancelled first order undoes nothing.** The try-out stays converted, and the bottles stay on the balance. No pickup task is sent for them any more; they come back with the customer's next order.
- **A hook failure is permanent for that customer.** The next order is not the first, so it skips. The WARNING log (§7) is the only signal.
- **Linked second-phone accounts are not matched.** Only the account whose phone is the try-out contact's phone.
- **An outlet try-out still needs the admin's Approve/Convert** (agent pay). Its bottles have already moved, so the Convert moves nothing more.
- **A driver holding a pickup task when the customer orders** is refused at the door with the new staff sentence, and collects the bottles with the order.
- A driver can be named on an adjustment only while his trip is open and was never reopened. A late correction after the trip closes goes on the place only.

## 9. Rollback

**Do not downgrade once any transfer row exists.** Check with §7's two count queries. The old code cannot load a `bottle_ledger` row with `tryout_transfer`, or a try-out ledger row with `transfer`: the customer's ledger pages, the Tryouts page for that try-out, and the bottle history fail with an unknown enum value. Postgres cannot drop the enum values either. **Roll forward** with a fix instead.

If both counts are 0 (no first order has run yet, no Convert, no backfill):

1. Check out the previous commit and restart the §4 services. The old code runs on the migrated schema; it ignores `first_order_id`.
2. A downgrade is optional:

   ```bash
   docker compose exec -e FLASK_APP=business_app business_app flask db downgrade f6eead9f82b3
   ```

   It drops the FK, the index and `first_order_id`. The two enum values stay; nothing reads them.
3. Rebuild and restart `admin_ui` on the previous commit (§5).

The new translation rows can stay.
