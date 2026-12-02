import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import AdminLayout from '../../components/layout/AdminLayout';
import vanStockService from '../../services/vanStockService';

const mockAuth = {
  isAuthenticated: true,
  isLoading: false,
  initialize: vi.fn().mockResolvedValue(undefined),
  hasPermission: vi.fn(() => true),
  getUserRole: vi.fn(() => 'manager'),
  user: { first_name: 'Malika', last_name: 'Menejer', role: 'manager' },
  logout: vi.fn(),
};
vi.mock('../../stores/authStore', () => ({ useAuthStore: () => mockAuth }));
vi.mock('../../hooks/useRealTimeUpdates', () => ({
  useRealTimeWithFallback: () => ({ isConnected: true, connectionType: 'websocket' }),
  useRealTimeUpdates: () => ({ isConnected: true }),
  usePollingUpdates: () => ({ isConnected: true }),
  default: () => ({ isConnected: true }),
}));
vi.mock('../../components/common/LanguageSwitcher', () => ({ default: () => <div data-testid="lang-switcher" /> }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, opts) => (typeof opts === 'string' ? opts : opts?.defaultValue) || key }),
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
vi.mock('../../services/driverExpenseService', () => ({
  __esModule: true,
  default: { list: vi.fn().mockResolvedValue({ pending_count: 0 }) },
}));
vi.mock('../../services/vanStockService', () => ({
  __esModule: true,
  default: { cases: { list: vi.fn() } },
}));

const renderLayout = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={['/delivery/reports']}>
      <AdminLayout><div>content</div></AdminLayout>
    </MemoryRouter>
  </QueryClientProvider>,
);

const openDelivery = () => fireEvent.click(screen.getByText('ui.nav.delivery'));
const item = () => document.querySelector('[data-menu-id$="/delivery/van-stock"]');

beforeEach(() => {
  vi.clearAllMocks();
  mockAuth.hasPermission.mockReturnValue(true);
  // `StockCases.page`: `total` counts every case the filter matches, whatever the page size.
  vanStockService.cases.list.mockResolvedValue({ items: [{ id: 1 }], page: 1, per_page: 1, total: 4, charged_total: null });
});

it('shows Van stock under Delivery with the open-case count, beside Bottle Tracking', async () => {
  renderLayout();
  openDelivery();

  await waitFor(() => expect(item()).toHaveTextContent('Van stock 4'));
  expect(mockAuth.hasPermission).toHaveBeenCalledWith('can_manage_van_stock');
  expect(vanStockService.cases.list).toHaveBeenCalledWith({ status: 'open', per_page: 1 });
  const children = [...document.querySelectorAll('[data-menu-id*="/delivery"]')]
    .map((node) => node.getAttribute('data-menu-id').replace(/^.*?(\/delivery[\w/-]*)$/, '$1'));
  expect(children.indexOf('/delivery/van-stock')).toBe(children.indexOf('/delivery/bottles') + 1);
});

it('hides the item and never asks for the count without can_manage_van_stock', async () => {
  mockAuth.hasPermission.mockImplementation((permission) => permission !== 'can_manage_van_stock');
  renderLayout();
  openDelivery();

  await waitFor(() => expect(document.querySelector('[data-menu-id$="/delivery/bottles"]')).toBeTruthy());
  expect(item()).toBeNull();
  expect(vanStockService.cases.list).not.toHaveBeenCalled();
});
