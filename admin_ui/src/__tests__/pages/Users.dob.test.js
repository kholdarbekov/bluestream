import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';

import Users from '../../pages/Users';
import adminService from '../../services/adminService';
import staffService from '../../services/staffService';

vi.mock('../../services/adminService');
vi.mock('../../services/staffService');

vi.mock('../../components/AddressMapPicker', () => ({
  default: () => <div data-testid="address-map-picker" />,
}));

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: {
    get: vi.fn(),
  },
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
  useTranslation: () => ({ t: (key, fallback) => fallback || key }),
}));

vi.mock('../../utils/exportUtils', () => ({
  __esModule: true,
  default: { exportUsers: vi.fn() },
}));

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
            <button
              key={item.key}
              disabled={item.disabled}
              onClick={item.onClick}
              type="button"
            >
              {typeof item.label === 'string' ? item.label : item.key}
            </button>
          ))}
      </div>
    ),
    message: {
      success: vi.fn(),
      error: vi.fn(),
      info: vi.fn(),
      warning: vi.fn(),
      loading: vi.fn(),
      destroy: vi.fn(),
      open: vi.fn(),
    },
  };
});

const baseUser = {
  id: 5,
  first_name: 'Ann',
  last_name: 'Lee',
  phone: '+998901112233',
  email: '',
  user_type: 'individual',
  status: 'active',
  role: 'customer',
  date_of_birth: '1990-05-17T00:00:00+05:00',
  created_at: '2026-01-01T00:00:00+00:00',
};

const createWrapper = () => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return ({ children }) => (
    <BrowserRouter>
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    </BrowserRouter>
  );
};

const setupMocks = () => {
  vi.clearAllMocks();
  adminService.getUsers.mockResolvedValue({
    data: { items: [baseUser] },
    meta: { total: 1, page: 1, per_page: 20 },
  });
  adminService.getUserAddresses.mockResolvedValue({ data: { addresses: [] } });
  adminService.getUserNotificationSettings.mockResolvedValue({
    data: {
      notification_settings: {
        delivery_telegram_status_updates_enabled: true,
        delivery_telegram_status_updates_source: 'default',
        telegram_connected: false,
        bot_active: false,
        updated_at: null,
      },
    },
  });
  adminService.updateUser.mockResolvedValue({ data: { user: { id: 5 } } });
  adminService.createUser.mockResolvedValue({});
  adminService.updateUserStatus.mockResolvedValue({});
  adminService.unlockUserAccount.mockResolvedValue({});
  staffService.getCustomerCodStatement = vi.fn().mockResolvedValue({ data: { data: null } });
  staffService.getCustomerPrepaymentHistory = vi.fn().mockResolvedValue({
    data: { data: { events: [] } },
  });
};

describe('Users page — date_of_birth edit (Deliverable C10)', () => {
  beforeEach(() => {
    setupMocks();
  });

  it('submits date_of_birth as YYYY-MM-DD in the edit payload', async () => {
    const Wrapper = createWrapper();
    render(<Wrapper><Users /></Wrapper>);

    // Wait for the user row to appear (table renders "Ann Lee" as full name)
    await screen.findByText('Ann Lee');

    // Click the Dropdown-rendered "Edit User" menu item button
    const editBtn = await screen.findByRole('button', { name: 'Edit User' });
    editBtn.click();

    // Wait for the modal form to appear and click Save
    const saveBtn = await screen.findByRole('button', { name: 'Save' });
    saveBtn.click();

    await waitFor(() => expect(adminService.updateUser).toHaveBeenCalled());

    const [userId, payload] = adminService.updateUser.mock.calls[0];
    expect(userId).toBe(5);
    // date_of_birth must be serialized as YYYY-MM-DD (not dayjs object, not full ISO)
    expect(payload.date_of_birth).toBe('1990-05-17');
  });
});

// A staff member by role keeps a customer type; only the retired stored value 'staff' locks it (Phase 1, O8).
const promotedEntity = {
  ...baseUser, id: 7, first_name: 'Bobur', last_name: 'Driver', phone: '+998901112244', date_of_birth: null,
  user_type: 'entity', entity_subtype: 'workplace', company_name: 'ACME', tax_id: '301234567', is_staff: true,
};
const legacyStaffRow = {
  ...baseUser, id: 8, first_name: 'Sardor', last_name: 'Legacy', phone: '+998901112255', date_of_birth: null,
  user_type: 'staff', entity_subtype: null, company_name: null, tax_id: null, is_staff: true,
};

// antd marks a disabled Select on its wrapper, not on the search input (ProductCategories.kind.test.js:103-105).
const typeSelect = (dialog) => within(dialog).getByLabelText('User Type').closest('.ant-select');

const openEditFor = async (row) => {
  adminService.getUsers.mockResolvedValue({ data: { items: [row] }, meta: { total: 1, page: 1, per_page: 20 } });
  const Wrapper = createWrapper();
  render(<Wrapper><Users /></Wrapper>);
  await screen.findByText(`${row.first_name} ${row.last_name}`);
  (await screen.findByRole('button', { name: 'Edit User' })).click();
  return screen.findByRole('dialog');
};

const saveAndReadPayload = async () => {
  (await screen.findByRole('button', { name: 'Save' })).click();
  await waitFor(() => expect(adminService.updateUser).toHaveBeenCalled());
  return adminService.updateUser.mock.calls[0];
};

describe('Users page: the type lock follows the stored legacy value, never staff-ness (Phase 1, O8)', () => {
  beforeEach(() => {
    setupMocks();
  });

  it('editing a promoted entity sends its own type and keeps its company', async () => {
    const dialog = await openEditFor(promotedEntity);
    expect(typeSelect(dialog)).not.toHaveClass('ant-select-disabled');

    const [userId, payload] = await saveAndReadPayload();
    expect(userId).toBe(7);
    expect(payload.user_type).toBe('entity');
    expect(payload.company_name).toBe('ACME');
    expect(payload.entity_subtype).toBe('workplace');
    expect(payload.tax_id).toBe('301234567');
  });

  it('editing a legacy staff-typed row locks the type to Staff', async () => {
    const dialog = await openEditFor(legacyStaffRow);
    const select = typeSelect(dialog);
    expect(select).toHaveClass('ant-select-disabled');
    expect(select.querySelector('.ant-select-selection-item')).toHaveAttribute('title', 'Staff');

    const [userId, payload] = await saveAndReadPayload();
    expect(userId).toBe(8);
    expect(payload.user_type).toBe('staff');
  });

  it('a legacy staff row with a malformed stored tax ID still saves, and company and tax ID are locked (O9)', async () => {
    const row = { ...legacyStaffRow, id: 9, first_name: 'Akmal', last_name: 'Malformed', company_name: 'Old Co', tax_id: 'ab 1' };
    const dialog = await openEditFor(row);
    expect(within(dialog).getByLabelText('Company Name')).toBeDisabled();
    expect(within(dialog).getByLabelText('Tax ID')).toBeDisabled();

    const [userId, payload] = await saveAndReadPayload();
    expect(userId).toBe(9);
    expect(payload.user_type).toBe('staff');
  });
});
