/**
 * The Van stock page's stock actions (spec 2026-11-18 §6.13, §6.15, §6.19, §6.23): the blind Count, Load (the count
 * first, then the load form), Take back, Receive and Write off, and the `?count=<id>` deep link.
 *
 * The REAL page, vanStockService and api.js run; only the wire is stubbed (`api.defaults.adapter`), so every
 * assertion on a request is the exact path, query and body the browser sends, and "no toast" is api.js's own
 * `handledErrorCodes` path. The admin reads the seeded English: `staff:` keys resolve to the rows of
 * scripts/seed_ui_van_stock_translations.py.
 */
import React from 'react';
import axios, { AxiosError } from 'axios';
import toast from 'react-hot-toast';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';

import { useAuthStore } from '../../stores/authStore';
import { loadStaffCatalog, staffT } from '../../testing/seededStaffCatalog';

vi.mock('react-hot-toast', () => ({
  __esModule: true,
  default: { error: vi.fn(), success: vi.fn() },
}));

const CATALOG = loadStaffCatalog();
const SEEDED_EN = CATALOG.en;
const translate = staffT(CATALOG, 'en');
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: translate }) }));

let api;
let VanStock;

beforeAll(async () => {
  // api.js fetches a CSRF token with the bare axios client the moment it is imported (and before a write).
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { csrf_token: 'test-csrf' } });
  api = (await import('../../services/api')).default;
  VanStock = (await import('../../pages/VanStock')).default;
});

// --- The backend's payloads (business_app/services/van_stock_service.py, van_stock/counts.py, van_stock/loads.py) --

// The record on board is 47 of the pump and 46 free: figures a blind count must never show.
const OVERVIEW = {
  products: [
    { product_id: 11, name: "Qo'l nasosi", warehouse: 5, on_vans: 47, in_transit: 0, in_cases: 0, on_open_orders: 1, available: 51, alert_at: 2, over_promised: false },
    { product_id: 12, name: "Ko'tarish dastagi", warehouse: 8, on_vans: 0, in_transit: 0, in_cases: 0, on_open_orders: 0, available: 8, alert_at: 0, over_promised: false },
  ],
  warehouse: { last_count: null },
  vans: [{
    id: 3,
    name: 'Damas',
    plate_number: '01A123BC',
    accountable_driver: { id: 31, name: 'Aziz', since: '2026-11-19T04:00:00+00:00' },
    open_trip: { id: 55, crew: ['Aziz'] },
    lines: [{ product_id: 11, balance: 47, free: 46 }],
    last_count: null,
    open_cases: 0,
    pending_transfers: 0,
    deactivate_block_code: null,
    load_block_code: null,
  }],
  open_cases_count: 0,
  // The routes' own choices (van_stock_serializers.py RECEIPT_REASONS, WRITE_OFF_REASONS, NOTE_MAX_LENGTH).
  receipt_reasons: ['supplier', 'already_in_stock'],
  write_off_reasons: ['damaged', 'lost', 'theft_reported', 'entry_error'],
  note_max_length: 1000,
};
const withVan = (overrides) => ({ ...OVERVIEW, vans: [{ ...OVERVIEW.vans[0], ...overrides }] });
// What the admin reads for a published reason: its seeded row.
const reasonLabel = (value) => SEEDED_EN[`van_stock_reason_${value}`];
// `StockCounts.dialog`: the boxes and the refusal, never a figure.
const countScreen = (overrides = {}) => ({
  vehicle: { id: 3, name: 'Damas', plate_number: '01A123BC' },
  products: [{ product_id: 11, name: "Qo'l nasosi" }, { product_id: 12, name: "Ko'tarish dastagi" }],
  block_code: null,
  ...overrides,
});
// `StockCounts.row`: expected vs counted, after the submit.
const countRow = (overrides = {}) => ({
  id: 9,
  kind: 'office',
  vehicle: { id: 3, name: 'Damas', plate_number: '01A123BC' },
  counter_name: 'Malika',
  answering_driver_name: 'Aziz',
  counted_at: '2026-11-20T05:30:00+00:00',
  answer: null,
  // Published once by the backend (`VanStockService.counts_differing`): the page never works it out from the lines.
  matched: false,
  lines: [
    { product_id: 12, name: "Ko'tarish dastagi", expected: 0, counted: 0, difference: 0 },
    { product_id: 11, name: "Qo'l nasosi", expected: 47, counted: 45, difference: -2 },
  ],
  cases: [{ id: 70, kind: 'van_short', product_id: 11, quantity: 2, status: 'open' }],
  ...overrides,
});
// `StockLoads.form`.
const loadScreen = (overrides = {}) => ({
  lines: [
    { product_id: 12, name: "Ko'tarish dastagi", on_van_after_count: 0, todays_need: 3 },
    { product_id: 11, name: "Qo'l nasosi", on_van_after_count: 45, todays_need: 1 },
  ],
  block_code: null,
  ...overrides,
});
const loadRow = { id: 21, kind: 'load', vehicle: { id: 3, name: 'Damas', plate_number: '01A123BC' }, count_id: 9, accountable_driver_name: 'Aziz', answer: null, lines: [] };
const movementRow = { id: 400, type: 'receipt', product_id: 11, quantity: 5 };

// --- The wire ------------------------------------------------------------------------------------------------------

const ok = (config, data, status = 200) => Promise.resolve({ data: { success: true, data }, status, statusText: 'OK', headers: {}, config });
const refuse = (config, status, body) => Promise.reject(
  new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, null, {
    status, statusText: '', data: body, headers: {}, config,
  }),
);
const conflict = (errorCode, message, details) => ({
  status: 409,
  body: { error: 'Conflict', message, status_code: 409, error_code: errorCode, ...(details ? { details } : {}) },
});

/**
 * Answers the page's routes. `answers` overrides one route by `"METHOD path"`: a payload, a function of the config,
 * or `{status, body}` for a refusal. Every request is recorded as `{method, url, params, body}`.
 */
const wire = (answers = {}) => {
  const calls = [];
  const routes = {
    'get /admin/van-stock': OVERVIEW,
    'get /admin/vehicles': { items: [] },
    'get /admin/van-stock/counts/new': countScreen(),
    'post /admin/van-stock/counts': countRow(),
    'get /admin/van-stock/counts': { items: [], page: 1, per_page: 20, total: 0 },
    'get /admin/van-stock/vehicles/3/load-form': loadScreen(),
    'post /admin/van-stock/vehicles/3/loads': loadRow,
    'post /admin/van-stock/vehicles/3/returns': { ...loadRow, kind: 'return', count_id: null },
    'post /admin/van-stock/receipts': movementRow,
    'post /admin/van-stock/write-offs': { ...movementRow, type: 'write_off' },
    ...answers,
  };
  api.defaults.adapter = (config) => {
    const method = config.method.toLowerCase();
    const body = config.data ? JSON.parse(config.data) : undefined;
    calls.push({ method, url: config.url, params: config.params, body });
    const answer = routes[`${method} ${config.url}`];
    if (answer === undefined) return refuse(config, 404, { message: `no route ${method} ${config.url}` });
    const value = typeof answer === 'function' ? answer(config) : answer;
    if (value && value.status >= 400) return refuse(config, value.status, value.body);
    return ok(config, value, method === 'post' ? 201 : 200);
  };
  return {
    calls,
    of: (method, url) => calls.filter((c) => c.method === method && c.url === url),
  };
};

// --- The page ------------------------------------------------------------------------------------------------------

const Navigator = () => {
  const navigate = useNavigate();
  return <button type="button" onClick={() => navigate('/delivery/van-stock?count=10')}>follow another link</button>;
};
const renderPage = (url = '/delivery/van-stock') => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/delivery/van-stock" element={<><VanStock /><Navigator /></>} />
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>,
);
const vanRow = async () => within(await screen.findByTestId('van-stock-vans')).getByText('Damas').closest('tr');
const warehouseActions = async () => within(await screen.findByTestId('van-stock-warehouse-actions'));
const dialog = async (title) => {
  const titled = await screen.findByText(title, { selector: '.ant-modal-title' });
  return within(titled.closest('.ant-modal-content'));
};
// The load form's own table (the Load dialog also shows the count's result above it).
const loadRows = async (form) => within(await form.findByTestId('van-stock-load-form'));
const typeInto = async (user, input, value) => {
  await user.clear(input);
  await user.type(input, String(value));
};

const asAdmin = (flags = {}) => useAuthStore.setState({
  user: { id: 1, role: 'manager' },
  permissions: { can_manage_van_stock: true, can_write_off_stock: false, ...flags },
  isAuthenticated: true,
});

beforeEach(() => {
  vi.clearAllMocks();
  asAdmin();
});
afterEach(() => useAuthStore.setState({ user: null, permissions: {}, isAuthenticated: false }));

describe('Count', () => {
  it('counts blind', async () => {
    const http = wire();
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Count' }));
    const count = await dialog('Count Damas 01A123BC');

    // One empty box per product the screen names, and no figure of the record anywhere in the dialog.
    const boxes = await count.findAllByRole('spinbutton');
    expect(boxes).toHaveLength(2);
    boxes.forEach((box) => expect(box).toHaveValue(''));
    expect(count.getByLabelText("Qo'l nasosi")).toBe(boxes[0]);
    expect(count.getByLabelText("Ko'tarish dastagi")).toBe(boxes[1]);
    const text = screen.getByText('Count Damas 01A123BC', { selector: '.ant-modal-title' }).closest('.ant-modal-content').textContent;
    expect(text).not.toMatch(/47|46/);
    expect(http.of('get', '/admin/van-stock/counts/new')).toEqual([
      { method: 'get', url: '/admin/van-stock/counts/new', params: { vehicle_id: 3, recount_of_id: undefined }, body: undefined },
    ]);

    await typeInto(user, boxes[0], 45);
    await typeInto(user, boxes[1], 0);
    await user.click(count.getByRole('button', { name: 'Save count' }));

    await waitFor(() => expect(http.of('post', '/admin/van-stock/counts')).toHaveLength(1));
    expect(http.of('post', '/admin/van-stock/counts')[0].body).toEqual({
      vehicle_id: 3, lines: [{ product_id: 11, counted: 45 }, { product_id: 12, counted: 0 }],
    });
    // Expected vs counted only after the submit.
    const result = within(await screen.findByTestId('van-stock-count-result'));
    const pump = result.getByText("Qo'l nasosi").closest('tr');
    expect(within(pump).getAllByRole('cell').map((c) => c.textContent)).toEqual(["Qo'l nasosi", '45', '47', '-2']);
    expect(result.getByText('Cases opened: 1')).toBeInTheDocument();
  });

  it('refuses a box left empty and sends nothing', async () => {
    const http = wire();
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Count' }));
    const count = await dialog('Count Damas 01A123BC');
    const [pumpBox] = await count.findAllByRole('spinbutton');
    await typeInto(user, pumpBox, 3);
    await user.click(count.getByRole('button', { name: 'Save count' }));

    expect(await count.findByText('Type the number you counted, 0 if there is none')).toBeInTheDocument();
    expect(http.of('post', '/admin/van-stock/counts')).toEqual([]);
  });

  it('counts the warehouse with no van', async () => {
    const http = wire({ 'get /admin/van-stock/counts/new': countScreen({ vehicle: null }), 'post /admin/van-stock/counts': countRow({ vehicle: null, cases: [], lines: [] }) });
    const user = userEvent.setup();
    renderPage();

    await user.click((await warehouseActions()).getByRole('button', { name: 'Count' }));
    const count = await dialog('Count the warehouse');
    const boxes = await count.findAllByRole('spinbutton');
    await typeInto(user, boxes[0], 5);
    await typeInto(user, boxes[1], 8);
    await user.click(count.getByRole('button', { name: 'Save count' }));

    await waitFor(() => expect(http.of('post', '/admin/van-stock/counts')).toHaveLength(1));
    expect(http.of('get', '/admin/van-stock/counts/new')[0].params).toEqual({ vehicle_id: undefined, recount_of_id: undefined });
    expect(http.of('post', '/admin/van-stock/counts')[0].body).toEqual({
      vehicle_id: null, lines: [{ product_id: 11, counted: 5 }, { product_id: 12, counted: 8 }],
    });
    expect(await screen.findByText('No case opened')).toBeInTheDocument();
  });

  it('disables the count with the published reason', async () => {
    wire({ 'get /admin/van-stock/counts/new': countScreen({ block_code: 'stop_under_way' }) });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Count' }));
    const count = await dialog('Count Damas 01A123BC');
    expect(await count.findByText(SEEDED_EN.van_stock_block_stop_under_way)).toBeInTheDocument();
    expect(count.getByRole('button', { name: 'Save count' })).toBeDisabled();
  });

  it('explains a refusal', async () => {
    const http = wire({
      'post /admin/van-stock/counts': conflict('STOCK_ACTION_BLOCKED', 'This count cannot be recorded now', { block_code: 'self_record' }),
    });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Count' }));
    const count = await dialog('Count Damas 01A123BC');
    const boxes = await count.findAllByRole('spinbutton');
    await typeInto(user, boxes[0], 1);
    await typeInto(user, boxes[1], 1);
    await user.click(count.getByRole('button', { name: 'Save count' }));

    expect(await count.findByText('You drive or ride in this van, so another office person must do this')).toBeInTheDocument();
    expect(SEEDED_EN.van_stock_block_self_record).toBe('You drive or ride in this van, so another office person must do this');
    expect(screen.queryByText('This count cannot be recorded now')).toBeNull();
    expect(toast.error).not.toHaveBeenCalled();
    expect(http.of('post', '/admin/van-stock/counts')).toHaveLength(1);
  });
});

describe('a count while an earlier over case is undecided', () => {
  it('is disabled with the reason, so the same units never get a second case', async () => {
    wire({ 'get /admin/van-stock/counts/new': countScreen({ block_code: 'over_case_open' }) });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Count' }));
    const count = await dialog('Count Damas 01A123BC');
    expect(await count.findByText('An earlier count found more than the record and its case is not decided yet. Decide it before counting again')).toBeInTheDocument();
    expect(count.getByRole('button', { name: 'Save count' })).toBeDisabled();
  });
});

// Load's step 1 names itself: a count of what is already there, never the units being loaded.
const LOAD_STEP_ONE = 'Load Damas 01A123BC · step 1 of 2: count';

describe('Load', () => {
  it('says step 1 counts what is already on the van, and a plain Count does not', async () => {
    wire();
    const user = userEvent.setup();
    renderPage();
    const hint = 'First count what is already on the van, before you put anything in it. Type 0 if there is none. You type what you load on the next step.';

    await user.click(within(await vanRow()).getByRole('button', { name: 'Load' }));
    const count = await dialog(LOAD_STEP_ONE);
    expect(count.getByText(hint)).toBeInTheDocument();
    expect(await count.findByRole('button', { name: 'Save and continue' })).toBeInTheDocument();
    await user.click(count.getByRole('button', { name: 'Cancel' }));

    await user.click(within(await vanRow()).getByRole('button', { name: 'Count' }));
    const plain = await dialog('Count Damas 01A123BC');
    expect(plain.queryByText(hint)).toBeNull();
    expect(plain.getByRole('button', { name: 'Save count' })).toBeInTheDocument();
  });


  it('loads only after its count', async () => {
    const http = wire();
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Load' }));
    // Step 1: the blind count. Nothing of the load form is asked for before the count is saved.
    const count = await dialog(LOAD_STEP_ONE);
    const boxes = await count.findAllByRole('spinbutton');
    expect(http.of('get', '/admin/van-stock/vehicles/3/load-form')).toEqual([]);
    await typeInto(user, boxes[0], 45);
    await typeInto(user, boxes[1], 0);
    await user.click(count.getByRole('button', { name: 'Save and continue' }));

    // Step 2: the load form after count 9, with what is on the van after it and what today's orders need.
    const form = await dialog('Load Damas 01A123BC');
    await waitFor(() => expect(http.of('get', '/admin/van-stock/vehicles/3/load-form')).toHaveLength(1));
    expect(http.of('get', '/admin/van-stock/vehicles/3/load-form')[0].params).toEqual({ count_id: 9 });
    const rows = await loadRows(form);
    const pump = (await rows.findByText("Qo'l nasosi")).closest('tr');
    const handle = rows.getByText("Ko'tarish dastagi").closest('tr');
    expect(within(pump).getAllByRole('cell').slice(0, 3).map((c) => c.textContent)).toEqual(["Qo'l nasosi", '45', '1']);
    expect(within(handle).getAllByRole('cell').slice(0, 3).map((c) => c.textContent)).toEqual(["Ko'tarish dastagi", '0', '3']);
    expect(rows.getAllByRole('columnheader').map((h) => h.textContent)).toEqual(
      expect.arrayContaining(['Product', 'On the van after the count', "Today's orders need", 'Load']),
    );

    await typeInto(user, within(handle).getByRole('spinbutton'), 3);
    await user.click(form.getByRole('button', { name: 'Load' }));

    await waitFor(() => expect(http.of('post', '/admin/van-stock/vehicles/3/loads')).toHaveLength(1));
    // Only the boxes with units; the count the form followed.
    expect(http.of('post', '/admin/van-stock/vehicles/3/loads')[0].body).toEqual({ count_id: 9, lines: [{ product_id: 12, quantity: 3 }] });
    await waitFor(() => expect(screen.queryByText('Load Damas 01A123BC', { selector: '.ant-modal-title' })).toBeNull());
  });

  it("shows the count's result above the load form when it differed", async () => {
    wire();
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Load' }));
    const count = await dialog(LOAD_STEP_ONE);
    const boxes = await count.findAllByRole('spinbutton');
    await typeInto(user, boxes[0], 45);
    await typeInto(user, boxes[1], 0);
    await user.click(count.getByRole('button', { name: 'Save and continue' }));

    // The saved count (pump 45 counted, 47 on record) is drawn from the submit's answer, inside the Load dialog.
    const form = await dialog('Load Damas 01A123BC');
    const result = within(form.getByTestId('van-stock-load-count-result'));
    expect(result.getByText('Cases opened: 1')).toBeInTheDocument();
    expect(within(result.getByText("Qo'l nasosi").closest('tr')).getAllByRole('cell').map((c) => c.textContent))
      .toEqual(["Qo'l nasosi", '45', '47', '-2']);
  });

  it('shows no count result when the count matched', async () => {
    wire({
      'post /admin/van-stock/counts': countRow({
        matched: true, lines: [{ product_id: 11, name: "Qo'l nasosi", expected: 45, counted: 45, difference: 0 }], cases: [],
      }),
    });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Load' }));
    const count = await dialog(LOAD_STEP_ONE);
    const boxes = await count.findAllByRole('spinbutton');
    await typeInto(user, boxes[0], 45);
    await typeInto(user, boxes[1], 0);
    await user.click(count.getByRole('button', { name: 'Save and continue' }));

    const form = await dialog('Load Damas 01A123BC');
    await (await loadRows(form)).findByText("Qo'l nasosi");
    expect(form.queryByTestId('van-stock-load-count-result')).toBeNull();
  });

  it("reads whether the count differed from the backend's `matched`, never from its lines", async () => {
    wire({
      'post /admin/van-stock/counts': countRow({
        matched: false, lines: [{ product_id: 11, name: "Qo'l nasosi", expected: 45, counted: 45, difference: 0 }], cases: [],
      }),
    });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Load' }));
    const count = await dialog(LOAD_STEP_ONE);
    const boxes = await count.findAllByRole('spinbutton');
    await typeInto(user, boxes[0], 45);
    await typeInto(user, boxes[1], 0);
    await user.click(count.getByRole('button', { name: 'Save and continue' }));

    const form = await dialog('Load Damas 01A123BC');
    expect(await form.findByTestId('van-stock-load-count-result')).toBeInTheDocument();
  });

  it("disables the van's Load before any count with the reason the overview publishes", async () => {
    const http = wire({ 'get /admin/van-stock': withVan({ load_block_code: 'no_driver' }) });
    renderPage();

    const row = within(await vanRow());
    expect(row.getByRole('button', { name: 'Load' })).toBeDisabled();
    expect(row.getByText(SEEDED_EN.van_stock_block_no_driver)).toBeInTheDocument();
    // Take back and Count stay open: they are not loads.
    expect(row.getByRole('button', { name: 'Take back' })).toBeEnabled();
    expect(row.getByRole('button', { name: 'Count' })).toBeEnabled();
    expect(http.of('get', '/admin/van-stock/counts/new')).toEqual([]);
  });

  it('disables Load with the published reason', async () => {
    const http = wire({ 'get /admin/van-stock/vehicles/3/load-form': loadScreen({ block_code: 'open_case' }) });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Load' }));
    const count = await dialog(LOAD_STEP_ONE);
    const boxes = await count.findAllByRole('spinbutton');
    await typeInto(user, boxes[0], 45);
    await typeInto(user, boxes[1], 0);
    await user.click(count.getByRole('button', { name: 'Save and continue' }));

    const form = await dialog('Load Damas 01A123BC');
    expect(await form.findByText(SEEDED_EN.van_stock_block_open_case)).toBeInTheDocument();
    expect(SEEDED_EN.van_stock_block_open_case).toBe('This van or its driver has an open stock case. Decide it first');
    expect(form.getByRole('button', { name: 'Load' })).toBeDisabled();

    // Once the cases are decided the form is asked again for the same count.
    await user.click(form.getByRole('button', { name: 'Check again' }));
    await waitFor(() => expect(http.of('get', '/admin/van-stock/vehicles/3/load-form')).toHaveLength(2));
    expect(http.of('get', '/admin/van-stock/vehicles/3/load-form').map((c) => c.params)).toEqual([{ count_id: 9 }, { count_id: 9 }]);
    expect(http.of('post', '/admin/van-stock/vehicles/3/loads')).toEqual([]);
  });
});

describe('every write explains its own refusal, never a toast', () => {
  const blocked = (code) => conflict('STOCK_ACTION_BLOCKED', 'This stock action cannot be recorded now', { block_code: code });

  it('a load the warehouse cannot cover', async () => {
    wire({ 'post /admin/van-stock/vehicles/3/loads': blocked('warehouse_short') });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Load' }));
    const count = await dialog(LOAD_STEP_ONE);
    const boxes = await count.findAllByRole('spinbutton');
    await typeInto(user, boxes[0], 45);
    await typeInto(user, boxes[1], 0);
    await user.click(count.getByRole('button', { name: 'Save and continue' }));
    const form = await dialog('Load Damas 01A123BC');
    const pump = (await (await loadRows(form)).findByText("Qo'l nasosi")).closest('tr');
    await typeInto(user, within(pump).getByRole('spinbutton'), 99);
    await user.click(form.getByRole('button', { name: 'Load' }));

    expect(await form.findByText(SEEDED_EN.van_stock_block_warehouse_short)).toBeInTheDocument();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('a take back from a van the admin rides in', async () => {
    const http = wire({ 'post /admin/van-stock/vehicles/3/returns': blocked('self_record') });
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Take back' }));
    const back = await dialog('Take back from Damas 01A123BC');
    await typeInto(user, back.getByLabelText("Qo'l nasosi"), 2);
    await user.click(back.getByRole('button', { name: 'Take back' }));

    expect(await back.findByText(SEEDED_EN.van_stock_block_self_record)).toBeInTheDocument();
    expect(http.of('post', '/admin/van-stock/vehicles/3/returns')[0].body).toEqual({ lines: [{ product_id: 11, quantity: 2 }] });
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('a receipt of a product that is not an accessory', async () => {
    wire({ 'post /admin/van-stock/receipts': conflict('STOCK_PRODUCT_NOT_ACCESSORY', 'Only accessories are kept as stock') });
    const user = userEvent.setup();
    renderPage();

    await user.click((await warehouseActions()).getByRole('button', { name: 'Receive' }));
    const receive = await dialog('Receive into the warehouse');
    await user.click(receive.getByLabelText('Product'));
    await user.click(await screen.findByTitle("Qo'l nasosi"));
    await typeInto(user, receive.getByLabelText('Quantity'), 5);
    await user.click(receive.getByLabelText('Reason'));
    await user.click(await screen.findByTitle('From a supplier'));
    await user.click(receive.getByRole('button', { name: 'Receive' }));

    expect(await receive.findByText(SEEDED_EN.van_stock_error_stock_product_not_accessory)).toBeInTheDocument();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('a write-off of more than the warehouse holds', async () => {
    asAdmin({ can_write_off_stock: true });
    wire({ 'post /admin/van-stock/write-offs': blocked('balance_below_zero') });
    const user = userEvent.setup();
    renderPage();

    await user.click((await warehouseActions()).getByRole('button', { name: 'Write off' }));
    const writeOff = await dialog('Write off warehouse stock');
    await user.click(writeOff.getByLabelText('Product'));
    await user.click(await screen.findByTitle("Qo'l nasosi"));
    await typeInto(user, writeOff.getByLabelText('Quantity'), 50);
    await user.click(writeOff.getByLabelText('Reason'));
    await user.click(await screen.findByTitle('Damaged'));
    await user.click(writeOff.getByRole('button', { name: 'Write off' }));

    expect(await writeOff.findByText(SEEDED_EN.van_stock_block_balance_below_zero)).toBeInTheDocument();
    expect(toast.error).not.toHaveBeenCalled();
  });
});

describe('Take back, Receive and Write off', () => {
  it('takes back what the office took off the van, no count', async () => {
    const http = wire();
    const user = userEvent.setup();
    renderPage();

    await user.click(within(await vanRow()).getByRole('button', { name: 'Take back' }));
    const back = await dialog('Take back from Damas 01A123BC');
    // Not a count: the record on board is shown beside the box.
    expect(back.getByText("Qo'l nasosi").closest('tr')).toHaveTextContent('47');
    await typeInto(user, back.getByLabelText("Qo'l nasosi"), 4);
    await user.click(back.getByRole('button', { name: 'Take back' }));

    await waitFor(() => expect(http.of('post', '/admin/van-stock/vehicles/3/returns')).toHaveLength(1));
    expect(http.of('post', '/admin/van-stock/vehicles/3/returns')[0].body).toEqual({ lines: [{ product_id: 11, quantity: 4 }] });
    expect(http.of('get', '/admin/van-stock/counts/new')).toEqual([]);
  });

  it('receives units with a reason, a note and one retry key per dialog', async () => {
    let attempts = 0;
    const http = wire({
      'post /admin/van-stock/receipts': () => {
        attempts += 1;
        return attempts === 1 ? { status: 503, body: { message: 'Service unavailable' } } : movementRow;
      },
    });
    const user = userEvent.setup();
    renderPage();

    await user.click((await warehouseActions()).getByRole('button', { name: 'Receive' }));
    const receive = await dialog('Receive into the warehouse');
    await user.click(receive.getByLabelText('Product'));
    await user.click(await screen.findByTitle("Ko'tarish dastagi"));
    await typeInto(user, receive.getByLabelText('Quantity'), 12);
    await user.click(receive.getByLabelText('Reason'));
    await user.click(await screen.findByTitle('Already on the shelf'));
    await user.type(receive.getByLabelText('Note'), 'Shelf B');
    await user.click(receive.getByRole('button', { name: 'Receive' }));
    await waitFor(() => expect(http.of('post', '/admin/van-stock/receipts')).toHaveLength(1));

    // The retry after a failure carries the same key, so a receipt the server did record is not recorded twice.
    await user.click(receive.getByRole('button', { name: 'Receive' }));
    await waitFor(() => expect(screen.queryByText('Receive into the warehouse', { selector: '.ant-modal-title' })).toBeNull());

    const [first, retry] = http.of('post', '/admin/van-stock/receipts');
    expect(first.body).toEqual({
      product_id: 12, quantity: 12, reason: 'already_in_stock', note: 'Shelf B', idempotency_key: expect.any(String),
    });
    expect(first.body.idempotency_key.length).toBeGreaterThan(0);
    expect(first.body.idempotency_key.length).toBeLessThanOrEqual(64);
    expect(retry.body).toEqual(first.body);
  });

  it('offers exactly the reasons the overview publishes, and the note length it publishes', async () => {
    wire({ 'get /admin/van-stock': { ...OVERVIEW, receipt_reasons: ['supplier', 'from_the_moon'], note_max_length: 300 } });
    const user = userEvent.setup();
    renderPage();

    await user.click((await warehouseActions()).getByRole('button', { name: 'Receive' }));
    const receive = await dialog('Receive into the warehouse');
    expect(receive.getByLabelText('Note')).toHaveAttribute('maxlength', '300');
    await user.click(receive.getByLabelText('Reason'));
    const options = [...document.querySelectorAll('.ant-select-item-option')].map((o) => o.textContent);
    // A reason with no seeded row shows its value rather than vanishing.
    expect(options).toEqual([reasonLabel('supplier'), 'from_the_moon']);
  });

  it('hides Write off without the flag', async () => {
    wire();
    renderPage();

    const actions = await warehouseActions();
    expect(actions.getByRole('button', { name: 'Receive' })).toBeInTheDocument();
    expect(actions.queryByRole('button', { name: 'Write off' })).toBeNull();
  });

  it('writes off warehouse units for an admin with the flag', async () => {
    asAdmin({ can_write_off_stock: true });
    const http = wire();
    const user = userEvent.setup();
    renderPage();

    await user.click((await warehouseActions()).getByRole('button', { name: 'Write off' }));
    const writeOff = await dialog('Write off warehouse stock');
    await user.click(writeOff.getByLabelText('Reason'));
    // The reasons the overview publishes, in its order, each worded by its seeded row.
    const options = [...document.querySelectorAll('.ant-select-item-option')].map((o) => o.textContent);
    expect(options).toEqual(OVERVIEW.write_off_reasons.map(reasonLabel));
    expect(options.every(Boolean)).toBe(true);
    await user.click(await screen.findByTitle(reasonLabel('lost')));
    await user.click(writeOff.getByLabelText('Product'));
    await user.click(await screen.findByTitle("Qo'l nasosi"));
    await typeInto(user, writeOff.getByLabelText('Quantity'), 1);
    await user.click(writeOff.getByRole('button', { name: 'Write off' }));

    await waitFor(() => expect(http.of('post', '/admin/van-stock/write-offs')).toHaveLength(1));
    expect(http.of('post', '/admin/van-stock/write-offs')[0].body).toEqual({
      product_id: 11, quantity: 1, reason: 'lost', idempotency_key: expect.any(String),
    });
  });
});

describe('the ?count=<id> deep link', () => {
  const linked = countRow({ id: 9, answer: 'disagreed' });

  it('opens the Counts tab on that count, read through the list by id', async () => {
    const http = wire({
      'get /admin/van-stock/counts': (config) => (config.params?.id === '9'
        ? { items: [linked], page: 1, per_page: 20, total: 1 }
        : { items: [], page: 1, per_page: 20, total: 0 }),
    });
    renderPage('/delivery/van-stock?count=9');

    expect(await screen.findByRole('tab', { name: 'Counts', selected: true })).toBeInTheDocument();
    const card = within(await screen.findByTestId('van-stock-linked-count'));
    expect(await card.findByText('Count #9')).toBeInTheDocument();
    expect(card.getByText('Damas 01A123BC')).toBeInTheDocument();
    expect(card.getByText('Driver disagreed')).toBeInTheDocument();
    expect(within(card.getByText("Qo'l nasosi").closest('tr')).getAllByRole('cell').map((c) => c.textContent)).toEqual(["Qo'l nasosi", '45', '47', '-2']);
    expect(http.of('get', '/admin/van-stock/counts').map((c) => c.params)).toContainEqual({ id: '9' });
  });

  it('says so when the linked count is not there', async () => {
    wire();
    renderPage('/delivery/van-stock?count=404');

    const card = within(await screen.findByTestId('van-stock-linked-count'));
    expect(await card.findByText('This count was not found')).toBeInTheDocument();
  });

  it('switches to the Counts tab when another link is followed while the page is open', async () => {
    const http = wire();
    const user = userEvent.setup();
    renderPage('/delivery/van-stock');

    expect(await screen.findByRole('tab', { name: 'Stock', selected: true })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'follow another link' }));

    expect(await screen.findByRole('tab', { name: 'Counts', selected: true })).toBeInTheDocument();
    await waitFor(() => expect(http.of('get', '/admin/van-stock/counts').map((c) => c.params)).toContainEqual({ id: '10' }));
  });

  it('lists every count on the Counts tab, newest first as the backend pages them', async () => {
    const http = wire({ 'get /admin/van-stock/counts': { items: [linked, countRow({ id: 8, vehicle: null, answer: null, cases: [] })], page: 1, per_page: 20, total: 2 } });
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Counts' }));
    const table = within(await screen.findByTestId('van-stock-counts'));
    await table.findByText('Damas 01A123BC');
    expect(table.getByText('Warehouse')).toBeInTheDocument();
    expect(http.of('get', '/admin/van-stock/counts')[0].params).toEqual({ page: 1, per_page: 20 });
  });
});
