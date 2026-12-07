/**
 * Orders "Edit Items" preview: the extra of a grown card order paid from the customer's balance (plan 2026-12-03
 * B4 rework, Task 17; owner rule 3).
 *
 * When an admin adds products to an order already paid by Click/Payme, the extra is a cash amount: the backend pays
 * it from the customer's balance as far as it goes and publishes the split (`cascade_summary.payment`:
 * `prepayment_credit_applied`, `additional_cash_required`). The page only shows the server's figures: what the
 * balance paid, and what is still to collect on delivery.
 *
 * Owner-decisions batch 2026-12-04: the balance line is honest (O15: an edit that hands back more than it re-covers
 * names the GAIN the server publishes as `balance_gained`, never "Paid from balance: 0"), and admin copy carries its
 * numbers (O5: the amount is an i18next var, so the seeded uz row shows it). `t` is a real i18next instance holding
 * the seeded rows of the payment keys (src/testing/seededUiCatalog.js), in `copy.lang`.
 */
import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { message } from 'antd';

import Orders from '../../pages/Orders';
import adminService from '../../services/adminService';
import api from '../../services/api';
import { formatMoney } from '../../utils/formatMoney';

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
const copy = vi.hoisted(() => ({ lang: 'en' }));
vi.mock('react-i18next', async () => {
  const { loadUiCatalog, uiT } = await import('../../testing/seededUiCatalog');
  const t = uiT(loadUiCatalog([
    'ui.orders.payment_from_balance',
    'ui.orders.payment_returned_to_balance',
    'ui.orders.payment_balance_unchanged',
    'ui.orders.payment_collect_on_delivery',
    'ui.orders.net_outstanding_amount',
    'ui.orders.payment_prepayment',
    'ui.orders.payment_prepayment_card',
    'ui.orders.payment_extra_cash',
    'ui.orders.edit_prepayment_created',
    'ui.orders.edit_collect_extra_cash',
    'ui.orders.loyalty_change',
  ]), () => copy.lang);
  return { useTranslation: () => ({ t }) };
});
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
    message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() },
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

const WATER = { id: 7, name: '10 Litr suv', base_price: 15000, is_active: true };

const ORDER = {
  id: 731,
  order_number: 'TG_000731_26',
  user_id: 92,
  status: 'out_for_delivery',
  payment_method: 'click',
  payment_status: 'completed',
  total_amount: 30000,
  customer_name: 'Dilnoza',
  customer_email: 'dilnoza@example.com',
  customer_phone: '+998901234567',
  created_at: '2026-12-03T10:00:00+05:00',
  items_summary: [],
  items_count: 1,
};

const ORDER_DETAIL = {
  ...ORDER,
  is_editable: true,
  edit_window_remaining_hours: null,
  tier_discount: 0,
  items: [
    { id: 811, product_id: WATER.id, product_name: WATER.name, quantity: 2, unit_price: 15000, total_price: 30000 },
  ],
};

function createWrapper() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}

function setupMocks(payment, { isPostDelivery = false, totalAfter = 45000, loyalty = undefined, applied = undefined } = {}) {
  vi.clearAllMocks();
  adminService.submitOrderEdit.mockResolvedValue({ success: true, data: { cascade_summary: applied || {}, warnings: [] } });
  api.get.mockResolvedValue({ data: { data: { statuses: [{ value: 'out_for_delivery', label: 'Out for delivery' }] } } });
  adminService.getOrders.mockResolvedValue({ data: { items: [ORDER] }, meta: { total: 1 } });
  adminService.getOrderDetails.mockResolvedValue({ success: true, data: { order: ORDER_DETAIL } });
  adminService.getOrderEditHistory.mockResolvedValue({ success: true, data: { entries: [] } });
  adminService.getProducts.mockResolvedValue({ data: { items: [WATER] } });
  adminService.previewOrderEdit.mockResolvedValue({
    data: {
      blocking_reasons: [],
      warnings: [],
      totals_before: { subtotal: 30000, tier_discount: 0, total_amount: 30000 },
      totals_after: { subtotal: totalAfter, tier_discount: 0, total_amount: totalAfter },
      cascade_summary: {
        payment: {
          total_delta: totalAfter - 30000,
          direction: totalAfter < 30000 ? 'decrease' : 'increase',
          payment_method_original: 'click',
          ...payment,
        },
        loyalty,
        bottle_balance: { changes: [] },
        trip_effect: { session_id: null, lines: [], reopens: false, reopen_refusal: null },
      },
      is_post_delivery: isPostDelivery,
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
  await user.type(waterQuantity, '3');
  await user.type(within(dialog).getByPlaceholderText(/customer asked for 2 extra bottles/i), 'one more water');
  await user.click(within(dialog).getByRole('button', { name: /Preview impacts/i }));
  await waitFor(() => expect(adminService.previewOrderEdit).toHaveBeenCalledTimes(1));
  return (await screen.findByText('Total after')).closest('[role="dialog"]');
}

const impact = (label) => (dialog) => {
  const header = within(dialog).getByText(label, { selector: 'th *, th' }).closest('th');
  return header.nextElementSibling.textContent;
};
const paymentImpact = impact('Payment');
const loyaltyImpact = impact('Loyalty');

beforeEach(() => {
  copy.lang = 'en';
});

describe('Orders edit items preview: the extra of a grown card order paid from the balance', () => {
  it('shows what the balance paid and what is collected on delivery', async () => {
    setupMocks({
      action: 'partially_covered_by_prepayment_credit',
      additional_charge: 15000,
      prepayment_credit_applied: 10000,
      additional_cash_required: 5000,
      balance_returned: 0,
      balance_spent: 10000,
      prepayment_amount: 0,
    });
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(paymentImpact(dialog)).toBe("Paid from the customer's balance: 10,000 UZS; collect on delivery: 5,000 UZS");
  });

  it('shows only the balance when it pays the whole extra', async () => {
    setupMocks({
      action: 'covered_by_prepayment_credit',
      additional_charge: 15000,
      prepayment_credit_applied: 15000,
      additional_cash_required: 0,
      balance_returned: 0,
      balance_spent: 15000,
      prepayment_amount: 0,
    });
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(paymentImpact(dialog)).toBe("Paid from the customer's balance: 15,000 UZS");
  });

  it('asks to collect the whole extra in cash when the balance pays nothing', async () => {
    // The backend's figures for "the balance pays nothing" (PaidEditMoney: covered 0, so to_pay == owed; the
    // business-account case of tests/integration/test_cash_only_door_addition_api.py): the residual IS the extra.
    setupMocks({
      action: 'manual_cash_collection_required',
      additional_charge: 15000,
      prepayment_credit_applied: 0,
      additional_cash_required: 15000,
      balance_returned: 0,
      balance_spent: 0,
      prepayment_amount: 0,
    });
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(paymentImpact(dialog)).toBe(
      'Collect 15,000 UZS extra in CASH via Personal Card Payment (card will not be re-charged)',
    );
  });

  it('says left to collect, not collect on delivery, on a delivered order', async () => {
    setupMocks(
      {
        action: 'partially_covered_by_prepayment_credit',
        additional_charge: 15000,
        prepayment_credit_applied: 10000,
        additional_cash_required: 5000,
        balance_returned: 0,
        balance_spent: 10000,
        prepayment_amount: 0,
      },
      { isPostDelivery: true },
    );
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(paymentImpact(dialog)).toBe("Paid from the customer's balance: 10,000 UZS; Left to collect: 5,000 UZS");
  });

  it('names the balance gain, never "paid from balance: 0", when an edit hands back more than it re-covers', async () => {
    // An edit down of a grown order: 30 000 handed back to the balance, 15 000 of it re-covers the smaller extra.
    // The backend publishes the net gain (`balance_gained`, PaidEditMoney): the page shows it, computing nothing.
    setupMocks({
      action: 'covered_by_prepayment_credit',
      additional_charge: 15000,
      prepayment_credit_applied: 15000,
      additional_cash_required: 0,
      balance_returned: 30000,
      balance_spent: 0,
      balance_gained: 15000,
      prepayment_amount: 30000,
    });
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(paymentImpact(dialog)).toBe("Returned to the customer's balance: 15,000 UZS");
  });
});

describe('Orders edit items preview in uz: the seeded rows carry the numbers (O5, O15)', () => {
  beforeEach(() => {
    copy.lang = 'uz';
  });

  it('names the balance gain in uz', async () => {
    setupMocks({
      action: 'covered_by_prepayment_credit',
      additional_charge: 15000,
      prepayment_credit_applied: 15000,
      additional_cash_required: 0,
      balance_returned: 30000,
      balance_spent: 0,
      balance_gained: 15000,
      prepayment_amount: 30000,
    });
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(paymentImpact(dialog)).toBe(`Mijoz balansiga qaytarildi: ${formatMoney(15000)} UZS`);
  });

  it('says the balance does not change when the edit neither spends nor gains', async () => {
    setupMocks({
      action: 'covered_by_prepayment_credit',
      additional_charge: 15000,
      prepayment_credit_applied: 15000,
      additional_cash_required: 0,
      balance_returned: 15000,
      balance_spent: 0,
      balance_gained: 0,
      prepayment_amount: 15000,
    });
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(paymentImpact(dialog)).toBe("Mijoz balansi o'zgarmaydi");
  });

  it('keeps the spent line, with its rest, when the balance pays', async () => {
    setupMocks({
      action: 'partially_covered_by_prepayment_credit',
      additional_charge: 15000,
      prepayment_credit_applied: 10000,
      additional_cash_required: 5000,
      balance_returned: 0,
      balance_spent: 10000,
      balance_gained: 0,
      prepayment_amount: 0,
    });
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(paymentImpact(dialog)).toBe(
      `Mijoz balansidan to'landi: ${formatMoney(10000)} UZS; yetkazib berishda yig'iladi: ${formatMoney(5000)} UZS`,
    );
  });

  it('shows the prepayment credit amount of a card order edited down as its own card sentence', async () => {
    setupMocks(
      { action: 'create_prepayment_credit', prepayment_amount: 30000, additional_charge: 0, balance_spent: 0, balance_gained: 0 },
      { totalAfter: 15000 },
    );
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(paymentImpact(dialog)).toBe(
      `${formatMoney(30000)} UZS oldindan to'lov krediti qayd etiladi `
        + "(karta to'lovi qaytarilmaydi; kredit mijozning keyingi naqd buyurtmalarini to'laydi)",
    );
  });

  it('shows the prepayment credit amount of a cash order edited down', async () => {
    setupMocks(
      {
        action: 'create_prepayment_credit',
        payment_method_original: 'cash',
        prepayment_amount: 30000,
        additional_charge: 0,
        balance_spent: 0,
        balance_gained: 0,
      },
      { totalAfter: 15000 },
    );
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(paymentImpact(dialog)).toBe(`${formatMoney(30000)} UZS oldindan to'lov krediti qayd etiladi`);
  });

  it('shows the extra to collect in uz', async () => {
    setupMocks({
      action: 'manual_cash_collection_required',
      additional_charge: 15000,
      prepayment_credit_applied: 0,
      additional_cash_required: 15000,
      balance_returned: 0,
      balance_spent: 0,
      balance_gained: 0,
      prepayment_amount: 0,
    });
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(paymentImpact(dialog)).toBe(
      `Shaxsiy karta to'lovi orqali qo'shimcha ${formatMoney(15000)} UZS NAQD yig'ing (karta qayta yechilmaydi)`,
    );
  });

  it('shows the AquaCoins before and after in uz', async () => {
    setupMocks(
      {
        action: 'covered_by_prepayment_credit',
        additional_charge: 15000,
        prepayment_credit_applied: 15000,
        additional_cash_required: 0,
        balance_spent: 15000,
        balance_gained: 0,
      },
      { loyalty: { old_points_earned: 3, new_points_earned: 4 } },
    );
    const user = userEvent.setup();
    const dialog = await openThePreview(user);

    expect(loyaltyImpact(dialog)).toBe('3 AquaCoins → 4 AquaCoins');
  });

  it('names the recorded prepayment credit after the apply', async () => {
    setupMocks(
      { action: 'create_prepayment_credit', prepayment_amount: 30000, additional_charge: 0, balance_spent: 0, balance_gained: 0 },
      { totalAfter: 15000, applied: { cash: { action: 'prepayment_created', prepayment_amount: 30000, amount: 30000 } } },
    );
    const user = userEvent.setup();
    const dialog = await openThePreview(user);
    await user.click(within(dialog).getByRole('button', { name: /Confirm and apply/i }));

    await waitFor(() => expect(message.info).toHaveBeenCalledWith(
      `Mijoz uchun ${formatMoney(30000)} UZS oldindan to'lov krediti qayd etildi.`,
    ));
  });

  it('names the extra to collect after the apply', async () => {
    setupMocks(
      {
        action: 'manual_cash_collection_required',
        additional_charge: 15000,
        additional_cash_required: 15000,
        balance_spent: 0,
        balance_gained: 0,
      },
      { applied: { cash: { action: 'additional_cash_collection_required', additional_cash_required: 15000, amount: 15000 } } },
    );
    const user = userEvent.setup();
    const dialog = await openThePreview(user);
    await user.click(within(dialog).getByRole('button', { name: /Confirm and apply/i }));

    await waitFor(() => expect(message.info).toHaveBeenCalledWith(
      `Shaxsiy karta to'lovi orqali qo'shimcha ${formatMoney(15000)} UZS yig'ing.`,
    ));
  });
});
