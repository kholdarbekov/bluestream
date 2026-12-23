/**
 * Products page: the accessory form (spec 2026-11-18 §6.23), the stock tag and the coded refusals of a product save.
 *
 * The form draws an accessory from the backend's published answers (`is_accessory`, `stock_editable`,
 * `stock_status`; a new product from its chosen category's published `kind`), never from a rule of its own. Each
 * coded refusal reads as the page's seeded copy and never as the backend's English sentence, and api.js does not
 * toast it beside the page's message. The REAL api.js interceptor and the REAL adminService run here: only the wire is
 * stubbed (`api.defaults.adapter` stands in for the HTTP round trip).
 */
import React from 'react';
import axios, { AxiosError } from 'axios';
import toast from 'react-hot-toast';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-hot-toast', () => ({
  __esModule: true,
  default: { error: vi.fn(), success: vi.fn() },
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallbackOrOptions, maybeOptions) => {
      const fallback = typeof fallbackOrOptions === 'string' ? fallbackOrOptions : fallbackOrOptions?.defaultValue;
      const options = typeof fallbackOrOptions === 'string' ? maybeOptions : fallbackOrOptions;
      if (options && typeof fallback === 'string') {
        return fallback.replace(/{{(\w+)}}/g, (match, name) => (
          options[name] !== undefined ? String(options[name]) : match
        ));
      }
      return fallback || key;
    },
  }),
}));

// The row action menu never opens in jsdom: flatten it into real buttons (Products.editModal precedent).
vi.mock('antd', async () => {
  const actual = await vi.importActual('antd');
  return {
    ...actual,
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
  };
});

let api;
let Products;

beforeAll(async () => {
  // api.js fetches a CSRF token with the bare axios client the moment it is imported; answer it here.
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { csrf_token: 'test-csrf' } });
  api = (await import('../../services/api')).default;
  Products = (await import('../../pages/Products')).default;
});

const CATEGORIES = [
  { id: 8, name: 'Suv', is_active: true, kind: 'water' },
  { id: 9, name: 'Aksessuarlar', is_active: true, kind: 'accessory' },
];

// serialize_product_admin's row for a water product: few units left, yet in stock by its own "Alert at" (0).
const WATER = {
  id: 44,
  name: 'Aqua Element 18.9L',
  sku: 'AQUA-19',
  category_id: 8,
  price: 18000,
  base_price: 18000,
  catalogue_unit_price: 18000,
  price_change_pending: null,
  stock_quantity: 5,
  available_quantity: 5,
  stock_editable: true,
  stock_owner: 'manual',
  stock_status: 'in_stock',
  min_stock_level: 0,
  min_order_quantity: 1,
  volume: 18.9,
  status: 'active',
  is_active: true,
  is_featured: false,
  is_tryout_eligible: true,
  in_sales_stock_check: false,
  in_agent_stock_list: false,
  tracks_returnable_bottles: true,
  returnable_bottles_per_unit: 1,
  counted_on_bottle_trip: false,
  on_driver_trip: true,
  on_driver_trip_locked: 'returnable',
  cash_only: false,
  suggest_at_checkout: false,
  is_accessory: false,
  is_subscribable: true,
  price_change_eligible: true,
  click_receipt_risk: true,
  created_at: '2026-03-11T10:00:00+00:00',
  image_url: null,
  images: [],
  requires_marking_codes: false,
  fiscalization_enabled: false,
  marking_code_counts: { available: 0, reserved: 0, used: 0, archived: 0 },
  marking_codes_low_stock: false,
  missing_required_fields: [],
};

const EMPTY_WATER = {
  ...WATER, id: 45, name: 'Aqua Element 10L', sku: 'AQUA-10', stock_quantity: 0, available_quantity: 0, stock_status: 'out_of_stock',
};

// An accessory: its stock is the van-stock ledger's (`stock_owner` van_stock). 4 on hand, 3 of them promised to open
// orders: 1 left to sell, low against its "Alert at" of 3.
const PUMP = {
  ...WATER,
  id: 61,
  name: "Qo'l nasosi",
  sku: 'PUMP-1',
  category_id: 9,
  price: 60000,
  base_price: 60000,
  catalogue_unit_price: 60000,
  stock_quantity: 4,
  available_quantity: 1,
  stock_places: { on_hand: 4, warehouse: 3, on_vans: 1, in_transit: 0 },
  stock_editable: false,
  stock_owner: 'van_stock',
  stock_status: 'low_stock',
  min_stock_level: 3,
  volume: null,
  is_tryout_eligible: false,
  tracks_returnable_bottles: false,
  returnable_bottles_per_unit: 0,
  on_driver_trip: false,
  on_driver_trip_locked: null,
  cash_only: true,
  suggest_at_checkout: true,
  is_accessory: true,
  is_subscribable: false,
  price_change_eligible: false,
  click_receipt_risk: false,
};

const ok = (config, data) => Promise.resolve({ data, status: 200, statusText: 'OK', headers: {}, config });
const refuse = (config, status, data) => Promise.reject(
  new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, null, {
    status, statusText: '', data, headers: {}, config,
  }),
);

// The admin routes the page calls, answered as the backend does. A save answers `refusal` when one is given.
const wire = ({ refusal, rows = [WATER, EMPTY_WATER, PUMP] } = {}) => {
  const saves = [];
  api.defaults.adapter = (config) => {
    const method = config.method.toLowerCase();
    if (method === 'get' && config.url === '/admin/categories') {
      return ok(config, { success: true, data: { items: CATEGORIES } });
    }
    if (method === 'get' && config.url === '/admin/products') {
      return ok(config, { success: true, data: { items: rows }, meta: { total: rows.length } });
    }
    if (['put', 'post'].includes(method) && config.url.startsWith('/admin/products')) {
      saves.push({ method, url: config.url, body: JSON.parse(config.data) });
      if (refusal) return refuse(config, refusal.status, refusal.body);
      return ok(config, { success: true, data: { product: PUMP } });
    }
    return ok(config, { success: true, data: { items: [], total: 0 } });
  };
  return saves;
};

const renderPage = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}><Products /></QueryClientProvider>);
};

// Open the edit modal of the n-th row (WATER, EMPTY_WATER, PUMP).
const openEdit = async (user, row) => {
  const buttons = await screen.findAllByText('Edit Product');
  await user.click(buttons[row]);
  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(within(dialog).getByLabelText('Stock Quantity')).toBeVisible());
  return dialog;
};

describe('Products page: the stock column reads stock_status', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it('shows the number its published status judges, coloured by it, and counts the low tile from it, never by "≤ 10"', async () => {
    wire();
    renderPage();
    await screen.findByText("Qo'l nasosi");

    const stockTag = (value) => screen.getAllByText(String(value)).find((el) => el.classList.contains('ant-tag'));
    expect(stockTag(5)).toHaveClass('ant-tag-green');
    expect(stockTag(0)).toHaveClass('ant-tag-red');
    // The pump's tag is its 1 left to sell (`available_quantity`), never its 4 on hand.
    expect(stockTag(1)).toHaveClass('ant-tag-orange');
    expect(screen.queryAllByText('4').some((el) => el.classList.contains('ant-tag'))).toBe(false);

    // Low or out, by the backend's answer: the pump and the empty 10 L; the 18.9 L with 5 left is in stock.
    const tile = screen.getByText('Low Stock Items').closest('.ant-statistic');
    expect(within(tile).getByText('2')).toBeInTheDocument();
  });
});

describe('Products page: where an accessory is', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it('names the tag "to sell" and shows the units on hand beside it, in the list and in the details', async () => {
    const MOVING = { ...PUMP, id: 63, name: 'Moving pump', sku: 'PUMP-3', stock_places: { on_hand: 6, warehouse: 3, on_vans: 1, in_transit: 2 } };
    wire({ rows: [WATER, PUMP, MOVING] });
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Qo'l nasosi");

    const rowOf = (name) => within(screen.getByText(name).closest('tr'));
    expect(rowOf("Qo'l nasosi").getByText('left to sell')).toBeInTheDocument();
    expect(rowOf("Qo'l nasosi").getByText('4 on hand: warehouse 3, vans 1')).toBeInTheDocument();
    expect(rowOf('Moving pump').getByText('6 on hand: warehouse 3, vans 1, between vans 2')).toBeInTheDocument();
    // Water has one number.
    expect(rowOf('Aqua Element 18.9L').queryByText('left to sell')).toBeNull();
    expect(rowOf('Aqua Element 18.9L').queryByText(/on hand/)).toBeNull();

    // The details say the same two numbers, not a different one under the same label.
    await user.click(screen.getAllByText('View Details')[1]);
    const details = within(await screen.findByRole('dialog'));
    const stock = details.getByText('Stock', { selector: '.ant-descriptions-item-label, .ant-descriptions-item-label *' }).closest('tr, .ant-descriptions-item');
    expect(stock.textContent).toContain('1left to sell4 on hand: warehouse 3, vans 1');
  });
});

describe('Products page: an over-promised accessory (owner-decisions O17)', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it('shows 0 in the Stock tag and a second line naming the units promised beyond stock, never a negative number', async () => {
    const OVER = {
      ...PUMP, id: 62, name: 'Over pump', sku: 'PUMP-2', available_quantity: 0, over_promised: 2, stock_status: 'out_of_stock',
    };
    wire({ rows: [OVER] });
    renderPage();
    await screen.findByText('Over pump');

    const tag = screen.getAllByText('0').find((el) => el.classList.contains('ant-tag'));
    expect(tag).toHaveClass('ant-tag-red');
    expect(screen.getByText('2 promised beyond stock')).toBeInTheDocument();
    expect(screen.queryByText('-2')).toBeNull();
  });
});

describe('Products page: the accessory form (§6.23)', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it('edits an accessory without volume, cash only ticked, try-out locked off and the stock on the Van stock page', async () => {
    const saves = wire();
    const user = userEvent.setup();
    renderPage();
    const dialog = await openEdit(user, 2);

    expect(within(dialog).queryByLabelText('Volume')).toBeNull();
    const cashOnly = within(dialog).getByLabelText('Cash only');
    expect(cashOnly).toBeChecked();
    expect(within(dialog).getByText('Not shown to customers')).toBeInTheDocument();
    const tryout = within(dialog).getByLabelText('Try-out Eligible');
    expect(tryout).not.toBeChecked();
    expect(tryout).toBeDisabled();
    expect(within(dialog).getByLabelText('Suggest at checkout')).toBeChecked();
    expect(within(dialog).getByLabelText('Alert at')).toHaveValue('3');
    expect(within(dialog).getByLabelText('Stock Quantity')).toBeDisabled();
    expect(within(dialog).getByText('Managed on the Van stock page')).toBeInTheDocument();
    // The fiscal block is collapsed until the admin opens it.
    const fiscalHeader = within(dialog).getByRole('button', { name: /Fiscal Profile/ });
    expect(fiscalHeader).toHaveAttribute('aria-expanded', 'false');

    await user.click(within(dialog).getByLabelText('Suggest at checkout'));
    await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

    await waitFor(() => expect(saves).toHaveLength(1));
    expect(saves[0]).toMatchObject({ method: 'put', url: '/admin/products/61' });
    expect(saves[0].body).toMatchObject({
      cash_only: true,
      suggest_at_checkout: false,
      min_stock_level: 3,
      is_tryout_eligible: false,
    });
    // The van-stock number is the backend's: an echo of the 4 the modal opened with would be refused once a delivery
    // moved it, so it is never sent.
    expect(saves[0].body).not.toHaveProperty('stock_quantity');
  });

  it('keeps the water form: volume, an editable stock and no accessory fields', async () => {
    wire();
    const user = userEvent.setup();
    renderPage();
    const dialog = await openEdit(user, 0);

    expect(within(dialog).getByLabelText('Volume')).toBeInTheDocument();
    expect(within(dialog).getByLabelText('Stock Quantity')).not.toBeDisabled();
    expect(within(dialog).queryByText('Managed on the Van stock page')).toBeNull();
    expect(within(dialog).queryByLabelText('Cash only')).toBeNull();
    expect(within(dialog).queryByLabelText('Suggest at checkout')).toBeNull();
    expect(within(dialog).queryByLabelText('Alert at')).toBeNull();
    expect(within(dialog).getByLabelText('Try-out Eligible')).not.toBeDisabled();
    expect(within(dialog).getByLabelText('Barcode')).toBeVisible();
  });

  it('locks a marking-code product\'s stock while its switch is on, and frees it the moment the switch goes off', async () => {
    const saves = wire();
    const user = userEvent.setup();
    const original = { ...WATER };
    Object.assign(WATER, { requires_marking_codes: true, stock_editable: false, stock_owner: 'marking_codes' });
    try {
      renderPage();
      const dialog = await openEdit(user, 0);
      const stock = within(dialog).getByLabelText('Stock Quantity');
      const derived = 'Derived from available marking codes — add or manage codes to change it.';
      expect(stock).toBeDisabled();
      expect(within(dialog).getByText(derived)).toBeInTheDocument();

      await user.click(within(dialog).getByLabelText('Requires Marking Codes'));
      await waitFor(() => expect(stock).not.toBeDisabled());
      expect(within(dialog).queryByText(derived)).toBeNull();
      await user.clear(stock);
      await user.type(stock, '12');
      await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

      await waitFor(() => expect(saves).toHaveLength(1));
      expect(saves[0].body).toMatchObject({ requires_marking_codes: false, stock_quantity: 12 });
    } finally {
      Object.assign(WATER, original);
    }
  });

  it('creates an accessory from its category: cash only ticked, try-out off and locked, stock 0, no volume', async () => {
    const saves = wire();
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Qo'l nasosi");
    await user.click(screen.getByRole('button', { name: /Add Product/ }));
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(within(dialog).getByLabelText('Product name')).toBeVisible());

    await user.click(within(dialog).getByLabelText('Category'));
    await user.click(await screen.findByTitle('Aksessuarlar'));

    await waitFor(() => expect(within(dialog).queryByLabelText('Volume')).toBeNull());
    expect(within(dialog).getByLabelText('Cash only')).toBeChecked();
    const tryout = within(dialog).getByLabelText('Try-out Eligible');
    expect(tryout).not.toBeChecked();
    expect(tryout).toBeDisabled();
    expect(within(dialog).getByLabelText('Stock Quantity')).toBeDisabled();
    expect(within(dialog).getByLabelText('Stock Quantity')).toHaveValue('0');
    expect(within(dialog).getByText('Managed on the Van stock page')).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText('Product name'), 'Dastak');
    await user.type(within(dialog).getByLabelText('SKU'), 'HANDLE-1');
    await user.type(within(dialog).getByLabelText('Price'), '15000');
    await user.click(within(dialog).getByLabelText('Status'));
    await user.click(await screen.findByTitle('active'));
    await user.click(within(dialog).getByRole('button', { name: 'Create Product' }));

    await waitFor(() => expect(saves).toHaveLength(1));
    expect(saves[0]).toMatchObject({ method: 'post', url: '/admin/products' });
    expect(saves[0].body).toMatchObject({
      category_id: 9,
      cash_only: true,
      is_tryout_eligible: false,
    });
    expect(saves[0].body).not.toHaveProperty('volume');
    // A new accessory starts at 0 by ProductService's create default; the locked field is not sent.
    expect(saves[0].body).not.toHaveProperty('stock_quantity');
  });

  it('gives try-out back when the admin switches a new product from an accessory category to water', async () => {
    wire();
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Qo'l nasosi");
    await user.click(screen.getByRole('button', { name: /Add Product/ }));
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(within(dialog).getByLabelText('Product name')).toBeVisible());

    await user.click(within(dialog).getByLabelText('Category'));
    await user.click(await screen.findByTitle('Aksessuarlar'));
    await waitFor(() => expect(within(dialog).getByLabelText('Try-out Eligible')).toBeDisabled());
    expect(within(dialog).getByLabelText('Try-out Eligible')).not.toBeChecked();

    await user.click(within(dialog).getByLabelText('Category'));
    await user.click(await screen.findByTitle('Suv'));

    await waitFor(() => expect(within(dialog).getByLabelText('Try-out Eligible')).not.toBeDisabled());
    expect(within(dialog).getByLabelText('Try-out Eligible')).toBeChecked();
    expect(within(dialog).getByLabelText('Volume')).toBeInTheDocument();
  });
});

const conflict = (code, message, details) => ({
  status: 409,
  body: { success: false, error: 'CONFLICT', message, error_code: code, ...(details ? { details } : {}) },
});
const invalid = (code, message) => ({
  status: 400,
  body: { success: false, error: 'VALIDATION_ERROR', message, error_code: code },
});

const REFUSALS = [
  {
    name: 'PRODUCT_STOCK_NOT_ZERO',
    refusal: conflict('PRODUCT_STOCK_NOT_ZERO', 'Set the stock to 0 first.', { reason: 'stock' }),
    localized: 'Set the stock to 0 and close its open orders before moving a product into Accessories. Record a receipt on the Van stock page afterwards.',
  },
  ...[
    ['live_subscription', 'This product is on an active, paused or trial subscription, so it cannot be made cash only or moved into Accessories.'],
    ['open_non_cash_order', 'This product is on an open order that is not paid in cash, so it cannot be made cash only or moved into Accessories.'],
    ['pending_price_change', 'A scheduled price change holds this product, so it cannot be made cash only or moved into Accessories.'],
    ['fiscalization_off', 'Cash only can be switched off only once fiscalization is on for this product.'],
  ].map(([reason, localized]) => ({
    name: `PRODUCT_FACT_CHANGE_BLOCKED (${reason})`,
    refusal: conflict('PRODUCT_FACT_CHANGE_BLOCKED', 'Blocked.', { reason }),
    localized,
  })),
  {
    name: 'PRODUCT_NAMED_BY_REWARD',
    refusal: conflict('PRODUCT_NAMED_BY_REWARD', 'A reward names it.'),
    localized: 'An active free-product reward gives this product away, so it cannot be moved into Accessories. Switch the reward off or give it another product first.',
  },
  {
    name: 'PRODUCT_STOCK_MANAGED_BY_VAN_STOCK',
    refusal: conflict('PRODUCT_STOCK_MANAGED_BY_VAN_STOCK', 'Managed by van stock.'),
    localized: 'An accessory\'s stock is managed on the Van stock page. Record a receipt, a load or a count there.',
  },
  {
    name: 'PRODUCT_ACCESSORY_TRYOUT',
    refusal: invalid('PRODUCT_ACCESSORY_TRYOUT', 'No try-out.'),
    localized: 'An accessory cannot be a try-out product.',
  },
  {
    name: 'PRODUCT_ACCESSORY_RETURNABLE',
    refusal: invalid('PRODUCT_ACCESSORY_RETURNABLE', 'Not returnable.'),
    localized: 'An accessory cannot track returnable bottles.',
  },
  {
    name: 'PRODUCT_COUNTED_TWICE',
    refusal: invalid('PRODUCT_COUNTED_TWICE', 'Counted twice.'),
    localized: 'An accessory is counted on the van, so it cannot also be counted on the driver\'s trip.',
  },
];

describe('Products page: a refused product save reads as its seeded copy', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it.each(REFUSALS)('$name shows only the page\'s copy, never a toast of the backend sentence', async ({ refusal, localized }) => {
    const saves = wire({ refusal });
    const user = userEvent.setup();
    renderPage();
    const dialog = await openEdit(user, 2);

    await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

    expect(await screen.findByText(localized)).toBeInTheDocument();
    expect(saves).toHaveLength(1);
    expect(toast.error).not.toHaveBeenCalled();
    expect(screen.queryByText(refusal.body.message)).toBeNull();
  });
});
