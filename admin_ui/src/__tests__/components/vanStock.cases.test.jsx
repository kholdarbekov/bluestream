/**
 * The Van stock page's Cases, Movements, Counts, Transfers and Handovers tabs (spec 2026-11-18 §6.16, §6.17, §6.23,
 * §6.27), the case decision dialog and the `?case=<id>` / `?transfer=<id>` deep links.
 *
 * The REAL page, vanStockService, staffService and api.js run; only the wire is stubbed (`api.defaults.adapter`), so
 * every assertion on a request is the exact path, query and body the browser sends, and "no toast" is api.js's own
 * `handledErrorCodes` path. The admin reads the seeded English: `staff:` keys resolve to the rows of
 * scripts/seed_ui_van_stock_translations.py. The dialog decides nothing: every decision, block and charge fact below
 * is the case row's (`VanStockService.case_rows`).
 */
import React from 'react';
import axios, { AxiosError } from 'axios';
import toast from 'react-hot-toast';
import { message } from 'antd';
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
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { csrf_token: 'test-csrf' } });
  api = (await import('../../services/api')).default;
  VanStock = (await import('../../pages/VanStock')).default;
});

// What the admin reads for a published value of a family: its seeded row.
const word = (prefix, value) => SEEDED_EN[`van_stock_${prefix}_${value}`];

// --- The backend's payloads ---------------------------------------------------------------------------------------

const DAMAS = { id: 3, name: 'Damas', plate_number: '01A123BC' };
const LABO = { id: 4, name: 'Labo', plate_number: null };
const OVERVIEW = {
  products: [{ product_id: 11, name: "Qo'l nasosi", warehouse: 5, on_vans: 2, in_transit: 0, in_cases: 2, on_open_orders: 0, available: 5, alert_at: 0, over_promised: false }],
  warehouse: { last_count: null },
  vans: [],
  open_cases_count: 1,
  receipt_reasons: ['supplier', 'already_in_stock'],
  write_off_reasons: ['damaged', 'lost', 'theft_reported', 'entry_error'],
  note_max_length: 1000,
};
// `VanStockService.case_rows`: a van count short, with the dialog's facts and `case_rules` for this admin.
const caseRow = (overrides = {}) => ({
  id: 70,
  kind: 'van_short',
  status: 'open',
  product_id: 11,
  product_name: "Qo'l nasosi",
  vehicle: DAMAS,
  from_vehicle: DAMAS,
  to_vehicle: null,
  driver_id: 31,
  driver_name: 'Aziz',
  second_driver_id: null,
  second_driver_name: null,
  opened_by_name: 'Malika',
  count_id: 9,
  load_id: null,
  transfer_id: null,
  order_id: null,
  quantity: 2,
  discovered_at: '2026-11-20T05:30:00+00:00',
  unit_price: 60000,
  value: 120000,
  charge_deadline: '2027-02-20',
  days_to_deadline: 81,
  lawyer_note: false,
  explanation: 'Ikkitasini mijozga berib yubordim',
  explained_at: '2026-11-20T08:00:00+00:00',
  second_explanation: null,
  second_explained_at: null,
  witness_note: null,
  decision: null,
  decision_reason: null,
  charge_amount: null,
  decided_by_name: null,
  decided_at: null,
  flagged_self: false,
  notes: null,
  case_rules: { can_decide: true, allowed_decisions: ['found', 'counting_error', 'charge', 'write_off'], blocked_decisions: [] },
  // `VanStockService.decision_effects`: what each decision does to the balances.
  decision_effects: {
    found: { warehouse: 0, vans: 2 }, counting_error: { warehouse: 0, vans: 2 }, charge: { warehouse: 0, vans: 0 }, write_off: { warehouse: 0, vans: 0 },
  },
  ...overrides,
});
const page = (items, extra = {}) => ({ items, page: 1, per_page: 20, total: items.length, ...extra });
const casesPage = (items, extra = {}) => page(items, { charged_total: null, ...extra });

// --- The wire ------------------------------------------------------------------------------------------------------

const ok = (config, data, status = 200) => Promise.resolve({ data: { success: true, data }, status, statusText: 'OK', headers: {}, config });
const refuse = (config, status, body) => Promise.reject(
  new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, null, {
    status, statusText: '', data: body, headers: {}, config,
  }),
);

const wire = (answers = {}) => {
  const calls = [];
  const routes = {
    'get /admin/van-stock': OVERVIEW,
    'get /admin/vehicles': { items: [{ ...DAMAS, is_active: true, deactivate_block_code: null }, { ...LABO, is_active: true, deactivate_block_code: null }] },
    'get /admin/staff/delivery-persons': { items: [{ id: 5, user_id: 31, full_name: 'Aziz' }, { id: 6, user_id: 32, full_name: 'Bobur' }] },
    'get /admin/van-stock/cases': casesPage([]),
    'get /admin/van-stock/movements': page([]),
    'get /admin/van-stock/counts': page([]),
    'get /admin/van-stock/transfers': page([]),
    'get /admin/van-stock/handovers': page([]),
    'get /admin/settings/client': {}, // the admin panel's own settings: none saved
    ...answers,
  };
  api.defaults.adapter = (config) => {
    const method = config.method.toLowerCase();
    const body = config.data ? JSON.parse(config.data) : undefined;
    calls.push({ method, url: config.url, params: config.params, body });
    const answer = routes[`${method} ${config.url}`];
    if (answer === undefined) return refuse(config, 404, { message: `no route ${method} ${config.url}` });
    const value = typeof answer === 'function' ? answer(config, body) : answer;
    if (value && value.status >= 400) return refuse(config, value.status, value.body);
    return ok(config, value);
  };
  return { calls, of: (method, url) => calls.filter((c) => c.method === method && c.url === url) };
};
// The cases list: the linked case by `id`, the given page otherwise.
const casesById = (linked, rest = casesPage([])) => (config) => (
  config.params?.id === String(linked?.id) ? casesPage([linked]) : rest
);

// --- The page ------------------------------------------------------------------------------------------------------

const Navigator = () => {
  const navigate = useNavigate();
  return <button type="button" onClick={() => navigate('/delivery/van-stock?transfer=8')}>follow a transfer link</button>;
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
const dialog = async (title) => {
  const titled = await screen.findByText(title, { selector: '.ant-modal-title' });
  return within(titled.closest('.ant-modal-content'));
};
const caseTitle = (row = caseRow()) => `Case #${row.id} · ${word('case_kind', row.kind)}`;
const decisionRadio = (scope, decision) => scope.getByRole('radio', { name: new RegExp(`^${word('decision', decision)}`) });
const pick = async (select, label) => {
  fireEvent.mouseDown(select.querySelector('.ant-select-selector'));
  const option = () => [...document.querySelectorAll('.ant-select-dropdown .ant-select-item-option')]
    .find((o) => o.getAttribute('title') === label && !o.closest('.ant-select-dropdown-hidden'));
  await waitFor(() => expect(option()).toBeTruthy());
  fireEvent.click(option());
};
const filter = (label) => screen.getByRole('combobox', { name: label }).closest('.ant-select');

const asManager = () => useAuthStore.setState({
  user: { id: 1, role: 'manager' },
  permissions: { can_manage_van_stock: true, can_write_off_stock: false },
  isAuthenticated: true,
});

beforeEach(() => {
  vi.clearAllMocks();
  // The month picker opens on the current month and the transfers' age runs from now: pin both (only Date is faked).
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-01T07:00:00Z'));
  asManager();
});
afterEach(() => {
  message.destroy(); // a toast outlives the test that raised it
  vi.useRealTimers();
  useAuthStore.setState({ user: null, permissions: {}, isAuthenticated: false });
});

describe('the decision dialog', () => {
  it('offers only the published decisions', async () => {
    const linked = caseRow({
      case_rules: {
        can_decide: true,
        allowed_decisions: ['found', 'counting_error'],
        blocked_decisions: [{ decision: 'charge', block_code: 'charge_deadline_passed' }],
      },
    });
    const http = wire({
      'get /admin/van-stock/cases': casesById(linked),
      'post /admin/van-stock/cases/70/decide': caseRow({ status: 'decided', decision: 'found' }),
    });
    const user = userEvent.setup();
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle(linked));
    expect(decisionRadio(box, 'found')).toBeEnabled();
    expect(decisionRadio(box, 'counting_error')).toBeEnabled();
    expect(decisionRadio(box, 'charge')).toBeDisabled();
    // The blocked decision says why, in the case-block family's copy.
    expect(box.getByText(SEEDED_EN.van_stock_case_block_charge_deadline_passed)).toBeInTheDocument();
    // A decision the case does not publish is not drawn at all.
    expect(box.queryByRole('radio', { name: new RegExp(`^${word('decision', 'write_off')}`) })).toBeNull();
    expect(box.getAllByRole('radio')).toHaveLength(3);

    await user.click(decisionRadio(box, 'found'));
    await user.type(box.getByLabelText('Note'), 'Found under the seat');
    await user.click(box.getByRole('button', { name: 'Save decision' }));

    await waitFor(() => expect(http.of('post', '/admin/van-stock/cases/70/decide')).toHaveLength(1));
    // Exactly `StockCaseDecide`'s body: no reason, N or witness for this decision.
    expect(http.of('post', '/admin/van-stock/cases/70/decide')[0].body).toEqual({ decision: 'found', note: 'Found under the seat' });
    await waitFor(() => expect(screen.queryByText(caseTitle(linked), { selector: '.ant-modal-title' })).toBeNull());
  });

  it('says under each decision what it does to the warehouse, the van and the total', async () => {
    const linked = caseRow({
      kind: 'van_over',
      quantity: 5,
      case_rules: { can_decide: true, allowed_decisions: ['found', 'load_not_recorded', 'counting_error'], blocked_decisions: [] },
      decision_effects: {
        found: { warehouse: 0, vans: 5 }, load_not_recorded: { warehouse: -5, vans: 5 }, counting_error: { warehouse: 0, vans: 0 },
      },
    });
    wire({ 'get /admin/van-stock/cases': casesById(linked) });
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle(linked));
    const under = (decision) => decisionRadio(box, decision).closest('.ant-radio-wrapper').textContent;
    expect(under('found')).toContain('Adds 5 to the van and to the total. Nothing is taken from the warehouse');
    expect(under('load_not_recorded')).toContain('Moves 5 from the warehouse to the van. The total stays the same');
    expect(under('counting_error')).toContain('The stock on record does not change');
  });

  it('words the warehouse decisions, and says nothing for Correct to N', async () => {
    const linked = caseRow({
      kind: 'warehouse_over',
      quantity: 3,
      case_rules: { can_decide: true, allowed_decisions: ['found', 'load_not_recorded', 'corrected'], blocked_decisions: [] },
      decision_effects: { found: { warehouse: 3, vans: 0 }, load_not_recorded: { warehouse: -1, vans: 0 } },
    });
    wire({ 'get /admin/van-stock/cases': casesById(linked) });
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle(linked));
    const under = (decision) => decisionRadio(box, decision).closest('.ant-radio-wrapper').textContent;
    expect(under('found')).toContain('Adds 3 to the warehouse and to the total');
    expect(under('load_not_recorded')).toContain('Takes 1 off the warehouse and the total');
    expect(under('corrected')).toBe(word('decision', 'corrected'));
  });

  it('refuses Save without a decision or a note, and sends nothing', async () => {
    const http = wire({ 'get /admin/van-stock/cases': casesById(caseRow()) });
    const user = userEvent.setup();
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle());
    await user.click(box.getByRole('button', { name: 'Save decision' }));
    expect(await box.findByText('Choose the decision')).toBeInTheDocument();
    expect(box.getByText('Write a note: every decision needs one')).toBeInTheDocument();
    expect(http.of('post', '/admin/van-stock/cases/70/decide')).toEqual([]);
  });

  it('draws every decision disabled when the case cannot be decided by this admin', async () => {
    const linked = caseRow({
      case_rules: {
        can_decide: false,
        allowed_decisions: [],
        blocked_decisions: ['found', 'counting_error', 'charge', 'write_off'].map((decision) => ({ decision, block_code: 'self_decision' })),
      },
    });
    wire({ 'get /admin/van-stock/cases': casesById(linked) });
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle(linked));
    box.getAllByRole('radio').forEach((radio) => expect(radio).toBeDisabled());
    expect(box.getAllByText(SEEDED_EN.van_stock_case_block_self_decision)).toHaveLength(4);
    expect(box.getByRole('button', { name: 'Save decision' })).toBeDisabled();
  });

  it('shows what a charge needs', async () => {
    const http = wire({
      'get /admin/van-stock/cases': casesById(caseRow()),
      'post /admin/van-stock/cases/70/decide': caseRow({ status: 'decided', decision: 'charge' }),
    });
    const user = userEvent.setup();
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle());
    const facts = within(box.getByTestId('van-stock-case-facts'));
    // The driver's written explanation, the day's unit price and the value, when it was found, the deadline.
    expect(facts.getByText('Ikkitasini mijozga berib yubordim')).toBeInTheDocument();
    expect(facts.getByText('60,000')).toBeInTheDocument();
    expect(facts.getByText('120,000')).toBeInTheDocument();
    expect(facts.getByText('Nov 20, 2026 10:30')).toBeInTheDocument();
    expect(facts.getByText('Feb 20, 2027 · 81 days left')).toBeInTheDocument();
    // The charge screen's lines (spec §6.16): the salary cap always, the lawyer only when the backend says so.
    expect(box.getByText(SEEDED_EN.van_stock_decide_salary_cap)).toBeInTheDocument();
    expect(box.queryByText(SEEDED_EN.van_stock_decide_lawyer)).toBeNull();
    // The witness box is always offered with Charge and never required here: whether the charge has its evidence is
    // the backend's rule (STOCK_CHARGE_EVIDENCE_REQUIRED). Left empty, it is not sent.
    await user.click(decisionRadio(box, 'charge'));
    expect(box.getByLabelText('Witness of the refusal')).toBeInTheDocument();
    await user.type(box.getByLabelText('Note'), 'Charged for two');
    await user.click(box.getByRole('button', { name: 'Save decision' }));

    await waitFor(() => expect(http.of('post', '/admin/van-stock/cases/70/decide')).toHaveLength(1));
    expect(http.of('post', '/admin/van-stock/cases/70/decide')[0].body).toEqual({ decision: 'charge', note: 'Charged for two' });
  });

  it('adds the lawyer line when the case carries it, and asks for a witness when there is no explanation', async () => {
    const linked = caseRow({ lawyer_note: true, explanation: null, explained_at: null });
    const http = wire({
      'get /admin/van-stock/cases': casesById(linked),
      'post /admin/van-stock/cases/70/decide': caseRow({ status: 'decided', decision: 'charge' }),
    });
    const user = userEvent.setup();
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle(linked));
    expect(box.getByText(SEEDED_EN.van_stock_decide_lawyer)).toBeInTheDocument();
    expect(box.getByText('No written explanation yet')).toBeInTheDocument();
    await user.click(decisionRadio(box, 'charge'));
    await user.type(box.getByLabelText('Witness of the refusal'), 'Malika saw him refuse');
    await user.type(box.getByLabelText('Note'), 'Charged');
    await user.click(box.getByRole('button', { name: 'Save decision' }));

    await waitFor(() => expect(http.of('post', '/admin/van-stock/cases/70/decide')).toHaveLength(1));
    expect(http.of('post', '/admin/van-stock/cases/70/decide')[0].body).toEqual({
      decision: 'charge', note: 'Charged', witness_note: 'Malika saw him refuse',
    });
  });

  it('reads the case again after a refusal, so the decisions drawn are its rules now', async () => {
    const before = caseRow();
    const after = caseRow({
      case_rules: {
        can_decide: true,
        allowed_decisions: ['counting_error', 'charge', 'write_off'],
        blocked_decisions: [{ decision: 'found', block_code: 'waiting_for_answer' }],
      },
    });
    let decided = false;
    const http = wire({
      'get /admin/van-stock/cases': (config) => (config.params?.id === '70' ? casesPage([decided ? after : before]) : casesPage([])),
      'post /admin/van-stock/cases/70/decide': () => {
        decided = true;
        return {
          status: 409,
          body: {
            error: 'Conflict', message: 'This decision cannot be taken on the case now', status_code: 409,
            error_code: 'STOCK_CASE_DECISION_BLOCKED', details: { block_code: 'waiting_for_answer' },
          },
        };
      },
    });
    const user = userEvent.setup();
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle());
    expect(decisionRadio(box, 'found')).toBeEnabled();
    await user.click(decisionRadio(box, 'found'));
    await user.type(box.getByLabelText('Note'), 'x');
    await user.click(box.getByRole('button', { name: 'Save decision' }));

    // The refusal's copy, then the fresh rules: Found is now drawn disabled with its reason, and unpicked.
    await waitFor(() => expect(decisionRadio(box, 'found')).toBeDisabled());
    expect(box.getAllByText(SEEDED_EN.van_stock_case_block_waiting_for_answer)).toHaveLength(2);
    expect(decisionRadio(box, 'found')).not.toBeChecked();
    expect(http.of('get', '/admin/van-stock/cases').map((c) => c.params).filter((p) => p?.id === '70')).toHaveLength(2);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('writes off with a reason the overview publishes', async () => {
    const http = wire({
      'get /admin/van-stock/cases': casesById(caseRow()),
      'post /admin/van-stock/cases/70/decide': caseRow({ status: 'decided', decision: 'write_off' }),
    });
    const user = userEvent.setup();
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle());
    await user.click(decisionRadio(box, 'write_off'));
    await user.click(box.getByLabelText('Reason'));
    const options = [...document.querySelectorAll('.ant-select-item-option')].map((o) => o.textContent);
    expect(options).toEqual(OVERVIEW.write_off_reasons.map((r) => SEEDED_EN[`van_stock_reason_${r}`]));
    await user.click(await screen.findByTitle(SEEDED_EN.van_stock_reason_lost));
    await user.type(box.getByLabelText('Note'), 'Lost on the route');
    await user.click(box.getByRole('button', { name: 'Save decision' }));

    await waitFor(() => expect(http.of('post', '/admin/van-stock/cases/70/decide')).toHaveLength(1));
    expect(http.of('post', '/admin/van-stock/cases/70/decide')[0].body).toEqual({ decision: 'write_off', note: 'Lost on the route', reason: 'lost' });
  });

  it('sends N with Correct to N', async () => {
    const linked = caseRow({
      kind: 'load_disputed',
      charge_deadline: null,
      days_to_deadline: null,
      case_rules: { can_decide: true, allowed_decisions: ['recorded_right', 'corrected'], blocked_decisions: [] },
    });
    const http = wire({
      'get /admin/van-stock/cases': casesById(linked),
      'post /admin/van-stock/cases/70/decide': { ...linked, status: 'decided', decision: 'corrected' },
    });
    const user = userEvent.setup();
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle(linked));
    // No charge is possible on this case: no salary-cap line.
    expect(box.queryByText(SEEDED_EN.van_stock_decide_salary_cap)).toBeNull();
    await user.click(decisionRadio(box, 'corrected'));
    await user.type(box.getByLabelText('The right number'), '4');
    await user.type(box.getByLabelText('Note'), 'Driver counted 4');
    await user.click(box.getByRole('button', { name: 'Save decision' }));

    await waitFor(() => expect(http.of('post', '/admin/van-stock/cases/70/decide')).toHaveLength(1));
    expect(http.of('post', '/admin/van-stock/cases/70/decide')[0].body).toEqual({ decision: 'corrected', note: 'Driver counted 4', quantity: 4 });
  });

  it.each([
    ['STOCK_CASE_SELF_DECISION', 403, undefined, SEEDED_EN.van_stock_error_stock_case_self_decision],
    ['STOCK_CASE_DECISION_BLOCKED', 409, { block_code: 'warehouse_short' }, SEEDED_EN.van_stock_case_block_warehouse_short],
    ['STOCK_CHARGE_EVIDENCE_REQUIRED', 422, undefined, SEEDED_EN.van_stock_error_stock_charge_evidence_required],
  ])('explains a %s refusal in its own copy, never a toast', async (code, status, details, copy) => {
    const http = wire({
      'get /admin/van-stock/cases': casesById(caseRow()),
      'post /admin/van-stock/cases/70/decide': {
        status,
        body: { error: 'Refused', message: 'Plain English from the backend', status_code: status, error_code: code, ...(details ? { details } : {}) },
      },
    });
    const user = userEvent.setup();
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle());
    await user.click(decisionRadio(box, 'found'));
    await user.type(box.getByLabelText('Note'), 'x');
    await user.click(box.getByRole('button', { name: 'Save decision' }));

    expect(await box.findByText(copy)).toBeInTheDocument();
    expect(copy).toBeTruthy();
    expect(box.queryByText('Plain English from the backend')).toBeNull();
    expect(toast.error).not.toHaveBeenCalled();
    expect(http.of('post', '/admin/van-stock/cases/70/decide')).toHaveLength(1);
  });

  it('shows a decided case read-only with its decision, charge and flag', async () => {
    const linked = caseRow({
      status: 'decided',
      decision: 'charge',
      charge_amount: 120000,
      decided_by_name: 'Admin User',
      decided_at: '2026-11-25T06:00:00+00:00',
      flagged_self: true,
      notes: 'Charged for two',
      days_to_deadline: null,
      case_rules: {
        can_decide: false,
        allowed_decisions: [],
        blocked_decisions: ['found', 'counting_error', 'charge', 'write_off'].map((decision) => ({ decision, block_code: 'not_open' })),
      },
    });
    wire({ 'get /admin/van-stock/cases': casesById(linked) });
    renderPage('/delivery/van-stock?case=70');

    const box = await dialog(caseTitle(linked));
    const decided = within(box.getByTestId('van-stock-case-decided'));
    expect(decided.getByText(word('decision', 'charge'))).toBeInTheDocument();
    expect(decided.getByText('120,000')).toBeInTheDocument();
    expect(decided.getByText('Charged for two')).toBeInTheDocument();
    expect(decided.getByText(SEEDED_EN.van_stock_cases_flagged_self)).toBeInTheDocument();
    expect(box.queryByRole('radio')).toBeNull();
  });
});

describe('the Cases tab', () => {
  it('totals charges by month', async () => {
    const charged = caseRow({ status: 'decided', decision: 'charge', charge_amount: 120000, decided_at: '2026-11-25T06:00:00+00:00' });
    const http = wire({
      'get /admin/van-stock/cases': (config) => (config.params?.decision === 'charge' && config.params?.month === '2026-11'
        ? casesPage([charged, { ...charged, id: 71 }], { charged_total: 240000 })
        : casesPage([caseRow()])),
    });
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Cases' }));
    await within(await screen.findByTestId('van-stock-cases')).findByText('Aziz');
    expect(http.of('get', '/admin/van-stock/cases')[0].params).toEqual({ page: 1, per_page: 20 });
    expect(screen.queryByTestId('van-stock-charged-total')).toBeNull();

    await pick(filter('Decision'), word('decision', 'charge'));
    const month = screen.getByLabelText('Decision month');
    fireEvent.mouseDown(month);
    fireEvent.click(month);
    await waitFor(() => expect(document.querySelector('.ant-picker-dropdown td[title="2026-11"]')).not.toBeNull());
    fireEvent.click(document.querySelector('.ant-picker-dropdown td[title="2026-11"]'));

    // The backend's sum for the filter, never added up on the page.
    expect(await screen.findByTestId('van-stock-charged-total')).toHaveTextContent('Charged total: 240,000');
    expect(http.of('get', '/admin/van-stock/cases').at(-1).params).toEqual({ page: 1, per_page: 20, decision: 'charge', month: '2026-11' });
  });

  it('filters by van, driver, kind and status, with the routes\' own query names', async () => {
    const http = wire({ 'get /admin/van-stock/cases': casesPage([caseRow()]) });
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Cases' }));
    await within(await screen.findByTestId('van-stock-cases')).findByText('Aziz');
    await pick(filter('Van'), 'Labo');
    await pick(filter('Driver'), 'Bobur');
    await pick(filter('Kind'), word('case_kind', 'transfer_short'));
    await pick(filter('Status'), word('case_status', 'open'));

    await waitFor(() => expect(http.of('get', '/admin/van-stock/cases').at(-1).params).toEqual({
      page: 1, per_page: 20, vehicle_id: 4, driver_id: 32, kind: 'transfer_short', status: 'open',
    }));
  });

  it('lists each case with its kind, vans, driver, value, deadline and status; superseded ones say so', async () => {
    const superseded = caseRow({ id: 72, status: 'superseded', decision: 'superseded', days_to_deadline: null, case_rules: { can_decide: false, allowed_decisions: [], blocked_decisions: [] } });
    const transfer = caseRow({
      id: 73, kind: 'transfer_short', vehicle: null, from_vehicle: DAMAS, to_vehicle: LABO, second_driver_id: 32, second_driver_name: 'Bobur',
      charge_deadline: null, days_to_deadline: null,
    });
    wire({ 'get /admin/van-stock/cases': casesPage([caseRow(), superseded, transfer]) });
    const user = userEvent.setup();
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Cases' }));
    const table = within(await screen.findByTestId('van-stock-cases'));
    const open = (await table.findByText('#70')).closest('tr');
    expect(open).toHaveTextContent(word('case_kind', 'van_short'));
    expect(open).toHaveTextContent('Damas 01A123BC');
    expect(open).toHaveTextContent('120,000');
    expect(open).toHaveTextContent('Feb 20, 2027 · 81 days left');
    expect(open).toHaveTextContent(word('case_status', 'open'));
    const closed = table.getByText('#72').closest('tr');
    expect(closed).toHaveTextContent(SEEDED_EN.van_stock_cases_superseded_text);
    const both = table.getByText('#73').closest('tr');
    expect(both).toHaveTextContent('Damas 01A123BC → Labo');
    expect(both).toHaveTextContent('Aziz, Bobur');

    // Open from the list: the same dialog, on the row's own facts.
    await user.click(within(open).getByRole('button', { name: 'Open' }));
    await dialog(caseTitle());
  });
});

describe('the deep links', () => {
  it('opens ?case=<id> on the Cases tab, read through the list by id', async () => {
    const http = wire({ 'get /admin/van-stock/cases': casesById(caseRow()) });
    renderPage('/delivery/van-stock?case=70');

    expect(await screen.findByRole('tab', { name: 'Cases', selected: true })).toBeInTheDocument();
    await dialog(caseTitle());
    expect(http.of('get', '/admin/van-stock/cases').map((c) => c.params)).toContainEqual({ id: '70' });
  });

  it('says so when the linked case is not there', async () => {
    wire();
    renderPage('/delivery/van-stock?case=404');

    expect(await screen.findByText('This case was not found')).toBeInTheDocument();
  });

  it('shows and highlights ?transfer=<id> on the Transfers tab, also when followed while the page is open', async () => {
    const linked = {
      id: 8, status: 'pending', from_vehicle: DAMAS, to_vehicle: null, sender_id: 31, sender_name: 'Aziz', receiver_id: 32,
      receiver_name: 'Bobur', sent_at: '2026-11-29T07:00:00+00:00', answered_at: null, alert_sent_at: '2026-11-30T07:05:00+00:00',
      // The backend's age (the browser's clock would say 2 d): the page shows what it publishes.
      age_hours: 26, lines: [{ product_id: 11, name: "Qo'l nasosi", sent: 3, counted: null }],
    };
    const http = wire({
      'get /admin/van-stock/transfers': (config) => (config.params?.id === '8' ? page([linked]) : page([linked])),
    });
    const user = userEvent.setup();
    renderPage();

    await screen.findByRole('tab', { name: 'Stock', selected: true });
    await user.click(screen.getByRole('button', { name: 'follow a transfer link' }));

    expect(await screen.findByRole('tab', { name: 'Transfers', selected: true })).toBeInTheDocument();
    const card = within(await screen.findByTestId('van-stock-linked-transfer'));
    expect(await card.findByText('Transfer #8')).toBeInTheDocument();
    expect(card.getByText('Aziz → Bobur')).toBeInTheDocument();
    expect(card.getByText(word('transfer_status', 'pending'))).toBeInTheDocument();
    expect(card.getByText('1 d')).toBeInTheDocument();
    expect(http.of('get', '/admin/van-stock/transfers').map((c) => c.params)).toContainEqual({ id: '8' });
    // The row in the list is marked too.
    const row = within(await screen.findByTestId('van-stock-transfers')).getByText('Aziz → Bobur').closest('tr');
    expect(row).toHaveAttribute('data-linked', 'true');
  });
});

describe('the Counts tab', () => {
  const count = (overrides = {}) => ({
    id: 15, kind: 'recount', vehicle: DAMAS, counter_name: 'Admin User', answering_driver_name: 'Aziz',
    counted_at: '2026-11-21T05:30:00+00:00', answer: null, matched: true, flagged_self: false,
    lines: [{ product_id: 11, name: "Qo'l nasosi", expected: 2, counted: 2, difference: 0 }], cases: [],
    ...overrides,
  });

  it("flags an admin's recount of his own count, in the list and on the linked count", async () => {
    wire({
      'get /admin/van-stock/counts': (config) => (config.params?.id === '15'
        ? page([count({ flagged_self: true })])
        : page([count({ flagged_self: true }), count({ id: 14, kind: 'office', flagged_self: false })])),
    });
    renderPage('/delivery/van-stock?count=15');

    const card = within(await screen.findByTestId('van-stock-linked-count'));
    expect(await card.findByText(SEEDED_EN.van_stock_counts_flagged_own_recount)).toBeInTheDocument();
    const table = within(await screen.findByTestId('van-stock-counts'));
    const rows = await table.findAllByText('Damas 01A123BC');
    const [flagged, plain] = rows.map((cell) => cell.closest('tr'));
    expect(flagged).toHaveTextContent(SEEDED_EN.van_stock_counts_flagged_own_recount);
    expect(plain).not.toHaveTextContent(SEEDED_EN.van_stock_counts_flagged_own_recount);
  });

  const CLOSED = { at: '2026-12-01T07:00:00+00:00', by_name: 'Malika Menejer', reason: 'Aziz left' };

  it('closes a count without an answer', async () => {
    let row = count({ can_close_answer: true, answer_closed: null });
    const http = wire({
      'get /admin/van-stock/counts': () => page([row]),
      'post /admin/van-stock/counts/15/close-answer': () => {
        row = count({ can_close_answer: false, answer_closed: CLOSED });
        return row;
      },
    });
    const user = userEvent.setup();
    renderPage();
    // The Cases tab was read before: what the close changes there is read again.
    await user.click(await screen.findByRole('tab', { name: 'Cases' }));
    await screen.findByTestId('van-stock-cases');
    await user.click(screen.getByRole('tab', { name: 'Counts' }));
    const table = within(await screen.findByTestId('van-stock-counts'));
    expect(await table.findByText(SEEDED_EN.van_stock_count_no_answer)).toBeInTheDocument();
    const lists = ['/admin/van-stock/cases', '/admin/van-stock/counts', '/admin/van-stock'];
    const before = lists.map((url) => http.of('get', url).length);
    await user.click(table.getByRole('button', { name: 'Close without an answer' }));

    const box = await dialog('Close without an answer');
    expect(box.getByText('Aziz can no longer answer this count. You can decide its cases now. A charge still needs evidence.')).toBeInTheDocument();
    await user.type(box.getByLabelText('Reason'), 'Aziz left');
    await user.click(box.getByRole('button', { name: 'Close without an answer' }));

    expect(await screen.findByText('Count closed without an answer')).toBeInTheDocument();
    expect(http.of('post', '/admin/van-stock/counts/15/close-answer').map((c) => c.body)).toEqual([{ reason: 'Aziz left' }]);
    await waitFor(() => expect(lists.map((url) => http.of('get', url).length)).toEqual(before.map((n) => n + 1)));
    // Who and why, in place of "No answer from the driver".
    expect(await table.findByText('Closed without an answer: Malika Menejer. Aziz left')).toBeInTheDocument();
    expect(table.queryByText(SEEDED_EN.van_stock_count_no_answer)).toBeNull();
    expect(table.queryByRole('button', { name: 'Close without an answer' })).toBeNull();
  });

  it('offers Close only when the backend says so', async () => {
    // Nobody answered either of them: the page does not work out which can be closed.
    const closable = count({ can_close_answer: true, answer_closed: null });
    const waiting = count({ id: 14, kind: 'office', can_close_answer: false, answer_closed: null });
    wire({
      'get /admin/van-stock/counts': (config) => (config.params?.id ? page([closable]) : page([closable, waiting])),
    });
    const user = userEvent.setup();
    renderPage('/delivery/van-stock?count=15');

    const table = within(await screen.findByTestId('van-stock-counts'));
    const [first, second] = (await table.findAllByText('Damas 01A123BC')).map((cell) => within(cell.closest('tr')));
    expect(first.getByRole('button', { name: 'Close without an answer' })).toBeInTheDocument();
    expect(second.queryByRole('button', { name: 'Close without an answer' })).toBeNull();
    const card = within(await screen.findByTestId('van-stock-linked-count'));
    await user.click(await card.findByRole('button', { name: 'Close without an answer' }));
    await dialog('Close without an answer');
  });

  it('shows no Close on a linked count the backend says is settled, and who closed it', async () => {
    wire({ 'get /admin/van-stock/counts': page([count({ can_close_answer: false, answer_closed: CLOSED })]) });
    renderPage('/delivery/van-stock?count=15');

    const card = within(await screen.findByTestId('van-stock-linked-count'));
    expect(await card.findByText('Closed without an answer: Malika Menejer. Aziz left')).toBeInTheDocument();
    expect(card.queryByText(SEEDED_EN.van_stock_count_no_answer)).toBeNull();
    expect(card.queryByRole('button', { name: 'Close without an answer' })).toBeNull();
  });
});

describe('the Transfers tab: Cancel transfer', () => {
  const transfer = (overrides = {}) => ({
    id: 8, status: 'pending', from_vehicle: DAMAS, to_vehicle: null, sender_id: 31, sender_name: 'Aziz', receiver_id: 32,
    receiver_name: 'Bobur', sent_at: '2026-11-29T07:00:00+00:00', answered_at: null, alert_sent_at: null,
    cancelled_by_name: null, cancel_reason: null, age_hours: 26,
    lines: [{ product_id: 11, name: "Qo'l nasosi", sent: 3, counted: null }],
    ...overrides,
  });
  // The list as the route pages it: by id, or by status.
  const transfersOf = (row) => (config) => page(config.params?.id || config.params?.status === row().status ? [row()] : []);

  it.each([
    ['row', 'van-stock-transfers'],
    ['linked card', 'van-stock-linked-transfer'],
  ])('cancels a pending transfer from the %s', async (_name, place) => {
    let row = transfer();
    const http = wire({
      'get /admin/van-stock/transfers': transfersOf(() => row),
      'post /admin/van-stock/transfers/8/cancel': () => {
        row = transfer({ status: 'cancelled', answered_at: '2026-12-01T07:00:00+00:00', age_hours: null, cancelled_by_name: 'Malika Menejer', cancel_reason: 'Aziz left' });
        return { transfer_id: 8, status: 'cancelled' };
      },
    });
    const user = userEvent.setup();
    renderPage('/delivery/van-stock?transfer=8');

    const scope = within(await screen.findByTestId(place));
    await user.click(await scope.findByRole('button', { name: 'Cancel transfer' }));
    const box = await dialog('Cancel transfer');
    expect(box.getByText("The units go back to Aziz's van. Both drivers get a message.")).toBeInTheDocument();
    await user.type(box.getByLabelText('Reason'), 'Aziz left');
    await user.click(box.getByRole('button', { name: 'Cancel transfer' }));

    expect(await screen.findByText('Transfer cancelled')).toBeInTheDocument();
    expect(http.of('post', '/admin/van-stock/transfers/8/cancel').map((c) => c.body)).toEqual([{ reason: 'Aziz left' }]);
    const card = within(screen.getByTestId('van-stock-linked-transfer'));
    expect(await card.findByText('Cancelled by the office: Malika Menejer. Aziz left')).toBeInTheDocument();
    expect(card.queryByRole('button', { name: 'Cancel transfer' })).toBeNull();
    // Cancelled, it leaves the list of pending ones.
    await waitFor(() => expect(within(screen.getByTestId('van-stock-transfers')).queryByText('Aziz → Bobur')).toBeNull());
  });

  it('offers no Cancel once answered, and names no office on a cancel of the driver himself', async () => {
    const ended = ['received', 'different', 'rejected', 'cancelled'].map((status, i) => transfer({ id: 80 + i, status, age_hours: null }));
    wire({ 'get /admin/van-stock/transfers': page(ended) });
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('tab', { name: 'Transfers' }));

    const table = within(await screen.findByTestId('van-stock-transfers'));
    expect(await table.findAllByText('Aziz → Bobur')).toHaveLength(4);
    expect(table.queryByRole('button', { name: 'Cancel transfer' })).toBeNull();
    expect(table.queryByText(/Cancelled by the office/)).toBeNull();
  });

  it('words STOCK_ANSWER_STALE once', async () => {
    let row = transfer();
    wire({
      // Unfiltered on purpose: the list read after the refusal returns the row, now answered.
      'get /admin/van-stock/transfers': () => page([row]),
      'post /admin/van-stock/transfers/8/cancel': () => {
        row = transfer({ status: 'received', answered_at: '2026-12-01T06:59:00+00:00', age_hours: null });
        return {
          status: 409,
          body: { error: 'Conflict', message: 'Plain English from the backend', status_code: 409, error_code: 'STOCK_ANSWER_STALE' },
        };
      },
    });
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('tab', { name: 'Transfers' }));
    const table = within(await screen.findByTestId('van-stock-transfers'));
    await user.click(await table.findByRole('button', { name: 'Cancel transfer' }));
    const box = await dialog('Cancel transfer');
    await user.type(box.getByLabelText('Reason'), 'Aziz left');
    await user.click(box.getByRole('button', { name: 'Cancel transfer' }));

    // The refreshed row lost its button; the modal, its sentence and the reason stay.
    expect(await table.findByText(word('transfer_status', 'received'))).toBeInTheDocument();
    expect(table.queryByRole('button', { name: 'Cancel transfer' })).toBeNull();
    expect(SEEDED_EN.van_stock_error_stock_answer_stale).toBeTruthy();
    expect(screen.getAllByText(SEEDED_EN.van_stock_error_stock_answer_stale)).toHaveLength(1);
    expect(box.getByText(SEEDED_EN.van_stock_error_stock_answer_stale)).toBeInTheDocument();
    expect(box.getByLabelText('Reason')).toHaveValue('Aziz left');
    expect(screen.queryByText('Plain English from the backend')).toBeNull();
    expect(toast.error).not.toHaveBeenCalled();
  });
});

// The Vans tab stays mounted behind the others, so nothing but the page's refresh reads its list again.
describe('the Vans tab after the office settles what held the van', () => {
  const TAKE_OUT = 'Take out of service';
  // Damas cannot leave service for `code` until `settled()`.
  const vehicles = (code, settled) => () => ({ items: [{ ...DAMAS, is_active: true, deactivate_block_code: settled() ? null : code }] });
  const openVans = async (user) => {
    await user.click(await screen.findByRole('tab', { name: 'Vans' }));
    return within(await screen.findByTestId('van-stock-vehicles'));
  };

  it('offers Take out of service once the pending transfer is cancelled', async () => {
    let status = 'pending';
    const row = () => ({
      id: 8, status, from_vehicle: DAMAS, to_vehicle: null, sender_id: 31, sender_name: 'Aziz', receiver_id: 32,
      receiver_name: 'Bobur', sent_at: '2026-11-29T07:00:00+00:00', answered_at: null, alert_sent_at: null,
      cancelled_by_name: null, cancel_reason: null, age_hours: 26,
      lines: [{ product_id: 11, name: "Qo'l nasosi", sent: 3, counted: null }],
    });
    wire({
      'get /admin/vehicles': vehicles('transfer_pending', () => status === 'cancelled'),
      'get /admin/van-stock/transfers': () => page([row()]),
      'post /admin/van-stock/transfers/8/cancel': () => {
        status = 'cancelled';
        return { transfer_id: 8, status };
      },
    });
    const user = userEvent.setup();
    renderPage();
    const vans = await openVans(user);
    expect(await vans.findByText(SEEDED_EN.van_stock_vehicle_block_transfer_pending)).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Transfers' }));
    const table = within(await screen.findByTestId('van-stock-transfers'));
    await user.click(await table.findByRole('button', { name: 'Cancel transfer' }));
    const box = await dialog('Cancel transfer');
    await user.type(box.getByLabelText('Reason'), 'Aziz left');
    await user.click(box.getByRole('button', { name: 'Cancel transfer' }));
    await screen.findByText('Transfer cancelled');

    await openVans(user);
    await waitFor(() => expect(vans.getByRole('button', { name: TAKE_OUT })).toBeEnabled());
    expect(vans.queryByText(SEEDED_EN.van_stock_vehicle_block_transfer_pending)).toBeNull();
  });

  it('offers Take out of service once the open case is decided', async () => {
    let row = caseRow();
    wire({
      'get /admin/vehicles': vehicles('open_case', () => row.status === 'decided'),
      'get /admin/van-stock/cases': () => casesPage([row]),
      'post /admin/van-stock/cases/70/decide': () => {
        row = caseRow({ status: 'decided', decision: 'found' });
        return row;
      },
    });
    const user = userEvent.setup();
    renderPage('/delivery/van-stock?case=70');
    const box = await dialog(caseTitle());
    const vans = await openVans(user);
    expect(await vans.findByText(SEEDED_EN.van_stock_vehicle_block_open_case)).toBeInTheDocument();

    await user.click(decisionRadio(box, 'found'));
    await user.type(box.getByLabelText('Note'), 'In the cabin');
    await user.click(box.getByRole('button', { name: 'Save decision' }));

    await waitFor(() => expect(vans.getByRole('button', { name: TAKE_OUT })).toBeEnabled());
    expect(vans.queryByText(SEEDED_EN.van_stock_vehicle_block_open_case)).toBeNull();
  });
});

describe('the history tabs', () => {
  it('lists movements, counts, transfers with age, handovers', async () => {
    const movement = {
      id: 400, occurred_at: '2026-11-30T05:00:00+00:00', type: 'write_off', product_id: 11, product_name: "Qo'l nasosi", quantity: 2,
      from_place: 'case', from_vehicle_id: null, from_vehicle_name: null, to_place: 'written_off', to_vehicle_id: null, to_vehicle_name: null,
      accountable_driver_id: 31, accountable_driver_name: 'Aziz', delivering_driver_id: null, delivering_driver_name: null,
      actor_user_id: 1, actor_name: 'Malika', order_id: null, count_id: null, case_id: 70, transfer_id: null, load_id: null,
      reverses_movement_id: null, reason: 'charged', unit_price: 60000, notes: 'Charged for two', flagged_self: true,
    };
    const found = { ...movement, id: 402, type: 'found', from_place: 'outside', to_place: 'vehicle', to_vehicle_name: 'Damas', reason: 'delivered_unrecorded', case_id: null, order_id: 90, notes: null, flagged_self: false };
    const loadMove = { ...movement, id: 401, type: 'load', from_place: 'warehouse', to_place: 'vehicle', to_vehicle_id: 3, to_vehicle_name: 'Damas', reason: null, case_id: null, load_id: 21, notes: null, flagged_self: false };
    const count = {
      id: 9, kind: 'office', vehicle: DAMAS, counter_name: 'Malika', answering_driver_name: 'Aziz', counted_at: '2026-11-20T05:30:00+00:00',
      answer: 'agreed', matched: false, lines: [{ product_id: 11, name: "Qo'l nasosi", expected: 4, counted: 2, difference: -2 }],
      cases: [{ id: 70, kind: 'van_short', product_id: 11, quantity: 2, status: 'open' }],
    };
    const pending = {
      id: 8, status: 'pending', from_vehicle: DAMAS, to_vehicle: null, sender_id: 31, sender_name: 'Aziz', receiver_id: 32, receiver_name: 'Bobur',
      sent_at: '2026-12-01T02:00:00+00:00', answered_at: null, alert_sent_at: null, age_hours: 7,
      lines: [{ product_id: 11, name: "Qo'l nasosi", sent: 3, counted: null }],
    };
    const answered = {
      ...pending, id: 7, status: 'different', to_vehicle: LABO, answered_at: '2026-11-28T09:00:00+00:00', age_hours: null,
      lines: [{ product_id: 11, name: "Qo'l nasosi", sent: 3, counted: 2 }],
    };
    const handover = {
      trip_id: 55, vehicle: DAMAS, started_at: '2026-11-29T03:00:00+00:00', driver: { id: 32, name: 'Bobur' }, previous_driver: { id: 31, name: 'Aziz' },
      count: { id: 12, lines: [{ product_id: 11, name: "Qo'l nasosi", expected: 2, counted: 2, difference: 0 }], answer: 'agreed' }, nothing_on_record: false,
    };
    const empty = { ...handover, trip_id: 56, driver: { id: 33, name: 'Doniyor' }, count: null, nothing_on_record: true };
    const http = wire({
      'get /admin/van-stock/movements': page([movement, loadMove, found]),
      'get /admin/van-stock/counts': page([count]),
      'get /admin/van-stock/transfers': page([pending, answered]),
      'get /admin/van-stock/handovers': page([handover, empty]),
    });
    const user = userEvent.setup();
    renderPage();

    // Movements: type, places, who and why; the flagged row is marked.
    await user.click(await screen.findByRole('tab', { name: 'Movements' }));
    const moves = within(await screen.findByTestId('van-stock-movements'));
    const writeOff = (await moves.findByText(word('movement', 'write_off'))).closest('tr');
    expect(writeOff).toHaveTextContent(`${word('place', 'case')} → ${word('place', 'written_off')}`);
    expect(writeOff).toHaveTextContent(SEEDED_EN.van_stock_reason_charged);
    expect(writeOff).toHaveTextContent('Malika');
    expect(writeOff).toHaveTextContent('Case #70');
    expect(writeOff).toHaveTextContent(SEEDED_EN.van_stock_movements_flagged);
    expect(moves.getByText(word('movement', 'load')).closest('tr')).toHaveTextContent(`${word('place', 'warehouse')} → Damas`);
    // The override's found carries a reason code, worded like every other reason.
    const override = moves.getByText(word('movement', 'found')).closest('tr');
    expect(override).toHaveTextContent(SEEDED_EN.van_stock_reason_delivered_unrecorded);
    expect(override).not.toHaveTextContent('delivered_unrecorded');
    expect(override).toHaveTextContent('Order #90');
    expect(http.of('get', '/admin/van-stock/movements')[0].params).toEqual({ page: 1, per_page: 20 });
    await pick(filter('Type'), word('movement', 'load'));
    await pick(filter('Product'), "Qo'l nasosi");
    await waitFor(() => expect(http.of('get', '/admin/van-stock/movements').at(-1).params).toEqual({
      page: 1, per_page: 20, type: 'load', product_id: 11,
    }));

    // Counts: the published `matched`.
    await user.click(screen.getByRole('tab', { name: 'Counts' }));
    const counts = within(await screen.findByTestId('van-stock-counts'));
    expect((await counts.findByText('Damas 01A123BC')).closest('tr')).toHaveTextContent(SEEDED_EN.van_stock_count_differed);

    // Transfers: pending first (§6.23), status, both people, the lines and the age the backend publishes for a pending
    // one (the browser's clock would say 5 h).
    await user.click(screen.getByRole('tab', { name: 'Transfers' }));
    const transfers = within(await screen.findByTestId('van-stock-transfers'));
    const waiting = (await transfers.findByText(word('transfer_status', 'pending'))).closest('tr');
    expect(waiting).toHaveTextContent('7 h');
    expect(waiting).toHaveTextContent("Qo'l nasosi: sent 3");
    const done = transfers.getByText(word('transfer_status', 'different')).closest('tr');
    expect(done).toHaveTextContent('Damas 01A123BC → Labo');
    expect(done).toHaveTextContent("Qo'l nasosi: sent 3 · received 2");
    expect(done).not.toHaveTextContent(' h');
    expect(http.of('get', '/admin/van-stock/transfers')[0].params).toEqual({ page: 1, per_page: 20, status: 'pending' });
    await pick(filter('Transfer status'), word('transfer_status', 'different'));
    await waitFor(() => expect(http.of('get', '/admin/van-stock/transfers').at(-1).params).toEqual({ page: 1, per_page: 20, status: 'different' }));

    // Handovers: who took the van after whom, with the count or "nothing on record".
    await user.click(screen.getByRole('tab', { name: 'Handovers' }));
    const handovers = within(await screen.findByTestId('van-stock-handovers'));
    const counted = (await handovers.findByText('Bobur')).closest('tr');
    expect(counted).toHaveTextContent('Aziz');
    expect(counted).toHaveTextContent('Count #12');
    expect(counted).toHaveTextContent(SEEDED_EN.van_stock_count_agreed);
    expect(handovers.getByText('Doniyor').closest('tr')).toHaveTextContent(SEEDED_EN.van_stock_handovers_nothing_on_record);
    expect(http.of('get', '/admin/van-stock/handovers')[0].params).toEqual({ page: 1, per_page: 20 });
  });
});
