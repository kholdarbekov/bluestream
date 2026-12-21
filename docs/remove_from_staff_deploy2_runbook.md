# Remove from staff, deploy 2 (the action): deploy runbook

Design: `docs/superpowers/specs/2026-12-16-remove-from-staff-design.md`. Deploy 1 (commit `1adbff54`, runbook
`docs/remove_from_staff_deploy1_runbook.md`) added what the button needs. This deploy adds the **Remove from staff** and
**Return to staff** buttons, the Former staff tab and the No agent filter.

One migration (`8c2f4e6a1d90`, the `staff_departures` table) and five translation seeds. Restart `staff_bot` first,
then `business_app` and `celery_worker` together, `celery_beat` and the customer bot `telegram_bot`. Rebuild `admin_ui`.

On production use both compose files, as `scripts/deploy.sh` does:

```bash
PROD="docker compose -f docker-compose.yml -f docker-compose.production.yml"
```

## 0. What changes for the office

**Remove from staff.** The button is in the driver, operator and sales agent drawers, on each row of the Roles tab,
and in the Users page row menu. Admins and managers can be removed only from the Users page. The window lists:

- **Settle these first.** Stops on the way, pending expense claims, cash not handed in or not checked, open bottle
  trips and transfers, van stock, recounts and stock cases. Each row has a link to the page that settles it. The
  button stays off while any row is left. Settle the row in the new tab, come back and press Refresh.
- **Happens automatically.** Stops not picked up go back to the pool. Try-out tasks open to all drivers. The person
  leaves a colleague's trip. An empty cash session closes. An open shop visit ends. Sales pay ends on the last working
  day. Work profiles are switched off and kept.
- **Shops.** An agent's shops go to the agent you choose, or to **No agent**. A shop with no agent is on nobody's plan.
  Find these shops with the **No agent** filter on Outlets.

After the removal the person is an ordinary customer. Every login ends, and the staff bot clears their chat. Orders,
AquaCoins and history stay.

**Who may do it.** An admin, or a manager. Only an admin can remove or return an admin, a manager, or an agent with a
pay set-up. Nobody can remove themselves or the only active admin.

**Former staff** is a new tab on Staff management. It lists removed people with the reason, who removed them and when,
and marks anyone who holds something again. **Return to staff** is there. It is the only way back: the Roles tab, the
Create forms, bulk role changes and the command line refuse a former staff member and point to this button.

**Other pages**

- The Sales agents and Delivery persons pages have a **Former** filter. Their normal lists and totals leave former staff
  out.
- Outlets has a **No agent** filter.
- History filters (visits, outlets, approvals, penalties) still offer former agents. Assignment pickers offer only
  active agents.
- A former agent's Pay tab can still be opened from the Former staff tab. New terms can be added only while their
  month is open.

**Staff bot.** A removed person reads "You no longer have staff access", and the route card with customer addresses is
deleted from their chat. A person promoted to admin has their staff-bot chat disconnected too. Former drivers get no
staff messages. Drivers who are still staff get bottle, van-stock and cash messages as before, including a driver
whose profile is switched off.

**Customer bot.** A former staff member can claim their own account by phone in the customer bot. An account that is
staff now cannot be merged by phone at all. The refusal now says "This phone number already belongs to another
account."

## 1. Before the deploy

**Deploy 1 must be on production** (`1adbff54`, migration `5a1d7c3e9b24`).

```bash
$PROD exec -e FLASK_APP=business_app business_app flask db current     # 5a1d7c3e9b24 (head)
```

Any other answer: stop and finish deploy 1 first.

**Agents with pay terms and no employment start.** From this deploy on, such an agent is paid on no day. This only
reads:

```bash
$PROD exec -T postgres psql -U postgres -d bluestream_db <<'SQL'
SELECT p.user_id FROM sales_agent_profiles p WHERE p.employment_start_date IS NULL
   AND EXISTS (SELECT 1 FROM sales_agent_pay_terms t WHERE t.agent_user_id = p.user_id) ORDER BY 1;
SQL
```

- **0 rows:** nothing to do.
- **Some rows:** before the deploy, open each agent's Pay tab and enter their employment start date. Otherwise their
  base pay silently stops.

**The six counts.** They only read. Write the answers down: each line says what to do with them.

```bash
$PROD exec -T postgres psql -U postgres -d bluestream_db <<'SQL'
-- 1. Staff by role and status: who the button will be offered for.
SELECT role, staff_roles::text, status, count(*) FROM users
 WHERE role::text <> 'customer' OR COALESCE(staff_roles::text, '') ~ '"(admin|manager|operator|delivery_driver|sales_agent)"'
 GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
-- 2. Switched-off profiles that still hold the role: people who probably left. Remove them with the button.
SELECT 'driver' AS profile, u.id FROM delivery_persons p JOIN users u ON u.id = p.user_id
 WHERE NOT p.is_active AND (u.role::text = 'delivery_driver' OR u.staff_roles::text LIKE '%"delivery_driver"%')
UNION ALL
SELECT 'sales_agent', u.id FROM sales_agent_profiles a JOIN users u ON u.id = a.user_id
 WHERE NOT a.is_active AND (u.role::text = 'sales_agent' OR u.staff_roles::text LIKE '%"sales_agent"%') ORDER BY 1, 2;
-- 3. Drivers with no profile row: they can be removed too.
SELECT u.id FROM users u WHERE (u.role::text = 'delivery_driver' OR u.staff_roles::text LIKE '%"delivery_driver"%')
 AND NOT EXISTS (SELECT 1 FROM delivery_persons p WHERE p.user_id = u.id) ORDER BY 1;
-- 4. Agents with a pay set-up: only an admin can remove or return them.
SELECT a.user_id, a.employment_start_date, a.employment_end_date FROM sales_agent_profiles a
 WHERE a.employment_start_date IS NOT NULL
    OR EXISTS (SELECT 1 FROM sales_agent_pay_terms t WHERE t.agent_user_id = a.user_id) ORDER BY 1;
-- 5. Typed staff with company data and no subtype: removal makes them an individual; the window shows the data.
SELECT id FROM users WHERE user_type::text = 'staff' AND entity_subtype IS NULL
 AND (company_name IS NOT NULL OR tax_id IS NOT NULL) ORDER BY 1;
-- 6. Shops on nobody's plan from the deploy on: assign them, or find them with the No agent filter.
SELECT count(*) FROM outlets o WHERE o.assigned_agent_user_id IS NULL AND NOT EXISTS (
 SELECT 1 FROM sales_agent_profiles a JOIN users u ON u.id = a.user_id
  WHERE a.user_id = o.onboarded_by_user_id AND a.is_active AND u.status::text = 'active'
    AND (u.role::text = 'sales_agent' OR u.staff_roles::text LIKE '%"sales_agent"%'));
SQL
```

Count 6 is the number of shops that leave every plan on deploy day, because their signer is no longer an active agent.
If it is not 0, assign them after the deploy with the No agent filter on Outlets.

## 2. Back up, then pull

```bash
$PROD exec -T postgres pg_dump -U postgres -d bluestream_db -Fc > before_remove_from_staff_2.dump
ls -lh before_remove_from_staff_2.dump     # not 0 bytes
git rev-parse HEAD                         # write it down: the rollback needs it
git pull
```

The running programs keep the old code until §5. **Do §3 and §4 straight after the pull.**

## 3. Migration, before any restart

```bash
$PROD exec -e FLASK_APP=business_app business_app flask db upgrade
$PROD exec -e FLASK_APP=business_app business_app flask db current     # 8c2f4e6a1d90 (head)
```

It adds one empty table, `staff_departures`, with foreign keys to `users`. No existing row changes.

## 4. Seeds, before any restart

```bash
$PROD exec -T business_app rm -rf /tmp/scripts
$PROD cp scripts business_app:/tmp/scripts
for seed in seed_staff_translations seed_ui_staff_translations seed_ui_sales_translations \
            seed_ui_bottle_tracking_translations seed_backend_translations; do
  $PROD exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/$seed.py || { echo "FAILED: $seed"; break; }
done
```

No line may say `FAILED`. The staff bot's `/health` answers 503 until `seed_staff_translations` has run.
`seed_backend_translations` carries the customer bot's new phone-link sentence.

## 5. Restart and rebuild, in this order

```bash
$PROD restart staff_bot                     # first: the first removal calls its new webhook
$PROD restart business_app celery_worker    # together: the removal queues a task only the new worker knows
$PROD restart celery_beat telegram_bot
$PROD build admin_ui && $PROD up -d --no-deps admin_ui
$PROD ps     # all six must become "healthy"
```

Ask the office to reload the admin pages once. An old open page keeps working, without the new buttons.

## 6. Checks after the deploy

| Check | Expected |
|---|---|
| `$PROD logs --since 10m business_app \| grep -c UndefinedTable` | `0` |
| `$PROD logs --since 10m staff_bot \| grep -i "missing"` | no missing translation |
| `$PROD logs --since 10m celery_worker \| grep -c "unregistered task"` | `0` |
| Staff management, Former staff tab | Opens, empty |
| Drivers page, open a driver who is out today, Remove from staff, **close the window without removing** | "Settle these first" lists their stops or cash, each with a link |
| Sales agents and Delivery persons, Former filter | Opens, empty |
| Outlets, No agent filter | The same number as count 6 |
| A driver sends /start to the staff bot | The usual menu |

The first real removal is the check of the whole path. Pick someone who left and holds nothing. Afterwards:

- they are on the Former staff tab;
- their staff-bot chat shows "You no longer have staff access";
- they can still order as a customer.

## 7. Rollback

```bash
git checkout <the commit from §2>
$PROD restart staff_bot business_app celery_worker celery_beat telegram_bot
$PROD build admin_ui && $PROD up -d --no-deps admin_ui
```

**Leave the database as it is.** The table stays. People already removed stay customers, which is correct. Do not run
`flask db downgrade`: it would erase who was removed, by whom and why.

**While the old version runs, nobody may give a former staff member a staff role** on the Roles tab or a Create form.
The old code does not know who is former staff, and the role would come back without the pay and profile steps. Wait
for the new version and use Return to staff.

## 8. Known limits, accepted (spec §10)

- Order and delivery history shows the person's current role ("customer") beside old entries. The name is right.
- An employee number stays with the former employee. The "already exists" message names who holds it.
- A pending invite link does not bring anyone back by itself. It works again only if the person returns before it
  expires (15 minutes by default).
- On a very busy driver the removal may answer "busy, try again": it gives way instead of waiting for a row. Press
  Remove again.
- Telegram lets a bot delete its own messages only within 48 hours. An older route card stays in a removed driver's
  chat. Delete it by hand.

## 9. What no test covered

- **Real phones.** The staff bot's new texts, the cleared chat and the customer bot's phone claim were tested against
  a stand-in for Telegram.
- **The Uzbek and Russian texts.** They are marked `NATIVE-READ` in the seed files. Somebody should read them.
- **A prepayment payout from a driver's trip cash at the same moment as their removal.** This was checked by reading
  the code, not proved by a test.
- **How often "busy" happens on production.** It depends on how many checkout readers hold the product rows at that
  moment.
- **Two admins removing each other within the same few milliseconds** as one of them is demoted elsewhere. The actor
  is checked again under the locks, but their own row is not locked.
