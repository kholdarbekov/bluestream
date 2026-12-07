/**
 * The reward delete confirmation names the reward in every language (owner-decisions batch 2026-12-04, O5): the name
 * is an i18next var, so the seeded uz row (`ui.loyalty.reward_delete_confirm_message`,
 * scripts/seed_backend_translations.py) shows it. `t` is a real i18next instance holding that row
 * (src/testing/seededUiCatalog.js); only the HTTP layer (adminService) is mocked.
 */
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Modal } from 'antd';

import LoyaltyRewards from '../../pages/LoyaltyRewards';
import adminService from '../../services/adminService';

vi.mock('../../services/adminService', () => ({
  __esModule: true,
  default: {
    getLoyaltyRewards: vi.fn(),
    getLoyaltyReward: vi.fn(),
    getLoyaltyPrograms: vi.fn(),
    createLoyaltyReward: vi.fn(),
    updateLoyaltyReward: vi.fn(),
    deleteLoyaltyReward: vi.fn(),
    getProducts: vi.fn(),
  },
}));
vi.mock('../../utils/exportUtils', () => ({
  __esModule: true,
  default: { exportLoyaltyRewards: vi.fn() },
}));
vi.mock('react-i18next', async () => {
  const { loadUiCatalog, uiT } = await import('../../testing/seededUiCatalog');
  const t = uiT(loadUiCatalog(['ui.loyalty.reward_delete_confirm_message']), 'uz');
  return { useTranslation: () => ({ t, i18n: { language: 'uz' } }) };
});

afterEach(() => {
  Modal.destroyAll();
});

it('the delete confirmation names the reward in uz', async () => {
  adminService.getLoyaltyRewards.mockResolvedValue({
    items: [{
      id: 5,
      name: 'Qishki sovg\'a',
      program_id: 1,
      program_name: 'Gold',
      reward_type: 'discount',
      points_cost: 100,
      is_active: true,
    }],
    total: 1,
  });
  adminService.getLoyaltyPrograms.mockResolvedValue({ items: [{ id: 1, name: 'Gold' }], total: 1 });
  adminService.getLoyaltyReward.mockResolvedValue({});
  adminService.getProducts.mockResolvedValue({ data: { items: [] } });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}><LoyaltyRewards /></QueryClientProvider>);

  const row = (await screen.findByText("Qishki sovg'a")).closest('tr');
  // View, Edit, Delete: the row's third action.
  fireEvent.click(row.querySelectorAll('button')[2]);

  expect(await screen.findByText("Qishki sovg'a mukofotini o'chirishni tasdiqlaysizmi?")).toBeInTheDocument();
  expect(adminService.deleteLoyaltyReward).not.toHaveBeenCalled();
});
