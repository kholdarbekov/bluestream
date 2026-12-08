import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

import BottleTracking from '../../pages/BottleTracking';
import adminService from '../../services/adminService';

// Spy map derived from the real service so a renamed call site cannot keep
// resolving to a stale hand-listed spy.
vi.mock('../../services/adminService', async () => {
  const actual = await vi.importActual('../../services/adminService');
  const real = actual.default;
  const names = new Set();
  for (let obj = real; obj && obj !== Object.prototype; obj = Object.getPrototypeOf(obj)) {
    for (const name of Object.getOwnPropertyNames(obj)) {
      if (name !== 'constructor' && typeof real[name] === 'function') names.add(name);
    }
  }
  return {
    __esModule: true,
    default: Object.fromEntries([...names].map((name) => [name, vi.fn()])),
  };
});

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, opts) => {
      let value = (opts && opts.defaultValue) || key;
      if (opts) {
        value = value.replace(/\{\{(\w+)\}\}/g, (_, token) => (
          // eslint-disable-next-line security/detect-object-injection
          opts[token] !== undefined ? String(opts[token]) : `{{${token}}}`
        ));
      }
      return value;
    },
  }),
}));

// Keys mirror serialize_bottle_transfer (business_app/serializers/bottle_serializers.py).
const transfer = (overrides = {}) => ({
  id: 7,
  transfer_ref: 'BT-7',
  status: 'confirmed',
  sender_driver_id: 11,
  receiver_driver_id: 12,
  sender_name: 'Sender Sam',
  receiver_name: 'Receiver Rita',
  declared_quantity: 9,
  confirmed_quantity: 6,
  declared_full: 9,
  declared_empty: 4,
  confirmed_full: 6,
  confirmed_empty: 3,
  declared_total: 13,
  confirmed_total: 9,
  sent_at: '2026-11-09T08:00:00',
  lines: [
    { kind: 'full', product_id: 2, product_name: '19 litrlik suv', returnable: true, asked: true, declared: 9, confirmed: 6, resolved: null, empties: { asked: true, declared: 4, confirmed: 3, resolved: null } },
  ],
  ...overrides,
});

// The recorded backend answers (written by the Task 13 fixture test), not hand-built payloads.
// Resolved from this file, so the suite reads the same fixtures whatever directory vitest is started from.
const FIXTURES = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../../tests/fixtures/trip_lines');
// eslint-disable-next-line security/detect-non-literal-fs-filename
const fixture = (name) => JSON.parse(fs.readFileSync(path.join(FIXTURES, `${name}.json`), 'utf8')).response;

// Keys mirror serialize_bottle_session `lines` / `empties` (business_app/serializers/bottle_serializers.py).
const emptiesBlock = (overrides = {}) => ({
  collected: 0,
  transferred_in: 4,
  transferred_out: 3,
  on_board: 5,
  transferable: 5,
  ...overrides,
});

const nineteenLine = (overrides = {}) => ({
  product_id: 2,
  product_name: '19 litrlik suv',
  returnable: true,
  loaded: 20,
  delivered: 0,
  transferred_in: 2,
  transferred_out: 1,
  on_board: 17,
  transferable: 17,
  free: 13,
  returned: null,
  discrepancy: null,
  empties: emptiesBlock(),
  ...overrides,
});

const session = (overrides = {}) => ({
  id: 3,
  driver_user_id: 11,
  driver_name: 'Sender Sam',
  status: 'open',
  started_at: '2026-11-09T07:00:00',
  closed_at: null,
  bottles_loaded: 20,
  bottles_delivered: 0,
  bottles_collected_from_customers: 0,
  bottles_transferred_out: 1,
  bottles_transferred_in: 2,
  empties_transferred_out: 3,
  empties_transferred_in: 4,
  current_inventory: 21,
  full_bottles_on_board: 17,
  empties_on_board: 5,
  free_full_bottles: 13,
  has_discrepancy: false,
  lines: [nineteenLine()],
  ...overrides,
});

const createWrapper = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => (
    <MemoryRouter><QueryClientProvider client={queryClient}>{children}</QueryClientProvider></MemoryRouter>
  );
};

const mockTransfers = ({ disputedTotal = 0, items = [] } = {}) => {
  adminService.getBottleTransfers.mockImplementation(async (params) => {
    if (params?.status === 'disputed' && params?.per_page === 1) {
      return { data: { items: [], total: disputedTotal } };
    }
    return { data: { items, total: items.length } };
  });
};

const tabLabel = (name) => screen.getByRole('tab', { name: new RegExp(name) });

beforeEach(() => {
  vi.clearAllMocks();
  adminService.getBottleDashboard.mockResolvedValue({ data: {} });
  adminService.getBottleBalances.mockResolvedValue({ data: { items: [], total: 0 } });
  adminService.getBottleLedger.mockResolvedValue({ data: { items: [], total: 0 } });
  adminService.getBottleFines.mockResolvedValue({ data: { items: [], total: 0 } });
  adminService.getBottleSessions.mockResolvedValue({ data: { items: [], total: 0 } });
});

describe('Transfers tab', () => {
  it('renders sender, receiver and one product line per asked line, the empties under their product', async () => {
    mockTransfers({ items: [transfer()] });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));

    const row = (await screen.findByText('Sender Sam')).closest('tr');
    expect(within(row).getByText('Receiver Rita')).toBeInTheDocument();
    const headers = [...document.querySelectorAll('.ant-tabs-tabpane-active th')].map((th) => th.textContent);
    const cell = (title) => row.querySelectorAll('td')[headers.indexOf(title)].textContent;
    expect(headers).not.toContain('Declared Full');
    expect(headers).not.toContain('Confirmed Full');
    expect(headers).not.toContain('Declared Empty');
    expect(headers).not.toContain('Confirmed Empty');
    expect([...row.querySelectorAll('td')[headers.indexOf('Products')].children].map((d) => d.textContent)).toEqual([
      '19 litrlik suv (full): declared 9, counted 6, resolved —',
      '19 litrlik suv (empties): declared 4, counted 3, resolved —',
    ]);
  });

  it('lists the empties under their product in the Products cell', async () => {
    mockTransfers({ disputedTotal: 1, items: fixture('admin_transfer_disputed').items });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));

    const row = (await screen.findByText('Aziz')).closest('tr');
    const headers = [...document.querySelectorAll('.ant-tabs-tabpane-active th')].map((th) => th.textContent);
    const products = row.querySelectorAll('td')[headers.indexOf('Products')];
    expect([...products.children].map((d) => d.textContent)).toEqual([
      '19 litrlik suv (full): declared 5, counted 4, resolved —',
      '19 litrlik suv (empties): declared 3, counted 3, resolved —',
      '10 Litr suv: declared 2, counted 2, resolved —',
    ]);
  });

  it('lists only the empties row for an empties-only transfer', async () => {
    mockTransfers({ items: fixture('transfer_pending_empties_only') });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));

    const row = (await screen.findByText('Aziz')).closest('tr');
    const headers = [...document.querySelectorAll('.ant-tabs-tabpane-active th')].map((th) => th.textContent);
    const products = row.querySelectorAll('td')[headers.indexOf('Products')];
    expect([...products.children].map((d) => d.textContent)).toEqual([
      '19 litrlik suv (empties): declared 5, counted —, resolved —',
    ]);
  });

  // The backend publishes `asked` on every line (`transfer_line_asked`); the tab reads it and judges no line by its
  // numbers, so a line that does not say it is asked is not listed, whatever it carries.
  it('lists exactly the lines the backend marks asked, deciding nothing from the numbers', async () => {
    mockTransfers({
      items: [transfer({
        lines: [
          { kind: 'full', product_id: 2, product_name: '19 litrlik suv', returnable: true, asked: true, declared: 9, confirmed: 6, resolved: null, empties: { asked: false, declared: 4, confirmed: 3, resolved: null } },
          { kind: 'product', product_id: 3, product_name: '10 Litr suv', returnable: false, declared: 2, confirmed: 2, resolved: null },
        ],
      })],
    });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));

    const row = (await screen.findByText('Sender Sam')).closest('tr');
    const headers = [...document.querySelectorAll('.ant-tabs-tabpane-active th')].map((th) => th.textContent);
    const products = row.querySelectorAll('td')[headers.indexOf('Products')];
    expect([...products.children].map((d) => d.textContent)).toEqual([
      '19 litrlik suv (full): declared 9, counted 6, resolved —',
    ]);
  });

  it('shows an em dash for a transfer that has not been counted yet', async () => {
    mockTransfers({
      items: [transfer({ status: 'pending',
        confirmed_quantity: null,
        confirmed_full: null,
        confirmed_empty: null,
        confirmed_total: null,
        lines: [
          { kind: 'full', product_id: 2, product_name: '19 litrlik suv', returnable: true, asked: true, declared: 9, confirmed: null, resolved: null, empties: { asked: true, declared: 4, confirmed: null, resolved: null } },
        ],
      })],
    });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));

    const row = (await screen.findByText('Sender Sam')).closest('tr');
    const headers = [...document.querySelectorAll('.ant-tabs-tabpane-active th')].map((th) => th.textContent);
    expect([...row.querySelectorAll('td')[headers.indexOf('Products')].children].map((d) => d.textContent)).toEqual([
      '19 litrlik suv (full): declared 9, counted —, resolved —',
      '19 litrlik suv (empties): declared 4, counted —, resolved —',
    ]);
  });

  it('resolves a dispute with exactly {resolvedLines, resolvedEmpty, resolutionNotes}', async () => {
    mockTransfers({ disputedTotal: 1, items: [transfer({ status: 'disputed' })] });
    adminService.resolveBottleTransferDispute.mockResolvedValue({ success: true });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));
    await screen.findByText('Sender Sam');
    await user.click(within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Resolve'));

    const modal = [...document.querySelectorAll('.ant-modal-wrap')].filter((m) => m.style.display !== 'none').pop();
    expect(within(modal).getByText('19 litrlik suv (full): declared 9, counted 6')).toBeInTheDocument();
    expect(within(modal).getByText('19 litrlik suv (empties): declared 4, counted 3')).toBeInTheDocument();
    const field = (label) => [...modal.querySelectorAll('.ant-form-item')]
      .find((el) => el.querySelector('label')?.textContent?.includes(label));
    expect(field('Resolved Full')).toBeUndefined();
    await user.type(within(field('Resolved 19 litrlik suv (full)')).getByRole('spinbutton'), '5');
    await user.type(within(field('Resolved 19 litrlik suv (empties)')).getByRole('spinbutton'), '2');
    await user.type(within(field('Resolution Notes')).getByRole('textbox'), 'counted twice');
    await user.click(within(modal).getByText('Resolve', { selector: '.ant-modal-footer span' }).closest('button'));

    await waitFor(() => expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledTimes(1));
    expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledWith(7, {
      resolvedLines: [{ productId: 2, quantity: 5 }],
      resolvedEmpty: 2,
      resolutionNotes: 'counted twice',
    }, { handledErrorCodes: ['BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE'] });
  });

  it('resolves with the nested empties', async () => {
    mockTransfers({ disputedTotal: 1, items: fixture('admin_transfer_disputed').items });
    adminService.resolveBottleTransferDispute.mockResolvedValue({ success: true });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));
    await screen.findByText('Resolve');
    await user.click(within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Resolve'));

    const modal = [...document.querySelectorAll('.ant-modal-wrap')].filter((m) => m.style.display !== 'none').pop();
    const field = (label) => [...modal.querySelectorAll('.ant-form-item')]
      .find((el) => el.querySelector('label')?.textContent?.includes(label));
    expect(within(modal).getByText('19 litrlik suv (full): declared 5, counted 4')).toBeInTheDocument();
    expect(within(modal).getByText('19 litrlik suv (empties): declared 3, counted 3')).toBeInTheDocument();
    await user.type(within(field('Resolved 19 litrlik suv (full)')).getByRole('spinbutton'), '4');
    await user.type(within(field('Resolved 10 Litr suv')).getByRole('spinbutton'), '2');
    await user.type(within(field('Resolved 19 litrlik suv (empties)')).getByRole('spinbutton'), '3');
    await user.type(within(field('Resolution Notes')).getByRole('textbox'), 'recount');
    await user.click(within(modal).getByText('Resolve', { selector: '.ant-modal-footer span' }).closest('button'));

    await waitFor(() => expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledTimes(1));
    expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledWith(1, {
      resolvedLines: [{ productId: 2, quantity: 4 }, { productId: 3, quantity: 2 }],
      resolvedEmpty: 3,
      resolutionNotes: 'recount',
    }, { handledErrorCodes: ['BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE'] });
  });

  it('offers only the empties box for an empties-only transfer', async () => {
    mockTransfers({ items: fixture('transfer_pending_empties_only').map((i) => ({ ...i, status: 'disputed' })) });
    adminService.resolveBottleTransferDispute.mockResolvedValue({ success: true });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));
    await screen.findByText('Resolve');
    await user.click(within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Resolve'));

    const modal = [...document.querySelectorAll('.ant-modal-wrap')].filter((m) => m.style.display !== 'none').pop();
    const labels = [...modal.querySelectorAll('.ant-form-item label')].map((l) => l.textContent);
    expect(labels).toEqual(['Resolved 19 litrlik suv (empties)', 'Resolution Notes (required)']);
    const field = (label) => [...modal.querySelectorAll('.ant-form-item')]
      .find((el) => el.querySelector('label')?.textContent?.includes(label));
    await user.type(within(field('Resolved 19 litrlik suv (empties)')).getByRole('spinbutton'), '5');
    await user.type(within(field('Resolution Notes')).getByRole('textbox'), 'ok');
    await user.click(within(modal).getByText('Resolve', { selector: '.ant-modal-footer span' }).closest('button'));

    await waitFor(() => expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledTimes(1));
    expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledWith(1, {
      resolvedLines: [],
      resolvedEmpty: 5,
      resolutionNotes: 'ok',
    }, { handledErrorCodes: ['BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE'] });
  });

  it('offers resolve inputs for the asked lines only', async () => {
    mockTransfers({ disputedTotal: 1, items: fixture('admin_transfer_disputed_ten_litre_only').items });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));
    await screen.findByText('Aziz');
    await user.click(within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Resolve'));

    const modal = [...document.querySelectorAll('.ant-modal-wrap')].filter((m) => m.style.display !== 'none').pop();
    const labels = [...modal.querySelectorAll('.ant-form-item label')].map((l) => l.textContent);
    expect(labels).toEqual(['Resolved 10 Litr suv', 'Resolution Notes (required)']);
    expect(within(modal).getByText('10 Litr suv: declared 6, counted 5')).toBeInTheDocument();
    expect(within(modal).queryByText(/19 litrlik suv/)).toBeNull();
    expect(within(modal).queryByText(/Empties/)).toBeNull();
  });

  it('resolves with resolvedLines and resolvedEmpty 0 when the empties are not asked', async () => {
    mockTransfers({ disputedTotal: 1, items: fixture('admin_transfer_disputed_ten_litre_only').items });
    adminService.resolveBottleTransferDispute.mockResolvedValue({ success: true });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));
    await screen.findByText('Aziz');
    await user.click(within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Resolve'));

    const modal = [...document.querySelectorAll('.ant-modal-wrap')].filter((m) => m.style.display !== 'none').pop();
    const field = (label) => [...modal.querySelectorAll('.ant-form-item')]
      .find((el) => el.querySelector('label')?.textContent?.includes(label));
    await user.type(within(field('Resolved 10 Litr suv')).getByRole('spinbutton'), '5');
    await user.type(within(field('Resolution Notes')).getByRole('textbox'), 'recount');
    await user.click(within(modal).getByText('Resolve', { selector: '.ant-modal-footer span' }).closest('button'));

    await waitFor(() => expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledTimes(1));
    expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledWith(1, {
      resolvedLines: [{ productId: 3, quantity: 5 }],
      resolvedEmpty: 0,
      resolutionNotes: 'recount',
    }, { handledErrorCodes: ['BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE'] });
  });

  // A transfer read after the office turned the only returnable product off (recorded:
  // admin_transfer_disputed_no_returnable_product): the full line has no product id and the backend's generic name.
  // Resolve keeps the old body, and names the full bottles and the empties by that line, like every other transfer.
  it('sends the old body for a transfer whose full line has no single returnable product, naming its lines', async () => {
    mockTransfers({ disputedTotal: 1, items: fixture('admin_transfer_disputed_no_returnable_product').items });
    adminService.resolveBottleTransferDispute.mockResolvedValue({ success: true });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));
    await screen.findByText('Resolve');

    const row = within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Resolve').closest('tr');
    const headers = [...document.querySelectorAll('.ant-tabs-tabpane-active th')].map((th) => th.textContent);
    expect([...row.querySelectorAll('td')[headers.indexOf('Products')].children].map((d) => d.textContent)).toEqual([
      'Water in returnable bottles (full): declared 5, counted 4, resolved —',
      'Water in returnable bottles (empties): declared 3, counted 3, resolved —',
      '10 Litr suv: declared 2, counted 2, resolved —',
    ]);
    await user.click(within(row).getByText('Resolve'));

    const modal = [...document.querySelectorAll('.ant-modal-wrap')].filter((m) => m.style.display !== 'none').pop();
    expect(within(modal).getByText('Water in returnable bottles (full): declared 5, counted 4')).toBeInTheDocument();
    expect(within(modal).getByText('Water in returnable bottles (empties): declared 3, counted 3')).toBeInTheDocument();
    expect(within(modal).getByText('10 Litr suv: declared 2, counted 2')).toBeInTheDocument();
    expect(within(modal).queryByText(/full and .* empty/)).toBeNull();
    const labels = [...modal.querySelectorAll('.ant-form-item label')].map((l) => l.textContent);
    expect(labels).toEqual([
      'Resolved Water in returnable bottles (full)',
      'Resolved Water in returnable bottles (empties)',
      'Resolved 10 Litr suv',
      'Resolution Notes (required)',
    ]);
    const field = (label) => [...modal.querySelectorAll('.ant-form-item')]
      .find((el) => el.querySelector('label')?.textContent === label);
    await user.type(within(field('Resolved Water in returnable bottles (full)')).getByRole('spinbutton'), '5');
    await user.type(within(field('Resolved Water in returnable bottles (empties)')).getByRole('spinbutton'), '2');
    await user.type(within(field('Resolved 10 Litr suv')).getByRole('spinbutton'), '2');
    await user.type(within(field('Resolution Notes (required)')).getByRole('textbox'), 'counted twice');
    await user.click(within(modal).getByText('Resolve', { selector: '.ant-modal-footer span' }).closest('button'));

    await waitFor(() => expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledTimes(1));
    expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledWith(1, {
      resolvedFull: 5,
      resolvedEmpty: 2,
      resolvedUnits: [{ productId: 3, quantity: 2 }],
      resolutionNotes: 'counted twice',
    }, { handledErrorCodes: ['BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE'] });
  });

  // A full line that carries no name at all (a payload from before the line was named) reads Full bottles; its
  // empties row reads Empties beside it, never "#null".
  it('names the empties of a nameless full line beside its Full bottles, never by a missing id', async () => {
    mockTransfers({
      items: [transfer({
        status: 'disputed',
        lines: [
          { kind: 'full', product_id: null, product_name: null, returnable: true, asked: true, declared: 9, confirmed: 6, resolved: null, empties: { asked: true, declared: 4, confirmed: 3, resolved: null } },
        ],
      })],
    });
    adminService.resolveBottleTransferDispute.mockResolvedValue({ success: true });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));
    const row = (await screen.findByText('Sender Sam')).closest('tr');
    const headers = [...document.querySelectorAll('.ant-tabs-tabpane-active th')].map((th) => th.textContent);
    expect([...row.querySelectorAll('td')[headers.indexOf('Products')].children].map((d) => d.textContent)).toEqual([
      'Full bottles: declared 9, counted 6, resolved —',
      'Empties: declared 4, counted 3, resolved —',
    ]);
    expect(within(row).queryByText(/#null/)).toBeNull();
    await user.click(within(row).getByText('Resolve'));

    const modal = [...document.querySelectorAll('.ant-modal-wrap')].filter((m) => m.style.display !== 'none').pop();
    expect(within(modal).queryByText(/#null/)).toBeNull();
    const field = (label) => [...modal.querySelectorAll('.ant-form-item')]
      .find((el) => el.querySelector('label')?.textContent === label);
    await user.type(within(field('Resolved Full bottles')).getByRole('spinbutton'), '5');
    await user.type(within(field('Resolved Empties')).getByRole('spinbutton'), '2');
    await user.type(within(field('Resolution Notes (required)')).getByRole('textbox'), 'counted twice');
    await user.click(within(modal).getByText('Resolve', { selector: '.ant-modal-footer span' }).closest('button'));

    await waitFor(() => expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledTimes(1));
    expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledWith(7, {
      resolvedFull: 5,
      resolvedEmpty: 2,
      resolvedUnits: [],
      resolutionNotes: 'counted twice',
    }, { handledErrorCodes: ['BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE'] });
  });
});

describe('Disputed-count badge on the Transfers tab', () => {
  it('asks for exactly the disputed total, whichever tab is active', async () => {
    mockTransfers({ disputedTotal: 3 });
    render(<BottleTracking />, { wrapper: createWrapper() });
    await waitFor(() => {
      expect(adminService.getBottleTransfers).toHaveBeenCalledWith({ status: 'disputed', page: 1, per_page: 1 });
    });
  });

  it('shows the count on the tab label', async () => {
    mockTransfers({ disputedTotal: 3 });
    render(<BottleTracking />, { wrapper: createWrapper() });
    await waitFor(() => {
      expect(within(tabLabel('Transfers')).getByTitle('3')).toBeInTheDocument();
    });
  });

  it('shows no badge at zero', async () => {
    mockTransfers({ disputedTotal: 0 });
    render(<BottleTracking />, { wrapper: createWrapper() });
    await waitFor(() => expect(adminService.getBottleTransfers).toHaveBeenCalled());
    expect(tabLabel('Transfers').querySelector('.ant-badge')).toBeNull();
  });

  it('refreshes after a dispute is resolved', async () => {
    let disputed = 1;
    adminService.getBottleTransfers.mockImplementation(async (params) => {
      if (params?.status === 'disputed' && params?.per_page === 1) {
        return { data: { items: [], total: disputed } };
      }
      return { data: { items: [transfer({ status: 'disputed' })], total: 1 } };
    });
    adminService.resolveBottleTransferDispute.mockImplementation(async () => {
      disputed = 0;
      return { success: true };
    });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await waitFor(() => expect(within(tabLabel('Transfers')).getByTitle('1')).toBeInTheDocument());

    await user.click(tabLabel('Transfers'));
    await screen.findByText('Sender Sam');
    await user.click(within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Resolve'));
    const modal = [...document.querySelectorAll('.ant-modal-wrap')].filter((m) => m.style.display !== 'none').pop();
    const field = (label) => [...modal.querySelectorAll('.ant-form-item')]
      .find((el) => el.querySelector('label')?.textContent?.includes(label));
    await user.type(within(field('Resolved 19 litrlik suv (full)')).getByRole('spinbutton'), '5');
    await user.type(within(field('Resolved 19 litrlik suv (empties)')).getByRole('spinbutton'), '2');
    await user.type(within(field('Resolution Notes')).getByRole('textbox'), 'ok');
    await user.click(within(modal).getByText('Resolve', { selector: '.ant-modal-footer span' }).closest('button'));

    await waitFor(() => {
      expect(tabLabel('Transfers').querySelector('.ant-badge')).toBeNull();
    });
  });
});

describe('Driver trip bottle numbers', () => {
  beforeEach(() => {
    mockTransfers();
    adminService.getBottleSessions.mockResolvedValue({ data: { items: [session()], total: 1 } });
    adminService.getBottleSession.mockResolvedValue({ data: session({ members: [] }) });
  });

  it('shows the same numbers and the split transfer counters in the drawer, per line and for the empties', async () => {
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Driver trips'));
    await screen.findByText('Sender Sam');
    await user.click(within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Detail'));
    const drawer = await waitFor(() => {
      const d = document.querySelector('.ant-drawer-content');
      expect(d).not.toBeNull();
      expect(within(d).getByText('19 litrlik suv', { selector: '.ant-descriptions-title' })).toBeInTheDocument();
      return d;
    });
    const value = (title, label) => within(within(drawer).getByText(title, { selector: '.ant-descriptions-title' })
      .closest('.ant-descriptions')).getByText(label).closest('th').nextElementSibling.textContent;
    expect(value('19 litrlik suv', 'On board')).toBe('17');
    expect(value('19 litrlik suv', 'Free')).toBe('13');
    // transferred_out / _in are per line; the empties sit inside the 19 L block, not in a block of their own
    expect(value('19 litrlik suv', 'Sent')).toBe('1');
    expect(value('19 litrlik suv', 'Received')).toBe('2');
    expect(value('19 litrlik suv', 'Empties')).toBe('collected 0 · on board 5');
    expect(within(drawer).queryByText('Empties', { selector: '.ant-descriptions-title' })).toBeNull();
    expect(within(drawer).queryByText('Transferred Out')).toBeNull();
    expect(within(drawer).queryByText('Transferred In')).toBeNull();
  });
});

const tenLitreLine = (overrides = {}) => ({
  product_id: 3,
  product_name: '10 Litr suv',
  returnable: false,
  loaded: 12,
  delivered: 4,
  transferred_in: 0,
  transferred_out: 0,
  on_board: 8,
  transferable: 8,
  free: 8,
  returned: null,
  discrepancy: null,
  ...overrides,
});

const sessionHeaders = () => [...document.querySelectorAll('.ant-tabs-tabpane-active th')].map((th) => th.textContent);
const cellOf = (row, title) => row.querySelectorAll('td')[sessionHeaders().indexOf(title)].textContent;

const openSessionsTab = async (user) => {
  render(<BottleTracking />, { wrapper: createWrapper() });
  await user.click(tabLabel('Driver trips'));
};

const activeModal = () => [...document.querySelectorAll('.ant-modal-wrap')].filter((m) => m.style.display !== 'none').pop();
const fieldOf = (modal, label) => [...modal.querySelectorAll('.ant-form-item')]
  .find((el) => el.querySelector('label')?.textContent?.includes(label));

describe('Driver trips: the 10 L line', () => {
  beforeEach(() => {
    mockTransfers();
  });

  it('marks a trip red for a 10 L-only discrepancy', async () => {
    adminService.getBottleSessions.mockResolvedValue({
      data: {
        items: [session({ discrepancy: 0, has_discrepancy: true, lines: [tenLitreLine({ returned: 6, discrepancy: 2 })] })],
        total: 1,
      },
    });
    const user = userEvent.setup();
    await openSessionsTab(user);
    const row = (await screen.findByText('Sender Sam')).closest('tr');
    expect(row).toHaveClass('ant-table-row-danger');
  });

  it('colours the row from has_discrepancy alone', async () => {
    adminService.getBottleSessions.mockResolvedValue({
      data: { items: [session({ discrepancy: 3, has_discrepancy: false, lines: [] })], total: 1 },
    });
    const user = userEvent.setup();
    await openSessionsTab(user);
    const row = (await screen.findByText('Sender Sam')).closest('tr');
    expect(row).not.toHaveClass('ant-table-row-danger');
  });

  it('shows each line with sent and received, and marks a rejected transfer, in the drawer', async () => {
    adminService.getBottleSessions.mockResolvedValue({ data: { items: [session({ lines: [nineteenLine(), tenLitreLine()] })], total: 1 } });
    const lines = (confirmed) => [
      {
        kind: 'full', product_id: 2, product_name: '19 litrlik suv', asked: true, declared: 9, confirmed, resolved: null,
        empties: { asked: true, declared: 4, confirmed: confirmed === null ? null : 3, resolved: null },
      },
      { kind: 'product', product_id: 3, product_name: '10 Litr suv', asked: true, declared: 6, confirmed, resolved: null },
    ];
    // What the backend publishes for this trip: its only transfer was rejected, so what it carried went back to it
    // (spec §6.11) and counts in no transfer total. 18.9 L: 20 loaded, nothing delivered or collected. 10 L:
    // on board = loaded 12 - delivered 4.
    adminService.getBottleSession.mockResolvedValue({
      data: session({
        lines: [
          nineteenLine({
            transferred_out: 0,
            transferred_in: 0,
            on_board: 20,
            transferable: 20,
            free: 20,
            empties: emptiesBlock({
              transferred_out: 0, transferred_in: 0, on_board: 0, transferable: 0,
            }),
          }),
          tenLitreLine({ transferred_out: 0, transferred_in: 0, on_board: 8, transferable: 8, free: 8 }),
        ],
        members: [],
        transfers_out: [transfer({ id: 8, status: 'rejected', rejected_at: '2026-11-09T09:30:00', lines: lines(null) })],
        transfers_in: [],
      }),
    });
    const user = userEvent.setup();
    await openSessionsTab(user);
    await screen.findByText('Sender Sam');
    await user.click(within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Detail'));
    const drawer = await waitFor(() => {
      const d = document.querySelector('.ant-drawer-content');
      expect(within(d).getByText('Receiver Rita')).toBeInTheDocument();
      return d;
    });
    expect(within(drawer).getByText('Rejected')).toBeInTheDocument();
    // The trip's own 10 L block: a rejected transfer counts in neither total, so the line never moved between
    // drivers and the block draws no Sent / Received (spec §16.4 mock-up).
    const unitBlock = within(drawer).getByText('10 Litr suv', { selector: '.ant-descriptions-title' })
      .closest('.ant-descriptions');
    const figure = (label) => within(unitBlock).getByText(label).closest('th').nextElementSibling.textContent;
    expect(figure('Loaded')).toBe('12');
    expect(figure('Delivered')).toBe('4');
    expect(figure('On board')).toBe('8');
    expect(within(unitBlock).queryByText('Sent')).toBeNull();
    expect(within(unitBlock).queryByText('Received')).toBeNull();
    expect(figure('Returned')).toBe('—');
    expect(figure('Diff')).toBe('—');
    const nineteenBlock = within(drawer).getByText('19 litrlik suv', { selector: '.ant-descriptions-title' })
      .closest('.ant-descriptions');
    const nineteenFigure = (label) => within(nineteenBlock).getByText(label).closest('th').nextElementSibling.textContent;
    expect(nineteenFigure('On board')).toBe('20');
    expect(nineteenFigure('Sent')).toBe('0');
    expect(nineteenFigure('Empties')).toBe('collected 0 · on board 0');
    // The transfer row still shows what the sender declared, and nothing counted.
    expect(within(drawer).getByText(/10 Litr suv: Sent 6 · Received —/)).toBeInTheDocument();
    expect(within(drawer).getByText('19 litrlik suv (full): Sent 9 · Received —')).toBeInTheDocument();
    expect(within(drawer).getByText('19 litrlik suv (empties): Sent 4 · Received —')).toBeInTheDocument();
  });

  it('shows what the office resolved as received on each line of a resolved transfer, as the trip does', async () => {
    adminService.getBottleSessions.mockResolvedValue({ data: { items: [session({ lines: [nineteenLine(), tenLitreLine()] })], total: 1 } });
    // What the backend publishes after Bobur counted 10 full + 4 x 10 L of 10 + 6 and the office resolved 10 / 6: the
    // full line's count was overwritten by the resolve, the 10 L line keeps his 4 beside the resolved 6, and his trip's
    // 10 L line was credited 6.
    adminService.getBottleSession.mockResolvedValue({
      data: session({
        lines: [nineteenLine(), tenLitreLine({ transferred_out: 0, transferred_in: 6, on_board: 14, transferable: 14, free: 14 })],
        members: [],
        transfers_out: [],
        transfers_in: [transfer({
          id: 10,
          status: 'resolved',
          lines: [
            { kind: 'full', product_id: 2, product_name: '19 litrlik suv', asked: true, declared: 10, confirmed: 10, resolved: 10, empties: { asked: false, declared: 0, confirmed: 0, resolved: 0 } },
            { kind: 'product', product_id: 3, product_name: '10 Litr suv', asked: true, declared: 6, confirmed: 4, resolved: 6 },
          ],
        })],
      }),
    });
    const user = userEvent.setup();
    await openSessionsTab(user);
    await screen.findByText('Sender Sam');
    await user.click(within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Detail'));
    const drawer = await waitFor(() => {
      const d = document.querySelector('.ant-drawer-content');
      expect(within(d).getByText('Receiver Rita')).toBeInTheDocument();
      return d;
    });
    const unitBlock = within(drawer).getByText('10 Litr suv', { selector: '.ant-descriptions-title' })
      .closest('.ant-descriptions');
    const figure = (label) => within(unitBlock).getByText(label).closest('th').nextElementSibling.textContent;
    expect(figure('Received')).toBe('6');
    expect(within(drawer).getByText(/10 Litr suv: Sent 6 · Received 6/)).toBeInTheDocument();
    expect(within(drawer).queryByText(/10 Litr suv: Sent 6 · Received 4/)).toBeNull();
  });
});

describe('Transfers tab: unit lines, Rejected, Resolve', () => {
  it('filters and tags Rejected and offers no Resolve on it', async () => {
    const rejected = transfer({
      id: 9,
      status: 'rejected',
      rejected_at: '2026-11-09T09:30:00',
      confirmed_quantity: null,
      confirmed_full: null,
      confirmed_empty: null,
      confirmed_total: null,
    });
    mockTransfers({ items: [rejected] });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));
    const row = (await screen.findByText('Sender Sam')).closest('tr');
    const tag = within(row).getByText('Rejected');
    expect(tag.closest('.ant-tag')).toHaveClass('ant-tag-orange');
    expect(within(row).getByText(/Rejected at/)).toBeInTheDocument();
    expect(within(row).queryByText('Resolve')).toBeNull();

    // the filter offers Rejected and sends it as the status
    await user.click(document.querySelector('.ant-tabs-tabpane-active .ant-select-selector'));
    await user.click(await screen.findByTitle('Rejected'));
    await waitFor(() => {
      expect(adminService.getBottleTransfers).toHaveBeenCalledWith(expect.objectContaining({ status: 'rejected' }));
    });
  });

  it('shows declared, counted and resolved for each unit line', async () => {
    mockTransfers({
      items: [transfer({
        status: 'resolved',
        lines: [
          { kind: 'full', product_id: 2, product_name: '19 litrlik suv', returnable: true, asked: true, declared: 9, confirmed: 6, resolved: null, empties: { asked: true, declared: 4, confirmed: 3, resolved: null } },
          { kind: 'product', product_id: 3, product_name: '10 Litr suv', returnable: false, asked: true, declared: 6, confirmed: 5, resolved: 4 },
        ],
        units: [{ product_id: 3, product_name: '10 Litr suv', declared: 6, confirmed: 5, resolved: 4 }],
      })],
    });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));
    const row = (await screen.findByText('Sender Sam')).closest('tr');
    expect(within(row).getByText('10 Litr suv: declared 6, counted 5, resolved 4')).toBeInTheDocument();
  });

  it('sends the 10 L line with Resolve', async () => {
    mockTransfers({
      disputedTotal: 1,
      items: [transfer({
        status: 'disputed',
        lines: [
          { kind: 'full', product_id: 2, product_name: '19 litrlik suv', returnable: true, asked: true, declared: 9, confirmed: 6, resolved: null, empties: { asked: true, declared: 4, confirmed: 3, resolved: null } },
          { kind: 'product', product_id: 3, product_name: '10 Litr suv', returnable: false, asked: true, declared: 6, confirmed: 5, resolved: null },
        ],
        units: [{ product_id: 3, product_name: '10 Litr suv', declared: 6, confirmed: 5, resolved: null }],
      })],
    });
    adminService.resolveBottleTransferDispute.mockResolvedValue({ success: true });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));
    await screen.findByText('Sender Sam');
    await user.click(within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Resolve'));

    const modal = activeModal();
    await user.type(within(fieldOf(modal, 'Resolved 19 litrlik suv (full)')).getByRole('spinbutton'), '5');
    await user.type(within(fieldOf(modal, 'Resolved 19 litrlik suv (empties)')).getByRole('spinbutton'), '2');
    await user.type(within(fieldOf(modal, 'Resolved 10 Litr suv')).getByRole('spinbutton'), '4');
    await user.type(within(fieldOf(modal, 'Resolution Notes')).getByRole('textbox'), 'counted twice');
    await user.click(within(modal).getByText('Resolve', { selector: '.ant-modal-footer span' }).closest('button'));

    await waitFor(() => expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledTimes(1));
    expect(adminService.resolveBottleTransferDispute).toHaveBeenCalledWith(7, {
      resolvedLines: [{ productId: 2, quantity: 5 }, { productId: 3, quantity: 4 }],
      resolvedEmpty: 2,
      resolutionNotes: 'counted twice',
    }, { handledErrorCodes: ['BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE'] });
  });

  it('says the receiver is co-driving, with the owner name, on the 409, and keeps the modal open', async () => {
    mockTransfers({ disputedTotal: 1, items: [transfer({ status: 'disputed' })] });
    adminService.resolveBottleTransferDispute.mockRejectedValue({
      response: {
        status: 409,
        data: {
          error_code: 'BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE',
          message: 'Driver already has an active membership',
          details: { session_id: 31, owner_user_id: 5, owner_name: 'Olim Owner' },
        },
      },
    });
    const user = userEvent.setup();
    render(<BottleTracking />, { wrapper: createWrapper() });
    await user.click(tabLabel('Transfers'));
    await screen.findByText('Sender Sam');
    await user.click(within(document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody')).getByText('Resolve'));
    const modal = activeModal();
    await user.type(within(fieldOf(modal, 'Resolved 19 litrlik suv (full)')).getByRole('spinbutton'), '5');
    await user.type(within(fieldOf(modal, 'Resolved 19 litrlik suv (empties)')).getByRole('spinbutton'), '2');
    await user.type(within(fieldOf(modal, 'Resolution Notes')).getByRole('textbox'), 'x');
    await user.click(within(modal).getByText('Resolve', { selector: '.ant-modal-footer span' }).closest('button'));

    expect(await screen.findByText("This driver is on Olim Owner's trip right now. Resolve this transfer after that trip ends.")).toBeInTheDocument();
    expect(activeModal()).toBe(modal);
  });
});
