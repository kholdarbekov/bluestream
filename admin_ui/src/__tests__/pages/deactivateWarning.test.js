/**
 * Every Deactivate asks first and lists what the person holds (spec 2026-12-16 R3, §6.7): the driver form's Active
 * switch, the operator form's Status, the sales agent's Active switch and the Users page's Deactivate and Ban. The
 * dialog reads GET /admin/staff/users/<users.id>/holdings and only warns: OK sends the page's own write while the list
 * is loading and when it fails. The only active admin is refused by the write (409 LAST_ADMIN) and worded by the page.
 *
 * Only the axios instance (services/api) is mocked: the real services build every request.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { Modal, message } from 'antd';

import DeliveryPersons from '../../pages/DeliveryPersons';
import Operators from '../../pages/Operators';
import SalesAgents from '../../pages/SalesAgents';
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
// The call sites' English fallbacks, else the key.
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
          <button key={item.key} disabled={item.disabled} onClick={item.onClick} type="button">{item.label}</button>
        ))}
      </div>
    ),
    message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() },
  };
});

vi.setConfig({ testTimeout: 20000 });

const HOLDINGS_URL = '/admin/staff/users/41/holdings';
// api.js stays silent only for the codes the request names.
const HANDLED = {
  handledErrorCodes: [
    'STAFF_DRIVER_HOLDS_STOCK', 'LAST_ADMIN', 'STAFF_FORMER', 'STAFF_ROLE_NEEDS_REMOVAL', 'STAFF_RETURN_REFUSED',
  ],
};
const LAST_ADMIN_COPY = 'This is the only active admin. Make someone else an admin first.';
const UNAVAILABLE = 'Could not check what they still hold';

const DRIVER = {
  id: 14, user_id: 41, full_name: 'Aziz Karimov', phone: '+998901234574', email: null, is_active: true, is_available: true,
  vehicle_type: null, vehicle_number: null, max_concurrent_deliveries: 3, working_hours_start: '09:00',
  working_hours_end: '18:00', total_deliveries: 0, current_active_deliveries: 0, average_rating: 0,
  notifications_muted: false, staff_roles: ['delivery_driver'],
};
const OPERATOR = {
  id: 41, first_name: 'Aziz', last_name: 'Karimov', full_name: 'Aziz Karimov', phone: '+998901234574', email: null,
  status: 'active', staff_roles: ['operator'], telegram_linked: false, last_login: null, created_at: '2026-09-01T00:00:00Z',
};
const AGENT = {
  user_id: 41, full_name: 'Aziz Karimov', first_name: 'Aziz', last_name: 'Karimov', phone: '+998901234574', email: null,
  status: 'active', staff_roles: ['sales_agent'], telegram_linked: false, is_active: true, districts: [],
  weekly_new_outlet_target: 5, employment_type: 'employee', notes: null, outlets_assigned: 3, outlets_active: 2,
  visits_today: 4, orders_today: 2, last_login: null, created_at: '2026-09-01T00:00:00Z',
};
const STAFF_USER = {
  id: 41, first_name: 'Aziz', last_name: 'Karimov', phone: '+998901234574', email: '', user_type: 'individual',
  status: 'active', role: 'delivery_driver', is_staff: true, created_at: '2026-01-01T00:00:00+00:00',
};
const CUSTOMER = { ...STAFF_USER, role: 'customer', is_staff: false };

const page = (items) => ({ data: { success: true, data: { items }, meta: { total: items.length, has_next: false, summary: {} } } });
const holding = (blocks) => async () => ({ data: { success: true, data: { blocks, notes: [] } } });
const refusal = (errorCode, text) => Object.assign(new Error('Request failed with status code 409'), {
  response: { status: 409, data: { success: false, message: text, data: { error_code: errorCode } } },
});

const renderPage = (Page, { row, holdings = holding([]) }) => {
  const lists = new Map([
    ['/admin/staff/delivery-persons', page([row])],
    ['/admin/staff/operators', page([row])],
    ['/admin/staff/sales-agents', page([row])],
    ['/admin/users', page([row])],
  ]);
  api.get.mockImplementation(async (url) => {
    if (url === HOLDINGS_URL) return holdings();
    if (url.endsWith('/holdings')) throw new Error(`holdings asked for the wrong person: ${url}`);
    return lists.get(url) || { data: { success: true, data: {} } };
  });
  api.put.mockResolvedValue({ data: { success: true, data: {} } });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <MemoryRouter><QueryClientProvider client={queryClient}><Page /></QueryClientProvider></MemoryRouter>,
  );
};

const findRow = () => screen.findByRole('row', { name: /\+998901234574/ });
const openEditor = async () => {
  fireEvent.click(within(await findRow()).getByRole('button', { name: /Edit/ }));
  return screen.findByRole('dialog');
};
const save = (editor) => fireEvent.click(within(editor).getByRole('button', { name: /Save/ }));
const driverOff = async () => {
  const editor = await openEditor();
  fireEvent.click(within(editor).getByRole('switch', { name: 'staff:active' }));
  save(editor);
};
const operatorTo = (status) => async () => {
  const editor = await openEditor();
  const item = within(editor).getByText('staff:status', { selector: 'label' }).closest('.ant-form-item');
  fireEvent.mouseDown(item.querySelector('.ant-select-selector'));
  const option = () => document.querySelector(`.ant-select-dropdown .ant-select-item-option[title="staff:${status}"]`);
  await waitFor(() => expect(option()).toBeTruthy());
  fireEvent.click(option());
  save(editor);
};
const agentSwitch = async () => fireEvent.click(within(await findRow()).getByRole('switch'));
const userMenu = (label) => async () => fireEvent.click(within(await findRow()).getByRole('button', { name: label }));

const confirmBox = async () => {
  await waitFor(() => expect(document.querySelector('.ant-modal-confirm')).toBeTruthy());
  return document.querySelector('.ant-modal-confirm');
};
const pressOk = (box) => fireEvent.click(within(box).getAllByRole('button').at(-1));
const holdingsReads = () => api.get.mock.calls.filter(([url]) => url.endsWith('/holdings'));

const DRIVER_BODY = {
  full_name: 'Aziz Karimov', phone: '+998901234574', email: null, vehicle_type: null, vehicle_number: null,
  working_hours_start: '09:00', working_hours_end: '18:00', is_active: false, is_available: true,
};
const operatorBody = (status) => ({
  first_name: 'Aziz', last_name: 'Karimov', phone: '+998901234574', email: null, status, staff_roles: ['operator'],
});
const userBody = (status) => ({ status, reason: 'ui.users.status_changed_by_admin' });

const DRIVER_OFF = { Page: DeliveryPersons, row: DRIVER, act: driverOff, url: '/admin/staff/delivery-persons/14', body: DRIVER_BODY, title: 'Deactivate Aziz Karimov?' };
const OPERATOR_OFF = { Page: Operators, row: OPERATOR, act: operatorTo('inactive'), url: '/admin/staff/operators/41', body: operatorBody('inactive'), title: 'Deactivate Aziz Karimov?' };
const USER_OFF = { Page: Users, row: STAFF_USER, act: userMenu('Deactivate'), url: '/admin/users/41/status', body: userBody('inactive'), title: 'ui.users.change_status_title ui.users.status_inactive?' };
const CASES = [
  ['Delivery persons: the Active switch off', DRIVER_OFF],
  ['Operators: the status to inactive', OPERATOR_OFF],
  ['Operators: the status to banned', { ...OPERATOR_OFF, act: operatorTo('banned'), body: operatorBody('banned') }],
  ['Sales agents: the Active switch off', { Page: SalesAgents, row: AGENT, act: agentSwitch, url: '/admin/staff/sales-agents/41/active', body: { is_active: false }, title: 'Deactivate Aziz Karimov?' }],
  ['Users: Deactivate on staff', USER_OFF],
  ['Users: Ban on staff', { ...USER_OFF, act: userMenu('ui.users.ban'), body: userBody('banned'), title: 'ui.users.change_status_title ui.users.status_banned?' }],
];

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  Modal.destroyAll();
});

it.each(CASES)('%s asks first, lists what they hold and sends the write after OK', async (_name, { Page, row, act, url, body, title }) => {
  renderPage(Page, {
    row,
    holdings: holding([
      { code: 'stops_in_progress', count: 2, amount: null, ids: [7, 9] },
      { code: 'cash_in_hand', count: 1, amount: 340000, ids: [3] },
    ]),
  });
  await act();

  const box = await confirmBox();
  expect(box.querySelector('.ant-modal-confirm-title')).toHaveTextContent(title);
  expect(await within(box).findByText('Still in their name')).toBeInTheDocument();
  expect(within(box).getByText('Stops under way: 2')).toBeInTheDocument();
  expect(within(box).getByText('Cash not settled: 340,000 UZS')).toBeInTheDocument();
  expect(holdingsReads()).toEqual([[HOLDINGS_URL, { callerShowsFailure: true }]]);
  expect(api.put).not.toHaveBeenCalled();

  pressOk(box);
  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  expect(api.put.mock.calls[0]).toStrictEqual([url, body, HANDLED]);
  await waitFor(() => expect(message.success).toHaveBeenCalledTimes(1));
  expect(api.put).toHaveBeenCalledTimes(1);
});

it.each([
  [0, 'Cash session still open, nothing left to hand in'],
  [-5000, 'Handed in 5,000 UZS more than owed'],
])('cash in hand of %s reads "%s"', async (amount, text) => {
  renderPage(SalesAgents, { row: AGENT, holdings: holding([{ code: 'cash_in_hand', count: 1, amount, ids: [3] }]) });
  await agentSwitch();

  const box = await confirmBox();
  expect(await within(box).findByText(text)).toBeInTheDocument();
  expect(within(box).queryByText(/Cash not settled/)).toBeNull();
});

it('shows no list for a person who holds nothing the office must settle', async () => {
  renderPage(SalesAgents, { row: AGENT });
  await agentSwitch();

  const box = await confirmBox();
  await waitFor(() => expect(box.querySelector('.ant-spin')).toBeNull());
  expect(holdingsReads()).toHaveLength(1);
  expect(within(box).getByText(/They lose staff access now/)).toBeInTheDocument();
  expect(within(box).queryByText('Still in their name')).toBeNull();
  expect(within(box).queryByText(UNAVAILABLE)).toBeNull();
});

it('names a person without a name by the phone', async () => {
  renderPage(SalesAgents, { row: { ...AGENT, full_name: '' } });
  await agentSwitch();

  expect((await confirmBox()).querySelector('.ant-modal-confirm-title')).toHaveTextContent('Deactivate +998901234574?');
});

it.each([['Delivery persons', DRIVER_OFF], ['Users', USER_OFF]])(
  '%s: OK sends the write while the list is still loading',
  async (_name, { Page, row, act, url }) => {
    renderPage(Page, { row, holdings: () => new Promise(() => {}) });
    await act();
    const box = await confirmBox();
    await waitFor(() => expect(holdingsReads()).toHaveLength(1));
    pressOk(box);

    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    expect(api.put.mock.calls[0][0]).toBe(url);
  },
);

it('a list that cannot be read says so, and OK still sends the write', async () => {
  renderPage(DeliveryPersons, { row: DRIVER, holdings: async () => { throw new Error('Network Error'); } });
  await driverOff();
  const box = await confirmBox();
  expect(await within(box).findByText(UNAVAILABLE)).toBeInTheDocument();
  expect(api.put).not.toHaveBeenCalled();
  pressOk(box);

  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  expect(api.put.mock.calls[0].slice(0, 2)).toStrictEqual([DRIVER_OFF.url, DRIVER_BODY]);
});

it.each(CASES)('%s: Cancel sends nothing', async (_name, { Page, row, act }) => {
  renderPage(Page, { row });
  await act();
  const box = await confirmBox();
  fireEvent.click(within(box).getByRole('button', { name: /Cancel/ }));

  await waitFor(() => expect(document.querySelector('.ant-modal-confirm')).toBeNull());
  expect(api.put).not.toHaveBeenCalled();
});

it('an edit that leaves the driver active is saved at once, with no dialog', async () => {
  renderPage(DeliveryPersons, { row: DRIVER });
  const editor = await openEditor();
  fireEvent.change(within(editor).getByLabelText('staff:name'), { target: { value: 'Aziz K.' } });
  save(editor);

  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  expect(api.put.mock.calls[0].slice(0, 2)).toStrictEqual([DRIVER_OFF.url, { ...DRIVER_BODY, full_name: 'Aziz K.', is_active: true }]);
  expect(document.querySelector('.ant-modal-confirm')).toBeNull();
  expect(holdingsReads()).toEqual([]);
});

it.each([
  ['a driver who is already off', { Page: DeliveryPersons, row: { ...DRIVER, is_active: false }, act: async () => save(await openEditor()) }],
  ['an operator who is already inactive', { Page: Operators, row: { ...OPERATOR, status: 'inactive' }, act: async () => save(await openEditor()) }],
  ['a sales agent being switched on', { Page: SalesAgents, row: { ...AGENT, is_active: false }, act: agentSwitch }],
])('does not ask for %s', async (_name, { Page, row, act }) => {
  renderPage(Page, { row });
  await act();

  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  expect(document.querySelector('.ant-modal-confirm')).toBeNull();
  expect(holdingsReads()).toEqual([]);
});

it('a customer on the Users page gets the dialog without a holdings read', async () => {
  renderPage(Users, { row: CUSTOMER });
  await userMenu('Deactivate')();
  const box = await confirmBox();
  expect(within(box).getByText('ui.users.change_status_confirm')).toBeInTheDocument();
  pressOk(box);

  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  expect(api.put.mock.calls[0].slice(0, 2)).toStrictEqual([USER_OFF.url, userBody('inactive')]);
  expect(holdingsReads()).toEqual([]);
});

it('activating a staff member on the Users page reads no holdings', async () => {
  renderPage(Users, { row: { ...STAFF_USER, status: 'inactive' } });
  await userMenu('ui.users.activate')();
  pressOk(await confirmBox());

  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  expect(api.put.mock.calls[0].slice(0, 2)).toStrictEqual([USER_OFF.url, userBody('active')]);
  expect(holdingsReads()).toEqual([]);
});

it.each([['Operators', OPERATOR_OFF], ['Users', USER_OFF]])(
  '%s: the only active admin is refused in our words, once',
  async (_name, { Page, row, act }) => {
    renderPage(Page, { row });
    api.put.mockRejectedValueOnce(refusal('LAST_ADMIN', 'This is the only active admin'));
    await act();
    pressOk(await confirmBox());

    await waitFor(() => expect(message.error).toHaveBeenCalledTimes(1));
    expect(message.error).toHaveBeenCalledWith(LAST_ADMIN_COPY);
    expect(api.put.mock.calls[0][2]).toStrictEqual(HANDLED);
  },
);
