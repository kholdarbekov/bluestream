/**
 * The Users page's status change (PUT /admin/users/<id>/status):
 *   - a driver who still has van stock business is refused with 409 `STAFF_DRIVER_HOLDS_STOCK` (spec 2026-11-18
 *     §6.22); the page shows the van-stock seed's copy through `vanStockRefusalText`, never the backend's sentence nor
 *     the generic "Status update failed", and names the code in the request's `handledErrorCodes` (one message);
 *   - the row menu offers only the statuses the route accepts (`UserStatus(new_status)` in `update_user_status`:
 *     active, inactive, banned, pending_verification). It used to offer "suspended", which the route refuses as an
 *     invalid value.
 *
 * Only the axios instance (services/api) is mocked: the real adminService builds every request.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { Modal, message } from 'antd';

import Users from '../../pages/Users';
import api from '../../services/api';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('../../components/AddressMapPicker', () => ({ default: () => <div data-testid="address-map-picker" /> }));
vi.mock('../../hooks/useResponsive', () => ({
  default: () => ({
    isMobileDevice: false,
    isTabletDevice: false,
    isTouchDevice: false,
    getFontSize: (mobile, _tablet, desktop) => desktop || mobile,
  }),
}));
// The page's English fallbacks (or its keys), except `staff:` keys, which read the van-stock seed's English rows.
vi.mock('react-i18next', async () => {
  const fs = await import('node:fs');
  const path = await import('node:path');
  const { fileURLToPath } = await import('node:url');
  const seed = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../../scripts/seed_ui_van_stock_translations.py');
  const english = {};
  for (const [, key, value] of fs.readFileSync(seed, 'utf8').matchAll(/"(van_stock_[a-z0-9_]+)": "((?:[^"\\]|\\.)*)"/g)) {
    if (!(key in english)) english[key] = value.replace(/\\(.)/g, '$1');
  }
  const t = (key, fallback) => {
    const seeded = key.startsWith('staff:') ? english[key.slice('staff:'.length)] : undefined;
    return seeded ?? ((typeof fallback === 'string' ? fallback : fallback?.defaultValue) || key);
  };
  return { useTranslation: () => ({ t }) };
});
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
    message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() },
  };
});

vi.setConfig({ testTimeout: 20000 });

const COPY = 'This driver still has van stock business: units on his van, a pending transfer or an open case. Settle it first';
const DRIVER = {
  id: 41,
  first_name: 'Aziz',
  last_name: 'Driver',
  phone: '+998901234574',
  email: '',
  user_type: 'individual',
  status: 'active',
  role: 'delivery_driver',
  created_at: '2026-01-01T00:00:00+00:00',
};
// `update_user_status`'s ConflictError answer: conflict_response(e.message, error_code=...), 409, `data.error_code`.
const holdsStock = () => Object.assign(new Error('Request failed with status code 409'), {
  response: {
    status: 409,
    data: { success: false, message: 'This driver still answers for van stock', data: { error_code: 'STAFF_DRIVER_HOLDS_STOCK' } },
  },
});

const renderPage = () => {
  api.get.mockImplementation(async (url) => {
    if (url === '/admin/users') return { data: { success: true, data: { items: [DRIVER] }, meta: { total: 1, page: 1, per_page: 20 } } };
    return { data: { success: true, data: {} } };
  });
  api.put.mockResolvedValue({ data: { success: true, data: { user: DRIVER } } });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <BrowserRouter>
      <QueryClientProvider client={queryClient}><Users /></QueryClientProvider>
    </BrowserRouter>,
  );
};

const confirmOk = async () => {
  await waitFor(() => expect(document.querySelector('.ant-modal-confirm')).toBeTruthy());
  const confirm = document.querySelector('.ant-modal-confirm');
  fireEvent.click(within(confirm).getAllByRole('button').at(-1));
};

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  Modal.destroyAll();
});

it('offers only the statuses PUT /admin/users/<id>/status accepts, never "suspended"', async () => {
  renderPage();
  const row = (await screen.findByText('Aziz Driver')).closest('tr');

  expect(within(row).getByRole('button', { name: 'ui.users.activate' })).toBeDisabled();
  expect(within(row).getByRole('button', { name: 'Deactivate' })).toBeEnabled();
  expect(within(row).getByRole('button', { name: 'ui.users.ban' })).toBeEnabled();
  expect(within(row).queryByRole('button', { name: 'ui.users.suspend' })).toBeNull();

  fireEvent.click(within(row).getByRole('button', { name: 'Deactivate' }));
  await confirmOk();

  await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
  const [url, body] = api.put.mock.calls[0];
  expect(url).toBe('/admin/users/41/status');
  expect(body.status).toBe('inactive');
});

it.each([['Deactivate', 'inactive'], ['ui.users.ban', 'banned']])(
  '%s on a driver holding van stock answers with the copy, once',
  async (action, status) => {
    renderPage();
    api.put.mockRejectedValueOnce(holdsStock());
    const row = (await screen.findByText('Aziz Driver')).closest('tr');
    fireEvent.click(within(row).getByRole('button', { name: action }));
    await confirmOk();

    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    const [url, body, config] = api.put.mock.calls[0];
    expect(url).toBe('/admin/users/41/status');
    expect(body.status).toBe(status);
    expect(config).toStrictEqual({ handledErrorCodes: ['STAFF_DRIVER_HOLDS_STOCK'] });
    await waitFor(() => expect(message.error).toHaveBeenCalledTimes(1));
    expect(message.error).toHaveBeenCalledWith(COPY);
  },
);

it('the status filter offers only stored statuses, never "suspended" (the list route refuses it)', async () => {
  renderPage();
  await screen.findByText('Aziz Driver');
  const filter = screen.getByText('ui.users.filter_by_status').closest('.ant-select');
  fireEvent.mouseDown(filter.querySelector('.ant-select-selector'));

  await waitFor(() => expect(document.querySelector('.ant-select-item-option[title="ui.users.status_active"]')).toBeTruthy());
  const titles = [...document.querySelectorAll('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option')]
    .map((option) => option.getAttribute('title'));
  expect(titles).toEqual(['ui.users.status_active', 'ui.users.status_inactive', 'ui.users.status_banned']);
});
