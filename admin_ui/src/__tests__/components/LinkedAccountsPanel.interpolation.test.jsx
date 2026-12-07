/**
 * The customer-link panel's copy carries its names and numbers in every language (owner-decisions batch 2026-12-04,
 * O5): the member's name, the in-flight order count and the suggestion's evidence are i18next vars, so the seeded uz
 * rows (scripts/seed_customer_link_translations.py) show them. `t` is a real i18next instance holding those rows
 * (src/testing/seededUiCatalog.js); only the HTTP layer (adminService) is mocked.
 */
import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { message } from 'antd';

import LinkedAccountsPanel from '../../components/LinkedAccountsPanel';
import adminService from '../../services/adminService';
import { useAuthStore } from '../../stores/authStore';

vi.mock('../../services/adminService');
vi.mock('react-i18next', async () => {
  const { loadUiCatalog, uiT } = await import('../../testing/seededUiCatalog');
  const t = uiT(loadUiCatalog([
    'ui.users.linked_accounts.unlink',
    'ui.users.linked_accounts.not_same_person',
    'ui.users.linked_accounts.unlink_title',
    'ui.users.linked_accounts.dismiss_title',
    'ui.users.linked_accounts.unlink_non_terminal_warning',
    'ui.users.linked_accounts.suggestion_evidence',
  ]), 'uz');
  return { useTranslation: () => ({ t }) };
});
vi.mock('antd', async () => {
  const actual = await vi.importActual('antd');
  return {
    ...actual,
    message: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(), loading: vi.fn(), destroy: vi.fn(), open: vi.fn() },
  };
});

const USER = { id: 11, first_name: 'Alice', last_name: 'Tester', phone: '+998900000001' };

const renderPanel = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <LinkedAccountsPanel user={USER} />
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  useAuthStore.setState({ permissions: { can_manage_users: true } });
  adminService.getLinkedAccounts.mockResolvedValue({
    data: {
      canonical_customer_id: 5,
      primary_user_id: 11,
      members: [
        { id: 11, first_name: 'Alice', last_name: 'Tester', phone: '+998900000001' },
        { id: 12, first_name: 'Bob', last_name: 'Second', phone: '+998900000002' },
      ],
    },
  });
  adminService.getLinkSuggestions.mockResolvedValue({
    data: {
      suggestions: [
        {
          user_id: 21,
          first_name: 'Carl',
          last_name: 'Candidate',
          phone: '+998900000099',
          min_distance_km: 0.05,
          shared_geo_customer_count: 2,
          score: 0.9,
        },
      ],
    },
  });
  adminService.unlinkAccount.mockResolvedValue({
    data: {
      canonical_customer_id: 5,
      remaining_member_ids: [11],
      new_primary_user_id: 11,
      non_terminal_orders: [
        { order_id: 900, order_number: 'ORD-900', user_id: 12, status: 'confirmed' },
        { order_id: 901, order_number: 'ORD-901', user_id: 12, status: 'out_for_delivery' },
      ],
    },
  });
});

describe('LinkedAccountsPanel in uz: the seeded rows carry the names and numbers', () => {
  it('the unlink title names the member, and the warning counts the in-flight orders', async () => {
    const user = userEvent.setup();
    renderPanel();

    const bobRow = (await screen.findByText(/Bob Second/)).closest('li');
    await user.click(within(bobRow).getByRole('button', { name: 'Ajratish' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Bob Second bu mijozdan ajratilsinmi?')).toBeInTheDocument();

    await user.type(within(dialog).getByRole('textbox'), 'Accidental merge');
    await user.click(within(dialog).getByRole('button', { name: /confirm/i }));
    await waitFor(() => expect(message.warning).toHaveBeenCalledWith(
      "Tekshirish kerak bo'lgan jarayondagi buyurtmalar: 2",
    ));
  });

  it('the dismiss title names the suggested person', async () => {
    const user = userEvent.setup();
    renderPanel();

    expect(await screen.findByText(/Carl Candidate/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Boshqa shaxs' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Carl Candidate boshqa shaxs deb belgilansinmi?')).toBeInTheDocument();
  });

  it('the suggestion evidence shows its distance, shared addresses and score', async () => {
    renderPanel();

    expect(await screen.findByText(
      '0.05 km uzoqlikda · 2 ta umumiy manzil · ball 0.9',
    )).toBeInTheDocument();
  });
});
