import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { message } from 'antd';

import Products from '../../pages/Products';
import adminService from '../../services/adminService';

vi.mock('../../services/adminService');
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallbackOrOptions, maybeOptions) => {
      const fallback =
        typeof fallbackOrOptions === 'string'
          ? fallbackOrOptions
          : fallbackOrOptions?.defaultValue;
      const options =
        typeof fallbackOrOptions === 'string'
          ? maybeOptions
          : fallbackOrOptions;

      if (options && typeof fallback === 'string') {
        return fallback.replace(/{{(\w+)}}/g, (match, name) =>
          options[name] !== undefined ? String(options[name]) : match
        );
      }
      return fallback || key;
    },
  }),
}));

// The row action menu never opens in jsdom, so flatten it into real buttons —
// otherwise "Edit Product" is unreachable and none of this can be driven.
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

const createWrapper = () => {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  });

  return ({ children }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
};

// Mirrors serialize_product_admin's payload for one row. Every key the edit
// modal needs must be present here, because the whole bug class is the modal
// failing to read a field the API already sends.
const productRow = (overrides = {}) => ({
  id: 44,
  name: 'Aqua Element 18.9L',
  sku: 'AQUA-19',
  category_id: 8,
  price: 18000,
  base_price: 18000,
  catalogue_unit_price: 18000,
  price_change_pending: null,
  stock_quantity: 24,
  min_order_quantity: 1,
  volume: 18.9,
  status: 'active',
  is_active: true,
  is_featured: false,
  is_tryout_eligible: true,
  in_sales_stock_check: false,
  // The backend's answer to "is this on the agent's list", published beside the
  // column it is derived from (serialize_product_admin). The tag reads THIS.
  in_agent_stock_list: false,
  tracks_returnable_bottles: true,
  returnable_bottles_per_unit: 1,
  // The backend's published answer: a returnable bottle is always on the trip, locked.
  on_driver_trip: true,
  on_driver_trip_locked: 'returnable',
  created_at: '2026-03-11T10:00:00+00:00',
  image_url: null,
  images: [],
  barcode: '4780011111111',
  spic: 'SPIC-19L',
  package_code: 'PACK-19L',
  units: 'pcs',
  vat_percent: 12,
  fiscalization_enabled: true,
  requires_marking_codes: false,
  marking_code_counts: { available: 3, reserved: 1, used: 4, archived: 0 },
  marking_codes_low_stock: false,
  marking_codes_low_stock_threshold: 10,
  missing_required_fields: [],
  ...overrides,
});

const mockProducts = (overrides) => {
  adminService.getProducts.mockResolvedValue({
    data: { items: [productRow(overrides)] },
    meta: { total: 1 },
  });
};

const openEditModal = async (user) => {
  render(<Products />, { wrapper: createWrapper() });

  await waitFor(() => {
    expect(adminService.getProducts).toHaveBeenCalled();
  });

  // The dropdown item and the detail-modal button share this label; the modal
  // title is "Edit Product - <name>", so an exact match hits only the buttons.
  const [editButton] = await screen.findAllByText('Edit Product');
  await user.click(editButton);

  return screen.findByRole('dialog');
};

describe('Products edit modal', () => {
  beforeEach(() => {
    vi.clearAllMocks();

    adminService.getCategories.mockResolvedValue({
      data: { items: [{ id: 8, name: 'Water', is_active: true }] },
    });

    mockProducts();

    adminService.updateProduct.mockResolvedValue({
      success: true,
      data: { product: productRow() },
    });
  });

  it('pre-fills the SKU from the product row', async () => {
    const user = userEvent.setup();

    const dialog = await openEditModal(user);

    expect(within(dialog).getByLabelText('SKU')).toHaveValue('AQUA-19');
  });

  it('submits an unmodified stock change without the admin retyping any field', async () => {
    const user = userEvent.setup();

    const dialog = await openEditModal(user);
    const stockInput = within(dialog).getByLabelText('Stock Quantity');
    await user.clear(stockInput);
    await user.type(stockInput, '77');
    await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

    await waitFor(() => {
      expect(adminService.updateProduct).toHaveBeenCalledWith(
        44,
        expect.objectContaining({ sku: 'AQUA-19', stock_quantity: 77 }),
      );
    });
  });

  it('locks the stock field for a marking-code product, whose stock is derived', async () => {
    const user = userEvent.setup();
    mockProducts({ requires_marking_codes: true });

    const dialog = await openEditModal(user);

    expect(within(dialog).getByLabelText('Stock Quantity')).toBeDisabled();
    expect(within(dialog).getByLabelText('SKU')).toBeEnabled();
  });

  it('shows the derived code count as stock for a marking-code product', async () => {
    const user = userEvent.setup();
    // What serialize_product_admin sends for a marking-code product whose stored column is stale (486, as on prod)
    // while its pool holds 2: `stock_quantity` IS the pool, and the Stock tag's `available_quantity` is that same
    // published number, never the column (pinned at the route by
    // tests/integration/test_admin_water_only_pickers_api.py::test_a_marking_code_product_shows_its_pool_not_the_stale_column).
    // The payload carries no column figure at all, so the stale 486 can only be absent here.
    mockProducts({ requires_marking_codes: true, stock_quantity: 2, available_quantity: 2,
                   stock_owner: 'marking_codes', stock_editable: false, stock_status: 'in_stock',
                   marking_code_counts: { available: 2, reserved: 0, used: 0, archived: 0 } });

    render(<Products />, { wrapper: createWrapper() });
    await waitFor(() => expect(adminService.getProducts).toHaveBeenCalled());

    const row = (await screen.findByText('Aqua Element 18.9L')).closest('tr');
    // The Stock column and the Fiscal column's "Available codes" figure read the same derived number: the tag shows
    // the pool (2), and nothing in the row shows the stale column.
    const stockTag = [...row.querySelectorAll('.ant-tag')].find((tag) => /^\d+$/.test(tag.textContent));
    expect(stockTag?.textContent).toBe('2');
    expect(within(row).getByText(/Available codes/).textContent).toContain('2');
    expect(within(row).queryByText('486')).toBeNull();

    const [editButton] = await screen.findAllByText('Edit Product');
    await user.click(editButton);
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText('Stock Quantity')).toBeDisabled();
  });

  it('says why the server refused a photo, and does not save the product', async () => {
    mockProducts();
    adminService.uploadImage.mockRejectedValue({
      response: { status: 400, data: { data: { error_code: 'IMAGE_TOO_MANY_PIXELS', details: { max_megapixels: 25 } } } },
    });
    const shown = vi.spyOn(message, 'error').mockImplementation(() => {});
    const user = userEvent.setup();
    const dialog = await openEditModal(user);

    await user.upload(
      dialog.querySelector('input[type="file"]'),
      new File(['png'], 'pump.png', { type: 'image/png' }),
    );
    await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

    await waitFor(() => expect(shown).toHaveBeenCalledWith(
      'This photo has too many pixels. The limit is 25 megapixels. Make it smaller and try again.',
    ));
    expect(adminService.updateProduct).not.toHaveBeenCalled();
    shown.mockRestore();
  });

  // The two returnable-bottle columns are two halves of ONE fact, and the API
  // now resolves them together (_resolve_returnable_bottle_config): the flag
  // off forces the number to 0, the flag on with a zero number is a 400. The
  // form must not be able to express what the API will reject -- an order of
  // 3x19L + 4x10L booked SEVEN bottles onto a customer because the 10 L SKU
  // carried tracks=true/per_unit=1.
  describe('returnable-bottle controls are one coupled fact', () => {
    it('disables the per-unit number while the product does not track bottles', async () => {
      const user = userEvent.setup();
      mockProducts({ tracks_returnable_bottles: false, returnable_bottles_per_unit: 0 });

      const dialog = await openEditModal(user);

      expect(within(dialog).getByLabelText('Returnable Bottles Per Unit')).toBeDisabled();
    });

    it('enables the per-unit number while the product does track bottles', async () => {
      const user = userEvent.setup();

      const dialog = await openEditModal(user);

      expect(within(dialog).getByLabelText('Returnable Bottles Per Unit')).toBeEnabled();
    });

    it('zeroes the per-unit number when the admin switches tracking off', async () => {
      const user = userEvent.setup();

      const dialog = await openEditModal(user);
      const perUnit = within(dialog).getByLabelText('Returnable Bottles Per Unit');
      expect(perUnit).toHaveValue('1.00');

      await user.click(within(dialog).getByLabelText('Tracks Returnable Bottles'));

      // No live number left behind an off switch -- that stale value is what
      // OrderEditService's cascade used to multiply.
      await waitFor(() => expect(perUnit).toHaveValue('0.00'));
      expect(perUnit).toBeDisabled();
    });

    it('submits the cleared pair so the product stops booking bottles', async () => {
      const user = userEvent.setup();

      const dialog = await openEditModal(user);
      await user.click(within(dialog).getByLabelText('Tracks Returnable Bottles'));
      await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

      await waitFor(() => {
        expect(adminService.updateProduct).toHaveBeenCalledWith(
          44,
          expect.objectContaining({
            tracks_returnable_bottles: false,
            returnable_bottles_per_unit: 0,
          }),
        );
      });
    });
  });

  describe('count on the driver bottle trip', () => {
    const SETTING = "Counted on the driver's trip";

    // The PUT body the edit modal sends for productRow(NON_RETURNABLE): every field the form holds, from the row.
    const NON_RETURNABLE = {
      tracks_returnable_bottles: false,
      returnable_bottles_per_unit: 0,
      on_driver_trip: false,
      on_driver_trip_locked: null,
    };
    const COUNTED = { ...NON_RETURNABLE, counted_on_bottle_trip: true, on_driver_trip: true };
    const editBody = (overrides) => ({
      name: 'Aqua Element 18.9L',
      sku: 'AQUA-19',
      volume: 18.9,
      category_id: 8,
      status: 'active',
      price: 18000,
      stock_quantity: 24,
      min_order_quantity: 1,
      is_tryout_eligible: true,
      tracks_returnable_bottles: false,
      returnable_bottles_per_unit: 0,
      counted_on_bottle_trip: false,
      in_sales_stock_check: false,
      is_featured: false,
      barcode: '4780011111111',
      spic: 'SPIC-19L',
      package_code: 'PACK-19L',
      units: 'pcs',
      vat_percent: 12,
      fiscalization_enabled: true,
      requires_marking_codes: false,
      images: [],
      ...overrides,
    });
    // Shown = in the page, with no ancestor styled out of view.
    const settingShown = (dialog) => {
      const control = within(dialog).queryByLabelText(SETTING);
      if (control === null) return false;
      for (let el = control; el; el = el.parentElement) {
        if (window.getComputedStyle(el).display === 'none') return false;
      }
      return true;
    };

    it('shows the setting for a non-returnable product and sends it ticked', async () => {
      const user = userEvent.setup();
      mockProducts(NON_RETURNABLE);

      const dialog = await openEditModal(user);
      expect(within(dialog).getByLabelText(SETTING)).not.toBeChecked();
      await user.click(within(dialog).getByLabelText(SETTING));
      await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

      await waitFor(() => expect(adminService.updateProduct).toHaveBeenCalledTimes(1));
      expect(adminService.updateProduct).toHaveBeenCalledWith(44, editBody({ counted_on_bottle_trip: true }));
    });

    it('sends the setting unticked when the admin unticks a counted product', async () => {
      const user = userEvent.setup();
      mockProducts(COUNTED);

      const dialog = await openEditModal(user);
      expect(within(dialog).getByLabelText(SETTING)).toBeChecked();
      await user.click(within(dialog).getByLabelText(SETTING));
      await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

      await waitFor(() => expect(adminService.updateProduct).toHaveBeenCalledTimes(1));
      expect(adminService.updateProduct).toHaveBeenCalledWith(44, editBody({ counted_on_bottle_trip: false }));
    });

    // The page holds no copy of the returnability rule: it draws the backend's on_driver_trip(_locked).
    it('shows a returnable product on the trip, locked', async () => {
      const user = userEvent.setup();

      const dialog = await openEditModal(user);

      expect(settingShown(dialog)).toBe(true);
      expect(within(dialog).getByLabelText(SETTING)).toBeChecked();
      expect(within(dialog).getByLabelText(SETTING)).toBeDisabled();
    });

    it('keeps the setting shown while the admin switches Tracks Returnable Bottles on and off', async () => {
      const user = userEvent.setup();
      mockProducts(NON_RETURNABLE);

      const dialog = await openEditModal(user);
      expect(settingShown(dialog)).toBe(true);

      await user.click(within(dialog).getByLabelText('Tracks Returnable Bottles'));
      await waitFor(() => expect(within(dialog).getByLabelText('Tracks Returnable Bottles')).toBeChecked());
      expect(settingShown(dialog)).toBe(true);

      await user.click(within(dialog).getByLabelText('Tracks Returnable Bottles'));
      await waitFor(() => expect(within(dialog).getByLabelText('Tracks Returnable Bottles')).not.toBeChecked());
      expect(settingShown(dialog)).toBe(true);
      expect(within(dialog).getByLabelText(SETTING)).not.toBeChecked();
    });

    // A counted product the admin makes returnable: the setting stays on screen after the untick, and the PUT carries
    // the untick, or the backend keeps the stored tick and refuses TRIP_UNIT_ON_RETURNABLE.
    it('sends the untick of a counted product the admin makes returnable', async () => {
      const user = userEvent.setup();
      mockProducts(COUNTED);

      const dialog = await openEditModal(user);
      await user.click(within(dialog).getByLabelText('Tracks Returnable Bottles'));
      expect(settingShown(dialog)).toBe(true);
      await user.click(within(dialog).getByLabelText(SETTING));
      await waitFor(() => expect(within(dialog).getByLabelText(SETTING)).not.toBeChecked());
      expect(settingShown(dialog)).toBe(true);
      await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

      await waitFor(() => expect(adminService.updateProduct).toHaveBeenCalledTimes(1));
      expect(adminService.updateProduct).toHaveBeenCalledWith(44, editBody({
        tracks_returnable_bottles: true,
        returnable_bottles_per_unit: 1,
        counted_on_bottle_trip: false,
      }));
    });

    it('lists the open trips when the save is refused', async () => {
      const user = userEvent.setup();
      mockProducts(NON_RETURNABLE);
      adminService.updateProduct.mockRejectedValue({
        response: {
          status: 409,
          data: {
            success: false,
            message: 'Close every open bottle trip before changing whether this product is counted on the trip.',
            error_code: 'TRIP_UNIT_SETTING_BLOCKED',
            details: { open_trips: [{ session_id: 9, session_ref: 'a1b2c3d4e5', driver_user_id: 3, driver_name: 'Aziz' }] },
          },
        },
      });

      const dialog = await openEditModal(user);
      await user.click(within(dialog).getByLabelText(SETTING));
      await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

      expect(await screen.findByText('Close these open trips first: Aziz (#a1b2c3d4)')).toBeInTheDocument();
    });

    it('explains a refused returnable change', async () => {
      const user = userEvent.setup();
      // A counted product the admin makes returnable: the page sends both and the backend refuses.
      mockProducts(COUNTED);
      adminService.updateProduct.mockRejectedValue({
        response: {
          status: 400,
          data: {
            success: false,
            message: 'A product counted on the bottle trip cannot be a returnable bottle.',
            error_code: 'TRIP_UNIT_ON_RETURNABLE',
          },
        },
      });

      const dialog = await openEditModal(user);
      await user.click(within(dialog).getByLabelText('Tracks Returnable Bottles'));
      expect(settingShown(dialog)).toBe(true);
      await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

      await waitFor(() => expect(adminService.updateProduct).toHaveBeenCalledTimes(1));
      expect(adminService.updateProduct).toHaveBeenCalledWith(44, editBody({
        tracks_returnable_bottles: true,
        returnable_bottles_per_unit: 1,
        counted_on_bottle_trip: true,
      }));
      expect(
        await screen.findByText('Untick the trip setting before making a product returnable.'),
      ).toBeInTheDocument();
    });

    // The create modal: a new non-returnable product, the setting ticked or left as it opens (off).
    it.each([
      ['ticked', true, true],
      ['left as it opens', false, false],
    ])('the create modal sends the setting %s', async (_label, tick, expected) => {
      const user = userEvent.setup();
      adminService.createProduct.mockResolvedValue({ success: true, data: { product: productRow() } });
      render(<Products />, { wrapper: createWrapper() });
      await waitFor(() => expect(adminService.getProducts).toHaveBeenCalled());
      await user.click(await screen.findByRole('button', { name: /Add Product/ }));
      const dialog = await screen.findByRole('dialog');

      await user.type(within(dialog).getByLabelText('Product name'), '10 Litr suv');
      await user.type(within(dialog).getByLabelText('SKU'), 'AQUA-10');
      await user.type(within(dialog).getByLabelText('Volume'), '10');
      await user.click(within(dialog).getByLabelText('Category'));
      await user.click(await screen.findByTitle('Water'));
      await user.click(within(dialog).getByLabelText('Status'));
      await user.click(await screen.findByTitle('active'));
      await user.type(within(dialog).getByLabelText('Price'), '9000');
      await user.type(within(dialog).getByLabelText('Stock Quantity'), '30');
      expect(within(dialog).getByLabelText(SETTING)).not.toBeChecked();
      if (tick) await user.click(within(dialog).getByLabelText(SETTING));
      await user.click(within(dialog).getByRole('button', { name: 'Create Product' }));

      await waitFor(() => expect(adminService.createProduct).toHaveBeenCalledTimes(1));
      // Fields the admin never touched are undefined, so axios leaves them out of the JSON.
      expect(adminService.createProduct).toHaveBeenCalledWith({
        name: '10 Litr suv',
        sku: 'AQUA-10',
        volume: 10,
        category_id: 8,
        status: 'active',
        price: 9000,
        stock_quantity: 30,
        min_order_quantity: 1,
        is_tryout_eligible: true,
        tracks_returnable_bottles: false,
        returnable_bottles_per_unit: 0,
        counted_on_bottle_trip: expected,
        in_sales_stock_check: false,
        images: [],
      });
    });
  });

  // ReplenishmentService.stock_check_products() reads this column, so this
  // modal is the only place a human can put a product on the sales agent's
  // visit stock screen. A switch that renders but never reaches the PUT body
  // would leave the agent with an empty stock list and no way to fix it.
  describe('sales stock-check flag', () => {
    it('renders the switch ON from a row that is on the agent stock list', async () => {
      const user = userEvent.setup();
      mockProducts({ in_sales_stock_check: true });

      const dialog = await openEditModal(user);

      expect(within(dialog).getByLabelText('Sales stock check')).toBeChecked();
    });

    it('renders the switch OFF for a product the agent does not count', async () => {
      const user = userEvent.setup();

      const dialog = await openEditModal(user);

      expect(within(dialog).getByLabelText('Sales stock check')).not.toBeChecked();
    });

    it('sends the flag in the update payload when the admin switches it on', async () => {
      const user = userEvent.setup();
      // Every neighbouring switch carries a DIFFERENT value, so an assertion on
      // in_sales_stock_check cannot be satisfied by the form echoing some other
      // boolean back under the new name.
      mockProducts({
        in_sales_stock_check: false,
        is_tryout_eligible: false,
        is_featured: true,
        tracks_returnable_bottles: true,
      });

      const dialog = await openEditModal(user);
      await user.click(within(dialog).getByLabelText('Sales stock check'));
      await user.click(within(dialog).getByRole('button', { name: 'Update Product' }));

      await waitFor(() => {
        expect(adminService.updateProduct).toHaveBeenCalledWith(
          44,
          expect.objectContaining({
            in_sales_stock_check: true,
            is_tryout_eligible: false,
            is_featured: true,
            tracks_returnable_bottles: true,
          }),
        );
      });
    });

    it('tags the product in the table so the agent list is readable without opening a modal', async () => {
      mockProducts({ in_sales_stock_check: true, in_agent_stock_list: true });

      render(<Products />, { wrapper: createWrapper() });
      await waitFor(() => expect(adminService.getProducts).toHaveBeenCalled());

      const row = (await screen.findByText('Aqua Element 18.9L')).closest('tr');
      expect(within(row).getByText('Stock check')).toBeInTheDocument();
    });

    it('leaves the tag off a product outside the agent stock list', async () => {
      render(<Products />, { wrapper: createWrapper() });
      await waitFor(() => expect(adminService.getProducts).toHaveBeenCalled());

      const row = (await screen.findByText('Aqua Element 18.9L')).closest('tr');
      expect(within(row).queryByText('Stock check')).toBeNull();
    });

    // Membership of the agent's stock list has ONE authority:
    // ReplenishmentService.stock_check_products() = in_sales_stock_check AND
    // is_active (business_app/services/sales/replenishment_service.py:73-83),
    // published as `in_agent_stock_list`. A flagged SKU that is switched off is
    // NOT on that list, and a tag that reads the raw column tells the admin the
    // agent counts a product the backend never sends him. The page renders the
    // published answer -- it does not compute one.
    it('leaves the tag off a flagged product the backend excludes for being inactive', async () => {
      mockProducts({
        in_sales_stock_check: true,
        in_agent_stock_list: false,
        is_active: false,
        status: 'inactive',
      });

      render(<Products />, { wrapper: createWrapper() });
      await waitFor(() => expect(adminService.getProducts).toHaveBeenCalled());

      const row = (await screen.findByText('Aqua Element 18.9L')).closest('tr');
      expect(within(row).getByText('inactive')).toBeInTheDocument();
      expect(within(row).queryByText('Stock check')).toBeNull();
    });

    // Green before and after on purpose: it pins that the tag fix does NOT
    // also hide or clear the stored column. The deploy runbook (C12) tells the
    // operator to flag the SKUs BEFORE enabling agents, so the switch has to
    // stay writable and truthful while the product is still inactive.
    it('still shows the stored flag on the switch for that inactive product', async () => {
      const user = userEvent.setup();
      mockProducts({
        in_sales_stock_check: true,
        in_agent_stock_list: false,
        is_active: false,
        status: 'inactive',
      });

      const dialog = await openEditModal(user);

      expect(within(dialog).getByLabelText('Sales stock check')).toBeChecked();
    });

    it('spells out the Active condition under the switch', async () => {
      const user = userEvent.setup();
      mockProducts({ in_sales_stock_check: true, in_agent_stock_list: true });

      const dialog = await openEditModal(user);

      expect(
        within(dialog).getByText('Agents count this SKU at a visit only while the product is also Active.'),
      ).toBeInTheDocument();
    });
  });
});
