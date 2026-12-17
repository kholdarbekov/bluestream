/**
 * A driver who still has van stock business cannot be deactivated or lose the driver role (spec 2026-11-18 §6.22):
 * the admin staff routes answer 409 `STAFF_DRIVER_HOLDS_STOCK` (`data.error_code`, `_staff_conflict_response`). The
 * staff pages word it from the van-stock seed's copy through `vanStockRefusalText`, never the backend's English
 * sentence, and name the code in the request's `handledErrorCodes`, so api.js does not toast it as well: one refusal,
 * one message. Covered on each route a staff page writes: the driver profile (DeliveryPersons), the operator
 * (Operators) and the roles (StaffManagement).
 *
 * Only the axios instance (services/api) is mocked: the real staffService builds every request.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { Modal, message } from 'antd';

import DeliveryPersons from '../../pages/DeliveryPersons';
import Operators from '../../pages/Operators';
import StaffManagement from '../../pages/StaffManagement';
import api from '../../services/api';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('../../components/OperationsMap', () => ({ default: () => <div data-testid="ops-map" /> }));
// The pages' keys as written, except `staff:van_stock_*` keys, which read the van-stock seed's English rows.
vi.mock('react-i18next', async () => {
  const { loadStaffCatalog, staffT } = await import('../../testing/seededStaffCatalog');
  const t = staffT(loadStaffCatalog(), 'en');
  return { useTranslation: () => ({ t }) };
});
vi.mock('antd', async () => {
  const actual = await vi.importActual('antd');
  return { ...actual, message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() } };
});

vi.setConfig({ testTimeout: 20000 });

const COPY = 'This driver still has van stock business: units on his van, a pending transfer or an open case. Settle it first';
const SENTENCE = 'This driver still answers for van stock';
const HANDLED = { handledErrorCodes: ['STAFF_DRIVER_HOLDS_STOCK', 'LAST_ADMIN'] };
// `_staff_conflict_response` -> conflict_response(e.message, error_code=...): 409, `data.error_code`.
const holdsStock = () => Object.assign(new Error('Request failed with status code 409'), {
  response: { status: 409, data: { success: false, message: SENTENCE, data: { error_code: 'STAFF_DRIVER_HOLDS_STOCK' } } },
});

const DRIVER = {
  id: 14, user_id: 41, full_name: 'Aziz Driver', phone: '+998901234574', email: null, is_active: true, is_available: true,
  vehicle_type: null, vehicle_number: null, max_concurrent_deliveries: 3, working_hours_start: '09:00',
  working_hours_end: '18:00', total_deliveries: 0, current_active_deliveries: 0, average_rating: 0,
  notifications_muted: false, staff_roles: ['operator', 'delivery_driver'],
};
const OPERATOR = {
  id: 41, first_name: 'Aziz', last_name: 'Driver', phone: '+998901234574', email: null, status: 'active',
  staff_roles: ['operator', 'delivery_driver'], telegram_linked: false, last_login: null, created_at: '2026-09-01T00:00:00Z',
};
const page = (items) => ({ data: { success: true, data: { items }, meta: { total: items.length, has_next: false, summary: {} } } });

const renderWith = (Page, route) => {
  api.get.mockImplementation(async (url) => {
    if (url === '/admin/staff/delivery-persons') return page([DRIVER]);
    if (url === '/admin/staff/operators') return page([OPERATOR]);
    if (url === '/admin/staff/sales-agents') return page([]);
    if (url === '/admin/staff/overview') return { data: { success: true, data: { overview: {} } } };
    if (url === '/admin/staff/users/41/holdings') return { data: { success: true, data: { blocks: [], notes: [] } } };
    if (url === '/admin/settings/client') return { data: { success: true, data: {} } };
    throw new Error(`unexpected GET ${url}`);
  });
  api.put.mockRejectedValue(holdsStock());
  api.post.mockRejectedValue(holdsStock());
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <MemoryRouter initialEntries={[route]}>
      <QueryClientProvider client={queryClient}><Page /></QueryClientProvider>
    </MemoryRouter>,
  );
};

const expectCopyOnce = async () => {
  await waitFor(() => expect(message.error).toHaveBeenCalledTimes(1));
  expect(message.error).toHaveBeenCalledWith(COPY);
};

// Deactivating asks first (deactivateWarning.test.js); the write goes out on OK.
const confirmOk = async () => {
  await waitFor(() => expect(document.querySelector('.ant-modal-confirm')).toBeTruthy());
  expect(api.put).not.toHaveBeenCalled();
  fireEvent.click(within(document.querySelector('.ant-modal-confirm')).getByRole('button', { name: 'Deactivate' }));
};

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  Modal.destroyAll();
});

it("DeliveryPersons: switching a driver off answers with the copy, not the backend's sentence", async () => {
  renderWith(DeliveryPersons, '/staff/delivery-persons');
  const row = await screen.findByRole('row', { name: /Aziz Driver/ });
  fireEvent.click(within(row).getByRole('button', { name: /Edit/ }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('switch', { name: 'staff:active' }));
  fireEvent.click(within(dialog).getByRole('button', { name: /Save/ }));
  await confirmOk();

  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  const [url, body, config] = api.put.mock.calls[0];
  expect(url).toBe('/admin/staff/delivery-persons/14');
  expect(body.is_active).toBe(false);
  expect(config).toStrictEqual(HANDLED);
  await expectCopyOnce();
});

it('Operators: an edit that sets the account inactive answers with the copy', async () => {
  renderWith(Operators, '/staff/operators');
  const row = await screen.findByRole('row', { name: /Aziz/ });
  fireEvent.click(within(row).getByRole('button', { name: /Edit/ }));
  const dialog = await screen.findByRole('dialog');
  const status = within(dialog).getByText('staff:status', { selector: 'label' }).closest('.ant-form-item');
  fireEvent.mouseDown(status.querySelector('.ant-select-selector'));
  const option = () => document.querySelector('.ant-select-dropdown .ant-select-item-option[title="staff:inactive"]');
  await waitFor(() => expect(option()).toBeTruthy());
  fireEvent.click(option());
  fireEvent.click(within(dialog).getByRole('button', { name: /Save/ }));
  await confirmOk();

  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  const [url, body, config] = api.put.mock.calls[0];
  expect(url).toBe('/admin/staff/operators/41');
  expect(body.status).toBe('inactive');
  expect(config).toStrictEqual(HANDLED);
  await expectCopyOnce();
});

it('StaffManagement roles: taking the driver role away answers with the copy', async () => {
  renderWith(StaffManagement, '/staff/management');
  fireEvent.click(await screen.findByRole('tab', { name: 'staff:roles' }));
  const row = await screen.findByRole('row', { name: /Aziz Driver/ });
  const driverTag = within(row).getByText('staff:delivery_driver').closest('.ant-select-selection-item');
  fireEvent.click(driverTag.querySelector('.ant-select-selection-item-remove'));
  fireEvent.click(within(row).getByRole('button', { name: /Save/ }));

  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  const [url, body, config] = api.put.mock.calls[0];
  expect(url).toBe('/admin/staff/users/41/roles');
  expect(body).toStrictEqual({ staff_roles: ['operator'] });
  expect(config).toStrictEqual(HANDLED);
  await expectCopyOnce();
});
