/**
 * The "choose addresses" window of a company contract (spec 2026-12-07 §6): the customer's addresses, ticked when the
 * contract covers them; Save sends the ticked ids; a refused save says why inline.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import ContractAddressesModal from '../../../components/corporate/ContractAddressesModal';
import adminService from '../../../services/adminService';

vi.mock('../../../services/adminService');
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallback, options = {}) => String(typeof fallback === 'string' ? fallback : key)
      .replace(/{{(\w+)}}/g, (_, name) => String(options[name] ?? '')),
  }),
}));

const VIEW = {
  contract_id: 80,
  addresses: [
    { id: 12, title: 'Office', full_address: '2 Work St', bound: true, open_orders_count: 2 },
    { id: 9, title: 'Home', full_address: '1 Home St', bound: false, open_orders_count: 0 },
  ],
  bank_transfer_subscriptions_off_contract: [{ id: 55, next_delivery_date: '2026-12-10' }],
};

const renderModal = (onClose = vi.fn()) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <ContractAddressesModal contractId={80} open onClose={onClose} />
    </QueryClientProvider>,
  );
  return onClose;
};

beforeEach(() => {
  vi.clearAllMocks();
  adminService.getCorporateContractAddresses.mockResolvedValue({ success: true, data: VIEW });
});

it('ticks the bound addresses, names open orders and the subscriptions off the contract', async () => {
  renderModal();

  const office = await screen.findByRole('checkbox', { name: 'Office: 2 Work St' });
  expect(office).toBeChecked();
  expect(screen.getByRole('checkbox', { name: 'Home: 1 Home St' })).not.toBeChecked();
  expect(screen.getByText('2 open orders')).toBeInTheDocument();
  expect(screen.getByText(/Subscription #55/)).toHaveTextContent('Subscription #55 · 2026-12-10');
  expect(adminService.getCorporateContractAddresses).toHaveBeenCalledWith(80);
});

it('saves the ticked addresses sorted and closes', async () => {
  adminService.setCorporateContractAddresses.mockResolvedValue({ success: true, data: VIEW });
  const onClose = renderModal();

  fireEvent.click(await screen.findByRole('checkbox', { name: 'Home: 1 Home St' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));

  await waitFor(() => expect(adminService.setCorporateContractAddresses).toHaveBeenCalledWith(80, [9, 12]));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
});

it('shows the backend words for an overlap and keeps the window open', async () => {
  const refusal = {
    response: {
      status: 400,
      data: {
        message: 'Contract C-7 already covers Office from 2026-01-01',
        data: { error_code: 'CONTRACT_ADDRESS_OVERLAP' },
      },
    },
  };
  adminService.setCorporateContractAddresses.mockRejectedValue(refusal);
  const onClose = renderModal();

  await screen.findByRole('checkbox', { name: 'Office: 2 Work St' });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));

  expect(await screen.findByText('Contract C-7 already covers Office from 2026-01-01')).toBeInTheDocument();
  expect(onClose).not.toHaveBeenCalled();
});

it('words a foreign address in its own copy', async () => {
  adminService.setCorporateContractAddresses.mockRejectedValue({
    response: { status: 400, data: { message: 'raw', data: { error_code: 'CONTRACT_ADDRESS_FOREIGN' } } },
  });
  renderModal();

  await screen.findByRole('checkbox', { name: 'Office: 2 Work St' });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));

  expect(await screen.findByText("A contract can only cover its own customer's addresses.")).toBeInTheDocument();
});
