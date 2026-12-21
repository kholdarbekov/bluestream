/**
 * The refusals of the older staff forms that send the admin to another door (spec 2026-12-16 §5.9, §6.5): former staff
 * come back only through Return to staff, a role leaves only through Remove from staff, and a sales agent whose month
 * is approved cannot be one again. Every staff write names the codes in `handledErrorCodes`, so api.js stays silent,
 * and the page says them in its own words: one refusal, one message.
 *
 * Only the axios instance (services/api) is mocked: the real staffService builds every request.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { Modal, message } from 'antd';

import DeliveryPersons from '../../pages/DeliveryPersons';
import Operators from '../../pages/Operators';
import SalesAgents from '../../pages/SalesAgents';
import StaffManagement from '../../pages/StaffManagement';
import api from '../../services/api';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('../../components/DeliveryMap', () => ({ default: () => <div data-testid="delivery-map" /> }));
// The call sites' English fallbacks (the seed's English, test_ui_staff_translations_seed.py), else the key. The role
// names have no fallback in the code, so their seeded English is here.
vi.mock('react-i18next', async () => {
  const { loadStaffCatalog, staffT } = await import('../../testing/seededStaffCatalog');
  const roles = new Map([['staff:operator', 'Operator'], ['staff:delivery_driver', 'Driver'], ['staff:sales_agent', 'Sales agent']]);
  const base = staffT(loadStaffCatalog(), 'en');
  const t = (key, ...rest) => roles.get(key) ?? base(key, ...rest);
  return { useTranslation: () => ({ t }) };
});
vi.mock('antd', async () => {
  const actual = await vi.importActual('antd');
  return { ...actual, message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() } };
});

vi.setConfig({ testTimeout: 30000 });

const ACCOUNT_CODES = ['LAST_ADMIN', 'STAFF_FORMER', 'STAFF_ROLE_NEEDS_REMOVAL', 'STAFF_RETURN_REFUSED'];
const FORMER_TEXT = 'Aziz K. is former staff. Use Return to staff on the Former staff tab.';

const PHONE = '+998901234574';
const DRIVER = {
  id: 14, user_id: 41, full_name: 'Aziz K.', phone: PHONE, email: null, is_active: true, is_available: true,
  vehicle_type: null, vehicle_number: null, working_hours_start: '09:00', working_hours_end: '18:00',
  total_deliveries: 0, current_active_deliveries: 0, average_rating: 0, notifications_muted: false,
  staff_roles: ['delivery_driver', 'operator'], removal_refusal: null,
};
const OPERATOR = {
  id: 41, first_name: 'Aziz', last_name: 'K.', full_name: 'Aziz K.', phone: PHONE, email: null, status: 'active',
  staff_roles: ['operator'], last_login: null, created_at: '2026-09-01T00:00:00Z', removal_refusal: null,
};
const AGENT = {
  user_id: 41, full_name: 'Aziz K.', phone: PHONE, email: null, status: 'active', staff_roles: ['sales_agent'],
  telegram_linked: false, is_active: false, districts: [], weekly_new_outlet_target: 5, employment_type: 'employee',
  notes: null, outlets_assigned: 0, outlets_active: 0, visits_today: 0, orders_today: 0, removal_refusal: null,
};

const DRIVERS = '/admin/staff/delivery-persons';
const OPERATORS = '/admin/staff/operators';
const AGENTS = '/admin/staff/sales-agents';
const INVITE = '/admin/staff/invite-link';
const ROLES = '/admin/staff/users/41/roles';

const page = (items) => ({ data: { success: true, data: { items }, meta: { total: items.length, has_next: false, summary: {} } } });
const SENTENCE = 'The backend sentence';
const rejected = (status, data) => Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data } });
// admin.py's staff routes (`_staff_conflict_response`): the code and the details under `data`.
const underData = (code, details) => rejected(409, { success: false, message: SENTENCE, data: { error_code: code, details } });
// The sales agent routes (`handle_api_exception`), and every 403: both at the top of the body.
const atTheTop = (code, details, status = 409) => rejected(status, { success: false, message: SENTENCE, error_code: code, details });

const renderPage = (Page, lists, refusal) => {
  api.get.mockImplementation(async (url) => {
    if ([DRIVERS, OPERATORS, AGENTS].includes(url)) return page(lists.get(url) || []);
    return { data: { success: true, data: {} } };
  });
  api.post.mockRejectedValue(refusal);
  api.put.mockRejectedValue(refusal);
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><Page /></QueryClientProvider>
    </MemoryRouter>,
  );
};

const findRow = () => screen.findByRole('row', { name: /\+998901234574/ });
const inRow = async (name) => fireEvent.click(within(await findRow()).getByRole('button', { name }));
const typeInto = (dialog, label, value) => fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
const saveDialog = (dialog) => fireEvent.click(within(dialog).getByRole('button', { name: /Save/ }));
const create = async (button, fields) => {
  await findRow();
  fireEvent.click(screen.getByRole('button', { name: button }));
  const dialog = await screen.findByRole('dialog');
  fields.forEach(([label, value]) => typeInto(dialog, label, value));
  saveDialog(dialog);
};
const edit = async () => {
  await inRow(/Edit/);
  saveDialog(await screen.findByRole('dialog'));
};
const pickOption = async (select, text) => {
  fireEvent.mouseDown(select.querySelector('.ant-select-selector'));
  const option = () => [...document.querySelectorAll('.ant-select-dropdown .ant-select-item-option')]
    .find((element) => element.textContent.trim() === text);
  await waitFor(() => expect(option()).toBeTruthy());
  fireEvent.click(option());
};

const openRoles = async () => {
  fireEvent.click(await screen.findByRole('tab', { name: 'staff:roles' }));
  return findRow();
};
const addRole = (row, role) => pickOption(row.querySelector('.ant-select'), role);
const dropRole = (row, role) => fireEvent.click(
  within(row).getByText(role).closest('.ant-select-selection-item').querySelector('.ant-select-selection-item-remove'),
);
const saveRoles = (row) => fireEvent.click(within(row).getByRole('button', { name: /Save/ }));
const shownRoles = (row) => [...row.querySelectorAll('.ant-select-selection-item')].map((tag) => tag.textContent);

// The only message the admin sees; `sent` is the one request, `[url, body, config]`.
const refusedWith = async (method, text) => {
  await waitFor(() => expect(message.error).toHaveBeenCalled());
  expect(message.error.mock.calls).toEqual([[text]]);
  expect(api.post.mock.calls.length + api.put.mock.calls.length).toBe(1);
  const [sent] = api[method].mock.calls;
  expect(sent[2].handledErrorCodes).toEqual(expect.arrayContaining(ACCOUNT_CODES));
  return sent;
};

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  Modal.destroyAll();
});

it.each([
  {
    name: 'create driver', Page: DeliveryPersons, list: DRIVERS, row: DRIVER, answer: underData, sent: ['post', DRIVERS],
    act: () => create(/staff:add_delivery_person/, [['staff:name', 'Aziz K.'], ['staff:phone', PHONE]]),
  },
  {
    name: 'mute', Page: DeliveryPersons, list: DRIVERS, row: DRIVER, answer: underData, sent: ['put', `${DRIVERS}/14/mute`],
    act: async () => fireEvent.click(within(await findRow()).getByRole('switch')),
  },
  {
    name: 'driver invite', Page: DeliveryPersons, list: DRIVERS, row: DRIVER, answer: underData, sent: ['post', INVITE],
    act: () => inRow(/staff:invite/),
  },
  {
    name: 'create operator', Page: Operators, list: OPERATORS, row: OPERATOR, answer: underData, sent: ['post', OPERATORS],
    act: () => create(/staff:add_operator/, [['staff:first_name', 'Aziz'], ['staff:phone', PHONE]]),
  },
  {
    name: 'update operator', Page: Operators, list: OPERATORS, row: OPERATOR, answer: underData, sent: ['put', `${OPERATORS}/41`],
    act: edit,
  },
  {
    name: 'operator invite', Page: Operators, list: OPERATORS, row: OPERATOR, answer: underData, sent: ['post', INVITE],
    act: () => inRow(/staff:invite/),
  },
  {
    name: 'create agent', Page: SalesAgents, list: AGENTS, row: AGENT, answer: atTheTop, sent: ['post', AGENTS],
    act: () => create(/Add sales agent/, [['Name', 'Aziz K.'], ['Phone', PHONE]]),
  },
  {
    name: 'update agent', Page: SalesAgents, list: AGENTS, row: AGENT, answer: atTheTop, sent: ['put', `${AGENTS}/41`],
    act: edit,
  },
  {
    name: 'agent switch', Page: SalesAgents, list: AGENTS, row: AGENT, answer: atTheTop, sent: ['put', `${AGENTS}/41/active`],
    act: async () => fireEvent.click(within(await findRow()).getByRole('switch')),
  },
  {
    name: 'agent invite', Page: SalesAgents, list: AGENTS, row: AGENT, answer: underData, sent: ['post', INVITE],
    act: () => inRow(/Invite/),
  },
  {
    name: 'roles', Page: StaffManagement, list: OPERATORS, row: OPERATOR, answer: underData, sent: ['put', ROLES],
    act: async () => {
      const row = await openRoles();
      await addRole(row, 'Driver');
      saveRoles(row);
    },
  },
  {
    name: 'staff invite', Page: StaffManagement, list: OPERATORS, row: OPERATOR, answer: underData, sent: ['post', INVITE],
    act: async () => {
      const picker = (await screen.findByText('staff:select_staff_member')).closest('.ant-select');
      await pickOption(picker, `Aziz K. (${PHONE})`);
      fireEvent.click(screen.getByRole('button', { name: /staff:generate_invite/ }));
    },
  },
])('$name: a former staff member is sent to Return to staff, once', async ({ Page, list, row, answer, sent: [method, url], act }) => {
  renderPage(Page, new Map([[list, [row]]]), answer('STAFF_FORMER', { user_id: 41, name: 'Aziz K.' }));
  await act();

  const [sentUrl] = await refusedWith(method, FORMER_TEXT);
  expect(sentUrl).toBe(url);
});

it('removing a role in the Roles tab: the text names the role and the choice stays', async () => {
  renderPage(StaffManagement, new Map([[DRIVERS, [DRIVER]]]), underData('STAFF_ROLE_NEEDS_REMOVAL', { roles: ['operator'] }));
  const row = await openRoles();
  dropRole(row, 'Operator');
  saveRoles(row);

  const [url, body] = await refusedWith('put', 'A role cannot be taken away here (Operator). Use Remove from staff.');
  expect([url, body]).toStrictEqual([ROLES, { staff_roles: ['delivery_driver'] }]);
  expect(shownRoles(row)).toEqual(['Driver']);
  expect(within(row).getByRole('button', { name: /Save/ })).toBeEnabled();
  expect(within(row).getByRole('button', { name: 'Remove from staff' })).toBeEnabled();
});

it('adding an agent role after the month was approved: the text names the month', async () => {
  renderPage(StaffManagement, new Map([[OPERATORS, [OPERATOR]]]), underData('STAFF_RETURN_REFUSED', { reason: 'pay_month_approved', months: ['2026-11'] }));
  const row = await openRoles();
  await addRole(row, 'Sales agent');
  saveRoles(row);

  const [url, body] = await refusedWith('put', 'They cannot be a sales agent again: pay is already approved for 11.2026.');
  expect([url, body]).toStrictEqual([ROLES, { staff_roles: ['operator', 'sales_agent'] }]);
  expect(shownRoles(row)).toEqual(['Operator', 'Sales agent']);
});

it('adding an agent role with a pay set-up as a manager: only an admin can', async () => {
  renderPage(StaffManagement, new Map([[OPERATORS, [OPERATOR]]]), atTheTop('STAFF_RETURN_REFUSED', { reason: 'admin_only' }, 403));
  const row = await openRoles();
  await addRole(row, 'Sales agent');
  saveRoles(row);

  await refusedWith('put', 'Only an admin can do this for this person.');
});

it("a refusal without a text of its own shows the backend's sentence", async () => {
  renderPage(DeliveryPersons, new Map([[DRIVERS, [DRIVER]]]), rejected(400, { success: false, message: SENTENCE }));
  fireEvent.click(within(await findRow()).getByRole('switch'));

  await refusedWith('put', SENTENCE);
});
