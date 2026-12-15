/**
 * Subscriptions page: the delivery-address picker offers an address outside the delivery zone greyed, with the reason
 * (zone refusal, owner 2026-12-14; plan docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §3, §4.9,
 * Batch C).
 *
 * The answer is the backend's `in_delivery_zone` on each row of GET /admin/users/<id>/addresses
 * (UserAddress.to_dict()); the page never reads coordinates. The admin create refuses such an address, and the admin
 * update refuses it only when the address CHANGES, so a subscription already stored at one still opens, shows it and
 * saves an unrelated edit.
 *
 * Driven through the page; only the axios instance (services/api) is mocked, by URL, with the payload shapes the
 * routes answer. The reason is `address_outside_zone` of the `subscriptions` namespace
 * (scripts/seed_ui_subscriptions_translations.py); the page's English default equals that seed's `en`, pinned by
 * tests/unit/test_ui_subscriptions_translations_seed.py.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import Subscriptions from '../../pages/Subscriptions';
import api from '../../services/api';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, opts) => (opts && opts.defaultValue) || key }),
}));

const OUTSIDE = 'outside the delivery area';

const ALL_ALLOWED = Object.fromEntries(
  ['pause', 'resume', 'cancel', 'edit', 'remove_item', 'create_next_order'].map((a) => [a, { allowed: true, block_reason: null }]),
);
const USER = { id: 7, first_name: 'Ann', last_name: 'Lee', phone: '+998901112233' };
// GET /admin/users/7/addresses: UserAddress.to_dict() rows (trimmed to what the picker reads).
const HOME = { id: 3, title: 'Uy', full_address: 'Amir Temur 1', display_label: 'Uy: Amir Temur 1', in_delivery_zone: true };
const DACHA = { id: 4, title: 'Dacha', full_address: 'Samarqand 1', display_label: 'Dacha: Samarqand 1', in_delivery_zone: false };
const NO_PIN = { id: 5, title: 'Ofis', full_address: 'Yunusobod 4', display_label: 'Ofis: Yunusobod 4', in_delivery_zone: false };

const LIST_ROW = {
  id: 1, subscription_number: 'SUB-1', user_name: 'Ann Lee', user_email: null, status: 'active',
  allowed_actions: ALL_ALLOWED, frequency: 'weekly', billing_amount: 30000, next_delivery_date: '2026-12-21',
  upcoming_delivery: null, items_count: 1,
};
const detailAt = (addressId) => ({
  id: 1, subscription_number: 'SUB-1', user: { id: 7, name: 'Ann Lee' }, name: 'Weekly water', description: '',
  frequency: 'weekly', delivery_day_of_week: 2, payment_method: 'cash', delivery_address_id: addressId,
  auto_payment: true, auto_renew: true, discount_percentage: 0, status: 'active', allowed_actions: ALL_ALLOWED, items: [],
});

const mockBackend = ({ detail = detailAt(HOME.id) } = {}) => {
  api.get.mockImplementation(async (url) => {
    if (url === '/admin/subscriptions') return { data: { success: true, data: { items: [LIST_ROW] }, meta: { total: 1 } } };
    if (url === '/admin/subscriptions/1') return { data: { success: true, data: { subscription: detail } } };
    if (url === '/admin/users') return { data: { success: true, data: { items: [USER] }, meta: { total: 1 } } };
    if (url === `/admin/users/${USER.id}/addresses`) return { data: { success: true, data: { addresses: [HOME, DACHA, NO_PIN] } } };
    if (url === `/admin/users/${USER.id}/payment-methods`) {
      return { data: { success: true, data: { available_methods: [{ method: 'cash', display_name: 'Cash', is_active: true }] } } };
    }
    if (url === '/admin/products') return { data: { success: true, data: { items: [] } } };
    if (url === '/delivery/time-slots') {
      return { data: { success: true, time_slots: [], delivery_weekdays: [0, 1, 2, 3, 4, 5, 6] } };
    }
    if (url === '/admin/settings/client') return { data: { success: true, data: {} } };
    throw new Error(`unexpected GET ${url}`);
  });
  api.put.mockResolvedValue({ data: { success: true, data: { subscription: detail } } });
};

const renderPage = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <Subscriptions />
    </QueryClientProvider>,
  );
};

// Matched by attribute value, not a `[title="…"]` selector: jsdom's selector engine misreads a `+` (a phone number).
const optionIn = async (title) => waitFor(() => {
  const el = [...document.querySelectorAll('.ant-select-item-option')].filter((o) => o.getAttribute('title') === title).at(-1);
  expect(el).toBeTruthy();
  return el;
});
const formItem = (dialog, label) => within(dialog).getByText(label, { selector: 'label' }).closest('.ant-form-item');
const openSelect = (dialog, label) => fireEvent.mouseDown(formItem(dialog, label).querySelector('.ant-select-selector'));
const selected = (dialog, label) => formItem(dialog, label).querySelector('.ant-select-selection-item')?.getAttribute('title') ?? null;
const paymentMenuAddresses = () => api.get.mock.calls
  .filter(([url]) => url === `/admin/users/${USER.id}/payment-methods`)
  .map(([, config]) => config?.params?.delivery_address_id);

beforeEach(() => {
  vi.clearAllMocks();
});

it('create: an address outside the zone (or with no pin) is greyed with the reason; the one inside is pickable', async () => {
  mockBackend();
  renderPage();
  await screen.findByText('SUB-1');
  fireEvent.click(screen.getByRole('button', { name: /create subscription/i }));
  const dialog = await screen.findByRole('dialog');

  openSelect(dialog, 'Customer');
  fireEvent.click(await optionIn('Ann Lee +998901112233'));
  openSelect(dialog, 'Delivery address');

  const dacha = await optionIn(`Dacha: Samarqand 1 — ${OUTSIDE}`);
  const noPin = await optionIn(`Ofis: Yunusobod 4 — ${OUTSIDE}`);
  const home = await optionIn('Uy: Amir Temur 1');
  expect(dacha).toHaveClass('ant-select-item-option-disabled');
  expect(noPin).toHaveClass('ant-select-item-option-disabled');
  expect(home).not.toHaveClass('ant-select-item-option-disabled');

  // A tap on the greyed address picks nothing, so no payment menu is asked for it.
  fireEvent.click(dacha);
  expect(selected(dialog, 'Delivery address')).toBeNull();
  fireEvent.click(home);
  await waitFor(() => expect(selected(dialog, 'Delivery address')).toBe('Uy: Amir Temur 1'));
  await waitFor(() => expect(paymentMenuAddresses()).toContain(HOME.id));
  expect(paymentMenuAddresses()).not.toContain(DACHA.id);
});

it('edit: a subscription stored at an address outside the zone shows it and still saves an unrelated change', async () => {
  mockBackend({ detail: detailAt(DACHA.id) });
  renderPage();
  await screen.findByText('SUB-1');
  fireEvent.click(document.querySelector('.anticon-edit').closest('button'));
  const dialog = await screen.findByRole('dialog');
  await within(dialog).findByDisplayValue('Weekly water');

  await waitFor(() => expect(selected(dialog, 'Delivery address')).toBe(`Dacha: Samarqand 1 — ${OUTSIDE}`));
  fireEvent.change(within(dialog).getByDisplayValue('Weekly water'), { target: { value: 'Weekly water, 2 bottles' } });
  fireEvent.click(within(dialog).getByRole('button', { name: /^update$/i }));

  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  const [url, body] = api.put.mock.calls[0];
  expect(url).toBe('/admin/subscriptions/1');
  expect(body).toMatchObject({ name: 'Weekly water, 2 bottles', delivery_address_id: DACHA.id });
});
