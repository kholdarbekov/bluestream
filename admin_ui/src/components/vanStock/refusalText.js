import { VAN_STOCK_HANDLED_CODES } from '../../services/vanStockService';
import { apiErrorCode, apiErrorDetails, extractApiErrorMessage } from '../../utils/apiError';
import { STAFF_HOLDS_STOCK_CODES } from '../../utils/vanStockRefusals';

/**
 * The one reader of a van-stock refusal (spec 2026-11-18 §6.27). Admin-only coded errors keep a plain English backend
 * message; the page words them from its own `staff:` copy (category `ui_staff`, scripts/seed_ui_van_stock_translations.py):
 *   - a code that names its reason in `details` reads that reason's key in the code's family below;
 *   - any other code reads `van_stock_error_<code in lower case>`.
 * A code or reason with no seeded row shows the backend's message, which i18next returns as the fallback.
 * Every van-stock page, and the staff pages' STAFF_DRIVER_HOLDS_STOCK refusal, words its refusals here.
 */
// A Map because the code comes off the wire (security/detect-object-injection).
const FAMILIES = new Map([
  ['STOCK_ACTION_BLOCKED', { prefix: 'van_stock_block_', field: 'block_code' }],
  ['STOCK_CASE_DECISION_BLOCKED', { prefix: 'van_stock_case_block_', field: 'block_code' }],
  ['VEHICLE_HOLDS_STOCK', { prefix: 'van_stock_vehicle_block_', field: 'reason' }],
  // The Orders and Delivery pages' Delivered refusal (`VanStockBooking`): `no_driver`, `short` or a `StockNoVanReason`.
  ['STOCK_NOT_ON_BOARD', { prefix: 'van_stock_not_on_board_', field: 'reason' }],
]);
const ERROR_PREFIX = 'van_stock_error_';

const refusalKey = (code, details) => {
  const family = FAMILIES.get(code);
  if (family) {
    const reason = details?.[family.field];
    return reason ? `${family.prefix}${reason}` : null;
  }
  return code ? `${ERROR_PREFIX}${String(code).toLowerCase()}` : null;
};

// The products a refusal names in `details.lines` (`{product_name, needed, on_board}`: what STOCK_NOT_ON_BOARD's van
// lacks), one seeded line each, for a copy that reads `{{lines}}`.
const productLines = (t, lines) => (Array.isArray(lines) ? lines : [])
  .map((line) => t('staff:van_stock_on_board_line', '{{needed}} × {{product}} needed, {{on_board}} on the van', {
    needed: line.needed, product: line.product_name, on_board: line.on_board,
  }))
  .join('; ');

export const vanStockRefusalText = (t, error) => {
  const message = extractApiErrorMessage(error);
  const details = apiErrorDetails(error);
  const key = refusalKey(apiErrorCode(error), details);
  return key ? t(`staff:${key}`, message, { lines: productLines(t, details?.lines) }) : message;
};

// The refusal text of a van-stock write whose failure the page explains itself (the codes api.js leaves untoasted); null
// for any other failure, which the interceptor already toasted once.
export const handledRefusalText = (t, error) => (
  VAN_STOCK_HANDLED_CODES.includes(apiErrorCode(error)) ? vanStockRefusalText(t, error) : null
);

// The staff pages' and the Users page's STAFF_DRIVER_HOLDS_STOCK refusal, worded as above; null for any other failure,
// which the page explains as it always did.
export const holdsStockRefusalText = (t, error) => (
  STAFF_HOLDS_STOCK_CODES.includes(apiErrorCode(error)) ? vanStockRefusalText(t, error) : null
);

// A block code the backend publishes on a row instead of refusing a request (a van's `deactivate_block_code`, a load
// form's `block_code`, a case's `blocked_decisions`): the same family's copy, with the caller's own fallback.
export const vanStockBlockText = (t, errorCode, blockCode, fallback) => {
  const family = FAMILIES.get(errorCode);
  const key = family ? refusalKey(errorCode, { [family.field]: blockCode }) : null;
  return key ? t(`staff:${key}`, fallback) : fallback;
};
