# Accessories and van stock: deploy checklist (owner)

Build: plan `docs/superpowers/plans/2026-11-19-accessories-van-stock.md`, spec
`docs/superpowers/specs/2026-11-18-cash-only-accessories-design.md` (rev 9; §6.29 is the deploy section this list
completes). One release. **The prod database is not the dev database**: everything below runs on prod with the image
of the commit that holds this build. Dev was migrated, seeded and driven on 2026-12-01 (Task 45 report).

No new environment variables, secrets, volumes, ports, Python or npm dependencies. Celery gains one module in
`include` (`business_app.tasks.van_stock_tasks`) and three beat entries.

## 0. Before the release (read-only)

1. Commit the staged build as its own commit (the build is staged only; nothing is committed).
2. Run the read-only prod checks below on the Pi. (They come from `docs/superpowers/specs/2026-11-18-prod-readonly-checks.sql`,
   sections 2 and 3, but `docs/superpowers/` is git-ignored, so that file is only on the owner's machine; the SQL is
   inlined here instead. Section 3(b), delivery days with a co-driver and the average drivers per day, is left out
   here: it informs the crew-liability decision, not this deploy. Pipe it from the original file over ssh if you
   want it.) Everything runs inside one `BEGIN READ ONLY` transaction and ends with `ROLLBACK`:
   ```bash
   ssh <prod-host>
   cd <the BlueStream checkout>
   docker compose exec -T postgres psql -U postgres -d bluestream_db -v ON_ERROR_STOP=1 <<'SQL'
   BEGIN READ ONLY;
   -- (1) Every active product, its category, and whether Click can fiscalize it
   SELECT p.id, p.name, p.size, p.volume, p.base_price, c.name AS category,
          COALESCE(f.fiscalization_enabled, false) AS fiscal_on,
          COALESCE(f.requires_marking_codes, false) AS marking_codes,
          p.stock_quantity, p.min_stock_level
   FROM products p
   LEFT JOIN product_categories c ON c.id = p.category_id
   LEFT JOIN product_fiscal_profiles f ON f.product_id = p.id
   WHERE p.is_active ORDER BY p.id;
   -- (2) Click/card orders of the last 90 days holding a product with fiscalization off
   SELECT p.id, p.name, count(DISTINCT o.id) AS click_orders
   FROM orders o
   JOIN order_items oi ON oi.order_id = o.id AND NOT oi.is_reward_item
   JOIN products p ON p.id = oi.product_id
   LEFT JOIN product_fiscal_profiles f ON f.product_id = p.id
   WHERE o.payment_method IN ('click', 'card') AND o.created_at > now() - interval '90 days'
     AND NOT COALESCE(f.fiscalization_enabled, false)
   GROUP BY p.id, p.name;
   -- (3) The rail split of the last 90 days
   SELECT payment_method, count(*) FROM orders
   WHERE created_at > now() - interval '90 days' GROUP BY 1 ORDER BY 2 DESC;
   -- (4) How often drivers shared a van: bottle trips of the last 90 days by crew size
   WITH trips AS (
     SELECT s.id, s.driver_user_id,
            (SELECT count(DISTINCT m.member_driver_id) FROM driver_session_memberships m
              WHERE m.session_id = s.id AND m.member_driver_id <> s.driver_user_id) AS co_drivers
     FROM driver_bottle_sessions s
     WHERE s.closed_at IS NULL OR s.closed_at > now() - interval '90 days'
   )
   SELECT co_drivers + 1 AS crew_size, count(*) AS trips, count(DISTINCT driver_user_id) AS trip_owners
   FROM trips GROUP BY 1 ORDER BY 1;
   -- (5) Co-driver joins of the last 90 days
   SELECT count(*) AS joins, count(DISTINCT member_driver_id) AS co_drivers,
          count(DISTINCT session_owner_id) AS trip_owners
   FROM driver_session_memberships WHERE joined_at > now() - interval '90 days';
   ROLLBACK;
   SQL
   ```
3. **Classify every active product as water or not** (spec §6.29 "Before building" 2). Every water product (18.9 L,
   10 L, 5 L, ...) stays in a water category; only what is not water goes into the "Aksessuarlar" category in §5.2
   and §5.3.
4. A local lawyer confirms the Labour Code articles before the first **charge** decision on a case (spec §6.29).
5. `flask db current` on prod. This build's migration chains on the 10 L migration: if prod is still before
   `9c4e2a7d1b58` (`20261119_1200_ten_litre_trip_units.py`), step 1 applies both, in order.
6. Snapshot `translations` before any seed:
   `docker compose exec postgres pg_dump -U postgres -d bluestream_db -t translations > translations_before_van_stock.sql`
7. **Pull this code on the host** before §1: on the Pi, in the BlueStream checkout, `git pull` (or the usual release
   process) so the working tree is the commit of step 1; `git log -1 --oneline` shows it, and
   `ls business_app/migrations/versions/20261119_1300_accessories_van_stock.py` finds the migration. §1 runs the
   migration from this tree (`business_app` is volume-mounted), and §2 pipes the seeds from it.

## 1. Migration

`docker compose exec -e FLASK_APP=business_app business_app flask db upgrade`
(the CLAUDE.md form without `-e FLASK_APP` is broken). Head afterwards: `4e7a1c9b2d63`
(`business_app/migrations/versions/20261119_1300_accessories_van_stock.py`, down revision `9c4e2a7d1b58`, the 10 L
`20261119_1200_ten_litre_trip_units.py`). It creates `vehicles`, `stock_holdings`, `stock_movements`,
`stock_counts`, `stock_count_lines`, `stock_loads`, `stock_cases`, `stock_transfers`, `stock_transfer_lines` and
`product_offer_dismissals`, and adds `product_categories.kind`, `products.cash_only`, `products.suggest_at_checkout`
and `driver_bottle_sessions.vehicle_id`. It writes no business rows.

## 2. Seeds (in this order, each piped by stdin: `docker compose exec -T business_app python - < scripts/<seed>`)

**A seed upserts over whatever the row holds, including copy an admin edited on prod. Compare first:** load the
snapshot of step 0.6 and, for each seed, list the `(key, language)` rows whose prod value differs from the seed's
value; keep (re-apply after the seed) any prod edit you want to keep.

1. `seed_backend_translations.py` (api.*, telegram.*, ui.* keys: order/product/price-change/loyalty/corporate refusals,
   the add-on row, the empty payment menu, the order-edit reasons).
2. `seed_staff_translations.py` (the staff bot's `staff.stock.*`, `staff.trip.*`, `staff.error.api.*` keys).
   **Must run before `staff_bot` restarts**: the bot's `/health` checks its required keys and answers 503 without them.
3. `seed_ui_van_stock_translations.py` (the admin Van stock page, and the Orders and Delivery pages' Delivered
   refusal `van_stock_not_on_board_*`; category `ui_staff`, bare `van_stock_*` keys; 843 rows). The plan's name `seed_van_stock_ui_translations.py` is stale.
4. `seed_ui_product_categories_translations.py` (the categories page's Kind select and its refusal).
   **Since 2026-12-01 it skips rows another admin page holds** (see "Found on the dev drive" below) and prints each
   skipped `(key, language, category)`; that is expected, nothing to do.
5. `seed_ui_subscriptions_translations.py` (the Subscriptions page's not-subscribable refusal).
6. `seed_web_ui_checkout_translations.py` (the web checkout's empty payment menu).
7. `seed_web_ui_shop_translations.py` (the web shop's sold-out card).

Dev counts for reference (2026-12-01): 1368 rows created (ui_staff 825, staff_bot 408, ui 87, telegram 18,
ui_product_categories 15, api 6, web 6, ui_subscriptions 3); no other row changed once the step-4 fix is in. The final
fix wave (2026-12-02) adds 18 `ui_staff` rows (`van_stock_not_on_board_<reason>` ×5 and `van_stock_on_board_line`, in
uz/ru/en), so prod creates 1386 (ui_staff 843).

**If an earlier run of `seed_ui_product_categories_translations.py` already moved prod rows** (the query in "Found on
the dev drive" below lists any of the 14 keys under `ui_product_categories`): after step 4, re-run
`seed_ui_time_slots_translations.py`, `seed_ui_tryouts_translations.py` and `seed_ui_bottle_tracking_translations.py`
to give the rows back to their pages. They upsert, so compare first, as above (keep any prod edit you want). Two more
seeds share bare keys with the categories page: `seed_ui_notifications_translations.py` and
`seed_ui_translations_page_translations.py`; whichever of these runs last owns the shared row. A key the categories
seed skipped (it prints each) shows the categories page's English fallback in that language until decision 21 is
settled.

## 3. Rebuild and restart (this order)

1. `business_app` (rebuild + restart).
2. `celery_worker` (new module in `include`; without the restart the `van_stock.*` tasks are unregistered and every
   van-stock alert publish fails). Check: `celery -A business_app.tasks.celery_app inspect registered` lists nine
   `van_stock.*` tasks.
3. `celery_beat` (three new entries: `van-stock-transfer-alerts` every 15 min, `van-stock-daily-digest` 09:00,
   `van-stock-integrity-check` 03:30).
4. `telegram_bot` and `staff_bot` (after step 2's staff seed; `staff_bot` `/health` on :8081 must answer 200).
   `business_app` must already be on the new code when `staff_bot` starts (the operator product list sends
   `price_list: true`, which the old backend ignores).
5. `admin_ui` (rebuild: Van stock page, product/category forms, order-edit and Delivered refusals).

## 4. The categories cache

`GET /api/v1/products/categories` is cached for 5 minutes. A cached answer from before the release has no `kind`, and a
category with no `kind` reads as water, so for up to 5 minutes the bot shows no accessory row. Either wait 5 minutes
after step 3, or clear the cached answers (only these keys, never FLUSHDB):
`docker compose exec -T business_app python -c "from business_app import create_app; app=create_app(); ctx=app.app_context(); ctx.push(); from business_app.utils.category_cache_dispatch import clear_cached_category_lists as c; c()"`
After the release a commit-time listener clears it on every product or category change.

## 5. Go-live setup (admin, on the admin UI)

1. Van stock page → create the **van** (name and plate). Trips already open stay without a van; each driver's next trip
   (next shift) opens on it, preselected on the Load screen, with no count (nothing on record).
2. Create the **"Aksessuarlar"** category (Kind: Accessory; the kind locks once it holds products).
3. Create each accessory product: **Cash only** on, fiscalization off, **Alert at**, photo, uz/ru/en name and
   description, **Suggest at checkout** on the pump, Minimum order quantity 1. Stock starts at 0; the Stock column
   shows what can be sold.

   **Moving an existing product into Accessories** (changing its category) is refused unless all of the following
   hold (`ProductService.check_product_save` / `_check_product_facts`), with these codes:
   - stock 0: 409 `PRODUCT_STOCK_NOT_ZERO` (`details.reason` `stock`); receive the units on the Van stock page instead;
   - no line on an open order (pending, confirmed, preparing, out for delivery), whatever its rail: 409
     `PRODUCT_STOCK_NOT_ZERO` (`reason` `open_order`). This already covers "no open non-cash order", which the next
     rule also names;
   - no active free-product reward naming it: 409 `PRODUCT_NAMED_BY_REWARD`;
   - not on a live or paused (or trial) subscription, no contract bank-transfer price or prepayment line, no open
     non-cash order, no pending price change: 409 `PRODUCT_FACT_CHANGE_BLOCKED` (`reason` `live_subscription`,
     `contract_bank_price`, `contract_prepayment_line` (both with `details.contracts`), `open_non_cash_order`,
     `pending_price_change`);
   - **Cash only** ticked, or fiscalization on: 409 `PRODUCT_FACT_CHANGE_BLOCKED` (`reason` `fiscalization_off`);
   - track inventory on and no marking codes: 409 `PRODUCT_STOCK_MANAGED_BY_VAN_STOCK` (`details.attempted`
     `track_inventory` / `requires_marking_codes`);
   - not returnable and not counted on the bottle trip: 400 `PRODUCT_ACCESSORY_RETURNABLE` / `PRODUCT_COUNTED_TWICE`;
     not a try-out: 400 `PRODUCT_ACCESSORY_TRYOUT` (a move that does not mention it turns try-out off by itself).

   `min_order_quantity` 1 is **not** enforced by the save. Set it to 1 by hand: an accessory with a higher minimum is
   never offered as the checkout add-on, and one priced under 20 000 is forced to N× anyway (decision 9).
4. Van stock → **Receive** what is on the shelf (reason "supplier" or "already in stock").
5. **Count the warehouse** (blind count).
6. Once a driver's trip is open on the van, **Load** it: the load starts with its blind count; units already on the van
   show as "over" and are decided **Found**. The driver answers the load ✅/❌ in the staff bot.

## 6. Check on prod (spec §6.29 step 7)

- Home hero and the ProductGroup JSON-LD unchanged; feeds (`/feeds/*`, `llms.txt`) water-only.
- A water + pump basket offers **only Cash** (`GET /api/v1/payments/methods?items=<water>:1,<pump>:1`); a water-only
  basket offers what it did yesterday (dev 2026-12-01: pump-only → cash; water-only → cash + Click).
- `GET /api/v1/cart` has no internal fields (`cash_only`, `suggest_at_checkout`, `min_stock_level`, `vehicle_id`,
  `accountable_driver`, van name or plate, driver names).
- The customer bot's list shows the pump's availability (❌ sold out when nothing can be sold) and one row per
  accessory category with an active product.
- An 18.9 L and a 10 L order behave as yesterday (trip lines, load, Delivered, close).
- The staff bot's 🚚 screen opens; `/health` 200; the worker lists the `van_stock.*` tasks.

## 7. Rollback

- **Before §5 (no van-stock data yet):** the schema can go back. Run
  `docker compose exec -e FLASK_APP=business_app business_app flask db downgrade 9c4e2a7d1b58`, then deploy the
  previous commit and rebuild/restart as in §3. The downgrade refuses (and changes nothing) while any van-stock row,
  van-bound trip, non-water category, product without a size, or product with **Cash only** or **Suggest at checkout**
  set exists: it names what it found.
- **After §5 (go-live):** the downgrade refuses while that data exists, so a rollback is **code only**, and the schema
  stays at `4e7a1c9b2d63` (the old code reads none of the new tables, and every new column has a server default).
  The old code knows nothing of accessories: they become ordinary products, and it sells them on Click (it ignores
  `cash_only`). So, in this order: (1) on the Products page, **deactivate every accessory product**; (2) deploy the
  previous commit **plus this build's migration file** and rebuild/restart as in §3. The one-shot `migrate` compose
  service runs `flask db upgrade` and every app service waits for it to succeed; the previous commit has no
  `business_app/migrations/versions/20261119_1300_accessories_van_stock.py`, so with the database at `4e7a1c9b2d63`
  the upgrade fails ("Can't locate revision 4e7a1c9b2d63") and nothing starts. Roll back with a revert commit that
  keeps that one file (or copy it into the old checkout before building). Van-stock data stays in its tables for a
  later roll forward.

## uz/ru copy the owner must read (`# NATIVE-READ` in the seeds)

Every new uz and ru string carries `# NATIVE-READ` in its seed; read them before or right after the release.
910 marked lines, by seed and key prefix:

- `seed_staff_translations.py` (259 lines, 136 keys): `staff.stock.*` (screen, notify, answer, case, case_decision,
  case_kind, count_kind, load_kind, give, receive, inbox, line, no_van, not_on_board, transfer_block, transfer_status,
  write_off_reason), `staff.trip.*` (incl. `staff.trip.van_block.*`), `staff.error.api.*`, `staff.order.*`
  (`no_rails_basket`, `out_of_stock`), `staff.menu.*`.
- `seed_ui_van_stock_translations.py` (562 lines, 281 keys): `van_stock_*` (vans, counts, cases, decide, decision,
  movements, transfers, handovers, load, block, error, reason, place, col, tab, nav, not_on_board, on_board_line, ...).
- `seed_backend_translations.py` (73 lines, 37 keys): `ui.products.*` and `ui.products.error.*`,
  `ui.orders.edit_reason.*`, `ui.orders.*`, `ui.users.*`, `ui.price_changes.error.*`, `ui.loyalty.error.*`,
  `ui.corporate.error.*`, `telegram.orders.*` (add-on row, empty payment menu), `telegram.products.*`,
  `api.orders.error.*`, `api.subscriptions.error.*`.
- `seed_ui_product_categories_translations.py` (10 lines): `category_kind*`, `error_kind_locked`.
- `seed_ui_subscriptions_translations.py` (2): `sub_error_product_not_subscribable`.
- `seed_web_ui_checkout_translations.py` (2) and `seed_web_ui_shop_translations.py` (2): `web.checkout.*`,
  `web.shop.*` (empty payment menu, sold-out card).

The neutral refusal `staff.error.api.stock_answer_stale` (Task 12 ruling) is among them.

## Found on the dev drive (2026-12-01), fixed in this build

`seed_ui_product_categories_translations.py` (existing seed, bare keys) overwrote 42 rows of three other admin pages:
the admin UI serves each scoped namespace by category with bare keys while `translations` is unique on
`(key, language)`, and the shared upsert rewrites the row's value **and category**. 14 keys (`actions`, `active`,
`cancel`, `create_failed`, `created`, `delete`, `delete_failed`, `inactive`, `name`, `name_placeholder`,
`name_required`, `search_placeholder`, `status`, `update_failed`) moved from `ui_time_slots` (27 rows), `ui_tryouts`
(9) and `ui_bottle_tracking` (6) to `ui_product_categories`, e.g. Time slots' "Time slot created successfully" became
"Created" and those pages lost the keys (uz/ru admins see English fallbacks). The seed now leaves a row another
category holds alone and reports it (test `tests/unit/test_ui_product_categories_translations_seed.py`); dev's 42
rows were restored from the snapshot. **On prod, check first** whether an earlier run already moved them:
`select key, language, category from translations where key in (<the 14 keys>) and category like 'ui_%' order by 1,2;`
If any row is listed under `ui_product_categories`, apply the remedy at the end of §2. The lasting fix (namespaced
keys, or uniqueness on `(key, language, category)`) is an owner decision below (21).

## Owner decisions pending (defaults built)

One line each; the default in brackets is what the build does today.

1. Bulk user actions (O1): what "suspend" and "delete" mean. [suspend → INACTIVE (reversible); delete refused per user
   `BULK_ACTION_UNSUPPORTED`, nothing written]
2. Delivery page, plain admin (no driver role) marking a CASH order delivered fails "Collector must be an authorized
   delivery driver" (pre-existing): (a) record the delivery's driver as collector, or (b) keep. [(b); the Orders page
   works for any admin. On an accessory order the van cannot cover, the Delivery page's refusal no longer offers "Mark
   delivered anyway" to an admin who cannot be the cash collector there (`details.can_override` false, from the
   collector rule itself); the Orders page still offers it]
3. Should a van load re-offer pool orders no driver could carry (today only trip events re-offer)? [no]
4. Late Click debit that BACKFILLs an older CASH debt fails forever ("Cash payment cannot be marked COMPLETED without a
   collector"; Click answered -1, retried): who is the collector, or should Click credit skip cash debts? (pre-existing
   on prod) [not built; unchanged]
5. Business-account → Click receipt when marking codes were consumed: what the receipt holds and its provider name
   (pre-existing). [today's behaviour: reset and filed as Click; provider_name stays business_account]
6. Admin "Edit items" keeps the stored tier discount and never re-quotes (an order edited down to pump-only keeps
   water's tier discount). Re-quote on edit? (pre-existing) [unchanged]
7. Contract rows of a product later made cash-only or moved into Accessories keep their bank price and prepayment flag.
   Clean them up? [unchanged; get_balance/topup still read the stored flag]
8. An OPEN pump-only order pauses the customer's reorder reminders. [unchanged: it pauses them]
9. Accessory smallest order: today an accessory reuses water's floor-raised smallest order
   (max(min_order_quantity, ceil(20 000 / price))), so one under 20 000 shows "Smallest order: N×" even as an add-on.
   The forced N× applies to **any** accessory priced under 20 000 (`MIN_ORDER_AMOUNT`). Recommended: its own
   min_order_quantity. [floor raise; invisible until an accessory under 20 000 is sold]
10. Customer bot, empty payment menu: ✏️ Edit → Done lands on the cart, not the picker. [cart]
11. The existing COD debt notice (pre-existing copy) names cash; the empty-menu screen now shows only the
    no-method line. Reword the debt notice per the customer-copy rule? [empty menu shows no debt notice]
12. Sold-out Slack alert: inactive accessories never raise it; the digest's "warehouse not counted for 30 days" line
    only when the warehouse holds units. [as stated]
13. Van-stock transfers: the sender's Cancel only on the Send receipt and the 4 h reminder; the inbox lists incoming
    only. [as stated]
14. With one van, a driver holding only van stock never sees 🔄 Give (no recipients), so the "join the trip" hint is
    reachable only by a race. Publish 🔄 then the hint for a one-van fleet? [no 🔄]
15. Spec conflict: the count is blind inside the dialog, but the Vans table behind the modal shows On board (§6.23
    requires both), so an office count is not truly blind: the counter can read "On board" behind the count dialog.
    [table shows On board]
16. Should the WATER product form get a "Cash only" control (§6.8 treats cash-only water as real)? [none]
17. Marking-code low stock (tile, filter, colour, alerts, report) judges the stored column, not the live code pool.
    Switch to the pool? [unchanged]
18. `STOCK_NOT_ON_BOARD` showed the backend's English sentence to admins. [resolved in the final fix wave: each
    reason is worded per language (`van_stock_not_on_board_<reason>`), the short one listing the missing units]
19. Admin self-guard (OWNER NOTE, pre-existing bug fixed): the status and unlock self-guards compared a str identity
    with an int id and never fired; admins could ban/suspend/unlock themselves. Now any non-active status on yourself
    is refused. [fixed]
20. `vehicle_for` stays spec-literal: a driver whose latest trip has no van gets `no_trip` even if he still answers
    for an older van. [spec-literal]
21. Admin UI translations: scoped namespaces share bare keys while `translations` is unique on `(key, language)`;
    whichever page's seed ran last owns `created`, `name`, `status`, ... Namespaced keys or a
    `(key, language, category)` unique key? [the categories seed no longer takes over other pages' rows]
22. A disputed load (the driver answers ❌) opens one `load_disputed` case per line, so a ❌ on a load of N products
    posts N Slack alerts and sends the driver N ✍️ explanation prompts. One case per load instead? [one per line]
23. A marking-code product whose code pool is empty shows as in stock to sales agents (their list judges stock on
    the cash rail, where no code is drawn); picking it for a business-account order is then refused. Judge the
    agent's list on the customer's rail? [judged on cash]
