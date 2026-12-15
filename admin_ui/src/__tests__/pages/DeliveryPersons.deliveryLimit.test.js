/**
 * A driver has no delivery limit (owner decision 16, 2026-12-14): self-claim never had one, and the admin reassign
 * lost its cap so both follow one rule. The driver form therefore has no limit field and never sends one, and the
 * assign dialog shows each driver's active deliveries as a plain count, not "count/limit".
 *
 * Only the axios instance (services/api) is mocked: the real staffService builds every request.
 */
import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

import AssignDeliveryModal from '../../components/AssignDeliveryModal';
import DeliveryPersons from '../../pages/DeliveryPersons';
import api from '../../services/api';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('../../components/DeliveryMap', () => ({ default: () => <div data-testid="delivery-map" /> }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, fallback) => (typeof fallback === 'string' ? fallback : key) }),
}));

vi.setConfig({ testTimeout: 20000 });

// An existing row may still carry the old column's value: nothing shows or sends it.
const DRIVER = {
  id: 14, user_id: 41, full_name: 'Aziz Driver', phone: '+998901234574', email: null, is_active: true, is_available: true,
  vehicle_type: null, vehicle_number: null, max_concurrent_deliveries: 3, working_hours_start: '09:00',
  working_hours_end: '18:00', total_deliveries: 0, current_active_deliveries: 4, average_rating: 0,
  notifications_muted: false, staff_roles: ['delivery_driver'],
};
const page = (items) => ({ data: { success: true, data: { items }, meta: { total: items.length, has_next: false, summary: {} } } });

const serve = () => {
  api.get.mockImplementation(async (url) => {
    if (url === '/admin/staff/delivery-persons') return page([DRIVER]);
    if (url === '/admin/settings/client') return { data: { success: true, data: {} } };
    throw new Error(`unexpected GET ${url}`);
  });
  api.post.mockResolvedValue({ data: { success: true, data: { delivery_person: DRIVER } } });
};

const renderPage = async (ui) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <MemoryRouter>
      <QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>
    </MemoryRouter>,
  );
  await act(async () => {});
};

beforeEach(() => {
  vi.clearAllMocks();
  serve();
});

it('a new driver is created with no delivery limit field', async () => {
  await renderPage(<DeliveryPersons />);
  await screen.findByRole('row', { name: /Aziz Driver/ });

  fireEvent.click(screen.getByRole('button', { name: /staff:add_delivery_person/ }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).queryByLabelText('staff:max_concurrent')).toBeNull();

  fireEvent.change(within(dialog).getByLabelText('staff:name'), { target: { value: 'Bobur Driver' } });
  fireEvent.change(within(dialog).getByLabelText('staff:phone'), { target: { value: '+998901234575' } });
  fireEvent.click(within(dialog).getByRole('button', { name: /Save/ }));

  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
  const [url, body] = api.post.mock.calls[0];
  expect(url).toBe('/admin/staff/delivery-persons');
  expect(body).not.toHaveProperty('max_concurrent_deliveries');
});

it('editing a driver offers no delivery limit', async () => {
  await renderPage(<DeliveryPersons />);
  const row = await screen.findByRole('row', { name: /Aziz Driver/ });

  fireEvent.click(within(row).getByRole('button', { name: /Edit/ }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).queryByLabelText('staff:max_concurrent')).toBeNull();
});

it('the assign dialog shows a driver\'s active deliveries with no limit', async () => {
  await renderPage(
    <AssignDeliveryModal open onCancel={() => {}} deliveryId={7} currentPersonId={null} onSuccess={() => {}} />,
  );

  const dialog = await screen.findByRole('dialog');
  fireEvent.mouseDown(dialog.querySelector('.ant-select-selector'));
  await waitFor(() => expect(document.querySelector('.ant-select-item-option')).toBeTruthy());
  const option = document.querySelector('.ant-select-item-option').textContent;
  expect(option).toContain('Aziz Driver');
  expect(option).toContain('4');
  expect(option).not.toContain('/');
});
