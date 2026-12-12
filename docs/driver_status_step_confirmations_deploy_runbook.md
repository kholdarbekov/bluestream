# Driver status step confirmations (2026-12-11): deploy runbook

Spec: `docs/superpowers/specs/2026-12-11-driver-status-step-confirmations-design.md`.
Plan: `docs/superpowers/plans/2026-12-11-driver-status-step-confirmations.md`.

No migration, no backend change, no Python dependency change. Service touched: `staff_bot` only.

## 0. What ships

- On the way, Arrived and Delivered (when no cash is due) now ask a question first: "On your way to this customer?",
  "Arrived at the customer?", "Delivered this order?". The keyboard is two full-width rows: ⬅️ Back on top, then
  ✅ Yes ("Yes, on my way" / "Yes, I've arrived" / "Yes, delivered") below. Back returns to the stop and saves nothing.
- Picked up stays one tap. Failed is unchanged. Automatic arrival (location share) is unchanged.
- The at-door cash screen and both bottle-return screens get ⬅️ Back as their top row; it saves nothing and returns the
  driver to the stop. The typed cash-amount and bottle-count prompts keep their existing ❌ Cancel.
- Buttons in old messages keep working (an execute callback without the address suffix behaves as before).
- 6 new translation keys (category `staff_bot`, en / uz / ru): `staff.delivery.confirm_step.{in_transit,arrived,delivered}`
  and `staff.delivery.confirm_yes.{in_transit,arrived,delivered}`.

## 1. Seed translations BEFORE restarting staff_bot

```bash
docker compose exec -T business_app python - < scripts/seed_staff_translations.py
```

Expect 6 new keys × 3 languages = 18 created rows on a fresh DB (the seed counts rows per key and language; more if other unseeded keys are also pending). The staff bot `/health` returns 503 on a missing key, so the seed must land first.

## 2. Deploy

Restart `staff_bot` only:

```bash
docker compose up -d --build staff_bot
```

## 3. Drivers

No driver action is needed: the inline buttons are drawn per screen.

## 4. Post-deploy taps (owner, one test order)

1. 🚗 On the way: question appears; ⬅️ Back returns to the stop with status unchanged; ✅ Yes, on my way saves it.
2. 📍 Arrived: same three checks.
3. ✅ Delivered with no cash due: question appears; Back leaves the status unchanged; Yes, delivered saves it.
4. Delivered with cash due: the cash screen shows ⬅️ Back on top; Back files nothing; the next typed number is not
   taken as a cash amount or bottle count.
5. Bottle-return screen (both shapes): ⬅️ Back on top, files nothing.
6. Picked up: still one tap, no question.
