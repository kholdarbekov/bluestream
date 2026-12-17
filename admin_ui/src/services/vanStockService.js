import api from './api';

/**
 * Van stock (spec 2026-11-18 §6.12-§6.19, §6.23): the Van stock page's calls, one per route of
 * business_app/api/admin_van_stock.py. Reads take the backend's own snake_case query names; writes send the body the
 * route's pydantic model reads. Every call answers `response.data.data`.
 */
const unwrap = (response) => response?.data?.data;

// The refusals a van-stock page explains itself, in the admin's language, through `vanStockRefusalText`
// (components/vanStock/refusalText.js), so api.js does not toast them as well. Every write here names them; a caller
// of a write shows the helper's text for its refusal. Every seeded `van_stock_error_<code>` an admin_van_stock route
// raises is here (tests/unit/test_van_stock_ui_translation_seed.py).
export const VAN_STOCK_HANDLED_CODES = [
  'STOCK_ACTION_BLOCKED',
  'STOCK_CASE_DECISION_BLOCKED',
  'STOCK_CASE_SELF_DECISION',
  'VEHICLE_HOLDS_STOCK',
  'VEHICLE_NAME_TAKEN',
  'VEHICLE_PLATE_TAKEN',
  'VEHICLE_NOT_FOUND',
  'STOCK_PRODUCT_NOT_ACCESSORY',
  'STOCK_PRODUCT_NOT_FOUND',
  'STOCK_CASE_NOT_FOUND',
  'STOCK_CHARGE_EVIDENCE_REQUIRED',
  'STOCK_ANSWER_STALE',
  'STOCK_TRANSFER_NOT_FOUND',
  'STOCK_COUNT_NOT_FOUND',
];
const WRITE = { handledErrorCodes: VAN_STOCK_HANDLED_CODES };

const read = async (url, params) => unwrap(await (params === undefined ? api.get(url) : api.get(url, { params })));
const post = async (url, body) => unwrap(await api.post(url, body, WRITE));
const put = async (url, body) => unwrap(await api.put(url, body, WRITE));

const vanStockService = {
  // `{products, warehouse: {last_count}, vans, open_cases_count}`.
  overview: () => read('/admin/van-stock'),

  vehicles: {
    // `{items: [{id, name, plate_number, is_active, deactivate_block_code}]}`.
    list: () => read('/admin/vehicles'),
    create: (body) => post('/admin/vehicles', body),
    update: (vehicleId, body) => put(`/admin/vehicles/${vehicleId}`, body),
    deactivate: (vehicleId) => post(`/admin/vehicles/${vehicleId}/deactivate`, {}),
  },

  // `{items, page, per_page, total}`, by `product_id`, `vehicle_id`, `driver_id`, `type`, `start_date`, `end_date`.
  movements: (params) => read('/admin/van-stock/movements', params),

  counts: {
    // The blind Count screen of a van, or of the warehouse (no van); `recountOfId` makes it the recount of that count.
    // `list({id})` is one count, or none (the `?count=<id>` deep link). Each row publishes `matched`.
    new: (vehicleId, recountOfId) => read('/admin/van-stock/counts/new', {
      vehicle_id: vehicleId ?? undefined, recount_of_id: recountOfId ?? undefined,
    }),
    submit: (body) => post('/admin/van-stock/counts', body),
    list: (params) => read('/admin/van-stock/counts', params),
    // The office stops waiting for the driver's answer (a row's `can_close_answer`).
    closeAnswer: (countId, reason) => post(`/admin/van-stock/counts/${countId}/close-answer`, { reason }),
  },

  // `{items, page, per_page, total}`, by `vehicle_id`.
  handovers: (params) => read('/admin/van-stock/handovers', params),

  loadForm: (vehicleId, countId) => read(`/admin/van-stock/vehicles/${vehicleId}/load-form`, { count_id: countId }),
  load: (vehicleId, body) => post(`/admin/van-stock/vehicles/${vehicleId}/loads`, body),
  takeBack: (vehicleId, body) => post(`/admin/van-stock/vehicles/${vehicleId}/returns`, body),

  receipt: (body) => post('/admin/van-stock/receipts', body),
  writeOff: (body) => post('/admin/van-stock/write-offs', body),

  cases: {
    // `{items, page, per_page, total, charged_total}`; each row carries its `case_rules` for the caller. `list({id})` is
    // one case, or none (the `?case=<id>` deep link).
    list: (params) => read('/admin/van-stock/cases', params),
    // `StockCaseDecide`: `{decision, note, reason?, quantity?, witness_note?}`.
    decide: (caseId, body) => post(`/admin/van-stock/cases/${caseId}/decide`, body),
  },

  // `{items, page, per_page, total}`, by `status`; `transfers({id})` is one transfer, or none (`?transfer=<id>`).
  transfers: (params) => read('/admin/van-stock/transfers', params),
  // The office cancels a pending transfer: its units go back to the sending van.
  cancelTransfer: (transferId, reason) => post(`/admin/van-stock/transfers/${transferId}/cancel`, { reason }),
};

export default vanStockService;
