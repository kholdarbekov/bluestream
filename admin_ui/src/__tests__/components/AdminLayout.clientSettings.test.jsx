/**
 * The admin panel's own settings (Settings › System › Admin panel; GET /admin/settings/client) reach the pages:
 * AdminLayout holds the page back until they are in, so a list's first request already uses the saved page size,
 * and the layout's own polls (menu counters, background refresh) follow the saved cadences. When the request fails
 * the page still opens, with today's values (CLIENT_SETTING_FALLBACKS).
 */
import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import AdminLayout from '../../components/layout/AdminLayout';
import DriverExpenses from '../../pages/DriverExpenses';
import driverExpenseService from '../../services/driverExpenseService';
import settingsService from '../../services/settingsService';
import { useRealTimeWithFallback } from '../../hooks/useRealTimeUpdates';

const mockAuth = {
  isAuthenticated: true,
  isLoading: false,
  initialize: vi.fn().mockResolvedValue(undefined),
  hasPermission: vi.fn(() => true),
  getUserRole: vi.fn(() => 'admin'),
  user: { first_name: 'Aziza', last_name: 'Admin', role: 'admin' },
  logout: vi.fn(),
};
vi.mock('../../stores/authStore', () => ({ useAuthStore: () => mockAuth }));
vi.mock('../../hooks/useRealTimeUpdates', () => ({
  useRealTimeWithFallback: vi.fn(() => ({ isConnected: true, connectionType: 'websocket' })),
}));
vi.mock('../../components/common/LanguageSwitcher', () => ({ default: () => <div /> }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, opts) => (typeof opts === 'string' ? opts : opts?.defaultValue) || key }),
}));
vi.mock('../../services/settingsService', () => ({
  __esModule: true,
  default: { client: vi.fn() },
  CLIENT_SETTINGS_QUERY_KEY: ['adminSettings', 'client'],
}));
vi.mock('../../services/adminService', () => ({
  __esModule: true,
  default: {
    getReorderReminderSummary: vi.fn().mockResolvedValue({ counts: { follow_up: 0 } }),
    listSharedPlaceCases: vi.fn().mockResolvedValue({ open_count: 0 }),
  },
}));
vi.mock('../../services/salesService', () => ({
  __esModule: true,
  default: { listOrderApprovals: vi.fn().mockResolvedValue({ pending_count: 0 }) },
  ORDER_APPROVAL_HANDLED_CODES: [],
}));
vi.mock('../../services/salesPayService', () => ({
  __esModule: true,
  default: { getPeriods: vi.fn().mockResolvedValue({ pending_penalty_count: 0 }) },
}));
vi.mock('../../services/vanStockService', () => ({
  __esModule: true,
  default: { cases: { list: vi.fn().mockResolvedValue({ items: [], total: 0 }) } },
}));
vi.mock('../../services/driverExpenseService', () => ({
  __esModule: true,
  default: { list: vi.fn(), get: vi.fn() },
}));
vi.mock('../../services/staffService', () => ({
  __esModule: true,
  default: { getDeliveryPersons: vi.fn().mockResolvedValue({ data: { data: { items: [] } } }) },
}));

const listBody = { items: [], page: 1, per_page: 20, total: 0, pending_count: 0, totals_by_category: [], reason_min_length: 8 };

const renderPage = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/delivery/expenses']}>
        <AdminLayout><DriverExpenses /></AdminLayout>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return queryClient;
};

// The page's own list requests (the menu counter asks for one row: perPage 1).
const pageRequests = () => driverExpenseService.list.mock.calls.map(([args]) => args).filter((args) => args.perPage !== 1);

beforeEach(() => {
  vi.clearAllMocks();
  driverExpenseService.list.mockResolvedValue(listBody);
});

it('opens the page only once the settings are in, at the saved page size and cadences', async () => {
  let answer;
  settingsService.client.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
  const queryClient = renderPage();

  expect(screen.getByTestId('client-settings-loading')).toBeInTheDocument();
  await waitFor(() => expect(driverExpenseService.list).toHaveBeenCalledWith({ status: 'pending', perPage: 1 }));
  expect(pageRequests()).toEqual([]);

  answer({ ADMIN_DEFAULT_PAGE_SIZE: 50, ADMIN_NAV_BADGE_POLL_SECONDS: 120, ADMIN_BACKGROUND_REFRESH_SECONDS: 45 });

  await waitFor(() => expect(pageRequests().length).toBeGreaterThan(0));
  expect(pageRequests().every((args) => args.perPage === 50)).toBe(true);
  expect(screen.queryByTestId('client-settings-loading')).not.toBeInTheDocument();
  const badge = queryClient.getQueryCache().find({ queryKey: ['driverExpenses', 'pendingCount'] });
  expect(badge.options.refetchInterval).toBe(120000);
  expect(useRealTimeWithFallback).toHaveBeenLastCalledWith(expect.objectContaining({ pollingInterval: 45000 }));
});

it("still opens the page with today's values when the settings cannot be read", async () => {
  settingsService.client.mockRejectedValue(new Error('offline'));
  const queryClient = renderPage();

  await waitFor(() => expect(pageRequests().length).toBeGreaterThan(0), { timeout: 4000 });
  expect(pageRequests().every((args) => args.perPage === 20)).toBe(true);
  const badge = queryClient.getQueryCache().find({ queryKey: ['driverExpenses', 'pendingCount'] });
  expect(badge.options.refetchInterval).toBe(60000);
  expect(useRealTimeWithFallback).toHaveBeenLastCalledWith(expect.objectContaining({ pollingInterval: 30000 }));
});
