import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { saveAs } from 'file-saver';

import SupportInbox from '../../../pages/SupportInbox';
import api from '../../../services/api';
import {
  CONVERSATIONS, answer, attachment, attachmentUrl, conversation, email, messagesUrl,
} from '../../../testing/emailInboxFixtures';

// Only the wire is mocked: the real adminService builds every request.
vi.mock('../../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('file-saver', () => ({ saveAs: vi.fn() }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, opts) => {
      const text = (opts && opts.defaultValue) || (typeof opts === 'string' ? opts : key);
      return typeof text === 'string' ? text.replace(/\{\{(\w+)\}\}/g, (_, name) => opts[name]) : text;
    },
  }),
}));

let conversations;
let threadPages;
let threadTotal;
let blobs;

const thread = (id, { page }) => answer({
  conversation: conversations.find((c) => c.id === id),
  reply_target: null,
  items: threadPages[page],
  total: threadTotal ?? threadPages[page].length,
  page,
  per_page: 50,
});

beforeEach(() => {
  vi.clearAllMocks();
  global.URL.createObjectURL = vi.fn(() => 'blob:fake-url');
  global.URL.revokeObjectURL = vi.fn();
  conversations = [conversation()];
  threadPages = { 1: [email()] };
  threadTotal = undefined;
  blobs = {};
  api.get.mockImplementation((url, config) => {
    if (url === CONVERSATIONS) {
      return answer({ items: conversations, total: conversations.length, total_unread: 1, page: 1, per_page: 50 });
    }
    const messages = url.match(/email\/conversations\/(\d+)\/messages$/);
    if (messages) return thread(Number(messages[1]), config.params);
    const file = url.match(/email\/attachments\/(\d+)$/);
    if (file) return Promise.resolve({ data: blobs[file[1]] || new Blob(['x']) });
    return answer({ items: [], total: 0, total_unread: 0 });
  });
  api.post.mockImplementation(() => answer({ marked_read: 1 }));
});

const renderInbox = () => render(
  <MemoryRouter initialEntries={['/support?tab=email']}>
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SupportInbox />
    </QueryClientProvider>
  </MemoryRouter>,
);

const open = async (name = 'Dilnoza K.') => {
  renderInbox();
  fireEvent.click(await screen.findByText(name));
};

const openWith = async (...messages) => {
  threadPages = { 1: messages };
  await open();
};

const fileRequests = () => api.get.mock.calls.filter(([url]) => url.includes('/email/attachments/'));
const button = (label) => screen.getByText(label, { selector: 'button span' }).closest('button');

describe('the list of email conversations', () => {
  it('shows the name, the subject above the preview, and the unread count', async () => {
    renderInbox();
    const row = (await screen.findByText('Dilnoza K.')).closest('li');
    const subject = within(row).getByText('Contract question');
    const preview = within(row).getByText('Hello, could you send');
    expect(subject.compareDocumentPosition(preview)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(within(row).getByTitle('1')).toBeInTheDocument();
  });

  it('shows the address when there is no name, and says so when there is no sender', async () => {
    conversations = [
      conversation({ id: 5, name: null, customer: null }),
      conversation({ id: 6, name: null, customer: null, sender_address: 'unknown', sender_verified: false }),
    ];
    renderInbox();
    expect(await screen.findByText('dilnoza@firm.uz')).toBeInTheDocument();
    expect(screen.getByText('Unknown sender')).toBeInTheDocument();
    expect(screen.queryByText('unknown')).toBeNull();

    fireEvent.click(screen.getByText('Unknown sender'));
    await screen.findByText('Hello, could you send the act?');
    expect(screen.getAllByText(/Unknown sender/)).toHaveLength(2);
    expect(screen.queryByText(/unknown →/)).toBeNull();
  });

  it('searches from the first page', async () => {
    renderInbox();
    await screen.findByText('Dilnoza K.');
    fireEvent.change(screen.getByPlaceholderText('Search by email, name or subject'), { target: { value: ' act ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(
      CONVERSATIONS, { params: { search: 'act', page: 1, per_page: 50 } },
    ));
  });
});

describe('an open email conversation', () => {
  it('is marked read', async () => {
    await open();
    await waitFor(() => expect(api.post).toHaveBeenCalledWith(`${CONVERSATIONS}/5/read`));
    expect(api.get).toHaveBeenCalledWith(messagesUrl(5), { params: { page: 1, per_page: 50 } });
  });

  it('names the sender, our mailbox of the latest incoming email, and the matched customer', async () => {
    await openWith(
      email({ id: 30, mailbox: 'support@aqua.uz' }),
      email({ id: 31, mailbox: 'info@aqua.uz' }),
      email({ id: 32, direction: 'outbound', mailbox: 'support@aqua.uz', sender_verified: null, delivery_status: 'sent' }),
    );
    expect(await screen.findByText('dilnoza@firm.uz → info@aqua.uz')).toBeInTheDocument();
    expect(screen.getByText('Matches customer: Dilnoza K.')).toBeInTheDocument();
    expect(screen.queryByText('Sender not verified')).toBeNull();
  });

  it('warns that an unverified sender is not verified', async () => {
    conversations = [conversation({ customer: null, sender_verified: false })];
    await open();
    expect(await screen.findByText('Sender not verified')).toBeInTheDocument();
    expect(screen.queryByText(/Matches customer/)).toBeNull();
  });

  it('says nothing about a verified sender without an account', async () => {
    conversations = [conversation({ customer: null })];
    await open();
    await screen.findByText('Hello, could you send the act?');
    expect(screen.queryByText('Sender not verified')).toBeNull();
    expect(screen.queryByText(/Matches customer/)).toBeNull();
  });

  it('tags each unverified incoming email, whatever the latest one says', async () => {
    await openWith(
      email({ id: 30, content: 'forged', sender_verified: false }),
      email({ id: 31, content: 'genuine' }),
      email({ id: 32, content: 'ours', direction: 'outbound', sender_verified: null, delivery_status: 'sent' }),
    );
    await screen.findByText('forged');
    const tags = screen.getAllByText('Sender not verified');
    expect(tags).toHaveLength(1);
    expect(tags[0].parentElement).toHaveTextContent('forged');
  });

  it('says where a reply went when that is not the sender', async () => {
    const reply = (extra) => email({ direction: 'outbound', sender_verified: null, delivery_status: 'sent', ...extra });
    await openWith(
      email({ id: 30, reply_to_address: 'office@firm.uz' }),
      reply({ id: 31, content: 'to the office', to_address: 'office@firm.uz' }),
      reply({ id: 32, content: 'to the sender', to_address: 'Dilnoza@firm.uz' }),
      reply({ id: 33, content: 'before it was recorded' }),
    );
    const line = await screen.findByText('To: office@firm.uz');
    expect(line.closest('div').parentElement).toHaveTextContent('to the office');
    expect(screen.getAllByText(/^To:/)).toHaveLength(1);
  });

  it('shows who else was copied, and nothing when the server omits it', async () => {
    const omitted = email({ id: 30, content: 'no copy' });
    delete omitted.cc;
    delete omitted.quoted_text;
    delete omitted.content_note;
    delete omitted.delivery_status;
    delete omitted.delivery_error;
    await openWith(omitted, email({ id: 31, cc: 'Boss <boss@firm.uz>' }));
    expect(await screen.findByText('Cc: Boss <boss@firm.uz>')).toBeInTheDocument();
    expect(screen.getAllByText(/^Cc:/)).toHaveLength(1);
  });

  it('clears the badge and the tab count once read', async () => {
    let read = false;
    const usual = api.get.getMockImplementation();
    api.get.mockImplementation((url, config) => (url === CONVERSATIONS
      ? answer({
        items: [conversation({ unread_count: read ? 0 : 1 })], total: 1, total_unread: read ? 0 : 1, page: 1,
        per_page: 50,
      })
      : usual(url, config)));
    api.post.mockImplementation(() => { read = true; return answer({ marked_read: 1 }); });
    renderInbox();
    const row = (await screen.findByText('Dilnoza K.')).closest('li');
    expect(within(row).getByTitle('1')).toBeInTheDocument();
    expect(await screen.findByRole('tab', { name: 'Email (1)' })).toBeInTheDocument();

    fireEvent.click(within(row).getByText('Dilnoza K.'));

    expect(await screen.findByRole('tab', { name: 'Email' })).toBeInTheDocument();
    await waitFor(() => expect(within(row).queryByTitle('1')).toBeNull());
  });

  it('shows markup in an email as plain text', async () => {
    const hostile = '<img src=x onerror="alert(1)"><b>bold</b>';
    await openWith(email({ content: hostile, subject: '<script>x</script>' }));
    expect(await screen.findByText(hostile)).toBeInTheDocument();
    expect(screen.getByText('<script>x</script>')).toBeInTheDocument();
    expect(document.querySelector('img[src="x"], b, script')).toBeNull();
  });

  it('folds the quoted history until asked for', async () => {
    await openWith(email({ quoted_text: 'On Monday we wrote:\n> the old letter' }));
    await screen.findByText('Hello, could you send the act?');
    expect(screen.queryByText(/the old letter/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Show quoted text' }));
    expect(screen.getByText(/the old letter/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Hide quoted text' }));
    expect(screen.queryByText(/the old letter/)).toBeNull();
  });

  it.each([
    ['cut', 'Only the beginning of this email is shown. Ask the sender to send the rest again.'],
    ['cut_see_gmail', 'Only the beginning of this email is shown. Open it in Gmail to read all of it.'],
    ['see_gmail', "This email can't be shown here. Open it in Gmail."],
    ['ask_resend', "This email can't be shown here. Ask the sender to send it again."],
  ])('explains a "%s" email', async (note, sentence) => {
    await openWith(email({ content_note: note }));
    expect(await screen.findByText(sentence)).toBeInTheDocument();
  });

  it('says nothing more under a reply that was sent', async () => {
    await openWith(email({ direction: 'outbound', sender_verified: null, delivery_status: 'sent' }));
    await screen.findByText('Hello, could you send the act?');
    expect(screen.queryByText('Not delivered')).toBeNull();
    expect(screen.queryByText('Not confirmed yet')).toBeNull();
  });

  it('shows a pending reply neither as sent nor as not delivered, and says why', async () => {
    await openWith(email({
      direction: 'outbound', sender_verified: null, delivery_status: 'pending', delivery_error: 'Brevo gave no answer.',
    }));
    expect(await screen.findByText('Not confirmed yet')).toBeInTheDocument();
    expect(screen.getByText('Brevo gave no answer.')).toBeInTheDocument();
    expect(screen.queryByText('Not delivered')).toBeNull();
  });

  it('shows a failed reply as not delivered, with the reason', async () => {
    await openWith(email({
      direction: 'outbound', sender_verified: null, delivery_status: 'failed', delivery_error: 'The address bounced.',
    }));
    expect(await screen.findByText('Not delivered')).toBeInTheDocument();
    expect(screen.getByText('The address bounced.')).toBeInTheDocument();
  });

  it('loads earlier messages above the newest', async () => {
    threadPages = { 1: [email({ id: 3, content: 'newest' })], 2: [email({ id: 2, content: 'earlier' })] };
    threadTotal = 60;
    await open();
    await screen.findByText('newest');
    expect(screen.queryByText('earlier')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Load earlier messages' }));

    await screen.findByText('earlier');
    expect(api.get).toHaveBeenCalledWith(messagesUrl(5), { params: { page: 2, per_page: 50 } });
    expect(screen.getAllByText(/^(newest|earlier)$/).map((node) => node.textContent)).toEqual(['earlier', 'newest']);
  });
});

describe('attachments', () => {
  const openWithFile = (extra) => openWith(email({ attachments: [attachment(extra)] }));

  it('names a file that was not saved, with no button', async () => {
    await openWithFile({ file_name: 'setup.exe', is_stored: false });
    expect(await screen.findByText(/setup\.exe/)).toBeInTheDocument();
    expect(screen.getByText('Not saved')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /setup\.exe/ })).toBeNull();
    expect(fileRequests()).toEqual([]);
  });

  it('downloads a stored file only on click, under the server file name', async () => {
    const blob = new Blob(['%PDF'], { type: 'application/octet-stream' });
    blobs[71] = blob;
    await openWithFile();
    await screen.findByText('act.pdf · 2 KB');
    expect(fileRequests()).toEqual([]);

    fireEvent.click(button('act.pdf · 2 KB'));

    await waitFor(() => expect(saveAs).toHaveBeenCalledWith(blob, 'act.pdf'));
    expect(fileRequests()).toEqual([[
      attachmentUrl(71), { responseType: 'blob', timeout: 60000, signal: expect.any(AbortSignal) },
    ]]);
    expect(global.URL.createObjectURL).not.toHaveBeenCalled();
  });

  it.each([
    ['page.html', 'text/html'],
    ['logo.svg', 'image/svg+xml'],
  ])('only ever downloads %s', async (fileName, mime) => {
    await openWithFile({ file_name: fileName, mime_type: mime });
    await screen.findByText(`${fileName} · 2 KB`);
    expect(fileRequests()).toEqual([]);
    fireEvent.click(button(`${fileName} · 2 KB`));
    await waitFor(() => expect(saveAs).toHaveBeenCalledWith(expect.any(Blob), fileName));
    expect(screen.queryByRole('img', { name: fileName })).toBeNull();
    expect(global.URL.createObjectURL).not.toHaveBeenCalled();
  });

  it('says when a download fails, and lets the admin try again', async () => {
    await openWithFile();
    await screen.findByText('act.pdf · 2 KB');
    api.get.mockRejectedValueOnce(Object.assign(new Error('gone'), { response: { status: 404 } }));

    fireEvent.click(button('act.pdf · 2 KB'));

    expect(await screen.findByText('Attachment is unavailable')).toBeInTheDocument();
    fireEvent.click(button('act.pdf · 2 KB'));
    await waitFor(() => expect(saveAs).toHaveBeenCalledTimes(1));
  });

  it('loads an image on its own', async () => {
    await openWithFile({ file_name: 'meter.jpg', mime_type: 'image/jpeg', opens_inline: true });
    await waitFor(() => expect(screen.getByRole('img', { name: 'meter.jpg' })).toHaveAttribute('src', 'blob:fake-url'));
    expect(fileRequests()).toHaveLength(1);
  });

  it('offers a download for an image that does not render, and names it', async () => {
    await openWithFile({ file_name: 'scan.jpg', mime_type: 'image/jpeg', opens_inline: true });
    const image = await screen.findByRole('img', { name: 'scan.jpg' });
    expect(screen.getByText('scan.jpg · 2 KB')).toBeInTheDocument();

    fireEvent.error(image);

    fireEvent.click(button('scan.jpg · 2 KB'));
    await waitFor(() => expect(saveAs).toHaveBeenCalledWith(expect.any(Blob), 'scan.jpg'));
  });

  it('offers no Retry for a file that is gone', async () => {
    const usual = api.get.getMockImplementation();
    api.get.mockImplementation((url, config) => (url === attachmentUrl(71)
      ? Promise.reject(Object.assign(new Error('gone'), { response: { status: 404 } }))
      : usual(url, config)));
    await openWithFile({ file_name: 'meter.jpg', mime_type: 'image/jpeg', opens_inline: true });
    expect(await screen.findByText('Attachment is unavailable')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
  });

  it.each([
    ['clip.mp4', 'video/mp4', 'video'],
    ['note.ogg', 'audio/ogg', 'audio'],
  ])('plays %s only after a click', async (fileName, mime, tag) => {
    await openWithFile({ file_name: fileName, mime_type: mime, opens_inline: true });
    await screen.findByText(`${fileName} · 2 KB`);
    expect(fileRequests()).toEqual([]);

    fireEvent.click(button(`${fileName} · 2 KB`));

    await waitFor(() => expect(document.querySelector(tag)).toHaveAttribute('src', 'blob:fake-url'));
    expect(saveAs).not.toHaveBeenCalled();

    fireEvent.error(document.querySelector(tag));
    expect(screen.getByText("This file can't play here")).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Download/ })).toHaveAttribute('download', fileName);
  });
});

describe('media under the other tab', () => {
  it('is paused on leaving, and does not start there', async () => {
    const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
    const note = attachment({ file_name: 'note.ogg', mime_type: 'audio/ogg', opens_inline: true });
    await openWith(email({ attachments: [note] }));
    fireEvent.click(await screen.findByText('note.ogg · 2 KB', { selector: 'button span' }));
    await waitFor(() => expect(document.querySelector('audio')).not.toBeNull());
    const player = document.querySelector('audio');
    fireEvent.play(player);
    expect(pause).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('tab', { name: /Telegram/ }));
    expect(pause).toHaveBeenCalledTimes(1);
    // It was asked for just before leaving, and arrives now.
    fireEvent.play(player);
    expect(pause).toHaveBeenCalledTimes(2);
    pause.mockRestore();
  });
});

describe('spam', () => {
  const answerSpam = () => api.post.mockImplementation((url, body) => {
    if (!url.endsWith('/spam')) return answer({ marked_read: 1 });
    conversations = conversations.map((c) => ({ ...c, is_spam: body.is_spam }));
    return answer(conversations[0]);
  });
  const usualList = () => {
    const usual = api.get.getMockImplementation();
    api.get.mockImplementation((url, config) => {
      if (url !== CONVERSATIONS) return usual(url, config);
      const items = conversations.filter((c) => c.is_spam === Boolean(config.params.spam));
      return answer({ items, total: items.length, total_unread: 0, page: 1, per_page: 50 });
    });
  };
  const spamPosts = () => api.post.mock.calls.filter(([url]) => url.endsWith('/spam'));

  beforeEach(() => { answerSpam(); usualList(); });

  it('asks first, then removes the conversation', async () => {
    await open();
    fireEvent.click(await screen.findByRole('button', { name: 'Mark as spam' }));
    const confirm = await screen.findByRole('tooltip');
    expect(spamPosts()).toEqual([]);

    fireEvent.click(within(confirm).getByRole('button', { name: 'Mark as spam' }));

    await waitFor(() => expect(screen.queryByText('Dilnoza K.')).toBeNull());
    expect(spamPosts()).toEqual([[`${CONVERSATIONS}/5/spam`, { is_spam: true }]]);
    expect(screen.queryByText('Hello, could you send the act?')).toBeNull();
  });

  it.each([
    ['Mark as spam', false],
    ['Not spam', true],
  ])('goes back a page when "%s" empties the last one, and opens it again once somebody is there', async (label, inSpam) => {
    conversations = [
      conversation({ id: 6, name: 'First page', is_spam: inSpam, unread_count: 0 }),
      conversation({ is_spam: inSpam, unread_count: 0 }),
    ];
    const usual = api.get.getMockImplementation();
    // As with fifty to a page: the second page holds what is left after the first conversation.
    api.get.mockImplementation((url, config) => {
      if (url !== CONVERSATIONS) return usual(url, config);
      const items = conversations.filter((c) => c.is_spam === Boolean(config.params.spam));
      return answer({
        items: config.params.page === 1 ? items.slice(0, 1) : items.slice(1),
        total: items.length ? 49 + items.length : 0, total_unread: 0, page: config.params.page, per_page: 50,
      });
    });
    api.post.mockImplementation((url, body) => {
      if (url.endsWith('/spam')) {
        conversations = conversations.map((c) => (c.id === 5 ? { ...c, is_spam: body.is_spam } : c));
      }
      return answer({});
    });
    renderInbox();
    if (inSpam) fireEvent.click(await screen.findByRole('checkbox', { name: 'Show spam' }));
    await screen.findByText('First page');
    fireEvent.click(screen.getByTitle('2'));
    fireEvent.click(await screen.findByText('Dilnoza K.'));
    fireEvent.click(await screen.findByRole('button', { name: label }));
    if (!inSpam) fireEvent.click(within(await screen.findByRole('tooltip')).getByRole('button', { name: label }));

    fireEvent.click(await screen.findByText('First page'));
    expect(screen.queryByTitle('2')).toBeNull();

    conversations = [...conversations, conversation({ id: 7, name: 'New person', is_spam: inSpam, unread_count: 0 })];
    // Read again after the click, the first page now has a second one, which was empty when last seen.
    fireEvent.click(screen.getByText('First page'));
    fireEvent.click(await screen.findByTitle('2'));
    expect(await screen.findByText('New person')).toBeInTheDocument();
  });

  it('does nothing when the question is cancelled', async () => {
    await open();
    fireEvent.click(await screen.findByRole('button', { name: 'Mark as spam' }));
    fireEvent.click(within(await screen.findByRole('tooltip')).getByRole('button', { name: 'Cancel' }));
    expect(spamPosts()).toEqual([]);
    expect(screen.getByText('Hello, could you send the act?')).toBeInTheDocument();
  });

  it('lists hidden senders under "Show spam" and brings one back', async () => {
    conversations = [conversation({ is_spam: true, unread_count: 0 })];
    renderInbox();
    await screen.findByRole('checkbox', { name: 'Show spam' });
    expect(screen.queryByText('Dilnoza K.')).toBeNull();

    fireEvent.click(screen.getByRole('checkbox', { name: 'Show spam' }));
    fireEvent.click(await screen.findByText('Dilnoza K.'));
    expect(screen.queryByRole('button', { name: 'Mark as spam' })).toBeNull();
    fireEvent.click(await screen.findByRole('button', { name: 'Not spam' }));

    await waitFor(() => expect(screen.queryByText('Dilnoza K.')).toBeNull());
    expect(spamPosts()).toEqual([[`${CONVERSATIONS}/5/spam`, { is_spam: false }]]);

    fireEvent.click(screen.getByRole('checkbox', { name: 'Show spam' }));
    expect(await screen.findByText('Dilnoza K.')).toBeInTheDocument();
  });
});
