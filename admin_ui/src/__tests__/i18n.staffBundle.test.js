/**
 * The staff pages read their own words, never another page's (decision batch 2026-12-02, B21).
 *
 * `i18n.js` falls back from every namespace to `common`, which unions every `ui` and `ui_*` row. While page seeds
 * stored BARE keys, the Operators search box `t('staff:search_placeholder')` fell through to `common` and showed
 * "Search categories..." or "Search translations..." — whichever page's seed ran last. The API now serves a page's
 * rows under their page prefix in `common` (`ui_product_categories.search_placeholder`) and unprefixed only in the
 * page's own namespace, and shared words come from `ui.common.*`.
 *
 * This drives a REAL i18next instance loaded with the bundles in exactly that shape — the `{lng: {ns: {...}}}`
 * envelope `GET /api/v1/translations/uz/staff+common` returns — and renders the real Operators page through the real
 * react-i18next binding. Only the staff API is mocked.
 */
import React from 'react';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import i18next from 'i18next';
import { I18nextProvider, initReactI18next } from 'react-i18next';

import Operators from '../pages/Operators';
import staffService from '../services/staffService';
import { createParseMissingKeyHandler } from '../utils/missingTranslation';

vi.mock('../services/staffService');

vi.setConfig({ testTimeout: 20000 });

// The multi-load response for `uz/staff+common` after the B21 seeds and migration.
const SERVED = {
  uz: {
    staff: {
      search_placeholder: 'Qidirish...',
      status: 'Holati',
      active: 'Faol',
      inactive: 'Nofaol',
      name: 'Ism',
      actions: 'Amallar',
      invite: 'Taklif',
    },
    common: {
      // Shared words: the shared `ui` category, dotted.
      'ui.common.refresh': 'Yangilash',
      'ui.common.total': 'Jami',
      'ui.common.view': "Ko'rish",
      'ui.common.edit': 'Tahrirlash',
      // Other pages' rows, carried by the `common` union under their page prefix.
      'ui_product_categories.search_placeholder': 'Kategoriyalarni qidirish...',
      'ui_translations_page.search_placeholder': 'Tarjimalarni qidirish...',
      'ui_tryouts.search_placeholder': "Sinov / telefon / ism bo'yicha qidirish",
      'ui_staff.search_placeholder': 'Qidirish...',
      'ui_bottle_tracking.view': "Ko'rish (idish)",
    },
  },
};

const OPERATOR = {
  id: 52, first_name: 'Dilnoza', last_name: 'Rashidova', full_name: 'Dilnoza Rashidova', phone: '+998901234590',
  email: 'dilnoza@example.com', status: 'active', staff_roles: ['operator'],
  telegram_linked: false, last_login: null, created_at: '2026-09-01T00:00:00Z',
};

const makeI18n = () => {
  const instance = i18next.createInstance();
  instance.use(initReactI18next).init({
    lng: 'uz',
    fallbackLng: false,
    initImmediate: false,
    resources: SERVED,
    ns: ['common', 'staff'],
    // The production settings that decide where a key resolves (admin_ui/src/i18n.js).
    defaultNS: 'common',
    fallbackNS: ['common'],
    interpolation: { escapeValue: false },
    react: { useSuspense: false },
    parseMissingKeyHandler: createParseMissingKeyHandler(false),
  });
  return instance;
};

const renderOperators = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <I18nextProvider i18n={makeI18n()}>
      <MemoryRouter initialEntries={['/staff/operators']}>
        <QueryClientProvider client={queryClient}>
          <Operators />
        </QueryClientProvider>
      </MemoryRouter>
    </I18nextProvider>,
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  staffService.getOperators.mockResolvedValue({
    data: { data: { items: [OPERATOR] }, meta: { total: 1, summary: {} } },
  });
});

it("shows the staff page's own search placeholder, not another page's", async () => {
  renderOperators();
  await screen.findByRole('row', { name: /Dilnoza/ });

  expect(screen.getByPlaceholderText('Qidirish...')).toBeInTheDocument();
  expect(screen.queryByPlaceholderText('Kategoriyalarni qidirish...')).toBeNull();
  expect(screen.queryByPlaceholderText('Tarjimalarni qidirish...')).toBeNull();
});

it('reads the shared words from ui.common, in the admin language', async () => {
  renderOperators();
  const row = await screen.findByRole('row', { name: /Dilnoza/ });

  expect(screen.getByRole('button', { name: /Yangilash/ })).toBeInTheDocument();
  expect(row).toHaveTextContent("Ko'rish");
  expect(row).not.toHaveTextContent('(idish)');
  expect(row).toHaveTextContent('Tahrirlash');
  expect(screen.getByText('Jami: 1')).toBeInTheDocument();
});
