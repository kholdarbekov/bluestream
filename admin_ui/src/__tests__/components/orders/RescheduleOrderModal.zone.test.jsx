/**
 * Reschedule modal: an order whose address is outside the delivery zone is never rescheduled (zone refusal, owner
 * 2026-12-14, decision 5; plan docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §4.8, Batch C).
 *
 * The backend answers it twice, and the modal words both from the one seeded row
 * `ui.orders.reschedule_error.ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE`, never the raw code or the server's English:
 * - the fresh detail read (GET /admin/orders/<id>) publishes `can_reschedule: false` with the code as
 *   `reschedule_block_code`, so the modal opens on the reason and no form;
 * - a Save from a read made before the address left the zone is refused by PATCH /admin/orders/<id>/schedule with
 *   the code in `data.error_code`. The modal names the code in `handledErrorCodes` (so api.js does not toast it too)
 *   and shows the seeded sentence inline.
 *
 * Only the axios instance (services/api) is mocked. The copy reads its seeded rows (scripts/seed_backend_translations.py)
 * through a real i18next instance (src/testing/seededUiCatalog.js); other keys read the call site's English.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import dayjs from 'dayjs';

import RescheduleOrderModal, { RESCHEDULE_ERROR_MESSAGES } from '../../../components/orders/RescheduleOrderModal';
import api from '../../../services/api';
import { loadUiCatalog } from '../../../testing/seededUiCatalog';

vi.mock('../../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));

const { KEY, copy } = vi.hoisted(() => ({
  KEY: 'ui.orders.reschedule_error.ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE',
  copy: { lang: 'en' },
}));
vi.mock('react-i18next', async () => {
  const { loadUiCatalog: load, uiT } = await import('../../../testing/seededUiCatalog');
  const t = uiT(load([KEY]), () => copy.lang);
  return { useTranslation: () => ({ t }) };
});

const CODE = 'ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE';
const SEEDED = loadUiCatalog([KEY]);
// The service's own English sentence (api.orders.error.reschedule_outside_delivery_zone): never what the admin reads.
const SERVER_SENTENCE = "This order's address is outside the delivery area. Change the order's address first, then reschedule.";

const day = (offset) => dayjs().add(offset, 'day').format('YYYY-MM-DD');

// GET /admin/orders/<id>: the schedule block (order_schedule_fields(detail=True)) the modal reads.
const detailOf = (overrides = {}) => ({
  id: 421,
  order_number: 'TG_000421_26',
  status: 'confirmed',
  delivery_date: day(1),
  delivery_window: null,
  awaiting_new_date: false,
  can_reschedule: true,
  reschedule_block_code: null,
  reschedule_notifies_customer: false,
  reschedule_customer_channel: 'telegram',
  reschedule_driver_losing_stop: null,
  reschedule_min_date: day(0),
  reschedule_max_date: day(15),
  delivery_zone_hold: false,
  ...overrides,
});

// An axios rejection shaped like validation_error_response: the code rides in `data.error_code`.
const refusal = (sentence, errorCode) => Object.assign(new Error('Request failed with status code 400'), {
  response: {
    status: 400,
    data: { success: false, message: 'Validation failed', errors: [sentence], data: { error_code: errorCode } },
  },
});

const renderModal = (detail) => {
  api.get.mockImplementation(async (url) => {
    if (url === `/admin/orders/${detail.id}`) return { data: { success: true, data: { order: detail } } };
    if (url === '/admin/settings/client') return { data: { success: true, data: {} } };
    throw new Error(`unexpected GET ${url}`);
  });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <RescheduleOrderModal orderId={detail.id} open onClose={vi.fn()} onRescheduled={vi.fn()} />
    </QueryClientProvider>,
  );
  return screen.findByRole('dialog', { name: 'Reschedule delivery' });
};

beforeEach(() => {
  vi.clearAllMocks();
  copy.lang = 'en';
});

it('maps the code to its seeded row', () => {
  expect(RESCHEDULE_ERROR_MESSAGES.get(CODE)).toEqual([KEY, SEEDED.en[KEY]]);
});

it.each(['en', 'uz', 'ru'])('opens on the seeded reason and no form when the read refuses it (%s)', async (lang) => {
  copy.lang = lang;
  const modal = await renderModal(detailOf({ can_reschedule: false, reschedule_block_code: CODE, delivery_zone_hold: true }));

  const alert = await within(modal).findByText(SEEDED[lang][KEY]);
  expect(alert.closest('.ant-alert')).toHaveClass('ant-alert-error');
  expect(within(modal).queryByRole('button', { name: 'Save' })).toBeNull();
  expect(within(modal).queryByText(CODE)).toBeNull();
  expect(api.patch).not.toHaveBeenCalled();
});

it('words a Save the backend refuses from the seeded row, inline, and names the code so api.js stays silent', async () => {
  const detail = detailOf();
  const modal = await renderModal(detail);
  api.patch.mockRejectedValue(refusal(SERVER_SENTENCE, CODE));

  fireEvent.click(await within(modal).findByRole('radio', { name: 'Evening' }));
  const save = within(modal).getByRole('button', { name: 'Save' });
  await waitFor(() => expect(save).toBeEnabled());
  fireEvent.click(save);

  await within(modal).findByText(SEEDED.en[KEY]);
  expect(within(modal).queryByText(SERVER_SENTENCE)).toBeNull();
  expect(api.patch).toHaveBeenCalledTimes(1);
  const [url, body, config] = api.patch.mock.calls[0];
  expect(url).toBe(`/admin/orders/${detail.id}/schedule`);
  expect(body).toMatchObject({ delivery_date: day(1) });
  expect(config.handledErrorCodes).toContain(CODE);
  expect(config.handledErrorCodes).toEqual([...RESCHEDULE_ERROR_MESSAGES.keys()]);
});
