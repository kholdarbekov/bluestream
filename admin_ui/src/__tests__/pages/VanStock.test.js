import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';

import VanStock from '../../pages/VanStock';
import vanStockService from '../../services/vanStockService';
import { vanStockRefusalText } from '../../components/vanStock/refusalText';
import { loadStaffCatalog, staffT } from '../../testing/seededStaffCatalog';

vi.mock('../../services/vanStockService', async () => ({
  __esModule: true,
  VAN_STOCK_HANDLED_CODES: (await vi.importActual('../../services/vanStockService')).VAN_STOCK_HANDLED_CODES,
  default: {
    overview: vi.fn(),
    vehicles: { list: vi.fn(), create: vi.fn(), update: vi.fn(), deactivate: vi.fn() },
    counts: { list: vi.fn() },
    cases: { list: vi.fn(), decide: vi.fn() },
    transfers: vi.fn(),
  },
}));

// The seeded English, read out of the seed itself (scripts/seed_ui_van_stock_translations.py, the `en` block), so
// "shows the seeded copy" means the row the admin will really see, not a string copied into this test.
const CATALOG = loadStaffCatalog();
const SEEDED_EN = CATALOG.en;
const translate = staffT(CATALOG, 'en');
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: translate }) }));

// `VanStockService.overview` (business_app/services/van_stock_service.py), keys as
// tests/integration/test_van_stock_warehouse_api.py and test_van_stock_who_api.py pin them.
const product = (overrides = {}) => ({
  product_id: 11, name: "Qo'l nasosi", warehouse: 5, on_vans: 3, in_transit: 1, in_cases: 2, on_open_orders: 4,
  available: 7, alert_at: 2, over_promised: false, ...overrides,
});
const van = (overrides = {}) => ({
  id: 3, name: 'Damas', plate_number: '01A123BC',
  accountable_driver: { id: 31, name: 'Aziz', since: '2026-11-19T04:00:00+00:00' },
  open_trip: { id: 55, crew: ['Aziz', 'Bobur'] },
  lines: [{ product_id: 11, balance: 3, free: 2 }],
  last_count: { id: 9, kind: 'office', counted_at: '2026-11-20T05:30:00+00:00', matched: false, answer: 'disagreed' },
  open_cases: 1,
  pending_transfers: 2,
  deactivate_block_code: 'holds_units',
  ...overrides,
});
const overview = (overrides = {}) => ({
  products: [product()],
  warehouse: { last_count: null },
  vans: [van()],
  open_cases_count: 1,
  ...overrides,
});
// `VehicleService.row` (tests/integration/test_admin_vehicles_api.py).
const vehicle = (overrides = {}) => ({
  id: 3, name: 'Damas', plate_number: '01A123BC', is_active: true, deactivate_block_code: null, ...overrides,
});
const refusal = (status, errorCode, message, details) => ({
  response: { status, data: { error: 'Conflict', message, status_code: status, error_code: errorCode, ...(details ? { details } : {}) } },
});

const LocationProbe = () => {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}`}</div>;
};
const renderPage = (url = '/delivery/van-stock') => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/delivery/van-stock" element={<><VanStock /><LocationProbe /></>} />
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>,
);
const cellsOf = (row) => within(row).getAllByRole('cell').map((cell) => cell.textContent);
const rowOf = (text) => screen.getAllByText(text)[0].closest('tr');
const openVansTab = async () => {
  fireEvent.click(await screen.findByRole('tab', { name: 'Vans' }));
};

beforeEach(() => {
  vi.clearAllMocks();
  vanStockService.overview.mockResolvedValue(overview());
  vanStockService.vehicles.list.mockResolvedValue({ items: [vehicle()] });
});

describe('the stock tab', () => {
  it('lists each accessory where its units are, and marks the over-promised one in red', async () => {
    vanStockService.overview.mockResolvedValue(overview({
      products: [
        product(),
        product({ product_id: 12, name: 'Kuller', warehouse: 0, on_vans: 0, in_transit: 0, in_cases: 0, on_open_orders: 1, available: -1, alert_at: 0, over_promised: true }),
      ],
    }));
    renderPage();

    await screen.findByText('Kuller');
    const products = screen.getByTestId('van-stock-products');
    expect(within(products).getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Product', 'Warehouse', 'On vans', 'In transit', 'In cases', 'On open orders', 'Available', 'Alert at',
    ]);
    expect(cellsOf(within(products).getByText("Qo'l nasosi").closest('tr'))).toEqual(["Qo'l nasosi", '5', '3', '1', '2', '4', '7', '2']);
    const short = within(products).getByText('Kuller').closest('tr');
    expect(cellsOf(short)).toEqual(['Kuller', '0', '0', '0', '0', '1', '-1Over-promised', '0']);
    // The backend's flag paints it; the page never compares the numbers itself.
    expect(within(short).getByText('-1')).toHaveClass('ant-typography-danger');
    expect(within(products).getAllByText('Over-promised')).toHaveLength(1);
  });

  it('draws the flag the backend publishes even when the numbers would say otherwise', async () => {
    vanStockService.overview.mockResolvedValue(overview({ products: [product({ available: 6, over_promised: true })] }));
    renderPage();

    const products = await screen.findByTestId('van-stock-products');
    await within(products).findByText('Over-promised');
    expect(within(products).getByText('6')).toHaveClass('ant-typography-danger');
  });

  it('draws each van: who answers since when, the open trip and its crew, balance and free, the last count, cases and transfers', async () => {
    renderPage();

    const vans = await screen.findByTestId('van-stock-vans');
    expect(within(vans).getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Van', 'Accountable driver', 'Open trip', 'On board', 'Last count', 'Open cases', 'Pending transfers', 'Actions',
    ]);
    const row = within(vans).getByText('Damas').closest('tr');
    const [name, driver, trip, onBoard, count, cases, transfers] = within(row).getAllByRole('cell');
    expect(name).toHaveTextContent('Damas01A123BC');
    expect(driver).toHaveTextContent('Aziz');
    expect(driver).toHaveTextContent('since Nov 19, 2026 09:00');
    expect(trip).toHaveTextContent('Trip #55: Aziz, Bobur');
    expect(onBoard).toHaveTextContent("Qo'l nasosi: 3 · free 2");
    expect(count).toHaveTextContent('Nov 20, 2026 10:30');
    expect(count).toHaveTextContent('Differed from the record');
    expect(count).toHaveTextContent('Driver disagreed');
    expect(cases).toHaveTextContent('1');
    expect(transfers).toHaveTextContent('2');
  });

  it('says so when a van has no open trip, nobody answers for it, nothing on board and no count', async () => {
    vanStockService.overview.mockResolvedValue(overview({
      vans: [van({ accountable_driver: null, open_trip: null, lines: [], last_count: null, open_cases: 0, pending_transfers: 0 })],
    }));
    renderPage();

    const vans = await screen.findByTestId('van-stock-vans');
    const row = within(vans).getByText('Damas').closest('tr');
    expect(within(row).getByText('Nobody answers for this van')).toBeInTheDocument();
    expect(within(row).getByText('No open trip')).toBeInTheDocument();
    expect(within(row).getByText('Nothing on board')).toBeInTheDocument();
    expect(within(row).getByText('Never counted')).toBeInTheDocument();
  });

  it("shows the warehouse's last count, matched and with no driver's answer", async () => {
    vanStockService.overview.mockResolvedValue(overview({
      warehouse: { last_count: { id: 4, kind: 'office', counted_at: '2026-11-18T06:00:00+00:00', matched: true, answer: null } },
    }));
    renderPage();

    const warehouse = await screen.findByTestId('van-stock-warehouse');
    expect(warehouse).toHaveTextContent('Nov 18, 2026 11:00');
    expect(warehouse).toHaveTextContent('Matched the record');
    expect(warehouse).not.toHaveTextContent('No answer');
  });
});

describe('deep links from the Slack alerts', () => {
  it('opens ?case on the Cases tab, the param kept, the case read by id', async () => {
    vanStockService.cases.list.mockResolvedValue({ items: [], page: 1, per_page: 20, total: 0, charged_total: null });
    renderPage('/delivery/van-stock?case=12');

    expect(await screen.findByRole('tab', { name: 'Cases', selected: true })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/delivery/van-stock?case=12');
    await waitFor(() => expect(vanStockService.cases.list).toHaveBeenCalledWith({ id: '12' }));
  });

  it('opens ?transfer on the Transfers tab, the param kept, the transfer read by id', async () => {
    vanStockService.transfers.mockResolvedValue({ items: [], page: 1, per_page: 20, total: 0 });
    renderPage('/delivery/van-stock?transfer=5');

    expect(await screen.findByRole('tab', { name: 'Transfers', selected: true })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/delivery/van-stock?transfer=5');
    await waitFor(() => expect(vanStockService.transfers).toHaveBeenCalledWith({ id: '5' }));
  });

  it('opens ?count on the Counts tab, the param kept', async () => {
    vanStockService.counts.list.mockResolvedValue({ items: [], page: 1, per_page: 20, total: 0 });
    renderPage('/delivery/van-stock?count=9');

    expect(await screen.findByRole('tab', { name: 'Counts', selected: true })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/delivery/van-stock?count=9');
    await waitFor(() => expect(vanStockService.counts.list).toHaveBeenCalledWith({ id: '9' }));
  });
});

describe('the stock tab while loading', () => {
  it('shows a spinner, not a blank tab, while the overview is pending', async () => {
    vanStockService.overview.mockReturnValue(new Promise(() => {}));
    renderPage();

    await screen.findByRole('tab', { name: 'Stock' });
    expect(document.querySelector('.ant-tabs-tabpane-active .ant-spin')).not.toBeNull();
    expect(screen.queryByTestId('van-stock-products')).toBeNull();
  });
});

describe('the Vans tab', () => {
  it('lists the vans and creates one with its name and plate', async () => {
    vanStockService.vehicles.create.mockResolvedValue(vehicle({ id: 4, name: 'Labo', plate_number: '01B777AA' }));
    renderPage();
    await openVansTab();

    await screen.findByTestId('van-stock-vehicles');
    fireEvent.click(screen.getByRole('button', { name: /Add van/ }));
    const dialog = within(await screen.findByRole('dialog'));
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'Labo' } });
    fireEvent.change(dialog.getByLabelText('Plate number'), { target: { value: '01B777AA' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(vanStockService.vehicles.create).toHaveBeenCalledWith({ name: 'Labo', plate_number: '01B777AA' }));
    await waitFor(() => expect(vanStockService.vehicles.list).toHaveBeenCalledTimes(2));
  });

  it('edits a van’s name and plate', async () => {
    vanStockService.vehicles.update.mockResolvedValue(vehicle({ name: 'Damas 2' }));
    renderPage();
    await openVansTab();

    const table = await screen.findByTestId('van-stock-vehicles');
    fireEvent.click(within(within(table).getByText('Damas').closest('tr')).getByRole('button', { name: 'Edit' }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByLabelText('Name')).toHaveValue('Damas');
    expect(dialog.getByLabelText('Plate number')).toHaveValue('01A123BC');
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'Damas 2' } });
    fireEvent.change(dialog.getByLabelText('Plate number'), { target: { value: '' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(vanStockService.vehicles.update).toHaveBeenCalledWith(3, { name: 'Damas 2', plate_number: null }));
  });

  it('shows the seeded copy of a taken name, not the backend message, and keeps the dialog open', async () => {
    vanStockService.vehicles.create.mockRejectedValue(refusal(409, 'VEHICLE_NAME_TAKEN', 'A van with this name already exists'));
    renderPage();
    await openVansTab();

    fireEvent.click(await screen.findByRole('button', { name: /Add van/ }));
    const dialog = within(await screen.findByRole('dialog'));
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'Damas' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));

    expect(await dialog.findByText('Another van already has this name')).toBeInTheDocument();
    expect(screen.queryByText('A van with this name already exists')).toBeNull();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('shows no inline Alert for a failure the page does not explain (the interceptor toasts it once)', async () => {
    vanStockService.vehicles.create.mockRejectedValue({ response: { status: 500, data: { message: 'Boom from the backend' } } });
    renderPage();
    await openVansTab();

    fireEvent.click(await screen.findByRole('button', { name: /Add van/ }));
    const dialog = within(await screen.findByRole('dialog'));
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'Damas' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(vanStockService.vehicles.create).toHaveBeenCalledTimes(1));
    expect(screen.queryByText('Boom from the backend')).toBeNull();
    expect(document.querySelector('.ant-alert')).toBeNull();
  });

  it('shows a handled refusal exactly once, as the seeded inline Alert', async () => {
    vanStockService.vehicles.create.mockRejectedValue(refusal(409, 'VEHICLE_NAME_TAKEN', 'A van with this name already exists'));
    renderPage();
    await openVansTab();

    fireEvent.click(await screen.findByRole('button', { name: /Add van/ }));
    const dialog = within(await screen.findByRole('dialog'));
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'Damas' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Save' }));

    await dialog.findByText(SEEDED_EN.van_stock_error_vehicle_name_taken);
    expect(screen.getAllByText(SEEDED_EN.van_stock_error_vehicle_name_taken)).toHaveLength(1);
    expect(document.querySelectorAll('.ant-alert')).toHaveLength(1);
  });

  it('disables taking a van out of service with the published reason', async () => {
    vanStockService.vehicles.list.mockResolvedValue({ items: [vehicle({ deactivate_block_code: 'open_trip' })] });
    renderPage();
    await openVansTab();

    const table = await screen.findByTestId('van-stock-vehicles');
    const row = within(table).getByText('Damas').closest('tr');
    expect(within(row).getByRole('button', { name: 'Take out of service' })).toBeDisabled();
    expect(within(row).getByText('A driver has an open trip on this van. Close the trip first')).toBeInTheDocument();
  });

  it('takes a free van out of service, and explains a refusal that raced the list', async () => {
    vanStockService.vehicles.deactivate.mockRejectedValueOnce(
      refusal(409, 'VEHICLE_HOLDS_STOCK', 'This van still has stock business and cannot be taken out of service', { reason: 'open_case' }),
    );
    renderPage();
    await openVansTab();

    const table = await screen.findByTestId('van-stock-vehicles');
    fireEvent.click(within(within(table).getByText('Damas').closest('tr')).getByRole('button', { name: 'Take out of service' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, take it out' }));

    await waitFor(() => expect(vanStockService.vehicles.deactivate).toHaveBeenCalledWith(3));
    expect(await screen.findByText('This van has an open stock case. Decide it first')).toBeInTheDocument();
    expect(screen.queryByText('This van still has stock business and cannot be taken out of service')).toBeNull();
  });

  it('shows an out-of-service van without the button', async () => {
    vanStockService.vehicles.list.mockResolvedValue({ items: [vehicle({ is_active: false })] });
    renderPage();
    await openVansTab();

    const table = await screen.findByTestId('van-stock-vehicles');
    const row = within(table).getByText('Damas').closest('tr');
    expect(within(row).getByText('Out of service')).toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: 'Take out of service' })).toBeNull();
  });
});

describe('vanStockRefusalText', () => {
  it('maps a 409 VEHICLE_NAME_TAKEN to its seeded copy', () => {
    expect(vanStockRefusalText(translate, refusal(409, 'VEHICLE_NAME_TAKEN', 'A van with this name already exists')))
      .toBe(SEEDED_EN.van_stock_error_vehicle_name_taken);
    expect(SEEDED_EN.van_stock_error_vehicle_name_taken).toBe('Another van already has this name');
  });

  it('maps VEHICLE_HOLDS_STOCK by its details.reason', () => {
    const error = refusal(409, 'VEHICLE_HOLDS_STOCK', 'This van still has stock business', { reason: 'open_case' });
    expect(vanStockRefusalText(translate, error)).toBe(SEEDED_EN.van_stock_vehicle_block_open_case);
  });

  it('maps STOCK_ACTION_BLOCKED and STOCK_CASE_DECISION_BLOCKED by details.block_code, each in its own family', () => {
    expect(vanStockRefusalText(translate, refusal(409, 'STOCK_ACTION_BLOCKED', 'Blocked', { block_code: 'warehouse_short' })))
      .toBe(SEEDED_EN.van_stock_block_warehouse_short);
    expect(vanStockRefusalText(translate, refusal(409, 'STOCK_CASE_DECISION_BLOCKED', 'Blocked', { block_code: 'no_driver' })))
      .toBe(SEEDED_EN.van_stock_case_block_no_driver);
  });

  it('reads the older envelope, with the code and details under data', () => {
    const error = { response: { status: 409, data: { message: 'x', data: { error_code: 'VEHICLE_HOLDS_STOCK', details: { reason: 'open_trip' } } } } };
    expect(vanStockRefusalText(translate, error)).toBe(SEEDED_EN.van_stock_vehicle_block_open_trip);
  });

  it.each([
    ['a code with no seeded copy', refusal(409, 'SOMETHING_NEW', 'Plain English from the backend')],
    ['a family code whose reason has no copy', refusal(409, 'STOCK_ACTION_BLOCKED', 'Plain English from the backend', { block_code: 'brand_new' })],
    ['a family code with no reason', refusal(409, 'VEHICLE_HOLDS_STOCK', 'Plain English from the backend')],
    ['no code at all', { response: { status: 500, data: { message: 'Plain English from the backend' } } }],
  ])('falls back to the backend message for %s', (_label, error) => {
    expect(vanStockRefusalText(translate, error)).toBe('Plain English from the backend');
  });
});
