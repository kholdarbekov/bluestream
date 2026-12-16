/**
 * Create Order asks the payment menu at the chosen delivery address (customer-type Phase 0, bug 0a; D18: Bank
 * Transfer is never offered before an address is chosen).
 *
 * Driven through the page an admin uses with the REAL adminService: only the axios instance (services/api) is
 * mocked, so the test sees the HTTP params the page sends to GET /admin/users/<id>/payment-methods and renders
 * whatever menu that answers (the backend is the SSOT: the page filters nothing).
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

import Orders from '../../pages/Orders';
import api from '../../services/api';
import { useAuthStore } from '../../stores/authStore';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, fallback) => (typeof fallback === 'string' ? fallback : key) }),
}));

vi.setConfig({ testTimeout: 20000 });

const CUSTOMER = { id: 77, first_name: 'Ali', last_name: 'Buyer', phone: '+998901234500' };
const OFFICE = { id: 9, title: 'Office', full_address: 'Chilonzor 5', is_default: true, in_delivery_zone: true };
const HOME = { id: 10, title: 'Home', full_address: 'Yunusobod 7', is_default: false, in_delivery_zone: true };

const CASH = { method: 'cash', name: 'Cash', is_default: false };
const CLICK = { method: 'click', name: 'Click', is_default: false };
const BUSINESS = { method: 'business_account', name: 'Business Account', is_default: true };
const menu = (methods, restrictions = { cod_restricted: false }) => ({
  customer_id: 77,
  available_methods: methods,
  payment_restrictions: restrictions,
  has_business_account: false,
  basket_restricted: false,
});
const OFFICE_MENU = menu([CASH, CLICK, BUSINESS]);
const HOME_MENU = menu([{ ...CASH, is_default: true }, CLICK]);
const CAPPED_HOME_MENU = menu([{ ...CLICK, is_default: true }], { cod_restricted: true });

const MENU_URL = `/admin/users/${CUSTOMER.id}/payment-methods`;

const renderPage = ({ menuAt }) => {
  api.get.mockImplementation(async (url, config) => {
    if (url === '/orders/statuses') return { data: { data: { statuses: [], transitions: {} } } };
    if (url === '/admin/orders') return { data: { success: true, data: { items: [] }, meta: { total: 0 } } };
    if (url === '/admin/users') return { data: { success: true, data: { items: [CUSTOMER] }, meta: { has_next: false } } };
    if (url === `/admin/users/${CUSTOMER.id}`) return { data: { success: true, data: { user: CUSTOMER } } };
    if (url === `/admin/users/${CUSTOMER.id}/addresses`) return { data: { success: true, data: { addresses: [OFFICE, HOME] } } };
    if (url === MENU_URL) return { data: { success: true, data: await menuAt(config?.params?.delivery_address_id) } };
    if (url === '/admin/products') return { data: { success: true, data: { items: [{ id: 3, name: 'Water 19L', price: 15000 }] } } };
    throw new Error(`unexpected GET ${url}`);
  });
  api.post.mockImplementation(async (url) => {
    if (url === '/admin/orders/quote') {
      return {
        data: {
          success: true,
          data: {
            items: [{
              product_id: 3, product_name: 'Water 19L', quantity: 1, unit_price: 30000, discount_amount: 0,
              courtesy_quantity: null, courtesy_unit_price: null, regular_quantity: 1, total_price: 30000,
              is_contract_price: false, upcoming_price: null,
            }],
            payment_method: 'cash', subtotal: 30000, delivery_fee: 0, discount_amount: 0, tier_discount: 0,
            total_amount: 30000, price_courtesy: null, courtesy_status: null,
          },
        },
      };
    }
    if (url === '/admin/orders') return { data: { success: true, data: { order: { id: 1 } } } };
    throw new Error(`unexpected POST ${url}`);
  });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter><Orders /></MemoryRouter>
    </QueryClientProvider>,
  );
};

const menuCalls = () => api.get.mock.calls.filter(([url]) => url === MENU_URL);
const openSelect = (root) => fireEvent.mouseDown(root.querySelector('.ant-select-selector'));
const visibleOptions = () => [...document.querySelectorAll('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option')];
const paymentSelect = (dialog) => within(dialog).getByText('Payment Method').closest('.ant-form-item').querySelector('.ant-select');

// Opens Create Order and picks the customer only: no address yet.
const openWithCustomer = async () => {
  fireEvent.click((await screen.findAllByRole('button', { name: /create order/i }))[0]);
  const dialog = await screen.findByRole('dialog', { name: 'Create Order' });
  const customer = within(dialog).getByText('Search customer by name or phone').closest('.ant-select');
  openSelect(customer);
  fireEvent.change(customer.querySelector('input'), { target: { value: 'Ali' } });
  fireEvent.click(await screen.findByTitle('Ali Buyer - +998901234500'));
  return dialog;
};

const pickAddress = async (dialog, label) => {
  const select = dialog.querySelector('#delivery_address_id').closest('.ant-select');
  // The picker is enabled once the customer's addresses have loaded.
  await waitFor(() => expect(select).not.toHaveClass('ant-select-disabled'));
  openSelect(select);
  fireEvent.click(await screen.findByText(label));
};

const pickProduct = async (dialog) => {
  openSelect(within(dialog).getAllByText('Select product')[0].closest('.ant-select'));
  fireEvent.click(await screen.findByText(/^Water 19L - /));
};

beforeEach(() => {
  vi.clearAllMocks();
  useAuthStore.setState({ user: { role: 'admin' }, permissions: {} });
});

it('asks no payment menu before an address is chosen', async () => {
  renderPage({ menuAt: () => OFFICE_MENU });
  const dialog = await openWithCustomer();
  await waitFor(() => expect(api.get).toHaveBeenCalledWith('/admin/users/77/addresses'));
  expect(menuCalls()).toEqual([]);
  expect(paymentSelect(dialog)).toHaveClass('ant-select-disabled');
  expect(within(paymentSelect(dialog)).getByText('Please select a delivery address')).toBeInTheDocument();
});

it('asks the menu at the chosen address, then with the basket', async () => {
  renderPage({ menuAt: () => OFFICE_MENU });
  const dialog = await openWithCustomer();
  await pickAddress(dialog, 'Office: Chilonzor 5 (Default)');
  await waitFor(() => expect(menuCalls().at(-1)).toEqual([MENU_URL, { params: { delivery_address_id: 9 } }]));
  await within(paymentSelect(dialog)).findByText('Business Account');
  await pickProduct(dialog);
  await waitFor(() => expect(menuCalls().at(-1)).toEqual([MENU_URL, { params: { delivery_address_id: 9, items: '3:1' } }]));
});

it('a new address asks again and Bank Transfer leaves with it', async () => {
  renderPage({ menuAt: (addressId) => (addressId === 9 ? OFFICE_MENU : HOME_MENU) });
  const dialog = await openWithCustomer();
  await pickAddress(dialog, 'Office: Chilonzor 5 (Default)');
  expect(await within(paymentSelect(dialog)).findByText('Business Account')).toBeInTheDocument();
  await pickAddress(dialog, 'Home: Yunusobod 7');
  await waitFor(() => expect(menuCalls().at(-1)).toEqual([MENU_URL, { params: { delivery_address_id: 10 } }]));
  await waitFor(() => expect(within(paymentSelect(dialog)).getByText('Cash')).toBeInTheDocument());
  openSelect(paymentSelect(dialog));
  expect(visibleOptions().map((o) => o.textContent)).toEqual(['Cash', 'Click']);
  await pickProduct(dialog);
  await waitFor(() => expect(within(dialog).getByRole('button', { name: /create order/i })).toBeEnabled());
  fireEvent.click(within(dialog).getByRole('button', { name: /create order/i }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/admin/orders',
    expect.objectContaining({ delivery_address_id: 10, payment_method: 'cash' }), expect.anything()));
});

it("while the new address's menu loads, Create waits and the old menu is not shown", async () => {
  let release;
  const homeMenu = new Promise((resolve) => { release = () => resolve(HOME_MENU); });
  renderPage({ menuAt: (addressId) => (addressId === 9 ? OFFICE_MENU : homeMenu) });
  const dialog = await openWithCustomer();
  await pickAddress(dialog, 'Office: Chilonzor 5 (Default)');
  await pickProduct(dialog);
  await within(paymentSelect(dialog)).findByText('Business Account');
  await pickAddress(dialog, 'Home: Yunusobod 7');
  await waitFor(() => expect(menuCalls().at(-1)[1].params.delivery_address_id).toBe(10));
  expect(within(dialog).getByRole('button', { name: /create order/i })).toBeDisabled();
  openSelect(paymentSelect(dialog));
  expect(visibleOptions().map((o) => o.textContent)).not.toContain('Business Account');
  release();
  await waitFor(() => expect(within(paymentSelect(dialog)).getByText('Cash')).toBeInTheDocument());
});

it('the COD-cap alert follows the address', async () => {
  renderPage({ menuAt: (addressId) => (addressId === 9 ? OFFICE_MENU : CAPPED_HOME_MENU) });
  const dialog = await openWithCustomer();
  await pickAddress(dialog, 'Office: Chilonzor 5 (Default)');
  await within(paymentSelect(dialog)).findByText('Business Account');
  expect(within(dialog).queryByText('Cash on delivery is restricted for this customer')).toBeNull();
  await pickAddress(dialog, 'Home: Yunusobod 7');
  expect(await within(dialog).findByText('Cash on delivery is restricted for this customer')).toBeInTheDocument();
  openSelect(paymentSelect(dialog));
  expect(visibleOptions().map((o) => o.textContent)).toEqual(['Click']);
});

it('does not create the order when the menu read for the basket failed, even though the last menu stays on screen', async () => {
  let reads = 0;
  renderPage({
    menuAt: () => {
      reads += 1;
      if (reads > 1) throw new Error('menu failed');
      return OFFICE_MENU;
    },
  });
  const dialog = await openWithCustomer();
  await pickAddress(dialog, 'Office: Chilonzor 5 (Default)');
  await within(paymentSelect(dialog)).findByText('Business Account');
  await pickProduct(dialog);
  expect(await within(dialog).findByText('Failed to load customer payment context')).toBeInTheDocument();
  await waitFor(() => expect(within(dialog).getByRole('button', { name: /create order/i })).not.toBeDisabled());
  fireEvent.click(within(dialog).getByRole('button', { name: /create order/i }));
  await new Promise((resolve) => setTimeout(resolve, 300));
  expect(api.post.mock.calls.filter(([url]) => url === '/admin/orders')).toHaveLength(0);
});
