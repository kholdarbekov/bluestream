/**
 * The dispatch row's van shortfall (spec 2026-11-18 §6.14): a stop whose driver's van lacks free units of one of its
 * accessories shows the published `van_shortfall` ("🚚 Kerak: 1 × Qo'l nasosi · bo'sh: 0"), from
 * `GET /admin/dispatch/snapshot`. Informational only: it never hides or changes a button. The page computes nothing; it
 * prints each published line.
 *
 * Only the axios instance (services/api) is mocked; the copy is the van-stock seed's Uzbek row
 * (scripts/seed_ui_van_stock_translations.py), as an Uzbek-speaking admin reads it.
 */
import { render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import dayjs from 'dayjs';

import api from '../services/api';
import Dispatch from './Dispatch';

vi.mock('../components/OperationsMap', () => ({ default: () => <div data-testid="ops-map" /> }));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));
vi.mock('../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
// `staff:` keys read the seed's Uzbek rows (the second block of the seed); every other key its English fallback.
vi.mock('react-i18next', async () => {
  const fs = await import('node:fs');
  const path = await import('node:path');
  const { fileURLToPath } = await import('node:url');
  const seed = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../scripts/seed_ui_van_stock_translations.py');
  const seen = {};
  const uzbek = {};
  for (const [, key, value] of fs.readFileSync(seed, 'utf8').matchAll(/"(van_stock_[a-z0-9_]+)": "((?:[^"\\]|\\.)*)"/g)) {
    seen[key] = (seen[key] || 0) + 1;
    if (seen[key] === 2) uzbek[key] = value.replace(/\\(.)/g, '$1'); // en, uz, ru: the uz row is the second
  }
  const t = (key, fallback, options) => {
    const seeded = key.startsWith('staff:') ? uzbek[key.slice('staff:'.length)] : undefined;
    const text = seeded ?? (typeof fallback === 'string' ? fallback : fallback?.defaultValue ?? key);
    const values = (typeof fallback === 'object' ? fallback : options) || {};
    return text.replace(/\{\{(\w+)\}\}/g, (_, token) => (values[token] !== undefined ? String(values[token]) : `{{${token}}}`));
  };
  return { useTranslation: () => ({ t }) };
});

const stop = (deliveryId, orderNumber, vanShortfall) => ({
  delivery_id: deliveryId,
  order_id: deliveryId * 10,
  order_number: orderNumber,
  position: 0,
  pinned: false,
  lat: 41.3,
  lng: 69.2,
  address_label: 'Chilonzor',
  customer_name: 'Ann',
  delivery_status: 'assigned',
  items_summary: [],
  van_shortfall: vanShortfall,
});

// DispatchService.get_snapshot: route stops carry `van_shortfall` ([{product_id, product_name, needed, free}]).
const SNAPSHOT = {
  date: dayjs().format('YYYY-MM-DD'),
  orders: [],
  unmapped: [],
  pool: [],
  drivers: [
    { driver_id: 5, full_name: 'Ali', lat: 41.3, lng: 69.2, location_status: 'fresh', active_count: 2, phone: '' },
    { driver_id: 6, full_name: 'Vali', lat: 41.3, lng: 69.2, location_status: 'fresh', active_count: 0, phone: '' },
  ],
  routes: [{
    route_id: 1,
    driver_id: 5,
    manual_override: false,
    total_distance_km: 4.1,
    estimated_duration_minutes: 12,
    stops: [
      stop(11, 'A-1', [{ product_id: 9, product_name: "Qo'l nasosi", needed: 1, free: 0 }]),
      { ...stop(22, 'A-2', []), position: 1 },
    ],
  }],
};

const renderPage = () => {
  api.get.mockImplementation(async (url) => {
    if (url === '/admin/dispatch/snapshot') return { data: { success: true, data: SNAPSHOT } };
    if (url.startsWith('/admin/dispatch/routes/')) return { data: { success: true, data: { geometry: null, approximate: false } } };
    throw new Error(`unexpected GET ${url}`);
  });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><Dispatch /></MemoryRouter>
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  vi.clearAllMocks();
});

describe('Dispatch row: van shortfall', () => {
  it("shows the published shortfall on the stop's row, from the snapshot", async () => {
    renderPage();
    const row = await screen.findByTestId('stop-row-11');

    expect(within(row).getByText("🚚 Kerak: 1 × Qo'l nasosi · bo'sh: 0")).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/admin/dispatch/snapshot', { params: { date: dayjs().format('YYYY-MM-DD') } });
  });

  it('a stop with an empty shortfall shows nothing', async () => {
    renderPage();
    const row = await screen.findByTestId('stop-row-22');

    expect(within(row).queryByText(/🚚/)).toBeNull();
  });

  it('is informational only: the short stop keeps every button, enabled as on any other stop', async () => {
    renderPage();
    await screen.findByTestId('stop-row-11');

    const buttons = (id) => [...screen.getByTestId(`stop-actions-${id}`).querySelectorAll('button')];
    await waitFor(() => expect(buttons(11)).toHaveLength(buttons(22).length));
    // Move and Pool are offered on the short stop as on the covered one (Up is the first row's only disabled one).
    expect(screen.getByTestId('stop-move-11')).toBeEnabled();
    expect(screen.getByTestId('stop-pool-11')).toBeEnabled();
    expect(screen.getByTestId('stop-pin-11')).toBeEnabled();
    expect(screen.getByTestId('stop-down-11')).toBeEnabled();
  });
});
