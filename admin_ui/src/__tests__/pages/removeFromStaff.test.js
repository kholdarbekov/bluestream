/**
 * Remove from staff (spec 2026-12-16 §5.6, §5.7, §6.7): one dialog behind a button on the driver, operator and sales
 * agent drawers, the Roles tab and the Users row menu. It reads GET /admin/staff/users/<users.id>/departure, which
 * publishes every code, number and permission, and sends POST to the same url.
 *
 * Only the axios instance (services/api) is mocked: the real services build every request.
 */
import React from 'react';
import {
  act, fireEvent, render, screen, waitFor, within,
} from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { message } from 'antd';

import DeliveryPersons from '../../pages/DeliveryPersons';
import Operators from '../../pages/Operators';
import SalesAgents from '../../pages/SalesAgents';
import StaffManagement from '../../pages/StaffManagement';
import Users from '../../pages/Users';
import api from '../../services/api';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('../../components/DeliveryMap', () => ({ default: () => <div data-testid="delivery-map" /> }));
vi.mock('../../components/AddressMapPicker', () => ({ default: () => <div data-testid="address-map-picker" /> }));
vi.mock('../../hooks/useResponsive', () => ({
  default: () => ({
    isMobileDevice: false, isTabletDevice: false, isTouchDevice: false, getFontSize: (mobile, _tablet, desktop) => desktop || mobile,
  }),
}));
// The call sites' English fallbacks (the seed's English, test_ui_staff_translations_seed.py), else the key.
vi.mock('react-i18next', async () => {
  const { loadStaffCatalog, staffT } = await import('../../testing/seededStaffCatalog');
  const t = staffT(loadStaffCatalog(), 'en');
  return { useTranslation: () => ({ t }) };
});
vi.mock('antd', async () => {
  const actual = await vi.importActual('antd');
  return {
    ...actual,
    // The Users page's row menu, drawn open.
    Dropdown: ({ menu, children }) => (
      <div>
        {children}
        {menu?.items?.filter((item) => item?.onClick).map((item) => (
          <button key={item.key} disabled={item.disabled} title={item.title} onClick={item.onClick} type="button" data-danger={Boolean(item.danger)}>
            {item.label}
          </button>
        ))}
      </div>
    ),
    message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() },
  };
});

vi.setConfig({ testTimeout: 30000 });

const URL = '/admin/staff/users/41/departure';
const REMOVE = 'Remove from staff';
const HANDLED = {
  handledErrorCodes: [
    'STAFF_DEPARTURE_REFUSED', 'STAFF_DEPARTURE_BLOCKED', 'STAFF_DEPARTURE_BUSY', 'STAFF_DEPARTURE_OUTLETS_REQUIRED',
    'SALES_PAY_DATE_INVALID', 'SALES_PAY_MONTH_LOCKED', 'SALES_AGENT_PROFILE_REQUIRED', 'SALES_PAY_SELF_DECISION',
  ],
};
const REFUSAL_TEXT = new Map([
  ['self', 'You cannot remove yourself.'],
  ['last_admin', 'This is the only active admin.'],
  ['admin_only', 'Only an admin can remove this person.'],
]);

const PHONE = '+998901234574';
const DRIVER = {
  id: 14, user_id: 41, full_name: 'Aziz Karimov', phone: PHONE, email: null, is_active: true, is_available: true,
  vehicle_type: null, vehicle_number: null, working_hours_start: '09:00', working_hours_end: '18:00',
  total_deliveries: 0, current_active_deliveries: 0, average_rating: 0, notifications_muted: false,
  staff_roles: ['delivery_driver'], removal_refusal: null,
};
const OPERATOR = {
  id: 41, first_name: 'Aziz', last_name: 'Karimov', full_name: 'Aziz Karimov', phone: PHONE, email: null,
  status: 'active', staff_roles: ['operator'], last_login: null, created_at: '2026-09-01T00:00:00Z', removal_refusal: null,
};
const AGENT = {
  user_id: 41, full_name: 'Aziz Karimov', phone: PHONE, email: null, status: 'active', staff_roles: ['sales_agent'],
  telegram_linked: false, is_active: true, districts: [], weekly_new_outlet_target: 5, employment_type: 'employee',
  notes: null, outlets_assigned: 3, outlets_active: 2, visits_today: 4, orders_today: 2, removal_refusal: null,
};
const STAFF_USER = {
  id: 41, first_name: 'Aziz', last_name: 'Karimov', phone: PHONE, email: '', user_type: 'individual', status: 'active',
  role: 'delivery_driver', is_staff: true, created_at: '2026-01-01T00:00:00+00:00', removal_refusal: null,
};

const NO_PAY = { needed: false, default: null, earliest: null, kept: null, clears_start: null };
// `StaffDepartureService._preview`.
const preview = (over = {}) => ({
  user: {
    id: 41, full_name: 'Aziz Karimov', name: 'Aziz Karimov', phone: PHONE, status: 'active', roles: ['delivery_driver'],
  },
  refusal: null,
  can_remove: true,
  blocks: [],
  settles: [],
  notes: [],
  outlets: { count: 0, agents: [] },
  last_working_day: NO_PAY,
  customer_type_after: { user_type: 'individual', company_name: null, tax_id: null },
  status_after: 'active',
  ...over,
});
const holding = (code, over = {}) => ({ code, count: 1, amount: null, ids: [7], ...over });
const blocked = (...blocks) => preview({ can_remove: false, blocks });

const ok = (data) => ({ data: { success: true, data } });
const page = (items) => ({ data: { success: true, data: { items }, meta: { total: items.length, has_next: false, summary: {} } } });
const removed = (releasedOutletIds = []) => ok({
  departure: { id: 3, user_id: 41, settled: { items: [], outlets_to: null, released_outlet_ids: releasedOutletIds } },
});
// `handle_api_exception`: the code and the details at the top of the body.
const refusal = (status, errorCode, details) => Object.assign(new Error(`Request failed with status code ${status}`), {
  response: { status, data: { success: false, message: 'The backend sentence', error_code: errorCode, details } },
});

const DRIVERS = '/admin/staff/delivery-persons';
const OPERATORS = '/admin/staff/operators';
const AGENTS = '/admin/staff/sales-agents';
const USERS = '/admin/users';
const PLACES = new Map([
  ['Delivery persons', { Page: DeliveryPersons, list: DRIVERS, row: DRIVER, drawer: 'View' }],
  ['Operators', { Page: Operators, list: OPERATORS, row: OPERATOR, drawer: 'View' }],
  ['Sales agents', { Page: SalesAgents, list: AGENTS, row: AGENT, drawer: 'Aziz Karimov' }],
  ['Roles tab', { Page: StaffManagement, list: DRIVERS, row: DRIVER }],
  ['Users', { Page: Users, list: USERS, row: STAFF_USER }],
]);

// `previews` answers the departure reads in turn, the last one for ever.
const renderPlace = ({ place = 'Delivery persons', row = {}, previews = [preview()] } = {}) => {
  const { Page, list, row: base } = PLACES.get(place);
  const queue = [...previews];
  const lists = new Map([DRIVERS, OPERATORS, AGENTS, USERS].map((url) => [url, page(url === list ? [{ ...base, ...row }] : [])]));
  api.get.mockImplementation(async (url) => {
    if (url === URL) {
      const next = queue.length > 1 ? queue.shift() : queue[0];
      if (next instanceof Error) throw next;
      return ok(next);
    }
    if (url.endsWith('/departure')) throw new Error(`departure asked for the wrong person: ${url}`);
    // The drawer's detail carries no `removal_refusal`.
    if (url === `${DRIVERS}/14`) return ok({ delivery_person: { ...DRIVER, removal_refusal: undefined } });
    return lists.get(url) || ok({});
  });
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><Page /></QueryClientProvider>
    </MemoryRouter>,
  );
  return { list, emptyList: () => lists.set(list, page([])) };
};

const getsOf = (url) => api.get.mock.calls.filter(([called]) => called === url);
const findRow = () => screen.findByRole('row', { name: /\+998901234574/ });
// Where the button of `place` is: the open drawer, or the row.
const openPlace = async (place) => {
  if (place === 'Roles tab') fireEvent.click(await screen.findByRole('tab', { name: 'staff:roles' }));
  const row = await findRow();
  const { drawer } = PLACES.get(place);
  if (!drawer) return row;
  fireEvent.click(within(row).getByText(drawer));
  await waitFor(() => expect(document.querySelector('.ant-drawer-body .ant-descriptions')).toBeTruthy());
  return document.querySelector('.ant-drawer-body');
};
const modal = () => document.querySelector('.ant-modal');
const openDialog = async (options = {}) => {
  const rendered = renderPlace(options);
  const where = await openPlace(options.place || 'Delivery persons');
  fireEvent.click(within(where).getByRole('button', { name: REMOVE }));
  await waitFor(() => expect(modal()).toBeTruthy());
  return { ...rendered, dialog: within(modal()) };
};
const ready = async (dialog) => dialog.findByLabelText('Reason');
const removeButton = (dialog) => dialog.getByRole('button', { name: REMOVE });
const typeReason = (dialog, value = 'Left the job') => fireEvent.change(dialog.getByLabelText('Reason'), { target: { value } });
const pick = async (dialog, title) => {
  fireEvent.mouseDown(dialog.getByRole('combobox'));
  const option = () => document.querySelector(`.ant-select-dropdown .ant-select-item-option[title="${title}"]`);
  await waitFor(() => expect(option()).toBeTruthy());
  fireEvent.click(option());
};
const bodies = () => api.post.mock.calls.map(([, body]) => body);
const settle = () => act(async () => { await new Promise((resolve) => { setTimeout(resolve, 0); }); });

beforeEach(() => {
  vi.clearAllMocks();
  api.post.mockResolvedValue(removed());
});

it('the driver drawer asks for users.id', async () => {
  const { dialog } = await openDialog();
  expect(await dialog.findByText('Afterwards: an ordinary customer (individual).')).toBeInTheDocument();

  expect(getsOf(URL)).toEqual([[URL, { callerShowsFailure: true }]]);
  expect(api.get.mock.calls.filter(([url]) => url.includes('/users/14/'))).toEqual([]);
  expect(modal().querySelector('.ant-modal-title')).toHaveTextContent('Remove Aziz Karimov from staff');
});

it('a driver with work cannot be removed, and Refresh keeps what was typed', async () => {
  const { dialog } = await openDialog({
    previews: [
      blocked(holding('stops_in_progress', { count: 2, ids: [3, 4] }), holding('cash_in_hand', { amount: 340000 })),
      preview(),
    ],
  });
  expect(await dialog.findByText('Settle these first')).toBeInTheDocument();
  const line = (text) => dialog.getByText((_, node) => node.tagName === 'LI' && node.textContent.startsWith(text));
  for (const [text, href] of [
    ['Stops under way: 2', '/delivery/dispatch'],
    ['Cash not settled: 340,000 UZS', '/delivery/reports?session=7'],
  ]) {
    const link = within(line(text)).getByRole('link');
    expect(link).toHaveAttribute('href', href);
    expect(link).toHaveAttribute('target', '_blank');
  }
  typeReason(dialog);
  expect(removeButton(dialog)).toBeDisabled();

  fireEvent.click(dialog.getByRole('button', { name: 'Refresh' }));
  await waitFor(() => expect(removeButton(dialog)).toBeEnabled());
  expect(dialog.getByLabelText('Reason')).toHaveValue('Left the job');
  expect(dialog.queryByText('Settle these first')).toBeNull();
  expect(getsOf(URL)).toHaveLength(2);
});

it.each([
  ['stops_in_progress', '/delivery/dispatch', 'Open dispatch'],
  ['claims_pending', '/delivery/expenses?id=7', 'Open expenses'],
  ['cash_in_hand', '/delivery/reports?session=7', 'Open cash'],
  ['cash_unchecked', '/delivery/reports?session=7', 'Open cash'],
  ['bottle_transfer_open', '/delivery/bottles?tab=transfers&driver=41', 'Open bottles'],
  ['trip_open', '/delivery/bottles?tab=sessions&driver=41', 'Open bottles'],
  ['stock_transfer_pending', '/delivery/van-stock?transfer=7', 'Open van stock'],
  ['van_stock_held', '/delivery/van-stock', 'Open van stock'],
  ['recount_pending', '/delivery/van-stock?count=7', 'Open van stock'],
  ['stock_case_open', '/delivery/van-stock?case=7', 'Open van stock'],
  ['customer_type_linked', '/users?user_id=7', 'Open the account'],
])('each block opens its page: %s', async (code, href, label) => {
  const { dialog } = await openDialog({ previews: [blocked(holding(code, { count: 2, amount: 5000, ids: [7, 9] }))] });
  const link = await dialog.findByRole('link', { name: label });
  expect(link).toHaveAttribute('href', href);
  expect(link).toHaveAttribute('target', '_blank');
});

it('lists what is settled, what stays open and what the account becomes', async () => {
  const { dialog } = await openDialog({
    previews: [preview({
      user: {
        id: 41, full_name: null, name: PHONE, phone: PHONE, status: 'inactive', roles: ['manager', 'admin', 'operator'],
      },
      settles: [
        ...['stops_assigned', 'tryout_tasks', 'outlets'].map((code) => holding(code, { count: 3 })),
        ...['co_trip', 'cash_session_empty', 'open_visit', 'employment', 'profiles', 'something_new'].map((code) => holding(code)),
      ],
      notes: [
        holding('pay_owed', { amount: 120000 }), holding('pay_owed', { amount: -45000 }),
        ...['penalties_undecided', 'agent_orders_waiting', 'stock_answers_waiting', 'something_new'].map((code) => holding(code, { count: 2 })),
      ],
      customer_type_after: { user_type: 'individual', company_name: 'Oqtepa LLC', tax_id: '301234567' },
    })],
  });
  await ready(dialog);

  expect(modal().querySelector('.ant-modal-title')).toHaveTextContent(`Remove ${PHONE} from staff`);
  expect(dialog.getByText('Manager, Admin, staff:operator')).toBeInTheDocument();
  expect(dialog.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
    'Stops not picked up, back to the pool: 3', 'Try-out tasks, opened to all drivers: 3', 'Shops to hand over: 3',
    "They leave a colleague's trip", 'The empty cash session is closed', 'The open shop visit is ended',
    'Sales pay ends on the last working day', 'Work profiles are switched off and kept',
    'Pay we owe them: 120,000 UZS', 'They owe us: 45,000 UZS', 'Penalties to decide: 2',
    'Orders waiting for approval: 2', 'Van counts and loads waiting for their answer: 2',
  ]);
  for (const text of [
    'Happens automatically', 'Also open, does not block', 'Afterwards: an ordinary customer (individual).',
    'Their logins end now. Orders, AquaCoins and history stay.',
    'This account has company details (Oqtepa LLC, 301234567). The next edit of an individual customer clears them. A copy stays in the removal record.',
    'The account is inactive now and becomes active, so they can order.',
  ]) expect(dialog.getByText(text)).toBeInTheDocument();
});

it('a banned company account stays banned', async () => {
  const { dialog } = await openDialog({
    previews: [preview({
      user: { ...preview().user, status: 'banned' },
      status_after: 'banned',
      customer_type_after: { user_type: 'entity', company_name: null, tax_id: null },
    })],
  });
  expect(await dialog.findByText('Afterwards: an ordinary customer (company).')).toBeInTheDocument();
  expect(dialog.getByText('The account is banned and stays banned.')).toBeInTheDocument();
  expect(dialog.queryByText(/company details|becomes active/)).toBeNull();
});

it('a person a colleague has just removed: one request, one plain sentence', async () => {
  const { dialog } = await openDialog({
    previews: [preview(), preview({ refusal: 'not_staff', can_remove: false, user: { ...preview().user, roles: [] } })],
  });
  await ready(dialog);
  typeReason(dialog);
  api.post.mockRejectedValue(refusal(403, 'STAFF_DEPARTURE_REFUSED', { reason: 'not_staff' }));
  const button = removeButton(dialog);
  fireEvent.click(button);
  fireEvent.click(button);

  await waitFor(() => expect(dialog.queryByRole('button', { name: REMOVE })).toBeNull());
  expect(dialog.getAllByText('This person is not staff.')).toHaveLength(1);
  expect(dialog.queryByLabelText('Reason')).toBeNull();
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(getsOf(URL)).toHaveLength(2);
  expect(message.error).not.toHaveBeenCalled();
  expect(message.success).not.toHaveBeenCalled();
});

it.each([[true, 0], [false, 1]])('a driver: stop_reminders %s', async (stopReminders, clicks) => {
  const { dialog } = await openDialog();
  await ready(dialog);
  expect(removeButton(dialog)).toBeDisabled();
  typeReason(dialog, '  ab ');
  expect(removeButton(dialog)).toBeDisabled();
  expect(dialog.getByText('Write at least 3 characters')).toBeInTheDocument();
  typeReason(dialog, '  Left the job ');
  const box = dialog.getByRole('checkbox', { name: "Don't send customer reminders" });
  expect(box).toBeChecked();
  for (let n = 0; n < clicks; n += 1) fireEvent.click(box);
  fireEvent.click(removeButton(dialog));

  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
  expect(api.post.mock.calls[0]).toStrictEqual([URL, { reason: 'Left the job', stop_reminders: stopReminders }, HANDLED]);
});

describe('an agent with shops and pay', () => {
  const AGENT_PREVIEW = preview({
    user: { ...preview().user, roles: ['sales_agent'] },
    outlets: {
      count: 3,
      agents: [
        { user_id: 52, full_name: 'Sardor Alimov', name: 'Sardor Alimov' },
        { user_id: 53, full_name: null, name: '+998901234599' },
      ],
    },
    last_working_day: { needed: true, default: '2026-12-16', earliest: '2026-12-05', kept: null, clears_start: null },
  });
  const openAgent = async (previews = [AGENT_PREVIEW]) => {
    const opened = await openDialog({ place: 'Sales agents', previews });
    await ready(opened.dialog);
    typeReason(opened.dialog);
    return opened;
  };

  it.each([['No agent', null], ['Sardor Alimov', 52], ['+998901234599', 53]])('the shops go to %s', async (title, outletsTo) => {
    const { dialog } = await openAgent();
    expect(removeButton(dialog)).toBeDisabled();
    await pick(dialog, title);
    const options = [...document.querySelectorAll('.ant-select-dropdown .ant-select-item-option')].map((option) => option.title);
    expect(options).toEqual(['Sardor Alimov', '+998901234599', 'No agent']);
    await waitFor(() => expect(removeButton(dialog)).toBeEnabled());
    fireEvent.click(removeButton(dialog));

    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    expect(bodies()).toStrictEqual([
      { reason: 'Left the job', stop_reminders: true, last_working_day: '2026-12-16', outlets_to: outletsTo },
    ]);
  });

  it('only the published days can be picked', async () => {
    const { dialog } = await openAgent();
    await pick(dialog, 'No agent');
    const input = dialog.getByLabelText('Last working day');
    expect(input).toHaveValue('16.12.2026');
    fireEvent.mouseDown(input);
    fireEvent.click(input);
    const cell = (day) => document.querySelector(`.ant-picker-dropdown td[title="${day}"]`);
    await waitFor(() => expect(cell('2026-12-05')).toBeTruthy());
    const disabled = ['2026-12-04', '2026-12-05', '2026-12-16', '2026-12-17']
      .map((day) => cell(day).classList.contains('ant-picker-cell-disabled'));
    expect(disabled).toEqual([true, false, false, true]);

    fireEvent.click(cell('2026-12-05').querySelector('.ant-picker-cell-inner'));
    fireEvent.click(removeButton(dialog));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    expect(bodies()[0].last_working_day).toBe('2026-12-05');
  });

  it('an agent who can no longer take the shops has to be replaced', async () => {
    const left = { ...AGENT_PREVIEW, outlets: { count: 3, agents: [AGENT_PREVIEW.outlets.agents[1]] } };
    const { dialog } = await openAgent([AGENT_PREVIEW, left]);
    await pick(dialog, 'Sardor Alimov');
    api.post.mockRejectedValueOnce(refusal(400, 'SALES_AGENT_PROFILE_REQUIRED'));
    fireEvent.click(removeButton(dialog));

    expect(await dialog.findByText('This agent cannot take the shops. Choose another one.')).toBeInTheDocument();
    await waitFor(() => expect(getsOf(URL)).toHaveLength(2));
    await waitFor(() => expect(dialog.getByText('Choose an agent, or No agent')).toBeInTheDocument());
    expect(removeButton(dialog)).toBeDisabled();
    expect(dialog.getByLabelText('Reason')).toHaveValue('Left the job');
  });
});

it.each([
  ['kept', { kept: '2026-11-30' }, 'Their employment already ended on 30.11.2026.'],
  ['clears_start', { clears_start: '2027-01-04' }, 'Their start date (04.01.2027) is cleared, so no day is paid.'],
])('last working day, %s: a sentence, no picker and no key', async (_name, day, text) => {
  const { dialog } = await openDialog({ previews: [preview({ last_working_day: { ...NO_PAY, ...day } })] });
  expect(await dialog.findByText(text)).toBeInTheDocument();
  expect(modal().querySelector('.ant-picker')).toBeNull();
  typeReason(dialog);
  fireEvent.click(removeButton(dialog));

  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
  expect(bodies()).toStrictEqual([{ reason: 'Left the job', stop_reminders: true }]);
});

it("a manager's preview hides the pay set-up: nothing about the last day, and the removal still works", async () => {
  // `StaffDepartureService._last_working_day(show_pay=False)`: what a manager reads, whoever the person is.
  const { dialog } = await openDialog({ previews: [preview({ last_working_day: NO_PAY })] });
  await ready(dialog);
  expect(dialog.queryByLabelText('Last working day')).toBeNull();
  expect(modal().querySelector('.ant-picker')).toBeNull();
  expect(dialog.queryByText(/employment already ended|start date/)).toBeNull();
  typeReason(dialog);
  fireEvent.click(removeButton(dialog));

  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
  expect(bodies()).toStrictEqual([{ reason: 'Left the job', stop_reminders: true }]);
});

it('409 BLOCKED shows the new list without another read', async () => {
  const { dialog } = await openDialog();
  await ready(dialog);
  typeReason(dialog);
  api.post.mockRejectedValueOnce(refusal(409, 'STAFF_DEPARTURE_BLOCKED', { departure: blocked(holding('trip_open')) }));
  fireEvent.click(removeButton(dialog));

  expect(await dialog.findByText('Something new is in their name. The list is updated.')).toBeInTheDocument();
  expect(dialog.getByText(/Open bottle trips: 1/)).toBeInTheDocument();
  expect(removeButton(dialog)).toBeDisabled();
  expect(dialog.getByLabelText('Reason')).toHaveValue('Left the job');
  await settle();
  expect(getsOf(URL)).toHaveLength(1);
});

it('409 BUSY says so once and keeps the form', async () => {
  const { dialog } = await openDialog();
  await ready(dialog);
  typeReason(dialog);
  api.post.mockRejectedValueOnce(refusal(409, 'STAFF_DEPARTURE_BUSY', { reason: 'rows' }));
  fireEvent.click(removeButton(dialog));

  const busy = 'Their work is changing right now. Nothing was changed. Try again in a moment.';
  expect(await dialog.findAllByText(busy)).toHaveLength(1);
  expect(dialog.getByLabelText('Reason')).toHaveValue('Left the job');
  expect(getsOf(URL)).toHaveLength(1);

  fireEvent.click(removeButton(dialog));
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2));
  expect(bodies()[1]).toStrictEqual(bodies()[0]);
});

it.each([
  [400, 'STAFF_DEPARTURE_OUTLETS_REQUIRED', 'Choose an agent, or No agent'],
  [400, 'SALES_PAY_DATE_INVALID', 'This day cannot be used. The month may already be approved. Choose another day.'],
  [409, 'SALES_PAY_MONTH_LOCKED', 'This day cannot be used. The month may already be approved. Choose another day.'],
  [403, 'SALES_PAY_SELF_DECISION', 'This changes your own pay. Another manager or an admin must do it.'],
])('%s %s is worded once and the preview is read again', async (status, code, text) => {
  const { dialog } = await openDialog();
  await ready(dialog);
  typeReason(dialog);
  api.post.mockRejectedValueOnce(refusal(status, code));
  fireEvent.click(removeButton(dialog));

  expect(await dialog.findAllByText(text)).toHaveLength(1);
  await waitFor(() => expect(getsOf(URL)).toHaveLength(2));
  expect(dialog.queryByText('The backend sentence')).toBeNull();
});

it('a preview that cannot be read says so, and Refresh reads it again', async () => {
  const { dialog } = await openDialog({ previews: [new Error('Network Error'), preview()] });
  expect(await dialog.findByText('Could not load what they hold')).toBeInTheDocument();
  expect(removeButton(dialog)).toBeDisabled();

  fireEvent.click(dialog.getByRole('button', { name: 'Refresh' }));
  await ready(dialog);
  expect(dialog.queryByText('Could not load what they hold')).toBeNull();
});

it('success closes the drawer and reads the list again', async () => {
  const { dialog, list } = await openDialog();
  await ready(dialog);
  typeReason(dialog);
  const before = getsOf(list).length;
  fireEvent.click(removeButton(dialog));

  await waitFor(() => expect(message.success).toHaveBeenCalledTimes(1));
  expect(message.success).toHaveBeenCalledWith('Aziz Karimov is no longer staff');
  await waitFor(() => expect(document.querySelector('.ant-drawer-open')).toBeNull());
  expect(modal()).toBeNull();
  await waitFor(() => expect(getsOf(list).length).toBe(before + 1));
});

it('released shops: the Roles tab keeps the answer until the dialog is closed, then reads the lists', async () => {
  const { dialog, list, emptyList } = await openDialog({
    place: 'Roles tab',
    previews: [preview({ outlets: { count: 2, agents: [] } })],
  });
  await ready(dialog);
  typeReason(dialog);
  await pick(dialog, 'No agent');
  api.post.mockResolvedValueOnce(removed([5, 6]));
  emptyList();
  const before = getsOf(list).length;
  fireEvent.click(removeButton(dialog));

  expect(await dialog.findByText('Shops left without an agent: 2')).toBeInTheDocument();
  expect(dialog.getByText('Aziz Karimov is no longer staff')).toBeInTheDocument();
  const link = dialog.getByRole('link', { name: 'Show these shops' });
  expect(link).toHaveAttribute('href', '/sales/outlets?no_agent=true');
  expect(link).toHaveAttribute('target', '_blank');
  expect(dialog.queryByRole('button', { name: REMOVE })).toBeNull();
  await settle();
  expect(getsOf(list)).toHaveLength(before);

  fireEvent.click(modal().querySelector('.ant-modal-footer button'));
  await waitFor(() => expect(getsOf(list)).toHaveLength(before + 1));
  await waitFor(() => expect(modal()).toBeNull());
  await waitFor(() => expect(screen.queryByRole('row', { name: /\+998901234574/ })).toBeNull());
});

it('the Users menu opens the dialog for that account, as its last and red item', async () => {
  renderPlace({ place: 'Users' });
  const row = await findRow();
  const item = within(row).getAllByRole('button').at(-1);
  expect(item).toHaveTextContent(REMOVE);
  expect(item).toHaveAttribute('data-danger', 'true');
  fireEvent.click(item);

  await waitFor(() => expect(modal()).toBeTruthy());
  const dialog = within(modal());
  await ready(dialog);
  typeReason(dialog);
  const before = getsOf(USERS).length;
  fireEvent.click(removeButton(dialog));
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
  expect(api.post.mock.calls[0][0]).toBe(URL);
  await waitFor(() => expect(modal()).toBeNull());
  await waitFor(() => expect(getsOf(USERS)).toHaveLength(before + 1));
});

describe('the button follows the published code', () => {
  const cases = [...PLACES.keys()].flatMap((place) => [
    [place, 'missing', undefined], [place, 'not_staff', 'not_staff'], [place, 'self', 'self'],
    [place, 'last_admin', 'last_admin'], [place, 'admin_only', 'admin_only'], [place, 'null', null],
  ]);

  it.each(cases)('%s, %s', async (place, _name, code) => {
    renderPlace({ place, row: { removal_refusal: code } });
    const where = within(await openPlace(place));
    if (code === undefined || code === 'not_staff') {
      expect(where.queryByRole('button', { name: REMOVE })).toBeNull();
      return;
    }
    const button = where.getByRole('button', { name: REMOVE });
    if (code === null) {
      expect(button).toBeEnabled();
      return;
    }
    expect(button).toBeDisabled();
    const reason = REFUSAL_TEXT.get(code);
    if (place === 'Users') {
      expect(button).toHaveAttribute('title', reason);
      return;
    }
    fireEvent.pointerEnter(button.parentElement);
    fireEvent.mouseEnter(button.parentElement);
    expect(await screen.findByText(reason)).toBeInTheDocument();
  });
});
