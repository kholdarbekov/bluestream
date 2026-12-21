/**
 * Customer-type Phase 3 on the Contracts page (plan 2026-12-21, O1a, O1c, O4): the contract's legal details are shown
 * and editable, its customer and number are locked once it exists, and a save that ends it first shows what is still
 * open on it and saves only after the admin confirms.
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

const CONTACT = { id: 77, user_type: 'entity', company_name: 'Acme', phone: '+998901112233' };
const CONTRACT = {
  id: 41, user_id: 77, user: CONTACT, contract_number: 'C-41', name: 'Office water', status: 'active',
  currency: 'UZS', is_active: true, tracking_mode: 'units', prices: [], address_ids: [12, 13],
  start_date: '2026-12-01T00:00:00+00:00', legal_name: 'Acme', legal_form: 'llc', tax_id: '123456789',
};
const CHOICES = ['llc', 'yatt', 'private_enterprise', 'jsc', 'other'];
const NOTHING = { ends: false, open_orders: [], open_reserves: [], bound_address_ids: [], bank_transfer_subscriptions: [],
  prepaid_units: [], debt_units: [], amount_owed: null, amount_credit: null };

const renderPage = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}><CorporateContracts /></QueryClientProvider>);
};

beforeEach(() => {
  vi.clearAllMocks();
  adminService.getCorporateContracts.mockResolvedValue({ data: { items: [CONTRACT] }, meta: { total: 1 } });
  adminService.getCorporateContract.mockResolvedValue({ data: { contract: CONTRACT, legal_form_choices: CHOICES } });
  adminService.getCorporateContractBalance.mockResolvedValue({ data: { balance: { products: [], summary: {} } } });
  adminService.getCorporateContractLedger.mockResolvedValue({ data: { items: [] } });
  adminService.getProducts.mockResolvedValue({ data: { items: [] } });
  adminService.getUsers.mockResolvedValue({ data: { items: [CONTACT] } });
  adminService.getUnboundCorporateContracts.mockResolvedValue({ data: { contracts: [] } });
  adminService.getCorporateContractEndPreview.mockResolvedValue({ data: NOTHING });
  adminService.updateCorporateContract.mockResolvedValue({ data: { contract: CONTRACT } });
});

const openEdit = async () => {
  renderPage();
  fireEvent.click(await screen.findByText('C-41'));
  fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
  return screen.findByRole('dialog');
};

it('the detail card shows the legal details', async () => {
  const named = { ...CONTRACT, legal_name: 'Acme Water LLC' };
  adminService.getCorporateContract.mockResolvedValue({ data: { contract: named, legal_form_choices: CHOICES } });
  renderPage();
  fireEvent.click(await screen.findByText('C-41'));
  expect(await screen.findByText('LLC (MChJ)')).toBeInTheDocument();
  expect(screen.getByText('Legal name')).toBeInTheDocument();
  expect(screen.getByText('Acme Water LLC')).toBeInTheDocument();
  expect(screen.getByText('123456789')).toBeInTheDocument();
});

it('edit locks the customer and the number and sends only the legal fields the admin touched', async () => {
  const dialog = await openEdit();
  expect(within(dialog).getByLabelText('Contract Number')).toBeDisabled();
  expect(within(dialog).getAllByRole('combobox')[0]).toBeDisabled();
  expect(within(dialog).getByText("The customer and the number of a contract can't be changed.")).toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText('Legal name'), { target: { value: 'Acme LLC' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'OK' }));

  await waitFor(() => expect(adminService.updateCorporateContract).toHaveBeenCalled());
  expect(adminService.getCorporateContractEndPreview).toHaveBeenCalledWith(41, { status: 'active', is_active: true });
  const payload = adminService.updateCorporateContract.mock.calls[0][1];
  expect(payload).toMatchObject({ user_id: 77, contract_number: 'C-41', legal_name: 'Acme LLC' });
  expect(payload).not.toHaveProperty('legal_form');
  expect(payload).not.toHaveProperty('tax_id');
});

it('ending a contract shows what is open and saves only after the admin confirms', async () => {
  adminService.getCorporateContractEndPreview.mockResolvedValue({ data: { ...NOTHING, ends: true,
    open_orders: [{ id: 153 }], open_reserves: [{ units: 2 }], bound_address_ids: [12, 13],
    bank_transfer_subscriptions: [{ id: 9 }], prepaid_units: [{ product_id: 1, units: 21 }] } });
  const dialog = await openEdit();
  fireEvent.click(within(dialog).getByLabelText('Contract is active'));
  fireEvent.click(within(dialog).getByRole('button', { name: 'OK' }));

  expect(await screen.findByText('End this contract?')).toBeInTheDocument();
  expect(adminService.getCorporateContractEndPreview).toHaveBeenCalledWith(41, { status: 'active', is_active: false });
  expect(screen.getByText('Open orders: 1 (153)')).toBeInTheDocument();
  expect(screen.getByText('Units reserved for open orders: 2')).toBeInTheDocument();
  expect(screen.getByText(/^Addresses it covers: 2\./)).toBeInTheDocument();
  expect(screen.getByText(/^Bank Transfer subscriptions at its addresses: 1\./)).toBeInTheDocument();
  expect(screen.getByText('Prepaid units left: 21')).toBeInTheDocument();
  expect(screen.queryByText(/^Units taken on debt/)).not.toBeInTheDocument();
  expect(screen.queryByText(/^Money owed on the contract/)).not.toBeInTheDocument();
  expect(screen.queryByText(/^Customer credit on the contract/)).not.toBeInTheDocument();
  expect(adminService.updateCorporateContract).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'End contract' }));
  await waitFor(() => expect(adminService.updateCorporateContract).toHaveBeenCalledTimes(1));
  expect(adminService.updateCorporateContract.mock.calls[0][1]).toMatchObject({ is_active: false });
});

it('cancel in the end dialog saves nothing', async () => {
  adminService.getCorporateContractEndPreview.mockResolvedValue({ data: { ...NOTHING, ends: true } });
  const dialog = await openEdit();
  fireEvent.click(within(dialog).getByRole('button', { name: 'OK' }));
  expect(await screen.findByText('Nothing is open on this contract.')).toBeInTheDocument();
  fireEvent.click(screen.getAllByRole('button', { name: 'Cancel' }).at(-1));
  await waitFor(() => expect(screen.queryByText('End this contract?')).not.toBeInTheDocument());
  expect(adminService.updateCorporateContract).not.toHaveBeenCalled();
});

it('a preview that fails saves nothing and says so', async () => {
  adminService.getCorporateContractEndPreview.mockRejectedValue(new Error('down'));
  const dialog = await openEdit();
  fireEvent.click(within(dialog).getByRole('button', { name: 'OK' }));
  expect(await screen.findByText("Couldn't check what is open on this contract. Nothing was saved; try again."))
    .toBeInTheDocument();
  expect(adminService.updateCorporateContract).not.toHaveBeenCalled();
});

it("the backend's legal refusal is shown as sent", async () => {
  const sentence = 'This tax ID does not fit the legal form: 9 digits for an LLC, private enterprise or JSC; 9 or 14 for a sole trader; 9 to 14 otherwise.';
  adminService.updateCorporateContract.mockRejectedValue({ response: { status: 400, data: {
    message: 'Validation failed', errors: [sentence], data: { error_code: 'CONTRACT_LEGAL_INVALID' } } } });
  const dialog = await openEdit();
  fireEvent.change(within(dialog).getByLabelText('Tax ID (STIR)'), { target: { value: '12345678901234' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'OK' }));
  expect(await screen.findByText(sentence)).toBeInTheDocument();
});

it("the locked customer shows the contract's own contact even when it is not an entity (R11, contract 6)", async () => {
  const legacy = { id: 75, user_type: 'staff', first_name: 'Sardor', last_name: 'Legacy', phone: '+998901112255' };
  const staffOwned = { ...CONTRACT, user_id: 75, user: legacy };
  adminService.getCorporateContracts.mockResolvedValue({ data: { items: [staffOwned] }, meta: { total: 1 } });
  adminService.getCorporateContract.mockResolvedValue({ data: { contract: staffOwned, legal_form_choices: CHOICES } });
  const dialog = await openEdit();
  expect(within(dialog).getByText('Sardor Legacy - +998901112255')).toBeInTheDocument();
  expect(within(dialog).queryByText('75')).not.toBeInTheDocument();
});

const endDialogFor = async (preview) => {
  adminService.getCorporateContractEndPreview.mockResolvedValue({ data: { ...NOTHING, ends: true, ...preview } });
  const dialog = await openEdit();
  fireEvent.click(within(dialog).getByRole('button', { name: 'OK' }));
  await screen.findByText('End this contract?');
};

it('the end dialog words the units taken on debt and the money owed as the backend sends them', async () => {
  await endDialogFor({ prepaid_units: [{ product_id: 1, units: 5 }], debt_units: [{ product_id: 2, units: 5 }],
    amount_owed: 12500 });
  expect(screen.getByText('Prepaid units left: 5')).toBeInTheDocument();
  expect(screen.getByText('Units taken on debt: 5')).toBeInTheDocument();
  expect(screen.getByText(`Money owed on the contract: ${(12500).toLocaleString()}`)).toBeInTheDocument();
  expect(screen.queryByText(/^Customer credit on the contract/)).not.toBeInTheDocument();
});

it("the end dialog shows the customer's credit, never as money owed", async () => {
  await endDialogFor({ amount_credit: 120000 });
  expect(screen.getByText(`Customer credit on the contract: ${(120000).toLocaleString()}`)).toBeInTheDocument();
  expect(screen.queryByText(/^Money owed on the contract/)).not.toBeInTheDocument();
});

it('the end dialog shows no balance line at zero', async () => {
  await endDialogFor({ prepaid_units: [], debt_units: [], amount_owed: 0, amount_credit: 0 });
  expect(screen.getByText('Nothing is open on this contract.')).toBeInTheDocument();
  for (const line of [/^Prepaid units left/, /^Units taken on debt/, /^Money owed/, /^Customer credit/]) {
    expect(screen.queryByText(line)).not.toBeInTheDocument();
  }
});

it('a second OK while the preview is in flight asks for no second preview and saves once', async () => {
  let answer;
  adminService.getCorporateContractEndPreview.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
  const dialog = await openEdit();
  fireEvent.click(within(dialog).getByRole('button', { name: /OK/ }));
  await waitFor(() => expect(adminService.getCorporateContractEndPreview).toHaveBeenCalledTimes(1));
  fireEvent.click(within(dialog).getByRole('button', { name: /OK/ }));
  await new Promise((resolve) => { setTimeout(resolve, 0); });
  answer({ data: NOTHING });
  await waitFor(() => expect(adminService.updateCorporateContract).toHaveBeenCalled());
  await new Promise((resolve) => { setTimeout(resolve, 0); });
  expect(adminService.getCorporateContractEndPreview).toHaveBeenCalledTimes(1);
  expect(adminService.updateCorporateContract).toHaveBeenCalledTimes(1);
});

it('the edit cannot be cancelled half-way while the preview is in flight', async () => {
  // antd's Modal ignores Cancel, the close button and Escape while confirmLoading is on, and the page also turns its
  // Cancel button off: an admin can no longer close an edit whose save then goes ahead anyway.
  let answer;
  adminService.getCorporateContractEndPreview.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
  const dialog = await openEdit();
  fireEvent.click(within(dialog).getByRole('button', { name: 'OK' }));
  await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Cancel' })).toBeDisabled());

  fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
  expect(within(dialog).getByLabelText('Contract Number')).toHaveValue('C-41'); // not closed: closing resets the form
  expect(adminService.updateCorporateContract).not.toHaveBeenCalled();

  answer({ data: NOTHING });
  await waitFor(() => expect(adminService.updateCorporateContract).toHaveBeenCalledTimes(1));
  expect(adminService.updateCorporateContract.mock.calls[0][0]).toBe(41);
  expect(adminService.getCorporateContractEndPreview).toHaveBeenCalledTimes(1);
});
