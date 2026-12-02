import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
  getCookie: vi.fn(),
}));

import api from '../../services/api';
import vanStockService, { VAN_STOCK_HANDLED_CODES } from '../../services/vanStockService';

// The Van stock page's HTTP contract: every path is a route of business_app/api/admin_van_stock.py (mounted at
// /api/v1/admin) and every body the pydantic model that route reads (business_app/serializers/van_stock_serializers.py,
// extra="forbid"). The page tests mock this module whole, so a renamed path or body key is caught here or nowhere.
const HANDLED = { handledErrorCodes: VAN_STOCK_HANDLED_CODES };
const envelope = (data) => ({ data: { success: true, data } });

describe('vanStockService', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockResolvedValue(envelope({ read: true }));
    api.post.mockResolvedValue(envelope({ written: true }));
    api.put.mockResolvedValue(envelope({ written: true }));
  });

  it('names the refusals the van-stock pages explain themselves through vanStockRefusalText', () => {
    expect(VAN_STOCK_HANDLED_CODES).toEqual(expect.arrayContaining([
      'STOCK_ACTION_BLOCKED', 'STOCK_CASE_DECISION_BLOCKED', 'STOCK_CASE_SELF_DECISION', 'VEHICLE_HOLDS_STOCK',
      'VEHICLE_NAME_TAKEN', 'VEHICLE_PLATE_TAKEN', 'VEHICLE_NOT_FOUND',
    ]));
  });

  it.each([
    ['overview', () => vanStockService.overview(), '/admin/van-stock', undefined],
    ['vehicles.list', () => vanStockService.vehicles.list(), '/admin/vehicles', undefined],
    ['movements', () => vanStockService.movements({ product_id: 1, type: 'load', page: 2 }), '/admin/van-stock/movements', { params: { product_id: 1, type: 'load', page: 2 } }],
    ['counts.new for a van', () => vanStockService.counts.new(3), '/admin/van-stock/counts/new', { params: { vehicle_id: 3, recount_of_id: undefined } }],
    ['counts.new for the warehouse', () => vanStockService.counts.new(null), '/admin/van-stock/counts/new', { params: { vehicle_id: undefined, recount_of_id: undefined } }],
    ['counts.new for a recount', () => vanStockService.counts.new(3, 9), '/admin/van-stock/counts/new', { params: { vehicle_id: 3, recount_of_id: 9 } }],
    ['counts.list', () => vanStockService.counts.list({ place: 'warehouse' }), '/admin/van-stock/counts', { params: { place: 'warehouse' } }],
    ['counts.list by id', () => vanStockService.counts.list({ id: '9' }), '/admin/van-stock/counts', { params: { id: '9' } }],
    ['handovers', () => vanStockService.handovers({ vehicle_id: 3 }), '/admin/van-stock/handovers', { params: { vehicle_id: 3 } }],
    ['loadForm', () => vanStockService.loadForm(3, 9), '/admin/van-stock/vehicles/3/load-form', { params: { count_id: 9 } }],
    ['cases.list', () => vanStockService.cases.list({ status: 'open', per_page: 1 }), '/admin/van-stock/cases', { params: { status: 'open', per_page: 1 } }],
    ['transfers', () => vanStockService.transfers({ status: 'pending' }), '/admin/van-stock/transfers', { params: { status: 'pending' } }],
  ])('%s reads its route and answers the envelope data', async (_name, call, url, config) => {
    const out = await call();

    if (config === undefined) {
      expect(api.get).toHaveBeenCalledWith(url);
    } else {
      expect(api.get).toHaveBeenCalledWith(url, config);
    }
    expect(out).toEqual({ read: true });
  });

  it.each([
    ['vehicles.create', () => vanStockService.vehicles.create({ name: 'Damas', plate_number: '01A123BC' }), 'post', '/admin/vehicles', { name: 'Damas', plate_number: '01A123BC' }],
    ['vehicles.update', () => vanStockService.vehicles.update(3, { name: 'Damas 2', plate_number: null }), 'put', '/admin/vehicles/3', { name: 'Damas 2', plate_number: null }],
    ['vehicles.deactivate', () => vanStockService.vehicles.deactivate(3), 'post', '/admin/vehicles/3/deactivate', {}],
    ['counts.submit', () => vanStockService.counts.submit({ vehicle_id: null, lines: [{ product_id: 1, counted: 4 }] }), 'post', '/admin/van-stock/counts', { vehicle_id: null, lines: [{ product_id: 1, counted: 4 }] }],
    ['load', () => vanStockService.load(3, { count_id: 9, lines: [{ product_id: 1, quantity: 2 }] }), 'post', '/admin/van-stock/vehicles/3/loads', { count_id: 9, lines: [{ product_id: 1, quantity: 2 }] }],
    ['takeBack', () => vanStockService.takeBack(3, { lines: [{ product_id: 1, quantity: 1 }] }), 'post', '/admin/van-stock/vehicles/3/returns', { lines: [{ product_id: 1, quantity: 1 }] }],
    ['receipt', () => vanStockService.receipt({ product_id: 1, quantity: 5, reason: 'supplier' }), 'post', '/admin/van-stock/receipts', { product_id: 1, quantity: 5, reason: 'supplier' }],
    ['writeOff', () => vanStockService.writeOff({ product_id: 1, quantity: 1, reason: 'damaged' }), 'post', '/admin/van-stock/write-offs', { product_id: 1, quantity: 1, reason: 'damaged' }],
    ['cases.decide', () => vanStockService.cases.decide(7, { decision: 'write_off', note: 'Broken', reason: 'damaged' }), 'post', '/admin/van-stock/cases/7/decide', { decision: 'write_off', note: 'Broken', reason: 'damaged' }],
  ])('%s writes its route with the codes the page explains itself', async (_name, call, method, url, body) => {
    const out = await call();

    expect(api[method]).toHaveBeenCalledWith(url, body, HANDLED);
    expect(out).toEqual({ written: true });
  });
});
