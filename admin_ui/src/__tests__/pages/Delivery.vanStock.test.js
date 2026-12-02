/**
 * The Delivery page's status dialog and accessories (spec 2026-11-18 §6.14, §6.23): a move to Delivered refused with
 * STOCK_NOT_ON_BOARD shows its seeded copy for `details.reason` (never the backend's English), and "Mark delivered anyway" only when the refusal's
 * `details.can_override` is true; it re-sends the same PUT with `override_missing_units: true`. The same component as
 * the Orders page's, so the two pages cannot word or decide it differently.
 *
 * Only the axios instance (services/api) is mocked: the real adminService builds every request.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { message } from 'antd';

import Delivery from '../../pages/Delivery';
import api from '../../services/api';
import { useAuthStore } from '../../stores/authStore';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('../../services/staffService', () => ({
  __esModule: true,
  default: { getDeliveryPersons: vi.fn(), assignDelivery: vi.fn(), reassignDelivery: vi.fn() },
}));
// The English fallbacks, except `staff:` keys, which read the van-stock seed's rows in `copy.lang` (English unless a
// test switches it).
const copy = vi.hoisted(() => ({ lang: 'en' }));
vi.mock('react-i18next', async () => {
  const fs = await import('node:fs');
  const path = await import('node:path');
  const { fileURLToPath } = await import('node:url');
  const seed = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../../scripts/seed_ui_van_stock_translations.py');
  const source = fs.readFileSync(seed, 'utf8');
  const catalog = {};
  for (const lang of ['en', 'uz', 'ru']) {
    const start = source.indexOf(`\n    "${lang}": {\n`);
    const block = source.slice(start, source.indexOf('\n    },', start));
    catalog[lang] = {};
    for (const [, key, value] of block.matchAll(/"(van_stock_[a-z0-9_]+)": "((?:[^"\\]|\\.)*)"/g)) {
      catalog[lang][key] = value.replace(/\\(.)/g, '$1');
    }
  }
  const t = (key, fallback, vars) => {
    const seeded = key.startsWith('staff:') ? catalog[copy.lang][key.slice('staff:'.length)] : undefined;
    const text = seeded ?? (typeof fallback === 'string' ? fallback : key);
    return text.replace(/{{\s*(\w+)\s*}}/g, (_, name) => String(vars?.[name]));
  };
  return { useTranslation: () => ({ t }) };
});
vi.mock('antd', async () => {
  const actual = await vi.importActual('antd');
  return {
    ...actual,
    message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() },
    Dropdown: ({ menu, children }) => (
      <div>
        {children}
        {menu?.items?.map((item) => (
          <button key={item.key} type="button" onClick={item.onClick}>{item.label}</button>
        ))}
      </div>
    ),
  };
});

vi.setConfig({ testTimeout: 20000 });

// A row as AdminDeliveryService.serialize_delivery publishes it.
const ARRIVED = {
  id: 6,
  delivery_id: 'DLV-000006',
  tracking_number: 'TRK202611200000AAAAAA',
  order_id: 321,
  order_number: 'ORD-321',
  status: 'arrived',
  priority: 'low',
  customer_name: 'Ali Buyer',
  customer_phone: '+998901234500',
  driver_id: 7,
  driver_name: 'Rel Driver',
  driver_phone: null,
  delivery_address: 'Chilonzor 5',
  scheduled_date: '2026-11-20T00:00:00+00:00',
  scheduled_time_slot: 'anytime',
  estimated_delivery_time: null,
  notes: 'Ring twice',
  failed_delivery_reason: null,
  status_history: [],
  allowed_status_transitions: ['delivered', 'failed', 'returned'],
  can_redispatch: false,
  can_assign: true,
  reason_required_statuses: ['returned'],
};
const HANDLED = {
  handledErrorCodes: [
    'ADMIN_REASON_REQUIRED', 'ADMIN_REASON_TOO_LONG', 'BOTTLE_SESSION_REQUIRED',
    'STOCK_NOT_ON_BOARD', 'STOCK_OVERRIDE_FORBIDDEN', 'STOCK_ACTION_BLOCKED',
  ],
};
// The backend's English sentence, and the seeded copy the page shows instead (`van_stock_not_on_board_short` with one
// `van_stock_on_board_line` per product the van lacks).
const SENTENCE = 'The van does not hold the units this order needs';
const SHORT_MESSAGE = "The van does not hold the units this order needs: 1 × Qo'l nasosi needed, 0 on the van";
// PUT /admin/deliveries/<id>: `update_admin_delivery`'s ConflictError / ForbiddenError envelope.
const refusal = (status, sentence, errorCode, details) => Object.assign(new Error(`Request failed with status code ${status}`), {
  response: { status, data: { success: false, message: sentence, data: { error_code: errorCode, details } } },
});
const notOnBoard = (canOverride) => refusal(409, SENTENCE, 'STOCK_NOT_ON_BOARD', {
  reason: 'short', lines: [{ product_id: 5, product_name: "Qo'l nasosi", needed: 1, on_board: 0 }], can_override: canOverride,
});
const sentBody = (call) => JSON.parse(JSON.stringify(api.put.mock.calls[call][1]));

const renderPage = () => {
  api.get.mockImplementation(async (url) => {
    if (url === '/admin/deliveries') return { data: { success: true, data: { items: [ARRIVED] }, meta: { total: 1, summary: {} } } };
    throw new Error(`unexpected GET ${url}`);
  });
  api.put.mockResolvedValue({ data: { success: true, message: 'Delivery updated successfully', data: {} } });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}><Delivery /></QueryClientProvider>);
};

const markDelivered = async () => {
  const row = (await screen.findByText('DLV-000006')).closest('tr');
  fireEvent.click(within(row).getByRole('button', { name: 'ui.delivery.update_status' }));
  const select = await screen.findByTestId('delivery-update-status');
  fireEvent.mouseDown(select.querySelector('.ant-select-selector'));
  const option = () => document.querySelector('.ant-select-dropdown .ant-select-item-option[title="Delivered"]');
  await waitFor(() => expect(option()).toBeTruthy());
  fireEvent.click(option());
  const modal = select.closest('[role="dialog"]');
  fireEvent.click(within(modal).getByRole('button', { name: 'ui.delivery.update_delivery_button' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  return modal;
};

const CONFIRM = 'Mark this order delivered anyway? The missing units are recorded as found, a case is opened for the delivery without recorded units, and the office is alerted.';
const confirmOverride = async () => {
  const popover = (await screen.findByText(CONFIRM)).closest('.ant-popover');
  fireEvent.click(within(popover).getByRole('button', { name: 'Yes, mark delivered' }));
};

beforeEach(() => {
  vi.clearAllMocks();
  copy.lang = 'en';
});

it('can_override true: the seeded copy and "Mark delivered anyway", which re-sends with override_missing_units', async () => {
  renderPage();
  api.put.mockRejectedValueOnce(notOnBoard(true));
  const modal = await markDelivered();

  expect(await within(modal).findByText(SHORT_MESSAGE)).toBeInTheDocument();
  expect(api.put.mock.calls[0][0]).toBe('/admin/deliveries/6');
  expect(sentBody(0)).toStrictEqual({ status: 'delivered', notes: 'Ring twice' });
  expect(api.put.mock.calls[0][2]).toStrictEqual(HANDLED);
  expect(message.error).not.toHaveBeenCalled();

  fireEvent.click(within(modal).getByRole('button', { name: 'Mark delivered anyway' }));
  // Nothing is sent until the admin confirms what the override books.
  expect(await screen.findByText(CONFIRM)).toBeInTheDocument();
  expect(api.put).toHaveBeenCalledTimes(1);
  await confirmOverride();

  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(2));
  expect(api.put.mock.calls[1][0]).toBe('/admin/deliveries/6');
  expect(sentBody(1)).toStrictEqual({ status: 'delivered', notes: 'Ring twice', override_missing_units: true });
  expect(api.put.mock.calls[1][2]).toStrictEqual(HANDLED);
  await waitFor(() => expect(message.success).toHaveBeenCalledWith('Delivery updated successfully'));
});

it('can_override false: the message and no button', async () => {
  renderPage();
  api.put.mockRejectedValueOnce(notOnBoard(false));
  const modal = await markDelivered();

  expect(await within(modal).findByText(SHORT_MESSAGE)).toBeInTheDocument();
  expect(within(modal).queryByRole('button', { name: 'Mark delivered anyway' })).toBeNull();
});

it('a plain admin on a cash order: the backend says can_override false (he cannot be the collector here), so no button', async () => {
  // The page reads only the refusal's flag: an admin's role in the store changes nothing.
  useAuthStore.setState({ user: { role: 'admin' }, permissions: {} });
  renderPage();
  api.put.mockRejectedValueOnce(notOnBoard(false));
  const modal = await markDelivered();

  expect(await within(modal).findByText(SHORT_MESSAGE)).toBeInTheDocument();
  expect(within(modal).queryByRole('button', { name: 'Mark delivered anyway' })).toBeNull();
  expect(api.put).toHaveBeenCalledTimes(1);
  expect(message.error).not.toHaveBeenCalled();
});

it('a 403 STOCK_OVERRIDE_FORBIDDEN on the override shows its seeded copy and no button', async () => {
  renderPage();
  api.put
    .mockRejectedValueOnce(notOnBoard(true))
    .mockRejectedValueOnce(refusal(403, 'backend english sentence', 'STOCK_OVERRIDE_FORBIDDEN', null));
  const modal = await markDelivered();
  fireEvent.click(await within(modal).findByRole('button', { name: 'Mark delivered anyway' }));
  await confirmOverride();

  expect(await within(modal).findByText('Only an admin can mark this delivered without the units on record')).toBeInTheDocument();
  expect(within(modal).queryByRole('button', { name: 'Mark delivered anyway' })).toBeNull();
  expect(message.error).not.toHaveBeenCalled();
});

it('the refusal is dropped when the status changes, so an old Delivered can never be re-sent', async () => {
  renderPage();
  api.put.mockRejectedValueOnce(notOnBoard(true));
  const modal = await markDelivered();
  expect(await within(modal).findByText(SHORT_MESSAGE)).toBeInTheDocument();

  fireEvent.mouseDown(within(modal).getByTestId('delivery-update-status').querySelector('.ant-select-selector'));
  const failed = () => document.querySelector('.ant-select-dropdown .ant-select-item-option[title="Failed"]');
  await waitFor(() => expect(failed()).toBeTruthy());
  fireEvent.click(failed());

  await waitFor(() => expect(within(modal).queryByText(SHORT_MESSAGE)).toBeNull());
  expect(within(modal).queryByRole('button', { name: 'Mark delivered anyway' })).toBeNull();
  expect(api.put).toHaveBeenCalledTimes(1);
});

describe('a uz admin reads every STOCK_NOT_ON_BOARD reason in uz, never the English sentence', () => {
  const PUMP_LINE = { product_id: 5, product_name: "Qo'l nasosi", needed: 1, on_board: 0 };
  it.each([
    ['short', "Mashinada bu buyurtmaga kerakli tovar yetarli emas: 1 ta Qo'l nasosi kerak, mashinada 0 ta"],
    ['no_driver', 'Avval haydovchi tayinlang'],
    ['no_trip', "Haydovchi ochiq reysda emas, shuning uchun bu tovarni yetkazadigan mashinasi yo'q"],
    ['trip_no_vehicle', "Haydovchining reysi mashinasiz ochilgan, shuning uchun bu tovarni yetkazadigan mashinasi yo'q"],
    ['trip_reopened', "Haydovchi qayta ochilgan eski reysda, shuning uchun bu tovarni yetkazadigan mashinasi yo'q"],
  ])('%s', async (reason, uz) => {
    copy.lang = 'uz';
    renderPage();
    api.put.mockRejectedValueOnce(refusal(409, SENTENCE, 'STOCK_NOT_ON_BOARD', {
      reason, lines: reason === 'no_driver' ? [] : [PUMP_LINE], can_override: false,
    }));
    const modal = await markDelivered();

    expect(await within(modal).findByText(uz)).toBeInTheDocument();
    expect(within(modal).queryByText(SENTENCE, { exact: false })).toBeNull();
    expect(message.error).not.toHaveBeenCalled();
  });
});
