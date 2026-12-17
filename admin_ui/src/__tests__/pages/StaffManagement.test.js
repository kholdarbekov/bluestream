import React from 'react';
import { render, screen, fireEvent, within, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { message } from 'antd';

import StaffManagement from '../../pages/StaffManagement';
import staffService from '../../services/staffService';

vi.mock('../../services/staffService');
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallback, vars) => (fallback || key).replace(/\{\{(\w+)\}\}/g, (token, name) => vars?.[name] ?? token),
  }),
}));
vi.mock('antd', async () => {
  const actual = await vi.importActual('antd');
  return { ...actual, message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() } };
});

const page = (items) => ({ data: { data: { items }, meta: { has_next: false } } });

const SALES_AGENT = {
  user_id: 41, full_name: 'Sardor Alimov', phone: '+998901234574', staff_roles: ['sales_agent'],
};

const createWrapper = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => (
    <MemoryRouter initialEntries={['/staff/management']}>
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    </MemoryRouter>
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  staffService.getStaffOverview.mockResolvedValue({ data: { data: { overview: {} } } });
  staffService.getDeliveryPersons.mockResolvedValue(page([]));
  staffService.getOperators.mockResolvedValue(page([]));
  staffService.getSalesAgents.mockResolvedValue(page([SALES_AGENT]));
});

it('loads sales agents as invite candidates and offers the sales_agent role', async () => {
  render(<StaffManagement />, { wrapper: createWrapper() });

  await waitFor(() => expect(staffService.getSalesAgents).toHaveBeenCalledWith({ page: 1, per_page: 100 }));

  fireEvent.click(screen.getByRole('tab', { name: 'staff:roles' }));

  const row = await screen.findByRole('row', { name: /Sardor Alimov/ });
  // The role Select renders the *translated* option label only when
  // <Option value="sales_agent"> exists; without it antd falls back to the raw
  // value, so this asserts both the candidate wiring and the new option.
  expect(within(row).getByText('staff:sales_agent')).toBeInTheDocument();
});

describe('Roles tab', () => {
  const driver = (staffRoles) => ({
    id: 14, user_id: 52, full_name: 'Aziz Karimov', phone: '+998901234590', staff_roles: staffRoles,
  });
  // PUT /admin/staff/users/<id>/roles: the real roles after the save, and what could not be taken away.
  const answer = (staffRoles, changed, keptRoles) => ({
    data: { success: true, data: { user: { id: 52 }, staff_roles: staffRoles, changed, kept_roles: keptRoles } },
  });

  const row = () => screen.findByRole('row', { name: /Aziz Karimov/ });
  const tags = (tableRow) => [...tableRow.querySelectorAll('.ant-select-selection-item')].map((tag) => tag.textContent);
  const save = (tableRow) => within(tableRow).getByRole('button', { name: /Save/ });
  const removeRole = (tableRow, role) => fireEvent.click(
    within(tableRow).getByText(`staff:${role}`).closest('.ant-select-selection-item')
      .querySelector('.ant-select-selection-item-remove'),
  );
  const addRole = async (tableRow, role) => {
    fireEvent.mouseDown(tableRow.querySelector('.ant-select-selector'));
    const option = () => document.querySelector(`.ant-select-dropdown .ant-select-item-option[title="staff:${role}"]`);
    await waitFor(() => expect(option()).toBeTruthy());
    fireEvent.click(option());
  };
  const messageCalls = () => ['success', 'info', 'warning', 'error']
    .flatMap((kind) => message[kind].mock.calls.map(([text]) => [kind, text]));

  const openRoles = async (staffRoles) => {
    staffService.getDeliveryPersons.mockResolvedValue(page([driver(staffRoles)]));
    render(<StaffManagement />, { wrapper: createWrapper() });
    fireEvent.click(screen.getByRole('tab', { name: 'staff:roles' }));
    return row();
  };

  it('shows the published roles, not the list the person came from', async () => {
    expect(tags(await openRoles(['operator']))).toEqual(['staff:operator']);
  });

  it('a left-over profile is listed with no role and is not offered an invite', async () => {
    expect(tags(await openRoles([]))).toEqual([]);

    fireEvent.mouseDown(document.querySelector('.ant-select-selector'));
    const offered = () => [...document.querySelectorAll('.ant-select-dropdown .ant-select-item-option')]
      .map((option) => option.textContent.trim());
    await waitFor(() => expect(offered()).toEqual(['Sardor Alimov (+998901234574)']));
  });

  it('Save is disabled until the roles differ from the published ones', async () => {
    const tableRow = await openRoles(['operator', 'delivery_driver']);
    expect(save(tableRow)).toBeDisabled();

    removeRole(tableRow, 'operator');
    expect(save(tableRow)).toBeEnabled();

    // The same two roles picked in another order are still the published ones, and are shown as published.
    await addRole(tableRow, 'operator');
    expect(tags(tableRow)).toEqual(['staff:operator', 'staff:delivery_driver']);
    expect(save(tableRow)).toBeDisabled();
  });

  it('an emptied select asks for a role and sends nothing', async () => {
    const tableRow = await openRoles(['operator']);
    removeRole(tableRow, 'operator');
    fireEvent.click(save(tableRow));

    expect(messageCalls()).toEqual([['warning', 'Choose at least one role']]);
    expect(staffService.updateStaffRoles).not.toHaveBeenCalled();
  });

  it.each([
    {
      name: 'changed, nothing kept',
      published: ['operator', 'delivery_driver'],
      edit: (tableRow) => removeRole(tableRow, 'operator'),
      sent: ['delivery_driver'],
      answered: answer(['delivery_driver'], true, []),
      expected: ['success', 'Roles updated'],
    },
    {
      name: 'changed, some kept',
      published: ['operator', 'delivery_driver', 'sales_agent'],
      edit: (tableRow) => { removeRole(tableRow, 'operator'); removeRole(tableRow, 'delivery_driver'); },
      sent: ['sales_agent'],
      answered: answer(['delivery_driver', 'sales_agent'], true, ['delivery_driver']),
      expected: ['warning', 'Saved, but these roles stay: staff:delivery_driver. They cannot be taken away here.'],
    },
    {
      name: 'not changed, some kept',
      published: ['operator', 'delivery_driver', 'sales_agent'],
      edit: (tableRow) => { removeRole(tableRow, 'delivery_driver'); removeRole(tableRow, 'sales_agent'); },
      sent: ['operator'],
      answered: answer(['operator', 'delivery_driver', 'sales_agent'], false, ['delivery_driver', 'sales_agent']),
      expected: ['warning', 'Nothing changed. These roles cannot be taken away here: staff:delivery_driver, staff:sales_agent'],
    },
    {
      name: 'not changed, nothing kept',
      published: ['operator'],
      edit: (tableRow) => addRole(tableRow, 'sales_agent'),
      sent: ['operator', 'sales_agent'],
      answered: answer(['operator', 'sales_agent'], false, []),
      expected: ['info', 'Nothing changed'],
    },
  ])('says what the backend answered: $name', async ({ published, edit, sent, answered, expected }) => {
    staffService.updateStaffRoles.mockResolvedValue(answered);
    const tableRow = await openRoles(published);
    await edit(tableRow);
    staffService.getDeliveryPersons.mockResolvedValue(page([driver(answered.data.data.staff_roles)]));
    fireEvent.click(save(tableRow));

    await waitFor(() => expect(messageCalls()).toEqual([expected]));
    expect(staffService.updateStaffRoles.mock.calls).toEqual([[52, sent]]);
    await waitFor(() => expect(save(tableRow)).toBeDisabled());
    expect(messageCalls()).toEqual([expected]);
  });

  it("after a save the row shows the backend's roles again", async () => {
    staffService.updateStaffRoles.mockResolvedValue(answer(['operator', 'delivery_driver'], false, ['delivery_driver']));
    const tableRow = await openRoles(['operator', 'delivery_driver']);
    removeRole(tableRow, 'delivery_driver');
    expect(tags(tableRow)).toEqual(['staff:operator']);

    // The draft stays until the refetched list is in: the row never flashes the old list.
    let finishRefetch;
    staffService.getDeliveryPersons.mockReturnValue(new Promise((resolve) => { finishRefetch = resolve; }));
    fireEvent.click(save(tableRow));
    await waitFor(() => expect(staffService.getDeliveryPersons).toHaveBeenCalledTimes(2));
    expect(tags(tableRow)).toEqual(['staff:operator']);

    finishRefetch(page([driver(['operator', 'delivery_driver'])]));
    await waitFor(() => expect(tags(tableRow)).toEqual(['staff:operator', 'staff:delivery_driver']));
  });

  it('roles picked while the lists are refetched are not thrown away', async () => {
    staffService.updateStaffRoles.mockResolvedValue(answer(['operator'], true, []));
    const tableRow = await openRoles(['operator', 'delivery_driver']);
    removeRole(tableRow, 'delivery_driver');
    let finishRefetch;
    staffService.getDeliveryPersons.mockReturnValue(new Promise((resolve) => { finishRefetch = resolve; }));
    fireEvent.click(save(tableRow));
    await waitFor(() => expect(staffService.getDeliveryPersons).toHaveBeenCalledTimes(2));
    await addRole(tableRow, 'sales_agent');

    finishRefetch(page([driver(['operator'])]));
    await waitFor(() => expect(save(tableRow)).not.toHaveClass('ant-btn-loading'));
    expect(tags(tableRow)).toEqual(['staff:operator', 'staff:sales_agent']);
    expect(save(tableRow)).toBeEnabled();
  });

  it('roles changed back to the published ones are no unsaved edit when the lists are read again', async () => {
    staffService.getSalesAgents.mockResolvedValue(page([{ ...SALES_AGENT, staff_roles: ['operator', 'sales_agent'] }]));
    const tableRow = await openRoles(['operator', 'delivery_driver']);
    removeRole(tableRow, 'operator');
    await addRole(tableRow, 'operator');

    // Another row is saved, and meanwhile somebody else took Aziz's driver role away.
    staffService.updateStaffRoles.mockResolvedValue(answer(['sales_agent'], true, []));
    staffService.getDeliveryPersons.mockResolvedValue(page([driver(['operator'])]));
    const other = await screen.findByRole('row', { name: /Sardor Alimov/ });
    removeRole(other, 'operator');
    fireEvent.click(save(other));

    await waitFor(() => expect(staffService.getDeliveryPersons).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(save(other)).not.toHaveClass('ant-btn-loading'));
    expect(staffService.updateStaffRoles.mock.calls).toEqual([[41, ['sales_agent']]]);
    expect(tags(tableRow)).toEqual(['staff:operator']);
    expect(save(tableRow)).toBeDisabled();
  });

  it('the old roles picked again while a save is still being read back stay an edit', async () => {
    staffService.updateStaffRoles.mockResolvedValue(answer(['operator'], true, []));
    const tableRow = await openRoles(['operator', 'delivery_driver']);
    removeRole(tableRow, 'delivery_driver');
    let finishRefetch;
    staffService.getDeliveryPersons.mockReturnValue(new Promise((resolve) => { finishRefetch = resolve; }));
    fireEvent.click(save(tableRow));
    await waitFor(() => expect(staffService.getDeliveryPersons).toHaveBeenCalledTimes(2));
    await addRole(tableRow, 'delivery_driver');

    finishRefetch(page([driver(['operator'])]));
    await waitFor(() => expect(save(tableRow)).not.toHaveClass('ant-btn-loading'));
    expect(tags(tableRow)).toEqual(['staff:operator', 'staff:delivery_driver']);
    expect(save(tableRow)).toBeEnabled();
  });

  it('a refused save keeps what the admin picked', async () => {
    staffService.updateStaffRoles.mockRejectedValue(new Error('Network Error'));
    const tableRow = await openRoles(['operator', 'delivery_driver']);
    removeRole(tableRow, 'delivery_driver');
    fireEvent.click(save(tableRow));

    await waitFor(() => expect(messageCalls()).toEqual([['error', 'common:error_occurred']]));
    expect(tags(tableRow)).toEqual(['staff:operator']);
    expect(save(tableRow)).toBeEnabled();
  });
});

describe('Cash reconciliation tab report window', () => {
  const pickerInputs = () => [...document.querySelectorAll('.ant-picker-range input')];
  const dayCell = (day) => document.querySelector(`.ant-picker-dropdown td[title="${day}"]`);
  const lastParams = () => staffService.getCashReconciliation.mock.calls.at(-1)[0];
  const cashPayload = (total = 2) => ({
    data: {
      data: {
        start_date: '2026-03-01',
        end_date: '2026-03-07',
        page: 1,
        per_page: 20,
        total,
        report: [],
        sessions: [],
        summary: {},
        grand_total_cash: 0,
      },
    },
  });

  const openCashTab = async () => {
    render(<StaffManagement />, { wrapper: createWrapper() });
    fireEvent.click(screen.getByRole('tab', { name: 'staff:cash_reconciliation' }));
    await waitFor(() => expect(pickerInputs().map((input) => input.value)).toEqual(['2026-03-01', '2026-03-07']));
  };

  it('first asks for the backend default window, then sends exactly the picked dates', async () => {
    staffService.getCashReconciliation.mockResolvedValue(cashPayload());
    await openCashTab();
    // No dates and no `period`: the 7-day default is the backend's decision alone.
    expect(staffService.getCashReconciliation.mock.calls[0][0]).toEqual({ page: 1, per_page: 20 });

    fireEvent.mouseDown(pickerInputs()[0]);
    fireEvent.click(pickerInputs()[0]);
    await waitFor(() => expect(dayCell('2026-03-02')).toBeTruthy());
    fireEvent.click(dayCell('2026-03-02'));
    fireEvent.click(dayCell('2026-03-05'));

    await waitFor(() => expect(lastParams()).toEqual({
      start_date: '2026-03-02',
      end_date: '2026-03-05',
      page: 1,
      per_page: 20,
    }));
  });

  it('pages the session table through the total the backend reports', async () => {
    staffService.getCashReconciliation.mockResolvedValue(cashPayload(45));
    await openCashTab();

    fireEvent.click(await screen.findByTitle('3'));

    await waitFor(() => expect(lastParams()).toEqual({ page: 3, per_page: 20 }));
  });

  it('shows the gross collected and what the driver must hand in, side by side', async () => {
    const payload = cashPayload(1);
    payload.data.data.sessions = [{
      id: 5, driver_name: 'Aziz', session_started_at: '2026-03-02T09:00:00', status: 'open',
      expected_cash: 150000, expected_cash_on_hand: 90000, remaining_cash_to_submit: 90000, declared_cash: null, verified_cash: null,
    }];
    staffService.getCashReconciliation.mockResolvedValue(payload);
    await openCashTab();

    const header = await screen.findByRole('columnheader', { name: 'To hand in' });
    expect(header).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Collected (gross)' })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Expected Cash' })).toBeNull();
    const row = screen.getByRole('row', { name: /Aziz/ });
    expect(within(row).getByText('150,000 UZS')).toBeInTheDocument();
    expect(within(row).getByText('90,000 UZS')).toBeInTheDocument();
  });

  it('reads To hand in from remaining_cash_to_submit and shows Expenses', async () => {
    const payload = cashPayload(1);
    payload.data.data.report = [{
      driver_id: 7, driver_name: 'Aziz', phone: '+998901112233', total_cash_collected: 150000,
      expenses_approved_total: 25000,
    }];
    payload.data.data.sessions = [{
      id: 5, driver_name: 'Aziz', session_started_at: '2026-03-02T09:00:00', status: 'open',
      expected_cash: 150000, expected_cash_on_hand: 420000, remaining_cash_to_submit: 0,
      expenses_approved_total: 30000, declared_cash: null, verified_cash: null,
    }];
    staffService.getCashReconciliation.mockResolvedValue(payload);
    await openCashTab();

    expect((await screen.findAllByRole('columnheader', { name: 'Expenses' })).length).toBe(2);
    const row = screen.getAllByRole('row', { name: /Aziz/ }).at(-1);
    expect(within(row).queryByText('420,000 UZS')).toBeNull();
    const headers = [...row.closest('table').querySelectorAll('thead th')].map((th) => th.textContent);
    const cells = [...row.querySelectorAll('td')].map((td) => td.textContent);
    expect(cells[headers.indexOf('To hand in')]).toBe('0 UZS');
    expect(cells[headers.indexOf('Expenses')]).toBe('30,000 UZS');
    expect(screen.getByText('25,000 UZS')).toBeInTheDocument();
  });
});
