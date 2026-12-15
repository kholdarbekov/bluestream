import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import PriceChangeFormModal from '../../../components/priceChange/PriceChangeFormModal';
import adminService from '../../../services/adminService';

vi.mock('../../../services/adminService', () => ({
  __esModule: true,
  default: { getProducts: vi.fn(), createPriceChange: vi.fn(), updatePriceChange: vi.fn() },
}));

// The form's starting lengths come from GET /admin/settings/client (useClientSettings); not under test here.
vi.mock('../../../services/settingsService', () => ({
  __esModule: true,
  CLIENT_SETTINGS_QUERY_KEY: ['adminSettings', 'client'],
  default: { client: vi.fn().mockResolvedValue({}) },
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallback) => String(typeof fallback === 'string' ? fallback : key),
  }),
}));

const NOT_ELIGIBLE_COPY = 'This product is not water, so its price cannot be scheduled here.';

const renderModal = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PriceChangeFormModal open priceChange={null} onClose={() => {}} />
  </QueryClientProvider>,
);

beforeEach(() => {
  vi.clearAllMocks();
  adminService.getProducts.mockResolvedValue({
    data: { items: [{ id: 3, name: 'Water 18.9 L', catalogue_unit_price: 18000, min_order_quantity: 2 }] },
  });
});

describe('the price change form lists water only', () => {
  it('asks for eligible products only', async () => {
    renderModal();

    await waitFor(() => expect(adminService.getProducts).toHaveBeenCalledTimes(1));
    expect(adminService.getProducts).toHaveBeenCalledWith({ per_page: 100, is_active: true, price_change_eligible: true });
  });

  it('explains a not-eligible refusal with its copy', async () => {
    const user = userEvent.setup();
    adminService.createPriceChange.mockRejectedValue({
      response: {
        data: {
          success: false,
          error_code: 'PRICE_CHANGE_PRODUCT_NOT_ELIGIBLE',
          message: 'Hand pump is not a water product; a price change takes water only.',
        },
      },
    });
    renderModal();

    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Announcement date'), '2027-01-04{enter}');
    await user.type(within(dialog).getByLabelText('New prices from'), '2027-02-01{enter}');
    await user.click(within(dialog).getByRole('combobox', { name: 'Product' }));
    await user.click(await screen.findByTitle('Water 18.9 L — 18,000 UZS'));
    await user.type(within(dialog).getByLabelText('New price'), '20000');
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(await within(dialog).findByText(NOT_ELIGIBLE_COPY)).toBeInTheDocument();
    expect(within(dialog).queryByText(/Hand pump/)).toBeNull();
  });
});
