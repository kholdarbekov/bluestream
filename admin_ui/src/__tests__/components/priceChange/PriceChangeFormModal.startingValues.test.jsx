import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import PriceChangeFormModal, {
  DEFAULT_COURTESY_DAYS,
  DEFAULT_REMINDER_LEAD_DAYS,
} from '../../../components/priceChange/PriceChangeFormModal';
import adminService from '../../../services/adminService';
import settingsService from '../../../services/settingsService';

// A new price change starts with the Settings page's PRICE_CHANGE_DEFAULT_REMINDER_LEAD_DAYS and
// PRICE_CHANGE_DEFAULT_COURTESY_DAYS (group Orders), published on GET /admin/settings/client; 7 and 14, the settings'
// defaults, until that answers or when it fails. An existing change always shows its own numbers.
vi.mock('../../../services/adminService', () => ({
  __esModule: true,
  default: { getProducts: vi.fn(), createPriceChange: vi.fn(), updatePriceChange: vi.fn() },
}));

vi.mock('../../../services/settingsService', () => ({
  __esModule: true,
  CLIENT_SETTINGS_QUERY_KEY: ['adminSettings', 'client'],
  default: { client: vi.fn() },
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallback) => String(typeof fallback === 'string' ? fallback : key),
  }),
}));

const renderModal = (priceChange = null) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PriceChangeFormModal open priceChange={priceChange} onClose={() => {}} />
  </QueryClientProvider>,
);

const fillAndSave = async (dialog) => {
  const user = userEvent.setup();
  await user.type(within(dialog).getByLabelText('Announcement date'), '2027-01-04{enter}');
  await user.type(within(dialog).getByLabelText('New prices from'), '2027-02-01{enter}');
  await user.click(within(dialog).getByRole('combobox', { name: 'Product' }));
  await user.click(await screen.findByTitle('Water 18.9 L — 18,000 UZS'));
  await user.type(within(dialog).getByLabelText('New price'), '20000');
  await user.click(within(dialog).getByRole('button', { name: 'Save' }));
};

const sentLengths = (mockFn) => {
  const payload = mockFn.mock.calls.at(-1).at(-1);
  return [payload.reminder_lead_days, payload.courtesy_days];
};

beforeEach(() => {
  vi.clearAllMocks();
  adminService.getProducts.mockResolvedValue({
    data: { items: [{ id: 3, name: 'Water 18.9 L', catalogue_unit_price: 18000, min_order_quantity: 2 }] },
  });
  adminService.createPriceChange.mockResolvedValue({ data: {} });
  adminService.updatePriceChange.mockResolvedValue({ data: {} });
});

describe('the price change form starts at the saved lengths', () => {
  it('a new change starts at the published settings and sends them', async () => {
    settingsService.client.mockResolvedValue({
      PRICE_CHANGE_DEFAULT_REMINDER_LEAD_DAYS: 5,
      PRICE_CHANGE_DEFAULT_COURTESY_DAYS: 21,
    });
    renderModal();

    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(within(dialog).getByLabelText('Reminder days before the change')).toHaveValue('5'));
    expect(within(dialog).getByLabelText('Old-price days after the change')).toHaveValue('21');

    await fillAndSave(dialog);
    await waitFor(() => expect(adminService.createPriceChange).toHaveBeenCalledTimes(1));
    expect(sentLengths(adminService.createPriceChange)).toEqual([5, 21]);
  });

  it('falls back to 7 and 14 when the settings do not answer', async () => {
    settingsService.client.mockRejectedValue(new Error('offline'));
    renderModal();

    const dialog = await screen.findByRole('dialog');
    expect([DEFAULT_REMINDER_LEAD_DAYS, DEFAULT_COURTESY_DAYS]).toEqual([7, 14]);
    expect(within(dialog).getByLabelText('Reminder days before the change')).toHaveValue('7');
    expect(within(dialog).getByLabelText('Old-price days after the change')).toHaveValue('14');

    await fillAndSave(dialog);
    await waitFor(() => expect(adminService.createPriceChange).toHaveBeenCalledTimes(1));
    expect(sentLengths(adminService.createPriceChange)).toEqual([7, 14]);
  });

  it('an existing change keeps its own numbers whatever the settings say', async () => {
    settingsService.client.mockResolvedValue({
      PRICE_CHANGE_DEFAULT_REMINDER_LEAD_DAYS: 5,
      PRICE_CHANGE_DEFAULT_COURTESY_DAYS: 21,
    });
    renderModal({
      id: 9,
      announce_on: '2027-01-04',
      change_on: '2027-02-01',
      reminder_lead_days: 3,
      courtesy_days: 10,
      items: [{ product_id: 3, product_name: 'Water 18.9 L', new_price: 20000, courtesy_cap: 2 }],
    });

    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(settingsService.client).toHaveBeenCalled());
    expect(within(dialog).getByLabelText('Reminder days before the change')).toHaveValue('3');
    expect(within(dialog).getByLabelText('Old-price days after the change')).toHaveValue('10');

    await userEvent.setup().click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(adminService.updatePriceChange).toHaveBeenCalledTimes(1));
    expect(sentLengths(adminService.updatePriceChange)).toEqual([3, 10]);
  });
});
