# Driver debt line, quiet pushes, location nudge (2026-12-11): deploy runbook

Spec: `docs/superpowers/specs/2026-12-11-driver-debt-quiet-pushes-location-nudge-design.md`.
Plan: `docs/superpowers/plans/2026-12-11-driver-debt-quiet-pushes-location-nudge.md`.

No migration, no Python dependency change. Services touched: `business_app`, `celery_worker`, `staff_bot`.

## 0. What ships

- The driver's route card shows a 📒 "Previous debt" line for a known debtor, equal to what 💸 Collect asks for.
- The backend no longer sends the assigned, reassigned, unassigned and route-change messages, and nothing it sends
  to a driver makes a sound. An admin assign or reassign refreshes the route card silently.
- The driver who LOSES a stop (admin reassign, dispatch move, pool return, reschedule) gets a push that names it, as an
  order cancel's does: if that stop's detail, status or at-door cash screen is open, it gives way to the route card and
  the stop's at-door flow is cleared. The driver who gains a stop sees it on the card at his next tap if a screen is open.
- The old bot handlers for those messages and the "next stop changed" alert are removed; their translations are retired.
- `GET /api/v1/staff/delivery/me/location-nudge` tells the bot whether a driver is due a location reminder and the
  interval (one copy of the number).
- Drivers get a permanent 📍 "My location" button. On navigation taps (/start, main menu, hub screens, route card
  refresh or "all stops") an idle on-shift driver with a stale fix gets one silent reminder: never two at once in the
  chat, 20 -> 40 -> 80 minute back-off, short confirmation when they share.

## 1. Seed translations BEFORE restarting staff_bot

```bash
docker compose exec -T business_app python - < scripts/seed_staff_translations.py
```

The staff bot `/health` returns 503 on a missing key, so the seed must land first. The seed also deletes the retired
keys (`RETIRED_KEYS`).

## 2. Deploy

Deploy `business_app`, `celery_worker` and `staff_bot` together (the bot needs the new endpoint and the backend must
stop sending the old messages in the same window). No migration.

The Celery tasks `staff.notify_order_assigned`, `staff.notify_order_reassigned`, `staff.notify_order_unassigned` and
`business_app.tasks.notification_tasks.notify_driver_assignment_task` no longer exist. Any message still queued under those names when the new worker
starts logs one `Received unregistered task` error and is dropped — that is the intended outcome (the message is
retired). To avoid the noise, deploy when the queue is idle (check with
`docker compose exec celery_worker celery -A business_app.tasks.celery_app inspect reserved`).

## 3. Optional env

`DRIVER_LOCATION_NUDGE_SECONDS` (default 1200, base interval of the nudge; back-off doubles it). Change it on the admin Settings page (Delivery > Driver location); `.env` only sets the default.

## 4. Drivers

Each driver must tap /start or /menu once to receive the new reply keyboard with 📍.

## 5. Post-deploy checks

1. An admin assigns or reassigns an order: the driver gets no message, and the route card redraws. With the losing
   driver on that stop's detail screen, the screen is replaced by the route card without the stop.
2. A driver card for a known debtor shows 📒 equal to the amount 💸 Collect asks for
   (`customer_prior_debt_amount` vs `/staff/customers/<id>/cod-statement` `collectible_now`).
3. An idle on-shift driver with a stale fix gets one silent nudge on a menu tap; sharing location gets the short
   "Location received" confirmation; the next nudge comes after a longer gap.
