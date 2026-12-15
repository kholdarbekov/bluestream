import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { message } from 'antd';

import Products from '../../pages/Products';
import adminService from '../../services/adminService';
import settingsService from '../../services/settingsService';

// Owner decision 40b: the product photo picker refuses only what the server itself would refuse. Its limit is the
// server's upload limit, `MAX_CONTENT_LENGTH` (Settings > Security > Largest upload, bytes), as
// `GET /admin/settings/client` publishes it; production's is 10 MB, where the picker used to stop at 5 MB.

vi.mock('../../services/adminService');
vi.mock('../../services/settingsService', () => ({
  __esModule: true,
  CLIENT_SETTINGS_QUERY_KEY: ['adminSettings', 'client'],
  default: { client: vi.fn() },
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, fallbackOrOptions) =>
      (typeof fallbackOrOptions === 'string' ? fallbackOrOptions : fallbackOrOptions?.defaultValue) || key,
  }),
}));

const MB = 1024 * 1024;

const renderProducts = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <Products />
    </QueryClientProvider>,
  );
};

const photo = (bytes) => {
  const file = new File(['png'], 'bottle.png', { type: 'image/png' });
  Object.defineProperty(file, 'size', { value: bytes });
  return file;
};

const pickPhoto = async (user, file) => {
  await user.click(await screen.findByRole('button', { name: /Add Product/ }));
  const dialog = await screen.findByRole('dialog');
  const input = dialog.querySelector('input[type="file"]');
  await user.upload(input, file);
  return dialog;
};

describe('Products: the photo picker follows the server upload limit', () => {
  let refused;

  beforeEach(() => {
    vi.clearAllMocks();
    adminService.getProducts.mockResolvedValue({ data: { items: [] }, meta: { total: 0 } });
    adminService.getCategories.mockResolvedValue({ data: { items: [] } });
    refused = vi.spyOn(message, 'error').mockImplementation(() => {});
  });

  afterEach(() => refused.mockRestore());

  it('takes a 6 MB photo when the server accepts 10 MB', async () => {
    settingsService.client.mockResolvedValue({ MAX_CONTENT_LENGTH: 10 * MB });
    renderProducts();
    await waitFor(() => expect(settingsService.client).toHaveBeenCalled());
    const user = userEvent.setup({ applyAccept: false });

    const dialog = await pickPhoto(user, photo(6 * MB));

    await waitFor(() => expect(within(dialog).getAllByText('bottle.png').length).toBeGreaterThan(0));
    expect(refused).not.toHaveBeenCalled();
  });

  it('refuses a photo over the published limit before uploading it', async () => {
    settingsService.client.mockResolvedValue({ MAX_CONTENT_LENGTH: 10 * MB });
    renderProducts();
    await waitFor(() => expect(settingsService.client).toHaveBeenCalled());
    const user = userEvent.setup({ applyAccept: false });

    const dialog = await pickPhoto(user, photo(10 * MB + 1));

    await waitFor(() => expect(refused).toHaveBeenCalledWith('Image is too large'));
    expect(within(dialog).queryByText('bottle.png')).toBeNull();
  });
});
