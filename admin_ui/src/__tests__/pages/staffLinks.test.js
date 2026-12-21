/**
 * Links that open one record (spec 2026-12-16 §6.6): `/delivery/bottles?tab=<tab>&driver=<users.id>`,
 * `/delivery/reports?session=<id>` and `/users?user_id=<id>`.
 *
 * Only the axios instance (services/api) is mocked: the real services build every request.
 */
import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { message, theme } from 'antd';

import BottleTracking from '../../pages/BottleTracking';
import DeliveryReports from '../../pages/DeliveryReports';
import Users from '../../pages/Users';
import api from '../../services/api';
import { useAuthStore } from '../../stores/authStore';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
// The pages' English fallbacks (or their keys).
vi.mock('react-i18next', async () => {
  const { loadStaffCatalog, staffT } = await import('../../testing/seededStaffCatalog');
  const t = staffT(loadStaffCatalog(), 'en');
  return { useTranslation: () => ({ t }) };
});

vi.setConfig({ testTimeout: 20000 });

const SESSIONS = '/admin/bottles/sessions';
const TRANSFERS = '/admin/bottles/transfers';
const CASH = '/admin/staff/cash-reconciliation';

const ok = (data) => ({ data: { success: true, data } });

// Each url's answer; a url with none answers an empty list.
const answer = (answers) => api.get.mockImplementation(async (url) => {
  const body = new Map(Object.entries(answers)).get(url);
  if (body instanceof Error) throw body;
  return body || ok({ items: [], total: 0 });
});

const LocationProbe = () => {
  const { pathname, search } = useLocation();
  return <div data-testid="location">{`${pathname}${search}`}</div>;
};

const renderAt = (Page, entry) => render(
  <MemoryRouter initialEntries={[entry]}>
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <Page />
      <LocationProbe />
    </QueryClientProvider>
  </MemoryRouter>
);

const location = () => screen.getByTestId('location').textContent;
const getsOf = (url) => api.get.mock.calls.filter(([called]) => called === url);
// The list's own requests: the Transfers badge reads the same route for its disputed total (one row).
const listParams = (url) => getsOf(url).map(([, config]) => config.params).filter((params) => params.per_page !== 1);
const signInAs = (role) => useAuthStore.setState({ user: { id: 1, role }, permissions: {} });
// An open dialog, by a text of its title.
const dialogTitled = (title) => waitFor(() => {
  const found = screen.getAllByRole('dialog').find((dialog) => (
    dialog.querySelector('.ant-modal-title')?.textContent.includes(title)
  ));
  expect(found).toBeTruthy();
  return found;
});
// Sibling antd modals: the higher z-index is drawn on top, and at the same one the later portal in <body>.
const isDrawnOver = (upper, lower) => {
  const [up, low] = [upper, lower].map((dialog) => (
    Number(dialog.closest('.ant-modal-wrap').style.zIndex) || theme.getDesignToken().zIndexPopupBase
  ));
  if (up !== low) return up > low;
  return Boolean(lower.compareDocumentPosition(upper) & Node.DOCUMENT_POSITION_FOLLOWING);
};

beforeEach(() => {
  vi.clearAllMocks();
  signInAs('admin');
});
afterEach(() => {
  vi.restoreAllMocks();
  useAuthStore.setState({ user: null, permissions: {} });
});

describe('/delivery/bottles', () => {
  const trip = (id) => ({ id, driver_user_id: 41, driver_name: 'Aziz Driver', status: 'closed', lines: [] });
  const transfer = (id) => ({
    id, status: 'confirmed', sender_driver_id: 41, receiver_driver_id: 12, sender_name: 'Aziz Driver', receiver_name: 'Rita', lines: [],
  });

  const closesTheTag = async (url) => {
    const user = userEvent.setup();
    await waitFor(() => expect(listParams(url)).toEqual([{ page: 1, per_page: 20, driver_user_id: 41 }]));

    // Page 2 of his list, then every driver's list from page 1.
    await user.click(await screen.findByTitle('2'));
    await waitFor(() => expect(listParams(url).at(-1)).toEqual({ page: 2, per_page: 20, driver_user_id: 41 }));
    api.get.mockClear();
    const tag = screen.getByText('Only this driver').closest('.ant-tag');
    await user.click(within(tag).getByLabelText(/close/i));

    await waitFor(() => expect(listParams(url)).toEqual([{ page: 1, per_page: 20 }]));
    expect(screen.queryByText('Only this driver')).toBeNull();
  };

  it("bottles opens one driver's trips", async () => {
    answer({ [SESSIONS]: ok({ items: [trip(1)], total: 60 }) });
    renderAt(BottleTracking, '/delivery/bottles?tab=sessions&driver=41');

    expect(screen.getByRole('tab', { name: 'Driver trips' })).toHaveAttribute('aria-selected', 'true');
    await closesTheTag(SESSIONS);
    expect(location()).toBe('/delivery/bottles?tab=sessions');
  });

  it("bottles opens one driver's transfers", async () => {
    answer({ [TRANSFERS]: ok({ items: [transfer(1)], total: 60 }) });
    renderAt(BottleTracking, '/delivery/bottles?tab=transfers&driver=41');

    expect(screen.getByRole('tab', { name: /Transfers/ })).toHaveAttribute('aria-selected', 'true');
    await closesTheTag(TRANSFERS);
    expect(location()).toBe('/delivery/bottles?tab=transfers');
  });

  it('changing the tab by hand keeps the driver', async () => {
    answer({});
    renderAt(BottleTracking, '/delivery/bottles?tab=sessions&driver=41');

    await userEvent.setup().click(screen.getByRole('tab', { name: /Transfers/ }));

    await waitFor(() => expect(listParams(TRANSFERS)).toEqual([{ page: 1, per_page: 20, driver_user_id: 41 }]));
    expect(location()).toBe('/delivery/bottles?tab=transfers&driver=41');
    // The badge counts every driver's disputes.
    expect(getsOf(TRANSFERS)[0][1].params).toEqual({ status: 'disputed', page: 1, per_page: 1 });
  });

  it('a bad driver or tab is ignored', async () => {
    answer({});
    renderAt(BottleTracking, '/delivery/bottles?tab=nope&driver=abc');

    expect(screen.getByRole('tab', { name: 'Balances' })).toHaveAttribute('aria-selected', 'true');
    const user = userEvent.setup();
    await user.click(screen.getByRole('tab', { name: 'Driver trips' }));
    await waitFor(() => expect(listParams(SESSIONS)).toHaveLength(1));
    await user.click(screen.getByRole('tab', { name: /Transfers/ }));
    await waitFor(() => expect(listParams(TRANSFERS)).toHaveLength(1));

    const sent = api.get.mock.calls.map(([, config]) => config?.params || {});
    expect(sent.filter((params) => params.driver_user_id !== undefined)).toEqual([]);
    expect(screen.queryByText('Only this driver')).toBeNull();
  });
});

describe('/delivery/reports', () => {
  const session = (overrides = {}) => ({
    id: 7,
    driver_name: 'Aziz Driver',
    status: 'submitted',
    session_started_at: '2026-10-01T08:00:00Z',
    expected_cash: 100000,
    expected_cash_on_hand: 100000,
    declared_cash: 100000,
    verified_cash: null,
    events: [],
    handoffs: [],
    expenses: [],
    can_verify: false,
    verify_block_code: 'wrong_status',
    can_resolve: false,
    resolve_block_code: 'wrong_status',
    can_force_close: false,
    force_close_block_code: 'wrong_status',
    ...overrides,
  });
  // The window's list has no row for it: the modal has only what `/sessions/7` answers.
  const open = async (overrides) => {
    answer({
      [CASH]: ok({ sessions: [], report: [], summary: {}, total: 0 }),
      [`${CASH}/sessions/7`]: ok(session(overrides)),
    });
    api.post.mockResolvedValue(ok({}));
    renderAt(DeliveryReports, '/delivery/reports?session=7');
    const dialog = await dialogTitled('Reconciliation Session');
    await within(dialog).findByText('Aziz Driver');
    return dialog;
  };

  it('reports opens a session outside the window', async () => {
    const user = userEvent.setup();
    const dialog = await open({ can_verify: true, verify_block_code: null });
    expect(getsOf(`${CASH}/sessions/7`)).toHaveLength(1);
    expect(within(dialog).getByRole('button', { name: /Reject/ })).toBeEnabled();
    expect(within(dialog).queryByRole('button', { name: /Resolve/ })).toBeNull();

    await user.click(within(dialog).getByRole('button', { name: /Approve/ }));
    await user.click(within(await dialogTitled('Approve Reconciliation')).getByRole('button', { name: 'OK' }));

    await waitFor(() => expect(api.post.mock.calls).toEqual([[
      `${CASH}/sessions/7/verify`,
      { verified_cash: 100000, reason_code: 'cash_count_matched', notes: '' },
    ]]));
    // The open session is read again after the action.
    await waitFor(() => expect(getsOf(`${CASH}/sessions/7`)).toHaveLength(2));
  });

  it.each([
    [/Approve/, 'Approve Reconciliation'],
    [/Reject/, 'Reject Reconciliation'],
    [/Resolve/, 'Resolve session'],
    [/Force Close/, 'Force Close Session'],
  ])("%s in the modal opens over it, even after the table's own was closed", async (button, title) => {
    const row = session({
      can_verify: true, verify_block_code: null,
      can_resolve: true, resolve_block_code: null,
      can_force_close: true, force_close_block_code: null,
    });
    answer({
      [CASH]: ok({ sessions: [row], report: [], summary: {}, total: 1 }),
      [`${CASH}/sessions/7`]: ok(row),
    });
    renderAt(DeliveryReports, '/delivery/reports');
    const user = userEvent.setup();

    // From the table first, so its place in <body> is before the session's modal.
    await user.click(await screen.findByRole('button', { name: button }));
    await user.click(within(await dialogTitled(title)).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());

    await user.click(screen.getByRole('button', { name: /View/ }));
    const detail = await dialogTitled('Reconciliation Session');
    await user.click(await within(detail).findByRole('button', { name: button }));

    expect(isDrawnOver(await dialogTitled(title), detail)).toBe(true);
  });

  it("the driver's waiting expenses disable the modal's buttons", async () => {
    const dialog = await open({ verify_block_code: 'expenses_pending' });

    expect(within(dialog).getByRole('button', { name: /Approve/ })).toBeDisabled();
    expect(within(dialog).getByRole('button', { name: /Reject/ })).toBeDisabled();
  });

  it('a manager sees no Force Close in the modal', async () => {
    signInAs('manager');
    const dialog = await open({ can_resolve: true, resolve_block_code: null, can_force_close: true, force_close_block_code: null });

    expect(within(dialog).getByRole('button', { name: /Resolve/ })).toBeEnabled();
    expect(within(dialog).queryByRole('button', { name: /Force Close/ })).toBeNull();
  });

  it('an admin sees Force Close in the modal', async () => {
    const dialog = await open({ can_force_close: true, force_close_block_code: null });

    expect(within(dialog).getByRole('button', { name: /Force Close/ })).toBeEnabled();
  });

  it('closing the modal drops the session from the address', async () => {
    const dialog = await open();

    await userEvent.setup().click(within(dialog).getByRole('button', { name: 'Close' }));

    await waitFor(() => expect(location()).toBe('/delivery/reports'));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  it.each(['abc', '0', '-3', '1.5', ''])('?session=%s opens nothing', async (value) => {
    answer({ [CASH]: ok({ sessions: [], report: [], summary: {}, total: 0 }) });
    renderAt(DeliveryReports, `/delivery/reports?session=${value}`);

    await waitFor(() => expect(getsOf(CASH)).toHaveLength(1));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(api.get.mock.calls.filter(([url]) => url.includes('/sessions/'))).toEqual([]);
  });
});

describe('/users', () => {
  const USER_41 = {
    id: 41,
    first_name: 'Aziz',
    last_name: 'Driver',
    phone: '+998901234574',
    email: 'aziz@example.com',
    user_type: 'individual',
    status: 'active',
    role: 'customer',
    created_at: '2026-01-01T00:00:00+00:00',
  };
  const LIST = { data: { success: true, data: { items: [] }, meta: { total: 0, page: 1, per_page: 20 } } };

  it('users opens one account', async () => {
    answer({ '/admin/users': LIST, '/admin/users/41': ok({ user: USER_41 }) });
    renderAt(Users, '/users?tab=list&user_id=41');

    expect(await screen.findByText('aziz@example.com')).toBeInTheDocument();
    const dialog = screen.getByRole('dialog');
    await userEvent.setup().click(within(dialog).getByRole('button', { name: 'Close' }));

    await waitFor(() => expect(location()).toBe('/users?tab=list'));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(getsOf('/admin/users/41')).toHaveLength(1);
  });

  it("an account that cannot be read shows the page's message", async () => {
    const error = vi.spyOn(message, 'error').mockImplementation(() => {});
    answer({ '/admin/users': LIST, '/admin/users/999': new Error('Request failed with status code 404') });
    renderAt(Users, '/users?user_id=999');

    await waitFor(() => expect(error.mock.calls).toEqual([['Could not load customer profile']]));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('a bad id is ignored', async () => {
    answer({ '/admin/users': LIST });
    renderAt(Users, '/users?user_id=abc');

    await waitFor(() => expect(getsOf('/admin/users')).toHaveLength(1));
    expect(api.get.mock.calls.filter(([url]) => url.startsWith('/admin/users/'))).toEqual([]);
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});
