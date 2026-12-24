// admin_ui/src/__tests__/pages/SupportInbox.test.js
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { ConfigProvider, message as antdMessage } from 'antd';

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
    getEmailConversations: vi.fn(),
    getEmailThread: vi.fn(),
    markEmailRead: vi.fn(),
    replyEmail: vi.fn(),
    getSupportAttachmentBlob: vi.fn(),
    sendSupportAttachment: vi.fn(),
    sendSupportLocation: vi.fn(),
  },
}));

vi.mock('../../services/settingsService', () => ({
  __esModule: true,
  CLIENT_SETTINGS_QUERY_KEY: ['client-settings'],
  // Fast polls, so that a test can watch them stop.
  default: { client: () => Promise.resolve({ ADMIN_SUPPORT_THREAD_POLL_SECONDS: 0.03 }) },
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key, opts) => (opts && opts.defaultValue) || (typeof opts === 'string' ? opts : key) }),
}));

const wrapper = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }) => (
    <MemoryRouter>
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    </MemoryRouter>
  );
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
    adminService.getEmailConversations.mockResolvedValue({ data: { items: [], total: 0, total_unread: 0 } });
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

describe('SupportInbox tabs', () => {
  const Address = () => <div data-testid="address">{useLocation().search}</div>;

  const renderAt = (url) => render(
    <MemoryRouter initialEntries={[url]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <SupportInbox />
        <Address />
      </QueryClientProvider>
    </MemoryRouter>,
  );

  const listOf = (items, totalUnread) => (params) => Promise.resolve({
    data: { items, total: items.length, total_unread: totalUnread, page: 1, per_page: params.per_page },
  });

  beforeEach(() => {
    vi.clearAllMocks();
    adminService.getSupportConversations.mockImplementation(listOf(
      [{ id: 1, user: { id: 9, name: 'Ann Lee' }, last_message_preview: 'I need water', unread_count: 0 }], 3,
    ));
    adminService.getEmailConversations.mockImplementation(listOf(
      [{ id: 5, name: 'Akmal', sender_address: 'akmal@firm.uz', last_message_preview: 'Lab report?', unread_count: 0 }], 2,
    ));
  });

  const tab = (name) => screen.getByRole('tab', { name });
  const chooseTab = (name) => fireEvent.click(screen.getByRole('tab', { name: new RegExp(`^${name}`) }));
  const openChat = async (name) => fireEvent.click(await screen.findByText(name));
  const pause = () => new Promise((resolve) => { setTimeout(resolve, 150); });

  const threads = () => {
    adminService.getSupportThread.mockResolvedValue({
      data: {
        conversation: { id: 1, user: { id: 9, name: 'Ann Lee' } },
        items: [{ id: 11, direction: 'inbound', content: 'telegram text', created_at: '2026-06-24T10:00:00Z' }],
        total: 1, page: 1, per_page: 100,
      },
    });
    adminService.getEmailThread.mockResolvedValue({
      data: {
        conversation: { id: 5, name: 'Akmal', sender_address: 'akmal@firm.uz', sender_verified: true },
        reply_target: { message_id: 51, to: 'akmal@firm.uz', from: 'info@aqua.uz' },
        items: [{
          id: 51, direction: 'inbound', content: 'email text', created_at: '2026-06-24T10:00:00Z',
          sender_verified: true, attachments: [],
        }],
        total: 1, page: 1, per_page: 50,
      },
    });
    adminService.markSupportRead.mockResolvedValue({ data: { marked_read: 0 } });
    adminService.markEmailRead.mockResolvedValue({ data: { marked_read: 0 } });
  };

  it('opens on Telegram, and both tabs show their unread total', async () => {
    renderAt('/support');
    expect(await screen.findByText('Ann Lee')).toBeVisible();
    await waitFor(() => expect(tab('Telegram (3)')).toHaveAttribute('aria-selected', 'true'));
    await waitFor(() => expect(tab('Email (2)')).toHaveAttribute('aria-selected', 'false'));
    expect(screen.getByText('Akmal')).not.toBeVisible();
    expect(screen.getByRole('button', { name: /New message/ })).toBeInTheDocument();
  });

  it('opens Email from the address, without the New message button', async () => {
    renderAt('/support?tab=email');
    expect(await screen.findByText('Akmal')).toBeVisible();
    await waitFor(() => expect(tab('Email (2)')).toHaveAttribute('aria-selected', 'true'));
    await waitFor(() => expect(tab('Telegram (3)')).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: /New message/ })).toBeNull();
  });

  it('switching tabs updates the address and keeps the same tab bar', async () => {
    renderAt('/support');
    await screen.findByText('Ann Lee');
    const bar = screen.getByRole('tablist');

    fireEvent.click(await screen.findByRole('tab', { name: 'Email (2)' }));
    expect(screen.getByTestId('address')).toHaveTextContent('?tab=email');
    await waitFor(() => expect(screen.getByText('Akmal')).toBeVisible());
    expect(screen.getByRole('tablist')).toBe(bar);
    expect(tab('Telegram (3)')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /New message/ })).toBeNull();

    fireEvent.click(tab('Telegram (3)'));
    expect(screen.getByTestId('address')).toHaveTextContent('?tab=telegram');
    await waitFor(() => expect(screen.getByText('Ann Lee')).toBeVisible());
    expect(screen.getByRole('button', { name: /New message/ })).toBeInTheDocument();
  });

  it('keeps the open chat and the half-typed text of both tabs', async () => {
    threads();
    renderAt('/support');
    await openChat('Ann Lee');
    fireEvent.change(await screen.findByPlaceholderText('Type a message…'), { target: { value: 'half telegram' } });

    chooseTab('Email');
    await openChat('Akmal');
    fireEvent.change(await screen.findByPlaceholderText('Write a reply…'), { target: { value: 'half email' } });
    chooseTab('Telegram');
    await waitFor(() => expect(screen.getByPlaceholderText('Type a message…')).toBeVisible());
    expect(screen.getByPlaceholderText('Type a message…')).toHaveValue('half telegram');

    chooseTab('Email');
    await waitFor(() => expect(screen.getByPlaceholderText('Write a reply…')).toBeVisible());
    expect(screen.getByPlaceholderText('Write a reply…')).toHaveValue('half email');
  });

  it.each([
    ['Telegram', 'Ann Lee', 'getSupportThread', 'markSupportRead', 'Email'],
    ['Email', 'Akmal', 'getEmailThread', 'markEmailRead', 'Telegram'],
  ])('a hidden %s tab neither polls its chat nor marks it read', async (name, chat, getThread, markRead, other) => {
    threads();
    renderAt(`/support?tab=${name.toLowerCase()}`);
    await openChat(chat);
    await waitFor(() => expect(adminService[getThread].mock.calls.length).toBeGreaterThan(2));
    expect(adminService[markRead]).toHaveBeenCalledTimes(1);

    chooseTab(other);
    await pause();
    const reads = adminService[getThread].mock.calls.length;
    await pause();
    expect(adminService[getThread].mock.calls.length).toBe(reads);
    expect(adminService[markRead]).toHaveBeenCalledTimes(1);

    // Back on screen, the chat is read again: what came in meanwhile has now been seen.
    chooseTab(name);
    await waitFor(() => expect(adminService[markRead]).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(adminService[getThread].mock.calls.length).toBeGreaterThan(reads));
  });

  it('pauses a Telegram voice message on leaving the tab', async () => {
    threads();
    adminService.getSupportThread.mockResolvedValue({
      data: {
        conversation: { id: 1, user: { id: 9, name: 'Ann Lee' } },
        items: [{
          id: 12, direction: 'inbound', message_type: 'voice', has_attachment: true, attachment_mime_type: 'audio/ogg',
          content: null, created_at: '2026-06-24T10:00:00Z',
        }],
        total: 1, page: 1, per_page: 100,
      },
    });
    adminService.getSupportAttachmentBlob.mockResolvedValue(new Blob(['x']));
    global.URL.createObjectURL = vi.fn(() => 'blob:voice');
    global.URL.revokeObjectURL = vi.fn();
    const pauseMedia = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
    renderAt('/support');
    await openChat('Ann Lee');
    await waitFor(() => expect(document.querySelector('audio')).not.toBeNull());
    expect(pauseMedia).not.toHaveBeenCalled();

    chooseTab('Email');
    expect(pauseMedia).toHaveBeenCalledTimes(1);
    pauseMedia.mockRestore();
  });

  it('shows the fresh count of a tab straight after leaving it', async () => {
    let unread = 2;
    adminService.getEmailConversations.mockImplementation((params) => listOf(
      [{ id: 5, name: 'Akmal', sender_address: 'akmal@firm.uz', unread_count: unread }], unread,
    )(params));
    threads();
    adminService.markEmailRead.mockImplementation(() => { unread = 0; return Promise.resolve({ data: {} }); });
    renderAt('/support');
    await screen.findByRole('tab', { name: 'Email (2)' });

    chooseTab('Email');
    await openChat('Akmal');
    await waitFor(() => expect(tab('Email')).toBeInTheDocument());
    chooseTab('Telegram');
    expect(tab('Email')).toBeInTheDocument();
  });

  it('shows no count on a tab with nothing unread', async () => {
    adminService.getEmailConversations.mockImplementation(listOf([], 0));
    renderAt('/support');
    await screen.findByText('Ann Lee');
    await waitFor(() => expect(adminService.getEmailConversations).toHaveBeenCalled());
    expect(tab('Email')).toBeInTheDocument();
  });
});

describe('Telegram drafts of different chats', () => {
  const NAMES = { 1: 'Ann Lee', 2: 'Bob Ray' };
  let client;

  beforeEach(() => {
    vi.clearAllMocks();
    adminService.getSupportConversations.mockResolvedValue({
      data: {
        items: [1, 2].map((id) => ({ id, user: { id, name: NAMES[id] }, unread_count: 0 })),
        total: 2, total_unread: 0, page: 1, per_page: 50,
      },
    });
    adminService.getEmailConversations.mockResolvedValue({ data: { items: [], total: 0, total_unread: 0 } });
    adminService.getSupportThread.mockImplementation((id) => Promise.resolve({
      data: {
        conversation: { id, user: { id, name: NAMES[id] } },
        items: [{ id: id * 10, direction: 'inbound', content: `chat of ${id}`, created_at: '2026-06-24T10:00:00Z' }],
        total: 1, page: 1, per_page: 100,
      },
    }));
    adminService.markSupportRead.mockResolvedValue({ data: { marked_read: 0 } });
    adminService.replySupportMessage.mockResolvedValue({ data: { delivery: { success: true } } });
  });

  afterEach(() => antdMessage.destroy());

  const renderPage = () => {
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <MemoryRouter>
        <QueryClientProvider client={client}>
          <ConfigProvider theme={{ token: { motion: false } }}><SupportInbox /></ConfigProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );
  };
  const choose = async (id) => {
    fireEvent.click(await screen.findByText(NAMES[id], { selector: '.ant-list-item-meta-title span' }));
    await screen.findByText(`chat of ${id}`);
  };
  /** The one on screen: other chats keep their own box, hidden. */
  const shown = (elements) => {
    const visible = elements.filter((element) => !element.closest('[hidden]'));
    expect(visible).toHaveLength(1);
    return visible[0];
  };
  const box = () => shown(screen.getAllByPlaceholderText('Type a message…'));
  const fileInput = () => shown(screen.getAllByTestId('support-file-input'));
  const sendButton = () => screen.getByRole('button', { name: /Send$/ });
  const type = (value) => fireEvent.change(box(), { target: { value } });
  const openPin = () => fireEvent.click(screen.getByRole('button', { name: 'Attach a pin' }));
  // A closed popup stays in the page with this class (animations are off here, so that it gets it at once).
  const coordinates = () => screen.queryAllByPlaceholderText('41.32, 69.24')
    .filter((input) => !input.closest('.ant-popover-hidden'));

  it('keeps text, file and coordinates with the chat they were typed in', async () => {
    renderPage();
    await choose(1);
    type('for Ann');
    fireEvent.change(fileInput(), { target: { files: [new File(['x'], 'ann.pdf')] } });
    openPin();
    fireEvent.change(coordinates()[0], { target: { value: '41.1, 69.1' } });

    await choose(2);
    expect(box()).toHaveValue('');
    expect(screen.getByText('ann.pdf')).not.toBeVisible();
    await waitFor(() => expect(coordinates()).toEqual([]));
    openPin();
    expect(coordinates()).toHaveLength(1);
    expect(coordinates()[0]).toHaveValue('');
    openPin();

    type('for Bob');
    fireEvent.click(sendButton());
    await waitFor(() => expect(adminService.replySupportMessage.mock.calls).toEqual([[2, 'for Bob']]));
    expect(adminService.sendSupportAttachment).not.toHaveBeenCalled();

    await choose(1);
    expect(box()).toHaveValue('for Ann');
    expect(screen.getByText('ann.pdf')).toBeVisible();
    await waitFor(() => expect(coordinates()).toEqual([]));
    openPin();
    expect(coordinates()[0]).toHaveValue('41.1, 69.1');
  });

  it.each([
    ['sent', () => ({ data: { delivery: { success: true } } }), 'Ann Lee: Message sent'],
    ['not delivered', () => ({ data: { delivery: { success: false } } }), 'Ann Lee: Not delivered'],
    ['refused', () => { throw new Error('Network Error'); }, 'Ann Lee: Network Error'],
  ])('reports and reloads the chat written to when the admin moved on: %s', async (_, outcome, notice) => {
    let finish;
    adminService.replySupportMessage.mockReturnValue(new Promise((resolve) => { finish = resolve; }).then(outcome));
    renderPage();
    await choose(1);
    type('for Ann');
    fireEvent.click(sendButton());
    await choose(2);
    finish();

    expect(await screen.findByText(notice)).toBeInTheDocument();
    if (notice !== 'Ann Lee: Network Error') {
      expect(client.getQueryState(['support-thread', 1]).isInvalidated).toBe(true);
      expect(client.getQueryState(['support-thread', 2]).isInvalidated).toBe(false);
    }
    expect(box()).toHaveValue('');
  });
});
