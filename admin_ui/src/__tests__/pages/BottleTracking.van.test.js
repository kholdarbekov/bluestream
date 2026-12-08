/**
 * Bottle tracking's Driver trips list shows each trip's van (spec 2026-11-18 §6.18, §6.23): the session payload's
 * `vehicle` (`vehicle_ref`: `{id, name, plate_number}`, or null for a trip opened with no van), as the Van stock page
 * names a van. The rows are the recorded backend answers (tests/fixtures/trip_lines), whose trips were opened with no
 * van; one row takes the van of the recorded on-van open answer.
 *
 * The admin only force-closes here and is never refused, so no crew close refusal is drawn on this page (preflight
 * F12): that refusal is the driver's, in the staff bot.
 */
import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

import BottleTracking from '../../pages/BottleTracking';
import adminService from '../../services/adminService';

vi.mock('../../services/adminService', async () => {
  const actual = await vi.importActual('../../services/adminService');
  const real = actual.default;
  const names = new Set();
  for (let obj = real; obj && obj !== Object.prototype; obj = Object.getPrototypeOf(obj)) {
    for (const name of Object.getOwnPropertyNames(obj)) {
      if (name !== 'constructor' && typeof real[name] === 'function') names.add(name);
    }
  }
  return { __esModule: true, default: Object.fromEntries([...names].map((name) => [name, vi.fn()])) };
});

// Both call shapes the page uses: `t(key, {defaultValue})` and `t('staff:...', 'English')`.
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, opts) => (typeof opts === 'string' ? opts : (opts && opts.defaultValue) || key),
  }),
}));

const FIXTURES = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../../tests/fixtures/trip_lines');
// eslint-disable-next-line security/detect-non-literal-fs-filename
const fixture = (name) => JSON.parse(fs.readFileSync(path.join(FIXTURES, `${name}.json`), 'utf8')).response;

const createWrapper = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => <MemoryRouter><QueryClientProvider client={queryClient}>{children}</QueryClientProvider></MemoryRouter>;
};

const activeBody = () => document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody');
const dataRows = () => [...activeBody().querySelectorAll('tr.ant-table-row')];
const headerCells = () => [...document.querySelectorAll('.ant-tabs-tabpane-active thead th')].map((th) => th.textContent);

beforeEach(() => {
  vi.clearAllMocks();
  adminService.getBottleDashboard.mockResolvedValue({ data: {} });
  adminService.getBottleBalances.mockResolvedValue({ data: { items: [], total: 0 } });
  adminService.getBottleLedger.mockResolvedValue({ data: { items: [], total: 0 } });
  adminService.getBottleFines.mockResolvedValue({ data: { items: [], total: 0 } });
  adminService.getBottleTransfers.mockResolvedValue({ data: { items: [], total: 0 } });
});

it("shows each trip's van, and a dash for a trip with no van", async () => {
  const page = fixture('admin_sessions_page').items;
  const van = fixture('open_answer_on_van').vehicle;
  expect(van).toEqual({ id: expect.any(Number), name: 'Damas', plate_number: '01A123BC' });
  expect(page.every((trip) => 'vehicle' in trip)).toBe(true); // the field is published on every row
  const items = page.map((trip, index) => (index === 0 ? { ...trip, vehicle: van } : trip));
  adminService.getBottleSessions.mockResolvedValue({ data: { items, total: items.length } });
  const user = userEvent.setup();

  render(<BottleTracking />, { wrapper: createWrapper() });
  await user.click(screen.getByRole('tab', { name: /Driver trips/ }));
  await waitFor(() => expect(dataRows()).toHaveLength(items.length));

  expect(headerCells()).toContain('Van');
  const [onVan, noVan] = dataRows();
  expect(within(onVan).getByText('Damas 01A123BC')).toBeInTheDocument();
  expect(within(noVan).queryByText(/Damas/)).toBeNull();
});
