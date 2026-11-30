/**
 * Products page: the "Counted on the driver's trip" switch draws the backend's published answer.
 *
 * The rows are the recorded admin payloads (tests/fixtures/trip_lines/admin_product_*.json, written by the
 * backend's own serializer). The REAL api.js and adminService run; only the wire is stubbed.
 */
import React from 'react';
import axios, { AxiosError } from 'axios';
import toast from 'react-hot-toast';
import returnableFixture from '../../../../tests/fixtures/trip_lines/admin_product_returnable.json';
import oneWayFixture from '../../../../tests/fixtures/trip_lines/admin_product_one_way.json';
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
          // eslint-disable-next-line security/detect-object-injection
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

// The recorded rows carry no sku or volume, which the edit form requires.
const RETURNABLE = { ...returnableFixture.response, sku: 'AQUA-19', volume: 18.9 };
const ONE_WAY = { ...oneWayFixture.response, sku: 'AQUA-10', volume: 10 };

const ok = (config, data) => Promise.resolve({ data, status: 200, statusText: 'OK', headers: {}, config });
const refuse = (config, status, data) => Promise.reject(
  new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, null, {
    status, statusText: '', data, headers: {}, config,
  }),
);

// The admin routes the page calls; the save of the product is answered with `answer` (default 200).
const wire = (product, answer) => {
  const saves = [];
  api.defaults.adapter = (config) => {
    const method = config.method.toLowerCase();
    if (method === 'get' && config.url === '/admin/categories') {
      return ok(config, { success: true, data: { items: [{ id: 1, name: 'Water', is_active: true }] } });
    }
    if (method === 'get' && config.url === '/admin/products') {
      return ok(config, { success: true, data: { items: [product] }, meta: { total: 1 } });
    }
    if (method === 'put' && config.url === `/admin/products/${product.id}`) {
      saves.push(JSON.parse(config.data));
      if (answer) return refuse(config, answer.status, answer.body);
      return ok(config, { success: true, data: product });
    }
    return ok(config, { success: true, data: { items: [], total: 0 } });
  };
  return saves;
};

const SETTING = "Counted on the driver's trip";

const openEdit = async (user) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}><Products /></QueryClientProvider>);
  const [editButton] = await screen.findAllByText('Edit Product');
  await user.click(editButton);
  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(within(dialog).getByLabelText(SETTING)).toBeVisible());
  return dialog;
};

describe('Products page: counted on the driver trip', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it('shows the returnable product on the trip, locked, and never sends the setting', async () => {
    const saves = wire(RETURNABLE);
    const user = userEvent.setup();
    const dialog = await openEdit(user);

    const setting = within(dialog).getByLabelText(SETTING);
    expect(setting).toBeChecked();
    expect(setting).toBeDisabled();
    expect(within(dialog).getByText('A returnable bottle is always counted on the trip.')).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));
    await waitFor(() => expect(saves).toHaveLength(1));
    expect(saves[0]).not.toHaveProperty('counted_on_bottle_trip');
    expect(saves[0]).toMatchObject({ tracks_returnable_bottles: true, returnable_bottles_per_unit: 1 });
  });

  it('lets a one-way product be switched and sends it', async () => {
    const saves = wire(ONE_WAY);
    const user = userEvent.setup();
    const dialog = await openEdit(user);

    const setting = within(dialog).getByLabelText(SETTING);
    expect(setting).toBeChecked();
    expect(setting).toBeEnabled();
    expect(within(dialog).queryByText('A returnable bottle is always counted on the trip.')).toBeNull();

    await user.click(setting);
    await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));
    await waitFor(() => expect(saves).toHaveLength(1));
    expect(saves[0].counted_on_bottle_trip).toBe(false);
  });

  it('does not relock while the returnability switch is toggled in the form', async () => {
    const saves = wire(ONE_WAY);
    const user = userEvent.setup();
    const dialog = await openEdit(user);

    await user.click(within(dialog).getByLabelText('Tracks Returnable Bottles'));

    const setting = within(dialog).getByLabelText(SETTING);
    expect(setting).toBeEnabled();
    expect(setting).toBeChecked();
    expect(within(dialog).queryByText('A returnable bottle is always counted on the trip.')).toBeNull();
    expect(saves).toHaveLength(0);
  });

  it('shows a new product the switch unlocked', async () => {
    wire(ONE_WAY);
    const user = userEvent.setup();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={queryClient}><Products /></QueryClientProvider>);
    await user.click(await screen.findByRole('button', { name: /Add Product/ }));
    const dialog = await screen.findByRole('dialog');
    const setting = await within(dialog).findByLabelText(SETTING);
    expect(setting).toBeEnabled();
    expect(setting).not.toBeChecked();
  });

  it('lists the open trips when a returnability change is blocked', async () => {
    const saves = wire(ONE_WAY, {
      status: 409,
      body: {
        success: false,
        error: 'CONFLICT',
        message: 'Close every open bottle trip before changing whether this product is counted on the trip.',
        error_code: 'TRIP_UNIT_SETTING_BLOCKED',
        details: { open_trips: [{ session_id: 9, session_ref: 'a1b2c3d4e5', driver_user_id: 3, driver_name: 'Aziz' }] },
      },
    });
    const user = userEvent.setup();
    const dialog = await openEdit(user);

    await user.click(within(dialog).getByLabelText('Tracks Returnable Bottles'));
    await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

    expect(await screen.findByText('Close these open trips first: Aziz (#a1b2c3d4)')).toBeInTheDocument();
    expect(saves).toHaveLength(1);
    expect(toast.error).not.toHaveBeenCalled();
  });
});
