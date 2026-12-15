import React from 'react';
import { render as rtlRender, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import SupportComposer from '../../../components/support/SupportComposer';
import adminService from '../../../services/adminService';
import settingsService from '../../../services/settingsService';

vi.mock('../../../services/adminService', () => ({
  __esModule: true,
  default: {
    replySupportMessage: vi.fn(),
    sendSupportAttachment: vi.fn(),
    sendSupportLocation: vi.fn(),
  },
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, opts) => (opts && opts.defaultValue) || (typeof opts === 'string' ? opts : key) }),
}));

vi.mock('../../../services/settingsService', () => ({
  __esModule: true,
  CLIENT_SETTINGS_QUERY_KEY: ['adminSettings', 'client'],
  default: { client: vi.fn() },
}));

// The admin UI's client settings come from GET /admin/settings/client (useClientSettings); a fresh cache per test.
const render = (ui) => rtlRender(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>,
);

beforeEach(() => {
  vi.clearAllMocks();
  settingsService.client.mockResolvedValue({});
});

it('sends typed text as a reply', async () => {
  adminService.replySupportMessage.mockResolvedValue({ data: { delivery: { success: true } } });

  render(<SupportComposer conversationId={31} onSent={vi.fn()} />);
  fireEvent.change(screen.getByPlaceholderText(/Type a message/i), { target: { value: 'on our way' } });
  fireEvent.click(screen.getByRole('button', { name: /Send/i }));

  // Assert the exact arguments: distinct typed values, so an argument swap
  // cannot pass.
  await waitFor(() => expect(adminService.replySupportMessage).toHaveBeenCalledWith(31, 'on our way'));
});

it('sends a chosen file with the typed text as its caption', async () => {
  adminService.sendSupportAttachment.mockResolvedValue({ data: { delivery: { success: true } } });
  const file = new File(['bytes'], 'diagram.jpg', { type: 'image/jpeg' });

  render(<SupportComposer conversationId={44} onSent={vi.fn()} />);
  fireEvent.change(screen.getByPlaceholderText(/Type a message/i), { target: { value: 'like this' } });
  fireEvent.change(screen.getByTestId('support-file-input'), { target: { files: [file] } });
  fireEvent.click(screen.getByRole('button', { name: /Send/i }));

  await waitFor(() => expect(adminService.sendSupportAttachment).toHaveBeenCalledWith(44, file, 'like this'));
  expect(adminService.replySupportMessage).not.toHaveBeenCalled();
});

it('guides the file picker toward the allowed extensions', () => {
  // FIX 4: cosmetic guidance only — the backend is the real gate — but it
  // should still steer admins away from disallowed types up front. Until the
  // client settings answer: production's default list.
  settingsService.client.mockReturnValue(new Promise(() => {}));
  render(<SupportComposer conversationId={44} onSent={vi.fn()} />);
  expect(screen.getByTestId('support-file-input')).toHaveAttribute(
    'accept',
    '.png,.jpg,.jpeg,.pdf',
  );
});

it('guides the file picker toward the allowed extensions the Settings page saved', async () => {
  settingsService.client.mockResolvedValue({ ALLOWED_EXTENSIONS: ['png', 'webp', 'docx'] });
  render(<SupportComposer conversationId={44} onSent={vi.fn()} />);
  await waitFor(() => expect(screen.getByTestId('support-file-input')).toHaveAttribute(
    'accept',
    '.png,.webp,.docx',
  ));
});

it('sends a pin from pasted coordinates', async () => {
  adminService.sendSupportLocation.mockResolvedValue({ data: { delivery: { success: true } } });

  render(<SupportComposer conversationId={52} onSent={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: /pin/i }));
  fireEvent.change(screen.getByPlaceholderText(/41.32, 69.24/), { target: { value: '41.32354, 69.241036' } });
  fireEvent.click(screen.getByRole('button', { name: /Send pin/i }));

  await waitFor(() => expect(adminService.sendSupportLocation).toHaveBeenCalledWith(52, 41.32354, 69.241036));
});
