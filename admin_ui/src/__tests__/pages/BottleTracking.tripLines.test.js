import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

import BottleTracking from '../../pages/BottleTracking';
import adminService from '../../services/adminService';

// Spy map derived from the real service so a renamed call site cannot keep resolving to a stale hand-listed spy.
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

// The recorded backend answers (written by the Task 13 fixture test), not hand-built payloads.
// Resolved from this file, so the suite reads the same fixtures whatever directory vitest is started from.
const FIXTURES = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../../tests/fixtures/trip_lines');
// eslint-disable-next-line security/detect-non-literal-fs-filename
const fixture = (name) => JSON.parse(fs.readFileSync(path.join(FIXTURES, `${name}.json`), 'utf8')).response;

const createWrapper = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => (
    <MemoryRouter><QueryClientProvider client={queryClient}>{children}</QueryClientProvider></MemoryRouter>
  );
};

const tabLabel = (name) => screen.getByRole('tab', { name: new RegExp(name) });
const activeBody = () => document.querySelector('.ant-tabs-tabpane-active .ant-table-tbody');
const headRows = () => [...document.querySelectorAll('.ant-tabs-tabpane-active thead tr')];
const texts = (row) => [...row.querySelectorAll('th')].map((th) => th.textContent);
const dataRows = () => [...activeBody().querySelectorAll('tr.ant-table-row')];
// Leaf columns in order as {group, label}: a first-row th with colSpan N owns the next N second-row ths.
const leaves = () => {
  const [first, second] = headRows();
  const sub = texts(second);
  let at = 0;
  return [...first.querySelectorAll('th')].flatMap((th) => {
    const span = th.colSpan || 1;
    if (th.rowSpan > 1 || span === 1) return [{ group: null, label: th.textContent }];
    const out = sub.slice(at, at + span).map((label) => ({ group: th.textContent, label }));
    at += span;
    return out;
  });
};
const cellOf = (row, group, label) => {
  const i = leaves().findIndex((l) => l.group === group && l.label === label);
  expect(i).toBeGreaterThan(-1);
  return row.querySelectorAll('td')[i].textContent;
};
const activeModal = () => [...document.querySelectorAll('.ant-modal-wrap')].filter((m) => m.style.display !== 'none').pop();
const fieldOf = (modal, label) => [...modal.querySelectorAll('.ant-form-item')]
  .find((el) => el.querySelector('label')?.textContent?.includes(label));

const NINETEEN = '19 litrlik suv';
const TEN = '10 Litr suv';

// Row order of admin_sessions_page: 0 open (19 L + 10 L), 1 closed 19 L only (discrepancy 2), 2 closed 10 L only,
// 3 closed 19 L only (discrepancy 31), 4 closed 19 L + 10 L.
const openTripsTab = async (user, items = fixture('admin_sessions_page').items) => {
  adminService.getBottleSessions.mockResolvedValue({ data: { items, total: items.length } });
  render(<BottleTracking />, { wrapper: createWrapper() });
  await user.click(tabLabel('Driver trips'));
  await waitFor(() => expect(dataRows()).toHaveLength(items.length));
};

beforeEach(() => {
  vi.clearAllMocks();
  adminService.getBottleDashboard.mockResolvedValue({ data: {} });
  adminService.getBottleBalances.mockResolvedValue({ data: { items: [], total: 0 } });
  adminService.getBottleLedger.mockResolvedValue({ data: { items: [], total: 0 } });
  adminService.getBottleFines.mockResolvedValue({ data: { items: [], total: 0 } });
  adminService.getBottleTransfers.mockResolvedValue({ data: { items: [], total: 0 } });
});

describe('Driver trips table', () => {
  it('groups the columns under each product with the short sub-headers', async () => {
    const user = userEvent.setup();
    await openTripsTab(user);

    const [groups, subs] = headRows();
    expect(texts(groups)).toEqual(
      expect.arrayContaining([NINETEEN, TEN]),
    );
    // the returnable product's group first, then the one-way product's
    expect(texts(groups).indexOf(NINETEEN)).toBeLessThan(texts(groups).indexOf(TEN));
    expect(texts(subs)).toEqual([
      'Loaded', 'Delivered', 'On board', 'Empties', 'Returned', 'Diff',
      'Loaded', 'Delivered', 'On board', 'Returned', 'Diff',
    ]);
    // Free and Empties collected live in Trip Detail only; the combined On Truck and the Empties group are gone
    const all = [...texts(groups), ...texts(subs)];
    ['Free', 'Empties collected', 'On Truck', 'Empties returned', 'Empties discrepancy'].forEach((gone) => {
      expect(all).not.toContain(gone);
    });

    const [open, swap, tenOnly, , both] = dataRows();
    expect(cellOf(open, NINETEEN, 'Loaded')).toBe('20');
    expect(cellOf(open, NINETEEN, 'On board')).toBe('20');
    expect(cellOf(open, NINETEEN, 'Empties')).toBe('4');
    expect(cellOf(open, NINETEEN, 'Returned')).toBe('—');
    expect(cellOf(open, TEN, 'Loaded')).toBe('9');
    expect(cellOf(open, TEN, 'On board')).toBe('9');
    // the 19 L Returned and Diff are the combined full + empty figures
    expect(cellOf(swap, NINETEEN, 'Returned')).toBe('13');
    expect(cellOf(swap, NINETEEN, 'Diff')).toBe('2');
    expect(cellOf(swap, NINETEEN, 'Empties')).toBe('5');
    expect(cellOf(tenOnly, TEN, 'Returned')).toBe('6');
    expect(cellOf(tenOnly, TEN, 'Diff')).toBe('✓ 0');
    expect(cellOf(both, NINETEEN, 'Returned')).toBe('55');
    expect(cellOf(both, TEN, 'Returned')).toBe('11');
    expect(cellOf(both, TEN, 'Diff')).toBe('1');
  });

  it('shows a dash in a group the trip does not carry', async () => {
    const user = userEvent.setup();
    await openTripsTab(user);
    const [, swap, tenOnly] = dataRows();
    ['Loaded', 'Delivered', 'On board', 'Returned', 'Diff'].forEach((label) => {
      expect(cellOf(swap, TEN, label)).toBe('—');
    });
    ['Loaded', 'Delivered', 'On board', 'Empties', 'Returned', 'Diff'].forEach((label) => {
      expect(cellOf(tenOnly, NINETEEN, label)).toBe('—');
    });
  });

  it('explains the 19 L Returned header as full + empty', async () => {
    const user = userEvent.setup();
    await openTripsTab(user);
    const returned = [...headRows()[1].querySelectorAll('th')].find((th) => th.textContent === 'Returned');
    await user.hover(returned.firstElementChild || returned);
    expect(await screen.findByText('full + empty')).toBeInTheDocument();
  });

  // After the office turned the only returnable product off, the trip's returnable line has no product id and the
  // backend names it generically (admin_sessions_page_no_returnable_product). It keeps its group, by that name.
  it('keeps a returnable line no single product names, grouped by its name', async () => {
    const user = userEvent.setup();
    const { items } = fixture('admin_sessions_page_no_returnable_product');
    await openTripsTab(user, items);

    const GENERIC = 'Water in returnable bottles';
    expect(texts(headRows()[0])).toEqual(expect.arrayContaining([GENERIC, TEN]));
    expect(texts(headRows()[0]).indexOf(GENERIC)).toBeLessThan(texts(headRows()[0]).indexOf(TEN));
    expect(texts(headRows()[1])).toEqual([
      'Loaded', 'Delivered', 'On board', 'Empties', 'Returned', 'Diff',
      'Loaded', 'Delivered', 'On board', 'Returned', 'Diff',
    ]);
    const [closed] = dataRows();
    expect(cellOf(closed, GENERIC, 'Loaded')).toBe('10');
    expect(cellOf(closed, GENERIC, 'Empties')).toBe('5');
    expect(cellOf(closed, GENERIC, 'Returned')).toBe('15');
    expect(cellOf(closed, GENERIC, 'Diff')).toBe('✓ 0');
    expect(cellOf(closed, TEN, 'Returned')).toBe('6');
  });

  it('marks a trip red from has_discrepancy alone', async () => {
    const user = userEvent.setup();
    await openTripsTab(user);
    const [open, swap, tenOnly, other, both] = dataRows();
    expect(swap).toHaveClass('ant-table-row-danger');
    expect(other).toHaveClass('ant-table-row-danger');
    expect(both).toHaveClass('ant-table-row-danger');
    expect(open).not.toHaveClass('ant-table-row-danger');
    expect(tenOnly).not.toHaveClass('ant-table-row-danger');
  });
});

describe('Trip drawer', () => {
  const openDrawer = async (user, detail, rowIndex = 0) => {
    adminService.getBottleSession.mockResolvedValue({ data: detail });
    await openTripsTab(user);
    await user.click(within(dataRows()[rowIndex]).getByText('Detail'));
    return waitFor(() => {
      const d = document.querySelector('.ant-drawer-content');
      expect(within(d).getByText('Trip Detail')).toBeInTheDocument();
      expect(within(d).getByText(NINETEEN, { selector: '.ant-descriptions-title' })).toBeInTheDocument();
      return d;
    });
  };
  const block = (drawer, title) => within(drawer).getByText(title, { selector: '.ant-descriptions-title' })
    .closest('.ant-descriptions');
  const figure = (el, label) => within(el).getByText(label).closest('th').nextElementSibling.textContent;

  // The admin detail route's own answer for an open trip that sent 5 x 19 L, 2 x 10 L and 3 empties, counted as 4 of
  // 19 L (admin_session_open_mixed), not a staff-route answer with hand-added members and transfers.
  it('draws the empties inside the 18.9 L block and names the full and empty lines by product in the transfers', async () => {
    const user = userEvent.setup();
    const drawer = await openDrawer(user, fixture('admin_session_open_mixed'));

    const nineteen = block(drawer, NINETEEN);
    expect(figure(nineteen, 'Loaded')).toBe('10');
    expect(figure(nineteen, 'Delivered')).toBe('0');
    expect(figure(nineteen, 'Sent')).toBe('5');
    expect(figure(nineteen, 'Received')).toBe('0');
    expect(figure(nineteen, 'On board')).toBe('5');
    expect(figure(nineteen, 'Free')).toBe('5');
    expect(figure(nineteen, 'Empties')).toBe('collected 18 · on board 15');
    expect(figure(nineteen, 'Returned (full + empty)')).toBe('—');
    expect(figure(nineteen, 'Diff')).toBe('—');
    // no separate Empties block, and no combined tag
    expect(within(drawer).queryByText('Empties', { selector: '.ant-descriptions-title' })).toBeNull();

    const ten = block(drawer, TEN);
    expect(figure(ten, 'Loaded')).toBe('8');
    expect(figure(ten, 'On board')).toBe('6');
    expect(figure(ten, 'Sent')).toBe('2');
    expect(figure(ten, 'Received')).toBe('0');
    expect(figure(ten, 'Returned')).toBe('—');
    expect(within(ten).queryByText('Empties')).toBeNull();
    expect(within(ten).queryByText('Returned (full + empty)')).toBeNull();

    expect(within(drawer).getByText('19 litrlik suv (full): Sent 5 · Received 4')).toBeInTheDocument();
    expect(within(drawer).getByText('19 litrlik suv (empties): Sent 3 · Received 3')).toBeInTheDocument();
    expect(within(drawer).getByText('10 Litr suv: Sent 2 · Received 2')).toBeInTheDocument();
    expect(within(drawer).queryByText(/Full bottles/)).toBeNull();
  });

  // Spec 2026-11-25 §16.4 Trip Detail: one block per product; the 18.9 L block reads Loaded · Delivered · Sent ·
  // Received, On board · Free, Empties, Returned (full + empty) · Diff; the 10 L block reads Loaded · Delivered,
  // On board · Free, Returned · Diff (its Sent / Received only when the line moved between drivers).
  it('draws the blocks as the spec mock-up, the combined returned figure and the difference of a closed trip', async () => {
    const user = userEvent.setup();
    const drawer = await openDrawer(user, fixture('session_closed_mixed'), 4);
    const labels = (el) => [...el.querySelectorAll('th.ant-descriptions-item-label')].map((th) => th.textContent);
    const nineteen = block(drawer, NINETEEN);
    expect(labels(nineteen)).toEqual([
      'Loaded', 'Delivered', 'Sent', 'Received', 'On board', 'Free', 'Empties', 'Returned (full + empty)', 'Diff',
    ]);
    expect(figure(nineteen, 'Returned (full + empty)')).toBe('55');
    expect(figure(nineteen, 'Diff')).toBe('3');
    expect(figure(nineteen, 'Empties')).toBe('collected 18 · on board 18');
    const ten = block(drawer, TEN);
    expect(labels(ten)).toEqual(['Loaded', 'Delivered', 'On board', 'Free', 'Returned', 'Diff']);
    expect(figure(ten, 'Returned')).toBe('11');
    expect(figure(ten, 'Diff')).toBe('1');
  });
});

describe('Force close trip', () => {
  const openForceClose = async (user, items, rowIndex = 0) => {
    adminService.forceCloseBottleSession.mockResolvedValue({ success: true });
    await openTripsTab(user, items);
    await user.click(within(dataRows()[rowIndex]).getByText('Force Close'));
    return activeModal();
  };
  const submit = (user, modal) => user.click(
    within(modal).getByText('Force Close', { selector: '.ant-modal-footer span' }).closest('button'),
  );
  const enter = async (user, modal, label, value) => {
    const input = within(fieldOf(modal, label)).getByRole('spinbutton');
    await user.clear(input);
    await user.type(input, value);
  };

  it('force-closes asked lines only, with one box each', async () => {
    const user = userEvent.setup();
    const modal = await openForceClose(user, fixture('admin_sessions_page').items);

    expect(within(modal).getByText('Force close trip', { selector: '.ant-modal-title' })).toBeInTheDocument();
    expect(modal.querySelector('p').textContent).toContain('19 litrlik suv 20 · 10 Litr suv 9');
    // one number per asked line, no separate empties box
    expect(modal.querySelectorAll('.ant-form-item input[role="spinbutton"]')).toHaveLength(2);
    expect(fieldOf(modal, 'Empties returned')).toBeUndefined();
    await enter(user, modal, '19 litrlik suv returned (full + empty)', '27');
    await enter(user, modal, '10 Litr suv returned', '7');
    await user.type(within(fieldOf(modal, 'Reason')).getByRole('textbox'), 'driver left');
    await submit(user, modal);

    await waitFor(() => expect(adminService.forceCloseBottleSession).toHaveBeenCalledTimes(1));
    const [id, body] = adminService.forceCloseBottleSession.mock.calls[0];
    expect(id).toBe(1);
    expect(body).toEqual({
      reason: 'driver left',
      lines: [{ product_id: 2, quantity: 27 }, { product_id: 3, quantity: 7 }],
    });
  });

  it('asks no 19 L box on a delivered-only trip', async () => {
    const user = userEvent.setup();
    const modal = await openForceClose(user, [fixture('session_open_delivered_only')]);

    expect(fieldOf(modal, NINETEEN)).toBeUndefined();
    await enter(user, modal, '10 Litr suv returned', '4');
    await user.type(within(fieldOf(modal, 'Reason')).getByRole('textbox'), 'broke down');
    await submit(user, modal);

    await waitFor(() => expect(adminService.forceCloseBottleSession).toHaveBeenCalledTimes(1));
    expect(adminService.forceCloseBottleSession.mock.calls[0][1]).toEqual({
      reason: 'broke down',
      lines: [{ product_id: 3, quantity: 4 }],
    });
  });

  it('asks only the one-way box for a 10 L-only trip', async () => {
    const user = userEvent.setup();
    const modal = await openForceClose(user, fixture('admin_sessions_page_ten_litre_only').items);

    expect(modal.querySelector('p').textContent).toContain('10 Litr suv 12');
    expect(fieldOf(modal, NINETEEN)).toBeUndefined();
    await enter(user, modal, '10 Litr suv returned', '4');
    await user.type(within(fieldOf(modal, 'Reason')).getByRole('textbox'), 'broke down');
    await submit(user, modal);

    await waitFor(() => expect(adminService.forceCloseBottleSession).toHaveBeenCalledTimes(1));
    expect(adminService.forceCloseBottleSession.mock.calls[0][1]).toEqual({
      reason: 'broke down',
      lines: [{ product_id: 3, quantity: 4 }],
    });
  });
});
