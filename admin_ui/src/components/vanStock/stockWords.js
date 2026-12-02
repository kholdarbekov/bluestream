/**
 * The one reader of a van-stock value's label (spec 2026-11-18 §6.16, §6.17, §6.27): a case's kind, decision and
 * status, a movement's type and places, a transfer's status. Each family reads `staff:<prefix><value>`
 * (scripts/seed_ui_van_stock_translations.py) and shows the value itself when no row exists.
 *
 * The values are the backend's enums (shared/enums.py `StockCaseKind`, `StockCaseDecision`, `StockCaseStatus`,
 * `StockMovementType`, `StockPlace`, `StockTransferStatus`); the filter lists below name them for the routes' query
 * names, in the enum's order. tests/unit/test_van_stock_ui_translation_seed.py pins every list and every family's
 * rows to its enum, so a new value cannot ship unworded or unfilterable.
 */
export const STOCK_WORD_FAMILIES = new Map([
  ['caseKind', 'van_stock_case_kind_'],
  ['decision', 'van_stock_decision_'],
  ['caseStatus', 'van_stock_case_status_'],
  ['movement', 'van_stock_movement_'],
  ['place', 'van_stock_place_'],
  ['transferStatus', 'van_stock_transfer_status_'],
]);

export const CASE_KINDS = [
  'van_short', 'van_over', 'load_disputed', 'delivered_unrecorded', 'transfer_short', 'transfer_over', 'warehouse_short',
  'warehouse_over',
];
export const CASE_DECISIONS = [
  'found', 'counting_error', 'charge', 'write_off', 'load_not_recorded', 'not_company_stock', 'recorded_right',
  'corrected', 'back_to_sender', 'receiver_has_them', 'superseded',
];
export const CASE_STATUSES = ['open', 'decided', 'superseded'];
export const MOVEMENT_TYPES = [
  'receipt', 'found', 'load', 'return', 'delivery', 'to_case', 'from_case', 'write_off', 'correction', 'transfer_send',
  'transfer_receive', 'transfer_return',
];
export const TRANSFER_STATUSES = ['pending', 'received', 'different', 'rejected', 'cancelled'];

export const stockWord = (t, family, value) => (value ? t(`staff:${STOCK_WORD_FAMILIES.get(family)}${value}`, value) : '');

// A filter's options over one family.
export const stockWordOptions = (t, family, values) => values.map((value) => ({ value, label: stockWord(t, family, value) }));

export default stockWord;
