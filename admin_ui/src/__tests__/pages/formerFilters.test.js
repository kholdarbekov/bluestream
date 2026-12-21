/**
 * Former staff in the admin lists (spec 2026-12-16 §5.7, §6.7, R12): the "Former" status of the two staff pages, the
 * history filters that still offer former people, the pickers for new work that do not, and "No agent" on Outlets.
 *
 * Only the axios instance (services/api) is mocked: the real services build every request.
 */
import React from 'react';
import {
  act, fireEvent, render, screen, waitFor, within,
} from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';

import MovementsTab from '../../components/vanStock/MovementsTab';
import PenaltiesTab from '../../components/sales/pay/PenaltiesTab';
import PenaltyFormModal from '../../components/sales/pay/PenaltyFormModal';
import DeliveryPersons from '../../pages/DeliveryPersons';
import DriverExpenses from '../../pages/DriverExpenses';
import Outlets from '../../pages/Outlets';
import PenaltyProposals from '../../pages/PenaltyProposals';
import SalesAgents from '../../pages/SalesAgents';
import SalesOrderApprovals from '../../pages/SalesOrderApprovals';
import Visits from '../../pages/Visits';
import api from '../../services/api';
import { useAuthStore } from '../../stores/authStore';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('../../components/DeliveryMap', () => ({ default: () => <div data-testid="delivery-map" /> }));
vi.mock('../../components/OperationsMap', () => ({ default: () => <div data-testid="ops-map" /> }));
vi.mock('../../components/AddressMapPicker', () => ({ default: () => <div data-testid="address-map-picker" /> }));
// The call sites' English fallbacks (the seeds' English), else the key.
vi.mock('react-i18next', async () => {
  const { loadStaffCatalog, staffT } = await import('../../testing/seededStaffCatalog');
  const t = staffT(loadStaffCatalog(), 'en');
  return { useTranslation: () => ({ t, i18n: { language: 'en' } }) };
});

vi.setConfig({ testTimeout: 30000 });

const DRIVERS = '/admin/staff/delivery-persons';
const AGENTS = '/admin/staff/sales-agents';
const OUTLETS = '/admin/sales/outlets';
const VISITS = '/admin/sales/visits';

const agentRow = (over) => ({
  phone: '+998901234574', email: null, status: 'active', staff_roles: ['sales_agent'], telegram_linked: false,
  is_active: true, is_former: false, removal_refusal: null, districts: [], weekly_new_outlet_target: null,
  employment_type: 'employee', notes: null, outlets_assigned: 0, outlets_active: 0, visits_today: 0, orders_today: 0, ...over,
});
// Aziz has left as an agent and is an operator now, so he may still be removed from staff (`removal_refusal` null).
const AGENT_ROWS = [
  agentRow({ user_id: 41, full_name: 'Sardor Alimov' }),
  agentRow({ user_id: 52, full_name: 'Nodira Karimova', phone: '+998901234580', is_active: false }),
  agentRow({ user_id: 63, full_name: 'Aziz K.', phone: '+998901234591', is_active: false, is_former: true, staff_roles: ['operator'] }),
  agentRow({ user_id: 74, full_name: '', phone: '+998901234602', is_active: false, is_former: true, staff_roles: [] }),
];
const driverRow = (over) => ({
  phone: '+998901234574', email: null, is_active: true, is_available: true, is_former: false, removal_refusal: null,
  vehicle_type: null, vehicle_number: null, working_hours_start: '09:00', working_hours_end: '18:00', total_deliveries: 0,
  current_active_deliveries: 0, average_rating: 0, notifications_muted: false, staff_roles: ['delivery_driver'], ...over,
});
const DRIVER_ROWS = [
  driverRow({ id: 5, user_id: 41, full_name: 'Sardor Alimov' }),
  driverRow({
    id: 7, user_id: 63, full_name: 'Aziz K.', phone: '+998901234591', is_active: false, is_former: true,
    current_location_lat: 41.31, staff_roles: ['operator'],
  }),
];
const OUTLET = {
  id: 5, name: 'Bahor market', outlet_type: 'grocery_store', stage: 'active', class: 'B', district: 'chilanzar',
  assigned_agent_user_id: 52, assigned_agent_name: 'Nodira Karimova', dedupe_candidates: [], contacts: [],
};

const ok = (data, meta) => ({ data: { success: true, data, meta } });
const page = (items) => ok({ items }, { total: items.length, has_next: false, summary: {} });
// Which rows each route answers: `status`, else everyone, the former only with `include_former`.
const listed = (rows, { status, include_former: includeFormer } = {}) => rows.filter((row) => {
  if (status === 'former') return row.is_former;
  if (status) return !row.is_former && row.is_active === (status === 'active');
  return includeFormer || !row.is_former;
});

const answer = (outlet = OUTLET) => api.get.mockImplementation(async (url, config) => {
  if (url === AGENTS) return page(listed(AGENT_ROWS, config.params));
  if (url === DRIVERS) return page(listed(DRIVER_ROWS, config.params));
  const driver = DRIVER_ROWS.find((row) => url === `${DRIVERS}/${row.id}`);
  if (driver) return ok({ delivery_person: { ...driver, removal_refusal: undefined } });
  if (url === OUTLETS) return page([outlet]);
  if (url === `${OUTLETS}/${outlet.id}`) return ok({ outlet, stage_history: [] });
  if (url.startsWith('/addresses/geo-config')) return ok({ districts: [{ key: 'chilanzar', name: 'Chilanzar' }] });
  return ok({});
});

const LocationProbe = () => {
  const { pathname, search } = useLocation();
  return <div data-testid="location">{`${pathname}${search}`}</div>;
};
const location = () => screen.getByTestId('location').textContent;

const renderAt = (element, entry = '/') => render(
  <MemoryRouter initialEntries={[entry]}>
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      {element}
      <LocationProbe />
    </QueryClientProvider>
  </MemoryRouter>,
);

// What a request carries on the wire: axios drops an undefined parameter.
const sent = (url) => api.get.mock.calls.filter(([called]) => called === url)
  .map(([, config]) => JSON.parse(JSON.stringify(config.params)));
const openSelect = (select) => fireEvent.mouseDown(select.querySelector('.ant-select-selector'));
const byPlaceholder = async (text) => (
  await screen.findByText(text, { selector: '.ant-select-selection-placeholder' })
).closest('.ant-select');
const optionTitles = () => [...document.querySelectorAll('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option')]
  .map((option) => option.getAttribute('title'));
const pick = async (select, title) => {
  openSelect(select);
  const option = () => document.querySelector(`.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="${title}"]`);
  await waitFor(() => expect(option()).toBeTruthy());
  fireEvent.click(option());
};
const settle = () => act(async () => { await new Promise((resolve) => { setTimeout(resolve, 0); }); });

beforeEach(() => {
  vi.clearAllMocks();
  useAuthStore.setState({ user: { id: 1, role: 'admin' }, permissions: { can_manage_sales_pay: true, can_review_agent_orders: true } });
  answer();
});
afterEach(() => {
  useAuthStore.setState({ user: null, permissions: {} });
});

describe('a history filter still offers former people', () => {
  const ALL_AGENTS = ['Sardor Alimov', 'Nodira Karimova', 'Aziz K. (former)', '+998901234602 (former)'];
  const formAgent = async () => (await screen.findByText('Agent', { selector: 'label' })).closest('.ant-form-item').querySelector('.ant-select');

  it.each([
    ['Visits', () => <Visits />],
    ['order approvals', () => <SalesOrderApprovals />],
    ['penalty proposals', () => <PenaltyProposals />, { can_manage_sales_pay: false }],
    ['the Penalties tab', () => <PenaltiesTab active />],
    ['the penalty form', () => <PenaltyFormModal open mode="create" onClose={() => {}} />, {}, formAgent],
    ['the Outlets filter', () => <Outlets />, {}, undefined, ['No agent']],
  ])('%s', async (_name, element, permissions = {}, find = () => byPlaceholder('Agent'), first = []) => {
    useAuthStore.setState((state) => ({ permissions: { ...state.permissions, ...permissions } }));
    renderAt(element());
    openSelect(await find());

    await waitFor(() => expect(optionTitles()).toEqual([...first, ...ALL_AGENTS]));
    expect(sent(AGENTS)).toEqual([{ page: 1, per_page: 100, include_former: true }]);
  });

  it.each([
    ['Driver expenses', () => <DriverExpenses />],
    ['the van stock movements', () => <MovementsTab />],
  ])('%s', async (_name, element) => {
    renderAt(element());
    openSelect(await byPlaceholder('Driver'));

    await waitFor(() => expect(optionTitles()).toEqual(['Sardor Alimov', 'Aziz K. (former)']));
    expect(sent(DRIVERS)).toEqual([{ per_page: 100, include_former: true }]);
  });
});

describe('assigning a shop offers active agents only', () => {
  const ASSIGN = { page: 1, per_page: 100, status: 'active' };

  it('in the drawer, where a deactivated current agent still shows by name', async () => {
    renderAt(<Outlets />, '/sales/outlets?outlet_id=5');
    const select = await screen.findByTestId('outlet-agent-select');
    expect(select.querySelector('.ant-select-selection-item')).toHaveTextContent('Nodira Karimova');
    openSelect(select);

    await waitFor(() => expect(optionTitles()).toEqual(['Nodira Karimova', 'Sardor Alimov']));
    expect(sent(AGENTS)).toContainEqual(ASSIGN);
  });

  it('an active current agent is offered once', async () => {
    answer({ ...OUTLET, assigned_agent_user_id: 41, assigned_agent_name: 'Sardor Alimov' });
    renderAt(<Outlets />, '/sales/outlets?outlet_id=5');
    const select = await screen.findByTestId('outlet-agent-select');
    await waitFor(() => expect(sent(AGENTS)).toContainEqual(ASSIGN));
    await settle();
    openSelect(select);

    expect(optionTitles()).toEqual(['Sardor Alimov']);
  });

  it('in the bulk form', async () => {
    renderAt(<Outlets />, '/sales/outlets');
    fireEvent.click(await screen.findByRole('button', { name: /Bulk assign by district/ }));
    openSelect(await screen.findByTestId('bulk-agent-select'));

    await waitFor(() => expect(optionTitles()).toEqual(['Sardor Alimov']));
    expect(sent(AGENTS)).toContainEqual(ASSIGN);
  });
});

describe('the Former status on both pages', () => {
  const drawer = () => document.querySelector('.ant-drawer-content');
  const buttonNames = (container) => within(container).queryAllByRole('button').map((button) => button.textContent);

  it.each([
    ['Delivery persons', DeliveryPersons, DRIVERS, 'staff:status'],
    ['Sales agents', SalesAgents, AGENTS, 'Status'],
  ])('%s', async (_name, Page, url, placeholder) => {
    renderAt(<Page />);
    // A current person keeps every control.
    const current = await screen.findByRole('row', { name: /Sardor Alimov/ });
    expect(within(current).getByRole('button', { name: /Edit/ })).toBeInTheDocument();
    expect(within(current).getByRole('switch')).toBeInTheDocument();
    expect(within(current).queryByText('Former')).toBeNull();

    await pick(await byPlaceholder(placeholder), 'Former');
    const row = await screen.findByRole('row', { name: /Aziz K\./ });
    expect(sent(url).at(-1)).toEqual({ page: 1, per_page: 20, status: 'former' });
    expect(within(row).getByText('Former')).toHaveClass('ant-tag');
    expect(within(row).queryByRole('switch')).toBeNull();
    expect(buttonNames(row)).toEqual(['View']);

    fireEvent.click(within(row).getByRole('button', { name: 'View' }));
    await waitFor(() => expect(drawer()?.querySelector('.ant-descriptions')).toBeTruthy());
    expect(within(drawer()).getAllByText('+998901234591').length).toBeGreaterThan(0);
    expect(within(drawer()).getByText('Former')).toHaveClass('ant-tag');
    expect(buttonNames(drawer()).filter(Boolean)).toEqual([]);
  });

  it("a former agent's Pay tab stays", async () => {
    renderAt(<SalesAgents />);
    await pick(await byPlaceholder('Status'), 'Former');
    fireEvent.click(within(await screen.findByRole('row', { name: /Aziz K\./ })).getByRole('button', { name: 'View' }));
    expect(await screen.findByRole('tab', { name: 'Pay' })).toBeInTheDocument();
  });
});

describe('No agent', () => {
  const FIRST = { page: 1, per_page: 20 };

  it('the filter asks for shops without an agent', async () => {
    renderAt(<Outlets />, '/sales/outlets');
    await screen.findByText('Bahor market');
    await pick(await byPlaceholder('Agent'), 'No agent');

    await waitFor(() => expect(sent(OUTLETS)).toEqual([FIRST, { ...FIRST, no_agent: true }]));
  });

  it('the link opens on them, and another agent drops it from the address', async () => {
    renderAt(<Outlets />, '/sales/outlets?no_agent=true');
    await screen.findByText('Bahor market');
    expect(sent(OUTLETS)).toEqual([{ ...FIRST, no_agent: true }]);

    const select = (await screen.findByText('No agent', { selector: '.ant-select-selection-item' })).closest('.ant-select');
    await pick(select, 'Sardor Alimov');
    await waitFor(() => expect(sent(OUTLETS).at(-1)).toEqual({ ...FIRST, agent_user_id: 41 }));
    expect(location()).toBe('/sales/outlets');
  });

  it('clearing the filter drops it too', async () => {
    renderAt(<Outlets />, '/sales/outlets?no_agent=true');
    const select = (await screen.findByText('No agent', { selector: '.ant-select-selection-item' })).closest('.ant-select');
    fireEvent.mouseDown(select.querySelector('.ant-select-clear'));

    await waitFor(() => expect(sent(OUTLETS).at(-1)).toEqual(FIRST));
    expect(location()).toBe('/sales/outlets');
  });

  it('works beside ?outlet_id=', async () => {
    renderAt(<Outlets />, '/sales/outlets?no_agent=true&outlet_id=5');
    const select = await screen.findByTestId('outlet-agent-select');
    expect(select).toBeInTheDocument();
    expect(sent(OUTLETS)).toEqual([{ ...FIRST, no_agent: true }]);

    fireEvent.click(document.querySelector('.ant-drawer-close'));
    await waitFor(() => expect(location()).toBe('/sales/outlets?no_agent=true'));
    expect(sent(OUTLETS).at(-1)).toEqual({ ...FIRST, no_agent: true });
  });
});

describe('visits open on one agent', () => {
  it('?agent_id=41 is in the first visits request', async () => {
    renderAt(<Visits />, '/sales/visits?agent_id=41');
    await waitFor(() => expect(sent(VISITS)).toHaveLength(1));
    expect(sent(VISITS)[0]).toMatchObject({ agent_id: 41, page: 1 });
    expect(await screen.findByText('Sardor Alimov', { selector: '.ant-select-selection-item' })).toBeInTheDocument();
  });

  it('a bad id is ignored', async () => {
    renderAt(<Visits />, '/sales/visits?agent_id=abc');
    await waitFor(() => expect(sent(VISITS)).toHaveLength(1));
    expect(sent(VISITS)[0]).not.toHaveProperty('agent_id');
  });
});
