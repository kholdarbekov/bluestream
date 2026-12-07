# Owner-decisions batch (A5 O-batch) 2026-12-04: deploy runbook

This build ships the owner's "all recommended" answers on O1 to O21 (2026-12-04). One line per item. Visible changes are in bold.

## 0. What ships

- **O1:** a Click fiscal receipt, a marking-code replenish and the auto-assign task now reach their "gave up" branch when their retries run out (before, Celery re-raised first and the branch never ran). A receipt that gives up gets `retries_exhausted_at`, a CRITICAL audit and the "Fiscalization Failed" tag on the Orders page. **Celery records those exhausted tasks as SUCCESS, not FAILURE (that is how the branch ends the task), so a monitor that alerts on FAILURE will see fewer of them. Watch `retries_exhausted_at` (§5b) instead.**
- **O2:** one rule for how many marking codes are free. Only a manual-stock product subtracts a Redis hold. An unpaid card order no longer holds codes against another buyer (Q3). **The loser of a race for the last codes is refused when the order is created, the order is cancelled and the customer gets the cancellation notice** (the refusal sentence is the backend's English text; older behaviour). Marking-code lines no longer write a Redis hold at all.
- **O3:** the staff inbox of incoming transfers fits one Telegram message. Rows are cut from the end and the last line says how many (`yana N ta`). Buttons are unchanged.
- **O4:** **bulk `send_email` is gone: the bulk route answers 400 "Invalid action"** (it only pretended to send). Bulk `deactivate` and the single status route share one self-guard: an admin cannot take their own account out of service, and in a bulk call that user is refused per item while the others go on.
- **O5:** **the admin labels that lost their amount or name now carry it in uz and ru.** Ten sites: five on Orders (prepayment recorded, extra to collect, edit-preview prepayment, edit-preview extra, loyalty change), four on the linked-accounts panel (unlink warning, suggestion evidence, unlink title, dismiss title), and the corporate-contract overlap summary. The delete confirmations of loyalty programs, tiers and rewards now name the item. A guard test fails on any new `t('key', \`...${x}\`)`.
- **O6:** **an edit up after an edit down is billed.** Before, a card order edited down (credit booked) and then up showed an extra in the preview but billed nothing. Now the extra is covered from that credit first, then collected at the door or left as a debt. Edits from the deploy on only (Q4, §5a lists the older ones). Business-account orders are unchanged (their extra stays on the contract).
- **O7:** **a sales agent's order held for a manager's approval hides Pay** (the retry-payment route answers 409 `awaiting_approval`), **refuses a payment-method change** (the modal shows the reason), and refuses a personal-card collection or an explicit cash collection until it is approved. The one exception: an admin adjustment that pays nothing on the order (an edit-down refund) still works. A Click link minted before the hold is left alone.
- **O8:** the driver's counters (`current_active_deliveries`, `total_deliveries`, `successful_deliveries`) are written under one row lock, so two simultaneous assignments no longer lose an update. The lock is also taken by Picked up, On the way and Arrived taps. Preparing locks its Order row at the lighter strength.
- **O9:** a Deliveries-page Returned and a staff Delivered for one driver can no longer deadlock (the Returned takes the driver row first).
- **O10:** the two admin order edits (Edit items, Edit collected cash) no longer upgrade their Order lock. No visible change.
- **O11:** **two raced vehicle renames or plates, or one receipt key on two products, answer 409 instead of 500**: `VEHICLE_NAME_TAKEN`, `VEHICLE_PLATE_TAKEN`, `STOCK_ACTION_BLOCKED` (`idempotency_key_reused`). The Van stock page already handles those codes.
- **O12:** **a database error while pricing a cart line or a product card now answers 500 instead of a 200 at the catalogue price.** Product cards and lists answer 500 on a DB error instead of a degraded 200 (Task 13). An ambiguous contract still falls back to the catalogue price, as today.
- **O13, O14, O19: not built** (recommendation was "leave"): credit may still pay a delivered cash debt; `debts_paid` keeps its two shapes; malformed items still answer 400 before the subscription and ownership checks.
- **O15:** the edit-down preview no longer says "Paid from the customer's balance: 0". It shows what was spent, what was returned to the balance, or that the balance does not change.
- **O16:** **a second edit up that the balance did not cover also tells the customer the total left to pay** (`total_left_on_delivery` or `total_left_due`). A first edit up has no total line.
- **O17:** **`max_stock_level` no longer reaches customer product payloads.** The admin Stock tag never shows a negative number: an accessory sold beyond stock reads 0 with a second line "N promised beyond stock". Out-of-stock judgement is unchanged.
- **O18:** **repeating an order through `POST /orders/repeat/<id>` now refuses with 409 and the Reorder sentence** when there is nothing to copy or the order is a subscription's delivery (Q1), as fill-from-order already did. No first-party client calls this route.
- **O20:** a raised pump on a delivered Click order gives one refusal (`accessory_after_delivery`), not two (Q2).
- **O21 (polish):**
  - a: the staff push's pen button disappears after the explanation is stored;
  - b: an unknown kind or status in a van-stock push reads a neutral "unknown" line, not the first member's sentence;
  - c: the accessory product page shows the live price, smallest order and delivery block;
  - d: add-on and estimate names are localized (uz, ru) from one rule, also on the order-edited notice and the public offer;
  - e: the "co-driver is delivering" refusal renders the base sentence plus the stop lines (the `_detail` row is gone);
  - f: the Vans tab shows an unhandled failure once and the Stock tab shows a spinner while loading;
  - g: a failed payment-method menu read in Create order shows one toast and an inline Alert, not one toast per line change;
  - h: the web checkout with no methods is styled and drops its empty radiogroup role;
  - i: in the customer bot, the add-on and remove buttons redraw the confirmation after a business refusal (a 4xx other than 401 and 429) and answer it once: **a sold-out add-on (`ORDER_STOCK_UNAVAILABLE`, a 400) reads the bot's out-of-stock sentence, the one Confirm gives for the same refusal**; a 409 reads the backend's own sentence; any other 4xx (a 404 for an offer that is gone) reads the generic text. A 401, 429, 5xx or transport error keeps the screen and the generic text;
  - j: **the agent's out-of-stock mark knows the quantity**: 2 pumps in stock, 5 typed, is marked; 2 typed is not (`orderable_up_to` is published);
  - k: an edited loyalty reward shows its product's name even when the picker dropped the product.

No pending default needs a flip. Q1 to Q4 are in §6.

## 1. Build

Build the images for `business_app`, `celery_worker`, `celery_beat`, `telegram_bot`, `staff_bot` and `admin_ui`.

```bash
docker compose build business_app celery_worker celery_beat telegram_bot staff_bot admin_ui
```

## 2. Migration

None. No table, column or constraint changes. `flask db upgrade` is a no-op and `flask db current` stays at the head of the previous batch:

```bash
docker compose exec -e FLASK_APP=business_app business_app flask db current   # b4e7a2c9d031 (head), unchanged
```

## 3. Seeds (in this order)

**First, back up the translations table** (the seeds below rewrite 32 rows to `{{amount}}`/`{{name}}` templates; §8 rolls back with the old seeds and keeps this dump as the fallback). The table is `translations` (`business_app/models/translation.py`, `__tablename__`). `-T`: no terminal, so nothing but the dump lands in the file:

```bash
docker compose exec -T postgres pg_dump -U postgres -d bluestream_db --data-only -t translations > translations_before_owner_decisions_batch.sql
```

The seeds run inside `business_app` and import the new code (the staff seed reads `shared/staff_constants.py`), so the first restart of §4 (`business_app`) comes before them. Do §4 step 1, then these three, then the rest of §4. **The staff seed MUST run BEFORE the `staff_bot` restart:** `staff_bot`'s `/health` answers 503 until its catalog has the new rows.

```bash
docker compose up -d --no-deps business_app
docker compose exec -T business_app python - < scripts/seed_backend_translations.py
docker compose exec -T business_app python - < scripts/seed_customer_link_translations.py
docker compose exec -T business_app python - < scripts/seed_staff_translations.py
```

Expected rows (counted from the staged diff, assuming prod holds the previous seed; an admin-edited row of a seeded key is overwritten, as on every deploy):

| Seed file | New keys | New rows | Rewritten rows |
|---|---|---|---|
| `seed_backend_translations.py` | 8 | 24 (8 keys x 3) | 29 (9 keys x 3: the 3 loyalty delete confirmations, `ui.orders.edit_prepayment_created`, `.edit_collect_extra_cash`, `.payment_prepayment`, `.payment_extra_cash`, `.loyalty_change`, `ui.corporate.overlap_conflicts_summary`; plus the uz and ru rows of `ui.orders.load_customer_context_failed`, which the previous seed wrote with the English text because it had no uz or ru) |
| `seed_customer_link_translations.py` | 3 | 9 | 3 (`dismiss_title`) |
| `seed_staff_translations.py` | 5 | 15 | 0 |

The 8 new backend keys: `api.orders.edited.total_left_on_delivery`, `api.orders.edited.total_left_due`, `api.orders.actions.pay.refusal.awaiting_approval`, `ui.orders.edit_reason.order_awaiting_staff_approval`, `ui.orders.payment_prepayment_card`, `ui.orders.payment_returned_to_balance`, `ui.orders.payment_balance_unchanged`, `ui.products.over_promised`. Every key is listed with its uz and ru text in §7.

Deleted staff row: `staff.error.api.bottle_session_crew_stock_under_way_detail` is no longer in the seed (O21e: the base row renders the stop lines). Its DB row stays and is harmless; nothing reads it. You may delete it by hand, or leave it.

`seed_web_ui_shop_translations.py` is not re-run (no change).

## 4. Restart order

`docker compose up -d --no-deps` recreates a service on its freshly built image (a plain `restart` would keep the old image). The names are the services in `docker-compose.yml`.

1. `business_app` (already done in §3). The web static files (checkout CSS and JS) ship inside it.
2. `celery_worker`, then `celery_beat`.
3. Seeds of §3 are done by now. Then `telegram_bot`, then `staff_bot`.
4. `admin_ui` last.

```bash
docker compose up -d --no-deps celery_worker celery_beat
docker compose up -d --no-deps telegram_bot staff_bot
docker compose up -d --no-deps admin_ui
```

Check: `docker compose logs -n 100 staff_bot` shows no missing-translation warning and its `/health` answers 200 (503 means the staff seed has not run).

## 5. Read-only prod checks

Run these in a read-only transaction. Nothing here changes data and none blocks the deploy. All four can run before or after.

### 5a. O6 (Q4): orders an earlier edit up under-billed

A paid order was edited down (an `order_edit_refund` credit was booked) and then up; the old rule billed nothing for the extra. The list is for you to decide case by case; nothing is billed or backfilled. The credit predicate is copied from `customer_credit_rebook_event_clause` (`cash_collection_service.py`): the event's `proof_data->>'flow'` is one of the re-booking flows, or its legacy `idempotency_key` starts with `order_edit_refund:`. Business-account and loyalty-points payments are left out by the B4 rule: a business-account extra stays on the contract and is not a ledger debt, and legacy loyalty-points rows likewise (`docs/decision_batch_deploy_runbook.md` §9, "B4, business account"). In code that is O6's rail split `grown_extra_is_cash` (`business_app/utils/payment_projection.py`): the new billing applies to cash, Click, Payme and card only, and keeps the old amount rule on exactly those two rails, so the new code would not bill them either and listing them would mislead. The SQL's exclusion is the exact complement of `grown_extra_is_cash`.

```sql
BEGIN READ ONLY;
WITH rebooked AS (
  SELECT e.order_id,
         SUM(e.amount) AS rebooked,
         bool_or(COALESCE(e.proof_data ->> 'flow', '') = 'order_edit_refund'
                 OR COALESCE(e.idempotency_key, '') LIKE 'order_edit_refund:%') AS has_edit_refund
  FROM cash_collection_events e
  WHERE e.order_id IS NOT NULL
    AND e.voided_at IS NULL
    AND (COALESCE(e.proof_data ->> 'flow', '') IN ('order_cancel_prepaid_credit', 'order_edit_refund')
         OR COALESCE(e.idempotency_key, '') LIKE 'order_edit_refund:%')
  GROUP BY e.order_id
)
SELECT o.id AS order_id, o.order_number, o.status AS order_status,
       p.payment_method, p.status AS payment_status,
       o.total_amount, p.amount AS payment_amount, r.rebooked,
       (o.total_amount + r.rebooked - p.amount) AS under_billed
FROM rebooked r
JOIN orders o ON o.id = r.order_id
JOIN payments p ON p.order_id = o.id
WHERE r.has_edit_refund
  AND o.status <> 'cancelled'
  AND p.payment_method NOT IN ('business_account', 'loyalty_points')
  AND p.amount < o.total_amount + r.rebooked
ORDER BY o.id;
ROLLBACK;
```

No rows: nothing to decide. Rows: `under_billed` is the extra the customer was never asked for after the edit up (the order's total plus its credit, minus what the payment says). Whether to bill it, forgive it or ignore it is your call per order.

### 5b. O1: receipts that silently gave up before the fix

A fiscal receipt that used up its retries before this deploy has no `retries_exhausted_at` (the branch that stamps it never ran). After the deploy new ones get the stamp; these old ones do not. Receipts already completed are left out.

```sql
BEGIN READ ONLY;
SELECT f.id, f.payment_id, f.status, f.attempts, f.last_attempt_at, f.failure_reason
FROM payment_fiscalizations f
WHERE f.attempts >= 4
  AND f.retries_exhausted_at IS NULL
  AND f.status <> 'completed'
  AND f.last_attempt_at < now() - interval '1 hour'
ORDER BY f.last_attempt_at DESC NULLS LAST;
ROLLBACK;
```

`attempts` counts every processing start, every OFD-refresh poll and every manual business-account consumption, and is never reset, so on its own it does not mean "gave up": a receipt waiting on OFD polls, or one re-queued from the Orders page and still in flight, can have 4 or more. A row here has had at least 4 processing attempts and nothing since for an hour (the side-effect reconcile runs every 15 minutes and stamps `last_attempt_at` on whatever it re-drives; the task's own retries are a minute apart), so it is not in flight. Each row is a payment whose receipt was never filed: re-queue it from the Orders page or hand it to whoever files receipts.

### 5c. O8 (optional): drivers whose cached counter differs from the live count

The live count is the driver's deliveries in Assigned, Picked up, On the way or Arrived (`ACTIVE_DELIVERY_STATUSES`). A mismatch is a lost update from before the lock. The next counter write of each driver (any assignment, status tap, pull-back or cancel) rewrites it, so nothing needs doing.

```sql
BEGIN READ ONLY;
SELECT dp.user_id, dp.current_active_deliveries AS cached, COALESCE(c.live, 0) AS live
FROM delivery_persons dp
LEFT JOIN (
  SELECT delivery_person_id, count(*) AS live
  FROM deliveries
  WHERE status IN ('assigned', 'picked_up', 'in_transit', 'arrived')
  GROUP BY delivery_person_id
) c ON c.delivery_person_id = dp.user_id
WHERE COALESCE(dp.current_active_deliveries, 0) <> COALESCE(c.live, 0)
ORDER BY dp.user_id;
ROLLBACK;
```

Not run: the one-line fix that sets each driver's counter to the live count is what the next counter write does by itself, under the new lock. Running it by hand is optional, and this runbook does not run it.

### 5d. Final fix A-I1: edit-down refunds that landed on their own order

Before this fix, the edit-down of a card order that had grown with its extra still owed posted its `order_edit_refund` credit BEFORE the payment was re-priced. The allocator then paid the order's own stale extra with it: the admin was told "prepayment credit recorded", the customer's balance never showed it, and the card had paid more than the edited order. §5a does not find these (their payment amount equals the total plus the credit). This lists every live `auto` allocation of an edit-refund event on its own order's payment. A later edit up that spends the credit on the same order is a `prepaid_credit` allocation and is not listed. Columns checked against `business_app/models/payment.py` (`cash_collection_events`, `cash_collection_allocations`, `payments`) and `business_app/models/order.py` (`orders`).

```sql
BEGIN READ ONLY;
SELECT e.id AS refund_event_id, e.occurred_at, o.id AS order_id, o.order_number, o.status AS order_status,
       o.total_amount, p.id AS payment_id, p.payment_method, p.status AS payment_status,
       p.amount AS payment_amount, p.amount_collected,
       e.amount AS refund_amount, e.unapplied_amount,
       a.id AS allocation_id, a.allocated_amount AS allocated_on_own_payment, a.allocated_at
FROM cash_collection_events e
JOIN cash_collection_allocations a
  ON a.cash_collection_event_id = e.id AND a.reversed_at IS NULL AND a.allocation_mode = 'auto'
JOIN payments p ON p.id = a.payment_id AND p.order_id = e.order_id
JOIN orders o ON o.id = e.order_id
WHERE e.voided_at IS NULL
  AND (COALESCE(e.proof_data ->> 'flow', '') = 'order_edit_refund'
       OR COALESCE(e.idempotency_key, '') LIKE 'order_edit_refund:%')
ORDER BY e.id;
ROLLBACK;
```

No rows: nobody was hit. Rows: `allocated_on_own_payment` is credit the customer was promised and never got (it paid the order's own extra instead, an extra the edit itself removed). Whether to re-credit it is your call per order; nothing is backfilled.

## 6. Known limits

Questions you were asked and the default that was built:

- **Q1 (O18):** a subscription's delivery can no longer be repeated through `POST /orders/repeat/<id>` (409), as every Reorder button already refuses it. Flip: keep the old line check in `repeat_order_for_user` and only change the status code.
- **Q2 (O20):** after delivery, the "needs a cash order" warning stays for a cash-only product that is not an accessory (only accessories are refused by `accessory_after_delivery`). Identical to "skip it after delivery" for today's catalogue. Flip: drop that warning entirely after delivery.
- **Q3 (O2):** an unpaid card order no longer holds marking codes against other buyers. Two buyers racing for the last codes can both reach checkout; the loser is refused at order creation and sees a cancellation, with no money taken. Card orders take their codes at creation, so this only matters for orders whose codes are first taken at the Click prepare step.
- **Q4 (O6):** no backfill. Orders under-billed before the deploy are listed by §5a for you to decide case by case.

Closed by this batch (they were "Known limits" in `docs/decision_batch_deploy_runbook.md` §9):

- "B4, grown order after a reduction" (O6).
- "B4, second edit-up message" (O16).
- Bulk `send_email` does nothing, and bulk `deactivate` has no self-guard (O4).
- `check_availability` subtracts the codes of a card order twice between Click prepare and confirm (O2).

Calls made for you (rulings in the build, each cheap to reverse):

- **O1, marking-code replenish:** its run rows stayed RUNNING when a retry ended. Each retried attempt's row is now finalized with an existing failed status (no migration). One logical failure leaves up to 4 FAILED rows, one per attempt (intended).
- **O2, orphan order:** the last-code race used to leave a PENDING order behind. It now takes the same cancel path as the Tax Committee outage.
- **O7, collections on a held order:** a personal-card collection or an explicit collection naming a held undelivered cash order is refused too, not only Pay. An admin adjustment that "pays nothing on the order" (a ledger receivable, the allocator's own predicate) stays allowed so an edit-down refund of a prepaid held order still works.
- **O7, left alone on purpose (owner decision 2026-12-07):** a customer's own prepaid balance still settles a held agent order at booking, in the post-collection sweep and on an edit (it is their prepayment; a reject-then-cancel re-books the credit). A Click order that was held before this deploy keeps its Click deadline and reopen window running while it waits.
- **O8:** the Picked up, On the way and Arrived taps take the driver row lock too (the brief only named Delivered and Failed); the race tests showed they lost updates the same way. The admin bulk "process" action is a second copy of Mark preparing and takes no counter sync; left for a later cleanup.
- **O6, business account:** an order on a business account edited down still books an `order_edit_refund` credit (today's behaviour, pinned by a test). Its extra on an edit up stays on the contract.
- **Revenue totals:** the dashboard `charts.payment_methods` totals and the payments analytics `total_revenue` sum each payment's face amount, which double-counts re-booked credit (an older class of bug). No admin page reads them; the financial summary is correct and pinned. Left alone.
- **O12:** product cards and lists answer 500 on a database error. A few customer surfaces still read a product name with a bare `get_translated("name")` that can be empty (subscription messages, `product_service`, the product-card partial); they were not part of the one-rule swap.
- **O21i:** on the add-on and remove buttons, a sold-out add-on (`ORDER_STOCK_UNAVAILABLE`, the cart route's 400) shows the bot's out-of-stock sentence, the same one Confirm shows; a 409 shows the backend's own sentence, as the quick-order screen already does; any other refusal (a 404 for an offer that is gone) redraws with the generic text.
- **Customer copy:** the Reorder refusal sentence is a little rejection-toned (older copy). It was not reworded here.
- **Admin polish left:** the card prepayment sentence also appears for a business-account order on the edit preview; a failed address read on Orders can toast a second time; the guard test has blind spots for variable or backtick keys (zero live hits today).
- **Staff mark:** the agent's out-of-stock mark for a marking-code product asks as a cash order (older behaviour).

## 7. Native read (uz + ru)

Each line below is marked `# NATIVE-READ` in its seed file. A native speaker should read them before the seeds run; the English is the reference. The texts are copied from the staged seed files.

### `seed_backend_translations.py`

Customer rows:

| Key | uz | ru | Where it shows |
|---|---|---|---|
| `api.orders.actions.pay.refusal.awaiting_approval` | Jamoamiz bu buyurtmani tasdiqlamoqda. Tasdiqlanishi bilan uni to'lashingiz mumkin. | Наша команда подтверждает этот заказ. Оплатить его можно сразу после подтверждения. | bot and web, the sentence where Pay is hidden on a held agent order |
| `api.orders.edited.total_left_on_delivery` | Jami {to_pay} so'm yetkazib berishda to'lanadi. | Всего при доставке к оплате {to_pay} сум. | the order-edited message after a second edit up, order not delivered |
| `api.orders.edited.total_left_due` | Jami yana {to_pay} so'm to'lanishi kerak. | Всего к оплате осталось {to_pay} сум. | the same message, order delivered |

Admin rows (`ui.orders.*`, `ui.products.*`, `ui.loyalty.*`, `ui.corporate.*`):

| Key | uz | ru | Where it shows |
|---|---|---|---|
| `ui.orders.edit_prepayment_created` | Mijoz uchun {{amount}} UZS oldindan to'lov krediti qayd etildi. | Клиенту зачислен кредит предоплаты {{amount}} UZS. | Orders, notice after an edit that recorded a prepayment |
| `ui.orders.edit_collect_extra_cash` | Shaxsiy karta to'lovi orqali qo'shimcha {{amount}} UZS yig'ing. | Соберите доплату {{amount}} UZS через «Оплата на личную карту». | Orders, notice after an edit that needs an extra collected |
| `ui.orders.payment_prepayment` | {{amount}} UZS oldindan to'lov krediti qayd etiladi | Будет записан кредит предоплаты {{amount}} UZS | Orders, edit preview payment line |
| `ui.orders.payment_prepayment_card` | {{amount}} UZS oldindan to'lov krediti qayd etiladi (karta to'lovi qaytarilmaydi; kredit mijozning keyingi naqd buyurtmalarini to'laydi) | Будет записан кредит предоплаты {{amount}} UZS (оплата картой не возвращается; кредит оплатит следующие заказы клиента за наличные) | the same line for a card order (new whole sentence) |
| `ui.orders.payment_extra_cash` | Shaxsiy karta to'lovi orqali qo'shimcha {{amount}} UZS NAQD yig'ing (karta qayta yechilmaydi) | Соберите доплату {{amount}} UZS НАЛИЧНЫМИ через «Оплата на личную карту» (карта повторно не списывается) | the same preview, extra collected in cash |
| `ui.orders.payment_returned_to_balance` | Mijoz balansiga qaytarildi | Возвращено на баланс клиента | the edit-down preview, balance went up |
| `ui.orders.payment_balance_unchanged` | Mijoz balansi o'zgarmaydi | Баланс клиента не меняется | the edit preview, balance does not move |
| `ui.orders.loyalty_change` | {{old}} AquaCoins → {{new}} AquaCoins | {{old}} AquaCoins → {{new}} AquaCoins | the edit preview, loyalty line (same in all three languages) |
| `ui.orders.edit_reason.order_awaiting_staff_approval` | Bu buyurtma Buyurtmalarni tasdiqlash sahifasida menejer tasdig'ini kutmoqda; ungacha to'lov usulini o'zgartirib bo'lmaydi. | Этот заказ ждёт подтверждения менеджера на странице «Подтверждение заказов»; до этого способ оплаты изменить нельзя. | Orders, Change payment method modal on a held order |
| `ui.orders.load_customer_context_failed` | Mijozning to'lov usullarini yuklab bo'lmadi | Не удалось загрузить способы оплаты клиента | Create order, inline Alert under the payment-method field |
| `ui.products.over_promised` | Qoldiqdan {{count}} ta ortiq va'da qilingan | Обещано сверх остатка: {{count}} | Products, second line under the Stock tag of an over-promised accessory |
| `ui.corporate.overlap_conflicts_summary` | {{count}} ta ziddiyat: {{products}} ta mahsulot va {{contracts}} ta shartnomada. | Конфликтов: {{count}} — товаров: {{products}}, договоров: {{contracts}}. | Corporate contracts, the overlap summary |
| `ui.loyalty.delete_confirm_message` | {{name}} sodiqlik dasturini o'chirishni tasdiqlaysizmi? | Вы уверены, что хотите удалить программу лояльности {{name}}? | Loyalty programs, delete confirmation |
| `ui.loyalty.delete_tier_confirm_message` | {{name}} darajasini o'chirishni tasdiqlaysizmi? | Вы уверены, что хотите удалить уровень {{name}}? | Loyalty programs, tier delete confirmation |
| `ui.loyalty.reward_delete_confirm_message` | {{name}} mukofotini o'chirishni tasdiqlaysizmi? | Вы уверены, что хотите удалить награду {{name}}? | Loyalty rewards, delete confirmation |

### `seed_customer_link_translations.py` (admin UI, linked accounts panel)

| Key | uz | ru | Where it shows |
|---|---|---|---|
| `ui.users.linked_accounts.dismiss_title` | {{name}} boshqa shaxs deb belgilansinmi? | Отметить {{name}} как другого человека? | the dismiss-suggestion confirm title |
| `ui.users.linked_accounts.unlink_title` | {{name}} bu mijozdan ajratilsinmi? | Отвязать {{name}} от этого клиента? | the unlink confirm title |
| `ui.users.linked_accounts.unlink_non_terminal_warning` | Tekshirish kerak bo'lgan jarayondagi buyurtmalar: {{count}} | Заказы в работе, которые нужно проверить: {{count}} | the unlink confirm, in-flight orders warning |
| `ui.users.linked_accounts.suggestion_evidence` | {{distance}} km uzoqlikda · {{addresses}} ta umumiy manzil · ball {{score}} | {{distance}} км · общих адресов: {{addresses}} · оценка {{score}} | a link suggestion's evidence line |

### `seed_staff_translations.py` (staff bot)

| Key | uz | ru | Where it shows |
|---|---|---|---|
| `staff.delivery.inbox_more` | yana {count} ta | ещё {count} | the transfers inbox text, last line when rows were cut to fit one message |
| `staff.stock.load_kind.unknown` | 🚚 {actor} {vehicle} uchun tovar yozdi | 🚚 {actor} записал товар на {vehicle} | a van-load push whose kind this bot does not know |
| `staff.stock.count_kind.unknown` | 🔢 {counter} {vehicle}ni sanadi ({time}) | 🔢 {counter} пересчитал {vehicle} ({time}) | a van-count push, unknown kind |
| `staff.stock.transfer_status.unknown` | 🚚 O'tkazma {sender} → {receiver}: holati yangilandi | 🚚 Передача {sender} → {receiver}: статус обновлён | a transfer push, unknown status |
| `staff.stock.screen.case.unknown` | ⚠️ {date}: {product} ×{quantity} — izoh kerak | ⚠️ {date}: {product} ×{quantity} — нужно объяснение | the 🚚 screen, a case of an unknown kind |

### uz apostrophe style (no code change)

All the rows above write the uz apostrophe as the straight `'` (o'chir, to'lov), like the rest of the backend seeds. `scripts/seed_web_ui_shop_translations.py` (the web shop) uses a different uz style by its own header: `‘` in o‘/g‘ and `’` for the tutuq belgisi, never `ʻ` or a straight `'`. The two styles are not mixed inside one screen today (the shop seed feeds only the public web shop, the rows above feed the admin pages, the bots and the order-edited message). Decide once, when the native reader reads these tables, whether the straight style should change; nothing in this batch touches the shop seed.

## 8. Rollback

No migration ran, so a rollback is code plus translations.

1. Check out the previous commit (4cb1f47c), rebuild the six images of §1 and recreate them in §4's order with `docker compose up -d --no-deps`.
2. Put the old copy back by re-running the OLD seeds from that checkout, after `business_app` is on the old image: `seed_backend_translations.py` and `seed_customer_link_translations.py` (the commands of §3). They rewrite the 32 rows of §3 to their old text and drop those rows' cached values in Redis (`Translation._invalidate_translation_cache`); a hand-written SQL `UPDATE` would not, and the admin `ui.*` cache lives 24 hours. One exception, harmless: `ui.orders.load_customer_context_failed` keeps its new uz and ru text, because the old seed has none and does not overwrite localized rows. The 24 + 9 + 15 new rows can stay (nothing in the old code reads them).
3. The §3 dump (`translations_before_owner_decisions_batch.sql`) is the fallback if a row must be compared or recovered by hand. It is data-only and `translation_audit` references `translations.id`, so never truncate and reload `translations` from it; read the old value of a key from the dump instead.
4. The staff `_detail` row (`staff.error.api.bottle_session_crew_stock_under_way_detail`) was never deleted, so the old `staff_bot` finds it.

What an admin sees after a code-only rollback (step 1 without step 2): the old pages call those keys with no values, and i18next leaves the seeded placeholders in place, so they read literally, for example "Prepayment credit of {{amount}} UZS will be recorded" or "Are you sure you want to delete the loyalty program {{name}}?". Nothing breaks and no money moves; the copy is wrong until step 2 restores the old rows.
