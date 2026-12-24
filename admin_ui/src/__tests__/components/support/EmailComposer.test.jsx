import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider, onlineManager } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { message as antdMessage } from 'antd';

import SupportInbox from '../../../pages/SupportInbox';
import api from '../../../services/api';
import {
  CONVERSATIONS, answer, conversation, email, replyTarget, replyUrl,
} from '../../../testing/emailInboxFixtures';

// Only the wire is mocked: the real adminService builds every request.
vi.mock('../../../services/api', () => ({
  __esModule: true,
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  getCookie: vi.fn(),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key, opts, vars) => {
      const values = (typeof opts === 'string' ? vars : opts) || {};
      const text = typeof opts === 'string' ? opts : (opts && opts.defaultValue) || key;
      return text.replace(/\{\{(\w+)\}\}/g, (_, name) => values[name]);
    },
  }),
}));

const BOX = 'Write a reply…';
const UNKNOWN = 'It is not known whether the reply was sent.';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

let conversations;
let targets;
let settings;
let client;

// What send_reply answers; with exclude_none the null `error` of a success is left out.
const reply = (status, error) => answer({
  message: email({ id: 40, direction: 'outbound', delivery_status: status }),
  delivery: { success: status === 'sent', ...(error && { error }) },
});
const sent = () => reply('sent');
beforeEach(() => {
  vi.clearAllMocks();
  conversations = [
    conversation(),
    conversation({ id: 6, name: 'Akmal', sender_address: 'akmal@firm.uz', customer: null }),
  ];
  targets = { 5: replyTarget(), 6: replyTarget({ message_id: 61, to: 'akmal@firm.uz' }) };
  settings = {};
  api.get.mockImplementation((url) => {
    if (url === '/admin/settings/client') return answer(settings);
    if (url === CONVERSATIONS) {
      return answer({ items: conversations, total: 2, total_unread: 0, page: 1, per_page: 50 });
    }
    const match = url.match(/email\/conversations\/(\d+)\/messages$/);
    if (match) {
      const id = Number(match[1]);
      // The server omits null keys, `reply_target` among them.
      return answer({
        conversation: conversations.find((c) => c.id === id),
        ...(targets[id] && { reply_target: targets[id] }),
        items: [email({ id: targets[id]?.message_id ?? 31, content: `mail of ${id}` })],
        total: 1,
        page: 1,
        per_page: 50,
      });
    }
    return answer({ items: [], total: 0, total_unread: 0 });
  });
  api.post.mockImplementation((url) => (url.endsWith('/reply') ? sent() : answer({ marked_read: 0 })));
});

afterEach(() => {
  antdMessage.destroy();
  onlineManager.setOnline(true);
});

const noAnswer = () => Promise.reject(Object.assign(new Error('timeout of 120000ms exceeded'), { code: 'ECONNABORTED' }));
const refusal = (status, data) => Promise.reject(Object.assign(new Error('refused'), { response: { status, data } }));

const answerReply = (...answers) => {
  api.post.mockImplementation((url) => {
    if (!url.endsWith('/reply')) return answer({ marked_read: 0 });
    return (answers.length > 1 ? answers.shift() : answers[0])();
  });
};

const replies = () => api.post.mock.calls.filter(([url]) => url.endsWith('/reply'))
  .map(([url, form]) => ({
    url,
    content: form.get('content'),
    target: form.get('reply_to_message_id'),
    key: form.get('reply_key'),
    files: form.getAll('files').map((file) => file.name),
  }));
const threadReads = (id) => api.get.mock.calls.filter(([url]) => url === `${CONVERSATIONS}/${id}/messages`).length;

const renderInbox = () => {
  // A client that would retry, so that the composer has to say it must not.
  client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: 2, retryDelay: 0 } } });
  return render(
    <MemoryRouter initialEntries={['/support?tab=email']}>
      <QueryClientProvider client={client}><SupportInbox /></QueryClientProvider>
    </MemoryRouter>,
  );
};

/** The one on screen: other conversations keep their own composer, hidden. */
const shown = (elements) => {
  const visible = elements.filter((element) => !element.closest('[hidden]'));
  expect(visible).toHaveLength(1);
  return visible[0];
};
const box = () => shown(screen.getAllByPlaceholderText(BOX));
const sendButton = () => screen.getByRole('button', { name: /Send$/ });
const fileInput = () => shown(screen.getAllByTestId('email-file-input'));
const select = async (name) => {
  fireEvent.click(await screen.findByText(name, { selector: '.ant-list-item-meta-title span' }));
  await screen.findByText(`mail of ${conversations.find((c) => c.name === name).id}`);
};
const open = async () => {
  renderInbox();
  await select('Dilnoza K.');
};
const type = (value) => fireEvent.change(box(), { target: { value } });
const pdf = (name, size = 4) => new File(['x'.repeat(size)], name, { type: 'application/pdf' });
const attach = (...files) => fireEvent.change(fileInput(), { target: { files } });
const send = async (times) => {
  await waitFor(() => expect(sendButton()).toBeEnabled());
  fireEvent.click(sendButton());
  await waitFor(() => expect(replies()).toHaveLength(times));
  await waitFor(() => expect(box()).toBeEnabled());
};

describe('sending a reply', () => {
  it('passes the text, every chosen file, the answered email and a key, then clears and reloads', async () => {
    await open();
    type('Here is the act');
    attach(pdf('act.pdf'));
    attach(pdf('price.pdf'));
    const reads = threadReads(5);

    await send(1);

    expect(replies()).toEqual([{
      url: replyUrl(5), content: 'Here is the act', target: '31', key: expect.stringMatching(UUID),
      files: ['act.pdf', 'price.pdf'],
    }]);
    expect(await screen.findByText('Message sent')).toBeInTheDocument();
    expect(box()).toHaveValue('');
    expect(screen.queryByText('act.pdf')).toBeNull();
    await waitFor(() => expect(threadReads(5)).toBeGreaterThan(reads));
  });

  it('leaves out a file that was removed, and sends files with no text', async () => {
    await open();
    attach(pdf('act.pdf'), pdf('wrong.pdf'));
    fireEvent.click(within(screen.getByText('wrong.pdf').closest('.ant-tag')).getByRole('img', { name: /close/i }));
    await send(1);
    expect(replies()[0]).toMatchObject({ content: '', files: ['act.pdf'] });
  });

  it('cannot send nothing', async () => {
    await open();
    expect(sendButton()).toBeDisabled();
    type('   ');
    expect(sendButton()).toBeDisabled();
  });

  it('sends once however often Send is clicked, and locks the draft meanwhile', async () => {
    let finish;
    answerReply(() => new Promise((resolve) => { finish = () => resolve(sent()); }));
    await open();
    type('Once');
    fireEvent.click(sendButton());
    fireEvent.click(sendButton());
    await waitFor(() => expect(replies()).toHaveLength(1));
    expect(sendButton()).toBeDisabled();
    expect(box()).toBeDisabled();
    fireEvent.click(sendButton());
    expect(replies()).toHaveLength(1);
    finish();
    await waitFor(() => expect(box()).toHaveValue(''));
  });

  it('tries at once while offline, never later on its own', async () => {
    answerReply(noAnswer);
    await open();
    type('Hello');
    onlineManager.setOnline(false);
    await send(1);
    expect(await screen.findByText(UNKNOWN)).toBeInTheDocument();
  });
});

const SEND_AGAIN = 'Send as a new email';

describe('an answer that is not "sent"', () => {
  const failed = () => reply('failed', 'Brevo refused the email (HTTP 400), so it was not sent.');

  it('keeps text and files after a failed delivery, says why, and uses a new key next time', async () => {
    answerReply(failed, sent);
    await open();
    type('Here it is');
    attach(pdf('act.pdf'));

    await send(1);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Not delivered');
    expect(alert).toHaveTextContent('Brevo refused the email (HTTP 400), so it was not sent.');
    expect(screen.queryByRole('button', { name: SEND_AGAIN })).toBeNull();
    expect(box()).toHaveValue('Here it is');
    expect(screen.getByText('act.pdf')).toBeInTheDocument();
    expect(screen.queryByText('Message sent')).toBeNull();

    await send(2);
    expect(replies()[1].key).not.toBe(replies()[0].key);
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  });

  it('after no answer it does not say sent, does not retry by itself, and repeats the same key', async () => {
    answerReply(noAnswer, sent);
    await open();
    type('Here it is');
    attach(pdf('act.pdf'));
    const reads = threadReads(5);

    await send(1);

    expect(await screen.findByRole('alert')).toHaveTextContent(UNKNOWN);
    await waitFor(() => expect(threadReads(5)).toBeGreaterThan(reads));
    expect(replies()).toHaveLength(1);
    expect(box()).toHaveValue('Here it is');
    expect(screen.getByText('act.pdf')).toBeInTheDocument();

    await send(2);
    expect(replies()[1]).toEqual(replies()[0]);
  });

  it.each([
    ['a 500', () => refusal(500, { message: 'The request failed' })],
    ['a gateway timeout page', () => refusal(504, '<html></html>')],
  ])('treats %s as not known, with the same key', async (_, unknown) => {
    answerReply(unknown, sent);
    await open();
    type('Here it is');
    await send(1);
    expect(await screen.findByRole('alert')).toHaveTextContent(UNKNOWN);
    await send(2);
    expect(replies()[1].key).toBe(replies()[0].key);
  });

  it('shows the reason the server refused a reply, and reloads the thread', async () => {
    answerReply(() => refusal(400, { errors: ['File type not allowed. Allowed types: pdf'] }));
    await open();
    type('Here it is');
    const reads = threadReads(5);
    await send(1);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Failed to send message');
    expect(alert).toHaveTextContent('File type not allowed. Allowed types: pdf');
    expect(box()).toHaveValue('Here it is');
    await waitFor(() => expect(threadReads(5)).toBeGreaterThan(reads));
  });

  it.each([
    ['the text', () => type('Here it is, fixed')],
    ['the files', () => attach(pdf('act.pdf'))],
  ])('makes a new key when %s changed after no answer', async (_, change) => {
    answerReply(noAnswer);
    await open();
    type('Here it is');
    await send(1);
    change();
    await send(2);
    expect(replies()[1].key).not.toBe(replies()[0].key);
  });

  it('keeps the key while the reply may still be on its way', async () => {
    answerReply(noAnswer, () => reply('pending', 'This reply may still be on its way.'), sent);
    await open();
    type('Here it is');
    await send(1);
    await send(2);
    const alert = await screen.findByRole('alert');
    await waitFor(() => expect(alert).toHaveTextContent('This reply may still be on its way.'));
    expect(alert).toHaveTextContent('Not confirmed yet');
    expect(box()).toHaveValue('Here it is');
    await send(3);
    expect(new Set(replies().map((r) => r.key)).size).toBe(1);
  });
});

const NEW_EMAIL = 'Send now sends a NEW email.';
const MAY_HAVE_ARRIVED = 'The earlier reply may have arrived. Check the conversation first.';
const removeFile = (name) => fireEvent.click(
  within(screen.getByText(name).closest('.ant-tag')).getByRole('img', { name: /close/i }),
);

describe('a reply whose outcome is not known', () => {
  const unanswered = async () => {
    await open();
    type('Here it is');
    attach(pdf('act.pdf'));
    await send(1);
  };

  it.each([
    ['a letter typed and deleted', () => { type('Here it is!'); type('Here it is'); }],
    ['a file added and removed', () => { attach(pdf('extra.pdf')); removeFile('extra.pdf'); }],
    ['a line break the server drops', () => type('Here it is\n')],
  ])('keeps its key after %s', async (_, change) => {
    answerReply(noAnswer, sent);
    await unanswered();
    change();
    await send(2);
    expect(replies()[1].key).toBe(replies()[0].key);
  });

  it('gets a new key for a file chosen anew, even under the same name', async () => {
    answerReply(noAnswer, sent);
    await unanswered();
    removeFile('act.pdf');
    attach(pdf('act.pdf'));
    await send(2);
    expect(replies()[1].key).not.toBe(replies()[0].key);
  });

  it('keeps its key when the draft is emptied and written again', async () => {
    answerReply(noAnswer, sent);
    await open();
    type('Here it is');
    await send(1);
    type('');
    type('Here it is');
    await send(2);
    expect(replies()[1].key).toBe(replies()[0].key);
  });

  it('says that another draft goes out as a new email, and takes that back with the change', async () => {
    answerReply(noAnswer);
    await unanswered();
    expect(screen.getByRole('alert')).toHaveTextContent(UNKNOWN);

    type('Something else');
    let alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent(NEW_EMAIL);
    expect(alert).toHaveTextContent(MAY_HAVE_ARRIVED);
    expect(alert).not.toHaveTextContent('will not send it twice');

    type('Here it is');
    alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent(UNKNOWN);
    expect(alert).not.toHaveTextContent(NEW_EMAIL);

    type('');
    removeFile('act.pdf');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('offers the same way out when the reply stays on its way', async () => {
    answerReply(() => reply('pending', 'This reply may still be on its way.'));
    await unanswered();
    expect(await screen.findByRole('alert')).toHaveTextContent('This reply may still be on its way.');
    type('Something else');
    expect(screen.getByRole('alert')).toHaveTextContent(NEW_EMAIL);
    expect(screen.getByRole('alert')).not.toHaveTextContent('This reply may still be on its way.');
  });

  it.each([429, 403])('is still not known after a %i turns the next try down', async (status) => {
    answerReply(noAnswer, () => refusal(status, { message: 'Slow down' }), sent);
    await unanswered();
    await send(2);
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Slow down'));
    expect(screen.getByRole('alert')).toHaveTextContent(UNKNOWN);
    await send(3);
    expect(replies()[2].key).toBe(replies()[0].key);
  });

  it('shows why another draft was turned down, beside the warning', async () => {
    answerReply(noAnswer, () => refusal(429, { message: 'Slow down' }));
    await unanswered();
    type('Something else');
    await send(2);
    await waitFor(() => expect(screen.getAllByRole('alert')).toHaveLength(2));
    const [refused, warning] = screen.getAllByRole('alert');
    expect(refused).toHaveTextContent('Failed to send message');
    expect(refused).toHaveTextContent('Slow down');
    expect(warning).toHaveTextContent(NEW_EMAIL);
  });

  it('is not forgotten when another draft fails, and each keeps what was said about it', async () => {
    answerReply(noAnswer, () => reply('failed', 'Refused.'), sent);
    await unanswered();
    type('Something else');
    await send(2);
    expect(await screen.findByText('Refused.')).toBeInTheDocument();
    type('Here it is');
    expect(screen.getByRole('alert')).toHaveTextContent(UNKNOWN);
    expect(screen.queryByText('Refused.')).toBeNull();
    type('Something else');
    expect(screen.getByText('Refused.')).toBeInTheDocument();
    expect(screen.queryByText(UNKNOWN)).toBeNull();
    type('Here it is');
    await send(3);
    expect(replies()[2].key).toBe(replies()[0].key);
  });
});

describe('sending again on purpose, after checking', () => {
  const MAYBE = 'Brevo gave no answer, so the email may or may not have been sent.';
  const pending = () => reply('pending', MAYBE);
  const againButton = () => screen.getByRole('button', { name: SEND_AGAIN });
  const confirm = async (name) => fireEvent.click(
    within(await screen.findByRole('tooltip')).getByRole('button', { name }),
  );
  const unconfirmed = async () => {
    await open();
    type('Here it is');
    attach(pdf('act.pdf'));
    await send(1);
    expect(await screen.findByRole('alert')).toHaveTextContent('Not confirmed yet');
    expect(screen.getByRole('alert')).toHaveTextContent(MAYBE);
  };

  it('asks first, then sends the same text and files under a new key', async () => {
    answerReply(pending, sent);
    await unconfirmed();

    fireEvent.click(againButton());
    expect(await screen.findByText(MAY_HAVE_ARRIVED)).toBeInTheDocument();
    expect(replies()).toHaveLength(1);
    await confirm(SEND_AGAIN);

    await waitFor(() => expect(replies()).toHaveLength(2));
    const [first, second] = replies();
    expect(second).toEqual({ ...first, key: expect.stringMatching(UUID) });
    expect(second.key).not.toBe(first.key);
    await waitFor(() => expect(box()).toHaveValue(''));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('sends nothing when the question is cancelled, and Send alone still repeats the key', async () => {
    answerReply(pending);
    await unconfirmed();
    fireEvent.click(againButton());
    await confirm('Cancel');
    expect(replies()).toHaveLength(1);

    await send(2);
    expect(replies()[1].key).toBe(replies()[0].key);
  });

  it('is offered for the second email too when that one is not confirmed either', async () => {
    answerReply(pending);
    await unconfirmed();
    fireEvent.click(againButton());
    await confirm(SEND_AGAIN);
    await waitFor(() => expect(replies()).toHaveLength(2));
    await waitFor(() => expect(againButton()).toBeInTheDocument());
    await send(3);
    expect(replies()[2].key).toBe(replies()[1].key);
  });

  it('is not offered while the page itself got no answer: there Send finds out', async () => {
    answerReply(noAnswer);
    await open();
    type('Here it is');
    await send(1);
    expect(await screen.findByRole('alert')).toHaveTextContent(UNKNOWN);
    expect(screen.queryByRole('button', { name: SEND_AGAIN })).toBeNull();
  });
});

describe('a reply too large for the server', () => {
  it.each([
    ['with the limit published', { MAX_CONTENT_LENGTH: 1024 * 1024 }, 'Up to 10 files, 1 MB in total'],
    ['without it', {}, 'Up to 10 files'],
  ])('says the file limit %s', async (_, published, limit) => {
    settings = published;
    answerReply(() => refusal(413, '<html>413 Request Entity Too Large</html>'));
    await open();
    type('Here it is');
    await send(1);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Failed to send message');
    expect(alert).toHaveTextContent(limit);
    expect(alert).not.toHaveTextContent('413');
  });
});

describe('after a sent reply', () => {
  const reads = () => api.post.mock.calls.filter(([url]) => url === `${CONVERSATIONS}/5/read`).length;

  it('marks the conversation read, as clicking it again does', async () => {
    await open();
    await waitFor(() => expect(reads()).toBe(1));

    // An email arriving in the open conversation is not yet seen by anyone.
    const loaded = threadReads(5);
    client.invalidateQueries({ queryKey: ['support-email-thread'] });
    await waitFor(() => expect(threadReads(5)).toBeGreaterThan(loaded));
    expect(reads()).toBe(1);

    type('Here it is');
    await send(1);
    await waitFor(() => expect(reads()).toBe(2));

    fireEvent.click(screen.getByText('Dilnoza K.', { selector: '.ant-list-item-meta-title span' }));
    await waitFor(() => expect(reads()).toBe(3));
  });

  it('leaves it unread after a failed one', async () => {
    answerReply(() => reply('failed', 'Refused.'));
    await open();
    type('Here it is');
    await send(1);
    await screen.findByText('Refused.');
    expect(reads()).toBe(1);
  });

  it('names the address when its box is not on screen', async () => {
    let finish;
    answerReply(() => new Promise((resolve) => { finish = () => resolve(sent()); }));
    await open();
    type('For Dilnoza');
    fireEvent.click(sendButton());
    await waitFor(() => expect(replies()).toHaveLength(1));
    await select('Akmal');
    finish();
    expect(await screen.findByText('dilnoza@firm.uz: Message sent')).toBeInTheDocument();
    await waitFor(() => expect(reads()).toBe(2));
  });
});

describe('who the reply goes to', () => {
  it('says so only when it is not the sender', async () => {
    targets[6] = replyTarget({ message_id: 61, to: 'office@firm.uz' });
    await open();
    expect(screen.queryByText(/Reply goes to/)).toBeNull();
    await select('Akmal');
    expect(await screen.findByText('Reply goes to office@firm.uz')).toBeInTheDocument();
  });

  it('ignores letter case', async () => {
    targets[5] = replyTarget({ to: 'Dilnoza@Firm.uz' });
    await open();
    expect(screen.queryByText(/Reply goes to/)).toBeNull();
  });

  it('keeps answering the email that was there when writing began', async () => {
    answerReply(noAnswer, noAnswer, sent);
    await open();
    type('About the first');
    await send(1);

    targets[5] = replyTarget({ message_id: 33, to: 'other@firm.uz' });
    const reads = threadReads(5);
    client.invalidateQueries({ queryKey: ['support-email-thread'] });
    await waitFor(() => expect(threadReads(5)).toBeGreaterThan(reads));
    await waitFor(() => expect(client.isFetching()).toBe(0));

    expect(screen.queryByText(/Reply goes to/)).toBeNull();
    await send(2);
    expect(replies()[1]).toMatchObject({ target: '31', key: replies()[0].key });

    // Emptying the draft lets go of the old email.
    type('');
    expect(screen.getByText('Reply goes to other@firm.uz')).toBeInTheDocument();
    type('About the second');
    await send(3);
    expect(replies()[2].target).toBe('33');
    expect(replies()[2].key).not.toBe(replies()[0].key);
  });

  it('has no box for a sender without an address', async () => {
    delete targets[5];
    await open();
    expect(await screen.findByText('This sender has no address to reply to')).toBeInTheDocument();
    expect(screen.queryByPlaceholderText(BOX)).toBeNull();
    expect(screen.queryByRole('button', { name: /Send$/ })).toBeNull();
  });
});

describe('drafts of different people', () => {
  it('never show up under each other, and are still there on return', async () => {
    await open();
    type('For Dilnoza only');
    attach(pdf('dilnoza.pdf'));
    await select('Akmal');
    await waitFor(() => expect(box()).toHaveValue(''));
    expect(screen.queryByText('dilnoza.pdf', { ignore: '[hidden] *' })).toBeNull();

    type('For Akmal');
    await send(1);
    expect(replies()[0]).toMatchObject({ url: replyUrl(6), content: 'For Akmal', target: '61', files: [] });

    await select('Dilnoza K.');
    expect(box()).toHaveValue('For Dilnoza only');
    expect(screen.getByText('dilnoza.pdf')).toBeVisible();
    await send(2);
    expect(replies()[1]).toMatchObject({ url: replyUrl(5), content: 'For Dilnoza only', files: ['dilnoza.pdf'] });
  });

  it('names the person when their reply fails after the admin moved on', async () => {
    let fail;
    answerReply(() => new Promise((_, reject) => { fail = () => noAnswer().catch(reject); }));
    await open();
    type('For Dilnoza');
    fireEvent.click(sendButton());
    await waitFor(() => expect(replies()).toHaveLength(1));
    await select('Akmal');
    fail();
    expect(await screen.findByText(`dilnoza@firm.uz: ${UNKNOWN}`, { exact: false })).toBeInTheDocument();
    await select('Dilnoza K.');
    expect(box()).toHaveValue('For Dilnoza');
    expect(shown(screen.getAllByRole('alert', { hidden: true }))).toHaveTextContent(UNKNOWN);
  });
});

describe('a reply that fails after the admin left the page', () => {
  it('is still announced', async () => {
    let fail;
    answerReply(() => new Promise((_, reject) => { fail = () => noAnswer().catch(reject); }));
    const { unmount } = renderInbox();
    await select('Dilnoza K.');
    type('For Dilnoza');
    fireEvent.click(sendButton());
    await waitFor(() => expect(replies()).toHaveLength(1));
    unmount();
    fail();
    expect(await screen.findByText(`dilnoza@firm.uz: ${UNKNOWN}`, { exact: false })).toBeInTheDocument();
  });
});

describe('what the server limits', () => {
  it.each([
    ['the defaults', {}, '.png,.jpg,.jpeg,.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx'],
    ['the setting', { SUPPORT_EMAIL_ATTACHMENT_EXTENSIONS: ['pdf', 'xlsx'] }, '.pdf,.xlsx'],
  ])('offers the file types of %s', async (_, published, accept) => {
    settings = published;
    await open();
    await waitFor(() => expect(fileInput()).toHaveAttribute('accept', accept));
    expect(fileInput()).toHaveAttribute('multiple');
  });

  it('does not send more than 10 files', async () => {
    await open();
    attach(...Array.from({ length: 11 }, (_, i) => pdf(`f${i}.pdf`)));
    expect(screen.getByText('Up to 10 files').closest('.ant-typography')).toHaveClass('ant-typography-danger');
    expect(sendButton()).toBeDisabled();
  });

  it('does not send files over the upload limit', async () => {
    settings = { MAX_CONTENT_LENGTH: 1024 * 1024 };
    await open();
    const hint = await screen.findByText('Up to 10 files, 1 MB in total');
    attach(pdf('a.pdf', 600 * 1024), pdf('b.pdf', 600 * 1024));
    expect(hint.closest('.ant-typography')).toHaveClass('ant-typography-danger');
    expect(sendButton()).toBeDisabled();
  });

  it('counts the characters and does not send more than 20,000', async () => {
    await open();
    type('x'.repeat(20001));
    expect(box()).toHaveValue('x'.repeat(20001));
    expect(sendButton()).toBeDisabled();
    type('x'.repeat(20000));
    expect(sendButton()).toBeEnabled();
  });
});
