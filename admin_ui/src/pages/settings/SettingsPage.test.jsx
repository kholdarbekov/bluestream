/**
 * The admin Settings page (spec 2026-12-13 §7). The REAL page, settingsService and api.js run; only the wire is
 * stubbed (`api.defaults.adapter`), so every assertion on a request is the exact method, path and body the browser
 * sends to business_app/api/admin_settings.py (§6). i18n is the English fallback each call site passes.
 */
import React from 'react';
import axios, { AxiosError } from 'axios';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { message } from 'antd';
import toast from 'react-hot-toast';

vi.mock('react-hot-toast', () => ({ __esModule: true, default: { error: vi.fn(), success: vi.fn() } }));

const interpolate = (text, values) => String(text).replace(/\{\{\s*(\w+)\s*\}\}/g, (_, name) => values?.[name] ?? '');
const translate = (key, fallback, options) => {
  const text = typeof fallback === 'string' ? fallback : fallback?.defaultValue ?? key;
  return interpolate(text, typeof fallback === 'object' ? fallback : options);
};
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: translate }) }));

let api;
let SettingsPage;

beforeAll(async () => {
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { csrf_token: 'test-csrf' } });
  api = (await import('../../services/api')).default;
  SettingsPage = (await import('./SettingsPage')).default;
});

// --- The backend's payload (SettingsService.list_settings) ---------------------------------------------------------

const def = (overrides) => ({
  section: 'General',
  unit: null,
  min: null,
  max: null,
  choices: null,
  apply: 'live',
  restart_services: [],
  services: ['business_app'],
  warning: null,
  client: false,
  override_value: null,
  source: 'default',
  updated_at: null,
  updated_by: null,
  description: '',
  ...overrides,
  effective_value: overrides.effective_value !== undefined ? overrides.effective_value : overrides.default_value,
});

const GROUPS = [
  {
    id: 'orders',
    label: 'Orders',
    description: 'Order rules',
    related_pages: [{ slug: 'time_slots', label: 'Delivery time slots', path: '/delivery-time-slots' }],
  },
  { id: 'payments', label: 'Payments', description: 'Payment rules', related_pages: [] },
  { id: 'system', label: 'System', description: 'Jobs and housekeeping', related_pages: [] },
];

const SETTINGS = [
  def({
    key: 'MIN_ORDER_AMOUNT', group: 'orders', section: 'limits', type: 'int', label: 'Minimum order amount',
    description: 'Smallest order total a customer can place', unit: 'UZS', min: 0, max: 10000000,
    default_value: 20000, override_value: 25000, effective_value: 25000, source: 'override',
    updated_at: '2026-12-13T08:00:00Z', updated_by: 'Ali Valiyev',
  }),
  def({
    key: 'ORDER_AUTO_CONFIRM_ENABLED', group: 'orders', section: 'Confirmation', type: 'bool',
    label: 'Auto-confirm orders', default_value: true, warning: 'Turning this off holds every new order for a call.',
  }),
  def({
    key: 'CHECKOUT_PAYMENT_METHODS', group: 'orders', section: 'Checkout', type: 'str_list',
    label: 'Checkout payment methods', default_value: ['cash', 'click'],
  }),
  def({ key: 'EXTRA_FEES', group: 'orders', section: 'Checkout', type: 'json', label: 'Extra fees', default_value: { express: 5000 } }),
  def({
    key: 'PAYMENT_TIMEOUT_MINUTES', group: 'payments', section: 'Timeouts', type: 'int', label: 'Payment timeout',
    description: 'Minutes an unpaid online order waits', unit: 'minutes', min: 1, max: 1440,
    default_value: 15, effective_value: 60, source: 'environment',
  }),
  def({
    key: 'CASH_REMINDER_DAYS', group: 'payments', section: 'Reminders', type: 'int_list', label: 'Cash reminder days',
    default_value: [1, 3, 7],
  }),
  def({
    key: 'COD_MAX_AMOUNT_RATIO', group: 'payments', section: 'cash_on_delivery', type: 'decimal', label: 'COD ratio',
    default_value: '1.5', min: 0, max: 10,
  }),
  def({
    key: 'NOTIFY_CHANNELS', group: 'system', section: 'Maps', type: 'str_list', label: 'Notify channels',
    choices: ['telegram', 'email', 'slack'], default_value: ['telegram'],
  }),
  def({
    key: 'MAPS_PROVIDER', group: 'system', section: 'Maps', type: 'enum', label: 'Maps provider',
    choices: [{ value: 'osrm', label: 'OSRM' }, { value: 'here', label: 'HERE' }], default_value: 'osrm',
  }),
  def({
    key: 'BACKUP_TIME', group: 'system', section: 'Backups', type: 'time_hhmm', label: 'Backup time',
    description: 'Nightly database backup', default_value: '03:00', apply: 'restart', restart_services: ['celery_beat'],
  }),
];

const PAYLOAD = { groups: GROUPS, settings: SETTINGS };

// --- The wire ------------------------------------------------------------------------------------------------------

const ok = (config, data) => Promise.resolve({ data: { success: true, data }, status: 200, statusText: 'OK', headers: {}, config });
const refuse = (config, status, body) => Promise.reject(
  new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, null, {
    status, statusText: '', data: body, headers: {}, config,
  }),
);

/** Answers the page's routes; `answers` overrides one by `"METHOD path"` (a payload, a function, or `{status, body}`). */
const wire = (answers = {}) => {
  const calls = [];
  const routes = {
    'get /admin/settings': PAYLOAD,
    'patch /admin/settings': ({ body }) => ({ ...PAYLOAD, restart_required: [] , echo: body }),
    'post /admin/settings/reset': PAYLOAD,
    ...answers,
  };
  api.defaults.adapter = (config) => {
    const method = config.method.toLowerCase();
    const body = config.data ? JSON.parse(config.data) : undefined;
    calls.push({ method, url: config.url, body });
    const answer = routes[`${method} ${config.url}`];
    if (answer === undefined) return refuse(config, 404, { message: `no route ${method} ${config.url}` });
    const value = typeof answer === 'function' ? answer({ config, body }) : answer;
    if (value && value.status >= 400) return refuse(config, value.status, value.body);
    return ok(config, value);
  };
  return { calls, of: (method, url) => calls.filter((call) => call.method === method && call.url === url) };
};

const renderPage = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={['/settings']}>
      <SettingsPage />
    </MemoryRouter>
  </QueryClientProvider>,
);

const row = (key) => screen.getByTestId(`setting-row-${key}`);
const findRow = (key) => screen.findByTestId(`setting-row-${key}`);
// A control's accessible name is its setting's (translated) label, as a screen reader announces it.
const labelOf = (key) => SETTINGS.find((setting) => setting.key === key).label;
const control = (key) => row(key).querySelector(
  ['input', 'textarea', 'button'].map((tag) => `${tag}[aria-label="${labelOf(key)}"]`).join(', '),
);
const openGroup = (id) => fireEvent.click(screen.getByTestId(`settings-group-${id}`));
const saveBar = () => screen.queryByTestId('settings-save-bar');
const typeNumber = (key, value) => {
  fireEvent.change(control(key), { target: { value: String(value) } });
  fireEvent.blur(control(key));
};
const addTag = (key, text) => {
  const input = control(key);
  fireEvent.change(input, { target: { value: text } });
  fireEvent.keyDown(input, { key: 'Enter', code: 'Enter', keyCode: 13, which: 13 });
};
const pickOption = async (key, label) => {
  fireEvent.mouseDown(row(key).querySelector('.ant-select-selector'));
  const option = await screen.findByTitle(label, { selector: '.ant-select-item-option' });
  fireEvent.click(option);
};
const openReview = async () => {
  fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review and save' }));
  return within(await screen.findByRole('dialog'));
};

beforeEach(() => {
  vi.restoreAllMocks();
  toast.error.mockClear();
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { csrf_token: 'test-csrf' } });
  vi.spyOn(message, 'success').mockImplementation(() => {});
});

describe('Settings page', () => {
  it('lists the groups with their modified counts and shows the first group by section with tags and defaults', async () => {
    wire();
    renderPage();

    const minimum = await findRow('MIN_ORDER_AMOUNT');
    expect(within(minimum).getByText('Minimum order amount')).toBeInTheDocument();
    expect(within(minimum).getByText('Modified')).toBeInTheDocument();
    expect(within(minimum).getByText(/Default: 20000 UZS/)).toBeInTheDocument();
    expect(within(minimum).getByText(/Changed by Ali Valiyev/)).toBeInTheDocument();
    expect(control('MIN_ORDER_AMOUNT')).toHaveValue('25000');
    expect(screen.getByRole('heading', { name: 'Limits' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Delivery time slots' })).toHaveAttribute('href', '/delivery-time-slots');
    // Only the active group's rows are on screen.
    expect(screen.queryByTestId('setting-row-PAYMENT_TIMEOUT_MINUTES')).toBeNull();
    // The orders group has one saved override.
    expect(within(screen.getByTestId('settings-group-orders')).getByText('1')).toBeInTheDocument();

    openGroup('payments');
    const timeout = await findRow('PAYMENT_TIMEOUT_MINUTES');
    expect(within(timeout).getByText('From .env')).toBeInTheDocument();
    expect(control('PAYMENT_TIMEOUT_MINUTES')).toHaveValue('60');

    openGroup('system');
    expect(within(await findRow('BACKUP_TIME')).getByText('Restart: Celery beat')).toBeInTheDocument();
    expect(saveBar()).toBeNull();
  });

  it('counts unsaved edits of int and bool rows, reviews them as old → new with the warning, and PATCHes them', async () => {
    const network = wire({
      'patch /admin/settings': () => ({
        groups: GROUPS,
        settings: SETTINGS.map((setting) => (setting.key === 'MIN_ORDER_AMOUNT'
          ? { ...setting, override_value: 30000, effective_value: 30000 }
          : setting)),
        restart_required: ['celery_beat', 'staff_bot'],
      }),
    });
    renderPage();
    await findRow('MIN_ORDER_AMOUNT');

    typeNumber('MIN_ORDER_AMOUNT', 30000);
    await waitFor(() => expect(saveBar()).toHaveTextContent('Unsaved changes: 1'));
    fireEvent.click(control('ORDER_AUTO_CONFIRM_ENABLED'));
    await waitFor(() => expect(saveBar()).toHaveTextContent('Unsaved changes: 2'));
    expect(within(row('ORDER_AUTO_CONFIRM_ENABLED')).getByText('Unsaved')).toBeInTheDocument();
    expect(within(screen.getByTestId('settings-group-orders')).getByText('2')).toBeInTheDocument();

    const dialog = await openReview();
    const minimum = within(dialog.getByTestId('settings-change-MIN_ORDER_AMOUNT'));
    expect(minimum.getByTestId('settings-change-old')).toHaveTextContent('25000 UZS');
    expect(minimum.getByTestId('settings-change-new')).toHaveTextContent('30000 UZS');
    const confirm = within(dialog.getByTestId('settings-change-ORDER_AUTO_CONFIRM_ENABLED'));
    expect(confirm.getByTestId('settings-change-old')).toHaveTextContent('On');
    expect(confirm.getByTestId('settings-change-new')).toHaveTextContent('Off');
    expect(confirm.getByText('Turning this off holds every new order for a call.')).toBeInTheDocument();

    fireEvent.click(dialog.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(network.of('patch', '/admin/settings')).toHaveLength(1));
    expect(network.of('patch', '/admin/settings')[0].body).toEqual({
      changes: { MIN_ORDER_AMOUNT: 30000, ORDER_AUTO_CONFIRM_ENABLED: false },
    });
    await waitFor(() => expect(message.success).toHaveBeenCalledWith(
      'Saved. Takes effect after a restart of: Celery beat, Staff bot',
    ));
    await waitFor(() => expect(saveBar()).toBeNull());
    expect(control('MIN_ORDER_AMOUNT')).toHaveValue('30000');
  });

  it('edits list, JSON, enum and time rows with typed values', async () => {
    const network = wire();
    renderPage();
    await findRow('CHECKOUT_PAYMENT_METHODS');

    addTag('CHECKOUT_PAYMENT_METHODS', 'payme');
    await waitFor(() => expect(within(row('CHECKOUT_PAYMENT_METHODS')).getByText('payme')).toBeInTheDocument());

    fireEvent.change(control('EXTRA_FEES'), { target: { value: '{"express": 7000}' } });

    openGroup('payments');
    await findRow('CASH_REMINDER_DAYS');
    addTag('CASH_REMINDER_DAYS', '14');

    typeNumber('COD_MAX_AMOUNT_RATIO', '2.25');

    openGroup('system');
    await findRow('MAPS_PROVIDER');
    await pickOption('MAPS_PROVIDER', 'HERE');
    await pickOption('NOTIFY_CHANNELS', 'email');

    const time = control('BACKUP_TIME');
    fireEvent.mouseDown(time);
    fireEvent.click(time);
    fireEvent.change(time, { target: { value: '04:30' } });
    fireEvent.keyDown(time, { key: 'Enter', code: 'Enter', keyCode: 13, which: 13 });
    fireEvent.blur(time);

    await waitFor(() => expect(saveBar()).toHaveTextContent('Unsaved changes: 7'));
    const dialog = await openReview();
    expect(within(dialog.getByTestId('settings-change-MAPS_PROVIDER')).getByTestId('settings-change-new')).toHaveTextContent('HERE');
    expect(within(dialog.getByTestId('settings-change-BACKUP_TIME')).getByText('Restart: Celery beat')).toBeInTheDocument();
    fireEvent.click(dialog.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(network.of('patch', '/admin/settings')).toHaveLength(1));
    expect(network.of('patch', '/admin/settings')[0].body).toEqual({
      changes: {
        CHECKOUT_PAYMENT_METHODS: ['cash', 'click', 'payme'],
        EXTRA_FEES: { express: 7000 },
        CASH_REMINDER_DAYS: [1, 3, 7, 14],
        COD_MAX_AMOUNT_RATIO: '2.25',
        NOTIFY_CHANNELS: ['telegram', 'email'],
        MAPS_PROVIDER: 'here',
        BACKUP_TIME: '04:30',
      },
    });
  });

  it('blocks the save while a value cannot be typed into its type', async () => {
    wire();
    renderPage();
    await findRow('EXTRA_FEES');

    fireEvent.change(control('EXTRA_FEES'), { target: { value: '{"express": ' } });
    expect(await within(row('EXTRA_FEES')).findByRole('alert')).toHaveTextContent('Not valid JSON');

    openGroup('payments');
    await findRow('CASH_REMINDER_DAYS');
    addTag('CASH_REMINDER_DAYS', 'soon');
    expect(await within(row('CASH_REMINDER_DAYS')).findByRole('alert')).toHaveTextContent('Whole numbers only');

    expect(saveBar()).toHaveTextContent('Unsaved changes: 2');
    expect(saveBar()).toHaveTextContent('Fix the highlighted values before saving.');
    expect(within(saveBar()).getByRole('button', { name: 'Review and save' })).toBeDisabled();
  });

  it.each([
    // business_app/api/admin_settings.py `_refused`: error_response's flattened list plus `data.errors`.
    ['the admin_settings refusal', {
      success: false,
      message: 'Some settings were not saved',
      errors: ['MIN_ORDER_AMOUNT: Must be at most 10000000'],
      data: { error_code: 'SETTINGS_INVALID', errors: { MIN_ORDER_AMOUNT: 'Must be at most 10000000' } },
    }],
    ['a bare flattened list', { success: false, message: 'Validation failed', errors: ['MIN_ORDER_AMOUNT: Must be at most 10000000'] }],
  ])('shows a refused value on its row from %s', async (_, body) => {
    const network = wire({ 'patch /admin/settings': { status: 400, body } });
    renderPage();
    await findRow('MIN_ORDER_AMOUNT');

    typeNumber('MIN_ORDER_AMOUNT', 5000);
    await waitFor(() => expect(saveBar()).toHaveTextContent('Unsaved changes: 1'));
    const dialog = await openReview();
    fireEvent.click(dialog.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(network.of('patch', '/admin/settings')).toHaveLength(1));
    expect(await within(row('MIN_ORDER_AMOUNT')).findByRole('alert')).toHaveTextContent('Must be at most 10000000');
    // The edit stays for the admin to fix.
    expect(saveBar()).toHaveTextContent('Unsaved changes: 1');
    expect(control('MIN_ORDER_AMOUNT')).toHaveValue('5000');
    expect(message.success).not.toHaveBeenCalled();
    // The coded refusal is the row's to explain: api.js does not toast it too.
    if (body.data?.error_code === 'SETTINGS_INVALID') expect(toast.error).not.toHaveBeenCalled();
  });

  it('resets an override to its default through the reset route', async () => {
    const network = wire({
      'post /admin/settings/reset': {
        groups: GROUPS,
        settings: SETTINGS.map((setting) => (setting.key === 'MIN_ORDER_AMOUNT'
          ? { ...setting, override_value: null, effective_value: 20000, source: 'default', updated_at: null, updated_by: null }
          : setting)),
        restart_required: [],
      },
    });
    renderPage();
    await findRow('MIN_ORDER_AMOUNT');
    // A row at its default offers no reset.
    expect(within(row('ORDER_AUTO_CONFIRM_ENABLED')).queryByRole('button', { name: /Reset to default/ })).toBeNull();

    fireEvent.click(within(row('MIN_ORDER_AMOUNT')).getByRole('button', { name: 'Reset to default Minimum order amount' }));
    const popconfirm = await screen.findByText('Reset to the default (20000 UZS)?');
    fireEvent.click(within(popconfirm.closest('.ant-popover')).getByRole('button', { name: 'Reset to default' }));

    await waitFor(() => expect(network.of('post', '/admin/settings/reset')).toHaveLength(1));
    expect(network.of('post', '/admin/settings/reset')[0].body).toEqual({ keys: ['MIN_ORDER_AMOUNT'] });
    await waitFor(() => expect(control('MIN_ORDER_AMOUNT')).toHaveValue('20000'));
    expect(within(row('MIN_ORDER_AMOUNT')).queryByText('Modified')).toBeNull();
    expect(message.success).toHaveBeenCalledWith('Reset to the default');
  });

  it('undoes one edit and discards all of them', async () => {
    const network = wire();
    renderPage();
    await findRow('MIN_ORDER_AMOUNT');

    typeNumber('MIN_ORDER_AMOUNT', 40000);
    fireEvent.click(control('ORDER_AUTO_CONFIRM_ENABLED'));
    await waitFor(() => expect(saveBar()).toHaveTextContent('Unsaved changes: 2'));

    fireEvent.click(within(row('MIN_ORDER_AMOUNT')).getByRole('button', { name: 'Undo change Minimum order amount' }));
    await waitFor(() => expect(saveBar()).toHaveTextContent('Unsaved changes: 1'));
    expect(control('MIN_ORDER_AMOUNT')).toHaveValue('25000');

    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard' }));
    await waitFor(() => expect(saveBar()).toBeNull());
    expect(control('ORDER_AUTO_CONFIRM_ENABLED')).toBeChecked();
    expect(network.of('patch', '/admin/settings')).toHaveLength(0);
  });

  it('keeps half-typed JSON and list text, and its error, across a group switch and a search', async () => {
    wire();
    renderPage();
    await findRow('EXTRA_FEES');

    fireEvent.change(control('EXTRA_FEES'), { target: { value: '{"express": 70' } });
    expect(await within(row('EXTRA_FEES')).findByRole('alert')).toHaveTextContent('Not valid JSON');

    openGroup('payments');
    await findRow('CASH_REMINDER_DAYS');
    addTag('CASH_REMINDER_DAYS', 'soon');
    expect(await within(row('CASH_REMINDER_DAYS')).findByRole('alert')).toHaveTextContent('Whole numbers only');

    openGroup('orders');
    await findRow('EXTRA_FEES');
    expect(control('EXTRA_FEES')).toHaveValue('{"express": 70');

    fireEvent.change(screen.getByLabelText('Search settings'), { target: { value: 'cash reminder' } });
    await findRow('CASH_REMINDER_DAYS');
    expect(within(row('CASH_REMINDER_DAYS')).getByText('soon')).toBeInTheDocument();

    // Finishing the text clears its error and the edit saves.
    fireEvent.change(screen.getByLabelText('Search settings'), { target: { value: 'extra fees' } });
    await findRow('EXTRA_FEES');
    fireEvent.change(control('EXTRA_FEES'), { target: { value: '{"express": 7000}' } });
    await waitFor(() => expect(within(row('EXTRA_FEES')).queryByRole('alert')).toBeNull());

    // Undo drops the half-typed list text too.
    fireEvent.change(screen.getByLabelText('Search settings'), { target: { value: 'cash reminder' } });
    await findRow('CASH_REMINDER_DAYS');
    fireEvent.click(within(row('CASH_REMINDER_DAYS')).getByRole('button', { name: /^Undo change/ }));
    await waitFor(() => expect(within(row('CASH_REMINDER_DAYS')).queryByText('soon')).toBeNull());
    expect(within(saveBar()).getByRole('button', { name: 'Review and save' })).toBeEnabled();
  });

  it('refuses a number outside the published bounds on its row instead of changing it to the bound', async () => {
    const network = wire();
    renderPage();
    await findRow('MIN_ORDER_AMOUNT');
    openGroup('payments');
    await findRow('PAYMENT_TIMEOUT_MINUTES');

    typeNumber('PAYMENT_TIMEOUT_MINUTES', 5000);
    expect(control('PAYMENT_TIMEOUT_MINUTES')).toHaveValue('5000');
    expect(await within(row('PAYMENT_TIMEOUT_MINUTES')).findByRole('alert')).toHaveTextContent('Must be at most 1440');
    expect(within(saveBar()).getByRole('button', { name: 'Review and save' })).toBeDisabled();

    typeNumber('PAYMENT_TIMEOUT_MINUTES', 0);
    expect(await within(row('PAYMENT_TIMEOUT_MINUTES')).findByRole('alert')).toHaveTextContent('Must be at least 1');

    typeNumber('PAYMENT_TIMEOUT_MINUTES', 90);
    await waitFor(() => expect(within(row('PAYMENT_TIMEOUT_MINUTES')).queryByRole('alert')).toBeNull());
    const dialog = await openReview();
    fireEvent.click(dialog.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(network.of('patch', '/admin/settings')).toHaveLength(1));
    expect(network.of('patch', '/admin/settings')[0].body).toEqual({ changes: { PAYMENT_TIMEOUT_MINUTES: 90 } });
  });

  it('keeps a text list item with a space as one item', async () => {
    const network = wire();
    renderPage();
    await findRow('CHECKOUT_PAYMENT_METHODS');

    addTag('CHECKOUT_PAYMENT_METHODS', 'bank transfer');
    await waitFor(() => expect(within(row('CHECKOUT_PAYMENT_METHODS')).getByText('bank transfer')).toBeInTheDocument());
    const dialog = await openReview();
    fireEvent.click(dialog.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(network.of('patch', '/admin/settings')).toHaveLength(1));
    expect(network.of('patch', '/admin/settings')[0].body).toEqual({
      changes: { CHECKOUT_PAYMENT_METHODS: ['cash', 'click', 'bank transfer'] },
    });
  });

  it('says a refusal of a setting no row shows instead of failing silently', async () => {
    wire({
      'patch /admin/settings': {
        status: 400,
        body: {
          success: false,
          message: 'Some settings were not saved',
          errors: ['GONE_KEY: Unknown setting'],
          data: { error_code: 'SETTINGS_INVALID', errors: { GONE_KEY: 'Unknown setting' } },
        },
      },
    });
    renderPage();
    await findRow('MIN_ORDER_AMOUNT');

    typeNumber('MIN_ORDER_AMOUNT', 30000);
    const dialog = await openReview();
    fireEvent.click(dialog.getByRole('button', { name: 'Save changes' }));

    expect(await screen.findByText('Could not save the settings: GONE_KEY: Unknown setting')).toBeInTheDocument();
    expect(saveBar()).toHaveTextContent('Unsaved changes: 1');
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('names each control by its setting label and ties the row buttons to it', async () => {
    wire();
    renderPage();
    await findRow('MIN_ORDER_AMOUNT');

    expect(screen.getByRole('spinbutton', { name: 'Minimum order amount' })).toHaveValue('25000');
    expect(screen.getByRole('switch', { name: 'Auto-confirm orders' })).toBeChecked();
    expect(within(row('MIN_ORDER_AMOUNT')).getByRole('button', { name: 'Reset to default Minimum order amount' }))
      .toBeInTheDocument();
    typeNumber('MIN_ORDER_AMOUNT', 30000);
    expect(await within(row('MIN_ORDER_AMOUNT')).findByRole('button', { name: 'Undo change Minimum order amount' }))
      .toBeInTheDocument();
  });

  it('searches every group by key, label and description', async () => {
    wire();
    renderPage();
    await findRow('MIN_ORDER_AMOUNT');
    const search = screen.getByLabelText('Search settings');

    fireEvent.change(search, { target: { value: 'timeout' } });
    expect(await findRow('PAYMENT_TIMEOUT_MINUTES')).toBeInTheDocument();
    expect(screen.queryByTestId('setting-row-MIN_ORDER_AMOUNT')).toBeNull();
    expect(screen.queryByTestId('settings-group-orders')).toBeNull();
    expect(screen.getByTestId('settings-group-payments')).toBeInTheDocument();

    fireEvent.change(search, { target: { value: 'maps_provider' } });
    expect(await findRow('MAPS_PROVIDER')).toBeInTheDocument();

    fireEvent.change(search, { target: { value: 'nightly database' } });
    expect(await findRow('BACKUP_TIME')).toBeInTheDocument();
    expect(screen.queryByTestId('setting-row-MAPS_PROVIDER')).toBeNull();

    fireEvent.change(search, { target: { value: 'no such thing' } });
    expect(await screen.findByText('No setting matches your search')).toBeInTheDocument();

    // An edit made while searching stays when the search is cleared.
    fireEvent.change(search, { target: { value: 'minimum' } });
    await findRow('MIN_ORDER_AMOUNT');
    typeNumber('MIN_ORDER_AMOUNT', 26000);
    fireEvent.change(search, { target: { value: '' } });
    await act(async () => {});
    expect(control('MIN_ORDER_AMOUNT')).toHaveValue('26000');
    expect(saveBar()).toHaveTextContent('Unsaved changes: 1');
  });
});
