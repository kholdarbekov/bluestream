import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import Tryouts from '../../pages/Tryouts';
import adminService from '../../services/adminService';
import tryoutService from '../../services/tryoutService';

/**
 * The driver Selects on this page must emit `user_id` (the users.id that every
 * *_user_id column FKs to), never `id` (the delivery_persons PK).
 *
 * Production shipped `driver.user_id || driver.id` while the backing endpoint
 * (`GET /admin/delivery-personnel`) did not serialize `user_id` at all, so the
 * fallback always fired and a delivery_persons.id was written into
 * `tryout_tasks.assigned_driver_user_id`. The two id spaces overlap numerically,
 * so the task silently pointed at an unrelated customer and the Tasks tab
 * rendered that customer's name in the Driver column.
 *
 * The fixture keeps `id` and `user_id` far apart on purpose. The pre-existing
 * suite could not catch this: the page test mocked an EMPTY driver list (so the
 * `||` never evaluated) and the component test mocked `{user_id: 9}` — a shape
 * the real endpoint never returned — which exercised the correct branch and left
 * the buggy fallback dead under test.
 */
vi.mock('../../components/AddressMapPicker', () => ({
  default: () => <div data-testid="address-map-picker">Map</div>,
}));

vi.mock('../../services/adminService', () => ({
  __esModule: true,
  default: {
    getProducts: vi.fn(),
    getDeliveryPersonnel: vi.fn(),
  },
}));

vi.mock('../../services/tryoutService', () => ({
  __esModule: true,
  default: {
    getTryouts: vi.fn(),
    exportTryouts: vi.fn(),
    assignTask: vi.fn(),
  },
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, opts) => (opts && opts.defaultValue) || key }),
}));

const DELIVERY_PERSON_ID = 7;
const DRIVER_USER_ID = 175;
const DRIVER_NAME = 'Nurdaulet';

const createWrapper = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
};

// The driver filter is the 3rd Select in the filter card (status, pickup_state,
// driver). Matching on the placeholder text is unambiguous — the table's own
// "Driver" column header lives outside `.ant-select`.
function driverFilterSelector() {
  const placeholder = Array.from(document.querySelectorAll('.ant-select-selection-placeholder'))
    .find((node) => node.textContent === 'Driver');
  return placeholder ? placeholder.closest('.ant-select').querySelector('.ant-select-selector') : null;
}

function driverOption() {
  return document.querySelector(`.ant-select-dropdown .ant-select-item-option[title="${DRIVER_NAME}"]`);
}

describe('Tryouts driver Selects use the users.id space', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    adminService.getProducts.mockResolvedValue({ data: { items: [], total: 0 } });
    adminService.getDeliveryPersonnel.mockResolvedValue({
      data: {
        items: [{
          id: DELIVERY_PERSON_ID,
          user_id: DRIVER_USER_ID,
          full_name: DRIVER_NAME,
          phone: '+998900000001',
          can_be_assigned: true,
        }],
        total: 1,
      },
    });
    tryoutService.getTryouts.mockResolvedValue({ items: [], total: 0, summary: {} });
  });

  it('filters by the driver user_id, not the delivery_persons id', async () => {
    render(<Tryouts />, { wrapper: createWrapper() });

    await waitFor(() => expect(driverFilterSelector()).toBeTruthy());
    fireEvent.mouseDown(driverFilterSelector());

    await waitFor(() => expect(driverOption()).toBeTruthy());
    fireEvent.click(driverOption());

    await waitFor(() => {
      expect(tryoutService.getTryouts).toHaveBeenCalledWith(
        expect.objectContaining({ driver_id: DRIVER_USER_ID }),
      );
    });
    expect(tryoutService.getTryouts).not.toHaveBeenCalledWith(
      expect.objectContaining({ driver_id: DELIVERY_PERSON_ID }),
    );
  });

  it('omits a driver whose user_id is missing rather than falling back to its id', async () => {
    // A serializer regression must fail loudly, not silently target the wrong
    // account — the exact failure mode that produced the production incident.
    adminService.getDeliveryPersonnel.mockResolvedValue({
      data: {
        items: [{ id: DELIVERY_PERSON_ID, full_name: DRIVER_NAME, phone: '+998900000001', can_be_assigned: true }],
        total: 1,
      },
    });

    render(<Tryouts />, { wrapper: createWrapper() });

    await waitFor(() => expect(driverFilterSelector()).toBeTruthy());
    fireEvent.mouseDown(driverFilterSelector());

    // The dropdown opens, but the unusable driver must not be offered at all —
    // the old `|| driver.id` fallback rendered it and shipped the wrong id space.
    await waitFor(() => expect(document.querySelector('.ant-select-dropdown')).toBeTruthy());
    expect(driverOption()).toBeNull();

    expect(tryoutService.getTryouts).not.toHaveBeenCalledWith(
      expect.objectContaining({ driver_id: DELIVERY_PERSON_ID }),
    );
  });
});

describe('Tryouts offers only drivers who can be assigned', () => {
  const ACTIVE = { id: 7, user_id: 175, full_name: 'Nurdaulet', phone: '+998900000001', is_active: true, can_be_assigned: true };
  // The profile is still active: only `can_be_assigned` says that he lost the role or the account.
  const INACTIVE = { id: 8, user_id: 176, full_name: 'Profile Name', phone: '+998900000002', is_active: true, can_be_assigned: false };
  const TRYOUT = {
    id: 1,
    tryout_number: 'TRY_000001_26',
    status: 'active',
    outcome: 'pending',
    trial_contact: { first_name: 'Trial', full_name: 'Trial Customer', phone: '+998901112233' },
    address_snapshot: { full_address: '12 Sample Street' },
    items: [],
    tasks: [{ id: 12, task_type: 'handoff', status: 'assigned' }],
  };

  beforeEach(() => {
    vi.clearAllMocks();
    adminService.getProducts.mockResolvedValue({ data: { items: [], total: 0 } });
    adminService.getDeliveryPersonnel.mockResolvedValue({ data: { items: [ACTIVE, INACTIVE], total: 2 } });
    tryoutService.getTryouts.mockResolvedValue({ items: [TRYOUT], total: 1, summary: {} });
  });

  const clickButton = (label) => fireEvent.click(
    Array.from(document.querySelectorAll('button')).find((button) => button.textContent.includes(label))
  );

  const renderPage = async () => {
    render(<Tryouts />, { wrapper: createWrapper() });
    await screen.findByText('TRY_000001_26');
  };

  // Opens one Select and returns the labels its own dropdown offers.
  const offeredBy = async (select) => {
    fireEvent.mouseDown(select.querySelector('.ant-select-selector'));
    const listId = select.querySelector('input').getAttribute('aria-controls');
    await waitFor(() => expect(document.getElementById(listId)).toBeTruthy());
    return Array.from(
      document.getElementById(listId).closest('.ant-select-dropdown').querySelectorAll('.ant-select-item-option-content')
    ).map((node) => node.textContent);
  };
  const formSelect = (field) => document.getElementById(field).closest('.ant-select');

  it('keeps an inactive driver in the filter but not in the create form', async () => {
    await renderPage();

    expect(await offeredBy(driverFilterSelector().closest('.ant-select'))).toEqual(['Nurdaulet', 'Profile Name']);

    clickButton('Create Try-out');
    expect(await offeredBy(formSelect('assigned_driver_user_id'))).toEqual(['Nurdaulet']);
  });

  it('does not offer an inactive driver in the Assign task form', async () => {
    await renderPage();

    clickButton('Assign');

    expect(await offeredBy(formSelect('assignedDriverUserId'))).toEqual(['Nurdaulet']);
  });

  it.each([
    ['his account name', [ACTIVE, INACTIVE], 'Account Name', 'Account Name'],
    ['his account name when he has no driver profile', [ACTIVE], 'Account Name', 'Account Name'],
    ['his phone when nothing holds a name', [ACTIVE, { ...INACTIVE, full_name: '' }], '', '+998900000002'],
    ['his number, marked as one, when nothing else is known', [ACTIVE], '', '#176'],
  ])('keeps the current inactive driver selectable on edit, by name: %s', async (_, personnel, name, label) => {
    adminService.getDeliveryPersonnel.mockResolvedValue({ data: { items: personnel, total: personnel.length } });
    tryoutService.getTryouts.mockResolvedValue({
      items: [{ ...TRYOUT, open_task_driver: { user_id: INACTIVE.user_id, name } }],
      total: 1,
      summary: {},
    });
    await renderPage();

    clickButton('Edit');

    const select = formSelect('assigned_driver_user_id');
    await waitFor(() => expect(select.querySelector('.ant-select-selection-item')?.textContent).toBe(label));
    const offered = await offeredBy(select);
    expect(offered).toEqual(['Nurdaulet', label]);
    expect(offered.filter((text) => /^\d*$/.test(text))).toEqual([]);
  });

  it('lists the current driver once on edit when he can still be assigned', async () => {
    tryoutService.getTryouts.mockResolvedValue({
      items: [{ ...TRYOUT, open_task_driver: { user_id: ACTIVE.user_id, name: 'Nurdaulet' } }],
      total: 1,
      summary: {},
    });
    await renderPage();

    clickButton('Edit');

    expect(await offeredBy(formSelect('assigned_driver_user_id'))).toEqual(['Nurdaulet']);
  });
});
