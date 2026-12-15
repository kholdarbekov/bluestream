/**
 * Settings is an admin's page (spec 2026-12-13 §6-§7): the menu item, the user-dropdown item and the `/settings`
 * route all follow `can_manage_settings`, the flag the backend derives from `manage_settings`.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import App from '../../App';
import AdminLayout from '../../components/layout/AdminLayout';

const mockAuth = {
  isAuthenticated: true,
  isLoading: false,
  initialize: vi.fn().mockResolvedValue(undefined),
  hasPermission: vi.fn(() => true),
  getUserRole: vi.fn(() => 'admin'),
  user: { first_name: 'Ada', last_name: 'Admin', role: 'admin' },
  logout: vi.fn(),
};
vi.mock('../../stores/authStore', () => ({ useAuthStore: () => mockAuth }));
// The admin panel's own settings (GET /admin/settings/client) answer with none saved: today's values.
vi.mock('../../services/settingsService', async (importOriginal) => {
  const actual = await importOriginal();
  return { ...actual, default: { ...actual.default, client: vi.fn().mockResolvedValue({}) } };
});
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
vi.mock('./SettingsPage', () => ({ default: () => <div>settings-page</div> }));
vi.mock('../../pages/Dashboard', () => ({ default: () => <div>dashboard-page</div> }));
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
  default: { cases: { list: vi.fn().mockResolvedValue({ total: 0 }) } },
}));

const LocationProbe = () => <div data-testid="location">{useLocation().pathname}</div>;
const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });

const renderLayout = () => render(
  <QueryClientProvider client={client()}>
    <MemoryRouter initialEntries={['/dashboard']}>
      <AdminLayout><div>content</div></AdminLayout>
      <LocationProbe />
    </MemoryRouter>
  </QueryClientProvider>,
);
const settingsItem = () => document.querySelector('[data-menu-id$="/settings"]');
const grantAllBut = (denied) => mockAuth.hasPermission.mockImplementation((permission) => permission !== denied);

beforeEach(() => {
  vi.clearAllMocks();
  mockAuth.hasPermission.mockReturnValue(true);
});

it('shows Settings in the menu and the user dropdown with can_manage_settings, and the dropdown item navigates', async () => {
  renderLayout();

  expect(settingsItem()).toBeTruthy();
  expect(mockAuth.hasPermission).toHaveBeenCalledWith('can_manage_settings');

  fireEvent.click(screen.getByText(/Ada/));
  fireEvent.click(await screen.findByText('ui.user_menu.settings'));
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/settings'));
});

it('hides both Settings items without can_manage_settings', async () => {
  grantAllBut('can_manage_settings');
  renderLayout();

  expect(settingsItem()).toBeNull();
  fireEvent.click(screen.getByText(/Ada/));
  await screen.findByText('ui.user_menu.logout');
  expect(screen.queryByText('ui.user_menu.settings')).toBeNull();
});

it('guards the /settings route: the page with the permission, the dashboard without it', async () => {
  const { unmount } = render(
    <QueryClientProvider client={client()}>
      <MemoryRouter initialEntries={['/settings']}><App /><LocationProbe /></MemoryRouter>
    </QueryClientProvider>,
  );
  expect(await screen.findByText('settings-page')).toBeInTheDocument();
  unmount();

  grantAllBut('can_manage_settings');
  render(
    <QueryClientProvider client={client()}>
      <MemoryRouter initialEntries={['/settings']}><App /><LocationProbe /></MemoryRouter>
    </QueryClientProvider>,
  );
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/dashboard'));
  expect(screen.queryByText('settings-page')).toBeNull();
});
