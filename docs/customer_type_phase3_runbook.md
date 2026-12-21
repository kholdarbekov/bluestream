# Customer type per address, Phase 3 (admin clean-up kit): runbook

Plan: docs/superpowers/plans/2026-12-21-customer-type-phase3-admin-cleanup.md. Spec §7 Phase 3.
No migration. One seed. Restart business_app, celery_worker, celery_beat and telegram_bot; rebuild admin_ui.

    PROD="docker compose -f docker-compose.yml -f docker-compose.production.yml"
    OUT="$HOME/customer_type_phase3"; mkdir -p "$OUT" && chmod 700 "$OUT"

Every file this runbook writes goes to `$OUT`, outside the repo checkout: the worklist holds user, address and
contract ids. Delete the worklist files once the owner has signed the Phase 4 gate (§6): `rm -f "$OUT"/worklist_*`.

## 0. What changes

Admin-visible:
1. **Legal details on the Contracts page.** Contracts → a contract → Edit shows "Legal details": legal name, legal
   form and tax ID, checked by one rule (`shared/contract_legal.py`, the rule the database CHECK encodes). A refused
   save shows the backend's own sentence.
2. **A read-only worklist script** (`scripts/customer_type_phase3_worklist.py`) prints every review list: `p4`, `p5`,
   `p6`, `p7`, `p12`, `staff_owned` and `legal`, each row with a `done` flag; JSON, or CSV with `--csv`.
3. **The end dialog.** A save that ends a contract (untick "Contract is active", or Status `terminated`) first shows
   what is still open on it: open orders, open reserves, bound addresses, Bank Transfer subscriptions, prepaid units
   left, units taken on debt, money owed and the customer's credit (each line only when there is one). The end writes
   an audit row.
4. **User type refusals on the Users page.** Switching a user to Individual is refused while they hold a live contract
   (active and not terminated); a business-type change is refused against their contracts that are not terminated.
   The page shows the backend's sentence once. Every type change writes an audit row.
5. **A contract's customer and number are locked.** Edit shows the Customer disabled; the backend refuses a changed
   customer or contract number. An account merge is refused when the account it would delete is any contract's
   contact.

Also (O8): the "contracts cover no address" banner lists only contracts in force whose contact is not staff. It also
hides contracts that start in the future: for a new contract that starts later, choose its addresses from the
contract row (Contracts → the contract → Choose addresses), not from the banner.

Customer-visible (one): a phone link that would merge away a contract's contact is refused with a translated sentence
(today an untranslated "linking failed" after a database error), and the customer bot ends that link step instead of
asking for the code again.

## 1. Deploy

**Before you start** (all read-only). Phase 3 reads the Phase 2 contract columns (`legal_name`, `legal_form`,
`tax_id`); without them every contract read fails with `UndefinedColumn`.

       $PROD exec -T -e FLASK_APP=business_app business_app flask db current
       # must print: 7b3e9d1f4a62 (head)
       $PROD exec -T postgres psql -U postgres -d bluestream_db -c \
         "SELECT count(*) FROM corporate_contracts WHERE legal_name IS NULL;"
       # must print 0: the Phase 2 backfill has run (docs/customer_type_phase2_deploy_runbook.md §6)
       $PROD exec -T postgres psql -U postgres -d bluestream_db -c \
         "SELECT count(*) FROM corporate_contracts WHERE contract_number <> btrim(contract_number);"
       # informational: contracts whose number has a leading or trailing space; the edit still saves them

Either of the first two not as shown: stop. Deploy Phase 2 by its own runbook (docs/customer_type_phase2_deploy_runbook.md)
first; never merge past it.

1. `git fetch`; `PREV=$(git rev-parse HEAD)` (what prod runs now: the rollback target; write it down);
   `NEW=$(git rev-parse '@{u}')`; `git merge --ff-only "$NEW"`; `git status --short --untracked-files=no` is clean.
2. Seed BEFORE any restart (the seed must run before business_app and telegram_bot restart, or the new refusals show
   their key names):

       $PROD exec -T business_app rm -rf /tmp/scripts
       $PROD cp scripts business_app:/tmp/scripts
       $PROD exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/seed_backend_translations.py || echo FAILED

   FAILED: stop and read the error.
   The seed only adds and updates rows: the old key `api.auth.error.merge_contract_address` stays in the
   translations table. Nothing reads it any more; it is harmless and may be deleted later.
3. Restart and rebuild:

       $PROD restart business_app celery_worker celery_beat telegram_bot
       $PROD build admin_ui && $PROD up -d --no-deps admin_ui

4. Checks: `$PROD ps` healthy; `$PROD logs --since 10m business_app | grep -c UndefinedColumn` prints `0`;
   Contracts page → a contract → Edit shows "Legal details" and a disabled Customer; uz "Yuridik ma'lumotlar",
   ru "Юридические данные" in the other languages.

Rollback: `git checkout "$PREV"` (the commit recorded in step 1, not `NEW^`: the merge may span several commits),
restart the same services (`$PROD restart business_app celery_worker celery_beat telegram_bot`), rebuild admin_ui
(`$PROD build admin_ui && $PROD up -d --no-deps admin_ui`). No data to undo; audit rows stay.

## 2. Run the worklist (read-only)

       $PROD exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/customer_type_phase3_worklist.py \
         > "$OUT/worklist_$(date +%F).json" 2> "$OUT/worklist_stderr_$(date +%F).log"; echo "exit=$?"
       $PROD exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/customer_type_phase3_worklist.py --csv \
         > "$OUT/worklist_$(date +%F).csv" 2>> "$OUT/worklist_stderr_$(date +%F).log"; echo "exit=$?"

exit=1 has two causes; read the JSON first:
- It is whole and `counts.error` > 0: some rows are `error` rows. Read their `key` and `error`, send them with the
  stderr log (it holds each error row's traceback under its key: `customer_type_phase3_worklist_error key=...`) to
  the plan owner, and carry on with the rest. An error row whose `error` is `InternalError` means Postgres refused the
  statement (a write inside the READ ONLY run, or another database error): nothing was written. A `p12:user:<id>` row
  means that user's Bank Transfer subscriptions could not be read at all.
- It is empty or cut short: the run aborted (a write attempt stopped it, `WriteAttempted`, or the connection or an
  import failed). Nothing was written. Read `$OUT/worklist_stderr_<date>.log` and send it to the plan owner.

Later runs (a later sitting): the container may have been restarted since §1, which empties `/tmp`. Copy the scripts
in again first, then copy the previous JSON in and pass it, so rows fixed since are marked gone:

       $PROD exec -T business_app rm -rf /tmp/scripts
       $PROD cp scripts business_app:/tmp/scripts
       $PROD cp "$OUT/worklist_<date>.json" business_app:/tmp/worklist_previous.json
       $PROD exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/customer_type_phase3_worklist.py \
         --previous /tmp/worklist_previous.json \
         > "$OUT/worklist_$(date +%F).json" 2> "$OUT/worklist_stderr_$(date +%F).log"; echo "exit=$?"
       $PROD exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/customer_type_phase3_worklist.py --csv \
         --previous /tmp/worklist_previous.json \
         > "$OUT/worklist_$(date +%F).csv" 2>> "$OUT/worklist_stderr_$(date +%F).log"; echo "exit=$?"
       $PROD exec -T business_app rm -f /tmp/worklist_previous.json

Read `exit=` as above.

`gone: true` means the row is no longer listed: fixed, or for `p5` aged out of `--days` (default 120). It does not
always mean fixed.

## 3. Work it, section by section (screen, then the clicks)
- **legal** (Contracts → the contract → Edit → Legal details): fix `legal_name_missing`, `tax_id_missing`
  (ask the customer for the STIR/PINFL), `inn_differs` (the bank INN and the tax ID disagree: correct whichever is
  wrong). `legal_name_is_contract_name` and `legal_form_missing`: check, change if wrong; they never keep the row
  open. `source_reasons` tell where the backfill's values came from; fix the value on the contract, never on the
  Users page: a company name or tax ID changed there does not reach the contract, and the Users page checks tax IDs
  by another rule (5-20 characters) than the contract (9 or 14 digits by legal form).
  A save refused with "Overlapping active contract coverage detected for user …, contracts A and B" means two live
  contracts of one customer price the same product (dev: contracts 2 and 3 of user 47). Decide with the owner which
  one stays, terminate the other (§4 step 5), then fix the survivor's legal data (O14).
- **p5** (Contracts → the customer's contract → Choose addresses): tick the address if the company receives water
  there; else leave it (it becomes personal in Phase 4) and write "accepted personal" next to the row in the CSV.
  A contract that starts in the future is not in the "cover no address" banner (O8); choose its addresses from the
  contract row.
- **p6** (Users → the user): give them a contract (Contracts → New Contract) or note "no contract" for the owner.
  Never switch a p6 user to Individual while the row has `has_company` or `has_tax_id` true: the switch erases the
  company name and tax ID with no copy (O15); they wait for Phase 7.
- **p7** (Users → Edit → Entity Subtype), the D16 per-row choice:
  - `open_contracts > 0`: set the Entity Subtype to `suggested_subtype`. Switching to Individual is refused while a
    contract is live. Dev user 47 holds live UNITS contracts, so its data says Workplace.
  - `open_contracts = 0`, `has_company` and `has_tax_id` both false, and no other evidence: User Type → Individual
    (D16). Their orders unblock. Either flag true: leave the row for Phase 7 (O15) and note it for the owner.
- **staff_owned** (contract 6-style cases): see §4.
- **p12**: see §5.
- **p4**: Contracts → the contract → Choose addresses → untick the address, or re-type the address owner (Users) if
  they really are the company. The owner signs the list either way (Phase 4 gate).

Re-run §2 after each sitting; work until every row is `done` or signed.

## 4. Staff-owned contracts (contract 6-style)
End a contract with Status or "Contract is active", never with End Date: an End Date in the past stops the contract
applying but shows no dialog and writes no end row (R2).
1. Contracts → the contract → Edit → untick "Contract is active" → OK: the dialog lists what is open. Cancel.
2. Open orders: let them finish, or cancel them on the Orders page (a cancel releases their reserve).
3. The contract is really a company's: New Contract for the company's own entity account, choose its addresses.
4. Prepaid units left, units taken on debt, money owed or a customer credit: do not end it yet; ask the owner how to
   settle them (refund, collection or adjustment).
5. Edit → Status `terminated` → OK → End contract. Its addresses stay on it (R1): Choose addresses → untick them
   when the place is no longer the company's (until then the address cannot be edited by the customer or merged).

D20: unpaid delivered orders of an ended shop contract stay shop debts; nothing here moves them.

## 5. P12: telling Bank Transfer subscribers (by hand, O3)
For each p12 row with `done=false`: decide with the owner: bind the address (it becomes `done`), or move the
subscription to cash and tell the customer.
- Move to cash: Subscriptions → the subscription → Edit → Payment method Cash → Save (trial rows: tick
  "Allow editing any status" first).
- Telegram users (ADMIN only): Support Inbox → New message → "Select a Telegram-connected user" → the user →
  type the text below in their language → Send.
- Email-only users: Notifications → Create Campaign → Campaign Name "Bank Transfer change <date>", Channel Email,
  Subject / Title, Message Content, Target Audience "Custom Segment" → "Specific User IDs" (the ids) → Send Now.

Text (fill the date; the button names are the customer bot's menu, `telegram.menu.support`). Never ask the customer
to call: both variants point to the bot chat.
- uz: "Assalomu alaykum! {sana}dan boshlab obuna uchun bank o'tkazmasi faqat kompaniyangiz shartnomasidagi manzilga
  ishlaydi. Obunangizni yetkazib berishda naqd to'lovga o'tkazdik. Bank o'tkazmasi bilan to'lashni davom ettirish
  uchun botdagi «🆘 Yordam» bo'limi orqali yozing."
- ru: "Здравствуйте! С {дата} оплата подписки банковским переводом работает только для адреса из договора вашей
  компании. Мы перевели вашу подписку на оплату наличными при доставке. Чтобы и дальше платить банковским переводом,
  напишите нам через «🆘 Помощь» в боте."
- en: "Hello! From {date}, Bank Transfer for a subscription works only at an address on your company's contract. We've
  moved your subscription to cash on delivery. To keep paying by Bank Transfer, write to us via 🆘 Get Help in the
  bot."

Email-only users have no bot chat yet, so their email adds one line pointing them to it (fill the bot's link):
- uz: "Botimiz: {bot havolasi} — u yerda «🆘 Yordam» bo'limi orqali yozing."
- ru: "Наш бот: {ссылка на бота} — напишите там через «🆘 Помощь»."
- en: "Our bot: {bot link} — write to us there via 🆘 Get Help."

## 6. Phase 4 gate (the spec's gate, :651, unchanged)
- P3 = 0, P10 = 0, P11 = 0 rows on prod (Phase 2 runbook §1 SQL), and the D9 reconcile report signed (Phase 3b;
  nothing to reconcile when P3 = 0).
- The owner signs the worklist's `p4`, `p5` and `p12` lists.
- Advisory, not a gate: the `legal`, `p6`, `p7` and `staff_owned` rows and every `done` flag show progress only; the
  owner decides whether any of them must be finished before Phase 4.

## 7. Known gaps
- Legacy `reserve:order:<id>` rows closed by `consume:order:<id>` show as open in the Phase 2 P11a SQL only; the end
  dialog counts reserves on open orders only.
- The P7 order refusal stays English (O11).
- O14: a legal-data save of a contract whose prices overlap another live contract of the same customer is refused
  with an English sentence; terminate the duplicate first. D23 removes the check in Phase 4.
- O15: switching a user to Individual erases their company name and tax ID with no copy; the type audit names no
  values. Phase 7 decides where they go.
- Legal data has two homes until Phase 4: the contract (edited here, the 9/14-digit rule) and the Users page's
  company name and tax ID (another rule, `security_validators.py:180-194`). A Users-page change never reaches the
  contract; outlets' legal data does not either (map-legal-data-edit L4, L7).
