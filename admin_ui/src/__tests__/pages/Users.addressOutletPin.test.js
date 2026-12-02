import React from 'react';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';

import Users from '../../pages/Users';
import adminService from '../../services/adminService';
import staffService from '../../services/staffService';
import api from '../../services/api';

vi.mock('../../services/adminService');
vi.mock('../../services/staffService');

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
  // The positional form (`t(key, 'English {{x}}', { x })`) with i18next's own {{token}} interpolation.
  useTranslation: () => ({
    t: (key, fallback, options) => (typeof fallback === 'string'
      ? fallback.replace(/\{\{(\w+)\}\}/g, (_, token) => (options?.[token] !== undefined ? String(options[token]) : `{{${token}}}`))
      : key),
  }),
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
            <button key={item.key} disabled={item.disabled} onClick={item.onClick} type="button">
              {typeof item.label === 'string' ? item.label : item.key}
            </button>
          ))}
      </div>
    ),
    message: {
      success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn(),
    },
  };
});

const { message, Modal } = await import('antd');

const baseUser = {
  id: 7, first_name: 'Ann', last_name: 'Lee', phone: '+998901112233', email: '', user_type: 'individual',
  status: 'active', role: 'customer', created_at: '2026-01-01T00:00:00+00:00',
};
const OUTLET_ROW = {
  id: 31, title: 'Do‘kon', full_address: 'Chorsu 5', district: '', street_address: '', floor_number: '',
  apartment_number: '', landmark: '', delivery_instructions: '', latitude: 41.3111, longitude: 69.2797,
  is_default: true, is_business: true, pin_move_refusal: 'OUTLET', pin_outlet: { id: 5, name: 'Chorsu shop' },
};
const PLAIN_ROW = { ...OUTLET_ROW, id: 32, title: 'Home', pin_move_refusal: null, pin_outlet: null };

const Wrapper = ({ children }) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <BrowserRouter>
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    </BrowserRouter>
  );
};

const openEdit = async (row) => {
  adminService.getUserAddresses.mockResolvedValue({ data: { addresses: [row] } });
  render(<Wrapper><Users /></Wrapper>);
  await screen.findByText('Ann Lee');
  fireEvent.click(await screen.findByRole('button', { name: 'ui.users.view_details' }));
  fireEvent.click(await screen.findByRole('button', { name: 'edit' }));
};

describe('Users page: an outlet-held address pin is locked', () => {
  afterEach(() => {
    Modal.destroyAll();
  });

  beforeEach(() => {
    vi.clearAllMocks();
    window.history.pushState({}, '', '/users');
    adminService.updateUserAddress.mockReset();
    adminService.getUsers.mockResolvedValue({ data: { items: [baseUser] }, meta: { total: 1, page: 1, per_page: 20 } });
    adminService.getUserNotificationSettings.mockResolvedValue({
      data: { notification_settings: { delivery_telegram_status_updates_enabled: true, delivery_telegram_status_updates_source: 'default', telegram_connected: false, bot_active: false, updated_at: null } },
    });
    api.get.mockResolvedValue({ data: { success: true, data: { districts: [] } } });
    staffService.getCustomerCodStatement = vi.fn().mockResolvedValue({ data: { data: null } });
    staffService.getCustomerPrepaymentHistory = vi.fn().mockResolvedValue({ data: { data: { events: [] } } });
  });

  it('Edit shows the note instead of the map picker, and Open outlet goes to the outlet', async () => {
    await openEdit(OUTLET_ROW);
    expect(await screen.findByText(/This address belongs to the outlet Chorsu shop\./)).toBeInTheDocument();
    expect(screen.queryByTestId('address-map-picker')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Open outlet' }));
    await waitFor(() => expect(window.location.pathname + window.location.search).toBe('/sales/outlets?outlet_id=5'));
  });

  it('Save sends the stored point and the unchanged fields, with no confirm_duplicate', async () => {
    adminService.updateUserAddress.mockResolvedValue({});
    await openEdit(OUTLET_ROW);
    fireEvent.click(await screen.findByRole('button', { name: 'Save' }));

    await waitFor(() => expect(adminService.updateUserAddress).toHaveBeenCalledTimes(1));
    const [userId, addressId, body] = adminService.updateUserAddress.mock.calls[0];
    expect([userId, addressId]).toEqual([7, 31]);
    expect(body.latitude).toBe(41.3111);
    expect(body.longitude).toBe(69.2797);
    expect(body.title).toBe('Do‘kon');
    expect(body.full_address).toBe('Chorsu 5');
    expect('confirm_duplicate' in body).toBe(false);
  });

  it('a plain address still renders the picker and no note', async () => {
    await openEdit(PLAIN_ROW);
    expect(await screen.findByTestId('address-map-picker')).toBeInTheDocument();
    expect(screen.queryByText(/This address belongs to the outlet/)).toBeNull();
  });

  it('the lock reads pin_move_refusal, not pin_outlet: a named outlet with no refusal keeps the picker', async () => {
    await openEdit({ ...OUTLET_ROW, pin_move_refusal: null });
    expect(await screen.findByTestId('address-map-picker')).toBeInTheDocument();
  });

  it('the address card tags the outlet by name', async () => {
    adminService.getUserAddresses.mockResolvedValue({ data: { addresses: [OUTLET_ROW, PLAIN_ROW] } });
    render(<Wrapper><Users /></Wrapper>);
    await screen.findByText('Ann Lee');
    fireEvent.click(await screen.findByRole('button', { name: 'ui.users.view_details' }));
    expect(await screen.findAllByText('Outlet: Chorsu shop')).toHaveLength(1);
  });

  it('a refused ADDRESS_PIN_OUTLET opens the outlet dialog with the server message, and no toast', async () => {
    adminService.updateUserAddress.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 400'), {
      response: {
        status: 400,
        data: {
          success: false, message: 'Open the outlet and move the pin there.', error_code: 'ADDRESS_PIN_OUTLET',
          details: { reason: 'OUTLET', outlet_id: 9, outlet_name: 'Other shop', validation_errors: ['x'] },
        },
      },
    }));
    await openEdit(PLAIN_ROW);
    fireEvent.click(await screen.findByRole('button', { name: 'Save' }));

    const dialog = (await screen.findByText('Open the outlet and move the pin there.')).closest('.ant-modal');
    expect(message.error).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Open outlet' }));
    await waitFor(() => expect(window.location.pathname + window.location.search).toBe('/sales/outlets?outlet_id=9'));
  });

  it('the refusal dialog says why in its title, and without an outlet id offers no Open outlet action', async () => {
    adminService.updateUserAddress.mockRejectedValueOnce(Object.assign(new Error('400'), {
      response: { status: 400, data: { message: 'Open the outlet and move the pin there.', error_code: 'ADDRESS_PIN_OUTLET', details: { reason: 'OUTLET' } } },
    }));
    await openEdit(PLAIN_ROW);
    fireEvent.click(await screen.findByRole('button', { name: 'Save' }));
    const dialog = (await screen.findByText('Open the outlet and move the pin there.')).closest('.ant-modal');
    expect(within(dialog).getAllByText(/This address belongs to the outlet/).length).toBeGreaterThan(0);
    expect(within(dialog).getByText('Open outlet').closest('button')).toHaveStyle({ display: 'none' });
  });
});
