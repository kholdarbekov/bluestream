/**
 * /delivery/van-stock sits behind `PermissionGuard permission="can_manage_van_stock"` (spec 2026-11-18 §6.23). The route
 * table is driven for real (App.js, ProtectedRoute and PermissionGuard); the page is a marker. The Slack alerts link
 * here with `?case=`, `?count=` or `?transfer=` (business_app/services/van_stock/alerts.py ADMIN_*_PATH): the route
 * must hand the page the query string untouched.
 */
import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';

import App from '../../App';

const grants = new Set();
const mockAuth = {
  isAuthenticated: true,
  isLoading: false,
  initialize: vi.fn().mockResolvedValue(undefined),
  hasPermission: vi.fn((permission) => grants.has(permission)),
  getUserRole: vi.fn(() => 'manager'),
  user: { first_name: 'Aziza', last_name: 'Manager', role: 'manager' },
};
vi.mock('../../stores/authStore', () => ({ useAuthStore: () => mockAuth }));
vi.mock('../../components/layout/AdminLayout', () => ({ default: ({ children }) => <div>{children}</div> }));
vi.mock('../../pages/VanStock', async () => {
  const { useLocation: useLoc } = await vi.importActual('react-router-dom');
  const VanStockPage = () => <div>{`van-stock-page ${useLoc().search}`}</div>;
  return { default: VanStockPage };
});
vi.mock('../../pages/Dashboard', () => ({ default: () => <div>dashboard-page</div> }));
vi.mock('../../components/common/LanguageSwitcher', () => ({ default: () => <div /> }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, opts) => (typeof opts === 'string' ? opts : opts?.defaultValue) || key }),
}));

const LocationProbe = () => {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}`}</div>;
};
const renderAt = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <App />
    <LocationProbe />
  </MemoryRouter>,
);

beforeEach(() => {
  grants.clear();
});

it.each([
  '/delivery/van-stock',
  '/delivery/van-stock?case=12',
  '/delivery/van-stock?count=9',
  '/delivery/van-stock?transfer=5',
])('opens %s for a user who holds can_manage_van_stock, keeping the query', async (path) => {
  grants.add('can_manage_van_stock');

  renderAt(path);

  const search = path.includes('?') ? path.slice(path.indexOf('?')) : '';
  expect(await screen.findByText(`van-stock-page ${search}`.trim())).toBeInTheDocument();
  expect(screen.getByTestId('location')).toHaveTextContent(path);
});

it('sends anyone else to the dashboard, replacing the entry', async () => {
  grants.add('can_view_admin_panel');

  renderAt('/delivery/van-stock?case=12');

  expect(await screen.findByText('dashboard-page')).toBeInTheDocument();
  expect(screen.queryByText(/van-stock-page/)).toBeNull();
  expect(screen.getByTestId('location')).toHaveTextContent('/dashboard');
});
