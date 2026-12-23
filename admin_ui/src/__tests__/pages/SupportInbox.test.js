// admin_ui/src/__tests__/pages/SupportInbox.test.js
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import SupportInbox from '../../pages/SupportInbox';
import adminService from '../../services/adminService';

vi.mock('../../services/adminService', () => ({
  __esModule: true,
  default: {
    getSupportConversations: vi.fn(),
    getSupportThread: vi.fn(),
    markSupportRead: vi.fn(),
    replySupportMessage: vi.fn(),
    startSupportConversation: vi.fn(),
    getUsers: vi.fn(),
  },
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, opts) => (opts && opts.defaultValue) || (typeof opts === 'string' ? opts : key) }),
}));

const wrapper = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
};

describe('SupportInbox page', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    adminService.getSupportConversations.mockResolvedValue({
      data: {
        items: [
          { id: 1, user: { id: 9, name: 'Ann Lee', phone: '+99890', telegram_username: 'ann' },
            last_message_preview: 'I need water', unread_count: 2, last_message_at: '2026-06-24T10:00:00Z' },
        ],
        total: 1, total_unread: 2, page: 1, per_page: 20,
      },
    });
    adminService.getSupportThread.mockResolvedValue({
      data: {
        conversation: { id: 1, user: { id: 9, name: 'Ann Lee' } },
        items: [
          { id: 11, direction: 'inbound', content: 'I need water', created_at: '2026-06-24T10:00:00Z', is_read: false },
        ],
        total: 1, page: 1, per_page: 50,
      },
    });
    adminService.markSupportRead.mockResolvedValue({ data: { marked_read: 2 } });
    adminService.replySupportMessage.mockResolvedValue({ data: { message: { id: 12, direction: 'outbound', content: 'Hello', delivery_status: 'sent' }, delivery: { success: true } } });
  });

  it('lists conversations and loads a thread on click', async () => {
    render(<SupportInbox />, { wrapper: wrapper() });
    expect(await screen.findByText('Ann Lee')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Ann Lee'));
    expect(await screen.findByText('I need water')).toBeInTheDocument();
    await waitFor(() => expect(adminService.markSupportRead).toHaveBeenCalledWith(1));
  });

  it('renders a muted line for an unsupported attachment instead of a blank bubble', async () => {
    adminService.getSupportThread.mockResolvedValue({
      data: {
        conversation: { id: 1, user: { id: 9, name: 'Ann Lee' } },
        items: [
          { id: 13, direction: 'inbound', message_type: 'unsupported', content: null,
            has_attachment: false, created_at: '2026-06-24T10:00:00Z', is_read: false },
        ],
        total: 1, page: 1, per_page: 50,
      },
    });
    render(<SupportInbox />, { wrapper: wrapper() });
    fireEvent.click(await screen.findByText('Ann Lee'));
    expect(await screen.findByText('Unsupported attachment')).toBeInTheDocument();
  });

  it('sends a reply with the typed content', async () => {
    render(<SupportInbox />, { wrapper: wrapper() });
    fireEvent.click(await screen.findByText('Ann Lee'));
    const box = await screen.findByPlaceholderText('Type a message…');
    fireEvent.change(box, { target: { value: 'Hello Ann' } });
    fireEvent.click(screen.getByRole('button', { name: /Send/i }));
    await waitFor(() => expect(adminService.replySupportMessage).toHaveBeenCalledWith(1, 'Hello Ann'));
  });

  describe('more conversations than one page', () => {
    beforeEach(() => {
      adminService.getSupportConversations.mockImplementation(({ page }) => Promise.resolve({
        data: {
          items: [{ id: page, user: { id: page, name: `Customer on page ${page}` }, unread_count: 0,
            last_message_at: '2026-06-24T10:00:00Z' }],
          total: 120, total_unread: 0, page, per_page: 50,
        },
      }));
    });

    it('reaches the conversations after the first 50', async () => {
      render(<SupportInbox />, { wrapper: wrapper() });
      await screen.findByText('Customer on page 1');

      fireEvent.click(screen.getByTitle('3'));

      expect(await screen.findByText('Customer on page 3')).toBeInTheDocument();
      expect(adminService.getSupportConversations).toHaveBeenLastCalledWith({ search: undefined, page: 3, per_page: 50 });
    });

    it('a new search starts from its first page', async () => {
      render(<SupportInbox />, { wrapper: wrapper() });
      await screen.findByText('Customer on page 1');
      fireEvent.click(screen.getByTitle('3'));
      await screen.findByText('Customer on page 3');

      fireEvent.change(screen.getByPlaceholderText('Search by name or phone'), { target: { value: ' Ann ' } });
      fireEvent.click(screen.getByRole('button', { name: 'Search' }));

      await waitFor(() => expect(adminService.getSupportConversations)
        .toHaveBeenLastCalledWith({ search: 'Ann', page: 1, per_page: 50 }));
    });
  });

  describe('a chat longer than one page of messages', () => {
    const text = (id) => ({
      id, direction: 'inbound', message_type: 'text', content: `body ${id}`, is_read: true,
      created_at: `2026-06-24T10:0${id}:00Z`,
    });

    beforeEach(() => {
      // Page 1 is the newest. Message 3 is on both pages: a message arrived between the two reads.
      const pages = { 1: [text(3), text(4)], 2: [text(2), text(3)] };
      adminService.getSupportThread.mockImplementation((id, { page }) => Promise.resolve({
        data: {
          conversation: { id, user: { id: 9, name: 'Ann Lee' } },
          items: pages[page], total: 200, page, per_page: 100,
        },
      }));
    });

    it('opens on the newest messages and loads the earlier ones above them', async () => {
      render(<SupportInbox />, { wrapper: wrapper() });
      fireEvent.click(await screen.findByText('Ann Lee'));
      await screen.findByText('body 4');
      expect(screen.queryByText('body 2')).toBeNull();
      expect(adminService.getSupportThread).toHaveBeenLastCalledWith(1, { page: 1, per_page: 100 });

      fireEvent.click(screen.getByRole('button', { name: 'Load earlier messages' }));

      await screen.findByText('body 2');
      expect(adminService.getSupportThread).toHaveBeenLastCalledWith(1, { page: 2, per_page: 100 });
      expect(screen.getAllByText(/^body \d$/).map((node) => node.textContent)).toEqual(['body 2', 'body 3', 'body 4']);
      expect(screen.queryByRole('button', { name: 'Load earlier messages' })).toBeNull();
    });
  });

  it('shows no pager when every conversation fits on one page', async () => {
    const { container } = render(<SupportInbox />, { wrapper: wrapper() });
    await screen.findByText('Ann Lee');
    expect(container.querySelector('.ant-pagination')).toBeNull();
  });
});
