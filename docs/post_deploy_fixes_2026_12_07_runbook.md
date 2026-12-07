# Post-deploy fixes 2026-12-07 — deploy runbook

Four owner decisions taken on 2026-12-07, after the O-batch deploy (5e387ac6), plus the D1 loyalty fix the owner asked for the same day.

## 0. What ships

| # | Change | Who notices |
|---|---|---|
| P1 | The generic "your order is now confirmed / preparing / cancelled" Telegram notice is **switched off**. It never had a template, so it never reached a customer: 0 sent in 30 days, all failing with "Shablon topilmadi". The dispatch, its Celery task `send_order_notification_task`, and the `notify` / `notify_confirmation` flags are removed. Delivery updates, payment receipts, the edit notice, subscription notices and the customer-cancel notice are unchanged. | Nobody. The "Order notification ... not delivered: telegram: Shablon topilmadi" warnings stop. |
| P2 | The nightly KPI check (`monitor_business_kpis`, 23:30 Tashkent) is **fixed**. It had crashed every night since at least 20 Nov ("Decimal * float"). It now compares Tashkent calendar days. When today's orders or revenue are under half of yesterday's, or more than 10% of today's deliveries failed, every active admin and manager gets the "KPI Alert" email. | Admins and managers, from tonight, on a bad day. |
| P3 | A **part-paid cash order** (the driver collected part of it) that is edited to a total at or below what was collected: the surplus goes to the customer's prepaid balance as an edit refund, and the order counts as fully paid. This is the same rule as for fully paid orders. A part-paid cash order that already gave credit back keeps owing its real extra on every later edit; before, that debt could vanish. A booking-time balance reservation on such an order is released when it completes. | Admins editing such orders. The preview shows the credit. |
| P4 | Click's order-number lookup (`status_by_mti`) refuses every request (-12). Each unpaid confirmed Click order used to log 3 WARNINGs every 15 minutes; it now logs at INFO, plus **one WARNING per Tashkent day** ("Click status_by_mti lookup refused today ..."). Payment handling is unchanged. | Log readers. |
| D1 | An office edit that completes a delivered order's payment (for example P3's part-paid cash order edited to or below what was collected) awarded the order's AquaCoins on its total **before** the edit, so the customer's "you earned N" message named the old number and the edit then took the difference back silently. The award now waits for the edit to finish and counts the edited order: one message, the right number. An order that had already earned its AquaCoins is re-quoted on the same amount the award uses (the order total, or the contract-eligible lines), no longer on the subtotal, so an edit no longer claws back the delivery fee's share. The admin preview shows the same figure. | Customers whose order an edit completes; admins reading the Loyalty line of the edit preview. |

## 1. Build and restart

No migration. No translation seeds. Bots unchanged.

```bash
git pull
docker compose build business_app
docker compose up -d --force-recreate business_app celery_worker celery_beat
```

`celery_worker` must restart: the removed task leaves its registry and rate-limit table. Should a `send_order_notification_task` message still be queued at restart, the worker logs one "unregistered task" error and drops it. That is harmless, because the task never delivered anything.

## 2. Checks after deploy (read-only)

- **P1:** Loki shows no new `Shablon topilmadi` from `send_order_notification_task` after the restart.
- **P2:** tonight after 23:30 Tashkent, celery_worker logs `KPI monitoring completed: N alerts generated` and no `Failed to monitor business KPIs`.
- **D1:** after an office edit completes a delivered order's payment, the order's loyalty history has one `earned` row on the edited total and no `adjustment` row from that edit.
  Optional, read-only: how many orders an earlier edit rewarded without an `earned` row (the edit now re-quotes them instead of awarding them again; nothing to correct):

  ```sql
  SELECT count(*) FROM orders o
  WHERE o.loyalty_points_earned > 0
    AND NOT EXISTS (SELECT 1 FROM loyalty_transactions t
                    WHERE t.order_id = o.id AND t.transaction_type = 'earned');
  ```
- **P4:** WARNING lines with step `check_payment_status_by_mti_ambiguous*` stop. At most one `status_by_mti_lookup_failing` WARNING per day.

## 3. Known limits (reported, not changed)

- The KPI failure rate counts only deliveries created today that are still FAILED at 23:30, so the 10% alert rarely fires.
- An admin can still create a template for "order status update" type notifications in the admin UI, but nothing sends that type any more.
- The edit preview names the credit but not a released booking reservation, the same as today's trim on unpaid orders. When the credit pays the customer's other open cash debts first, the preview still says "Prepayment credit X" for the whole amount; paid orders already behave this way.
- On legacy cash payments with no allocation rows, the editing admin is stamped as collector when an edit completes the payment.
- Click's lookup itself stays broken until Click enables it for service 98060. Payments still arrive by Click's callback.

## 4. Rollback

Revert the commit and repeat step 1. There is no data migration to undo. Credits P3 booked stay as ordinary `order_edit_refund` events. AquaCoins D1 awarded or re-quoted stay as ordinary loyalty rows.
