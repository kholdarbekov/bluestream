/**
 * The Former staff tab of Staff Management and "Return to staff" (spec 2026-12-16 §5.8, §5.9, §6.7). It reads
 * GET /admin/staff/former, which publishes every code and permission, and sends POST /admin/staff/users/<users.id>/return.
 *
 * Only the axios instance (services/api) is mocked: the real services build every request.
 */
import React from 'react';
import {
  fireEvent, render, screen, waitFor, within,
} from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { message } from 'antd';

import StaffManagement from '../../pages/StaffManagement';
import api from '../../services/api';
import { useAuthStore } from '../../stores/authStore';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
// The call sites' English fallbacks (the seed's English, test_ui_staff_translations_seed.py), else the key.
vi.mock('react-i18next', async () => {
  const { loadStaffCatalog, staffT } = await import('../../testing/seededStaffCatalog');
  const t = staffT(loadStaffCatalog(), 'en');
  return { useTranslation: () => ({ t }) };
});
vi.mock('antd', async () => {
  const actual = await vi.importActual('antd');
  return { ...actual, message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() } };
});

vi.setConfig({ testTimeout: 30000 });

const FORMER = '/admin/staff/former';
const SETTINGS = '/admin/settings/client';
const RETURN_URL = '/admin/staff/users/41/return';
const RETURN = 'Return to staff';
const HANDLED = { handledErrorCodes: ['STAFF_RETURN_REFUSED', 'STAFF_PHONE_REQUIRED', 'STAFF_DEPARTURE_BUSY'] };
const PHONE = '+998901234574';

// `StaffDepartureService._former_row`.
const formerRow = (over = {}) => ({
  user_id: 41,
  name: 'Aziz K.',
  phone: PHONE,
  status: 'active',
  roles_before: ['delivery_driver'],
  left_at: '2026-12-15T07:30:00+00:00',
  left_by: { id: 1, name: 'Dilnoza A.' },
  reason: 'Moved to another city',
  last_working_day: null,
  open_items: [],
  can_return: true,
  return_refusal: null,
  has_agent_profile: false,
  released_outlets: 0,
  ...over,
});
const BOT_ROLES = ['operator', 'delivery_driver', 'sales_agent'];
const ALL_ROLES = ['admin', 'manager', ...BOT_ROLES];

const ok = (data) => ({ data: { success: true, data } });
const formerPage = (items, { roles = BOT_ROLES, total = items.length } = {}) => ({
  data: { success: true, data: { items }, meta: { total, assignable_roles: roles } },
});
// `handle_api_exception`: the code and the details at the top of the body.
const refusal = (status, errorCode, details) => Object.assign(new Error(`Request failed with status code ${status}`), {
  response: { status, data: { success: false, message: 'The backend sentence', error_code: errorCode, details } },
});

const LocationProbe = () => {
  const { pathname, search, state } = useLocation();
  return <div data-testid="location">{JSON.stringify({ url: `${pathname}${search}`, state })}</div>;
};
const location = () => JSON.parse(screen.getByTestId('location').textContent);

// `list` is the answer of the Former staff route, or a function of its params. `settings` are the saved client settings.
const openTab = ({ entry = '/staff/management?tab=former', list = formerPage([formerRow()]), settings = {} } = {}) => {
  api.get.mockImplementation(async (url, config) => {
    if (url === FORMER) return typeof list === 'function' ? list(config.params) : list;
    if (url === SETTINGS) return ok(settings);
    return { data: { success: true, data: { items: [] }, meta: { total: 0, has_next: false } } };
  });
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <StaffManagement />
        <LocationProbe />
      </QueryClientProvider>
    </MemoryRouter>,
  );
};

const listParams = () => api.get.mock.calls.filter(([url]) => url === FORMER).map(([, config]) => config.params);
const findRow = (name = /Aziz K\./) => screen.findByRole('row', { name });
const modal = () => document.querySelector('.ant-modal');
const openDialog = async (options) => {
  openTab(options);
  fireEvent.click(within(await findRow()).getByRole('button', { name: RETURN }));
  await waitFor(() => expect(modal()).toBeTruthy());
  return within(modal());
};
const box = (dialog, name) => dialog.getByRole('checkbox', { name });
const send = (dialog) => fireEvent.click(dialog.getByRole('button', { name: RETURN }));
const bodies = () => api.post.mock.calls.map(([, body]) => body);

beforeEach(() => {
  vi.clearAllMocks();
  useAuthStore.setState({ user: { id: 1, role: 'admin' }, permissions: {} });
  api.post.mockResolvedValue(ok({ user: { id: 41 } }));
});

describe('the tab', () => {
  it('?tab=former lists the former staff', async () => {
    openTab();
    const row = await findRow();

    expect(listParams()).toEqual([{ page: 1, per_page: 20 }]);
    for (const text of [PHONE, 'staff:delivery_driver', '15.12.2026', 'by Dilnoza A.', 'Moved to another city']) {
      expect(within(row).getByText(text)).toBeInTheDocument();
    }
    expect(screen.getByRole('tab', { name: 'Former staff' })).toHaveAttribute('aria-selected', 'true');
  });

  it.each(['/staff/management', '/staff/management?tab=nothing'])('%s opens the overview and reads no former staff', async (entry) => {
    openTab({ entry });
    expect(await screen.findByRole('tab', { name: 'staff:overview' })).toHaveAttribute('aria-selected', 'true');
    expect(listParams()).toEqual([]);

    fireEvent.click(screen.getByRole('tab', { name: 'Former staff' }));
    await findRow();
    expect(location().url).toBe('/staff/management?tab=former');
  });

  it('a person with no name is shown once, by the phone', async () => {
    openTab({ list: formerPage([formerRow({ name: PHONE })]) });
    expect(within(await findRow(/\+998901234574/)).getAllByText(PHONE)).toHaveLength(1);
  });

  it('nobody has left', async () => {
    openTab({ list: formerPage([]) });
    expect(await screen.findByText('No former staff')).toBeInTheDocument();
  });

  it('the search asks the server, from the first page', async () => {
    openTab({ list: formerPage([formerRow()], { total: 21 }) });
    await findRow();
    fireEvent.click(document.querySelector('.ant-pagination-item-2'));
    await waitFor(() => expect(listParams()).toHaveLength(2));
    const input = screen.getByPlaceholderText('Search by name or phone');
    fireEvent.change(input, { target: { value: ' aziz ' } });
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 });

    await waitFor(() => expect(listParams()).toHaveLength(3));
    expect(listParams()).toEqual([
      { page: 1, per_page: 20 }, { page: 2, per_page: 20 }, { page: 1, per_page: 20, search: 'aziz' },
    ]);
  });

  it('a saved page size above the backend cap asks for the cap', async () => {
    openTab({ settings: { ADMIN_DEFAULT_PAGE_SIZE: 100 } });
    await findRow();
    await waitFor(() => expect(listParams().at(-1)).toEqual({ page: 1, per_page: 50 }));
  });
});

describe('a row', () => {
  it('marks what is open again, with the page that settles it', async () => {
    openTab({ list: formerPage([formerRow({ open_items: [{ code: 'trip_open', count: 1, amount: null, ids: [7] }] })]) });
    const item = within(await findRow()).getByRole('listitem');
    expect(item).toHaveTextContent('Open bottle trips: 1');
    expect(within(item).getByRole('link')).toHaveAttribute('href', '/delivery/bottles?tab=sessions&driver=41');
  });

  const hrefs = (row) => within(row).getAllByRole('link').map((link) => [link.textContent, link.getAttribute('href')]);
  const CUSTOMER = ['Customer page', '/users?user_id=41'];

  it.each([
    ['an operator', { roles_before: ['operator'] }, [CUSTOMER]],
    ['a driver', {}, [CUSTOMER, ['Trips', '/delivery/bottles?tab=sessions&driver=41']]],
    ['an agent', { roles_before: ['sales_agent'], has_agent_profile: true, released_outlets: 2 }, [
      CUSTOMER, ['Visits', '/sales/visits?agent_id=41'], ['Shops without an agent', '/sales/outlets?no_agent=true'],
    ]],
  ])('links to the history of %s', async (_name, over, expected) => {
    openTab({ list: formerPage([formerRow(over)]) });
    const row = await findRow();
    expect(hrefs(row)).toEqual(expected);
    // The gap between two links is the gap between two Space items: links that share one run together.
    expect(within(row).getAllByRole('link').map((link) => link.closest('.ant-space-item')?.textContent))
      .toEqual(expected.map(([label]) => label));
  });

  it.each([
    ['no permission', {}, true],
    ['no agent profile', { can_manage_sales_pay: true }, false],
  ])('the Pay link is hidden: %s', async (_name, permissions, hasAgentProfile) => {
    useAuthStore.setState({ permissions });
    openTab({ list: formerPage([formerRow({ has_agent_profile: hasAgentProfile })]) });
    expect(within(await findRow()).queryByRole('button', { name: 'Pay' })).toBeNull();
  });

  it('the Pay link opens the agent\'s Pay tab', async () => {
    useAuthStore.setState({ permissions: { can_manage_sales_pay: true } });
    openTab({ list: formerPage([formerRow({ has_agent_profile: true })]) });
    fireEvent.click(within(await findRow()).getByRole('button', { name: 'Pay' }));
    expect(location()).toEqual({ url: '/sales/agents', state: { payAgent: { user_id: 41, full_name: 'Aziz K.' } } });
  });

  it('a banned person cannot be returned, and the button says why', async () => {
    openTab({ list: formerPage([formerRow({ status: 'banned', can_return: false, return_refusal: 'account_banned' })]) });
    const button = within(await findRow()).getByRole('button', { name: RETURN });
    expect(button).toBeDisabled();
    fireEvent.pointerEnter(button.parentElement);
    fireEvent.mouseEnter(button.parentElement);
    expect(await screen.findByText('The account is banned. Unban it on the Users page first.')).toBeInTheDocument();
  });
});

describe('Return to staff', () => {
  it('return sends the ticked roles', async () => {
    const dialog = await openDialog();
    expect(modal().querySelector('.ant-modal-title')).toHaveTextContent('Return Aziz K. to staff');
    expect(box(dialog, 'staff:delivery_driver')).toBeChecked();
    expect(box(dialog, 'staff:operator')).not.toBeChecked();
    send(dialog);

    await waitFor(() => expect(message.success).toHaveBeenCalledWith('Aziz K. is staff again'));
    expect(api.post.mock.calls).toStrictEqual([[RETURN_URL, { roles: ['delivery_driver'] }, HANDLED]]);
    await waitFor(() => expect(listParams()).toHaveLength(2));
    await waitFor(() => expect(modal()).toBeNull());
  });

  it('at least one role', async () => {
    const dialog = await openDialog();
    expect(dialog.queryByText('Choose at least one role')).toBeNull();
    fireEvent.click(box(dialog, 'staff:delivery_driver'));
    expect(dialog.getByText('Choose at least one role')).toBeInTheDocument();
    expect(dialog.getByRole('button', { name: RETURN })).toBeDisabled();
  });

  it('a manager is not offered manager or admin', async () => {
    const dialog = await openDialog({ list: formerPage([formerRow({ roles_before: ['manager', 'operator'] })]) });
    expect(dialog.getAllByRole('checkbox')).toHaveLength(3);
    expect(dialog.queryByRole('checkbox', { name: 'Manager' })).toBeNull();
    expect(dialog.queryByRole('checkbox', { name: 'Admin' })).toBeNull();
    send(dialog);
    await waitFor(() => expect(bodies()).toStrictEqual([{ roles: ['operator'] }]));
  });

  it('admin and manager exclude each other', async () => {
    const note = 'An admin who worked in the staff bot has to connect Telegram again.';
    const dialog = await openDialog({ list: formerPage([formerRow({ roles_before: ['manager', 'operator'] })], { roles: ALL_ROLES }) });
    expect(box(dialog, 'Manager')).toBeChecked();
    expect(dialog.queryByText(note)).toBeNull();

    fireEvent.click(box(dialog, 'Admin'));
    expect(box(dialog, 'Admin')).toBeChecked();
    expect(box(dialog, 'Manager')).not.toBeChecked();
    expect(box(dialog, 'staff:operator')).toBeChecked();
    expect(dialog.getByText(note)).toBeInTheDocument();

    fireEvent.click(box(dialog, 'Manager'));
    expect(box(dialog, 'Admin')).not.toBeChecked();
    expect(dialog.queryByText(note)).toBeNull();
    send(dialog);
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    expect([...bodies()[0].roles].sort()).toEqual(['manager', 'operator']);
  });

  it('409 pay_month_approved keeps the ticks, and the agent role can be left out', async () => {
    const dialog = await openDialog({ list: formerPage([formerRow({ roles_before: ['delivery_driver', 'sales_agent'] })]) });
    api.post.mockRejectedValueOnce(refusal(409, 'STAFF_RETURN_REFUSED', { reason: 'pay_month_approved', months: ['2026-11'] }));
    send(dialog);

    expect(await dialog.findByText('They cannot be a sales agent again: pay is already approved for 11.2026.')).toBeInTheDocument();
    expect(box(dialog, 'staff:delivery_driver')).toBeChecked();
    expect(box(dialog, 'staff:sales_agent')).toBeChecked();
    expect(message.success).not.toHaveBeenCalled();

    fireEvent.click(box(dialog, 'staff:sales_agent'));
    send(dialog);
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2));
    expect(bodies()).toStrictEqual([{ roles: ['delivery_driver', 'sales_agent'] }, { roles: ['delivery_driver'] }]);
    await waitFor(() => expect(modal()).toBeNull());
  });

  it.each([
    [400, 'STAFF_PHONE_REQUIRED', undefined, 'Add a phone number to the account first.'],
    [409, 'STAFF_DEPARTURE_BUSY', { reason: 'sessions' }, 'Their work is changing right now. Nothing was changed. Try again in a moment.'],
    [403, 'STAFF_RETURN_REFUSED', { reason: 'admin_only' }, 'Only an admin can do this for this person.'],
  ])('%s %s is worded in the dialog', async (status, code, details, text) => {
    const dialog = await openDialog();
    api.post.mockRejectedValueOnce(refusal(status, code, details));
    send(dialog);
    expect(await dialog.findAllByText(text)).toHaveLength(1);
    expect(box(dialog, 'staff:delivery_driver')).toBeChecked();
    expect(dialog.queryByText('The backend sentence')).toBeNull();
  });

  it('a double click sends one request', async () => {
    const dialog = await openDialog();
    const button = dialog.getByRole('button', { name: RETURN });
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(modal()).toBeNull());
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('returning the only person of the last page goes to the page before', async () => {
    let total = 21;
    openTab({
      list: ({ page }) => formerPage(page === 1 ? [formerRow({ user_id: 50, name: 'Olim T.' })] : [formerRow()].slice(0, total - 20), { total }),
    });
    await findRow(/Olim T\./);
    fireEvent.click(document.querySelector('.ant-pagination-item-2'));
    fireEvent.click(within(await findRow()).getByRole('button', { name: RETURN }));
    await waitFor(() => expect(modal()).toBeTruthy());
    total = 20;
    send(within(modal()));
    expect(await findRow(/Olim T\./)).toBeInTheDocument();
  });
});
