// The Record Collection modal with antd's real Select: who can be picked for each collection type.
import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

import DeliveryReports from '../../pages/DeliveryReports';
import adminService from '../../services/adminService';
import staffService from '../../services/staffService';

vi.mock('../../services/adminService');
vi.mock('../../services/staffService');
vi.mock('../../components/common/PermissionGuard', () => ({ usePermissions: () => ({ getUserRole: () => 'manager', isAdmin: () => false }) }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, fallback) => (typeof fallback === 'string' ? fallback : key) }),
}));

const DEBTOR = { id: 77, first_name: 'Ali', last_name: 'Debtor', phone: '+998901234500', active_cod_debt_count: 1 };
const NEWCOMER = { id: 90, first_name: 'Nodira', last_name: 'New', phone: '+998901234590' };
const NEWCOMER_LABEL = 'Nodira New - +998901234590';

const statement = (user, items = []) => ({
  data: { data: { customer_id: user.id, first_name: user.first_name, last_name: user.last_name, phone: user.phone, items } },
});

const openModal = async (user) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<MemoryRouter><QueryClientProvider client={client}><DeliveryReports /></QueryClientProvider></MemoryRouter>);
  await user.click(await screen.findByRole('button', { name: /Record Collection/ }));
  return within(await screen.findByRole('dialog'));
};

const choose = async (user, field, optionText) => {
  await user.click(field);
  await user.click(await screen.findByText(optionText, { selector: '.ant-select-item-option-content' }));
};

describe('Record Collection: who can be picked', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    staffService.getCashReconciliation.mockResolvedValue({ data: { data: { summary: {}, report: [], sessions: [] } } });
    staffService.getDeliveryPersons.mockResolvedValue({ data: { data: { items: [] } } });
    staffService.getCodCollectionUsersWithOpenDebts.mockResolvedValue({ data: { data: { items: [DEBTOR] } } });
    staffService.getCustomerCodStatement.mockImplementation(async (id) => (id === 77
      ? statement(DEBTOR, [{ order_id: 5, order_number: 'AD_5', outstanding_amount: 20000, is_collectible_target: true }])
      : statement(NEWCOMER)));
    staffService.recordCashCollection.mockResolvedValue({ data: { success: true } });
    adminService.getUsers.mockResolvedValue({ data: { items: [NEWCOMER] } });
  });

  it('records a personal card transfer for a customer without orders', async () => {
    const user = userEvent.setup();
    const modal = await openModal(user);
    await choose(user, modal.getByLabelText('Collection Type'), 'Personal card transfer');
    await user.type(modal.getByLabelText('Customer'), 'nod');
    await user.click(await screen.findByText(NEWCOMER_LABEL));
    await user.type(modal.getByRole('spinbutton'), '50000');
    await user.type(modal.getByLabelText('Notes'), 'Paid to the owner card');
    await user.click(modal.getByRole('button', { name: 'OK' }));

    await waitFor(() => expect(staffService.recordCashCollection).toHaveBeenCalledTimes(1));
    expect(staffService.recordCashCollection.mock.calls[0][0]).toEqual({
      customer_id: 90,
      source: 'personal_card_transfer',
      amount: 50000,
      notes: 'Paid to the owner card',
      collector_user_id: null,
      driver_cash_session_id: null,
      order_id: null,
      delivery_address_id: null,
      proof_data: { channel: 'admin_ui_delivery_reports' },
      idempotency_key: expect.stringMatching(/^[0-9a-f-]{36}$/),
    });
  }, 20000);

  it('Backfill searches every user too', async () => {
    const user = userEvent.setup();
    const modal = await openModal(user);
    await choose(user, modal.getByLabelText('Collection Type'), 'Backfill to existing session');
    await user.type(modal.getByLabelText('Customer'), 'nod');
    expect(await screen.findByText(NEWCOMER_LABEL)).toBeInTheDocument();
  }, 20000);

  it('keeps the picked customer readable when the collection type changes', async () => {
    const user = userEvent.setup();
    const modal = await openModal(user);
    await choose(user, modal.getByLabelText('Collection Type'), 'Personal card transfer');
    await user.type(modal.getByLabelText('Customer'), 'nod');
    await user.click(await screen.findByText(NEWCOMER_LABEL));
    await waitFor(() => expect(staffService.getCustomerCodStatement).toHaveBeenCalledWith(90));

    await choose(user, modal.getByLabelText('Collection Type'), 'Admin correction');
    expect(await modal.findByText(NEWCOMER_LABEL)).toBeInTheDocument();
    await choose(user, modal.getByLabelText('Collection Type'), 'Personal card transfer');
    expect(await modal.findByText(NEWCOMER_LABEL)).toBeInTheDocument();
  }, 20000);

  it("changing the customer drops the previous customer's target order", async () => {
    const user = userEvent.setup();
    const modal = await openModal(user);
    await choose(user, modal.getByLabelText('Customer'), /Ali Debtor/);
    await waitFor(() => expect(modal.getByLabelText('Target Order (optional)')).toBeEnabled());
    await choose(user, modal.getByLabelText('Target Order (optional)'), /AD_5/);

    await choose(user, modal.getByLabelText('Collection Type'), 'Personal card transfer');
    await user.type(modal.getByLabelText('Customer'), 'nod');
    await user.click(await screen.findByText(NEWCOMER_LABEL));
    await user.type(modal.getByRole('spinbutton'), '1000');
    await user.type(modal.getByLabelText('Notes'), 'n');
    await user.click(modal.getByRole('button', { name: 'OK' }));
    await waitFor(() => expect(staffService.recordCashCollection).toHaveBeenCalledTimes(1));
    expect(staffService.recordCashCollection.mock.calls[0][0]).toMatchObject({ customer_id: 90, order_id: null });
  }, 20000);
});
