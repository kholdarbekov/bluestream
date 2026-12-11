/**
 * The "Unfinished sign-ups" page: the live and the dry-run figures of the reminder ladders. The payload is the one
 * tests/fixtures/admin_onboarding_reminders/summary.json holds (the backend's own summary of the seeded scenario in
 * tests/integration/test_admin_onboarding_reminders_summary_api.py, held to the service by
 * tests/contract/test_onboarding_reminders_summary_matches_admin_fixture.py). Only the axios instance is mocked.
 */
import fs from 'node:fs';
import path from 'node:path';
import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import OnboardingReminders from '../../pages/OnboardingReminders';
import api from '../../services/api';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    i18n: { language: 'en' },
    // Reads back the inline English default (`t(key, 'English')`).
    t: (key, fallback) => (typeof fallback === 'string' ? fallback : key),
  }),
}));

const REPO = path.resolve(process.cwd(), '..');
// Repo file named in this test (never user input).
const SUMMARY = JSON.parse(fs.readFileSync(path.join(REPO, 'tests/fixtures/admin_onboarding_reminders/summary.json'), 'utf8'));

const renderPage = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <OnboardingReminders />
    </QueryClientProvider>,
  );
};

// The cells of the table row keyed `key` inside one section's table.
const rowCells = (section, tableId, key) => {
  const table = within(section).getByTestId(`${section.getAttribute('data-testid')}-${tableId}`);
  const row = table.querySelector(`tr[data-row-key="${key}"]`);
  return Array.from(row.querySelectorAll('td')).map((cell) => cell.textContent);
};

describe('OnboardingReminders', () => {
  beforeEach(() => {
    api.get.mockReset();
    api.get.mockResolvedValue({ data: { success: true, data: SUMMARY } });
  });

  it('reads the summary endpoint and shows the live and the dry-run sections apart', async () => {
    renderPage();
    const live = await screen.findByTestId('onboarding-live');
    const dry = screen.getByTestId('onboarding-dry-run');

    expect(api.get).toHaveBeenCalledWith('/admin/onboarding-reminders/summary');
    expect(within(live).getByText('Live')).toBeInTheDocument();
    expect(within(dry).getByText('Dry run (nothing sent)')).toBeInTheDocument();
  });

  it('shows each set its own sent and open figures (a swapped section fails)', async () => {
    renderPage();
    const live = await screen.findByTestId('onboarding-live');
    const dry = screen.getByTestId('onboarding-dry-run');

    // columns: label, phone, address, checkout (open), sent
    const liveAddress = rowCells(live, 'open', 'address');
    const dryAddress = rowCells(dry, 'open', 'address');
    expect(liveAddress).toEqual(['Address', String(SUMMARY.live.open.address.phone),
      String(SUMMARY.live.open.address.address), String(SUMMARY.live.open.address.checkout),
      String(SUMMARY.live.sent.address)]);
    expect(dryAddress).toEqual(['Address', String(SUMMARY.dry_run.open.address.phone),
      String(SUMMARY.dry_run.open.address.address), String(SUMMARY.dry_run.open.address.checkout),
      String(SUMMARY.dry_run.sent.address)]);
    expect(liveAddress).not.toEqual(dryAddress);
    expect(rowCells(live, 'open', 'cart').at(-1)).toBe(String(SUMMARY.live.sent.cart));
  });

  it('shows reminded against holdout as "<n> / <episodes>"', async () => {
    renderPage();
    const live = await screen.findByTestId('onboarding-live');
    const cart = SUMMARY.live.recovered_7d.cart;

    expect(rowCells(live, 'recovered', 'cart')).toEqual([
      'Checkout',
      `${cart.treated} / ${cart.treated_episodes}`,
      `${cart.holdout} / ${cart.holdout_episodes}`,
    ]);
  });

  it('shows the blocks, the stop taps, the help requests and every reason', async () => {
    renderPage();
    const live = await screen.findByTestId('onboarding-live');

    expect(within(live).getByText('Blocked the bot within 72 h').closest('tr')).toHaveTextContent(
      String(SUMMARY.live.blocks_72h),
    );
    expect(within(live).getByText('Stop taps').closest('tr')).toHaveTextContent(String(SUMMARY.live.stop_taps));
    expect(within(live).getByText('Help requests').closest('tr')).toHaveTextContent(
      String(SUMMARY.live.help_requests),
    );
    expect(within(live).getByText('Price').closest('tr')).toHaveTextContent(String(SUMMARY.live.reasons.price));
    expect(within(live).getByText('Later')).toBeInTheDocument();
  });

  it('renders a row or column for every code the summary publishes, in both sections', async () => {
    renderPage();
    const sections = {
      live: await screen.findByTestId('onboarding-live'),
      dry_run: screen.getByTestId('onboarding-dry-run'),
    };
    Object.entries(sections).forEach(([mode, section]) => {
      const figures = SUMMARY[mode];
      const id = section.getAttribute('data-testid');
      const openTable = within(section).getByTestId(`${id}-open`);
      const recoveredTable = within(section).getByTestId(`${id}-recovered`);
      Object.keys(figures.open).forEach((kind) => {
        expect(openTable.querySelector(`tr[data-row-key="${kind}"]`)).not.toBeNull();
      });
      // label + one cell per published step + sent
      const steps = Object.keys(Object.values(figures.open)[0]);
      Object.keys(figures.open).forEach((kind) => {
        expect(rowCells(section, 'open', kind)).toHaveLength(steps.length + 2);
      });
      Object.keys(figures.recovered_7d).forEach((kind) => {
        expect(recoveredTable.querySelector(`tr[data-row-key="${kind}"]`)).not.toBeNull();
      });
      expect(recoveredTable.querySelectorAll('tbody tr[data-row-key]')).toHaveLength(
        Object.keys(figures.recovered_7d).length,
      );
      const reasonRows = within(section).getByText('What stopped them').closest('.ant-descriptions')
        .querySelectorAll('tbody tr');
      expect(reasonRows).toHaveLength(Object.keys(figures.reasons).length);
    });
  });

  it('renders a code it has no label for, by its key, from the payload alone', async () => {
    const live = {
      ...SUMMARY.live,
      open: { ...SUMMARY.live.open, sms: { phone: 0, address: 7, checkout: 0 } },
      sent: { ...SUMMARY.live.sent, sms: 3 },
      reasons: { ...SUMMARY.live.reasons, too_far: 4 },
    };
    api.get.mockResolvedValue({ data: { success: true, data: { ...SUMMARY, live } } });
    renderPage();
    const section = await screen.findByTestId('onboarding-live');

    expect(rowCells(section, 'open', 'sms')).toEqual(['sms', '0', '7', '0', '3']);
    expect(within(section).getByText('too_far').closest('tr')).toHaveTextContent('4');
  });

  it('names the recovered figure by what the backend counts: a delivered order', async () => {
    renderPage();
    const live = await screen.findByTestId('onboarding-live');
    expect(within(live).getByText('Delivered within 7 days')).toBeInTheDocument();
  });

  it('shows an error when the summary cannot be read', async () => {
    api.get.mockRejectedValue(new Error('boom'));
    renderPage();
    await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument());
  });
});
