import axios, { AxiosError, CanceledError } from 'axios';
import toast from 'react-hot-toast';

vi.mock('react-hot-toast', () => ({
  __esModule: true,
  default: { error: vi.fn(), success: vi.fn() },
}));

// The REAL interceptor, driven through the real service methods the pages call. Only the wire is
// stubbed: `api.defaults.adapter` stands in for the HTTP round trip.
let api;
let salesService;
let adminService;
let salesPayService;
let staffService;

beforeAll(async () => {
  // api.js fetches a CSRF token with the bare axios client the moment it is imported; answer it
  // here rather than over the network. Hence the dynamic imports: a static one runs first.
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { csrf_token: 'test-csrf' } });
  api = (await import('../../services/api')).default;
  salesService = (await import('../../services/salesService')).default;
  adminService = (await import('../../services/adminService')).default;
  salesPayService = (await import('../../services/salesPayService')).default;
  staffService = (await import('../../services/staffService')).default;
});

const failWith = (status, data) => (config) => Promise.reject(
  new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, null, {
    status, statusText: '', data, headers: {}, config,
  }),
);

describe('api response interceptor', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  // D27's accepted consequence: a replaced staff bot or a Telegram outage turns every photo on an
  // outlet into a 404, and each `VisitPhotoThumb` draws its own "Photo unavailable" tile. A toast per
  // tile on top of that was a storm of "Request failed with status code 404" (the body is a Blob).
  it.each([404, 502])('a failed blob request (%i) rejects to its caller without a toast', async (status) => {
    const body = new Blob([JSON.stringify({ success: false, error_code: 'SALES_PHOTO_UNAVAILABLE' })], {
      type: 'application/json',
    });
    api.defaults.adapter = failWith(status, body);

    await expect(salesService.getVisitPhotoBlob(31)).rejects.toMatchObject({ response: { status } });

    expect(toast.error).not.toHaveBeenCalled();
  });

  // The Deactivate dialog says itself that the list could not be checked, whatever went wrong.
  it.each([403, 404, 500])('a failed holdings read (%i) rejects to its dialog without a toast', async (status) => {
    api.defaults.adapter = failWith(status, { success: false, message: 'Plain English from the backend' });

    await expect(staffService.getStaffHoldings(41)).rejects.toMatchObject({ response: { status } });

    expect(toast.error).not.toHaveBeenCalled();
  });

  it('a holdings read that never reached the server rejects without a toast', async () => {
    api.defaults.adapter = (config) => Promise.reject(new AxiosError('Network Error', AxiosError.ERR_NETWORK, config));

    await expect(staffService.getStaffHoldings(41)).rejects.toMatchObject({ code: AxiosError.ERR_NETWORK });

    expect(toast.error).not.toHaveBeenCalled();
  });

  it('a failed JSON request still toasts the server message', async () => {
    api.defaults.adapter = failWith(404, { success: false, message: 'Outlet not found', error_code: 'SALES_OUTLET_NOT_FOUND' });

    await expect(salesService.getOutlet(999)).rejects.toMatchObject({ response: { status: 404 } });

    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith('Outlet not found');
  });

  // A caller that explains a refusal itself, in the admin's language, names its code on the
  // request (RescheduleOrderModal names its fence codes). The interceptor must not toast that code
  // as well (one refusal, one message), and must keep toasting everything the request did not name.
  it('a refusal whose code the request handles rejects to its caller without a toast', async () => {
    api.defaults.adapter = failWith(400, {
      success: false,
      message: 'Validation failed',
      errors: ['delivery_date 2026-10-09 is after the contract end 2026-09-30'],
      data: { error_code: 'ORDER_RESCHEDULE_PAST_CONTRACT_END' },
    });

    await expect(
      adminService.rescheduleOrder(321, { delivery_date: '2026-10-09' }, {
        handledErrorCodes: ['ORDER_RESCHEDULE_PAST_CONTRACT_END'],
      }),
    ).rejects.toMatchObject({
      response: { status: 400, data: { data: { error_code: 'ORDER_RESCHEDULE_PAST_CONTRACT_END' } } },
    });

    expect(toast.error).not.toHaveBeenCalled();
  });

  const NAMED = { handledErrorCodes: ['ORDER_NOT_RESCHEDULABLE'] };
  const SENTENCE = 'Order ORD-321 is delivered; it can no longer be rescheduled.';

  it.each([
    ['a code the request does not name', 400, 'DELIVERY_NOT_RESCHEDULABLE', NAMED, SENTENCE],
    ['a request that names no codes', 400, 'ORDER_NOT_RESCHEDULABLE', undefined, SENTENCE],
    // A 403 or a 5xx the request did NOT name keeps its generic status toast: naming codes
    // never hides a permission or server failure the caller did not expect.
    ['a 403 whose code the request does not name', 403, 'SOME_OTHER_CODE', NAMED, 'Access denied. Insufficient permissions.'],
    ['a 5xx whose code the request does not name', 500, 'SOME_OTHER_CODE', NAMED, 'Server error. Please try again later.'],
  ])('%s is still toasted, once', async (_label, status, code, options, text) => {
    api.defaults.adapter = failWith(status, { success: false, message: SENTENCE, data: { error_code: code } });

    await expect(adminService.rescheduleOrder(321, { delivery_date: '2026-10-09' }, options))
      .rejects.toMatchObject({ response: { status } });

    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith(text);
  });

  // §6.5 (review SSOT I4): a request that names a code explains that refusal itself, so the
  // branch runs BEFORE the status branches. `handle_api_exception` answers envelope (a), whose
  // `error_code` sits at the top of the body rather than under `data`, and a self-decision or
  // self-approval refusal is a 403 — the old order toasted "Access denied" over the modal's own
  // sentence.
  it('a 403 in envelope (a) whose code the pay request names rejects without a toast', async () => {
    api.defaults.adapter = failWith(403, {
      success: false,
      error: 'forbidden',
      message: 'You cannot decide about your own pay',
      error_code: 'SALES_PAY_SELF_DECISION',
      details: { agent_user_id: 41 },
    });

    await expect(salesPayService.proposePenalty({ agent_user_id: 41 })).rejects.toMatchObject({
      response: { status: 403, data: { error_code: 'SALES_PAY_SELF_DECISION' } },
    });

    expect(toast.error).not.toHaveBeenCalled();
  });

  it('a 409 in envelope (a) whose code the pay request names rejects without a toast', async () => {
    api.defaults.adapter = failWith(409, {
      success: false,
      message: 'Pay terms are missing',
      error_code: 'SALES_PAY_TERMS_MISSING',
      details: { agents: [44] },
    });

    await expect(salesPayService.closePeriod('2026-10')).rejects.toMatchObject({ response: { status: 409 } });

    expect(toast.error).not.toHaveBeenCalled();
  });

  it('a 403 the pay request did not name still toasts "Access denied"', async () => {
    api.defaults.adapter = failWith(403, { success: false, message: 'Admin only', error_code: 'ADMIN_ONLY' });

    await expect(salesPayService.closePeriod('2026-10')).rejects.toMatchObject({ response: { status: 403 } });

    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith('Access denied. Insufficient permissions.');
  });

  it('a pay read names no codes, so its refusal is toasted as before', async () => {
    api.defaults.adapter = failWith(404, { success: false, message: 'Pay period not found', error_code: 'SALES_PAY_NOT_FOUND' });

    await expect(salesPayService.getPeriod('2026-01')).rejects.toMatchObject({ response: { status: 404 } });

    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith('Pay period not found');
  });

  // The Products page explains the bottle-trip setting's refusals in the admin's language
  // (productSaveErrorMessage); the backend's English sentence must not be toasted beside it.
  // Envelope (a): `handle_api_exception` puts `error_code` and `details` at the top of the body.
  const TRIP_SETTING_REFUSALS = [
    [409, {
      success: false,
      error: 'CONFLICT',
      message: 'Close every open bottle trip before changing whether this product is counted on the trip.',
      error_code: 'TRIP_UNIT_SETTING_BLOCKED',
      details: { open_trips: [{ session_id: 9, session_ref: 'a1b2c3d4e5', driver_user_id: 3, driver_name: 'Aziz' }] },
    }],
    [400, {
      success: false,
      error: 'VALIDATION_ERROR',
      message: 'A product counted on the bottle trip cannot be a returnable bottle.',
      error_code: 'TRIP_UNIT_ON_RETURNABLE',
    }],
  ];
  const PRODUCT_SAVES = [
    ['createProduct', () => adminService.createProduct({ name: '10 Litr suv', counted_on_bottle_trip: true })],
    ['updateProduct', () => adminService.updateProduct(44, { counted_on_bottle_trip: true })],
  ];

  it.each(PRODUCT_SAVES.flatMap(([name, save]) => TRIP_SETTING_REFUSALS.map(([status, body]) => [
    name, body.error_code, status, body, save,
  ])))('%s refused with %s rejects to the Products page without a toast', async (_name, _code, status, body, save) => {
    api.defaults.adapter = failWith(status, body);

    await expect(save()).rejects.toMatchObject({ response: { status, data: { error_code: body.error_code } } });

    expect(toast.error).not.toHaveBeenCalled();
  });

  it.each(PRODUCT_SAVES)('%s refused with any other code is still toasted, once', async (_name, save) => {
    api.defaults.adapter = failWith(409, { success: false, message: 'SKU already exists', error_code: 'PRODUCT_SKU_EXISTS' });

    await expect(save()).rejects.toMatchObject({ response: { status: 409 } });

    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith('SKU already exists');
  });
});

// The Support Inbox downloads a customer's video (up to 20 MB) through the Pi; the instance-wide
// 10 s cut an 11 MB video off four times in production. The longer limit is the attachment
// request's own, and the inbox aborts it when the admin leaves the conversation.
describe('support attachment downloads', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it('an attachment gets 60 s and the caller\'s signal; every other request keeps the 10 s default', async () => {
    const seen = [];
    api.defaults.adapter = (config) => {
      seen.push(config);
      return Promise.resolve({ data: new Blob(['x']), status: 200, statusText: 'OK', headers: {}, config });
    };
    const controller = new AbortController();

    await adminService.getSupportAttachmentBlob(1001, { signal: controller.signal });
    await api.get('/admin/support/conversations');

    expect(seen[0]).toMatchObject({
      url: '/admin/support/messages/1001/attachment', method: 'get', responseType: 'blob', timeout: 60000,
    });
    expect(seen[0].signal).toBe(controller.signal);
    expect(seen[1]).toMatchObject({ url: '/admin/support/conversations', timeout: 10000 });
  });

  it('an attachment download aborted mid-flight rejects as a cancel, without a toast', async () => {
    let downloadStarted;
    const started = new Promise((resolve) => { downloadStarted = resolve; });
    // Rejects the way axios's xhr adapter does on abort: CanceledError(message, config, request).
    api.defaults.adapter = (config) => new Promise((_, reject) => {
      config.signal.addEventListener('abort', () => reject(new CanceledError(null, config)));
      downloadStarted();
    });
    const controller = new AbortController();

    const pending = adminService.getSupportAttachmentBlob(1001, { signal: controller.signal });
    await started; // The request is on the wire before the admin walks away.
    controller.abort();

    await expect(pending).rejects.toBeInstanceOf(CanceledError);
    expect(toast.error).not.toHaveBeenCalled();
  });
});
