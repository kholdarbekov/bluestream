/**
 * Contract ↔ address binding on the Contracts page (spec 2026-12-07 §6): a banner names the contracts that cover no
 * address and opens their addresses window; the detail card shows how many addresses a contract covers; a new
 * contract for a customer with addresses names the ones it covers.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import CorporateContracts from '../../pages/CorporateContracts';
import adminService from '../../services/adminService';

vi.mock('../../services/adminService');
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallback, options = {}) => String(typeof fallback === 'string' ? fallback : key)
      .replace(/{{(\w+)}}/g, (_, name) => String(options[name] ?? '')),
  }),
}));

const CONTRACT = {
  id: 41, user_id: 77, contract_number: 'C-41', name: 'Office water', status: 'active', currency: 'UZS',
  is_active: true, tracking_mode: 'units', prices: [], address_ids: [12, 13],
};
const COMPANY = { id: 77, user_type: 'entity', company_name: 'Acme', phone: '+998901112233' };

const renderPage = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}><CorporateContracts /></QueryClientProvider>);
};

beforeEach(() => {
  vi.clearAllMocks();
  adminService.getCorporateContracts.mockResolvedValue({ data: { items: [CONTRACT] }, meta: { total: 1 } });
  adminService.getCorporateContract.mockResolvedValue({ data: { contract: CONTRACT } });
  adminService.getCorporateContractBalance.mockResolvedValue({ data: { balance: { products: [], summary: {} } } });
  adminService.getCorporateContractLedger.mockResolvedValue({ data: { items: [] } });
  adminService.getProducts.mockResolvedValue({ data: { items: [] } });
  adminService.getUsers.mockResolvedValue({ data: { items: [COMPANY] } });
  adminService.getUnboundCorporateContracts.mockResolvedValue({ data: { contracts: [] } });
  adminService.getCorporateContractAddresses.mockResolvedValue({
    data: { contract_id: 80, addresses: [{ id: 5, title: 'Office', full_address: 'x', bound: false }],
      bank_transfer_subscriptions_off_contract: [] },
  });
});

it('names the contracts that cover no address and opens the first one\'s addresses window', async () => {
  adminService.getUnboundCorporateContracts.mockResolvedValue({
    data: { contracts: [{ id: 80, contract_number: 'C-80', user_display: 'Bank Co', address_count: 2 }] },
  });
  renderPage();

  expect(await screen.findByText('1 contracts cover no address, so they apply to no delivery')).toBeInTheDocument();
  expect(screen.getByText('C-80 (Bank Co)')).toBeInTheDocument();
  fireEvent.click(screen.getAllByRole('button', { name: 'Choose addresses' })[0]);

  await waitFor(() => expect(adminService.getCorporateContractAddresses).toHaveBeenCalledWith(80));
  expect(await screen.findByText('Addresses this contract covers')).toBeInTheDocument();
});

it('shows no banner when every contract covers an address', async () => {
  renderPage();

  await waitFor(() => expect(adminService.getUnboundCorporateContracts).toHaveBeenCalled());
  expect(screen.queryByText(/cover no address/)).not.toBeInTheDocument();
});

it('the detail card counts the contract\'s addresses and opens its window', async () => {
  renderPage();

  fireEvent.click(await screen.findByText('C-41'));
  expect(await screen.findByText('2 addresses')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Choose addresses' }));

  await waitFor(() => expect(adminService.getCorporateContractAddresses).toHaveBeenCalledWith(41));
});

it('a new contract for a customer with addresses sends the ones it covers', async () => {
  adminService.getUserAddresses.mockResolvedValue({
    data: { addresses: [{ id: 12, title: 'Office', full_address: '2 Work St' }, { id: 9, title: 'Home', full_address: '1 Home St' }] },
  });
  adminService.createCorporateContract.mockResolvedValue({ data: { contract: { id: 99 } } });
  renderPage();

  fireEvent.click(await screen.findByRole('button', { name: /New Contract/ }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.mouseDown(within(dialog).getAllByRole('combobox')[0]);
  fireEvent.click(await screen.findByText('Acme - +998901112233'));
  await waitFor(() => expect(adminService.getUserAddresses).toHaveBeenCalledWith(77));

  const addresses = await within(dialog).findByText('Addresses this contract covers');
  const addressSelect = addresses.closest('.ant-form-item').querySelector('[role="combobox"]');
  fireEvent.mouseDown(addressSelect);
  fireEvent.click(await screen.findByText('Office: 2 Work St'));
  fireEvent.change(within(dialog).getByLabelText('Contract Number'), { target: { value: 'C-99' } });
  fireEvent.change(within(dialog).getByLabelText('Contract Name'), { target: { value: 'Water' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'OK' }));

  await waitFor(() => expect(adminService.createCorporateContract).toHaveBeenCalled());
  expect(adminService.createCorporateContract.mock.calls[0][0]).toMatchObject({ user_id: 77, address_ids: [12] });
});
