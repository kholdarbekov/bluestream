-- READ-ONLY audit: corporate prepayment ledger rows written by the dead-reserve bugs (fixed 2026-12-07).
--   psql -U postgres -d bluestream_db -f scripts/audit_corporate_dead_reserve_ledger.sql
--
-- Bug 1 (over-charge): an order moved off business_account before delivery had its reserve reversed
--   (`reverse:reserve:<id>`), yet the delivery still CONSUMEd it. Prod example: order 2310, 2026-11-28/29.
-- Bug 2 (double release): such an order, then cancelled, RELEASEd the reversed reserve again, lowering the
--   balance's reserved_units by units that belonged to other orders.
-- Bug 4 (double refund): an edit down of a business_account order returned its units to the contract AND booked the
--   difference as the customer's cash credit (query 5). Prod example: order 2268, 2026-11-26.
-- Bug 3 (under-charge): a business_account order edited before delivery had every reserve released and none
--   re-made (same order_item id), so its delivery consumed nothing.

\echo '--- 1. CONSUMEs of a reserve that was already reversed or released (contract charged for nothing) ---'
SELECT c.id            AS consume_id,
       c.order_id,
       o.order_number,
       o.user_id,
       o.payment_method AS order_method_now,
       c.contract_id,
       c.product_id,
       c.units,
       c.amount,
       c.created_at     AS consumed_at,
       closer.idempotency_key AS closed_by,
       closer.created_at      AS closed_at
FROM corporate_prepayment_ledger c
JOIN orders o ON o.id = c.order_id
JOIN corporate_prepayment_ledger closer
  ON closer.idempotency_key IN ('reverse:reserve:' || split_part(c.idempotency_key, ':', 3),
                                'release:reserve:' || split_part(c.idempotency_key, ':', 3))
WHERE c.event_type = 'consume'
  AND c.idempotency_key LIKE 'consume:reserve:%'
  AND NOT EXISTS (SELECT 1 FROM corporate_prepayment_ledger y
                  WHERE y.idempotency_key = 'reverse:consume:' || c.id)
ORDER BY c.created_at;

\echo '--- 2. RELEASEs of a reserve already reversed (reserved_units lowered twice) ---'
SELECT rel.id AS release_id, rel.order_id, o.order_number, rel.contract_id, rel.balance_id, rel.product_id,
       rel.units, rel.created_at
FROM corporate_prepayment_ledger rel
JOIN orders o ON o.id = rel.order_id
WHERE rel.event_type = 'release'
  AND rel.idempotency_key LIKE 'release:reserve:%'
  AND EXISTS (SELECT 1 FROM corporate_prepayment_ledger x
              WHERE x.idempotency_key = 'reverse:reserve:' || split_part(rel.idempotency_key, ':', 3))
ORDER BY rel.created_at;

\echo '--- 3. Delivered business_account orders whose contract lines consumed less than they delivered ---'
WITH contract_units AS (
    SELECT oi.order_id, SUM(oi.quantity) AS delivered_units
    FROM order_items oi
    WHERE oi.contract_id IS NOT NULL
    GROUP BY oi.order_id
),
consumed AS (
    SELECT c.order_id,
           SUM(c.units) - COALESCE(SUM(rv.units), 0) AS consumed_units
    FROM corporate_prepayment_ledger c
    LEFT JOIN corporate_prepayment_ledger rv ON rv.idempotency_key = 'reverse:consume:' || c.id
    WHERE c.event_type = 'consume'
    GROUP BY c.order_id
)
SELECT o.id AS order_id, o.order_number, o.user_id, o.updated_at,
       cu.delivered_units, COALESCE(cs.consumed_units, 0) AS consumed_units,
       cu.delivered_units - COALESCE(cs.consumed_units, 0) AS shortfall_units
FROM orders o
JOIN contract_units cu ON cu.order_id = o.id
LEFT JOIN consumed cs ON cs.order_id = o.id
WHERE o.status = 'delivered'
  AND o.payment_method = 'business_account'
  AND EXISTS (SELECT 1 FROM corporate_prepayment_ledger r
              WHERE r.order_id = o.id AND r.event_type = 'reserve')
  AND cu.delivered_units <> COALESCE(cs.consumed_units, 0)
ORDER BY o.updated_at;

\echo '--- 4. Balances whose stored reserved_units differ from their open reserves (what a repair would set) ---'
WITH open_reserves AS (
    SELECT r.balance_id, SUM(r.units) AS open_units
    FROM corporate_prepayment_ledger r
    WHERE r.event_type = 'reserve'
      AND NOT EXISTS (SELECT 1 FROM corporate_prepayment_ledger x
                      WHERE x.idempotency_key IN ('consume:reserve:' || r.id,
                                                  'release:reserve:' || r.id,
                                                  'reverse:reserve:' || r.id))
    GROUP BY r.balance_id
)
SELECT b.id AS balance_id, a.contract_id, b.product_id, b.reserved_units AS stored,
       COALESCE(o.open_units, 0) AS from_ledger
FROM corporate_prepayment_balances b
JOIN corporate_prepayment_accounts a ON a.id = b.account_id
LEFT JOIN open_reserves o ON o.balance_id = b.id
WHERE b.reserved_units <> COALESCE(o.open_units, 0)
ORDER BY a.contract_id, b.product_id;

\echo '--- 5. Cash credits booked by an edit down of a business_account order (the contract already got its units back) ---'
SELECT e.id            AS cash_event_id,
       e.order_id,
       o.order_number,
       e.customer_id,
       e.amount,
       e.unapplied_amount,
       e.amount - e.unapplied_amount AS already_spent,
       e.voided_at,
       e.created_at,
       (SELECT string_agg(a.payment_id::text || ':' || a.allocated_amount::text, ', ')
          FROM cash_collection_allocations a
         WHERE a.cash_collection_event_id = e.id AND a.reversed_at IS NULL) AS spent_on_payments
FROM cash_collection_events e
JOIN payments p ON p.id = (e.proof_data::jsonb ->> 'payment_id')::int
LEFT JOIN orders o ON o.id = e.order_id
WHERE e.proof_data::jsonb ->> 'flow' = 'order_edit_refund'
  AND p.payment_method = 'business_account'
ORDER BY e.created_at;
