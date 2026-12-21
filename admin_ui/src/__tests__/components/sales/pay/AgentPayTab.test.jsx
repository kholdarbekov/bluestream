import React from 'react';
import { render, screen, fireEvent, within, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import AgentPayTab from '../../../../components/sales/pay/AgentPayTab';
import salesPayService from '../../../../services/salesPayService';

vi.mock('../../../../services/salesPayService', async () => {
  const actual = await vi.importActual('../../../../services/salesPayService');
  const methods = Object.getOwnPropertyNames(Object.getPrototypeOf(actual.default)).filter((name) => name !== 'constructor');
  return { ...actual, default: Object.fromEntries(methods.map((name) => [name, vi.fn()])) };
});
const mockSeeded = { 'sales_agents:pay.error.sales_pay_month_locked': 'No longer editable: {{month}}.' };
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, opts) => {
      const text = mockSeeded[key] || (typeof opts === 'string' ? opts : opts?.defaultValue) || key;
      return opts && typeof opts === 'object'
        ? text.replace(/\{\{(\w+)\}\}/g, (_, name) => String(opts[name] ?? ''))
        : text;
    },
    i18n: { language: 'en' },
  }),
}));
const mockAuth = { hasPermission: vi.fn(() => true) };
vi.mock('../../../../stores/authStore', () => ({ useAuthStore: () => mockAuth }));

const TERM_OCT = {
  id: 7, effective_month: '2026-10', base_salary: 3000000.0, plan: { id: 1, name: 'Standard' }, note: null,
  created_at: '2026-09-28T06:00:00+00:00', created_by: { id: 1, name: 'Admin User' },
};
const TERM_DEC = {
  id: 9, effective_month: '2026-12', base_salary: 3200000.0, plan: { id: 2, name: 'Senior' }, note: 'raise',
  created_at: '2026-11-02T06:00:00+00:00', created_by: { id: 1, name: 'Admin User' },
};
// A16 for a leaver who owes 50,000 from his November statement, netted in December (Q15, I-28).
// The terms arrive oldest first on purpose: the table must still read newest first.
const TERMS = {
  agent: { user_id: 41, name: 'Aziz K.', phone: '+998901234574', is_active: false },
  employment: { start: '2026-06-01', end: '2026-11-20' },
  owed_to_date: { amount: 50000.0, month: '2026-11', nets_in: '2026-12' },
  terms: [TERM_OCT, TERM_DEC],
  term_in_force: TERM_OCT,
  plans: [{ id: 1, name: 'Standard' }, { id: 2, name: 'Senior' }],
  editable_from_month: '2026-12',
  former_until: null,
  terms_latest_month: null,
  can_add_terms: true,
  start_required: false,
};
// The same leaver once he is former staff: pay stops at his last day, terms at the last month they may start in.
const FORMER = { ...TERMS, former_until: '2026-11-20', terms_latest_month: '2026-12' };

const renderTab = ({ active = true } = {}) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
  render(
    <QueryClientProvider client={queryClient}>
      <AgentPayTab agentUserId={41} active={active} />
    </QueryClientProvider>,
  );
  return { invalidate };
};

const openDialog = async (button) => {
  fireEvent.click(await screen.findByRole('button', { name: button }));
  return screen.findByRole('dialog');
};

const openPicker = (dialog, label) => {
  const input = within(dialog).getByLabelText(label);
  fireEvent.mouseDown(input);
  fireEvent.click(input);
};

// A calendar cell by the date antd titles it with: "2026-11-20", or "2026-12" in a month picker.
const cell = (title) => document.querySelector(`.ant-picker-dropdown td[title="${title}"]`);
const isClosed = async (title) => {
  await waitFor(() => expect(cell(title)).toBeTruthy());
  return cell(title).classList.contains('ant-picker-cell-disabled');
};

beforeEach(() => {
  vi.clearAllMocks();
  mockAuth.hasPermission.mockReturnValue(true);
  salesPayService.getAgentTerms.mockResolvedValue(TERMS);
  salesPayService.createAdjustment.mockResolvedValue({ adjustment: { id: 12 } });
});

it('shows the outstanding balance from the published amount and month', async () => {
  renderTab();

  expect(await screen.findByText('Outstanding balance owed by the agent: 50,000 (statement 11.2026)')).toBeInTheDocument();
  expect(salesPayService.getAgentTerms).toHaveBeenCalledWith(41);
});

it.each([
  ['nothing is owed', { amount: 0.0, month: null, nets_in: null }, false, false],
  ['no month nets it yet', { amount: 50000.0, month: '2026-11', nets_in: null }, true, false],
  ['a month nets it', { amount: 50000.0, month: '2026-11', nets_in: '2026-12' }, true, true],
])('when %s, the balance row and the repayment door follow the published fields', async (_label, owed, row, door) => {
  salesPayService.getAgentTerms.mockResolvedValue({ ...TERMS, owed_to_date: owed });
  renderTab();
  await screen.findByText('New terms');

  expect(Boolean(screen.queryByText(/Outstanding balance owed by the agent/))).toBe(row);
  expect(Boolean(screen.queryByRole('button', { name: 'Record repayment' }))).toBe(door);
});

it('records a repayment into the published nets_in month, once, and refreshes every pay query', async () => {
  const { invalidate } = renderTab();
  fireEvent.click(await screen.findByRole('button', { name: 'Record repayment' }));
  const dialog = await screen.findByRole('dialog');

  // A minus is refused before submit, and so is a missing reason.
  fireEvent.change(within(dialog).getByLabelText('Amount'), { target: { value: '-50 000' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  expect(await within(dialog).findByText('Enter an amount')).toBeInTheDocument();
  expect(await within(dialog).findByText('Enter a reason')).toBeInTheDocument();
  expect(salesPayService.createAdjustment).not.toHaveBeenCalled();

  fireEvent.change(within(dialog).getByLabelText('Amount'), { target: { value: '50,000' } });
  fireEvent.change(within(dialog).getByLabelText('Reason'), { target: { value: 'Repaid offline' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));

  await waitFor(() => expect(salesPayService.createAdjustment).toHaveBeenCalledTimes(1));
  expect(salesPayService.createAdjustment).toHaveBeenCalledWith('2026-12', 41, { amount: 50000, reason: 'Repaid offline' });
  await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ['salesPay'] }));
});

it('lists the terms newest first and tags the one in force', async () => {
  renderTab();
  // Scoped to the terms table: the employment `Descriptions` above it is a table too.
  const table = (await screen.findByText('12.2026')).closest('table');

  const rows = within(table).getAllByRole('row').slice(1);
  expect(rows[0]).toHaveTextContent('12.2026');
  expect(rows[0]).toHaveTextContent('3,200,000');
  expect(rows[0]).not.toHaveTextContent('In force');
  expect(rows[1]).toHaveTextContent('10.2026');
  expect(rows[1]).toHaveTextContent('In force');
});

it('asks for the employment start before any terms', async () => {
  salesPayService.getAgentTerms.mockResolvedValue({
    ...TERMS, employment: { start: null, end: null }, terms: [], term_in_force: null, can_add_terms: false, start_required: true,
  });
  renderTab();

  expect(await screen.findByText('Set the employment start date before adding pay terms')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'New terms' })).toBeNull();
});

it('names every locked month of a refused employment change inline', async () => {
  salesPayService.setEmployment.mockRejectedValue({
    response: {
      status: 409,
      data: {
        success: false, message: 'Month locked', error_code: 'SALES_PAY_MONTH_LOCKED',
        details: { months: ['2026-10', '2026-11'], status: 'approved' },
      },
    },
  });
  renderTab();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));

  const alert = await within(dialog).findByTestId('pay-error');
  expect(alert).toHaveTextContent('No longer editable: 10.2026, 11.2026.');
  expect(salesPayService.setEmployment).toHaveBeenCalledWith(41, { start: '2026-06-01', end: '2026-11-20' });
});

it('fires no pay read while the tab is not the active one', async () => {
  renderTab({ active: false });

  await new Promise((resolve) => { setTimeout(resolve, 0); });
  expect(salesPayService.getAgentTerms).not.toHaveBeenCalled();
});

describe('a former agent', () => {
  // The month picker opens on today's year.
  beforeEach(() => vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-02T09:00:00+05:00') }));
  afterEach(() => vi.useRealTimers());

  const nextYear = () => fireEvent.click(document.querySelector('.ant-picker-dropdown .ant-picker-header-super-next-btn'));

  it("a former agent's end date stops at the last day", async () => {
    salesPayService.getAgentTerms.mockResolvedValue(FORMER);
    renderTab();
    const dialog = await openDialog('Edit');

    expect(within(dialog).getByText('Former sales agent. Employment cannot end after 20.11.2026.')).toBeInTheDocument();
    openPicker(dialog, 'Employment end');
    expect(await isClosed('2026-11-21')).toBe(true);
    expect(await isClosed('2026-11-20')).toBe(false);
    expect(dialog.querySelectorAll('.ant-picker-clear')).toHaveLength(1); // the start's own
    expect(within(dialog).getByLabelText('Employment end').closest('.ant-picker').querySelector('.ant-picker-clear')).toBeNull();
  });

  it('a former agent with no end date has to be given one', async () => {
    salesPayService.getAgentTerms.mockResolvedValue({ ...FORMER, employment: { start: '2026-06-01', end: null } });
    renderTab();
    const dialog = await openDialog('Edit');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(await within(dialog).findByText('Required')).toBeInTheDocument();
    expect(salesPayService.setEmployment).not.toHaveBeenCalled();
  });

  it('terms stop at the latest month', async () => {
    salesPayService.getAgentTerms.mockResolvedValue(FORMER);
    renderTab();
    const dialog = await openDialog('New terms');
    openPicker(dialog, 'Effective month');

    expect(await isClosed('2026-11')).toBe(true);
    expect(await isClosed('2026-12')).toBe(false);
    nextYear();
    expect(await isClosed('2027-01')).toBe(true);
  });

  it('no month left: the published can_add_terms says so, the page compares no months', async () => {
    // The months alone (latest 2026-12, editable from 2026-12) would leave one: only the server's answer counts.
    salesPayService.getAgentTerms.mockResolvedValue({ ...FORMER, can_add_terms: false });
    renderTab();
    const button = await screen.findByRole('button', { name: 'New terms' });

    expect(button).toBeDisabled();
    fireEvent.mouseEnter(button.parentElement);
    expect(await screen.findByText('Every month they worked is already closed.')).toBeInTheDocument();
  });

  it('a former agent without a start date can get terms', async () => {
    salesPayService.getAgentTerms.mockResolvedValue({
      ...FORMER, employment: { start: null, end: null }, terms: [], term_in_force: null,
    });
    salesPayService.addAgentTerms.mockResolvedValue({});
    renderTab();
    const dialog = await openDialog('New terms');
    expect(screen.queryByText('Set the employment start date before adding pay terms')).toBeNull();

    openPicker(dialog, 'Effective month');
    expect(await isClosed('2026-12')).toBe(false);
    fireEvent.click(cell('2026-12').querySelector('.ant-picker-cell-inner'));
    fireEvent.change(within(dialog).getByLabelText('Base salary'), { target: { value: '0' } });
    fireEvent.mouseDown(within(dialog).getByLabelText('Plan'));
    fireEvent.click(await screen.findByTitle('Senior'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(salesPayService.addAgentTerms).toHaveBeenCalledTimes(1));
    expect(salesPayService.addAgentTerms).toHaveBeenCalledWith(41, {
      effective_month: '2026-12', base_salary: 0, plan_id: 2, note: null,
    });
  });

  it('a current agent is unchanged', async () => {
    salesPayService.setEmployment.mockResolvedValue({});
    renderTab();
    const terms = await openDialog('New terms');
    openPicker(terms, 'Effective month');
    expect(await isClosed('2026-11')).toBe(true);
    nextYear();
    expect(await isClosed('2027-01')).toBe(false);
    expect(await isClosed('2027-12')).toBe(false);
    fireEvent.click(within(terms).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());

    const employment = await openDialog('Edit');
    expect(within(employment).queryByText(/Former sales agent/)).toBeNull();
    fireEvent.click(within(employment).getByLabelText('Employment end').closest('.ant-picker').querySelector('.ant-picker-clear'));
    fireEvent.click(within(employment).getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(salesPayService.setEmployment).toHaveBeenCalledWith(41, { start: '2026-06-01', end: null }));
  });
});
