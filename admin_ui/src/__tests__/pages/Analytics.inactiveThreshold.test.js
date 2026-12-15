import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

import Analytics from '../../pages/Analytics';
import adminService from '../../services/adminService';
import settingsService from '../../services/settingsService';

// The Inactive customers list starts at the Settings page's ANALYTICS_INACTIVE_CUSTOMER_DAYS (System > Analytics),
// published on GET /admin/settings/client; 30, the setting's default, until that answers.
vi.mock('../../services/adminService');
vi.mock('../../services/salesService');
vi.mock('../../services/settingsService', () => ({
  __esModule: true,
  CLIENT_SETTINGS_QUERY_KEY: ['adminSettings', 'client'],
  default: { client: vi.fn() },
}));
vi.mock('../../stores/authStore', () => ({ useAuthStore: () => ({ hasPermission: () => true }) }));
vi.mock('../../components/charts/LineChart', () => ({ default: function MockLineChart() { return <div />; } }));
vi.mock('../../components/charts/BarChart', () => ({ default: function MockBarChart() { return <div />; } }));
vi.mock('../../components/charts/PieChart', () => ({ default: function MockPieChart() { return <div />; } }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, opts) => (typeof opts === 'string' ? opts : opts?.defaultValue) || key }),
}));

const openInactiveTab = async () => {
  render(
    <MemoryRouter initialEntries={['/analytics']}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Analytics />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  fireEvent.click(await screen.findByRole('tab', { name: 'Inactive Customers' }));
};

const lastDaysSince = () => adminService.getInactiveCustomers.mock.calls.at(-1)[0].days_since;

beforeEach(() => {
  vi.clearAllMocks();
  adminService.getAnalytics.mockResolvedValue({
    total_revenue: 0, total_orders: 0, active_customers: 0, growth_rate: 0,
    revenue_trend: [], order_trend: [], top_products: [], customer_segments: {},
  });
  adminService.getReorderReminderSummary.mockResolvedValue({ counts: {} });
  adminService.getInactiveCustomers.mockResolvedValue({ items: [], meta: { total: 0 } });
});

it('asks for the published inactive-customer period and shows it in the threshold box', async () => {
  settingsService.client.mockResolvedValue({ ANALYTICS_INACTIVE_CUSTOMER_DAYS: 45 });

  await openInactiveTab();

  await waitFor(() => expect(lastDaysSince()).toBe(45));
  expect(screen.getByRole('spinbutton')).toHaveValue('45');
});

it('keeps 30, the setting default, while the settings have not answered', async () => {
  settingsService.client.mockReturnValue(new Promise(() => {}));

  await openInactiveTab();

  await waitFor(() => expect(adminService.getInactiveCustomers).toHaveBeenCalled());
  expect(lastDaysSince()).toBe(30);
});

it("lets the operator's own threshold win over the setting", async () => {
  settingsService.client.mockResolvedValue({ ANALYTICS_INACTIVE_CUSTOMER_DAYS: 45 });
  await openInactiveTab();
  await waitFor(() => expect(lastDaysSince()).toBe(45));

  fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '60' } });

  await waitFor(() => expect(lastDaysSince()).toBe(60));
});
