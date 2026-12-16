/**
 * The Orders page and accessories (spec 2026-11-18 §6.4, §6.5, §6.14, §6.23):
 *   - Create Order asks the payment menu again with the basket (`items`) on every line change and shows the menu the
 *     backend publishes, filtering nothing; a basket-caused empty menu says so;
 *   - Update Status → Delivered refused with STOCK_NOT_ON_BOARD shows its seeded copy for `details.reason` (a uz admin
 *     reads uz for every reason, never the backend's English), and "Mark delivered
 *     anyway" only when the refusal's `details.can_override` is true (the page never reads the role); the override
 *     re-sends the same PUT with `override_missing_units: true`; its own refusals (STOCK_OVERRIDE_FORBIDDEN, the
 *     `self_record` block) are worded from the seeded van-stock copy;
 *   - the edit previews word the accessory reasons (`code: names`) from seeded copy, with the remedy beside its reason.
 *
 * Driven through the page an admin uses, down to the HTTP call: only the axios instance (services/api) is mocked, so
 * each assertion reads the URL, params, body and request config the backend receives.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Modal, message } from 'antd';

import Orders from '../../pages/Orders';
import api from '../../services/api';
import { useAuthStore } from '../../stores/authStore';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
// The page's English fallbacks, except `staff:` keys, which read the van-stock seed's rows in `copy.lang`
// (scripts/seed_ui_van_stock_translations.py; English unless a test switches it): a refusal worded from seeded copy
// shows that copy, never the backend's sentence. Plus i18next's `{{token}}` interpolation. The `ui.*` keys in
// UI_KEYS read their seeded rows through a real i18next instance (src/testing/seededUiCatalog.js).
const copy = vi.hoisted(() => ({ lang: 'en' }));
vi.mock('react-i18next', async () => {
  const { loadStaffCatalog, staffT } = await import('../../testing/seededStaffCatalog');
  const { loadUiCatalog, uiT } = await import('../../testing/seededUiCatalog');
  const staff = staffT(loadStaffCatalog(), () => copy.lang);
  const uiCatalog = loadUiCatalog(['ui.orders.load_customer_context_failed']);
  const ui = uiT(uiCatalog, () => copy.lang);
  const t = (key, ...rest) => (key in uiCatalog.en ? ui(key, ...rest) : staff(key, ...rest));
  return { useTranslation: () => ({ t }) };
});
vi.mock('antd', async () => {
  const actual = await vi.importActual('antd');
  return {
    ...actual,
    // Row actions as plain buttons: the pattern every Orders page test uses.
    Dropdown: ({ menu, children }) => (
      <div>
        {children}
        {menu?.items
          ?.filter((item) => item && item.type !== 'divider' && item.onClick)
          .map((item) => (
            <button key={item.key} onClick={item.onClick} type="button" disabled={item.disabled}>
              {typeof item.label === 'string' ? item.label : item.key}
            </button>
          ))}
      </div>
    ),
    message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() },
  };
});

vi.setConfig({ testTimeout: 20000 });

const PUMP = { id: 5, name: "Qo'l nasosi", price: 30000 };
const WATER = { id: 3, name: 'Water 19L', price: 20000 };
const CUSTOMER = { id: 77, first_name: 'Ali', last_name: 'Buyer', phone: '+998901234500' };
const ADDRESS = { id: 9, title: 'Home', full_address: 'Chilonzor 5', is_default: true };

const CASH = { method: 'cash', name: 'Cash', is_default: false };
const CLICK = { method: 'click', name: 'Click', is_default: true };
// GET /admin/users/<id>/payment-methods, StaffService.get_client_payment_methods: the menu for the basket in `items`.
const menu = (methods, basketRestricted) => ({
  data: {
    success: true,
    data: {
      customer_id: 77,
      available_methods: methods,
      payment_restrictions: { cod_restricted: false },
      has_business_account: false,
      basket_restricted: basketRestricted,
    },
  },
});

const STATUSES = [
  { value: 'out_for_delivery', label: 'Out for delivery' },
  { value: 'delivered', label: 'Delivered' },
  { value: 'cancelled', label: 'Cancelled' },
];
const TRANSITIONS = { out_for_delivery: ['delivered', 'cancelled'], delivered: [], cancelled: [] };

const ROW = {
  id: 321,
  order_number: 'ORD-321',
  user_id: 77,
  status: 'out_for_delivery',
  payment_method: 'click',
  payment_status: 'pending',
  total_amount: 30000,
  customer_name: 'Ali Buyer',
  customer_phone: '+998901234500',
  created_at: '2026-11-20T10:00:00+00:00',
  items_summary: [],
  items_count: 1,
};
const DETAIL = {
  ...ROW,
  is_editable: true,
  is_payment_method_editable: true,
  allowed_target_methods: ['cash', 'card'],
  items: [{ id: 501, product_id: WATER.id, product_name: WATER.name, quantity: 2, unit_price: 20000, total_price: 40000 }],
  payment_timeline: { timeline: [] },
  marking_code_summary: { events: {}, codes_by_order_item: {} },
};

const quote = (items) => ({
  data: {
    success: true,
    data: {
      items: items.map((line) => ({
        product_id: line.product_id,
        product_name: line.product_id === PUMP.id ? PUMP.name : WATER.name,
        quantity: line.quantity,
        unit_price: 30000,
        discount_amount: 0,
        courtesy_quantity: null,
        courtesy_unit_price: null,
        regular_quantity: line.quantity,
        total_price: 30000 * line.quantity,
        is_contract_price: false,
        upcoming_price: null,
      })),
      payment_method: 'cash',
      subtotal: 30000,
      delivery_fee: 0,
      discount_amount: 0,
      tier_discount: 0,
      total_amount: 30000,
      price_courtesy: null,
      courtesy_status: null,
    },
  },
});

// The backend, by URL. `methodsFor(items)` answers the payment menu for the `items` query (undefined: no basket yet).
const renderPage = ({
  methodsFor = () => menu([CLICK, CASH], false), preview = null, applied = null, history = [],
} = {}) => {
  api.get.mockImplementation(async (url, config) => {
    if (url === '/orders/statuses') return { data: { data: { statuses: STATUSES, transitions: TRANSITIONS, reason_required_statuses: ['cancelled'] } } };
    if (url === '/admin/orders') return { data: { success: true, data: { items: [ROW] }, meta: { total: 1 } } };
    if (url === `/admin/orders/${ROW.id}`) return { data: { success: true, data: { order: DETAIL } } };
    if (url === `/admin/orders/${ROW.id}/edit-history`) return { data: { success: true, data: { entries: history } } };
    if (url === '/admin/users') return { data: { success: true, data: { items: [CUSTOMER] }, meta: { has_next: false } } };
    if (url === `/admin/users/${CUSTOMER.id}`) return { data: { success: true, data: { user: CUSTOMER } } };
    if (url === `/admin/users/${CUSTOMER.id}/addresses`) return { data: { success: true, data: { addresses: [ADDRESS] } } };
    if (url === `/admin/users/${CUSTOMER.id}/payment-methods`) return methodsFor(config?.params?.items);
    if (url === '/admin/products') return { data: { success: true, data: { items: [WATER, PUMP] } } };
    throw new Error(`unexpected GET ${url}`);
  });
  api.post.mockImplementation(async (url, body) => {
    if (url === '/admin/orders/quote') return quote(body.items);
    if (url === `/admin/orders/${ROW.id}/edit-preview` || url === `/admin/orders/${ROW.id}/payment-method/preview`) {
      return { data: { success: true, data: preview } };
    }
    if (url === `/admin/orders/${ROW.id}/edit`) return { data: { success: true, data: applied } };
    throw new Error(`unexpected POST ${url}`);
  });
  api.put.mockResolvedValue({ data: { success: true, message: 'Order status updated', data: {} } });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}><Orders /></QueryClientProvider>);
};

const dialogWithText = async (text) => (await screen.findByText(text)).closest('[role="dialog"]');
const openSelect = (root) => fireEvent.mouseDown(root.querySelector('.ant-select-selector'));
const visibleOptions = () => [...document.querySelectorAll('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option')];

beforeEach(() => {
  vi.clearAllMocks();
  copy.lang = 'en';
  useAuthStore.setState({ user: { role: 'admin' }, permissions: {} });
});

// Modal.warning (the apply's warnings) portals outside Testing Library's root: an undismissed one would leak.
afterEach(() => {
  Modal.destroyAll();
});

// The override's confirmation (spec §6.14: it books found units, opens a case and alerts the office), then its OK.
const CONFIRM = 'Mark this order delivered anyway? The missing units are recorded as found, a case is opened for the delivery without recorded units, and the office is alerted.';
const confirmOverride = async () => {
  const popover = (await screen.findByText(CONFIRM)).closest('.ant-popover');
  fireEvent.click(within(popover).getByRole('button', { name: 'Yes, mark delivered' }));
};

describe('Create Order: the payment menu sees the basket (§6.4)', () => {
  const menuCalls = () => api.get.mock.calls.filter(([url]) => url === `/admin/users/${CUSTOMER.id}/payment-methods`);

  const openWithCustomer = async () => {
    fireEvent.click((await screen.findAllByRole('button', { name: /create order/i }))[0]);
    const dialog = await screen.findByRole('dialog', { name: 'Create Order' });
    const customer = within(dialog).getByText('Search customer by name or phone').closest('.ant-select');
    openSelect(customer);
    fireEvent.change(customer.querySelector('input'), { target: { value: 'Ali' } });
    fireEvent.click(await screen.findByTitle('Ali Buyer - +998901234500'));
    // The address, as an admin picks it before the lines. The menu is asked only once it is chosen.
    openSelect((await within(dialog).findByText('Select an address')).closest('.ant-select'));
    fireEvent.click(await screen.findByText('Home: Chilonzor 5 (Default)'));
    await waitFor(() => expect(menuCalls().length).toBeGreaterThan(0));
    // The menu is asked at the address; lines are picked once it has answered (the method select stops loading).
    await waitFor(() => expect(within(dialog).getByText('Payment Method').closest('.ant-form-item').querySelector('.ant-select-arrow-loading')).toBeNull());
    return dialog;
  };

  const pickProduct = async (dialog, name) => {
    openSelect(within(dialog).getByText('Select product').closest('.ant-select'));
    // eslint-disable-next-line security/detect-non-literal-regexp
    fireEvent.click(await screen.findByText(new RegExp(`^${name} - `)));
  };

  const paymentSelect = (dialog) => within(dialog).getByText('Payment Method').closest('.ant-form-item').querySelector('.ant-select');

  it('asks again with items on a line change and shows only what the backend publishes', async () => {
    renderPage({ methodsFor: (items) => (items === `${PUMP.id}:1` ? menu([CASH], true) : menu([CLICK, CASH], false)) });
    const dialog = await openWithCustomer();
    // No complete line yet: the menu is asked at the address with no basket.
    expect(menuCalls()[0]).toEqual([`/admin/users/${CUSTOMER.id}/payment-methods`, { params: { delivery_address_id: ADDRESS.id } }]);

    await pickProduct(dialog, PUMP.name);

    await waitFor(() => expect(menuCalls().at(-1)).toEqual([
      `/admin/users/${CUSTOMER.id}/payment-methods`, { params: { delivery_address_id: ADDRESS.id, items: `${PUMP.id}:1` } },
    ]));
    await waitFor(() => expect(within(paymentSelect(dialog)).getByText('Cash')).toBeInTheDocument());
    openSelect(paymentSelect(dialog));
    await waitFor(() => expect(visibleOptions().map((option) => option.textContent)).toEqual(['Cash']));
    expect(within(dialog).queryByText(/No payment method fits/)).toBeNull();
  });

  // O21g (owner-decisions batch 2026-12-04): a failed menu read is said once. The API interceptor toasts the failed
  // request; the page adds no toast of its own (it used to, again on every line change) and keeps an inline Alert
  // under the method field while the read fails.
  it('a failed menu read shows an inline Alert and no page toast, also after a line change', async () => {
    const failure = () => Promise.reject(Object.assign(new Error('Request failed with status code 500'), {
      response: { status: 500, data: { success: false, message: 'Internal error' } },
    }));
    // In uz: the seeded row, not the call site's English fallback.
    copy.lang = 'uz';
    renderPage({ methodsFor: failure });
    const dialog = await openWithCustomer();
    const methodItem = within(dialog).getByText('Payment Method').closest('.ant-form-item');
    const alertText = "Mijozning to'lov usullarini yuklab bo'lmadi";

    await waitFor(() => expect(methodItem.nextElementSibling?.textContent).toBe(alertText));
    expect(methodItem.nextElementSibling.getAttribute('role')).toBe('alert');
    const callsBefore = menuCalls().length;

    await pickProduct(dialog, PUMP.name);

    await waitFor(() => expect(menuCalls().length).toBeGreaterThan(callsBefore));
    await waitFor(() => expect(methodItem.nextElementSibling?.textContent).toBe(alertText));
    expect(message.error).not.toHaveBeenCalled();
  });

  it('a basket-caused empty menu shows its copy', async () => {
    renderPage({ methodsFor: (items) => (items ? menu([], true) : menu([CLICK, CASH], false)) });
    const dialog = await openWithCustomer();
    expect(within(dialog).queryByText(/No payment method fits/)).toBeNull();

    await pickProduct(dialog, PUMP.name);

    expect(await within(dialog).findByText(
      'No payment method fits all of these items together. Change the items to go on.',
    )).toBeInTheDocument();
  });
});

describe('Update Status → Delivered refused for missing units (§6.14)', () => {
  const HANDLED = {
    handledErrorCodes: [
      'ORDER_AWAITING_NEW_DATE', 'ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE', 'ADMIN_REASON_REQUIRED', 'ADMIN_REASON_TOO_LONG',
      'STOCK_NOT_ON_BOARD', 'STOCK_OVERRIDE_FORBIDDEN', 'STOCK_ACTION_BLOCKED',
    ],
  };
  // The backend's English sentence, and the seeded copy the page shows instead (`van_stock_not_on_board_short` with
  // one `van_stock_on_board_line` per product the van lacks).
  const SENTENCE = 'The van does not hold the units this order needs';
  const SHORT_MESSAGE = "The van does not hold the units this order needs: 1 × Qo'l nasosi needed, 0 on the van";
  // PUT /admin/orders/<id>/status, a ConflictError/ForbiddenError in the route's envelope (`data.error_code`, details).
  const refusal = (status, sentence, errorCode, details) => Object.assign(new Error(`Request failed with status code ${status}`), {
    response: { status, data: { success: false, message: sentence, data: { error_code: errorCode, details } } },
  });
  const notOnBoard = (canOverride) => refusal(409, SENTENCE, 'STOCK_NOT_ON_BOARD', {
    reason: 'short', lines: [{ product_id: PUMP.id, product_name: PUMP.name, needed: 1, on_board: 0 }], can_override: canOverride,
  });
  const sentBody = (call) => JSON.parse(JSON.stringify(api.put.mock.calls[call][1]));

  const markDelivered = async () => {
    const action = await screen.findByRole('button', { name: 'Update Status' });
    await waitFor(() => expect(action).toBeEnabled());
    fireEvent.click(action);
    const modal = await dialogWithText('Update Order Status - ORD-321');
    openSelect(modal);
    const option = () => document.querySelector('.ant-select-dropdown .ant-select-item-option[title="Delivered"]');
    await waitFor(() => expect(option()).toBeTruthy());
    fireEvent.click(option());
    fireEvent.click(within(modal).getByRole('button', { name: 'Update Status' }));
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    return modal;
  };

  it.each(['admin', 'manager'])(
    'with can_override true (role %s) shows the seeded copy and "Mark delivered anyway", which re-sends with override_missing_units',
    async (role) => {
      useAuthStore.setState({ user: { role } });
      renderPage();
      api.put.mockRejectedValueOnce(notOnBoard(true));
      const modal = await markDelivered();

      expect(await within(modal).findByText(SHORT_MESSAGE)).toBeInTheDocument();
      expect(api.put.mock.calls[0][0]).toBe('/admin/orders/321/status');
      expect(sentBody(0)).toStrictEqual({ status: 'delivered', notes: '' });
      expect(api.put.mock.calls[0][2]).toStrictEqual(HANDLED);
      // The refusal is said once, in the dialog: no toast.
      expect(message.error).not.toHaveBeenCalled();

      fireEvent.click(within(modal).getByRole('button', { name: 'Mark delivered anyway' }));
      // Nothing is sent until the admin confirms what the override books.
      expect(await screen.findByText(CONFIRM)).toBeInTheDocument();
      expect(api.put).toHaveBeenCalledTimes(1);
      await confirmOverride();

      await waitFor(() => expect(api.put).toHaveBeenCalledTimes(2));
      expect(api.put.mock.calls[1][0]).toBe('/admin/orders/321/status');
      expect(sentBody(1)).toStrictEqual({ status: 'delivered', notes: '', override_missing_units: true });
      expect(api.put.mock.calls[1][2]).toStrictEqual(HANDLED);
      expect(message.success).toHaveBeenCalledWith('Order status updated successfully');
    },
  );

  it.each(['admin', 'manager'])('with can_override false shows no button, even for role %s', async (role) => {
    useAuthStore.setState({ user: { role } });
    renderPage();
    api.put.mockRejectedValueOnce(notOnBoard(false));
    const modal = await markDelivered();

    expect(await within(modal).findByText(SHORT_MESSAGE)).toBeInTheDocument();
    expect(within(modal).queryByRole('button', { name: 'Mark delivered anyway' })).toBeNull();
  });

  it.each([
    ['STOCK_OVERRIDE_FORBIDDEN', 403, null, 'Only an admin can mark this delivered without the units on record'],
    ['STOCK_ACTION_BLOCKED', 409, { block_code: 'self_record' }, 'You drive or ride in this van, so another office person must do this'],
  ])('the override refused with %s shows its seeded copy, not the backend sentence, and no button', async (code, status, details, copy) => {
    renderPage();
    api.put
      .mockRejectedValueOnce(notOnBoard(true))
      .mockRejectedValueOnce(refusal(status, 'backend english sentence', code, details));
    const modal = await markDelivered();
    fireEvent.click(await within(modal).findByRole('button', { name: 'Mark delivered anyway' }));
    await confirmOverride();

    expect(await within(modal).findByText(copy)).toBeInTheDocument();
    expect(within(modal).queryByText('backend english sentence')).toBeNull();
    expect(within(modal).queryByRole('button', { name: 'Mark delivered anyway' })).toBeNull();
    expect(sentBody(1)).toStrictEqual({ status: 'delivered', notes: '', override_missing_units: true });
    expect(message.error).not.toHaveBeenCalled();
  });

  it.each([
    ['short', "Mashinada bu buyurtmaga kerakli tovar yetarli emas: 1 ta Qo'l nasosi kerak, mashinada 0 ta"],
    ['no_driver', 'Avval haydovchi tayinlang'],
    ['no_trip', "Haydovchi ochiq reysda emas, shuning uchun bu tovarni yetkazadigan mashinasi yo'q"],
    ['trip_no_vehicle', "Haydovchining reysi mashinasiz ochilgan, shuning uchun bu tovarni yetkazadigan mashinasi yo'q"],
    ['trip_reopened', "Haydovchi qayta ochilgan eski reysda, shuning uchun bu tovarni yetkazadigan mashinasi yo'q"],
  ])('a uz admin reads reason %s in uz, never the English sentence', async (reason, uz) => {
    copy.lang = 'uz';
    renderPage();
    api.put.mockRejectedValueOnce(refusal(409, SENTENCE, 'STOCK_NOT_ON_BOARD', {
      reason,
      lines: reason === 'no_driver' ? [] : [{ product_id: PUMP.id, product_name: PUMP.name, needed: 1, on_board: 0 }],
      can_override: false,
    }));
    const modal = await markDelivered();

    expect(await within(modal).findByText(uz)).toBeInTheDocument();
    expect(within(modal).queryByText(SENTENCE, { exact: false })).toBeNull();
    expect(message.error).not.toHaveBeenCalled();
  });

  it('a refusal is dropped when the status changes, so an old Delivered can never be re-sent', async () => {
    renderPage();
    api.put.mockRejectedValueOnce(notOnBoard(true));
    const modal = await markDelivered();
    expect(await within(modal).findByText(SHORT_MESSAGE)).toBeInTheDocument();

    openSelect(modal);
    const cancelled = () => document.querySelector('.ant-select-dropdown .ant-select-item-option[title="Cancelled"]');
    await waitFor(() => expect(cancelled()).toBeTruthy());
    fireEvent.click(cancelled());

    await waitFor(() => expect(within(modal).queryByText(SHORT_MESSAGE)).toBeNull());
    expect(within(modal).queryByRole('button', { name: 'Mark delivered anyway' })).toBeNull();
    expect(api.put).toHaveBeenCalledTimes(1);
  });
});

describe('The edit previews word the accessory reasons (§6.5 W4/W5, §6.14, §6.20)', () => {
  const openDetail = async () => {
    fireEvent.click(await screen.findByRole('button', { name: 'View Details' }));
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(`/admin/orders/${ROW.id}`));
  };
  const items = (dialog) => [...dialog.querySelectorAll('li')].map((li) => li.textContent);

  it('Edit Items: each code-prefixed reason from its copy, the remedy beside its reason, other text as published', async () => {
    renderPage({
      preview: {
        blocking_reasons: [`cash_only_needs_cash_order: ${PUMP.name}`, 'accessory_after_delivery', `stock_unavailable: ${PUMP.name}`, 'edit_window_expired: order delivered 80.0h ago, window is 72h'],
        warnings: ['cash_only_needs_cash_order_remedy: add the accessory as a separate cash order', `van_short: ${PUMP.name}`],
        van_shortfall: [{ product_id: PUMP.id, product_name: PUMP.name, needed: 1, free: 0 }],
        totals_before: {},
        totals_after: {},
        item_changes: [],
        cascade_summary: {},
      },
    });
    await openDetail();
    fireEvent.click(await screen.findByRole('button', { name: /Edit Items/ }));
    const dialog = (await screen.findByText(/0 removes a line/i)).closest('[role="dialog"]');
    fireEvent.change(within(dialog).getByPlaceholderText(/customer asked for 2 extra bottles/i), { target: { value: 'adds a pump' } });
    fireEvent.click(within(dialog).getByRole('button', { name: /Preview impacts/i }));

    await within(dialog).findByText('This edit cannot proceed');
    expect(items(dialog)).toEqual([
      `These items are sold for cash only, and this order is not paid in cash: ${PUMP.name} — Sell them on a separate cash order.`,
      'Accessories cannot be changed or added after delivery.',
      `Not enough available to sell: ${PUMP.name}`,
      'edit_window_expired: order delivered 80.0h ago, window is 72h',
      // The remedy is shown beside its reason, so it is not repeated among the warnings.
      `The driver's van does not have enough free units: ${PUMP.name}`,
    ]);
    // The published `van_shortfall`, in the dispatch row's copy.
    expect(within(dialog).getByText(`🚚 Needs: 1 × ${PUMP.name} · free: 0`)).toBeInTheDocument();
  });

  it('Edit Items applied: the warnings modal words each warning and shows the published shortfall', async () => {
    const shortfall = [{ product_id: PUMP.id, product_name: PUMP.name, needed: 1, free: 0 }];
    renderPage({
      preview: {
        blocking_reasons: [], warnings: [`van_short: ${PUMP.name}`], van_shortfall: shortfall,
        totals_before: {}, totals_after: {}, item_changes: [], cascade_summary: {},
      },
      applied: {
        order_id: ROW.id, history_id: 9, cascade_summary: {}, warnings: [`van_short: ${PUMP.name}`], van_shortfall: shortfall,
      },
    });
    await openDetail();
    fireEvent.click(await screen.findByRole('button', { name: /Edit Items/ }));
    const dialog = (await screen.findByText(/0 removes a line/i)).closest('[role="dialog"]');
    fireEvent.change(within(dialog).getByPlaceholderText(/customer asked for 2 extra bottles/i), { target: { value: 'adds a pump' } });
    fireEvent.click(within(dialog).getByRole('button', { name: /Preview impacts/i }));
    fireEvent.click(await within(dialog).findByRole('button', { name: /Confirm and apply/i }));

    await waitFor(() => expect(api.post).toHaveBeenCalledWith(`/admin/orders/${ROW.id}/edit`, expect.anything()));
    await screen.findAllByText('Order updated with warnings');
    const modals = document.querySelectorAll('.ant-modal-confirm');
    expect(modals).toHaveLength(1);
    const modal = modals[0];
    expect(within(modal).getByText(`The driver's van does not have enough free units: ${PUMP.name}`)).toBeInTheDocument();
    expect(within(modal).getByText(`🚚 Needs: 1 × ${PUMP.name} · free: 0`)).toBeInTheDocument();
    expect(within(modal).queryByText(`van_short: ${PUMP.name}`)).toBeNull();
  });

  it('the edit history words its stored warnings', async () => {
    renderPage({
      history: [{
        id: 31,
        order_id: ROW.id,
        edited_at: '2026-11-20T10:00:00+00:00',
        edited_by_user_id: 1,
        reason: 'adds a pump',
        is_post_delivery: false,
        diff: {
          items_before: [], items_after: [], totals_before: {}, totals_after: {}, cascade_summary: {},
          warnings: [`van_short: ${PUMP.name}`, 'cash_only_needs_cash_order_remedy: add the accessory as a separate cash order'],
        },
      }],
    });
    await openDetail();
    const row = (await screen.findByText('adds a pump')).closest('tr');
    fireEvent.click(row.querySelector('.ant-table-row-expand-icon'));

    expect(await screen.findByText(`The driver's van does not have enough free units: ${PUMP.name}`)).toBeInTheDocument();
    expect(screen.getByText('Sell them on a separate cash order.')).toBeInTheDocument();
    expect(screen.queryByText(`van_short: ${PUMP.name}`)).toBeNull();
  });

  it('Change payment method: cash_only_items from its copy', async () => {
    renderPage({
      preview: {
        order_id: ROW.id, current_method: 'click', new_method: 'card', is_delivered: false,
        blocking_reasons: [`cash_only_items: ${PUMP.name}`], warnings: [],
      },
    });
    await openDetail();
    fireEvent.click(await screen.findByText('Change'));
    const dialog = (await screen.findByText(/Preview impacts/i)).closest('.ant-modal-content');
    openSelect(dialog);
    const option = () => document.querySelector('.ant-select-dropdown .ant-select-item-option[title="card"]');
    await waitFor(() => expect(option()).toBeTruthy());
    fireEvent.click(option());
    fireEvent.change(dialog.querySelector('textarea'), { target: { value: 'customer wants to pay by card' } });
    fireEvent.click(within(dialog).getByText(/Preview impacts/i));

    expect(await screen.findByText(`These items are sold for cash only, so this order stays on cash: ${PUMP.name}`)).toBeInTheDocument();
  });
});
