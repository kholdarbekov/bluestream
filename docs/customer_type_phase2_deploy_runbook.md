# Customer type per address, Phase 2 (expand, shadow): deploy runbook

Spec: `docs/superpowers/specs/2026-12-15-customer-type-per-address-design.md` §7 Phase 2. Plan:
`docs/superpowers/plans/2026-12-21-customer-type-phase2-expand-shadow.md`.

One migration (`7b3e9d1f4a62`: three contract columns and two checks), one Settings-page seed, one backfill and one
read-only check script. Restart `business_app`, `celery_worker` and `celery_beat` together. The two bots and
`admin_ui` need no restart and no rebuild.

```bash
PROD="docker compose -f docker-compose.yml -f docker-compose.production.yml"
OUT="$HOME/customer_type_phase2"     # every file this runbook writes goes here, OUTSIDE the repo checkout
mkdir -p "$OUT" && chmod 700 "$OUT"
```

Run every command from the repo checkout, in a shell where `PROD` and `OUT` are set (set both again in a new shell;
`OUT` stays the same directory for the whole shadow week). `$OUT` holds the database dump and files with user ids (the
parity CSV), so it stays out of the checkout: the `git status` checks of §2, §3 and §9 then see only code, and nobody
commits customer data by mistake. **Delete what holds customer data when it is no longer needed:** the parity CSVs
once the owner has signed (§7), the dump once Phase 2 is settled and no rollback (§9) is left to need it:
`rm -f "$OUT"/customer_kind_parity_*.csv` and `rm -f "$OUT"/before_customer_type_phase2.dump`.

## 0. What changes

- **Nothing a customer, driver, operator or admin sees**, except two new keys on the address answers listed below:
  `commercial_kind` (`personal`, `workplace` or `grocery_store`) and `business_name`. No app reads them yet.
  - Customer: `GET` and `POST /api/v1/auth/addresses`, `PUT`/`PATCH /api/v1/auth/addresses/<id>`,
    `POST /api/v1/auth/addresses/<id>/move`, `PATCH /api/v1/auth/addresses/<id>/set-default`.
  - Customer: `GET` and `POST /api/v1/addresses/`, `GET` and `PUT /api/v1/addresses/<id>`,
    `POST /api/v1/addresses/<id>/set-default`.
  - Admin: `GET` and `POST /api/v1/admin/users/<id>/addresses`, `PUT /api/v1/admin/users/<id>/addresses/<address_id>`,
    `GET /api/v1/admin/orders/<id>/address-options`.
  - Operator: `GET` and `POST /api/v1/staff/operator/users/<id>/addresses`.
  - The candidates listed in a 409 "duplicate address" answer from the endpoints above.
  - Addresses inside order and subscription answers do **not** carry them (they get `customer_kind` in Phase 4).
- **Contracts get three empty columns:** legal name, legal form and tax ID, guarded by two database checks.
  - A new contract fills them from the owner's company name and tax ID, and from the shop's legal form and tax ID.
  - A value that does not fit stays empty and goes on the review list. The review list is computed, not stored. An
    approval never fails because of it.
- **The shadow.** Where the backend decides Bank Transfer, the contract, the COD exemption, tier, AquaCoins, whether
  the customer may order, and linking, it also works out the new answer and writes one log line,
  `customer_kind_shadow`. It never changes the answer. The Settings page switches it off (§9).
- **The backfill** (§6) fills the three columns on existing contracts.
- **The parity script** (§7) compares every customer and every address, offline and read-only.

## 1. Before the deploy (production, read-only)

**1.1 Migration head.**

```bash
$PROD exec -e FLASK_APP=business_app business_app flask db current     # 8c2f4e6a1d90 (head)
```

Any other answer: stop.

**1.2 The accountant's answer (D11).** The accountant has confirmed in writing:
- LLC, private enterprise and JSC: 9 digits.
- YaTT: 9 or 14 digits.
- Other: 9 to 14 digits.
- A tax ID with no legal form: 9 to 14 digits.

Spaces and `-` are removed first. **If any answer differs, stop.** `TAX_ID_PATTERNS` (`shared/contract_legal.py`) and
the migration's frozen copy must change before this deploy.

**1.3 User statuses.**

```bash
$PROD exec -T postgres psql -U postgres -d bluestream_db -c "SELECT status::text, count(*) FROM users GROUP BY 1 ORDER BY 1;"
```

`merged` exists in the database's list of statuses but not in the code. If any row has it, the parity script skips
that account and lists its id under `users_skipped_unknown_status`. Write the count down. Nothing else to do.

**1.4 The pre-flight counts.** They only read. The output goes to `$OUT`, next to the dump.

```bash
$PROD exec -T postgres psql -U postgres -d bluestream_db -v ON_ERROR_STOP=1 <<'SQL' | tee "$OUT/preflight_$(date +%F).txt"
BEGIN READ ONLY;
\echo P1 shape
SELECT user_type, entity_subtype, count(*) FROM users GROUP BY 1, 2 ORDER BY 1, 2;
\echo P2 contracts
SELECT c.id, c.tracking_mode, c.status, c.start_date::date, c.end_date::date, u.user_type, u.entity_subtype,
       (SELECT count(*) FROM corporate_contract_addresses b WHERE b.contract_id = c.id) AS bound
FROM corporate_contracts c JOIN users u ON u.id = c.user_id WHERE c.status <> 'terminated' ORDER BY c.id;
\echo P3 grocery contracts still in UNITS
SELECT c.id FROM corporate_contracts c JOIN users u ON u.id = c.user_id
WHERE u.entity_subtype = 'grocery_store' AND c.tracking_mode = 'units' AND c.status <> 'terminated' ORDER BY 1;
\echo P4 dormant bindings
SELECT b.contract_id, b.address_id, u.user_type FROM corporate_contract_addresses b
JOIN corporate_contracts c ON c.id = b.contract_id JOIN addresses a ON a.id = b.address_id
JOIN users u ON u.id = a.user_id WHERE c.is_active AND c.status = 'active' AND u.user_type <> 'entity' ORDER BY 1, 2;
\echo P5 entity orders to unbound addresses, 120 days
SELECT o.user_id, o.delivery_address_id, count(*) FROM orders o JOIN users u ON u.id = o.user_id
WHERE u.user_type = 'entity' AND o.contract_id IS NULL AND o.created_at > now() - interval '120 days'
GROUP BY 1, 2 ORDER BY 3 DESC, 1, 2;
\echo P6 entity users with no contract
SELECT u.id, u.company_name IS NOT NULL AS has_company, u.tax_id IS NOT NULL AS has_tax_id FROM users u
WHERE u.user_type = 'entity' AND NOT EXISTS (SELECT 1 FROM corporate_contracts c WHERE c.user_id = u.id) ORDER BY 1;
\echo P7 entity with no subtype
SELECT id FROM users WHERE user_type = 'entity' AND entity_subtype IS NULL ORDER BY 1;
\echo P8 grocery linked or grouped
SELECT u.id FROM users u WHERE u.entity_subtype = 'grocery_store'
AND (u.canonical_customer_id IS NOT NULL
     OR EXISTS (SELECT 1 FROM users m WHERE m.canonical_customer_id = u.id)
     OR EXISTS (SELECT 1 FROM addresses a WHERE a.user_id = u.id AND a.address_group_id IS NOT NULL)) ORDER BY 1;
\echo P9 grocery cash events re-scoped in Phase 5
SELECT e.customer_id, count(*), sum(e.amount), sum(e.unapplied_amount) FROM cash_collection_events e
JOIN users u ON u.id = e.customer_id
WHERE u.entity_subtype = 'grocery_store' AND e.voided_at IS NULL
AND (EXISTS (SELECT 1 FROM orders o JOIN corporate_contracts c ON c.id = o.contract_id
             WHERE o.id = e.order_id AND c.tracking_mode = 'amount')
  OR EXISTS (SELECT 1 FROM corporate_prepayment_ledger l
             WHERE l.event_type = 'collect'
               AND l.idempotency_key LIKE 'collect:cash_event:' || e.id || ':%'
               AND NOT EXISTS (SELECT 1 FROM corporate_prepayment_ledger r
                               WHERE r.idempotency_key = 'reverse:collect:' || l.id)))
GROUP BY 1 ORDER BY 1;
\echo P10 AMOUNT contracts or bindings not grocery-typed
SELECT c.id, c.user_id, b.address_id, a.user_id AS address_owner FROM corporate_contracts c
LEFT JOIN corporate_contract_addresses b ON b.contract_id = c.id LEFT JOIN addresses a ON a.id = b.address_id
JOIN users cu ON cu.id = c.user_id LEFT JOIN users au ON au.id = a.user_id
WHERE c.tracking_mode = 'amount' AND c.is_active AND c.status = 'active'
AND (cu.entity_subtype IS DISTINCT FROM 'grocery_store'
     OR (au.id IS NOT NULL AND au.entity_subtype IS DISTINCT FROM 'grocery_store')) ORDER BY 1, 3;
\echo P11a open reserves on P3 contracts
WITH p3 AS (SELECT c.id FROM corporate_contracts c JOIN users u ON u.id = c.user_id
            WHERE u.entity_subtype = 'grocery_store' AND c.tracking_mode = 'units' AND c.status <> 'terminated')
SELECT r.contract_id, r.order_id, r.id AS reserve_id, r.units FROM corporate_prepayment_ledger r
WHERE r.contract_id IN (SELECT id FROM p3) AND r.event_type = 'reserve'
AND NOT EXISTS (SELECT 1 FROM corporate_prepayment_ledger x
                WHERE x.idempotency_key IN ('consume:reserve:' || r.id, 'release:reserve:' || r.id,
                                            'reverse:reserve:' || r.id))
AND NOT (r.idempotency_key LIKE 'reserve:order:%'
         AND EXISTS (SELECT 1 FROM corporate_prepayment_ledger x WHERE x.idempotency_key = 'consume:order:' || r.order_id))
ORDER BY 1, 2, 3;
\echo P11b open orders on P3 contracts
WITH p3 AS (SELECT c.id FROM corporate_contracts c JOIN users u ON u.id = c.user_id
            WHERE u.entity_subtype = 'grocery_store' AND c.tracking_mode = 'units' AND c.status <> 'terminated')
SELECT o.id, o.status, o.contract_id FROM orders o
WHERE o.contract_id IN (SELECT id FROM p3) AND o.status NOT IN ('delivered', 'cancelled', 'returned') ORDER BY 1;
\echo P12 Bank Transfer subscriptions and the one live contract at their address
WITH p3 AS (SELECT c.id FROM corporate_contracts c JOIN users u ON u.id = c.user_id
            WHERE u.entity_subtype = 'grocery_store' AND c.tracking_mode = 'units' AND c.status <> 'terminated')
SELECT s.id, s.user_id, s.status, s.delivery_address_id, u.user_type, u.entity_subtype,
       lc.id AS live_contract_id, lc.tracking_mode, lc.user_id AS contact, (lc.id IN (SELECT id FROM p3)) AS on_p3
FROM subscriptions s JOIN users u ON u.id = s.user_id
LEFT JOIN LATERAL (
  SELECT c.id, c.tracking_mode, c.user_id FROM corporate_contract_addresses b
  JOIN corporate_contracts c ON c.id = b.contract_id
  WHERE b.address_id = s.delivery_address_id AND c.is_active AND c.status = 'active'
    AND c.start_date <= now() AND (c.end_date IS NULL OR c.end_date >= now())
  ORDER BY c.start_date DESC, c.id DESC LIMIT 1) lc ON true
WHERE s.payment_method = 'business_account' AND s.status IN ('active', 'paused', 'trial') ORDER BY s.id;
\echo P13 binding owner is not the contract owner (must be 0)
SELECT b.contract_id, b.address_id, a.user_id AS address_owner, c.user_id AS contract_owner
FROM corporate_contract_addresses b JOIN corporate_contracts c ON c.id = b.contract_id
JOIN addresses a ON a.id = b.address_id WHERE a.user_id <> c.user_id ORDER BY 1, 2;
\echo P14 addresses with two live contracts (must be 0)
SELECT b.address_id, array_agg(c.id ORDER BY c.id) AS live_contracts
FROM corporate_contract_addresses b JOIN corporate_contracts c ON c.id = b.contract_id
WHERE c.is_active AND c.status = 'active' AND c.start_date <= now() AND (c.end_date IS NULL OR c.end_date >= now())
GROUP BY 1 HAVING count(*) > 1 ORDER BY 1;
\echo P15 contracts with no prepayment account
SELECT c.id, c.tracking_mode, c.status, c.is_active,
       EXISTS (SELECT 1 FROM corporate_contract_addresses b WHERE b.contract_id = c.id) AS bound
FROM corporate_contracts c
WHERE NOT EXISTS (SELECT 1 FROM corporate_prepayment_accounts p WHERE p.contract_id = c.id) ORDER BY 1;
\echo P16 orders under a contract that is not live
SELECT o.contract_id, c.tracking_mode, c.status AS contract_status, c.is_active, c.end_date::date,
       o.status AS order_status, o.is_paid, count(*)
FROM orders o JOIN corporate_contracts c ON c.id = o.contract_id
WHERE NOT (c.is_active AND c.status = 'active' AND (c.end_date IS NULL OR c.end_date >= now()))
  AND o.status <> 'cancelled'
GROUP BY 1, 2, 3, 4, 5, 6, 7 ORDER BY 1, 6, 7;
ROLLBACK;
SQL
```

| # | What it lists | What to do |
|---|---|---|
| P1 | Accounts by type | Write it down. |
| P2 | Live contracts, mode, period, bound addresses | Write it down. A contract whose end date has passed while its status is still `active` shows here. |
| P3 | Grocery contracts still in UNITS | These are the `grocery_units_contract` rows of §7 and §8. Expected until Phase 3b migrates them. |
| P4 | Bindings whose address owner is not an entity | The owner signs each row (`dormant_binding`). |
| P5 | Entity orders to addresses with no contract | The Phase 3 list: bind the address or accept that it is personal (`entity_unbound_address`). |
| P6 | Entity accounts with no contract | The Phase 3 list. |
| P7 | Entity accounts with no subtype | The D16 review (`null_subtype`). |
| P8 | Grocery accounts linked or grouped | Must be 0 before Phase 5. Any row: tell the owner. |
| P9 | Grocery cash events Phase 5 re-scopes | Write it down. |
| P10 | AMOUNT contracts with a non-grocery side | Must be 0 before Phase 4. Any row: tell the owner. |
| P11a/b | Open reserves and open orders on P3 contracts | Write them down. The Phase 3b script handles them. |
| P12 | Bank Transfer subscriptions | The owner reviews each row before Phases 3 and 4. |
| P13 | A binding whose address and contract have different owners | **Must be 0.** Any row: stop and send the ids to the plan owner. The shadow's "with or without the person gate" comparison assumes it. |
| P14 | An address with two live contracts | **Must be 0.** Any row: stop. An admin ends one of the two contracts first. |
| P15 | Contracts with no prepayment account | Pre-existing defect D-b: today's payment menu creates the account the first time it reads the contract. Nothing to do. Phase 2 never adds to it. |
| P16 | Orders under a contract that is no longer live | AMOUNT rows that are delivered and unpaid are D20 cases (Phase 5). Write them down. An unexplained `loyalty_earns` line with an `order_id` in §8: check it against this list first. |

**1.5 Tax data.** This sizes the review list. It only reads and prints shapes and counts, never the numbers.

```bash
$PROD exec -T postgres psql -U postgres -d bluestream_db -v ON_ERROR_STOP=1 <<'SQL' | tee -a "$OUT/preflight_$(date +%F).txt"
BEGIN READ ONLY;
\echo T1 outlet legal forms
SELECT legal_form, count(*) FROM outlets GROUP BY 1 ORDER BY 2 DESC, 1;
\echo T2 tax-ID shapes per source, after removing spaces and dashes
WITH ids AS (
  SELECT 'outlet' AS source, regexp_replace(tax_id, '[[:space:]-]', '', 'g') AS v FROM outlets WHERE tax_id IS NOT NULL
  UNION ALL SELECT 'user', regexp_replace(tax_id, '[[:space:]-]', '', 'g') FROM users WHERE tax_id IS NOT NULL
  UNION ALL SELECT 'bank_inn', regexp_replace(bank_details->>'inn', '[[:space:]-]', '', 'g') FROM corporate_contracts
            WHERE coalesce(bank_details->>'inn', '') <> '')
SELECT source,
       CASE WHEN v = '' THEN 'empty after strip'
            WHEN v ~ '^[0-9]{9}$' THEN '9 digits: fits every form'
            WHEN v ~ '^[0-9]{14}$' THEN '14 digits: yatt, other or no form'
            WHEN v ~ '^[0-9]{10,13}$' THEN '10-13 digits: other or no form only'
            ELSE 'does not fit: review' END AS shape, count(*)
FROM ids GROUP BY 1, 2 ORDER BY 1, 2;
\echo T3 contract-form INN against the tax ID the contract would get (outlet first, then owner)
WITH first_outlet AS (
  SELECT DISTINCT ON (b.contract_id) b.contract_id, o.legal_form,
         regexp_replace(coalesce(o.tax_id, ''), '[[:space:]-]', '', 'g') AS tax
  FROM corporate_contract_addresses b JOIN outlets o ON o.address_id = b.address_id
  ORDER BY b.contract_id, b.id, o.id),
ids AS (
  SELECT c.id, f.legal_form AS outlet_form, coalesce(f.tax, '') AS outlet_tax,
         regexp_replace(coalesce(u.tax_id, ''), '[[:space:]-]', '', 'g') AS owner_tax,
         regexp_replace(c.bank_details->>'inn', '[[:space:]-]', '', 'g') AS inn
  FROM corporate_contracts c JOIN users u ON u.id = c.user_id LEFT JOIN first_outlet f ON f.contract_id = c.id
  WHERE coalesce(c.bank_details->>'inn', '') <> '')
SELECT id, outlet_form,
       CASE WHEN outlet_tax = '' THEN 'none' WHEN outlet_tax ~ '^[0-9]{9}$' THEN '9 digits'
            WHEN outlet_tax ~ '^[0-9]{14}$' THEN '14 digits' WHEN outlet_tax ~ '^[0-9]{10,13}$' THEN '10-13 digits'
            ELSE 'does not fit' END AS outlet_shape,
       inn = outlet_tax AS inn_equals_outlet,
       CASE WHEN owner_tax = '' THEN 'none' WHEN owner_tax ~ '^[0-9]{9}$' THEN '9 digits'
            WHEN owner_tax ~ '^[0-9]{14}$' THEN '14 digits' WHEN owner_tax ~ '^[0-9]{10,13}$' THEN '10-13 digits'
            ELSE 'does not fit' END AS owner_shape,
       inn = owner_tax AS inn_equals_owner
FROM ids ORDER BY 1;
ROLLBACK;
SQL
```

- **T1.** A spelling outside the mapping (OOO / MChJ / ООО, YaTT / ИП / YATT, XK / ЧП, AJ / АО) leaves the form empty,
  with reason `legal_form_unmapped`.
  - A common real spelling is missing: tell the plan owner before the deploy. It is one line in
    `contract_legal_form_from_outlet`.
  - A rare spelling: nothing to do.
- **T2.** "Does not fit" rows become an empty tax ID with a review reason. So does a 14-digit ID under an LLC form.
  Nothing blocks the deploy.
- **T3.** The contract form's INN is never copied (O3); it is compared with the tax ID the contract gets, the same
  rule as `resolve_contract_legal`. That tax ID is the outlet's (the outlet at the contract's first binding) when its
  shape fits the outlet's form, else the owner's when it fits that same form, else none. The form is the T1 mapping of
  `outlet_form` (no outlet or an unmapped spelling: no form). The shapes that fit: OOO/MChJ/ООО, XK/ЧП, AJ/АО: 9
  digits; YaTT/ИП: 9 or 14; `other` and no form: 9 to 14. Read each row in that order:
  - the outlet shape fits → `inn_equals_outlet` decides;
  - else the owner shape fits → `inn_equals_owner` decides;
  - else the contract gets no tax ID, and any INN differs.

  A row that ends `f` goes on the review list as `inn_differs`. This is sizing only: the §6 dry run's `review` list
  runs the code itself and is the exact list.

**1.6 Latency baseline.** The shadow does its work when the app context closes (Flask's `teardown_appcontext`),
after every `after_request` hook and before gunicorn sends the body, so the client waits for it.
**`flask_http_request_duration_seconds` excludes all teardown work:** `prometheus_flask_exporter`
(`business_app/utils/prometheus_metrics.py`) observes it in its `after_request` hook. It cannot see the shadow, so it
is not used in this runbook. Two signals do include the shadow:
- nginx's `rt=` (`$request_time`, in the `redacted_query` log format every `/api/` location writes, `nginx/nginx.conf`
  and `nginx/conf.d/sites/*.conf`; Loki `job="nginx_access"`). It ends when the last byte reaches the client. The bots
  call `business_app` directly (`http://business_app:80`), so it sees web and admin traffic only.
- From the deploy on, the shadow's own line, `customer_kind_shadow_flush records=… dropped=… duration_ms=…`, one per
  app context that recorded anything (requests from every client, Celery tasks). §8 reads it.

Grafana → Explore → Loki, **Instant** query type. The p95 of `rt` (seconds) per endpoint the shadow sits on, over the
last 7 days:
```
quantile_over_time(0.95, {job="nginx_access"} |~ `"(GET|POST|PUT|PATCH) /api/v1/` | regexp `"(?P<method>[A-Z]+) (?P<path>/api/v1/[^ ]*) HTTP/[0-9.]+" (?P<status>[0-9]{3}) .* rt=(?P<rt>[0-9.]+)$` | label_format route=`{{ regexReplaceAll "/[0-9]+" .path "/<id>" }}` | route=~`/api/v1/orders/|/api/v1/(orders/)?cart/estimate|/api/v1/payments/methods|/api/v1/(auth/)?addresses/?(<id>(/[a-z-]+)?)?|/api/v1/(admin|staff/operator)/users/<id>/addresses(/<id>)?|/api/v1/admin/orders/<id>/address-options` | unwrap rt [7d]) by (method, route)
```
And how many requests each p95 rests on:
```
sum by (method, route) (count_over_time({job="nginx_access"} |~ `"(GET|POST|PUT|PATCH) /api/v1/` | regexp `"(?P<method>[A-Z]+) (?P<path>/api/v1/[^ ]*) HTTP/[0-9.]+" (?P<status>[0-9]{3}) .* rt=(?P<rt>[0-9.]+)$` | label_format route=`{{ regexReplaceAll "/[0-9]+" .path "/<id>" }}` | route=~`/api/v1/orders/|/api/v1/(orders/)?cart/estimate|/api/v1/payments/methods|/api/v1/(auth/)?addresses/?(<id>(/[a-z-]+)?)?|/api/v1/(admin|staff/operator)/users/<id>/addresses(/<id>)?|/api/v1/admin/orders/<id>/address-options` [7d]))
```
Save both tables (method, route, p95, count) in `"$OUT/latency_baseline_$(date +%F).txt"`. §8 compares against it.
Loki keeps 30 days, so the week can be read again until then, but write it down now. A route with fewer than 20
requests in a window is noise: note it, never compare it.

## 2. Back up, then put only the migration in place

**Why not a plain `git pull` first.** Production mounts `./business_app` and `./shared` into `business_app`,
`celery_worker` and `celery_beat` (`docker-compose.yml:170-171, 350-351, 406-407`; the production file does not
override them). Their processes also recycle on their own: a gunicorn worker after `GUNICORN_MAX_REQUESTS=2000`
requests (`docker-compose.production.yml:101`, read by `scripts/gunicorn.conf.py:31`), a Celery child after 1000
tasks (`--max-tasks-per-child=1000`, `docker-compose.production.yml:175`). So code on disk goes live whenever a
process recycles, not only at §5. A process recycled after a full pull but before the migration maps `legal_name`,
`legal_form` and `tax_id`, and every contract read in it fails with `UndefinedColumn`: order create, the cart
estimate, `GET /payments/methods`, and every address answer. So: the migration file first, the columns next, the rest
of the code last.

```bash
$PROD exec -T postgres pg_dump -U postgres -d bluestream_db -Fc > "$OUT/before_customer_type_phase2.dump"
ls -lh "$OUT/before_customer_type_phase2.dump"   # not 0 bytes
git status --short --untracked-files=no    # empty (tracked files only: old before_*.dump files from earlier runbooks are fine)
git rev-parse HEAD                          # write it down as the old HEAD: the rollback needs it
git fetch
NEW=$(git rev-parse '@{u}')                 # the commit `git pull` would bring (or origin/<branch>); write it down
git checkout "$NEW" -- business_app/migrations/versions/20261222_1000_add_contract_legal_fields.py shared/contract_legal.py
git status --short --untracked-files=no    # exactly these two files, "A ", and nothing else
```

If the first `git status` is not empty, stop: a tracked file is changed in the checkout. Find out what before going
on. One exception: after a §9 Step 1 rollback the line `A  business_app/migrations/versions/20261222_1000_add_contract_legal_fields.py`
is expected (the rollback keeps that file staged on purpose); go on. Untracked files (`??`) are not checked here:
every file this runbook writes goes to `$OUT`, outside the checkout, and earlier runbooks left their dumps in the
checkout root.

The running code imports neither file: the old code never names `shared.contract_legal`, and Alembic reads the
migration only in §3. Do §3 straight away.

## 3. Migration, then the full pull

```bash
$PROD exec -e FLASK_APP=business_app business_app flask db upgrade
$PROD exec -e FLASK_APP=business_app business_app flask db current     # 7b3e9d1f4a62 (head)
$PROD exec -T postgres psql -U postgres -d bluestream_db -c "SELECT conname, convalidated FROM pg_constraint
 WHERE conrelid = 'corporate_contracts'::regclass AND contype = 'c' ORDER BY 1;"
# ck_corporate_contracts_legal_form | t
# ck_corporate_contracts_tax_id     | t
```

It adds three empty columns to `corporate_contracts` and two checks, waiting at most 5 s for its lock. No existing row
changes.
- "lock timeout": something held the contracts table. Run the same `flask db upgrade` again at once, up to five
  times, before going further.
- Still failing: stop here. Nothing is live yet: only the two new files are on disk, and the running code ignores
  them. Find the lock holder (`SELECT pid, state, query_start, left(query, 80) FROM pg_stat_activity WHERE datname =
  'bluestream_db' AND state <> 'idle';`) and try again later.
- **Never pull the full code while `flask db current` is not `7b3e9d1f4a62`.**

Only with `flask db current` at `7b3e9d1f4a62`, bring in the rest of the code:

```bash
git merge --ff-only "$NEW"                  # the two files already match it, so the merge takes them as they are
git rev-parse HEAD                          # = $NEW
git status --short --untracked-files=no    # clean
```

From here any process that recycles loads the new code, and the columns it maps exist. The rest switch over at the
restart in §5. The old code ignores the three new columns, so the mix in between is safe.

## 4. Seed, before any restart

The Settings page needs the words for the new shadow switch:

```bash
$PROD exec -T business_app rm -rf /tmp/scripts
$PROD cp scripts business_app:/tmp/scripts
$PROD exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/seed_ui_settings_translations.py || echo FAILED
```

`FAILED`: stop and read the error. A `MissingTranslation` names the key.

## 5. Restart, then check

```bash
$PROD restart business_app celery_worker celery_beat    # together: the worker runs the same shadow as the API
$PROD ps                                                 # the three become "healthy"
```

Do not restart `telegram_bot`, `staff_bot` or `admin_ui`: nothing of theirs changed.

| Check | Expected |
|---|---|
| `$PROD logs --since 10m business_app celery_worker \| grep -c UndefinedColumn` | `0` |
| `$PROD logs --since 10m business_app celery_worker \| grep -c customer_kind_shadow_error` | `0` |
| Settings page, System group, Diagnostics section | **Customer-kind shadow log** (uz "Mijoz turi soya jurnali", ru "Теневой журнал типа клиента") shows, **On** |
| After the first customer menu or order: `$PROD logs --since 30m business_app \| grep -c "customer_kind_shadow decision="` | more than 0 |
| The same window: `$PROD logs --since 30m business_app \| grep "customer_kind_shadow_flush records=" \| tail -3` | lines ending `duration_ms=<n>`, n mostly below 150 |
| One address answer from §0's list (browser network tab) | each address carries `commercial_kind` and `business_name` |

## 6. Backfill the contract legal fields

**Dry run.** It writes nothing.

```bash
$PROD exec -T business_app python - < scripts/backfill_contract_legal.py > "$OUT/contract_legal_dry_run.json"; echo "exit=$?"
```

Read it. It prints ids, column names, counts and reason codes, never a name or a tax ID.
- `contracts`: how many contracts it read.
- `to_fill`: per column (`legal_name`, `legal_form`, `tax_id`), how many contracts would get a value.
- `fills`: each contract id with the columns it would fill.
- `skipped`: a column left empty because the legal form and tax ID together would break the tax-ID check.
- `legal_name_null_ids`: contracts whose legal name is still empty (before the apply: all of them).
- `review`, the review list: contract ids and reason codes only:
  - `legal_name_from_contract_name`: the owner has no company name.
  - `legal_form_unmapped`.
  - `outlet_tax_id_nonconforming` / `owner_tax_id_nonconforming`: the value does not fit, and stays empty.
  - `tax_id_sources_differ`.
  - `inn_differs`.
  - `several_outlets`.
- The review list is Phase 3's work. Nothing on it blocks `--apply`. Keep the file.

**Apply.**

```bash
$PROD exec -T business_app python - --apply < scripts/backfill_contract_legal.py > "$OUT/contract_legal_apply.json"; echo "exit=$?"
```

The file adds `written`: `contracts_updated`, a count per column, and `failed` (contract id, error class and check
name, never a value). Its `legal_name_null_ids` is read after the writes and must be `[]`.

`exit=1`: the failure is named on the screen. Stop and send both files (in `$OUT`) to the plan owner. The script fills only
empty columns, so it can be run again after the fix.

**Verify.**

```bash
$PROD exec -T postgres psql -U postgres -d bluestream_db -c "SELECT id FROM corporate_contracts WHERE legal_name IS NULL;"
# (0 rows)
$PROD exec -T business_app python - < scripts/backfill_contract_legal.py > "$OUT/contract_legal_after.json"
# fills is [], every to_fill count is 0, legal_name_null_ids is [], and review is the same as in the dry run
```

## 7. The parity check

Run it after §6, on a quiet hour. It only reads. **Expected run time on the Pi: about 0.1 s per address**, so a few
minutes for a few thousand. Measured on dev (a Mac): 0.8 s for 17 accounts and 30 addresses after app start-up; the Pi
is taken as 3 to 5 times slower. Size it first: `$PROD exec -T postgres psql -U postgres -d bluestream_db -c "SELECT
count(*) FROM addresses;"`. Within one account each address's new answers come from one PurchaseContext, built once.

```bash
$PROD exec -T business_app python - < scripts/audit_customer_kind_parity.py \
  > "$OUT/parity_summary_$(date +%F).json" 2> "$OUT/parity_stderr_$(date +%F).log"; echo "exit=$?"
$PROD cp business_app:/tmp/customer_kind_parity.csv "$OUT/customer_kind_parity_$(date +%F).csv"
$PROD exec -T business_app rm -f /tmp/customer_kind_parity.csv
```

- The summary has counts per decision and per tag, `unexplained`, and up to 50 unexplained rows.
- The CSV has one line per difference: `user_id`, `status`, `address_id`, decision, old, new, contract ids and the
  tag. It has no names, phones or addresses, but it does hold user ids: it stays in `$OUT`, and is deleted once the
  owner has signed it.
- It sweeps every user who owns an address, **whatever their status**, not only active ones (accepted: more rows only
  add signal). The `status` column shows each account's status (`active`, `pending_verification`, …), so the owner
  reads it there.
- An account whose check fails is one row tagged `error:<name>`; the sweep goes on without it.
- **One known untagged case.** A legacy account whose stored type is still `staff`, whose role is customer and who
  holds no staff role shows `link_eligible` false→true with tag `none` (accepted by design). It counts as
  unexplained and makes `exit=1`. The owner reads such a row and signs it by id. Removing the person from staff
  rewrites the stored type, so these rows should be rare.
- `exit=0`: every difference carries an approved tag. Send the CSV and the summary to the owner. **The owner's
  signature on this file is half of the exit (§8).**
- `exit=1`: the `unexplained_rows` need an answer before the owner signs. Do not add a tag to make them pass. The
  legacy `staff` row above is the only case the owner may sign as it is.
  - A row tagged `error:<name>`: the stderr log has the traceback for that `user_id`.
  - A `WriteAttempted` traceback: the script stopped before writing anything. Send the log to the plan owner.
- **No `customer_kind_shadow` line is expected in the stderr log; any such line is a bug.** The sweep runs inside
  `customer_kind_shadow.paused()`, so the old functions it calls record nothing. Check:
  `grep -cE "customer_kind_shadow(_error|_truncated|_flush)? (decision|dropped|records)=" "$OUT/parity_stderr_$(date +%F).log"`
  prints `0`.
  Anything else: send the log to the plan owner.

Run it again at the end of the shadow week, and before Phase 3.

## 8. The shadow week: Loki

Grafana → Explore → Loki.

All differences by decision and tag, over 7 days:
```
sum by (decision, expected_diff) (count_over_time({job="docker", service=~"business_app|celery_worker", level="WARNING"} |= "customer_kind_shadow decision=" | json [7d]))
```

Unexplained differences. This must stay empty:
```
{job="docker", service=~"business_app|celery_worker"} |= "customer_kind_shadow decision=" | json | match="false" | expected_diff="none"
```

Coverage: every decision must have lines (O6):
```
sum by (decision) (count_over_time({job="docker", service=~"business_app|celery_worker"} |= "customer_kind_shadow decision=" | json [7d]))
```

Shadow failures, dropped records and contract review events:
```
{job="docker", service=~"business_app|celery_worker"} |= "customer_kind_shadow_error"
{job="docker", service=~"business_app|celery_worker"} |= "customer_kind_shadow_truncated"
{job="docker", service="business_app"} |= "contract_legal_review"
```

**Latency, every day of the week.** The flush runs before the response goes out, so the client waits for it. Not
`flask_http_request_duration_seconds`: it stops before teardown and never counts the shadow (§1.6). Grafana → Explore
→ Loki, **Instant** query type.

The shadow's own cost, every client and Celery included. The p95 and the maximum of the flush's wall time in ms, and
how many flushes, over the last day:
```
quantile_over_time(0.95, {job="docker", service=~"business_app|celery_worker"} |= "customer_kind_shadow_flush records=" | json | __error__="" | unwrap duration_ms [1d]) by (service)
max_over_time({job="docker", service=~"business_app|celery_worker"} |= "customer_kind_shadow_flush records=" | json | __error__="" | unwrap duration_ms [1d]) by (service)
sum by (service) (count_over_time({job="docker", service=~"business_app|celery_worker"} |= "customer_kind_shadow_flush records=" | json | __error__="" [1d]))
```

What web and admin clients wait for, against the baseline: the two §1.6 queries with `[1d]` in place of `[7d]` (and
`[7d]` on the last day). Compare each (method, route) that has at least 20 requests with its §1.6 p95.

**Kill-switch rule: switch `CUSTOMER_KIND_SHADOW_ENABLED` off (§9) and report when, over a `[1d]` window, the flush
p95 of either service is above 150 ms, or a compared route's `rt` p95 is more than 150 ms over its §1.6 value.** One
spike is not enough; the day's p95 is. A flush maximum near 2000 ms means `FLUSH_BUDGET_SECONDS` cut a flush short (a
`customer_kind_shadow_truncated` line says so): report it, and switch off if it repeats.

**Exit.** All of the following:
- 7 days in a row with the unexplained query empty and no `customer_kind_shadow_error`. One exception: a
  `link_eligible` false→true line for an account the owner signed by id in §7 (the legacy `staff`-typed customer,
  ruling 21). It is expected, it does not restart the 7 days, and the unexplained query can leave those ids out by
  adding `| user_id!~"<id>|<id>"` (the signed ids) at its end;
- every day, the flush p95 of each service at or below 150 ms, and no compared route's `rt` p95 more than 150 ms over
  its §1.6 value;
- all seven decisions in the coverage query: `bank_transfer_offered`, `contract_for_delivery`, `cod_exempt`,
  `tier_allowed`, `loyalty_earns`, `may_order`, `link_eligible`;
- a parity file from §7 that the owner has signed.

Any code fix restarts the 7 days. Loki keeps 30 days.

## 9. Kill switch and rollback

**Kill switch first.** Settings page, System group, Diagnostics section, **Customer-kind shadow log**: **Off**, then
Save.
- Within about 10 s, `business_app` and `celery_worker` stop recording. No restart.
- Check: the coverage query over `[2m]` falls to 0.
- Use it for any doubt: slower checkouts, `customer_kind_shadow_error` lines, log volume.
- Use it at once when §8's kill-switch rule fires (the flush p95 above 150 ms, or a route's `rt` p95 more than
  150 ms over §1.6).
- Check that it took: the flush query of §8 over `[2m]` instead of `[1d]` also falls to nothing.

**Rollback.** The migration file stays on disk for as long as the database is at its revision. Why: the `migrate`
service runs `flask db upgrade` on every `docker compose up`, and `business_app`, `celery_worker`, `celery_beat` and
the others wait for it to succeed (`docker-compose.yml`, `migrate` and its `service_completed_successfully`
dependants). If `alembic_version` names `7b3e9d1f4a62` while its file is missing, Alembic fails with "Can't locate
revision identified by '7b3e9d1f4a62'", and every later `up` (a hotfix, a rebuild) leaves those services down. The old
code never imports the file, so keeping it is safe.

**Step 1, code (always).**

```bash
OLD=<the old HEAD written down in §2>
NEW=<NEW written down in §2>
MIGRATION=business_app/migrations/versions/20261222_1000_add_contract_legal_fields.py
git checkout "$OLD"
git checkout "$NEW" -- "$MIGRATION"                                     # keep the file: the database is at its revision
git status --short --untracked-files=no                                  # exactly "A  $MIGRATION"
$PROD restart business_app celery_worker celery_beat
$PROD exec -e FLASK_APP=business_app business_app flask db current     # 7b3e9d1f4a62 (head)
```

The old code ignores the three columns, so leaving the schema as it is, is safe. Leave the file staged: a later
redeploy of Phase 2 checks out the same file (its §2 check expects that one `A` line), and a hotfix's `docker compose up` finds the database at head and changes
nothing.

**Step 2, schema (only if Phase 2 is abandoned), after Step 1's restart.** Run all four lines together, with no
`docker compose up` in between: after the downgrade, a `migrate` run that still sees the file would apply it again.

```bash
$PROD exec -e FLASK_APP=business_app business_app flask db downgrade 8c2f4e6a1d90
$PROD exec -e FLASK_APP=business_app business_app flask db current     # 8c2f4e6a1d90 (no "(head)": the file is still on disk until the next line)
git rm -f "$MIGRATION"                                                  # now the database no longer names it
git status --short --untracked-files=no                                  # empty
```

- The downgrade drops the three columns and the two checks. No data is lost: the old columns (`users.company_name`,
  `users.tax_id`, `outlets.legal_form`, `outlets.tax_id`) are still the truth, and the backfill can fill the columns
  again.
- **Never downgrade while the Phase 2 code runs.** Revert the code first (Step 1). A downgrade while the Phase 2 code
  runs drops `legal_name` under a model that still selects it, and every contract read fails with `UndefinedColumn`.
- **Never remove the migration file while `flask db current` says `7b3e9d1f4a62`.**

## 10. Known defects, not fixed in Phase 2

- **D-a.** The operator phone order never runs the order-refusal rule (`StaffService.create_phone_order`). A direct
  POST can place an order the menu hides. Phase 4 moves the rule onto every order. The shadow cannot see these
  orders.
- **D-b.** The Bank Transfer menu read creates a prepayment account when a contract has none (P15). Phase 4 removes
  the write. Phase 2's new code never reaches it.
- **D-c.** An outlet tax ID with a space or a Cyrillic letter fails approval at the customer step, before the contract
  step. The office fixes the outlet's tax ID and approves again.
- **D-d.** Moving an order to another address (admin) keeps an ended contract's id on the order. Phase 4.
- **D-e.** The COD exemption is written four times in `cash_collection_service.py`. Phase 2 shadows two of them. Phase 5
  folds them into one.

## 11. What no test covered

- **Production tax data.** Dev has no tax ID and no outlet legal form. T1-T3 are the first real sizing.
- **The shadow's cost on the Raspberry Pi** under real checkout traffic. Tests measured correctness, not latency. The
  flush line's `duration_ms` measures it from the first day (§8), and the kill switch is the answer.
- **Loki's `| json` reading of `match` and `expected_diff`** on production lines. Check the unexplained query once on
  the first day with a known mismatch (a P3 address), and confirm that it shows when `expected_diff="none"` is removed.
- **The parity script's runtime** on production's number of accounts. §7 gives an estimate from dev, not a
  measurement on the Pi.
- **The teardown order in gunicorn and in Celery's prefork workers.** Tests used the Flask test client and eager
  tasks.
- **The accountant's formats** (§1.2). Only the accountant can confirm them.
