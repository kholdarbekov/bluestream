/**
 * The one reader of a stock reason's label (spec 2026-11-18 §6.16, §6.19): a receipt or write-off reason the backend
 * publishes (`GET /admin/van-stock` `receipt_reasons` / `write_off_reasons`, the routes' own RECEIPT_REASONS and
 * WRITE_OFF_REASONS) reads `staff:van_stock_reason_<value>` (scripts/seed_ui_van_stock_translations.py), and the value
 * itself when no row exists. The page never lists the reasons itself.
 */
export const stockReasonText = (t, value) => t(`staff:van_stock_reason_${value}`, value);

export default stockReasonText;
