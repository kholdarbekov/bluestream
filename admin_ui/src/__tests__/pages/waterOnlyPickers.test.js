/**
 * The pickers ask the backend which products their write guard accepts (spec 2026-11-18 §6.8), and a refusal of that
 * guard reads as the page's seeded copy, never as the backend's sentence and never twice:
 *
 * - Subscriptions: `subscribable=true` (`_ensure_subscribable`), SUBSCRIPTION_PRODUCT_NOT_SUBSCRIBABLE;
 * - Loyalty rewards, the free product: `accessory=false` (`validate_reward_product`), REWARD_PRODUCT_NOT_ELIGIBLE;
 * - Corporate contracts, the bank-transfer price: `cash_only=false` (CONTRACT_BANK_PRICE_CASH_ONLY), whose refusal
 *   names the row (`details.product_id`); a cash price may name any product.
 *
 * The client filters nothing: it sends the named filter and lists what comes back. The REAL api.js interceptor and the
 * REAL adminService run; only the wire is stubbed (`api.defaults.adapter`).
 */
import React from 'react';
import axios, { AxiosError } from 'axios';
import toast from 'react-hot-toast';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-hot-toast', () => ({
  __esModule: true,
  default: { error: vi.fn(), success: vi.fn() },
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallbackOrOptions) => (
      (typeof fallbackOrOptions === 'string' ? fallbackOrOptions : fallbackOrOptions?.defaultValue) || key
    ),
  }),
}));

let api;
let Subscriptions;
let LoyaltyRewards;
let CorporateContracts;

beforeAll(async () => {
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { csrf_token: 'test-csrf' } });
  api = (await import('../../services/api')).default;
  Subscriptions = (await import('../../pages/Subscriptions')).default;
  LoyaltyRewards = (await import('../../pages/LoyaltyRewards')).default;
  CorporateContracts = (await import('../../pages/CorporateContracts')).default;
});

const ok = (config, data, status = 200) => Promise.resolve({ data, status, statusText: 'OK', headers: {}, config });
const refuse = (config, status, data) => Promise.reject(
  new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, null, {
    status, statusText: '', data, headers: {}, config,
  }),
);
// The admin routes' validation envelope (`validation_error_response`): the sentence in `errors`, the code and its
// details under `data`.
const validation = (sentence, errorCode, details) => ({
  success: false,
  message: 'Validation failed',
  errors: [sentence],
  data: { error_code: errorCode, ...(details ? { details } : {}) },
});

const renderPage = (Page) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}><Page /></QueryClientProvider>);
};

const optionIn = async (title) => waitFor(() => {
  const el = [...document.querySelectorAll('.ant-select-item-option')].filter((o) => o.getAttribute('title') === title).at(-1);
  expect(el).toBeTruthy();
  return el;
});
const formItem = (scope, label) => within(scope).getByText(label, { selector: 'label' }).closest('.ant-form-item');
const pick = async (scope, label, title) => {
  fireEvent.mouseDown(formItem(scope, label).querySelector('.ant-select-selector'));
  fireEvent.click(await optionIn(title));
};

const ALLOWED = Object.fromEntries(
  ['pause', 'resume', 'cancel', 'edit', 'remove_item', 'create_next_order'].map((a) => [a, { allowed: true, block_reason: null }]),
);

describe('Subscriptions: the item picker lists what a subscription may take', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  const wire = () => {
    const productQueries = [];
    const writes = [];
    api.defaults.adapter = (config) => {
      const method = config.method.toLowerCase();
      if (method === 'get' && config.url === '/admin/subscriptions') {
        return ok(config, {
          success: true,
          data: { items: [{ id: 1, subscription_number: 'SUB-1', user_name: 'Ann', status: 'active', allowed_actions: ALLOWED, items_count: 1 }] },
          meta: { total: 1 },
        });
      }
      if (method === 'get' && config.url === '/admin/subscriptions/1') {
        return ok(config, {
          success: true,
          data: { subscription: { id: 1, subscription_number: 'SUB-1', status: 'active', allowed_actions: ALLOWED, items: [] } },
        });
      }
      if (method === 'get' && config.url === '/admin/products') {
        productQueries.push(config.params);
        return ok(config, { success: true, data: { items: [{ id: 2, name: 'Water 19L', min_order_quantity: 1 }] }, meta: { total: 1 } });
      }
      if (method === 'post' && config.url === '/admin/subscriptions/1/items') {
        writes.push(JSON.parse(config.data));
        return refuse(config, 400, validation(
          'Auto-delivery is for water. Add this item to a regular order.',
          'SUBSCRIPTION_PRODUCT_NOT_SUBSCRIBABLE',
          { product_id: 2 },
        ));
      }
      return ok(config, { success: true, data: {} });
    };
    return { productQueries, writes };
  };

  it('asks for subscribable products and words the refusal itself', async () => {
    const { productQueries, writes } = wire();
    renderPage(Subscriptions);
    await screen.findByText('SUB-1');
    fireEvent.click(document.querySelector('.anticon-eye').closest('button'));
    await waitFor(() => expect(productQueries).toHaveLength(1));
    expect(productQueries[0]).toEqual({ page: 1, per_page: 100, is_active: true, subscribable: true });

    const drawer = (await screen.findByText('Add item')).closest('.ant-drawer-content');
    fireEvent.mouseDown(drawer.querySelector('.ant-select-selector'));
    fireEvent.click(await optionIn('Water 19L'));
    fireEvent.click(within(drawer).getByRole('button', { name: /Add item/ }));

    expect(await screen.findByText(
      'Subscriptions are for water only: this product is an accessory or sold for cash only.',
    )).toBeInTheDocument();
    expect(writes).toEqual([{ product_id: 2, quantity: 1 }]);
    expect(toast.error).not.toHaveBeenCalled();
    expect(screen.queryByText('Auto-delivery is for water. Add this item to a regular order.')).toBeNull();
  });
});

describe('Loyalty rewards: the free product picker lists water only', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  const wire = () => {
    const productQueries = [];
    const writes = [];
    api.defaults.adapter = (config) => {
      const method = config.method.toLowerCase();
      if (method === 'get' && config.url === '/admin/loyalty/rewards') {
        return ok(config, { success: true, data: { items: [] }, meta: { total: 0 } });
      }
      if (method === 'get' && config.url === '/admin/loyalty/programs') {
        return ok(config, { success: true, data: { items: [{ id: 1, name: 'AquaCoins' }] }, meta: { total: 1 } });
      }
      if (method === 'get' && config.url === '/admin/products') {
        productQueries.push(config.params);
        return ok(config, { success: true, data: { items: [{ id: 2, name: 'Water 19L' }] }, meta: { total: 1 } });
      }
      if (method === 'post' && config.url === '/admin/loyalty/rewards') {
        writes.push(JSON.parse(config.data));
        return refuse(config, 400, validation(
          'A free-product reward cannot name an accessory.', 'REWARD_PRODUCT_NOT_ELIGIBLE',
        ));
      }
      return ok(config, { success: true, data: {} });
    };
    return { productQueries, writes };
  };

  it('asks for non-accessories and words REWARD_PRODUCT_NOT_ELIGIBLE itself', async () => {
    const { productQueries, writes } = wire();
    renderPage(LoyaltyRewards);
    await waitFor(() => expect(productQueries).toHaveLength(1));
    expect(productQueries[0]).toEqual({ page: 1, per_page: 100, is_active: true, accessory: false });

    fireEvent.click(screen.getByRole('button', { name: /create reward/i }));
    const dialog = await screen.findByRole('dialog');
    await pick(dialog, 'Program', 'AquaCoins');
    await pick(dialog, 'Type', 'Free Product');
    await pick(dialog, 'Free Product', 'Water 19L');
    fireEvent.change(within(dialog).getByLabelText('Reward Name'), { target: { value: 'Free bottle' } });
    fireEvent.change(within(dialog).getByLabelText('AquaCoins Cost'), { target: { value: '500' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));

    expect(await screen.findByText(
      'A free-product reward cannot give away an accessory. Choose a water product.',
    )).toBeInTheDocument();
    expect(writes).toHaveLength(1);
    expect(writes[0]).toMatchObject({ reward_type: 'free_product', free_product_id: 2 });
    expect(toast.error).not.toHaveBeenCalled();
    expect(screen.queryByText('A free-product reward cannot name an accessory.')).toBeNull();
  });
});

describe('Corporate contracts: a bank-transfer price only for a product the backend says may have one', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  const PRICE_ROW = {
    id: 5,
    contract_id: 41,
    product_id: 7,
    product_name: "Qo'l nasosi",
    business_account_unit_price: 50000,
    cash_unit_price: 55000,
    catalogue_unit_price: 60000,
    is_prepayment_eligible: false,
    is_active: true,
    notes: '',
  };
  const CONTRACT = {
    id: 41, user_id: 77, contract_number: 'C-41', name: 'Office water', status: 'active', currency: 'UZS',
    is_active: true, tracking_mode: 'units', prices: [PRICE_ROW],
  };
  const WATER = { id: 3, name: 'Water 19L', catalogue_unit_price: 15000 };
  const PUMP = { id: 7, name: "Qo'l nasosi", catalogue_unit_price: 60000 };

  const wire = () => {
    const productQueries = [];
    const writes = [];
    api.defaults.adapter = (config) => {
      const method = config.method.toLowerCase();
      if (method === 'get' && config.url === '/admin/corporate/contracts') {
        return ok(config, { success: true, data: { items: [CONTRACT] }, meta: { total: 1 } });
      }
      if (method === 'get' && config.url === '/admin/corporate/contracts/41') {
        return ok(config, { success: true, data: { contract: CONTRACT } });
      }
      if (method === 'get' && config.url === '/admin/corporate/contracts/41/balance') {
        return ok(config, { success: true, data: { balance: { products: [], summary: {} } } });
      }
      if (method === 'get' && config.url === '/admin/products') {
        productQueries.push(config.params);
        // The backend answers the named filter; the page lists what it gets.
        const items = config.params.cash_only === false ? [WATER] : [WATER, PUMP];
        return ok(config, { success: true, data: { items }, meta: { total: items.length } });
      }
      if (method === 'put' && config.url === '/admin/corporate/contracts/41/prices') {
        writes.push(JSON.parse(config.data));
        return refuse(config, 400, validation(
          "Qo'l nasosi is sold for cash only, so it cannot have a bank-transfer price",
          'CONTRACT_BANK_PRICE_CASH_ONLY',
          { product_id: 7 },
        ));
      }
      return ok(config, { success: true, data: { items: [] } });
    };
    return { productQueries, writes };
  };

  const COPY = 'This product is sold for cash only, so it cannot have a bank-transfer price. Leave that price empty; a cash price can be set.';

  const openDrawer = async () => {
    fireEvent.click(await screen.findByRole('button', { name: 'Manage Prices' }));
    return (await screen.findByText('Manage Contract Prices')).closest('.ant-drawer-content');
  };

  it('asks which products may carry a bank price, and locks an empty one for any other', async () => {
    const { productQueries } = wire();
    renderPage(CorporateContracts);
    const drawer = await openDrawer();

    await waitFor(() => expect(productQueries).toHaveLength(2));
    expect(productQueries).toEqual(expect.arrayContaining([
      { page: 1, per_page: 100, is_active: true },
      // The bank-price list asks the guard's rule alone: an inactive product is no more cash only than an active one.
      { page: 1, per_page: 100, cash_only: false },
    ]));

    fireEvent.click(within(drawer).getByRole('button', { name: /Add Price Override/ }));
    const cards = drawer.querySelectorAll('.ant-card');
    const added = cards[cards.length - 1];
    await pick(added, 'Product', "Qo'l nasosi");

    await waitFor(() => expect(within(added).getByLabelText('Bank transfer price')).toBeDisabled());
    expect(within(added).getByText(COPY)).toBeInTheDocument();
    expect(within(added).getByLabelText('Cash price')).not.toBeDisabled();

    await pick(added, 'Product', 'Water 19L');
    await waitFor(() => expect(within(added).getByLabelText('Bank transfer price')).not.toBeDisabled());
    expect(within(added).queryByText(COPY)).toBeNull();
  });

  it('points at the refused row with the seeded copy, never a toast of the backend sentence', async () => {
    const { writes } = wire();
    renderPage(CorporateContracts);
    const drawer = await openDrawer();
    const [row] = drawer.querySelectorAll('.ant-card');
    // A stored bank price on a cash-only product stays editable, so the admin can empty it.
    await waitFor(() => expect(within(row).getByText(COPY)).toBeInTheDocument());
    expect(within(row).getByLabelText('Bank transfer price')).not.toBeDisabled();

    fireEvent.click(within(drawer).getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(writes).toHaveLength(1));
    await waitFor(() => expect(formItem(row, 'Bank transfer price')).toHaveClass('ant-form-item-has-error'));
    expect(within(row).getByText(COPY)).toBeInTheDocument();
    expect(toast.error).not.toHaveBeenCalled();
    expect(screen.queryByText(/is sold for cash only, so it cannot have a bank-transfer price$/)).toBeNull();
  });
});
