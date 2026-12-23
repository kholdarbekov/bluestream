import adminService from '../../services/adminService';
import api from '../../services/api';

vi.mock('../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  getCookie: () => 'csrf',
}));

// Production, 2026-12-15: three product photos were cut off by the instance-wide 10 s timeout while the browser was
// still sending them (nginx: "400 0", rt=9.5 s). Every call that sends a file gets the upload timeout.
const file = new File(['x'], 'pump.jpg', { type: 'image/jpeg' });

describe('file uploads outlast the 10 s request timeout', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.post.mockResolvedValue({ data: { success: true } });
  });

  it.each([
    ['a product or blog photo', () => adminService.uploadImage(file, { folder: 'products' }), '/admin/upload/image'],
    ['a document', () => adminService.uploadFile(file), '/admin/upload/file'],
    ['a marking-code CSV', () => adminService.importProductMarkingCodesCsv(5, file), '/admin/products/5/marking-codes/import'],
    ['a support attachment', () => adminService.sendSupportAttachment(7, file), '/admin/support/conversations/7/attachment'],
  ])('%s', async (_name, send, url) => {
    await send();

    expect(api.post).toHaveBeenCalledTimes(1);
    const [calledUrl, body, config] = api.post.mock.calls[0];
    expect(calledUrl).toBe(url);
    expect(body.get('file')).toBeInstanceOf(File);
    expect(config.timeout).toBe(120000);
  });
});
