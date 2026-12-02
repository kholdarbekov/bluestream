/**
 * Product categories: the "Turi" (kind) select (spec 2026-11-18 §6.23). A category sells water or accessories; the
 * kind is fixed once the category holds products, so the select is locked there, and the backend's
 * PRODUCT_CATEGORY_KIND_LOCKED reads as the page's seeded copy (`error_kind_locked`), never as its English sentence
 * and never as a second toast. The REAL api.js interceptor and adminService run; only the wire is stubbed.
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
  useTranslation: () => ({ t: (key, opts) => (opts && opts.defaultValue) || key }),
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
            <button key={item.key} onClick={item.onClick} type="button">
              {typeof item.label === 'string' ? item.label : item.key}
            </button>
          ))}
      </div>
    ),
  };
});

let api;
let ProductCategories;

beforeAll(async () => {
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { csrf_token: 'test-csrf' } });
  api = (await import('../../services/api')).default;
  ProductCategories = (await import('../../pages/ProductCategories')).default;
});

// serialize_category_admin's rows: a water category with products, an empty one, and one holding only an inactive
// product (its list `product_count`, active products only, is 0, yet `kind_locked` is true).
const WATER = {
  id: 1, name: 'Suv', sort_order: 0, product_count: 3, kind_locked: true, is_active: true, kind: 'water',
  created_at: '2026-06-01T00:00:00Z',
};
const EMPTY = {
  id: 2, name: 'Yangi', sort_order: 1, product_count: 0, kind_locked: false, is_active: true, kind: 'water',
  created_at: '2026-06-01T00:00:00Z',
};
const RETIRED = {
  id: 3, name: 'Eski', sort_order: 2, product_count: 0, kind_locked: true, is_active: true, kind: 'water',
  created_at: '2026-06-01T00:00:00Z',
};

const ok = (config, data, status = 200) => Promise.resolve({ data, status, statusText: 'OK', headers: {}, config });
const refuse = (config, status, data) => Promise.reject(
  new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, null, {
    status, statusText: '', data, headers: {}, config,
  }),
);

const wire = ({ refusal } = {}) => {
  const saves = [];
  api.defaults.adapter = (config) => {
    const method = config.method.toLowerCase();
    if (method === 'get' && config.url === '/admin/categories') {
      return ok(config, { success: true, data: { items: [WATER, EMPTY, RETIRED] }, meta: { total: 3 } });
    }
    if (['put', 'post'].includes(method) && config.url.startsWith('/admin/categories')) {
      saves.push({ method, url: config.url, body: JSON.parse(config.data) });
      if (refusal) return refuse(config, refusal.status, refusal.body);
      return ok(config, { success: true, data: { category: EMPTY } }, method === 'post' ? 201 : 200);
    }
    return ok(config, { success: true, data: {} });
  };
  return saves;
};

const renderPage = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}><ProductCategories /></QueryClientProvider>);
};

const openEdit = async (user, row) => {
  const buttons = await screen.findAllByText('Edit Category');
  await user.click(buttons[row]);
  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(within(dialog).getByLabelText('Category Name (Uzbek)')).toBeVisible());
  return dialog;
};

// antd's Select marks itself disabled on its wrapper, not on the search input.
const selectIsDisabled = (dialog, label) => within(dialog).getByLabelText(label).closest('.ant-select')
  .classList.contains('ant-select-disabled');

describe('ProductCategories: the kind select', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it('shows each category\'s kind in the list', async () => {
    wire();
    renderPage();
    await screen.findByText('Suv');
    expect(screen.getAllByText('Water').length).toBeGreaterThanOrEqual(2);
  });

  it('creates an accessory category with the kind the admin picks', async () => {
    const saves = wire();
    const user = userEvent.setup();
    renderPage();
    await screen.findByText('Suv');
    await user.click(screen.getByRole('button', { name: /add category/i }));
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(within(dialog).getByLabelText('Category Name (Uzbek)')).toBeVisible());

    expect(selectIsDisabled(dialog, 'Kind')).toBe(false);
    await user.type(within(dialog).getByLabelText('Category Name (Uzbek)'), 'Aksessuarlar');
    await user.click(within(dialog).getByLabelText('Kind'));
    await user.click(await screen.findByTitle('Accessory'));
    await user.click(within(dialog).getByRole('button', { name: 'Create Category' }));

    await waitFor(() => expect(saves).toHaveLength(1));
    expect(saves[0]).toMatchObject({ method: 'post', url: '/admin/categories' });
    expect(saves[0].body).toMatchObject({ name: 'Aksessuarlar', kind: 'accessory' });
  });

  it('locks the kind of a category that holds products and says why', async () => {
    wire();
    const user = userEvent.setup();
    renderPage();
    const dialog = await openEdit(user, 0);

    expect(selectIsDisabled(dialog, 'Kind')).toBe(true);
    expect(within(dialog).getByText('Fixed once the category holds products.')).toBeInTheDocument();
  });

  it('locks by the published kind_locked, not the active-only product count', async () => {
    wire();
    const user = userEvent.setup();
    renderPage();
    const dialog = await openEdit(user, 2);

    expect(selectIsDisabled(dialog, 'Kind')).toBe(true);
    expect(within(dialog).getByText('Fixed once the category holds products.')).toBeInTheDocument();
  });

  it('leaves the kind of an empty category open and sends it', async () => {
    const saves = wire();
    const user = userEvent.setup();
    renderPage();
    const dialog = await openEdit(user, 1);

    expect(selectIsDisabled(dialog, 'Kind')).toBe(false);
    await user.click(within(dialog).getByLabelText('Kind'));
    await user.click(await screen.findByTitle('Accessory'));
    await user.click(within(dialog).getByRole('button', { name: 'Update Category' }));

    await waitFor(() => expect(saves).toHaveLength(1));
    expect(saves[0]).toMatchObject({ method: 'put', url: '/admin/categories/2' });
    expect(saves[0].body).toMatchObject({ kind: 'accessory' });
  });

  it('PRODUCT_CATEGORY_KIND_LOCKED reads as error_kind_locked, never as a toast of the backend sentence', async () => {
    const refusal = {
      status: 409,
      body: {
        success: false,
        error: 'CONFLICT',
        message: "A category's kind cannot change once it holds products.",
        error_code: 'PRODUCT_CATEGORY_KIND_LOCKED',
        details: { kind: 'water' },
      },
    };
    const saves = wire({ refusal });
    const user = userEvent.setup();
    renderPage();
    const dialog = await openEdit(user, 1);

    await user.click(within(dialog).getByLabelText('Kind'));
    await user.click(await screen.findByTitle('Accessory'));
    await user.click(within(dialog).getByRole('button', { name: 'Update Category' }));

    expect(await screen.findByText("A category's kind cannot be changed once it holds products.")).toBeInTheDocument();
    expect(saves).toHaveLength(1);
    expect(toast.error).not.toHaveBeenCalled();
    expect(screen.queryByText(refusal.body.message)).toBeNull();
  });
});
