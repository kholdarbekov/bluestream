/**
 * Orders page: an order the delivery zone holds (zone refusal, owner 2026-12-14; plan
 * docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §3, §6, Batch C).
 *
 * Driven through the page an admin uses; only the axios instance (services/api) is mocked. Every
 * answer is a field the backend publishes, rendered as it comes:
 * - `delivery_zone_hold` (serialize_order_admin / GET /admin/orders/<id>, OrderZoneService.zone_hold)
 *   raises the red tag beside the status, the drawer's alert, and withholds Confirmed from the
 *   status form (PUT /status refuses it);
 * - the "Outside delivery zone" toggle sends `zone_hold: 'true'` with the list read;
 * - Create Order's address picker greys an address whose `in_delivery_zone` is false (the create
 *   refuses it), with the Change address modal's own "outside" reason;
 * - Change payment method words the preview's `order_address_outside_delivery_zone` from its seed.
 *
 * The `ui.*` copy this feature shows reads its seeded rows (scripts/seed_backend_translations.py)
 * through a real i18next instance (src/testing/seededUiCatalog.js), so "the seeded copy" is the row
 * an admin reads, in each language; any other key reads the call site's English.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { message } from 'antd';
import dayjs from 'dayjs';

import Orders from '../../pages/Orders';
import api from '../../services/api';
import { useAuthStore } from '../../stores/authStore';
import { loadUiCatalog } from '../../testing/seededUiCatalog';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));

const { ZONE_KEYS, copy } = vi.hoisted(() => ({
  ZONE_KEYS: [
    'ui.orders.zone_hold_tag',
    'ui.orders.zone_hold_only',
    'ui.orders.zone_hold_alert',
    'ui.orders.change_address_reason_outside_zone',
    'ui.orders.edit_reason.order_address_outside_delivery_zone',
  ],
  copy: { lang: 'en' },
}));
vi.mock('react-i18next', async () => {
  const { loadUiCatalog: load, uiT } = await import('../../testing/seededUiCatalog');
  const t = uiT(load(ZONE_KEYS), () => copy.lang);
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

const SEEDED = loadUiCatalog(ZONE_KEYS);
const seeded = (key, lang = 'en') => SEEDED[lang][key];

const TODAY = dayjs().format('YYYY-MM-DD');

// GET /orders/statuses: every order status, and shared/status_transitions.ORDER_STATUS_TRANSITIONS.
const STATUSES = [
  { value: 'pending', label: 'Pending' },
  { value: 'confirmed', label: 'Confirmed' },
  { value: 'preparing', label: 'Preparing' },
  { value: 'out_for_delivery', label: 'Out for delivery' },
  { value: 'delivered', label: 'Delivered' },
  { value: 'cancelled', label: 'Cancelled' },
  { value: 'returned', label: 'Returned' },
];
const TRANSITIONS = {
  pending: ['confirmed', 'cancelled'],
  confirmed: ['preparing', 'delivered', 'cancelled'],
  preparing: ['out_for_delivery', 'cancelled'],
  out_for_delivery: ['delivered', 'returned', 'cancelled'],
  delivered: [],
  cancelled: [],
  returned: ['pending'],
};

// A list row: serialize_order_admin + order_schedule_fields(detail=False) + order_zone_fields.
const ROW = {
  id: 421,
  order_number: 'TG_000421_26',
  user_id: 77,
  status: 'pending',
  payment_method: 'cash',
  payment_status: 'pending',
  total_amount: 36000,
  customer_name: 'Dilnoza Karimova',
  customer_email: null,
  customer_phone: '+998901112233',
  created_at: '2026-12-14T07:30:00+00:00',
  items_summary: [],
  item_count: 0,
  delivery_date: TODAY,
  delivery_window: null,
  awaiting_release: false,
  release_at: null,
  can_reschedule: false,
  reschedule_block_code: 'ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE',
  awaiting_new_date: false,
  awaiting_staff_approval: false,
  delivery_zone_hold: true,
};
// The same customer's other order, at an address inside the zone.
const IN_ZONE_ROW = {
  ...ROW,
  id: 422,
  order_number: 'TG_000422_26',
  can_reschedule: true,
  reschedule_block_code: null,
  delivery_zone_hold: false,
};

// GET /admin/orders/<id>: the row plus the detail-only blocks the page reads.
const detailOf = (row, overrides = {}) => ({
  ...row,
  payment_timeline: { timeline: [] },
  marking_code_summary: { events: {}, codes_by_order_item: {} },
  delivery: null,
  closing_reason: null,
  ...overrides,
});

// Create Order: the customer, and their two saved addresses as GET /admin/users/<id>/addresses
// publishes them (UserAddress.to_dict(), with `in_delivery_zone`).
const CUSTOMER = { id: 77, first_name: 'Dilnoza', last_name: 'Karimova', phone: '+998901112233' };
const HOME = { id: 9, title: 'Uy', full_address: 'Chilonzor 5', is_default: true, in_delivery_zone: true };
const DACHA = { id: 10, title: 'Dacha', full_address: 'Samarqand, Registon 1', is_default: false, in_delivery_zone: false };

// The backend, by URL. An unexpected read fails loudly instead of rendering nothing.
const renderPage = ({ rows = [ROW, IN_ZONE_ROW], detail = detailOf(ROW) } = {}) => {
  api.get.mockImplementation(async (url) => {
    if (url === '/orders/statuses') {
      return {
        data: {
          data: {
            statuses: STATUSES,
            transitions: TRANSITIONS,
            reason_required_statuses: ['cancelled', 'returned'],
            schedule_min_date: TODAY,
            schedule_max_date: dayjs().add(15, 'day').format('YYYY-MM-DD'),
          },
        },
      };
    }
    if (url === '/admin/orders') return { data: { success: true, data: { items: rows }, meta: { total: rows.length } } };
    if (url === `/admin/orders/${detail.id}`) return { data: { success: true, data: { order: detail } } };
    if (url === `/admin/orders/${detail.id}/edit-history`) return { data: { success: true, data: { entries: [] } } };
    if (url === '/admin/users') return { data: { success: true, data: { items: [CUSTOMER] }, meta: { has_next: false } } };
    if (url === `/admin/users/${CUSTOMER.id}`) return { data: { success: true, data: { user: CUSTOMER } } };
    if (url === `/admin/users/${CUSTOMER.id}/addresses`) return { data: { success: true, data: { addresses: [HOME, DACHA] } } };
    if (url === `/admin/users/${CUSTOMER.id}/payment-methods`) {
      return {
        data: {
          success: true,
          data: { available_methods: [{ method: 'cash', name: 'Cash', is_default: true }], payment_restrictions: null },
        },
      };
    }
    if (url === '/admin/products') return { data: { success: true, data: { items: [] } } };
    throw new Error(`unexpected GET ${url}`);
  });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter><Orders /></MemoryRouter>
    </QueryClientProvider>,
  );
};

const listReads = () => api.get.mock.calls.filter(([url]) => url === '/admin/orders');
const lastListParams = () => listReads().at(-1)[1].params;

const dialogWithText = async (text) => (await screen.findByText(text)).closest('[role="dialog"]');

const clickRowAction = async (row, name) => {
  const action = within(row).getByRole('button', { name });
  await waitFor(() => expect(action).toBeEnabled());
  fireEvent.click(action);
};

const rowOf = async (orderNumber) => (await screen.findByText(orderNumber)).closest('tr');

// The option titles of the status Select, once GET /orders/statuses has published them.
const statusOptions = async (modal) => {
  fireEvent.mouseDown(modal.querySelector('.ant-select-selector'));
  const options = () => [...document.querySelectorAll('.ant-select-dropdown .ant-select-item-option')];
  await waitFor(() => expect(options().length).toBeGreaterThan(0));
  return options().map((option) => option.getAttribute('title'));
};

beforeEach(() => {
  vi.clearAllMocks();
  copy.lang = 'en';
  useAuthStore.setState({ permissions: {}, user: { role: 'admin' } });
});

afterAll(() => {
  useAuthStore.setState({ permissions: {}, user: null });
});

describe('the list', () => {
  it('tags only the held row, beside its status, with the seeded copy', async () => {
    renderPage();

    const held = await rowOf('TG_000421_26');
    const tag = within(held).getByText(seeded('ui.orders.zone_hold_tag'));
    expect(tag.closest('.ant-tag')).toHaveClass('ant-tag-red');
    // Same cell as the order's own status tag.
    expect(within(tag.closest('td')).getByText('pending')).toBeInTheDocument();

    const other = await rowOf('TG_000422_26');
    expect(within(other).queryByText(seeded('ui.orders.zone_hold_tag'))).toBeNull();
  });

  it('says it in the admin\'s language', async () => {
    copy.lang = 'ru';
    renderPage({ rows: [ROW] });

    const held = await rowOf('TG_000421_26');
    expect(within(held).getByText(seeded('ui.orders.zone_hold_tag', 'ru'))).toBeInTheDocument();
    expect(seeded('ui.orders.zone_hold_tag', 'ru')).not.toBe(seeded('ui.orders.zone_hold_tag'));
  });

  it('the "Outside delivery zone" toggle adds zone_hold=true to the read, and turning it off drops it', async () => {
    renderPage();
    await rowOf('TG_000421_26');
    expect(lastListParams()).not.toHaveProperty('zone_hold');

    const toggle = screen.getByRole('switch', { name: seeded('ui.orders.zone_hold_only') });
    fireEvent.click(toggle);

    await waitFor(() => expect(lastListParams()).toMatchObject({ page: 1, zone_hold: 'true' }));
    expect(lastListParams()).not.toHaveProperty('delivery_failed');

    fireEvent.click(toggle);
    await waitFor(() => expect(lastListParams()).not.toHaveProperty('zone_hold'));
  });
});

describe('the order drawer', () => {
  it('opens with the seeded alert for a held order', async () => {
    renderPage();
    await clickRowAction(await rowOf('TG_000421_26'), 'View Details');
    const detail = await dialogWithText('Order Details - TG_000421_26');

    const alert = await within(detail).findByText(seeded('ui.orders.zone_hold_alert'));
    expect(alert.closest('.ant-alert')).toHaveClass('ant-alert-error');
  });

  it('shows no alert for an order inside the zone', async () => {
    renderPage({ detail: detailOf(IN_ZONE_ROW) });
    await clickRowAction(await rowOf('TG_000422_26'), 'View Details');
    const detail = await dialogWithText('Order Details - TG_000422_26');

    await within(detail).findByText('Dilnoza Karimova');
    expect(within(detail).queryByText(seeded('ui.orders.zone_hold_alert'))).toBeNull();
  });

  it('words a refused move to a card rail from its seeded copy, not the raw code', async () => {
    const detail = detailOf(ROW, { is_payment_method_editable: true, allowed_target_methods: ['click'] });
    renderPage({ detail });
    api.post.mockImplementation(async (url) => {
      if (url === `/admin/orders/${detail.id}/payment-method/preview`) {
        return {
          data: {
            success: true,
            data: {
              order_id: detail.id,
              current_method: 'cash',
              new_method: 'click',
              is_delivered: false,
              blocking_reasons: ['order_address_outside_delivery_zone'],
              warnings: [],
              current_total: 36000,
              new_total: 36000,
            },
          },
        };
      }
      throw new Error(`unexpected POST ${url}`);
    });
    await clickRowAction(await rowOf('TG_000421_26'), 'View Details');
    await dialogWithText('Order Details - TG_000421_26');
    fireEvent.click(await screen.findByText('Change'));
    const dialog = (await screen.findByText(/Preview impacts/i)).closest('.ant-modal-content');
    fireEvent.change(dialog.querySelector('textarea'), { target: { value: 'customer asked to pay by card' } });
    fireEvent.click(within(dialog).getByText(/Preview impacts/i));

    await screen.findByText('This edit cannot proceed');
    expect(screen.queryByText('order_address_outside_delivery_zone')).toBeNull();
    expect(screen.getByText(seeded('ui.orders.edit_reason.order_address_outside_delivery_zone'))).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith(`/admin/orders/${detail.id}/payment-method/preview`, {
      new_method: 'click',
      bypass_cod_check: false,
    });
  });
});

describe('Update Status', () => {
  it('offers no Confirmed for a held order (PUT /status refuses it)', async () => {
    renderPage();
    await clickRowAction(await rowOf('TG_000421_26'), 'Update Status');
    const modal = await dialogWithText('Update Order Status - TG_000421_26');

    expect(await statusOptions(modal)).toEqual(['Cancelled']);
  });

  it('still offers Confirmed for a pending order inside the zone', async () => {
    renderPage({ detail: detailOf(IN_ZONE_ROW) });
    await clickRowAction(await rowOf('TG_000422_26'), 'Update Status');
    const modal = await dialogWithText('Update Order Status - TG_000422_26');

    expect(await statusOptions(modal)).toEqual(['Confirmed', 'Cancelled']);
  });

  it('words a Confirmed the backend refuses for the zone (a stale modal) with the admin copy, once', async () => {
    // The modal was opened while the order was still inside the zone; an address edit or a smaller zone held it
    // since. PUT /admin/orders/<id>/status answers validation_error_response with the CUSTOMER sentence in
    // `errors[0]` and the code in `data.error_code`.
    const customerSentence =
      "We don't deliver to this address: it is outside our delivery area (Tashkent). Choose another address or add a new one.";
    api.put.mockRejectedValue(Object.assign(new Error('Request failed with status code 400'), {
      response: {
        status: 400,
        data: {
          success: false,
          message: 'Validation failed',
          errors: [customerSentence],
          data: { error_code: 'ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE' },
        },
      },
    }));
    renderPage({ detail: detailOf(IN_ZONE_ROW) });
    await clickRowAction(await rowOf('TG_000422_26'), 'Update Status');
    const modal = await dialogWithText('Update Order Status - TG_000422_26');
    await statusOptions(modal);
    fireEvent.click(document.querySelector('.ant-select-dropdown .ant-select-item-option[title="Confirmed"]'));
    fireEvent.click(within(modal).getByRole('button', { name: 'Update Status' }));

    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    const [url, , config] = api.put.mock.calls[0];
    expect(url).toBe(`/admin/orders/${IN_ZONE_ROW.id}/status`);
    // Named in handledErrorCodes, so api.js does not toast the customer sentence as well.
    expect(config.handledErrorCodes).toContain('ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE');
    await waitFor(() => expect(message.error).toHaveBeenCalledTimes(1));
    expect(message.error).toHaveBeenCalledWith(seeded('ui.orders.zone_hold_alert'));
    expect(message.error).not.toHaveBeenCalledWith(customerSentence);
    expect(message.success).not.toHaveBeenCalled();
  });
});

describe('Create Order address picker', () => {
  const openAddressPicker = async () => {
    fireEvent.click(screen.getAllByRole('button', { name: /create order/i })[0]);
    const dialog = await screen.findByRole('dialog', { name: 'Create Order' });
    const customer = within(dialog).getByText('Search customer by name or phone').closest('.ant-select');
    fireEvent.mouseDown(customer.querySelector('.ant-select-selector'));
    fireEvent.change(customer.querySelector('input'), { target: { value: 'Dil' } });
    fireEvent.click(await screen.findByTitle('Dilnoza Karimova - +998901112233'));

    const address = (await within(dialog).findByText('Select an address')).closest('.ant-select');
    fireEvent.mouseDown(address.querySelector('.ant-select-selector'));
    await screen.findByText('Uy: Chilonzor 5 (Default)');
    return { dialog, address };
  };

  it('greys an address outside the zone with the seeded reason and keeps the one inside pickable', async () => {
    renderPage();
    await rowOf('TG_000421_26');
    const { address } = await openAddressPicker();

    const outside = screen
      .getByText(`Dacha: Samarqand, Registon 1 — ${seeded('ui.orders.change_address_reason_outside_zone')}`)
      .closest('.ant-select-item-option');
    expect(outside).toHaveClass('ant-select-item-option-disabled');
    const inside = screen.getByText('Uy: Chilonzor 5 (Default)').closest('.ant-select-item-option');
    expect(inside).not.toHaveClass('ant-select-item-option-disabled');

    // A tap on the greyed address picks nothing; the one inside the zone is picked.
    fireEvent.click(outside);
    expect(within(address).queryByText(/Dacha/)).toBeNull();
    fireEvent.click(inside);
    await waitFor(() => expect(within(address).getByText('Uy: Chilonzor 5 (Default)')).toBeInTheDocument());
  });
});
