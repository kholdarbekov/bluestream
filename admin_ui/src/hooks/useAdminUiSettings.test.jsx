/**
 * The admin panel's own settings (hooks/useAdminUiSettings.js): the saved value from GET /admin/settings/client, in
 * the unit the caller needs, else today's value (CLIENT_SETTING_FALLBACKS).
 */
import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import settingsService from '../services/settingsService';
import { useCustomerMapThresholds, usePageSize, usePollInterval } from './useAdminUiSettings';
import { CLIENT_SETTING_FALLBACKS } from '../utils/constants';

vi.mock('../services/settingsService', () => ({
  __esModule: true,
  default: { client: vi.fn() },
  CLIENT_SETTINGS_QUERY_KEY: ['adminSettings', 'client'],
}));

const Probe = () => {
  const { t1, t2 } = useCustomerMapThresholds();
  return (
    <div data-testid="probe">
      {[usePageSize(), usePollInterval('ADMIN_SUPPORT_THREAD_POLL_SECONDS'), t1, t2].join(' ')}
    </div>
  );
};

const renderProbe = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <Probe />
  </QueryClientProvider>,
);

it('reads the saved values, poll cadences in milliseconds', async () => {
  settingsService.client.mockResolvedValue({
    ADMIN_DEFAULT_PAGE_SIZE: 50, ADMIN_SUPPORT_THREAD_POLL_SECONDS: 5,
    ADMIN_CUSTOMER_MAP_GREEN_DAYS: 45, ADMIN_CUSTOMER_MAP_RED_DAYS: 90,
  });
  renderProbe();

  await waitFor(() => expect(screen.getByTestId('probe')).toHaveTextContent('50 5000 45 90'));
});

it("falls back to today's values", async () => {
  settingsService.client.mockResolvedValue({});
  renderProbe();

  expect(screen.getByTestId('probe')).toHaveTextContent('20 8000 14 30');
  await waitFor(() => expect(settingsService.client).toHaveBeenCalled());
  expect(screen.getByTestId('probe')).toHaveTextContent('20 8000 14 30');
  expect(CLIENT_SETTING_FALLBACKS.ADMIN_SUPPORT_THREAD_POLL_SECONDS).toBe(8);
});
