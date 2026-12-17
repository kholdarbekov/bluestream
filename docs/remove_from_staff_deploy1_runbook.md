# Remove from staff, deploy 1 (groundwork): deploy runbook

Design: `docs/superpowers/specs/2026-12-16-remove-from-staff-design.md`. This deploy has **no "Remove from staff"
button yet**. It adds what the button needs and what is useful without it. Deploy 2 adds the button.

One migration (`5a1d7c3e9b24`), five translation seeds. Restart `business_app`, `celery_worker`, `celery_beat` and
`staff_bot`; rebuild `admin_ui`. The customer bot (`telegram_bot`) is not touched.

On production use both compose files, as `scripts/deploy.sh` does:

```bash
PROD="docker compose -f docker-compose.yml -f docker-compose.production.yml"
```

## 0. What changes for the office

**New buttons**

| Page | Button | What it does |
|---|---|---|
| Van stock, Transfers | Cancel transfer | Cancels a transfer the receiver has not answered. The goods go back to the sender's van. Both drivers get a message. |
| Van stock, Counts | Close without an answer | The driver can no longer answer this count, and its cases can be decided now. A charge still needs evidence. The driver gets no message. |
| Bottle tracking, Transfers | Cancel transfer | Cancels a transfer nobody has accepted. The bottles go back to the sender's trip. The sender gets a message, the receiver does not. |
| Bottle tracking, trip details | Take off this trip | Takes a co-driver off an open trip. Refused while that driver has stops under way. The driver gets no message. |

Each one asks for a reason of at least 3 characters.

**Switching off and roles**

- **Deactivate asks first**, on the drivers, operators, sales agents and Users pages. The window lists what the person
  still holds: stops under way, cash, trips, goods on a van, open cases. The window only warns. As before, the
  server still refuses to switch off a driver who has goods on a van, a waiting van-stock transfer or an open case.
- **The only active admin** cannot be switched off or given a lower role.
- **The Roles tab** shows the roles a person really has, and says which roles could not be taken away.
- **Saving an old driver or sales agent form no longer gives the role back.** See the count in §1.

**Other pages**

- A try-out can be given only to a driver who may work now. The edit form can be saved after the hand-off.
- A past route on Dispatch shows its driver's name, also when that driver has left.
- Sales performance and the weekly email keep an agent who worked in the period and left since.
- The weekly clean-up of unused accounts skips staff.

**Staff bot**

- A person whose staff role is gone reads "You no longer have staff access." The old route card, with its customer
  addresses, is deleted from the chat when they next tap something or send /start.
- Messages for sales agents go only to people who are agents now. If the agent has no Telegram, news about an order
  goes to the shop's agent.

## 1. Before the deploy

**The two earlier commits go first**: `8146400b` (customer types) and `ae0c7803` (security). If they are not on
production yet, finish their own steps before this runbook.

**Check the migration you start from:**

```bash
$PROD exec -e FLASK_APP=business_app business_app flask db current     # 3f8b6d2a9c41 (head)
```

Any other answer: stop, an earlier release has not been migrated.

**Count the old driver and agent profiles whose person no longer has the role.** This only reads:

```bash
$PROD exec -T postgres psql -U postgres -d bluestream_db <<'SQL'
SELECT 'driver' AS profile, u.id, u.role, p.is_active FROM delivery_persons p JOIN users u ON u.id = p.user_id
 WHERE u.role::text <> 'delivery_driver' AND COALESCE(u.staff_roles::text, '') NOT LIKE '%"delivery_driver"%'
UNION ALL
SELECT 'sales_agent', u.id, u.role, a.is_active FROM sales_agent_profiles a JOIN users u ON u.id = a.user_id
 WHERE u.role::text <> 'sales_agent' AND COALESCE(u.staff_roles::text, '') NOT LIKE '%"sales_agent"%' ORDER BY 1, 2;
SQL
```

- **0 rows:** nothing to do.
- **Some rows:** write them down. Today any save of such a person's form makes them staff again. After this deploy it
  does not. If someone in the list should be staff, use §6.

## 2. Back up, then pull

```bash
$PROD exec -T postgres pg_dump -U postgres -d bluestream_db -Fc > before_remove_from_staff_1.dump
ls -lh before_remove_from_staff_1.dump     # not 0 bytes
git rev-parse HEAD                         # write it down: the rollback needs it
git pull
```

The running programs keep the old code until §5. **Do §3 and §4 straight after the pull.**

## 3. Migration, before any restart

```bash
$PROD exec -e FLASK_APP=business_app business_app flask db upgrade
$PROD exec -e FLASK_APP=business_app business_app flask db current     # 5a1d7c3e9b24 (head)
```

It adds five empty columns: who closed a count, when and why, and who cancelled a van-stock transfer and why. No
existing row changes. The new code needs these columns: without them the Van stock page answers 500.

## 4. Seeds, before the staff bot restarts

```bash
$PROD exec -T business_app rm -rf /tmp/scripts
$PROD cp scripts business_app:/tmp/scripts
for seed in seed_staff_translations seed_ui_staff_translations seed_ui_van_stock_translations \
            seed_ui_bottle_tracking_translations seed_ui_settings_translations; do
  $PROD exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/$seed.py || { echo "FAILED: $seed"; break; }
done
```

No line may say `FAILED`. The staff bot's `/health` answers 503 until the first seed has run.

## 5. Restart and rebuild

```bash
$PROD restart staff_bot business_app celery_worker celery_beat
$PROD build admin_ui && $PROD up -d --no-deps admin_ui
$PROD ps     # these five must become "healthy"
```

Ask the office to reload the admin pages once. An old open page keeps working, without the new buttons.

## 6. Someone in the §1 list should be staff

On Staff management, Roles tab, tick the role and save.

A **sales agent with no other staff role** may be on none of the page's lists. Then send this call with an admin's
token:

```bash
curl -sS --max-redirs 0 -X PUT "https://<site>/api/v1/admin/staff/users/<id>/roles" \
  -H "Authorization: Bearer <admin token>" -H "Content-Type: application/json" \
  -d '{"staff_roles": ["sales_agent"]}'
```

The list in the call **replaces** the person's roles, so name every role they should have.

## 7. Checks after the deploy

| Check | Expected |
|---|---|
| `$PROD logs --since 10m business_app \| grep -c UndefinedColumn` | `0` |
| `$PROD logs --since 10m staff_bot \| grep -i "missing"` | no missing translation |
| Drivers page: Deactivate on a driver who is out today, then **close the window without confirming** | The window lists the driver's open trip, cash or stops |
| Staff management, Roles tab | The same roles as before the deploy |
| Van stock, Transfers and Counts | Both open. The new buttons are only on rows that still wait for an answer |
| Bottle tracking, Transfers | Opens. Cancel transfer is only on rows that still wait |
| Dispatch, a past day | Every route has a driver's name |
| Try-outs, edit a try-out | The driver list has only drivers who work now |
| A driver sends /start to the staff bot | The usual menu |

Use the new buttons for the first time on a real case, not as a test: each one changes stock or a trip.

## 8. Rollback

```bash
git checkout <the commit from §2>
$PROD restart staff_bot business_app celery_worker celery_beat
$PROD build admin_ui && $PROD up -d --no-deps admin_ui
```

**Leave the database as it is.** The new columns are empty or optional, and the old code does not read them. Do not run
`flask db downgrade`: it would erase who closed a count or cancelled a transfer, and why. A cancel or a closed count
made in between stays valid, except that the old code lets the driver answer a closed count again.

## 9. What no test covered

- **Real phones.** The staff bot's new texts and the deleted route card were tested against a stand-in for Telegram.
- **The Uzbek and Russian texts.** They are marked `NATIVE-READ` in the seed files. Somebody should read them.
- **Two admins demoting each other within milliseconds.** This can still leave no active admin.
- **A driver promoted to admin** loses the staff bot, but the last route card stays in that chat. Delete it by hand.
