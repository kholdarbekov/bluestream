import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { message } from 'antd';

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

const openEditFor = async (row) => {
  adminService.getUsers.mockResolvedValue({ data: { items: [row] }, meta: { total: 1, page: 1, per_page: 20 } });
  const Wrapper = createWrapper();
  render(<Wrapper><Users /></Wrapper>);
  await screen.findByText(`${row.first_name} ${row.last_name}`);
  (await screen.findByRole('button', { name: 'Edit User' })).click();
  return screen.findByRole('dialog');
};

const ENTITY = {
  ...baseUser, id: 47, first_name: 'Work', last_name: 'Place', date_of_birth: null,
  user_type: 'entity', entity_subtype: 'workplace', company_name: 'Dual Price Co', tax_id: null,
};
const SENTENCE = 'This customer still has live contracts: C-2, C-3. End them first (untick "Contract is active" or terminate them), then change the type.';

describe('Users page: a type change refused for contracts (plan 2026-12-21 Phase 3, O1d)', () => {
  beforeEach(() => {
    setupMocks();
  });

  it('shows the backend sentence once, never "Validation failed"', async () => {
    adminService.updateUser.mockRejectedValue({ response: { status: 400, data: {
      message: 'Validation failed', errors: [SENTENCE],
      data: { error_code: 'USER_TYPE_CONTRACT_CONFLICT', details: { reason: 'type_individual', contract_ids: [2, 3] } },
    } } });
    await openEditFor(ENTITY);
    (await screen.findByRole('button', { name: 'Save' })).click();

    await waitFor(() => expect(message.error).toHaveBeenCalledTimes(1));
    expect(message.error).toHaveBeenCalledWith(SENTENCE);
  });

  it('any other failure keeps the page message it has today', async () => {
    adminService.updateUser.mockRejectedValue({ response: { status: 400, data: {
      message: 'Validation failed', errors: ['phone: [...]'] } } });
    await openEditFor(ENTITY);
    (await screen.findByRole('button', { name: 'Save' })).click();

    await waitFor(() => expect(message.error).toHaveBeenCalledWith('Validation failed'));
  });
});
