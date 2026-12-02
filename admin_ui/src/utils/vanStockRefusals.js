/**
 * The van-stock refusals that reach pages other than the Van stock page (spec 2026-11-18 §6.14, §6.22). Each page
 * words them through `vanStockRefusalText` (components/vanStock/refusalText.js) and names them in its request's
 * `handledErrorCodes`, so api.js does not toast the backend's English sentence as well: one refusal, one message.
 * The Van stock page's own routes name theirs in `VAN_STOCK_HANDLED_CODES` (services/vanStockService.js), which leaves
 * these out on purpose; tests/unit/test_van_stock_ui_translation_seed.py checks every seeded code is handled in one
 * of the two places.
 */

// A driver who still has van stock business cannot be deactivated or lose the driver role: the admin staff routes
// (driver profile, operator, roles) and the user-status route answer 409 STAFF_DRIVER_HOLDS_STOCK.
export const STAFF_HOLDS_STOCK_CODES = ['STAFF_DRIVER_HOLDS_STOCK'];

// A move to Delivered on the Orders page or the Delivery page: STOCK_NOT_ON_BOARD (the van does not hold the order's
// accessories; `details.can_override` says whether "Mark delivered anyway" is offered), and that override's own
// refusals, 403 STOCK_OVERRIDE_FORBIDDEN and 409 STOCK_ACTION_BLOCKED (`self_record`).
export const DELIVERED_REFUSAL_CODES = ['STOCK_NOT_ON_BOARD', 'STOCK_OVERRIDE_FORBIDDEN', 'STOCK_ACTION_BLOCKED'];
