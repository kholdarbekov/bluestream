# Address-guard follow-ups: deploy runbook

This build ships seven follow-ups to the duplicate-address guard, all approved on 2026-11-23:

- **Q2:** linked phone accounts of one person count as one customer at a shared place.
- **Q3:** a customer's 150 m pin move is measured from the pin of the address's last delivery, or from a later staff correction.
- **Q4:** an address held by a business outlet moves its pin only from the outlet (Sales → Outlets → Move pin).
- **Q5:** a pin move of a place member is recorded on the place's history.
- **Q9:** personal data stays out of logs, Sentry, Celery task arguments and nginx logs.
- **Q10:** bot error replies always reach the person.
- **Q12c:** a resolved driver trip reads "Resolved".

Migration `8c2d6f4a1b97` is chained on `4e7a1c9b2d63`, the accessories migration, so the accessories release must be on prod first.

## 0. Before you start

1. Commit the staged work, then pull this commit on the prod host.
2. Optional: native speakers read the 13 new uz/ru rows (§6). Do this before step 3 if you want any wording changed.

## 1. Build

Build the images for `business_app`, `celery_worker`, `celery_beat`, `telegram_bot`, `staff_bot` and `admin_ui`.

The four changed nginx site files are part of the commit:
- `nginx/conf.d/sites/aqua-element.conf`
- `nginx/conf.d/sites/admin.aqua-element.conf`
- `nginx/conf.d/sites/cabinet.aqua-element.conf`
- `nginx/conf.d/sites/bluestream-click-webhook.conf`

## 2. Migration

```bash
docker compose exec -e FLASK_APP=business_app business_app flask db upgrade
docker compose exec -e FLASK_APP=business_app business_app flask db current   # 8c2d6f4a1b97 (head)
```

The migration adds five nullable columns and backfills nothing:
- `orders.delivered_pin_latitude` and `orders.delivered_pin_longitude`;
- `addresses.move_anchor_latitude`, `addresses.move_anchor_longitude` and `addresses.move_anchor_at`.

The old code runs fine against them.

**Rollback:**
- Code only: the old code ignores the new columns.
- Downgrade: `flask db downgrade 4e7a1c9b2d63` drops the five columns. Anchors and delivered pins recorded since the deploy are lost, and the cap falls back to the current pin. Nothing else depends on them.

## 3. Seeds (in this order)

```bash
docker compose exec -T business_app python - < scripts/seed_backend_translations.py
docker compose exec -T business_app python - < scripts/seed_ui_sales_translations.py
docker compose exec -T business_app python - < scripts/seed_place_group_ui_translations.py
docker compose exec -T business_app python - < scripts/seed_driver_expense_ui_translations.py
```

These add 17 keys in uz, ru and en (51 rows) and change one existing value: `ui.driver_expenses.trip_status.resolved` is now "Resolved".

## 4. Restart

1. `business_app`, `celery_worker`, `celery_beat`.
2. `telegram_bot`, `staff_bot`.
3. `admin_ui`. It needs the new admin fields and the route `PUT /api/v1/admin/sales/outlets/<id>/pin`.
4. `docker compose exec nginx nginx -t`, then `docker compose exec nginx nginx -s reload`.

## 5. After the deploy

1. **Outlet/address pin drift.** Run this read-only query, then fix each pair it returns with Sales → Outlets → Move pin:

   ```sql
   BEGIN READ ONLY;
   SELECT o.id AS outlet_id, o.name, o.stage, a.id AS address_id, a.user_id,
          o.latitude AS outlet_lat, o.longitude AS outlet_lng, a.latitude AS addr_lat, a.longitude AS addr_lng
   FROM outlets o JOIN addresses a ON a.id = o.address_id
   WHERE (o.latitude IS NULL) <> (a.latitude IS NULL)
      OR (o.latitude IS NOT NULL AND a.latitude IS NOT NULL
          AND (abs(o.latitude - a.latitude) > 0.00001 OR abs(o.longitude - a.longitude) > 0.00001));
   ROLLBACK;
   ```

   Move pin to the address's own point heals a drifted outlet without moving the address.

2. **Try in real Telegram (Q10).** Stop `telegram_bot`, tap "My bottles" and "Language" in the bot, then start it again. The expired taps should open their screens, with no "Error occurred". Do the same with `staff_bot` and its menu. The dispatcher tests cover this, but it was not tried with a real client.

3. **Log wording changed (check any saved Loki searches).**
   - The backend's exception line now reads `Exception in <endpoint> - <message>`, not `…: …`.
   - Some lines now show a length ("N characters") or a masked phone where they showed the text.
   - Hidden values read `[REDACTED]`. The old `***REDACTED***` marker is gone.
   - nginx `/api/` access lines no longer carry the query string.

4. **Old data ages out.**
   - Old Loki lines with personal data age out within 30 days; there is nothing to purge.
   - Flower keeps the task arguments it stored before the deploy, including staff push payloads with addresses, until it rotates them (`--persistent=True`, `max_tasks` default 100k). Optionally clear `flower.db` at deploy, or accept the rotation.

## 6. Native read (13 keys, uz + ru)

All 13 keys are in the seed files above, and each uz/ru line is marked `# NATIVE-READ`:

| Key | Where it shows |
|---|---|
| `ui.users.address_pin_outlet_note` | Users page, the outlet note in the address edit modal and the refusal dialog |
| `ui.users.address_pin_outlet_open` | Users page, "Open outlet" button |
| `ui.users.address_outlet_tag` | Users page, the address card tag |
| `api.admin.addresses.error.pin_outlet` | the refusal message when a Users-page pin edit hits an outlet address |
| `api.admin.outlets.error.address_changed` | Move pin, when the outlet's address changed meanwhile |
| `outlets.move_pin`, `outlets.move_pin_title`, `outlets.move_pin_help`, `outlets.pin_moved` | Outlets page, the Move pin button, dialog and success message |
| `ui.users.place_groups.event.move_place_member_pin` (+ `_detail`, `_detail_first`) | the place card's history, "Address pin moved · ~N m" |
| `ui.driver_expenses.trip_status.resolved` | Driver expenses, the trip status (ru «Урегулирован» is masculine on purpose, to agree with «рейс») |

## 7. Known limits (accepted)

- **Typed text in Sentry.** A customer's typed Telegram text is hidden inside the bot's `Message(...)` data. Elsewhere in the same error report it is hidden only if it is 4+ characters and has a digit; a typed name with no digit can still show in a handler's local variable.
- **Payment-confirmation key.** It is an amount, and it is hidden in Celery and Sentry while that task runs, because its name contains "token". Dedupe and retries are unaffected.
- **Masked phones.** A masked phone written after a `phone=` label is fully hidden in logs. The log sites now write masked phones without a label.
- **Accessory deliveries.** An accessory-only delivery counts as a delivery for the 150 m move origin, because the driver reached the pin. Say if you want water deliveries only.
- **Operators.** Operators cannot open the admin UI (admin and manager only), so the Users-page "Open outlet" button is never shown to someone who cannot use it.
- **Not built (deferred by you).** No `/api/v1/staff/` block on the public hosts.
