import React from 'react';
import { render, screen, fireEvent, within, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { message } from 'antd';
import dayjs from 'dayjs';

import Outlets from '../../pages/Outlets';
import salesService from '../../services/salesService';
import staffService from '../../services/staffService';
import api from '../../services/api';

vi.mock('../../services/salesService');
vi.mock('../../services/staffService');
// The pin modal's map: one button that picks a fixed point through the picker's own onChange.
vi.mock('../../components/AddressMapPicker', () => ({
  default: ({ value, onChange }) => (
    <div data-testid="address-map-picker" data-start={value ? `${value.latitude},${value.longitude}` : ''}>
      <button type="button" onClick={() => onChange({ latitude: 41.32, longitude: 69.25 })}>pick point</button>
    </div>
  ),
}));
vi.mock('../../services/api', () => ({ __esModule: true, default: { get: vi.fn() } }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    // The positional default this page uses (`t(key, 'Owes')`) PLUS i18next's own `{{token}}`
    // interpolation, which the D25 account line and the attach modal depend on. Without it
    // those assertions would read `{{account}}` back out of the page and pass on a string no
    // operator ever sees. Same shape as BottleTracking.test.js:59.
    t: (key, opts) => {
      const options = typeof opts === 'string' ? {} : (opts || {});
      const value = (typeof opts === 'string' ? opts : opts?.defaultValue) || key;
      return value.replace(/\{\{(\w+)\}\}/g, (_, token) => (
        options[token] !== undefined ? String(options[token]) : `{{${token}}}`
      ));
    },
  }),
}));
vi.mock('antd', async () => {
  const actual = await vi.importActual('antd');
  return { ...actual, message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() } };
});

// Pinned by tests/unit/test_admin_ui_payload_fixture_contracts.py against serialize_outlet().
const OUTLET_ROW_KEYS = new Set([
  'id', 'name', 'outlet_type', 'channel', 'stage', 'class', 'cadence_days_override', 'user_id', 'address_id',
  'latitude', 'longitude', 'address_text', 'district', 'assigned_agent_user_id', 'assigned_agent_name',
  'onboarded_by_user_id', 'next_visit_due_at', 'agent_next_visit_at', 'last_visit_at', 'last_order_at',
  'opening_hours', 'preferred_visit_window', 'delivery_window_start', 'delivery_window_end', 'payment_terms',
  'legal_form', 'tax_id', 'preferred_language', 'competitor_note', 'status_warning',
  'dedupe_candidates', 'activation_requested_at', 'approved_at', 'approved_by_user_id', 'rejected_reason',
  'lost_reason', 'lost_note', 'notes', 'contacts', 'created_at', 'updated_at',
]);

const OUTLET = Object.fromEntries([...OUTLET_ROW_KEYS].map((k) => [k, null]));
Object.assign(OUTLET, {
  id: 5, name: 'Bahor market', outlet_type: 'grocery_store', stage: 'activation_requested', class: 'B',
  latitude: 41.3111, longitude: 69.2797, address_text: 'Chilonzor 5', district: 'chilanzar',
  assigned_agent_user_id: 41, assigned_agent_name: 'Sardor Alimov', dedupe_candidates: [{ kind: 'customer', name: 'Bahor (Olim)', phone: '+998901112266', distance_m: 40, reason: 'name_nearby' }],
  contacts: [{ id: 1, name: 'Olim aka', phone: '+998901112266', role: 'owner', is_primary: true, presence_window: null }],
  payment_terms: 'cash', preferred_language: 'uz', created_at: '2026-09-01T00:00:00Z', updated_at: '2026-09-01T00:00:00Z',
  delivery_window_start: '09:30', delivery_window_end: '18:45',
});

const STAGE_HISTORY = [{ id: 1, from_stage: null, to_stage: 'prospect', reason_code: 'created', note: null, actor_user_id: 41, created_at: '2026-09-01T00:00:00Z' }];

const createWrapper = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => (
    <MemoryRouter initialEntries={['/outlets']}><QueryClientProvider client={queryClient}>{children}</QueryClientProvider></MemoryRouter>
  );
};

const openDrawer = async () => {
  fireEvent.click(await screen.findByText('Bahor market'));
  const drawer = await screen.findByRole('dialog');
  // The drawer opens EMPTY and fills in when `getOutlet` resolves, so waiting on the dialog alone
  // races the detail query. The tab strip is the first thing the detail payload renders.
  await within(drawer).findByText('Overview');
  return drawer;
};

const lastModal = () => {
  const modals = document.querySelectorAll('.ant-modal-content');
  return modals[modals.length - 1];
};

const pickOption = async (combobox, title) => {
  fireEvent.mouseDown(combobox);
  fireEvent.click(await screen.findByTitle(title));
};

// Dispatch.test.jsx:77's convention for a date the page computes from "today".
const day = (offset) => dayjs().subtract(offset, 'day').format('YYYY-MM-DD');

beforeEach(() => {
  vi.clearAllMocks();
  salesService.getOutlets.mockResolvedValue({ items: [OUTLET], total: 1, page: 1, per_page: 20, summary: { prospect: 0, activation_requested: 1, active: 0 } });
  // `can_approve` is the backend's answer (OutletService.can_approve: stage AND "not the viewer's
  // own onboarding", C12), published on the detail GET only; the list row never carries it.
  salesService.getOutlet.mockResolvedValue({ outlet: { ...OUTLET, can_approve: true, open_receivable: 0, bottle_balance: 0, last_orders: [] }, stage_history: STAGE_HISTORY });
  salesService.approveOutlet.mockResolvedValue({ outlet: { ...OUTLET, stage: 'active' } });
  salesService.updateOutlet.mockResolvedValue({ outlet: { ...OUTLET, district: 'yunusabad' } });
  salesService.bulkAssign.mockResolvedValue({ updated: 3 });
  salesService.importExistingCustomers.mockResolvedValue({ created: 2 });
  salesService.rejectOutlet.mockResolvedValue({ outlet: { ...OUTLET, stage: 'prospect' } });
  salesService.assignOutlet.mockResolvedValue({ outlet: { ...OUTLET, assigned_agent_user_id: 77 } });
  salesService.markLost.mockResolvedValue({ outlet: { ...OUTLET, stage: 'lost', lost_reason: 'closed' } });
  // Two agents with distinct ids: an assign assertion must not be satisfiable by echoing back the
  // agent (41) the outlet already carries.
  staffService.getSalesAgents.mockResolvedValue({ data: { data: { items: [{ user_id: 41, full_name: 'Sardor Alimov' }, { user_id: 77, full_name: 'Nodira Karimova' }] }, meta: { total: 2 } } });
  // The district pickers are fed from the geo-config KEYS, the same list SalesAgents.js uses.
  api.get.mockResolvedValue({ data: { success: true, data: { districts: [{ key: 'chilanzar', name: 'Chilanzar' }, { key: 'yunusabad', name: 'Yunusabad' }] } } });
  salesService.getVisits.mockResolvedValue({ visits: [], meta: { page: 1, per_page: 20, total: 0, pages: 0, has_next: false, has_prev: false }, start_date: day(89), end_date: day(0) });
  salesService.addOutletContact.mockResolvedValue({ contact: { id: 2 } });
  salesService.updateOutletContact.mockResolvedValue({ contact: { id: 1 } });
  salesService.deleteOutletContact.mockResolvedValue({ contact_id: 1 });
  salesService.getOutletPhotos.mockResolvedValue({ photos: [], meta: { page: 1, per_page: 20, total: 0 } });
  salesService.getVisitPhotoBlob.mockResolvedValue(new Blob(['x'], { type: 'image/jpeg' }));
  global.URL.createObjectURL = vi.fn(() => 'blob:fake-url');
  global.URL.revokeObjectURL = vi.fn();
});

it('lists outlets with stage tags and the per-stage summary', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  const row = await screen.findByRole('row', { name: /Bahor market/ });
  expect(row).toHaveTextContent('activation_requested');
  expect(row).toHaveTextContent('Sardor Alimov');
  expect(screen.getByText('Awaiting activation')).toBeInTheDocument();
  expect(salesService.getOutlets).toHaveBeenCalledWith({ page: 1, per_page: 20, search: undefined, stage: undefined, class: undefined, outlet_type: undefined, agent_user_id: undefined, district: undefined, unvisited_days: undefined });
});

it('opens the drawer and approves with the dedupe candidates visible', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();
  expect(within(drawer).getByText(/Bahor \(Olim\)/)).toBeInTheDocument();
  fireEvent.click(within(drawer).getByRole('button', { name: /^approve$/i }));

  // D25: Approve now opens a modal — a contract number, and the attach flag when the outlet's
  // phone already belongs to an account. With no candidate it approves exactly as it always did.
  const modal = await waitFor(() => { expect(lastModal()).toBeTruthy(); return lastModal(); });
  expect(within(modal).getByText('Approve outlet')).toBeInTheDocument();
  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  await waitFor(() => expect(salesService.approveOutlet).toHaveBeenCalledWith(5, { contract_number: null, attach: false }));
});

it('sends the contract number the approve modal collected', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();
  fireEvent.click(within(drawer).getByRole('button', { name: /^approve$/i }));
  const modal = await waitFor(() => { expect(lastModal()).toBeTruthy(); return lastModal(); });

  // `ApprovePayload.contract_number` has been accepted by both approve doors since phase 1 and
  // no admin could ever fill it: the button posted an empty body.
  expect(within(modal).getByText('Contract number')).toBeInTheDocument();
  fireEvent.change(within(modal).getByRole('textbox'), { target: { value: 'DG-2026-77' } });
  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  await waitFor(() => expect(salesService.approveOutlet).toHaveBeenCalledWith(5, { contract_number: 'DG-2026-77', attach: false }));
});

it('attaches an outlet whose phone already belongs to an account instead of approving it', async () => {
  // The candidate is the BACKEND's answer (OutletService.account_candidate), published on the
  // outlet GET. A plain approve on this outlet is a 409 SALES_APPROVAL_PHONE_TAKEN, so the same
  // button must offer the door that works — and must name the account it is about to join.
  salesService.getOutlet.mockResolvedValue({
    outlet: {
      ...OUTLET, can_approve: true, open_receivable: 0, bottle_balance: 0, last_orders: [],
      account_candidate: { user_id: 908, name: 'Bahor Savdo MChJ', outlet_count: 3 },
    },
    stage_history: STAGE_HISTORY,
  });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();
  // R28: the chain is visible BEFORE the click. The drawer's own primary button carries the
  // account's name, so an operator never presses Approve to discover it is really an Attach.
  // Finding the button by that name IS the assertion — there is no `Approve` button on this outlet.
  expect(within(drawer).queryByRole('button', { name: /^approve$/i })).toBeNull();
  fireEvent.click(within(drawer).getByRole('button', { name: 'Attach to Bahor Savdo MChJ' }));
  const modal = await waitFor(() => { expect(lastModal()).toBeTruthy(); return lastModal(); });

  expect(within(modal).getByText('Attach to Bahor Savdo MChJ')).toBeInTheDocument();
  expect(within(modal).getByText('This outlet joins Bahor Savdo MChJ as a branch — no new customer account is created.')).toBeInTheDocument();
  // R27: no contract-number field in attach mode. A number typed here is silently ignored whenever
  // the account already has an active AMOUNT contract — the normal case for a chain — so the field
  // is not offered at all, and the body carries `contract_number: null`.
  expect(within(modal).queryByText('Contract number')).toBeNull();
  expect(within(modal).queryByRole('textbox')).toBeNull();
  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  await waitFor(() => expect(salesService.approveOutlet).toHaveBeenCalledWith(5, { contract_number: null, attach: true }));
});

it('imports existing customers from the toolbar', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  await screen.findByText('Bahor market');
  fireEvent.click(screen.getByRole('button', { name: /import existing customers/i }));
  // Creating an outlet per grocery/workplace ADDRESS estate-wide (D25/R4) is confirmed, never one stray click.
  fireEvent.click(await screen.findByRole('button', { name: /^ok$/i }));
  await waitFor(() => expect(salesService.importExistingCustomers).toHaveBeenCalledTimes(1));
});

// antd's `bordered` Descriptions lays each pair out as <th class="...-item-label"> followed by its
// <td class="...-item-content">, so the label element's next sibling IS the value cell.
const descValue = (drawer, label) => {
  const cell = within(drawer).getByText(label).closest('.ant-descriptions-item-label');
  return cell.nextElementSibling.textContent;
};

it('shows a dash, not a zero, for money that does not apply to a prospect', async () => {
  // `OutletService.card` answers NULL for a figure that has no subject: no customer account means
  // no wallet, no address row means no bottle ledger. Rendering `?? 0` turned both into a 0, which
  // reads as a settled bill and an empty crate on a store that has never ordered.
  salesService.getOutlet.mockResolvedValue({ outlet: { ...OUTLET, open_receivable: null, bottle_balance: null, last_orders: [] }, stage_history: STAGE_HISTORY });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  expect(descValue(drawer, 'Owes')).toBe('—');
  expect(descValue(drawer, 'Bottles at outlet')).toBe('—');
});

it('still shows a real zero balance for an outlet that has an account', async () => {
  // The other half of the same rule: 0 is a FIGURE for an activated outlet, and must not be
  // swallowed by the null check.
  salesService.getOutlet.mockResolvedValue({ outlet: { ...OUTLET, open_receivable: 0, bottle_balance: 0, last_orders: [] }, stage_history: STAGE_HISTORY });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  expect(descValue(drawer, 'Owes')).toBe('0 UZS');
  expect(descValue(drawer, 'Bottles at outlet')).toBe('0');
});

it('names the account and labels the money and the bottles for a branch', async () => {
  salesService.getOutlet.mockResolvedValue({
    outlet: {
      ...OUTLET, stage: 'active', open_receivable: 250000, bottle_balance: 7, last_orders: [],
      account_name: 'Bahor Savdo MChJ', branch_count: 3, is_branch: true,
      open_receivable_scope: 'account',
    },
    stage_history: STAGE_HISTORY,
  });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  // Money is ONE wallet per account (`OutletService.card` keeps the receivable account-wide);
  // bottles are per address, i.e. per branch. Two distinct numbers, so a swapped label fails.
  expect(within(drawer).getByText('Account: Bahor Savdo MChJ · 3 branches')).toBeInTheDocument();
  expect(descValue(drawer, 'Owes (account)')).toBe('250000 UZS');
  expect(descValue(drawer, 'Bottles at this branch')).toBe('7');
});

it('keeps the plain labels and shows no account line for a single-outlet account', async () => {
  // The rule lives on the backend (`OutletService.is_branch`) and this page reads the answer it
  // published — "1 branches" is not a sentence, and "Owes (account)" on a one-shop customer is
  // a distinction without a difference. `branch_count: 1` travels anyway; it must not be what
  // decides.
  salesService.getOutlet.mockResolvedValue({
    outlet: {
      ...OUTLET, stage: 'active', open_receivable: 12000, bottle_balance: 4, last_orders: [],
      account_name: 'Olim aka', branch_count: 1, is_branch: false,
      open_receivable_scope: 'account',
    },
    stage_history: STAGE_HISTORY,
  });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  expect(within(drawer).queryByText(/^Account:/)).toBeNull();
  expect(descValue(drawer, 'Owes')).toBe('12000 UZS');
  expect(descValue(drawer, 'Bottles at outlet')).toBe('4');
});

it('does not call the money account-wide when the backend says its scope is not', async () => {
  // Branch mode alone does not earn "(account)": the qualifier is what `open_receivable_scope`
  // says the figure MEANS. Every other branch fixture sends 'account', so without this case the
  // label could stop reading the scope and no test would notice. The account line and the
  // bottles label still follow `is_branch` — only the money claim is withdrawn.
  salesService.getOutlet.mockResolvedValue({
    outlet: {
      ...OUTLET, stage: 'active', open_receivable: 250000, bottle_balance: 7, last_orders: [],
      account_name: 'Bahor Savdo MChJ', branch_count: 3, is_branch: true,
      open_receivable_scope: 'address',
    },
    stage_history: STAGE_HISTORY,
  });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  expect(within(drawer).getByText('Account: Bahor Savdo MChJ · 3 branches')).toBeInTheDocument();
  expect(within(drawer).queryByText('Owes (account)')).toBeNull();
  expect(descValue(drawer, 'Owes')).toBe('250000 UZS');
  expect(descValue(drawer, 'Bottles at this branch')).toBe('7');
});

it('repairs a NULL district from the drawer', async () => {
  // The state the outlet CREATE path deliberately produces: a geocoder hint that named no
  // district is stored as NULL rather than blocking a finished walk-in, on the promise that an
  // admin fixes it HERE. Until this select existed the promise was unkeepable, and the outlet
  // stayed invisible to every district filter and to bulk assignment.
  salesService.getOutlet.mockResolvedValue({ outlet: { ...OUTLET, district: null, open_receivable: 0, bottle_balance: 0, last_orders: [] }, stage_history: STAGE_HISTORY });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  await pickOption(within(drawer).getByTestId('outlet-district-select').querySelector('.ant-select-selector'), 'Yunusabad');

  // The KEY is what gets stored, never the display name the admin actually saw.
  await waitFor(() => expect(salesService.updateOutlet).toHaveBeenCalledWith(5, { district: 'yunusabad' }));
});

it('bulk-assigns a district that no row on the current page carries', async () => {
  // Fed from geo-config, not from the districts present in the loaded rows: the whole point of
  // bulk assignment is reaching a district the admin is NOT already looking at.
  render(<Outlets />, { wrapper: createWrapper() });
  await screen.findByText('Bahor market');
  fireEvent.click(screen.getByRole('button', { name: /bulk assign by district/i }));
  const modal = await screen.findByRole('dialog');

  await pickOption(within(modal).getByTestId('bulk-district-select').querySelector('.ant-select-selector'), 'Yunusabad');
  await pickOption(within(modal).getByTestId('bulk-agent-select').querySelector('.ant-select-selector'), 'Sardor Alimov');
  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  await waitFor(() => expect(salesService.bulkAssign).toHaveBeenCalledWith('yunusabad', 41));
});

it('rejects an activation request with the reason the modal collected', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();
  fireEvent.click(within(drawer).getByRole('button', { name: /^reject$/i }));

  const modal = await waitFor(() => { expect(lastModal()).toBeTruthy(); return lastModal(); });
  fireEvent.change(within(modal).getByRole('textbox'), { target: { value: 'Owner refused a contract' } });
  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  // `reason` is required by RejectPayload (min_length=1) — the prose the admin typed has to reach
  // the body, not a stage name or an id.
  await waitFor(() => expect(salesService.rejectOutlet).toHaveBeenCalledWith(5, 'Owner refused a contract'));
});

it('assigns a different agent from the drawer', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  await pickOption(within(drawer).getByTestId('outlet-agent-select').querySelector('.ant-select-selector'), 'Nodira Karimova');

  // (outletId, agentUserId) — both numbers, deliberately different, so a swapped argument fails.
  await waitFor(() => expect(salesService.assignOutlet).toHaveBeenCalledWith(5, 77));
});

it('marks an outlet lost with an explicit null note', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();
  fireEvent.click(within(drawer).getByRole('button', { name: /mark lost/i }));

  const modal = await waitFor(() => { expect(lastModal()).toBeTruthy(); return lastModal(); });
  await pickOption(within(modal).getByTestId('lost-reason-select').querySelector('.ant-select-selector'), 'closed');
  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  // The note is optional; an untouched textarea must send null, not undefined (which JSON.stringify
  // drops entirely) and not ''.
  await waitFor(() => expect(salesService.markLost).toHaveBeenCalledWith(5, 'closed', null));
});

it('returns to page 1 when a filter narrows the list', async () => {
  salesService.getOutlets.mockResolvedValue({ items: [OUTLET], total: 60, page: 1, per_page: 20, summary: {} });
  render(<Outlets />, { wrapper: createWrapper() });
  await screen.findByText('Bahor market');

  fireEvent.click(screen.getByTitle('2'));
  await waitFor(() => expect(salesService.getOutlets).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2 })));

  // A narrower filter usually has fewer pages than the one being viewed, so keeping the page
  // number renders an empty table beside a non-zero total. Search, stage and district already
  // reset; class, type, agent and unvisited must too.
  await pickOption(screen.getByTestId('filter-class').querySelector('.ant-select-selector'), 'A');
  await waitFor(() => expect(salesService.getOutlets).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, class: 'A' })));
});

// --- C24: the outlet's standing delivery window ------------------------------------------
// The window is not decoration: VisitService offers it as the DEFAULT delivery window of every
// order the agent places at this outlet, and only when BOTH edges are set (visit_service.py:571).
// The admin page is its only writer, so both-or-neither has to hold here.

const openEditModal = async () => {
  const drawer = await openDrawer();
  fireEvent.click(within(drawer).getByRole('button', { name: /^edit$/i }));
  return waitFor(() => { expect(lastModal()).toBeTruthy(); return lastModal(); });
};

it('shows the standing delivery window on the drawer overview', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  expect(descValue(drawer, 'Delivery window')).toBe('09:30–18:45');
});

it('shows the stored edge and a dash for the missing one when a window is half stored', async () => {
  // The modal refuses to SAVE a half pair, but nothing refuses to STORE one: the agent PUT and
  // the backend both accept the fields independently (the both-or-neither refusal is backlog),
  // so a row with only a start is reachable. Collapsing it to a bare dash told an operator the
  // outlet had no window, and the modal then opened pre-filled with the 09:30 the overview had
  // just denied — two screens disagreeing about the same two columns.
  salesService.getOutlet.mockResolvedValue({ outlet: { ...OUTLET, delivery_window_end: null, open_receivable: 0, bottle_balance: 0, last_orders: [] }, stage_history: STAGE_HISTORY });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  expect(descValue(drawer, 'Delivery window')).toBe('09:30–—');
});

it('shows a dash when the outlet has no window at all', async () => {
  salesService.getOutlet.mockResolvedValue({ outlet: { ...OUTLET, delivery_window_start: null, delivery_window_end: null, open_receivable: 0, bottle_balance: 0, last_orders: [] }, stage_history: STAGE_HISTORY });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  expect(descValue(drawer, 'Delivery window')).toBe('—');
});

it('opens the Edit form on the stored values and sends only what changed', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  const modal = await openEditModal();

  // The form opens ON the stored pair — reopening empty over a stored window is how an admin
  // clears one by accident.
  expect([...modal.querySelectorAll('.ant-picker input')].map((i) => i.value)).toEqual(['09:30', '18:45']);
  await pickOption(within(modal).getByTestId('edit-class-select').querySelector('.ant-select-selector'), 'A');
  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  // Class alone: the window, the name and the payment terms were not touched, so they are not sent.
  await waitFor(() => expect(salesService.updateOutlet).toHaveBeenCalledWith(5, { class: 'A' }));
});

it('explains a refused change to the admin\'s own visit plan in one sentence (I1)', async () => {
  // A manager who holds an agent profile edits the class of an outlet on his own plan: the
  // backend refuses 403 SALES_PAY_SELF_DECISION (top-level envelope, handle_api_exception), and
  // the page explains it itself instead of showing the backend's pay wording.
  salesService.updateOutlet.mockRejectedValue({
    response: {
      status: 403,
      data: { success: false, error_code: 'SALES_PAY_SELF_DECISION', message: 'You cannot propose or decide anything about your own pay', details: { agent_user_id: 41 } },
    },
  });
  render(<Outlets />, { wrapper: createWrapper() });
  const modal = await openEditModal();
  await pickOption(within(modal).getByTestId('edit-class-select').querySelector('.ant-select-selector'), 'A');
  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  await waitFor(() => expect(message.error).toHaveBeenCalledWith(
    'This outlet is on your own visit plan, so another manager or an administrator has to change it.',
  ));
  expect(message.error).toHaveBeenCalledTimes(1);
});

it('clears an emptied text field with an explicit null', async () => {
  salesService.getOutlet.mockResolvedValue({ outlet: { ...OUTLET, notes: 'Corner shop', open_receivable: 0, bottle_balance: 0, last_orders: [] }, stage_history: STAGE_HISTORY });
  render(<Outlets />, { wrapper: createWrapper() });
  const modal = await openEditModal();

  fireEvent.change(within(modal).getByTestId('edit-notes'), { target: { value: '' } });
  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  // null, never '' and never an omitted key: the PUT is exclude_unset, so an absent key is
  // "leave it alone" and the emptied note would survive a success toast.
  await waitFor(() => expect(salesService.updateOutlet).toHaveBeenCalledWith(5, { notes: null }));
});

it('clears a stored window with two explicit nulls', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  const modal = await openEditModal();
  const clearIcons = () => modal.querySelectorAll('.ant-picker-clear');

  expect(clearIcons()).toHaveLength(2);
  fireEvent.click(clearIcons()[0]);
  await waitFor(() => expect(clearIcons()).toHaveLength(1));
  fireEvent.click(clearIcons()[0]);
  await waitFor(() => expect(clearIcons()).toHaveLength(0));

  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  // NULLs, not omitted keys: `_validated_payload` uses exclude_unset, so a field the body never
  // mentions is left alone and an "emptied" modal would toast success having written nothing.
  await waitFor(() => expect(salesService.updateOutlet).toHaveBeenCalledWith(5, {
    delivery_window_start: null, delivery_window_end: null,
  }));
});

it('refuses half a window without touching the API', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  const modal = await openEditModal();

  // Clear the END only. One edge alone is a window the order path silently ignores, so it is
  // refused where the admin can still see both fields.
  fireEvent.click(modal.querySelectorAll('.ant-picker-clear')[1]);
  await waitFor(() => expect(modal.querySelectorAll('.ant-picker-clear')).toHaveLength(1));
  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  await waitFor(() => expect(message.error).toHaveBeenCalledWith('Set both the start and the end, or clear both.'));
  expect(salesService.updateOutlet).not.toHaveBeenCalled();
});



it('lists the outlet\'s recent visits in the drawer, from the same route the Visits page uses', async () => {
  salesService.getVisits.mockResolvedValue({
    visits: [{
      id: 501, outlet_id: 5, agent_user_id: 41, status: 'completed', planned: true,
      started_at: '2026-09-14T04:05:00+00:00', outcome: 'order_placed', in_radius: true,
      checkin_skipped: false, distance_m: 12.4, outlet_name: 'Bahor market',
      agent_name: 'Sardor Alimov', order_number: 'SA-000101',
    }],
    meta: { page: 1, per_page: 20, total: 1, pages: 1, has_next: false, has_prev: false },
    start_date: day(89), end_date: day(0),
  });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  // Nothing is fetched until the tab is opened: a drawer that always ran a 90-day visits query
  // would pay for it on every single outlet click.
  expect(salesService.getVisits).not.toHaveBeenCalled();
  fireEvent.click(within(drawer).getByRole('tab', { name: 'Visits' }));

  // Scoped to the visit ROW: antd keeps the Overview pane mounted behind the active tab, and its
  // agent Select already reads 'Sardor Alimov', so a drawer-wide text query matches twice.
  const visitRow = (await within(drawer).findByText('SA-000101')).closest('tr');
  expect(visitRow).toHaveTextContent('Sardor Alimov');
  // `outlet_id` is the whole point of the spec's drawer tab: ONE visits route serves both the
  // page and this drawer. The 90-day window sits inside the backend's 92-day cap (R12).
  await waitFor(() => expect(salesService.getVisits).toHaveBeenCalledWith({
    outlet_id: 5, start_date: day(89), end_date: day(0), page: 1, per_page: 20,
  }));
  // The caption says what the tab actually shows. It is ONE unpaged page of the same route, so
  // "the last 90 days" alone was a claim about the field the tab cannot support: an outlet with
  // 40 visits shows 20 and looks half as busy as it is.
  expect(within(drawer).getByText('The latest 20 visits in the last 90 days.')).toBeInTheDocument();
});

it('takes the drawer visits window from the admin setting SALES_OUTLET_VISITS_WINDOW_DAYS', async () => {
  // GET /admin/settings/client publishes the Settings page's value; the tab asks for that many inclusive days and
  // its caption says so. Every other GET keeps the beforeEach answer.
  const districts = await api.get();
  api.get.mockImplementation(async (url) => (url === '/admin/settings/client'
    ? { data: { success: true, data: { SALES_OUTLET_VISITS_WINDOW_DAYS: 30 } } }
    : districts));
  salesService.getVisits.mockResolvedValue({
    visits: [], meta: { page: 1, per_page: 20, total: 0, pages: 0, has_next: false, has_prev: false },
    start_date: day(29), end_date: day(0),
  });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();
  fireEvent.click(within(drawer).getByRole('tab', { name: 'Visits' }));

  await waitFor(() => expect(salesService.getVisits).toHaveBeenCalledWith({
    outlet_id: 5, start_date: day(29), end_date: day(0), page: 1, per_page: 20,
  }));
  expect(within(drawer).getByText('The latest 20 visits in the last 30 days.')).toBeInTheDocument();
});

it('shows the house error alert when the drawer visits query fails, never an empty table', async () => {
  // The same defect Task 9's fix round repaired on the page this tab was copied from: with only
  // `isLoading` and `data` read, a failure paints antd's "No data" directly under a caption
  // asserting what the last 90 days held — an assertion about the field made out of a failed
  // request, which a supervisor reads as "nobody has been to this shop".
  salesService.getVisits.mockRejectedValue({ response: { data: { message: 'Date range is invalid' } } });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();
  fireEvent.click(within(drawer).getByRole('tab', { name: 'Visits' }));

  expect(await within(drawer).findByText('Date range is invalid')).toBeInTheDocument();
});

it('adds a contact from the Contacts tab with explicit nulls for empty fields', async () => {
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();
  fireEvent.click(within(drawer).getByRole('tab', { name: 'Contacts' }));
  fireEvent.click(await within(drawer).findByRole('button', { name: /add contact/i }));
  const modal = await waitFor(() => { expect(lastModal()).toBeTruthy(); return lastModal(); });

  fireEvent.change(within(modal).getByLabelText('Name'), { target: { value: 'Zafar' } });
  fireEvent.change(within(modal).getByLabelText('Phone'), { target: { value: '+998901112299' } });
  fireEvent.click(within(modal).getByRole('button', { name: /save/i }));

  await waitFor(() => expect(salesService.addOutletContact).toHaveBeenCalledWith(5, {
    name: 'Zafar', phone: '+998901112299', role: 'owner', presence_window: null,
  }));
});

it('moves the primary flag and deletes a contact', async () => {
  const contacts = [
    { id: 1, name: 'Olim aka', phone: '+998901112266', role: 'owner', is_primary: true, presence_window: null },
    { id: 2, name: 'Zafar', phone: '+998901112299', role: 'receiver', is_primary: false, presence_window: null },
  ];
  salesService.getOutlet.mockResolvedValue({ outlet: { ...OUTLET, contacts, open_receivable: 0, bottle_balance: 0, last_orders: [] }, stage_history: STAGE_HISTORY });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();
  fireEvent.click(within(drawer).getByRole('tab', { name: 'Contacts' }));

  // Only the non-primary row offers "Make primary".
  const makePrimary = await within(drawer).findAllByRole('button', { name: /make primary/i });
  expect(makePrimary).toHaveLength(1);
  fireEvent.click(makePrimary[0]);
  await waitFor(() => expect(salesService.updateOutletContact).toHaveBeenCalledWith(5, 2, { is_primary: true }));

  fireEvent.click(within(drawer).getAllByRole('button', { name: /^delete$/i })[0]);
  fireEvent.click(await screen.findByRole('button', { name: /^ok$/i }));
  await waitFor(() => expect(salesService.deleteOutletContact).toHaveBeenCalledWith(5, 1));
});

it('shows the outlet photos, fetched by id through the proxy', async () => {
  salesService.getOutletPhotos.mockResolvedValue({
    photos: [{ id: 41, visit_id: 9, kind: 'shelf', sha256: 'a'.repeat(64), telegram_file_unique_id: 'u', received_at: '2026-09-14T06:05:00+00:00', duplicate_of_photo_id: 40, is_duplicate: true, agent_name: 'Sardor Alimov' }],
    meta: { page: 1, per_page: 20, total: 1 },
  });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();
  fireEvent.click(within(drawer).getByRole('tab', { name: 'Photos' }));

  await waitFor(() => expect(salesService.getVisitPhotoBlob).toHaveBeenCalledWith(41));
  expect(salesService.getOutletPhotos).toHaveBeenCalledWith(5, { page: 1, per_page: 20 });
  // The alt is the kind's label; this suite's `t` mock answers the inline default, which for
  // `photos.kind.*` is the raw kind — the seeds carry the English "Shelf".
  expect(await within(drawer).findByRole('img', { name: 'shelf' })).toHaveAttribute('src', 'blob:fake-url');
  expect(within(drawer).getByText('Duplicate')).toBeInTheDocument();
  // Scoped to the photo card: the Overview pane stays mounted behind the active tab and its agent
  // Select already reads 'Sardor Alimov', so a drawer-wide text query matches twice.
  expect(within(within(drawer).getByTestId('outlet-photo')).getByText('Sardor Alimov')).toBeInTheDocument();
});

it('shows "Photo unavailable" for a photo Telegram no longer serves', async () => {
  salesService.getOutletPhotos.mockResolvedValue({
    photos: [{ id: 41, visit_id: 9, kind: 'storefront', sha256: 'a'.repeat(64), telegram_file_unique_id: 'u', received_at: '2026-09-14T06:05:00+00:00', duplicate_of_photo_id: null, is_duplicate: false, agent_name: 'Sardor Alimov' }],
    meta: { page: 1, per_page: 20, total: 1 },
  });
  salesService.getVisitPhotoBlob.mockRejectedValue(new Error('404'));
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();
  fireEvent.click(within(drawer).getByRole('tab', { name: 'Photos' }));

  expect(await within(drawer).findByText('Photo unavailable')).toBeInTheDocument();
  // The rest of the drawer still renders.
  expect(within(drawer).getByRole('tab', { name: 'Overview' })).toBeInTheDocument();
});

it.each([
  ['a plain approve', undefined, /^approve$/i],
  ['an attach', { user_id: 908, name: 'Bahor Savdo MChJ', outlet_count: 3 }, 'Attach to Bahor Savdo MChJ'],
])('draws no %s door when the backend says the viewer may not approve, even awaiting activation', async (_label, candidate, name) => {
  // The outlet IS at `activation_requested`: the old stage-only derivation would have drawn the
  // button, and a self-approval would then have been refused on click (C5, §6.6).
  salesService.getOutlet.mockResolvedValue({
    outlet: { ...OUTLET, can_approve: false, account_candidate: candidate, open_receivable: 0, bottle_balance: 0, last_orders: [] },
    stage_history: STAGE_HISTORY,
  });
  render(<Outlets />, { wrapper: createWrapper() });
  const drawer = await openDrawer();

  expect(within(drawer).queryByRole('button', { name })).toBeNull();
  // Reject is not an approval: it keeps following the stage.
  expect(within(drawer).getByRole('button', { name: /^reject$/i })).toBeInTheDocument();
});

// ---- Task 7: the ?outlet_id= deep link and the Move pin modal ----

const LocationProbe = () => <div data-testid="location">{useLocation().pathname + useLocation().search}</div>;

const renderAt = (entry) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <QueryClientProvider client={queryClient}><Outlets /><LocationProbe /></QueryClientProvider>
    </MemoryRouter>,
  );
};

it('?outlet_id=5 opens the drawer for outlet 5', async () => {
  renderAt('/outlets?outlet_id=5');
  const drawer = await screen.findByRole('dialog');
  await within(drawer).findByText('Overview');
  expect(salesService.getOutlet).toHaveBeenCalledWith(5);
});

it.each([['abc'], [''], ['0'], ['-3'], ['5x'], ['1.5']])('ignores an outlet_id that is not a positive integer (%j)', async (value) => {
  renderAt(`/outlets?outlet_id=${value}`);
  await screen.findByText('Bahor market');
  expect(salesService.getOutlet).not.toHaveBeenCalled();
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('an unknown outlet_id closes the drawer and clears outlet_id (replace), leaving the list', async () => {
  salesService.getOutlet.mockRejectedValue(new Error('404'));
  renderAt('/outlets?outlet_id=999');
  await waitFor(() => expect(salesService.getOutlet).toHaveBeenCalledWith(999));
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(/^\/outlets$/));
  await waitFor(() => expect(document.querySelector('.ant-drawer-open')).toBeNull());
  expect(await screen.findByText('Bahor market')).toBeInTheDocument();
});

it('closing a deep-linked drawer clears outlet_id, and the drawer stays closed', async () => {
  renderAt('/outlets?outlet_id=5');
  const drawer = await screen.findByRole('dialog');
  await within(drawer).findByText('Overview');
  expect(screen.getByTestId('location')).toHaveTextContent('/outlets?outlet_id=5');
  fireEvent.click(within(drawer).getByRole('button', { name: /close/i }));
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(/^\/outlets$/));
  await waitFor(() => expect(document.querySelector('.ant-drawer-open')).toBeNull());
  expect(salesService.getOutlet).toHaveBeenCalledTimes(1);
});

const openPinModal = async () => {
  const drawer = await openDrawer();
  fireEvent.click(within(drawer).getByRole('button', { name: 'Move pin' }));
  const modal = await waitFor(() => { expect(lastModal()).toBeTruthy(); return lastModal(); });
  expect(within(modal).getByText('Move the outlet\'s pin')).toBeInTheDocument();
  expect(within(modal).getByTestId('address-map-picker')).toHaveAttribute('data-start', '41.3111,69.2797');
  return modal;
};

it('Move pin saves the picked point through moveOutletPin and refreshes the outlet', async () => {
  salesService.moveOutletPin.mockResolvedValue({ outlet: OUTLET });
  render(<Outlets />, { wrapper: createWrapper() });
  const modal = await openPinModal();
  fireEvent.click(within(modal).getByRole('button', { name: 'pick point' }));
  fireEvent.click(within(modal).getByRole('button', { name: 'Save' }));

  await waitFor(() => expect(salesService.moveOutletPin).toHaveBeenCalledWith(5, { latitude: 41.32, longitude: 69.25 }));
  await waitFor(() => expect(message.success).toHaveBeenCalledWith('Pin moved'));
  await waitFor(() => expect(salesService.getOutlet).toHaveBeenCalledTimes(2));
});

it('a 409 possible-duplicate opens the confirm with "Save anyway"; OK re-sends with confirm_duplicate: true', async () => {
  salesService.moveOutletPin
    .mockRejectedValueOnce(Object.assign(new Error('409'), {
      response: { status: 409, data: { message: 'x', error_code: 'ADDRESS_POSSIBLE_DUPLICATE', details: { candidates: [{ id: 3, display_label: 'Office', title: null, full_address: 'Office', distance_m: 12 }] } } },
    }))
    .mockResolvedValueOnce({ outlet: OUTLET });
  render(<Outlets />, { wrapper: createWrapper() });
  const modal = await openPinModal();
  fireEvent.click(within(modal).getByRole('button', { name: 'pick point' }));
  fireEvent.click(within(modal).getByRole('button', { name: 'Save' }));

  const confirm = (await screen.findByText('Possible duplicate address', { selector: '.ant-modal-confirm-title' })).closest('.ant-modal');
  expect(message.error).not.toHaveBeenCalled();
  fireEvent.click(within(confirm).getByRole('button', { name: 'Save anyway' }));
  await waitFor(() => expect(salesService.moveOutletPin).toHaveBeenCalledTimes(2));
  expect(salesService.moveOutletPin).toHaveBeenLastCalledWith(5, { latitude: 41.32, longitude: 69.25, confirm_duplicate: true });
});

it('SALES_PAY_SELF_DECISION shows the outlets page sentence, and OUTLET_ADDRESS_CHANGED the server message', async () => {
  salesService.moveOutletPin
    .mockRejectedValueOnce(Object.assign(new Error('403'), { response: { status: 403, data: { message: 'pay', error_code: 'SALES_PAY_SELF_DECISION' } } }))
    .mockRejectedValueOnce(Object.assign(new Error('409'), { response: { status: 409, data: { message: 'The outlet address changed.', error_code: 'OUTLET_ADDRESS_CHANGED' } } }));
  render(<Outlets />, { wrapper: createWrapper() });
  const modal = await openPinModal();
  fireEvent.click(within(modal).getByRole('button', { name: 'pick point' }));
  fireEvent.click(within(modal).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(message.error).toHaveBeenCalledWith('This outlet is on your own visit plan, so another manager or an administrator has to change it.'));
  fireEvent.click(within(modal).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(message.error).toHaveBeenCalledWith('The outlet address changed.'));
});

it('a stale-outlet 409 shows the server message exactly once', async () => {
  salesService.moveOutletPin.mockRejectedValueOnce(Object.assign(new Error('409'), {
    response: { status: 409, data: { message: 'The outlet address changed.', error_code: 'OUTLET_ADDRESS_CHANGED' } },
  }));
  render(<Outlets />, { wrapper: createWrapper() });
  const modal = await openPinModal();
  fireEvent.click(within(modal).getByRole('button', { name: 'pick point' }));
  fireEvent.click(within(modal).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(message.error).toHaveBeenCalledWith('The outlet address changed.'));
  expect(message.error).toHaveBeenCalledTimes(1);
});

it('an out-of-zone 400 shows the server message exactly once (the interceptor skips it: moveOutletPin names the code)', async () => {
  salesService.moveOutletPin.mockRejectedValueOnce(Object.assign(new Error('400'), {
    response: { status: 400, data: { message: 'This point is outside the delivery area.', error_code: 'SALES_OUTLET_OUTSIDE_ZONE' } },
  }));
  render(<Outlets />, { wrapper: createWrapper() });
  const modal = await openPinModal();
  fireEvent.click(within(modal).getByRole('button', { name: 'pick point' }));
  fireEvent.click(within(modal).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(message.error).toHaveBeenCalledWith('This point is outside the delivery area.'));
  expect(message.error).toHaveBeenCalledTimes(1);
});
