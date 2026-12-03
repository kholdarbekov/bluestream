# Decision batch 2026-12-02: deploy runbook

This build ships the A3 owner-decision batch. One line per item (Bn = decision number, Q-Bn = the follow-up question you approved):

- **B1:** the bulk user actions `suspend` and `delete` are gone from `POST /api/v1/admin/bulk-actions` (400 now; there was never an admin button). `activate`, `deactivate`, `send_email` and `assign_role` stay.
- **B4 (reworked 2026-12-03, owner rulings):**
  - A Click debit that was stuck (late Click money) books on Click's next retry. Credit from a cancelled Click/card order does the same. Both pay the customer's open cash debts oldest first, the cash extra of a grown Click, Payme or card order included; what is left becomes prepayment. A Click payment that is still pending is never paid by other money, and neither is a grown business-account order's extra (below).
  - No phantom collector: a cash debt paid from this no-banknote money records no collector and is marked `settled_from_balance` (new column, §3). A Delivered order no longer crashes when this money pays a cash order.
  - A grown Click, Payme or card order: at the admin edit the extra is paid from the customer's prepayment first. An edit down hands that balance back and re-covers the smaller extra; the message and the admin preview name only what the edit took from the balance net (nothing when the balance went up).
  - **Every admin Edit items apply now messages the customer** (`order_edited`, never delivered before; Telegram if the bot is connected, else email, else nothing), not only grown orders. An edit that leaves no extra gets the plain line "Order N was updated by our team. New total: X so'm." (its English row said "UZS" and now says "so'm"; uz/ru unchanged). An edit with an extra names what was added, the extra and what the balance covered.
  - Business-account orders are excluded (Q1): a grown business-account order's extra stays on the contract and nothing else pays it, not the balance, not late Click money or a cancelled order's credit, not a driver's cash walking the customer's debts. It is no longer a ledger debt: the debtor lists, the COD debt cap and the Record collection modal stop counting or offering it (count in §7c). The message says only what changed.
  - The admin payment-method change now refuses a Click/Payme order whose payment is part-paid (a grown order holding its card part and balance), as it already refused a completed one (`completed_online_payment_terminal`). Before, moving it to business account dropped that money.
  - Payme counts like Click: a cancelled Payme order returns the balance too.
  - Prepayment now settles at booking on `POST /orders/` and the emergency, rescue and repeat routes. It never did before.
  - Q-B4 flips: none pending. Both open questions were answered "recommended" on 2026-12-03 (Q1: business-account extras unchanged; Q2: Payme included, and a cancelled Payme order returns the balance). To reverse either one is a code change.
- **B5:** a Click receipt that was filed on a business-account record is now labelled `click`. A script relabels the old rows (§6).
- **B6:** an admin order edit re-quotes the tier discount from the customer's live tier for every line. The edit preview shows "Tier discount before / after". A post-delivery edit re-prices at today's tier.
- **B7 + Q-B7:** a product on any contract cannot be made cash-only or moved into Accessories until its contract rows are cleared (bank price empty and prepayment unticked). The refusal names the contracts.
- **B9:** creating a product through the API with a minimum order quantity below 1 is now refused with 400 (it was silently set to 1). An accessory-only basket still needs the 20 000 basket minimum (Q-B9).
- **B11:** six customer messages about "pay on delivery on hold" are reworded, plus one new push (`telegram.orders.cod_restricted_push`). English-only backend refusal messages are reworded.
- **B13:** a driver's own van-stock transfers that wait for the receiver now show in the staff bot (Sent, My trip row, inbox section, "take it back" button).
- **B17:** the daily reorder/inventory mail now also lists products with marking codes whose live code pool is at or below "Alert at". The dead task `order_tasks.send_low_stock_alert` is deleted.
- **B21:** each admin page owns its translation keys. Rows are stored as `<category>.<key>`, so two pages that share a word (`status`, `created`) no longer overwrite each other. Needs its migration (§3) and ALL the seeds (§4).
- **B22:** a disputed van load posts ONE Slack message and asks the driver ONE question. Its cases are decided "Recorded right" or "Correct to N" (never charged). One driver explanation fills every open case of the load.
- **D7:** a dead Confirm button is fixed. **D12:** already in `47db0af` (tests only).

No pending default needs a flip. The two choices that are broad on purpose are Q-B7 (any contract blocks cash-only, see §9) and Q-B9.

## 0. Before you start

1. Commit the staged work, then pull this commit on the prod host.
2. Optional: native speakers read the uz/ru rows in §10. Do this before step 1 of §4 if you want any wording changed.
3. Read §7 (three read-only prod queries; the B4 one must run BEFORE the deploy) and decide what to do with the answers. They do not block the deploy.

## 1. Build

Build the images for `business_app`, `celery_worker`, `celery_beat`, `telegram_bot`, `staff_bot` and `admin_ui`.

## 2. Snapshot the translations

The migration rewrites the keys of admin-UI rows in `translations`. Take a data-only copy first (`-T`: no terminal, so nothing but the dump lands in the file):

```bash
docker compose exec -T postgres pg_dump -U postgres -d bluestream_db --data-only -t translations > translations_before_decision_batch.sql
```

## 3. Migration

`docker compose up -d` (all services) runs the `migrate` service (`flask db upgrade`, `docker-compose.yml:91-99`) first, then starts every service, Celery and the bots included, on the new code. Do not start `business_app` alone: a Celery worker left on the old code drops the new `van_stock.alert_load_disputed` task (the one Slack post and question for a load disputed in that window).

```bash
docker compose up -d
docker compose logs migrate | tail -n 20
docker compose exec -e FLASK_APP=business_app business_app flask db current   # b4e7a2c9d031 (head)
```

The old containers keep serving until their new ones start, so for a few seconds the old code reads the re-keyed rows and the scoped admin pages show English. That is harmless.

Two revisions run, in this order: `5d3b9e1a7c24` (B21, below) then `b4e7a2c9d031` (B4).

**`b4e7a2c9d031` (B4).** It adds `payments.settled_from_balance` (boolean, NOT NULL, default false: no backfill, every existing row is right with false) and widens the check `ck_payments_cash_completed_requires_collector` to accept a completed cash payment with no collector when that flag is true. Adding the check scans `payments` under an exclusive lock (under a second at the current size). The compose `migrate` service runs before the app starts, so nothing writes meanwhile. If you ever run it by hand with the app up, set `SET lock_timeout` first.

**`5d3b9e1a7c24` (B21).** It re-keys the scoped admin-UI rows (`ui_*` categories) in place, from `key` to `<category>.<key>`. An admin's edit stays on its own row. It deletes a bare row only when that page's own seed already wrote the prefixed copy (a seed run on the new code before the upgrade). 15 keys that two seeds wrote with different text keep the row that won last. Until §4 runs, the page that lost each of those 15 keys, and every page that read a key only through another page's row, shows that key's English fallback; the seeds in §4 fill them.

**Rollback of `b4e7a2c9d031` (do this first).** Check that no payment was settled from a balance:

```bash
docker compose exec -T postgres psql -U postgres -d bluestream_db -c "SELECT id FROM payments WHERE payment_method = 'cash' AND status = 'completed' AND collected_by IS NULL AND settled_from_balance ORDER BY id"
```

- No rows: `docker compose exec -e FLASK_APP=business_app business_app flask db downgrade 5d3b9e1a7c24` restores the old check and drops the column. Then continue with the B21 rollback below.
- Rows listed: the downgrade refuses and names those payment ids (it writes nothing; it never invents a collector). Roll back the code but keep the schema AND both new revision files: after you check out the old commit, put `business_app/migrations/versions/20261203_1200_payments_settled_from_balance.py` (B4) and `business_app/migrations/versions/20261202_1200_admin_ui_page_owned_keys.py` (B21) back into `business_app/migrations/versions/` (copy them from the new commit, e.g. `git show <new-commit>:<path> > <path>`). The folder is bind-mounted, so the old `migrate` service's `flask db upgrade` then finds the recorded head and does nothing; without the two files it fails with "Can't locate revision b4e7a2c9d031" and every service that waits on `migrate` never starts. Never `flask db stamp` an older revision on this path: a later re-deploy would re-run the `ADD COLUMN` and fail. Before the next re-deploy, delete those two copied files (`rm` both paths): they are untracked on the old checkout, so `git pull`/`git checkout` of the new commit would otherwise abort with "untracked working tree files would be overwritten". The old code runs on this schema (the check is only wider). One effect: if the old code re-syncs a payment that was settled from a balance, it raises its old collector assertion. That is loud, with no corruption. The B21 rows stay re-keyed too (the downgrade of `5d3b9e1a7c24` cannot run while `b4e7a2c9d031` is above it), so the old code reads re-keyed rows and the scoped admin pages show English until you re-run the downgrade path later.

**Rollback of `5d3b9e1a7c24` (B21), primary: the downgrade.** Run it on the new code, before you check out the old commit or roll the images back (`business_app/` and `shared/` are bind-mounted, so the code changes with the host checkout):

```bash
docker compose exec -e FLASK_APP=business_app business_app flask db downgrade 8c2d6f4a1b97
```

It strips the prefix again and keeps ONE row per bare `(key, language)`: the lowest id. That is the row that existed before the upgrade (admin edits included), so the table returns to its pre-upgrade state. Higher ids came from seeds run after the upgrade. Then roll the code back to the old images and re-run the **old** seeds (the §4 list as it was in the old commit) on the old code. Do not roll back the code first: the old code would find no bare rows and every page would show English.

**Rollback (only if the table is damaged): restore the snapshot.** On the new code, before you check out the old commit or roll the images back:

1. Check that nothing references the rows: `docker compose exec -T postgres psql -U postgres -d bluestream_db -c 'SELECT count(*) FROM translation_audit'` must print 0 (`translation_audit.translation_id` has a foreign key to `translations.id`; nothing in the code writes that table).
2. Replace the rows in one transaction. It is `DELETE`, not `TRUNCATE`: Postgres refuses `TRUNCATE translations` because of that foreign key. If any statement fails, nothing changes.
   ```bash
   docker compose exec -T postgres psql -U postgres -d bluestream_db -v ON_ERROR_STOP=1 -1 -c 'DELETE FROM translations' -f - < translations_before_decision_batch.sql
   ```
3. The rows are back in the pre-upgrade shape, but Alembic still records the new revisions (run the `b4e7a2c9d031` downgrade from above first, so the `settled_from_balance` column and the wider check go too; if it refuses, stop here and follow the "Rows listed" path above: keep both revision files on the old checkout, never `stamp`), and the old code does not know it (its `migrate` service would fail). Record the old revision without running the downgrade: `docker compose exec -e FLASK_APP=business_app business_app flask db stamp 8c2d6f4a1b97`.
4. Roll the code back (old commit and old images). Do not re-run the old seeds on this path: the snapshot already is the pre-deploy table, and the seeds would overwrite the admin edits it brought back.

## 4. Seeds (in this order)

Run all of them, including all 12 `seed_ui_*`. After the re-key, a prefixed row is served only to its own page, so a page whose seed you skip shows English for every key it lost (the 15 collided keys) or used to read through another page's row.

```bash
docker compose exec -T business_app python - < scripts/seed_backend_translations.py
docker compose exec -T business_app python - < scripts/seed_prepayment_translations.py
docker compose exec -T business_app python - < scripts/seed_place_group_telegram_translations.py
docker compose exec -T business_app python - < scripts/seed_staff_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_bottle_tracking_linked_accounts.py
docker compose exec -T business_app python - < scripts/seed_ui_bottle_tracking_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_eta_accuracy_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_notifications_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_product_categories_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_sales_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_staff_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_subscriptions_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_time_slots_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_translations_page_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_tryouts_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_van_stock_translations.py
```

Row counts, from the staged diffs (each key has uz, ru and en rows):
- `seed_ui_staff_translations`: 32 new keys, 96 new rows (the staff pages' own words: Actions, Details, Name, Status and so on). `staff:name` now reads Ism / Имя (a person's name).
- `seed_backend_translations`: 17 new keys, 51 new rows. Seven from B6/B7/B21 (`ui.orders.tier_discount_before/after`, `ui.products.error.fact_change_blocked.contract_bank_price` and `.contract_prepayment_line`, `ui.common.actions/total/view`). Ten from the B4 rework: the 8 `api.orders.edited.*` keys (`added_line`, `added`, `extra_on_delivery`, `extra_due`, `covered_all`, `covered_amount`, `covered_part_on_delivery`, `covered_part_due`) and 2 `ui.orders.payment_*` keys (`payment_from_balance`, `payment_collect_on_delivery`). Seed it with this deploy: without the 8 `api.orders.edited.*` rows the customer sees raw key names in the order-edited message. Also reworded values (for example `api.subscriptions.skip_reason.cod_debt_limit`, and the English `api.orders.edited.body`: "UZS" becomes "so'm").
- `seed_staff_translations`: 7 new keys, 21 new rows: `staff.stock.notify.case_opened_load`, `staff.stock.inbox.outgoing_title`, `.outgoing_row`, `.cancel_button`, `staff.stock.screen.outgoing`, `staff.stock.screen.case_load_disputed_lines`, `staff.menu.outgoing_transfers_count`.
- `seed_prepayment_translations` and `seed_place_group_telegram_translations`: reworded values of existing keys, plus one new key, `telegram.orders.cod_restricted_push`.
- `seed_ui_sales_translations`: 5 new keys, 15 new rows (`district`, `notes`, `phone`, `status`, `tab_overview`). The sales pages read them through another page's row before; now they own them.
- The other 10 `seed_ui_*`: no new keys. They now write each key under its `<category>.<key>` row, so on the first run they update the re-keyed rows.

As on every deploy, a seed overwrites any admin edit of a key it seeds. Edits made on the Translations page for these keys are lost; re-enter them after.

## 5. Restart

Every service already runs the new code (§3). Restart these so they read the rows the seeds just wrote:

1. `business_app`, `celery_worker`, `celery_beat`. The worker must restart: the new task `send_order_edited_notification_task` (queue `notifications`, 60 per minute) only exists on the new code.
2. `telegram_bot`, `staff_bot`.

`admin_ui` needs no restart: it runs the new build since §3 (the new tier-discount fields in the edit preview, the product refusal that names contracts, and the edit preview's "Paid from the customer's balance" / "collect on delivery" lines in `Orders.js`; a delivered order's rest reads "Left to collect", the existing `ui.orders.net_outstanding_amount` row).

## 6. B5: relabel the filed Click receipts

Read-only first. It prints record ids and ledger row ids only:

```bash
docker compose exec -T business_app python - < scripts/remediate_ba_click_receipt_provider.py
```

Read the ids. There are two lists:
- the fiscalization records and the ledger rows to relabel to `click`;
- a separate list, "needs owner review - earlier filing": ledger rows of a record that was filed twice before the fix (a duplicate tax receipt). The script never writes these. They stay `business_account` and need your decision.

Then apply, and run the dry run again; the main lists must now be empty:

```bash
docker compose exec -T business_app python - --apply < scripts/remediate_ba_click_receipt_provider.py
docker compose exec -T business_app python - < scripts/remediate_ba_click_receipt_provider.py
```

## 7. Read-only prod queries

Run these in a read-only transaction. The B4 queries (7b, 7c) are meant for BEFORE the deploy.

### 7a. B9 and B6 counts

```sql
BEGIN READ ONLY;
-- B9: expect 0. A product below 1 is silently treated as 1 today.
SELECT count(*) FROM products WHERE min_order_quantity < 1;

-- B6: orders that lose their old tier discount on their next admin edit, by reason.
-- Editable statuses are those of EDITABLE_STATUSES in order_edit_service.py.
SELECT CASE
         WHEN payment_method IS DISTINCT FROM 'cash' THEN 'not_cash'
         WHEN is_subscription_order IS TRUE THEN 'subscription'
         ELSE 'staff_placed'
       END AS reason,
       count(*)
FROM orders
WHERE tier_discount > 0
  AND (order_source IS NULL OR order_source NOT IN ('telegram', 'web')
       OR is_subscription_order IS TRUE
       OR payment_method IS DISTINCT FROM 'cash')
  AND status IN ('pending', 'confirmed', 'preparing', 'out_for_delivery', 'delivered')
GROUP BY 1;
ROLLBACK;
```

The status list is `EDITABLE_STATUSES` in `order_edit_service.py` (the column stores the lowercase enum values). The three reasons are the three cases where `tier_discount_for_rail` returns 0: the order is not on cash (`not_cash`: a legacy Click or card order that still stores a tier discount), it is a subscription order (`subscription`), or it was not placed in the bot or on the web (`staff_placed`). The next admin edit of each removes the discount. On a `not_cash` order that raises the total, so the customer owes a new Click charge. Warn the staff who edit those orders, or leave them.

### 7b. B4: which stuck late Click debits will pay which debts

First get the Click payment ids: in Loki search `Cash payment cannot be marked COMPLETED without a collector` on `/payments/webhook/click` (§8 step 1) and read the `merchant_prepare_id` of each hit. Put them in the `ARRAY[...]` below. It prints, for each stuck debit, the open cash debts Click's next retry will pay, oldest first.

```sql
BEGIN READ ONLY;
WITH stuck AS (
  SELECT p.id AS click_payment_id, p.user_id, p.amount AS debit
  FROM payments p
  WHERE p.id = ANY (ARRAY[/* ids from Loki */]::int[])
    AND NOT EXISTS (SELECT 1 FROM cash_collection_events e
                    WHERE e.idempotency_key LIKE 'click-late-debit:%'
                      AND (e.proof_data ->> 'payment_id')::int = p.id)
), debts AS (
  SELECT s.click_payment_id, s.debit, d.id AS debt_payment_id, o.order_number,
         d.payment_method, d.status, (d.amount - d.amount_collected) AS owed,
         SUM(d.amount - d.amount_collected) OVER (
           PARTITION BY s.click_payment_id ORDER BY o.created_at, d.created_at, d.id) AS running
  FROM stuck s
  JOIN payments d ON d.user_id = s.user_id
  JOIN orders o ON o.id = d.order_id
  WHERE o.status = 'delivered' AND d.outstanding_amount > 0
    AND (d.payment_method NOT IN ('card','payme','click','loyalty_points','business_account')
         OR (d.payment_method IN ('card','payme','click') AND d.status = 'partially_paid'))
)
SELECT click_payment_id, debit, debt_payment_id, order_number, payment_method, status, owed,
       LEAST(owed, debit - (running - owed)) AS will_pay
FROM debts WHERE running - owed < debit
ORDER BY click_payment_id, running;
ROLLBACK;
```

Caveats:
- It works per account only. The real allocator also walks the customer's linked accounts.
- It ignores reservations already parked on a debt.
- A payment that was converted to cash is debited at the Click re-quote, not at its `amount`.
- `debit` minus the sum of `will_pay` becomes the customer's prepayment balance.
- A grown business-account order's extra is never paid (owner Q1); the rail filter is `open_receivable_clause`.

### 7c. B4: credit no one can be named for, and the debts that leave the ledger

```sql
BEGIN READ ONLY;
-- Expect 0. Live credit with no collector, no recorder and no no-banknote flow: completing a CASH payment
-- with it would now raise the collector assertion (the code no longer stamps the acting user).
SELECT count(*) FROM cash_collection_events
WHERE voided_at IS NULL AND unapplied_amount > 0
  AND collector_user_id IS NULL AND recorded_by_user_id IS NULL
  AND COALESCE(proof_data ->> 'flow', '') NOT IN ('click_late_debit', 'order_cancel_prepaid_credit');

-- Informational. Part-paid business-account (and legacy loyalty-points) payments with money still open:
-- from this deploy they are no longer ledger debts (not in the debtor lists, the COD debt cap or the
-- Record collection modal; no other money pays them). A business-account extra is billed on the contract.
-- A legacy loyalty-points extra is collected by nothing in the app any more: if that row count is not 0, send it to me (owner call).
SELECT payment_method, count(*), sum(outstanding_amount)
FROM payments
WHERE payment_method IN ('business_account', 'loyalty_points')
  AND status = 'partially_paid' AND outstanding_amount > 0
GROUP BY payment_method;
ROLLBACK;
```

If the first count is not 0, stop and send the ids (`SELECT id, customer_id, amount, unapplied_amount, source ...` with the same `WHERE`) before deploying.

## 8. B4: check the late debits book

After the deploy, Click's next retry books the stuck late debits. In Loki (Grafana):

1. Count the collector error `Cash payment cannot be marked COMPLETED without a collector` on `/payments/webhook/click` before the deploy and after. After should be zero.
2. Compare with the `click-late-debit:*` events: each stuck debit should show one booking event after the deploy, and the debts it paid should match the §7b preview.
3. The cash debts those events paid read `settled_from_balance = true` with no collector. Count them:

```bash
docker compose exec -T postgres psql -U postgres -d bluestream_db -c 'SELECT count(*) FROM payments WHERE settled_from_balance'
```

## 9. Known limits (accepted)

- **B22, loads disputed before the deploy.** They keep their old per-case Slack posts and per-case questions. Only loads disputed after the deploy get one post and one question.
- **B13.** Water hand-overs are not part of the "Sent" list. It covers van-stock transfers only.
- **B21.** 192 `staff:` keys are still English-only in the database (Q-B21: out of scope). 80 of them have no fallback in the code, so those show the key name's English until someone translates them.
- **Q-B7 is broad.** `is_prepayment_eligible` defaults to true on contract rows, so ANY product on ANY contract cannot be made cash-only or moved into Accessories until its contract rows are cleared on the Contracts page. On dev today both active water products are already blocked by contract bank prices. The refusal names the contracts.
- **Q-B9.** An accessory-only basket still needs the 20 000 basket minimum.
- **B4, grown order after a reduction.** Editing a paid card order up after it was edited down: the preview quotes the extra but the apply cannot bill it (older bug, not built).
- **B4, second edit-up message.** When the balance paid nothing, the message of a second edit-up names this edit's extra, not the total still owed.
- **B4, who is the collector.** Cash recorded in the office names the recording admin as collector (the existing rule). A personal-card-transfer payment and an edit refund credit still stamp their recorder too: only no-banknote money (late Click, a cancelled card order's credit) leaves the collector empty. As before the rework, the cash that completes a payment names its collector (a debt part-paid by one driver and completed by another names the second); when that money names nobody, the earliest money that names someone does.
- **B4, cash part-paid orders.** A CASH order that is PARTIALLY_PAID and is edited below what was collected still takes the old unpaid branch (older behaviour, not built).
- **B4, business account.** An extra added to a business-account order stays unchanged on the contract (Q1). Nothing else ever pays it: not the balance, late Click money, a cancelled order's credit, or a driver's cash (the ring walk). It is not a ledger debt, so the debtor lists and the COD debt cap do not count it (§7c). Legacy loyalty-points part-paid rows also leave the ledger, but no contract bills them: a non-zero §7c loyalty count is an owner decision.
- **B4, Payme.** Payme `PerformTransaction` now refuses a CANCELLED or FAILED payment (a protocol error to Payme), and a partly paid Payme payment is never completed by Perform.
- **Not built (adjacent findings).**
  - Bulk action `send_email` does nothing.
  - Bulk action `deactivate` has no self-guard: an admin can deactivate their own account.
  - Saving a product and saving a contract price at the same moment can race (same class as the subscription guard; planned for A4).
  - `check_availability` subtracts the codes of a card order twice between Click prepare and confirm (older bug; planned for A5).

## 10. Native read (uz + ru)

Each line below is marked `# NATIVE-READ` in its seed file. A native speaker should read them; the English is the reference.

### `seed_backend_translations.py`

| Key | uz | ru | Where it shows |
|---|---|---|---|
| `api.subscriptions.skip_reason.cod_debt_limit` | yetkazib berishda to'lash ochiq yetkazib berishlar to'languncha to'xtatilgan | оплата при доставке приостановлена до погашения открытых доставок | the reason a subscription order was skipped (after "because ...") |
| `ui.orders.tier_discount_before` | Daraja chegirmasi (oldin) | Скидка уровня (до) | Orders, the edit preview |
| `ui.orders.tier_discount_after` | Daraja chegirmasi (keyin) | Скидка уровня (после) | Orders, the edit preview |
| `ui.products.error.fact_change_blocked.contract_bank_price` | Shartnomada bu mahsulot uchun bank o'tkazmasi narxi bor ({{contracts}}), shuning uchun uni faqat naqd qilib yoki Aksessuarlarga o'tkazib bo'lmaydi. Avval shartnomadagi o'sha narxni o'chiring. | В договоре есть цена по банковскому переводу для этого товара ({{contracts}}), поэтому его нельзя сделать только за наличные или перенести в Аксессуары. Сначала удалите эту цену в договоре. | Products, the refusal when saving cash-only / Accessories |
| `ui.products.error.fact_change_blocked.contract_prepayment_line` | Shartnoma bu mahsulotni oldindan to'lovdan to'laydi ({{contracts}}), shuning uchun uni faqat naqd qilib yoki Aksessuarlarga o'tkazib bo'lmaydi. Avval shartnomada u uchun oldindan to'lovni o'chiring. | Договор оплачивает этот товар из предоплаты ({{contracts}}), поэтому его нельзя сделать только за наличные или перенести в Аксессуары. Сначала отключите для него предоплату в договоре. | Products, the same refusal |
| `ui.common.actions` | Amallar | Действия | table column header on the staff and sales pages |
| `ui.common.total` | Jami | Итого | table footers |
| `ui.common.view` | Ko'rish | Просмотр | "View" buttons |
| `api.orders.edited.added_line` | {quantity} × {product} | {quantity} × {product} | one product in the order-edited message |
| `api.orders.edited.added` | #{order_number} buyurtmangizga {lines} qo'shdik. | Мы добавили {lines} в заказ #{order_number}. | order-edited message, first sentence (Telegram, else email) |
| `api.orders.edited.extra_on_delivery` | Qo'shimcha {extra} so'm yetkazib berishda to'lanadi. | Доплата {extra} сум оплачивается при доставке. | the same message, cash extra |
| `api.orders.edited.extra_due` | Qo'shimcha {extra} so'm hali to'lanishi kerak. | Доплата {extra} сум ещё к оплате. | the same message, card extra still to pay |
| `api.orders.edited.covered_all` | Uni balansingizdan qopladik; balansingizda endi {balance} so'm. | Мы оплатили её с вашего баланса; на балансе теперь {balance} сум. | the same message, balance paid the whole extra |
| `api.orders.edited.covered_amount` | Balansingizdan {covered} so'm qopladik; balansingizda endi {balance} so'm. | Мы оплатили {covered} сум с вашего баланса; на балансе теперь {balance} сум. | the same message, balance paid an amount |
| `api.orders.edited.covered_part_on_delivery` | Balansingizdan {covered} so'm qopladik; balansingizda endi {balance} so'm, yetkazib berishda {to_pay} so'm to'lanadi. | Мы оплатили {covered} сум с вашего баланса; на балансе теперь {balance} сум, а {to_pay} сум оплачивается при доставке. | the same message, balance paid part, rest on delivery |
| `api.orders.edited.covered_part_due` | Balansingizdan {covered} so'm qopladik; balansingizda endi {balance} so'm, yana {to_pay} so'm to'lanishi kerak. | Мы оплатили {covered} сум с вашего баланса; на балансе теперь {balance} сум, к оплате осталось {to_pay} сум. | the same message, balance paid part, rest still to pay |
| `ui.orders.payment_from_balance` | Mijoz balansidan to'landi | Оплачено с баланса клиента | Orders, edit preview payment line |
| `ui.orders.payment_collect_on_delivery` | yetkazib berishda yig'iladi | получить при доставке | Orders, edit preview payment line |

### `seed_prepayment_translations.py` and `seed_place_group_telegram_translations.py` (customer bot)

| Key | uz | ru | Where it shows |
|---|---|---|---|
| `telegram.orders.cod_restricted_has_debts` | Bu buyurtma uchun karta orqali to'lash tayyor. Yetkazib berishda to'lash {active_debt_count} ta ochiq yetkazib berish to'langach qayta ochiladi. | Для этого заказа доступна оплата картой. Оплата при доставке вернётся, когда будут погашены ваши открытые доставки ({active_debt_count}). | the payment-method screen, customer with open cash debts |
| `telegram.orders.cod_restricted_place` (in `seed_place_group_telegram_translations.py`) | Bu buyurtma uchun karta orqali to'lash tayyor. Yetkazib berishda to'lash shu manzildagi {place_active_cod_debt_count} ta ochiq yetkazib berish to'langach qayta ochiladi. | Для этого заказа доступна оплата картой. Оплата при доставке вернётся, когда будут погашены открытые доставки по этому адресу ({place_active_cod_debt_count}). | the same screen, debts at a shared place |
| `telegram.orders.cod_restricted_person` | Bu buyurtma uchun karta orqali to'lash tayyor. Yetkazib berishda to'lash ochiq qoldiq {net_debt_total} so'm to'langach qayta ochiladi (chegara: {threshold} so'm). | Для этого заказа доступна оплата картой. Оплата при доставке вернётся, когда открытый остаток {net_debt_total} сум будет погашен (лимит: {threshold} сум). | the same screen, balance above the limit |
| `telegram.orders.cod_restricted_unavailable` | Bu buyurtma uchun karta orqali to'lash tayyor. Yetkazib berishda to'lash tez orada qayta ochiladi. | Для этого заказа доступна оплата картой. Оплата при доставке скоро вернётся. | the same screen, no specific reason |
| `telegram.orders.cod_restricted_subject` | Yetkazib berishda to'lash vaqtincha to'xtatildi | Оплата при доставке приостановлена | Telegram warning title after a delivery tips the customer over the limit |
| `telegram.orders.cod_restricted_push` (new) | Yetkazib berishda to'lash ochiq qoldiq {net_debt_total} so'm to'langach qayta ochiladi (chegara: {threshold} so'm). | Оплата при доставке вернётся, когда открытый остаток {net_debt_total} сум будет погашен (лимит: {threshold} сум). | body of that warning |

### `seed_staff_translations.py` (staff bot)

| Key | uz | ru | Where it shows |
|---|---|---|---|
| `staff.stock.notify.case_opened_load` | ⚠️ {kind} · {place}\n{lines}\n{date}\nNima bo'lganini yozing — bitta izoh butun yuk uchun. | ⚠️ {kind} · {place}\n{lines}\n{date}\nНапишите, что произошло, — одно объяснение на всю загрузку. | the driver's one request for a disputed load |
| `staff.stock.screen.case_load_disputed_lines` | ⚠️ {date} yuk: {lines} — izoh kerak | ⚠️ {date} загрузка: {lines} — нужно объяснение | the 🚚 screen, a disputed load |
| `staff.stock.inbox.outgoing_title` | 📤 Siz yuborgan, sanoq kutilmoqda: | 📤 Вы отправили, ждут пересчёта: | transfers inbox, the Sent section title |
| `staff.stock.inbox.outgoing_row` | 📤 Qabul qiluvchi: {receiver} — {lines} | 📤 Получатель: {receiver} — {lines} | transfers inbox, one sent transfer |
| `staff.stock.inbox.cancel_button` | {receiver}: qaytarib olaman | {receiver}: забрать обратно | transfers inbox, the take-it-back button |
| `staff.stock.screen.outgoing` | Yuborilgan ({n}) | Отправлено ({n}) | 🚚 screen button |
| `staff.menu.outgoing_transfers_count` | 📤 Yuborilgan, kutilmoqda ({n}) | 📤 Отправлено, ждёт ({n}) | My trip, the 📤 row (hidden at 0) |

### `seed_ui_staff_translations.py` (admin UI, `staff:` namespace)

| Key | uz | ru | Where it shows |
|---|---|---|---|
| `staff:details` | Tafsilotlar | Подробности | staff pages, Details button |
| `staff:order_number` | Buyurtma | Заказ | Delivery reports, order column |
| `staff:resolve_session` | Sessiyani hal qilish | Урегулировать сессию | Delivery reports, resolve a cash session |
| `staff:search_customer` | COD qarzi bor foydalanuvchini tanlang | Выберите пользователя с долгом COD | Delivery reports, customer picker |
| `staff:search_placeholder` | Qidirish... | Поиск... | staff pages, search boxes |
| `staff:share_invite_description` | Qo'shilishi uchun ushbu havolani yangi xodimga yuboring. | Отправьте эту ссылку новому сотруднику, чтобы он мог присоединиться. | Staff management, invite dialog |
| `staff:total_orders` | Jami buyurtmalar | Всего заказов | Delivery persons / Operators, order count column |
| `staff:name` | Ism | Имя | staff pages, Name (a person's name) |
| `staff:first_name` | Ism | Имя | staff forms, first name |
| `staff:last_name` | Familiya | Фамилия | staff forms, last name |
