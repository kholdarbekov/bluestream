# Zone refusal (2026-12-14): deploy runbook

Plan: `docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md` (owner decisions 1-7 of 2026-12-14, §12 defaults
12-1 and 12-2 built; 12-3 `TrialContactAddress` BUILT after the owner's 2026-12-14 answer "try-out is also allowed
within the tashkent polygon").

No migration. No new beat entry. No new task module (the Celery include list is unchanged). Services to restart:
`business_app`, `celery_worker`, `celery_beat`, `telegram_bot`, `staff_bot`; rebuild `admin_ui`.

Prod runs with BOTH compose files (`scripts/deploy.sh`). Every command below goes through them, so no container loses
its production overrides (admin_ui's memory / CPU limits among them):

```bash
PROD="docker compose -f docker-compose.yml -f docker-compose.production.yml"
```

## 0. What ships

- An order is never placed for an address outside the delivery area (`geo_validation.address_in_delivery_zone`: a
  placed pin inside `TASHKENT_POLYGON`; no pin = outside). Every creator refuses BEFORE writing anything, with a 400
  carrying `error_code = ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE` (bot and web checkout, admin create, Order again, cash
  rescue, staff phone order, sales visit order, subscription create / address change, subscription billing skips the
  day with a customer notice).
- Every address list (`/auth/addresses`, `/addresses`, admin user addresses, staff operator addresses, the 409
  duplicate candidates) publishes `in_delivery_zone`; every picker greys out a `false` row from that field.
- An open order with no delivery whose address the zone refuses (a "zone-held" order) is never confirmed or released
  to drivers; the auto-confirm and release sweeps skip it quietly and post one Slack alert a week per order. The admin
  Orders page shows it with a red tag and lists it under the "Outside delivery zone" toggle.
- No card payment for an out-of-zone order: no link is minted, Pay is refused (`outside_delivery_zone`), the admin's
  "Open payment link" is empty, and Click PREPARE answers -9. A payment whose PREPARE passed before the deploy and
  completes later is RECORDED (payment completed), the order stays Pending and is flagged.
- Reschedule and staff re-dispatch of an out-of-zone order are refused ("change the order's address first").
- Existing delivery rows (held rows released on their day, return-to-pool) keep being offered to drivers.
- The unused Celery task `process_bulk_order_updates` is deleted.
- A try-out is allowed only inside the zone: a try-out address pin outside `TASHKENT_POLYGON` (placed, or the
  geocoder's reading of a pinless line) is refused before anything is written, 400 `TRYOUT_ADDRESS_OUTSIDE_ZONE` (admin
  create / edit / convert, driver bot) or `SALES_TRYOUT_OUTSIDE_ZONE` (sales agent's field try-out). A pinless try-out
  stays allowed (default awaiting owner confirmation). `register_delivery_zone_listeners(TrialContactAddress)` is the
  backstop. A try-out saved before the deploy with an out-of-zone pin stays editable (its own pin re-sent is kept), but
  its Convert is refused until its pin is moved into the zone (Edit).
- `DeliveryService.create_delivery`'s address refusal changes from 422 `DELIVERY_ERROR` to the coded 400
  `VALIDATION_ERROR` (OA2 approve and the store's confirm answer 400 now).

## 1. Before deploy: read-only counts on prod (uses only code already on prod)

```bash
$PROD exec -T business_app python - <<'PY'
from collections import Counter
from business_app import create_app, db
from business_app.models.order import Order
from business_app.models.delivery import Delivery
from business_app.models.subscription import Subscription
from business_app.models.user import UserAddress
from shared.constants import is_within_tashkent
from shared.enums import OrderStatus, PaymentStatus, LIVE_SUBSCRIPTION_STATUSES

def outside(a):
    if a is None or a.latitude is None or a.longitude is None:
        return True
    try:
        return not is_within_tashkent(float(a.latitude), float(a.longitude))
    except (TypeError, ValueError):
        return True

app = create_app()
with app.app_context():
    try:
        open_no_delivery = (Order.query.outerjoin(Delivery, Delivery.order_id == Order.id)
            .filter(Order.status.in_([OrderStatus.PENDING, OrderStatus.CONFIRMED, OrderStatus.PREPARING]),
                    Delivery.id.is_(None)).all())
        held = [o for o in open_no_delivery if outside(o.delivery_address)]
        print("zone-held orders:", Counter(o.status.value for o in held))
        for o in held:
            p = o.payment
            print(" ", o.order_number, o.status.value, o.delivery_date,
                  p.payment_method.value if p else None, p.status.value if p else None,
                  "LINK" if (p and p.payment_link and p.status == PaymentStatus.PENDING) else "")
        subs = Subscription.query.filter(Subscription.status.in_(list(LIVE_SUBSCRIPTION_STATUSES))).all()
        print("live subscriptions outside:", [s.subscription_number for s in subs if outside(s.delivery_address)])
        live_rows = (Delivery.query.join(Order, Order.id == Delivery.order_id)
            .filter(Order.status.in_([OrderStatus.PENDING, OrderStatus.CONFIRMED, OrderStatus.PREPARING,
                                      OrderStatus.OUT_FOR_DELIVERY])).all())
        print("existing delivery rows outside (decision 4, still offered; card payment now refused):",
              [(d.order.order_number, d.status.value,
                d.order.payment.payment_method.value if d.order.payment else None)
               for d in live_rows if outside(d.order.delivery_address)])
        print("saved addresses outside:", sum(1 for a in UserAddress.query.all() if outside(a)))
        from business_app.models.tryout import ProductTryout, TrialContactAddress
        print("try-out addresses with a pin outside:",
              [a.id for a in TrialContactAddress.query.all() if a.latitude is not None and outside(a)])
        print("unconverted try-outs whose snapshot pin is outside (Convert refused until the pin is moved):",
              [t.tryout_number for t in ProductTryout.query.filter(ProductTryout.converted_user_id.is_(None)).all()
               if (t.address_snapshot or {}).get("latitude") is not None
               and outside(type("Pin", (), t.address_snapshot)())])
    finally:
        db.session.rollback()
PY
```

Record the numbers in the deploy notes. The zone-held orders printed here are exactly what the new Orders filter shows.
"LINK" rows are open Click/Payme links minted before the deploy: after deploy Pay is hidden for them and Click PREPARE
answers -9, so the link can no longer take money; a payment whose PREPARE passed before the deploy and completes later
is recorded and flagged. The "live subscriptions outside" list is the admin's to-do (§4).

## 2. Seeds: after pull, BEFORE any restart (staff_bot `/health` answers 503 until its keys exist)

```bash
$PROD exec -T business_app python - < scripts/seed_backend_translations.py
$PROD exec -T business_app python - < scripts/seed_staff_translations.py
$PROD exec -T business_app python - < scripts/seed_web_ui_checkout_translations.py
$PROD exec -T business_app python - < scripts/seed_ui_subscriptions_translations.py
```

Then clear the translation cache:

```bash
$PROD exec -T business_app python - <<'PY'
from business_app import create_app
from business_app.utils.translations import translation_service
with create_app().app_context():
    translation_service.clear_cache()
PY
```

The staff seed adds 2 keys (en / uz / ru) for the try-out zone refusal: `staff.tryout.reenter_address` (the driver's
"Enter another address" button) and `staff.sales.error.tryout_outside_zone` (the sales agent's refusal).

The backend seed adds 13 keys (en / uz / ru): `api.orders.error.address_outside_delivery_zone`,
`api.orders.error.reschedule_outside_delivery_zone`, `api.orders.actions.pay.refusal.outside_delivery_zone`,
`api.subscriptions.skip_reason.outside_delivery_zone`, `telegram.orders.address_outside_delivery_zone`,
`telegram.orders.address_outside_zone_tag`, `cabinet.subs.address.outside_zone`,
`landing.custom_subscription.address.outside_zone`, `ui.orders.zone_hold_tag`, `ui.orders.zone_hold_only`,
`ui.orders.zone_hold_alert`, `ui.orders.reschedule_error.ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE`,
`ui.orders.edit_reason.order_address_outside_delivery_zone`.

## 3. Restart / rebuild

```bash
$PROD restart business_app celery_worker celery_beat telegram_bot staff_bot
$PROD build admin_ui && $PROD up -d --no-deps admin_ui
```

`SLACK_ALERTS_WEBHOOK_URL` must be set on prod for the admin push; without it the flag is the Orders filter only. The
push is deduplicated in Redis (`bs:order:zone_hold_alert:<order id>`, one post a week per order); without Redis nothing
is posted and one warning is logged per skipped order.

## 4. After deploy: checks

- Orders page, "Outside delivery zone" toggle: lists the §1 zone-held orders.
- Loki: `scheduled_order_release … zone_held=` present; no new `Failed to auto-confirm order` / `Failed to release
  scheduled order` tracebacks for those orders.
- One Slack post per zone-held cash or paid Pending order within one auto-confirm tick (none for unpaid Click ones).
- NOT Slack-alerted, act on them from the Orders filter: unpaid Click zone-held orders (the deadline sweep cancels
  them) and undated Confirmed / Preparing orders with no delivery (the release sweep never selects them).
- Subscriptions: no admin push exists for a live subscription at an out-of-zone address. Billing skips each of its
  delivery days with the customer notice, forever, until someone changes its address. The admin MUST act on the §1
  "live subscriptions outside" list at deploy (change the address with the customer, or pause / cancel), and
  afterwards watch Loki for the billing skip line with reason `outside_delivery_zone` (new ones appear only if the
  polygon shrinks, because create / address change now refuse).
- Click: a PREPARE for an out-of-zone order answers -9 (`prepare_refused_not_payable` flow step in the Click logs).

## 5. Rollback

Code only: revert and restart the same services. The seeded keys are harmless to leave. Redis dedupe markers expire
on their own within a week.
