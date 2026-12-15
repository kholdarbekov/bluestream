import axios, { AxiosError } from 'axios';
import toast from 'react-hot-toast';

vi.mock('react-hot-toast', () => ({
  __esModule: true,
  default: { error: vi.fn(), success: vi.fn() },
}));

// A try-out is allowed only inside the delivery zone (owner decision 2026-12-14). The backend refuses an address
// pin outside it with a coded 400 whose `message` is the localized save-time sentence; the admin page names no
// handled codes for create, edit or convert, so the REAL interceptor toasts that sentence, once. Only the wire is
// stubbed (`api.defaults.adapter`), and the body is the one `@handle_api_exception` answers
// (tests/integration/test_tryout_delivery_zone.py).
let api;
let tryoutService;

beforeAll(async () => {
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { csrf_token: 'test-csrf' } });
  api = (await import('../../services/api')).default;
  tryoutService = (await import('../../services/tryoutService')).default;
});

const REFUSAL = 'The selected location is outside our delivery area (Tashkent).';
const ZONE_BODY = {
  details: { validation_errors: [] },
  error: 'VALIDATION_ERROR',
  error_code: 'TRYOUT_ADDRESS_OUTSIDE_ZONE',
  message: REFUSAL,
  status_code: 400,
};

const failWith = (status, data) => (config) => Promise.reject(
  new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, null, {
    status, statusText: '', data, headers: {}, config,
  }),
);

const FORM_PAYLOAD = {
  trial_contact: { first_name: 'Trial', phone: '+998901112244', preferred_language: 'uz' },
  address: { label: 'Try-out', full_address: 'Registon 5', city: 'Tashkent', latitude: 39.6548, longitude: 66.9597, is_default: true },
  items: [{ product_id: 11, quantity: 1 }],
  complete_handoff: false,
};

describe('try-out address outside the delivery zone', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.defaults.adapter = failWith(400, ZONE_BODY);
  });

  it("a refused create rejects (so the form's onSuccess never closes it) and toasts the backend sentence once", async () => {
    await expect(tryoutService.createTryout(FORM_PAYLOAD)).rejects.toMatchObject({ response: { status: 400 } });

    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith(REFUSAL);
  });

  it('a refused edit rejects and toasts the backend sentence once', async () => {
    await expect(tryoutService.updateTryout(7, FORM_PAYLOAD)).rejects.toMatchObject({ response: { status: 400 } });

    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith(REFUSAL);
  });

  it('a refused convert (a legacy pin outside the zone) still toasts: the page handles only the self-approval code', async () => {
    await expect(
      tryoutService.convertTryout(7, { handledErrorCodes: ['SALES_OUTLET_SELF_APPROVAL'] }),
    ).rejects.toMatchObject({ response: { status: 400 } });

    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith(REFUSAL);
  });
});
