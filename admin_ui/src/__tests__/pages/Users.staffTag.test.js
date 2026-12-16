import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';

import Users from '../../pages/Users';
import adminService from '../../services/adminService';
import staffService from '../../services/staffService';

vi.mock('../../services/adminService');
vi.mock('../../services/staffService');

// The row's action menu renders its items inline, so "view details" is a plain button.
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
            <button key={item.key} disabled={item.disabled} onClick={item.onClick} type="button">
              {typeof item.label === 'string' ? item.label : item.key}
            </button>
          ))}
      </div>
    ),
  };
});

vi.mock('../../components/AddressMapPicker', () => ({
  default: () => <div data-testid="address-map-picker" />,
}));

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn() },
}));

vi.mock('../../hooks/useResponsive', () => ({
  default: () => ({
    isMobileDevice: false,
    isTabletDevice: false,
    isTouchDevice: false,
    getFontSize: (mobile, _tablet, desktop) => desktop || mobile,
  }),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallback, opts) => String(typeof fallback === 'string' ? fallback : key)
      .replace(/\{\{(\w+)\}\}/g, (_, name) => String(opts?.[name] ?? '')),
  }),
}));

const createWrapper = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => (
    <BrowserRouter>
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    </BrowserRouter>
  );
};

const seed = (row) => {
  adminService.getUsers.mockResolvedValue({ data: { items: [row] }, meta: { total: 1, page: 1, per_page: 20 } });
  adminService.getUserAddresses.mockResolvedValue({ data: { addresses: [] } });
  adminService.getUserNotificationSettings.mockResolvedValue({
    data: { notification_settings: { delivery_telegram_status_updates_enabled: true, telegram_connected: true, bot_active: true } },
  });
  adminService.getUserCart.mockResolvedValue({ data: null });
  adminService.getLinkedAccounts.mockResolvedValue({ data: { canonical_customer_id: 5, primary_user_id: 11, members: [] } });
  adminService.getPlaceGroupSuggestions.mockResolvedValue({ data: { suggestions: [] } });
  adminService.getCustomerPriceCourtesy.mockResolvedValue({
    courtesy_status: {
      state: 'available',
      expires_on: '2027-02-14',
      caps: [{ product_id: 3, product_name: 'Water 18.9 L', cap: 2 }],
      used_order_id: null,
      used_order_number: null,
    },
    allowed_actions: { grant: { allowed: false, block_reason: null } },
  });
  staffService.getCustomerCodStatement.mockResolvedValue({
    data: { data: { active_cod_debt_count: 0, total_outstanding_amount: 0, cod_restricted: false, items: [] } },
  });
  staffService.getCustomerPrepaymentHistory.mockResolvedValue({ data: { data: null } });
};

/**
 * The Users page draws one Staff tag from the published `is_staff` (StaffService.is_staff; the backend contract is
 * pinned by tests/integration/test_is_staff_published.py). Staff is a role, not a customer type: the type tag is
 * drawn only for `individual` and `entity`, so a legacy stored `staff` row shows one Staff tag, never two. In the
 * details modal the Staff tag sits on the Role line.
 */
const ROW = {
  id: 11, first_name: 'Aziz', last_name: 'Karimov', email: 'aziz@example.com', phone: '+998901234567',
  status: 'active', role: 'customer', telegram_id: null, is_bot_active: false,
  created_at: '2026-03-01T10:00:00+00:00', last_login: null,
};
const STAFF_ROLES_INDIVIDUAL = { ...ROW, user_type: 'individual', is_staff: true }; // dev 66/67
const LEGACY_STAFF_TYPE = { ...ROW, user_type: 'staff', is_staff: true };           // dev 32/75
const ENTITY_CUSTOMER = { ...ROW, user_type: 'entity', entity_subtype: 'workplace', company_name: 'ACME', is_staff: false };
const PROMOTED_ENTITY = { ...ENTITY_CUSTOMER, is_staff: true };                      // a promotion keeps the type (Task 7)

const renderRow = async (row) => {
  seed(row);
  render(<Users />, { wrapper: createWrapper() });
  return (await screen.findByText('aziz@example.com')).closest('tr');
};
const openDetails = async (row) => {
  await userEvent.setup().click(within(row).getByText('ui.users.view_details'));
  return screen.findByRole('dialog');
};
const roleLine = (dialog) => within(dialog).getByText('CUSTOMER').closest('div');

beforeEach(() => vi.clearAllMocks());

it('shows one Staff tag from is_staff on an individual who holds staff roles', async () => {
  const row = await renderRow(STAFF_ROLES_INDIVIDUAL);
  expect(within(row).getAllByText('Staff')).toHaveLength(1);
  expect(within(row).getByText('Individual')).toBeInTheDocument();

  const dialog = await openDetails(row);
  expect(within(dialog).getAllByText('Staff')).toHaveLength(1);
  expect(within(roleLine(dialog)).getByText('Staff')).toBeInTheDocument();
  expect(within(dialog).getByText('Individual')).toBeInTheDocument();
});

it('a legacy staff-typed row shows the Staff tag once and no type tag', async () => {
  const row = await renderRow(LEGACY_STAFF_TYPE);
  expect(within(row).getAllByText('Staff')).toHaveLength(1);
  expect(within(row).queryByText('Individual')).toBeNull();

  const dialog = await openDetails(row);
  expect(within(dialog).getAllByText('Staff')).toHaveLength(1);
  expect(within(roleLine(dialog)).getByText('Staff')).toBeInTheDocument();
  expect(within(dialog).queryByText('Individual')).toBeNull();
});

it('an entity customer shows the Entity tag and no Staff tag', async () => {
  const row = await renderRow(ENTITY_CUSTOMER);
  expect(within(row).getByText('Entity')).toBeInTheDocument();
  expect(within(row).queryByText('Staff')).toBeNull();
});

it('a promoted entity shows its Entity tag and the Staff tag', async () => {
  const row = await renderRow(PROMOTED_ENTITY);
  expect(within(row).getByText('Entity')).toBeInTheDocument();
  expect(within(row).getAllByText('Staff')).toHaveLength(1);
});
