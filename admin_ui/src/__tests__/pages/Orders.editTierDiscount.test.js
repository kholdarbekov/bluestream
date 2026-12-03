/**
 * Orders "Edit Items" preview: the tier discount before / after (decision batch 2026-12-02, B6).
 *
 * The backend re-quotes the loyalty tier discount for the edited lines (`totals_after.tier_discount`, the figure the
 * apply writes). The page only shows the server's two figures, so the admin sees why the total moved; with no tier
 * discount on either side the pair is not drawn.
 */
import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import Orders from '../../pages/Orders';
import adminService from '../../services/adminService';
import api from '../../services/api';

vi.mock('../../services/adminService');
vi.mock('../../services/api', () => ({
  __esModule: true,
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  },
  getCookie: vi.fn(),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallback) => fallback || key,
  }),
}));
vi.mock('../../components/common/PermissionGuard', async () => {
  const actual = await vi.importActual('../../components/common/PermissionGuard');
  return {
    ...actual,
    usePermissions: vi.fn(() => ({
      isAdmin: () => true,
      isManager: () => false,
      isOperator: () => false,
      hasPermission: () => true,
      canManageOrders: () => true,
    })),
  };
});

// The row's action menu, flattened into buttons (the Orders.collectedCashEdit precedent).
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

vi.setConfig({ testTimeout: 15000 });

const WATER = { id: 7, name: '19 Litr suv', base_price: 20000, is_active: true };
const PUMP = { id: 11, name: "Qo'l nasosi", base_price: 60000, is_active: true };

const ORDER = {
  id: 720,
  order_number: 'TG_000720_26',
  user_id: 91,
  status: 'confirmed',
  payment_method: 'cash',
  payment_status: 'pending',
  total_amount: 98000,
  customer_name: 'Dilnoza',
  customer_email: 'dilnoza@example.com',
  customer_phone: '+998901234567',
  created_at: '2026-12-02T10:00:00+05:00',
  items_summary: [],
  items_count: 2,
};

const ORDER_DETAIL = {
  ...ORDER,
  is_editable: true,
  edit_window_remaining_hours: null,
  tier_discount: 2000,
  items: [
    { id: 801, product_id: WATER.id, product_name: WATER.name, quantity: 2, unit_price: 20000, total_price: 40000 },
    { id: 802, product_id: PUMP.id, product_name: PUMP.name, quantity: 1, unit_price: 60000, total_price: 60000 },
  ],
};

function createWrapper() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}

function setupMocks(totalsBefore, totalsAfter) {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: { data: { statuses: [{ value: 'confirmed', label: 'Confirmed' }] } } });
  adminService.getOrders.mockResolvedValue({ data: { items: [ORDER] }, meta: { total: 1 } });
  adminService.getOrderDetails.mockResolvedValue({ success: true, data: { order: ORDER_DETAIL } });
  adminService.getOrderEditHistory.mockResolvedValue({ success: true, data: { entries: [] } });
  adminService.getProducts.mockResolvedValue({ data: { items: [WATER, PUMP] } });
  adminService.previewOrderEdit.mockResolvedValue({
    data: {
      blocking_reasons: [],
      warnings: [],
      totals_before: totalsBefore,
      totals_after: totalsAfter,
      cascade_summary: {
        bottle_balance: { changes: [] },
        trip_effect: { session_id: null, lines: [], reopens: false, reopen_refusal: null },
      },
      is_post_delivery: false,
    },
  });
}

async function openThePreview(user) {
  render(<Orders />, { wrapper: createWrapper() });
  await user.click(await screen.findByText(/view_details|View Details/i));
  await waitFor(() => expect(adminService.getOrderDetails).toHaveBeenCalledWith(ORDER.id));
  await user.click(await screen.findByRole('button', { name: /Edit Items/i }));
  const dialog = (await screen.findByText(/0 removes a line/i)).closest('[role="dialog"]');
  const [waterQuantity] = within(dialog).getAllByRole('spinbutton');
  await user.clear(waterQuantity);
  await user.type(waterQuantity, '0');
  await user.type(within(dialog).getByPlaceholderText(/customer asked for 2 extra bottles/i), 'only the pump');
  await user.click(within(dialog).getByRole('button', { name: /Preview impacts/i }));
  await waitFor(() => expect(adminService.previewOrderEdit).toHaveBeenCalledTimes(1));
  return (await screen.findByText('Total after')).closest('[role="dialog"]');
}

const cell = (dialog, label) => within(dialog).getByText(label, { selector: 'th *, th' }).closest('tr');

describe('Orders edit items preview: the tier discount before and after', () => {
  it('shows both figures when the edit changes the tier discount', async () => {
    setupMocks(
      { subtotal: 100000, tier_discount: 5000, total_amount: 95000 },
      { subtotal: 60000, tier_discount: 0, total_amount: 60000 },
    );
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    const valueOf = (label) => {
      const row = cell(dialog, label);
      const header = within(row).getByText(label, { selector: 'th *, th' }).closest('th');
      return header.nextElementSibling.textContent;
    };
    expect(valueOf('Tier discount before')).toBe('5,000 UZS');
    expect(valueOf('Tier discount after')).toBe('0 UZS');
  });

  it('draws neither label when there is no tier discount before or after', async () => {
    setupMocks(
      { subtotal: 100000, tier_discount: 0, total_amount: 100000 },
      { subtotal: 60000, tier_discount: 0, total_amount: 60000 },
    );
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(within(dialog).getByText('Subtotal after')).toBeInTheDocument();
    expect(within(dialog).queryByText('Tier discount before')).not.toBeInTheDocument();
    expect(within(dialog).queryByText('Tier discount after')).not.toBeInTheDocument();
  });
});
