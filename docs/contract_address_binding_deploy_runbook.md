# Contract ↔ address binding + corporate ledger repairs (2026-12-07): deploy runbook

Spec: `docs/superpowers/specs/2026-12-07-contract-address-binding-design.md`. Owner answers: all defaults (2026-12-07), plus "grocery contracts are tied to addresses too" and "a bound address cannot be edited by the customer".

## 0. What ships

- **A company contract prices and pays only at the addresses it is bound to.** An order to any other address of the same customer is priced and paid as a personal order. Prod case: user 499 (contract 80) had their home deliveries charged to the workplace contract.
- **An unbound contract applies nowhere** (owner decision 2). After the migration, every live contract whose customer has more than one address, or that overlaps another live contract of that customer, is **unbound until an admin binds it** (§3).
- **Orders remember their contract** (`orders.contract_id`), set when the order is placed. Delivery, edits, cancellation and payment settle against that contract, never against "whatever contract the customer has today". This is also the ledger fix:
  - an order moved off Bank Transfer before delivery is no longer charged to the contract (2171, 2310);
  - an order edited before delivery is charged for what it delivered (2268);
  - a Bank Transfer edit down never gives cash credit (2268's second bug).
- **Admin "Change address" on an order** shows what the move does when it crosses a contract boundary: "New total X · paid by Y".
  - A Bank Transfer order moved off its contract becomes cash, at the cash price.
  - A move onto another contract's address is refused (`ADDRESS_OTHER_CONTRACT`).
  - A move that would change the price of an order whose payment already holds money is refused (`ADDRESS_MOVE_REPRICES_PAID_ORDER`; see §6).
- **Customer subscription address change:**
  - A Bank Transfer subscription cannot move to an address off its contract: Bank Transfer is not offered there, and the save asks for another method.
  - A cash subscription moves, and its open order is re-priced. The preview names the new total.
  - A Bank Transfer subscription whose address is off the contract skips its billing with a reason ("bank transfer works at your company's contract addresses…").
- **Admin Contracts page:**
  - A banner lists the contracts that cover no address, with a "Choose addresses" button.
  - The detail card has an "Addresses" row with the same button.
  - The window lists the customer's addresses, ticked when bound, with the open orders per address and the Bank Transfer subscriptions off the contract.
  - A new contract for a customer with addresses must name its addresses (`CONTRACT_ADDRESSES_REQUIRED`).
- **Sales-agent outlet approval** binds the shop's address to the grocery (AMOUNT) contract. A branch outlet joins the existing contract.
- **A bound address is protected:**
  - Customers and agents cannot change its written line or its pin (`ADDRESS_ON_CONTRACT`). Title and door details stay editable.
  - Admins can edit it (Users page).
  - Nobody can delete it until it is unbound.
  - A phone-link merge that would absorb a bot account holding a bound address is refused (`ACCOUNT_MERGE_CONTRACT_ADDRESS`).
- The operator's phone order in the staff bot quotes for the chosen delivery address. A refused Bank Transfer reads the new staff sentence `staff.error.api.business_account_address_not_covered`.

## 1. Build

```bash
docker compose build business_app celery_worker celery_beat staff_bot admin_ui
```

`telegram_bot` changed only a code comment; rebuilding it is optional.

## 2. Migration (`f6eead9f82b3`, revises `b4e7a2c9d031`)

**Back up first:**

```bash
docker compose exec -T postgres pg_dump -U postgres -d bluestream_db -Fc > before_contract_addresses.dump
```

```bash
docker compose up -d --no-deps business_app
docker compose exec -e FLASK_APP=business_app business_app flask db upgrade
docker compose exec -e FLASK_APP=business_app business_app flask db current     # f6eead9f82b3 (head)
```

The upgrade does the following:
- It creates `corporate_contract_addresses`.
- It adds `orders.contract_id`.
- It backfills:
  - It binds each live contract whose customer has exactly one address (and no overlapping live contract) to that address.
  - It marks orders with the contract their ledger rows or contract-priced lines name. Open grocery orders take the customer's single in-force AMOUNT contract.
- It prints one line:

```
[contract addresses] bound N contract(s); marked M order(s); UNBOUND live contracts (bind them in the admin Contracts page): [...]
```

**Copy that line into the deploy notes.** Dev run: bound 1, marked 26, 5 unbound.

## 3. Bind the unbound contracts — do this right after §4

Until a contract is bound:
- its customer's new orders are priced at the catalogue price;
- Bank Transfer is refused;
- open orders keep their contract (they were marked in §2) and settle normally.

So deploy at a quiet hour and bind straight away:

1. Admin → Corporate Contracts. The yellow banner lists every unbound contract.
2. For each contract, open "Choose addresses", tick the company's address(es) and Save. For contract 80 (user 499), tick the **workplace** address only, not the home address.
3. Watch the warning list in the window: a Bank Transfer subscription at an address you leave unticked will skip its next delivery.
4. The banner disappears when every live contract is bound.

## 4. Seeds and restarts

`business_app` is already on the new image (§2). The seeds import the new code:

```bash
docker compose exec -T business_app python - < scripts/seed_backend_translations.py
docker compose exec -T business_app python - < scripts/seed_staff_translations.py
docker compose up -d --no-deps celery_worker celery_beat
docker compose up -d --no-deps staff_bot
docker compose up -d --no-deps admin_ui
```

Rows from this change:

| Seed file | New keys | New rows | Rewritten rows |
|---|---|---|---|
| `seed_backend_translations.py` | 30 | 90 | 0 |
| `seed_staff_translations.py` | 1 | 3 | 0 |

The 30 backend keys:
- 8 `api.*`:
  - `api.orders.error.business_account_address_not_covered`
  - `api.corporate.error.contract_address_overlap`, `.contract_address_foreign`, `.contract_addresses_required`
  - `api.addresses.error.on_contract`
  - `api.auth.error.merge_contract_address`
  - `api.subscriptions.skip_reason.address_not_covered`
  - `api.subscriptions.actions.address.order_moves_new_total`
- 16 `ui.corporate.addresses.*`
- 6 `ui.orders.change_address_*`:
  - `reason_address_other_contract`, `reason_paid_price_change`
  - `effect`
  - `method_cash`, `method_business_account`, `method_click`

`staff_bot`'s `/health` answers 503 until the staff seed has run, so run the seed before restarting it.

## 5. Ledger repairs (prod data; the owner runs them)

Read the dry run before `--apply`. Each script checks every target first, writes nothing unless all pass, and is idempotent.

1. **2171 and 2310** (consumed after leaving Bank Transfer). Can run before or after the deploy:

   ```bash
   docker compose exec -T business_app python - < scripts/repair_corporate_dead_reserve_consumes.py            # dry run
   docker compose exec -T business_app python - --apply < scripts/repair_corporate_dead_reserve_consumes.py    # write
   ```

2. **2268** (8 delivered units never charged, plus a wrongful cash credit). **After the deploy.** The script needs the new code:

   ```bash
   docker compose exec -T business_app python - < scripts/repair_corporate_edited_order_settlement.py            # dry run
   docker compose exec -T business_app python - --apply < scripts/repair_corporate_edited_order_settlement.py    # write
   ```

   If the credit was already spent, wholly or partly, the run stops: that is the owner's call.

3. Re-run the audit, which is read-only. Queries 1, 3 and 5 must return no rows:

   ```bash
   docker compose exec -T postgres psql -U postgres -d bluestream_db < scripts/audit_corporate_dead_reserve_ledger.sql
   ```

## 6. Read-only checks

```sql
-- Live contracts still bound to nothing (must be empty after §3):
SELECT c.id, c.contract_number, c.user_id FROM corporate_contracts c
WHERE c.status = 'active' AND c.is_active
  AND NOT EXISTS (SELECT 1 FROM corporate_contract_addresses b WHERE b.contract_id = c.id);

-- Open Bank Transfer orders with no contract recorded (must be empty):
SELECT id, order_number FROM orders
WHERE payment_method = 'business_account' AND contract_id IS NULL
  AND status IN ('pending', 'confirmed', 'preparing', 'out_for_delivery');
```

## 7. Known limits (builder's calls, flagged to the owner)

- **A paid order cannot be moved across a contract boundary** when the move changes its price (`ADDRESS_MOVE_REPRICES_PAID_ORDER`). The spec said money already held should follow the edit-up/edit-down rules, but those rules are tied to item edits. Refund or cancel first, then move.
- **A Bank Transfer order moved off its contract becomes cash.** It is checked against the place's cash-debt cap, but not against the customer-level cash-debt cap.
- **An outlet approval that would bind an address already covered by another live contract** fails as `SALES_APPROVAL_STEP_FAILED` (step "contract"), the staff bot's existing sentence. It does not report `CONTRACT_ADDRESS_OVERLAP`.
- Customers may still rename a bound address and change its door details (floor, apartment). Only its written line and pin are locked.
- The order address-change refusals are worded in the admin UI by their code; the backend's own sentence is English, as for the neighbouring codes.

## 8. Rollback

The migration's `downgrade()` is **lossy**: it drops every binding made after the upgrade, and the new code cannot run without them.

1. Check out the previous commit and rebuild the images of §1.
2. Recreate `business_app` on the old image, then run `flask db downgrade` to `b4e7a2c9d031`.
3. Recreate the other services in §4's order.

Rollback does not undo the ledger repairs of §5 (they are correct under both versions). The new translation rows can stay.
