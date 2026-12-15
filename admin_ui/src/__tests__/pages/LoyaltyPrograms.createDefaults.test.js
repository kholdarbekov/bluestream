import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import LoyaltyPrograms from '../../pages/LoyaltyPrograms';
import api from '../../services/api';

// The real adminService over a mocked HTTP layer: the page reads the list envelope's `meta` exactly as the
// backend's GET /admin/loyalty/programs sends it (paginated_response's additional_meta).
vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));

vi.mock('../../utils/exportUtils', () => ({
  __esModule: true,
  default: { exportLoyaltyPrograms: vi.fn() },
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, opts) => (opts && opts.defaultValue) || key,
  }),
}));

// Distinct from every value the form ever hardcoded (250 / 100 / 50 / 25 / 365 / 100 / 5 / '50,100,200' / 7 / 5),
// so a leftover copy in the page cannot pass.
const BACKEND_DEFAULTS = {
  is_active: true,
  is_default: false,
  uzs_per_point: 333,
  signup_bonus: 111,
  referral_bonus: 44,
  birthday_bonus: 22,
  points_expiry_days: 180,
  min_redemption_points: 77,
  surprise_enabled: false,
  surprise_chance_percent: 9,
  surprise_amounts: '10,20',
  surprise_cooldown_days: 3,
  surprise_daily_cap: 2,
};

const createWrapper = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
};

describe('LoyaltyPrograms page — Create Program starts from the backend defaults', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockImplementation((url) => {
      if (url === '/admin/loyalty/programs') {
        return Promise.resolve({
          data: {
            success: true,
            data: { items: [] },
            meta: { page: 1, per_page: 20, total: 0, pages: 0, new_program_defaults: BACKEND_DEFAULTS },
          },
        });
      }
      return Promise.resolve({ data: { success: true, data: {} } });
    });
    api.post.mockResolvedValue({ data: { success: true, data: { program: { id: 9, name: 'Aqua Club' } } } });
  });

  it('fills the form with the published defaults and sends them on create', async () => {
    render(<LoyaltyPrograms />, { wrapper: createWrapper() });
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/admin/loyalty/programs', expect.anything()));
    expect(await screen.findByText('Total Programs')).toBeInTheDocument();

    // Create Program waits for the list (it carries the new-program defaults).
    const createButton = screen.getByRole('button', { name: /Create Program/ });
    await waitFor(() => expect(createButton).toBeEnabled());
    fireEvent.click(createButton);

    expect(await screen.findByLabelText('UZS per AquaCoin')).toHaveValue('333');
    expect(screen.getByLabelText('Sign-up Bonus')).toHaveValue('111');
    expect(screen.getByLabelText('Referral Bonus')).toHaveValue('44');
    expect(screen.getByLabelText('Birthday Bonus')).toHaveValue('22');
    expect(screen.getByLabelText('AquaCoins Expiry Days')).toHaveValue('180');
    expect(screen.getByLabelText('Minimum Redemption AquaCoins')).toHaveValue('77');
    expect(screen.getByLabelText('Reward Amounts (comma-separated)')).toHaveValue('10,20');

    fireEvent.change(screen.getByLabelText('Program Name'), { target: { value: 'Aqua Club' } });
    fireEvent.submit(screen.getByLabelText('Program Name').closest('form'));

    await waitFor(() => expect(api.post).toHaveBeenCalled());
    const [url, payload] = api.post.mock.calls[0];
    expect(url).toBe('/admin/loyalty/programs');
    expect(payload).toEqual(expect.objectContaining({ ...BACKEND_DEFAULTS, name: 'Aqua Club' }));
  });

  it('keeps Create Program disabled while the list has not brought the defaults', async () => {
    // A failed list read leaves no defaults: an empty form would show Active off while the backend stores it on.
    api.get.mockImplementation((url) =>
      url === '/admin/loyalty/programs'
        ? Promise.reject(new Error('network down'))
        : Promise.resolve({ data: { success: true, data: {} } }),
    );
    render(<LoyaltyPrograms />, { wrapper: createWrapper() });
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/admin/loyalty/programs', expect.anything()));

    const createButton = screen.getByRole('button', { name: /Create Program/ });
    expect(createButton).toBeDisabled();
    fireEvent.click(createButton);
    expect(screen.queryByLabelText('UZS per AquaCoin')).not.toBeInTheDocument();
  });
});
