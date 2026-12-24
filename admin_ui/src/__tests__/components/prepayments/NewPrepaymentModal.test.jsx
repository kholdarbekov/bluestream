import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { message } from 'antd';

import NewPrepaymentModal from '../../../components/prepayments/NewPrepaymentModal';
import adminService from '../../../services/adminService';
import staffService from '../../../services/staffService';

vi.mock('../../../services/adminService');
vi.mock('../../../services/staffService');
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallback, options) => fallback.replace(/\{\{(\w+)\}\}/g, (_, name) => String(options?.[name] ?? '')),
  }),
}));
vi.mock('antd', async () => {
  const actual = await vi.importActual('antd');
  return { ...actual, message: { success: vi.fn(), error: vi.fn() } };
});

const plan = (overrides = {}) => ({
  data: {
    data: {
      amount: 80000,
      applied_to_debts: 50000,
      debt_allocations: [
        { order_id: 1, order_number: 'AD_1', amount: 50000, outstanding_before: 50000, outstanding_after: 0 },
      ],
      becomes_prepayment: 30000,
      held_for_upcoming_orders: 10000,
      ...overrides,
    },
  },
});

const renderModal = () => {
  const onClose = vi.fn();
  const onDone = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <NewPrepaymentModal onClose={onClose} onDone={onDone} />
    </QueryClientProvider>,
  );
  return { onClose, onDone };
};

const fill = async (user, { source } = {}) => {
  await user.type(screen.getByLabelText('Customer'), 'Ali');
  await user.click(await screen.findByText('Ali Buyer - +998901234500'));
  await user.type(screen.getByLabelText('Amount received'), '80000');
  if (source) await user.click(screen.getByRole('radio', { name: source }));
  await user.type(screen.getByLabelText('Note'), 'Paid ahead');
};

describe('NewPrepaymentModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    adminService.getUsers.mockResolvedValue({
      data: { items: [{ id: 77, first_name: 'Ali', last_name: 'Buyer', phone: '+998901234500' }] },
    });
    staffService.previewCashCollection.mockResolvedValue(plan());
    staffService.recordCashCollection.mockResolvedValue({ data: { success: true } });
    vi.spyOn(crypto, 'randomUUID').mockReturnValue('key-1');
  });
  afterEach(() => vi.restoreAllMocks());

  it.each([
    ['Cash at the office', 'standalone_meeting'],
    ['Personal card transfer', 'personal_card_transfer'],
  ])('%s: shows the split, then records it', async (label, source) => {
    const user = userEvent.setup();
    const { onClose, onDone } = renderModal();
    await fill(user, { source: label });
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    expect(await screen.findByText('Pays the debt on AD_1')).toBeInTheDocument();
    expect(screen.getByText('50,000 UZS')).toBeInTheDocument();
    expect(screen.getByText('30,000 UZS')).toBeInTheDocument();
    expect(screen.getByText('10,000 UZS')).toBeInTheDocument();
    expect(staffService.previewCashCollection).toHaveBeenCalledWith({ customer_id: 77, amount: 80000 });
    expect(staffService.recordCashCollection).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(message.success).toHaveBeenCalledTimes(1);
    expect(staffService.recordCashCollection.mock.calls).toEqual([[{
      customer_id: 77,
      amount: 80000,
      source,
      notes: 'Paid ahead',
      proof_data: { channel: 'admin_ui_prepayments' },
      idempotency_key: 'key-1',
    }]]);
  });

  it('warns when the debts take all of it', async () => {
    staffService.previewCashCollection.mockResolvedValue(plan({ becomes_prepayment: 0, held_for_upcoming_orders: 0 }));
    const user = userEvent.setup();
    renderModal();
    await fill(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText(/No prepayment will be left/)).toBeInTheDocument();
    expect(screen.queryByText('Of this, held for upcoming orders')).not.toBeInTheDocument();
  });

  it('Back keeps what was typed, and the changed amount is previewed again', async () => {
    const user = userEvent.setup();
    renderModal();
    await fill(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    await user.click(await screen.findByRole('button', { name: 'Back' }));

    const amount = screen.getByLabelText('Amount received');
    expect(amount).toHaveValue('80,000');
    expect(screen.getByLabelText('Note')).toHaveValue('Paid ahead');
    await user.clear(amount);
    await user.type(amount, '90000');
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    await waitFor(() => expect(staffService.previewCashCollection).toHaveBeenLastCalledWith({
      customer_id: 77, amount: 90000,
    }));
  });

  it('sends nothing until customer, amount and note are given', async () => {
    const user = userEvent.setup();
    renderModal();
    await user.type(screen.getByLabelText('Amount received'), '0');
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText('Pick the customer')).toBeInTheDocument();
    expect(await screen.findByText('Enter an amount above 0')).toBeInTheDocument();
    expect(await screen.findByText('Add a note')).toBeInTheDocument();
    expect(staffService.previewCashCollection).not.toHaveBeenCalled();
  });

  it('a refused record stays open and retries with the same key', async () => {
    staffService.recordCashCollection.mockRejectedValueOnce(new Error('timeout'));
    const user = userEvent.setup();
    const { onClose } = renderModal();
    await fill(user);
    await user.click(screen.getByRole('button', { name: 'Preview' }));
    await user.click(await screen.findByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(staffService.recordCashCollection).toHaveBeenCalledTimes(1));
    expect(onClose).not.toHaveBeenCalled();

    await user.click(await screen.findByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const keys = staffService.recordCashCollection.mock.calls.map(([body]) => body.idempotency_key);
    expect(keys).toEqual(['key-1', 'key-1']);
  });
});
