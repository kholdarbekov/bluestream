/** What the email admin API answers, in the shapes of business_app/serializers/email_inbox_serializers.py. */
export const CONVERSATIONS = '/admin/support/email/conversations';
export const messagesUrl = (id) => `${CONVERSATIONS}/${id}/messages`;
export const replyUrl = (id) => `${CONVERSATIONS}/${id}/reply`;
export const attachmentUrl = (id) => `/admin/support/email/attachments/${id}`;

export const conversation = (extra = {}) => ({
  id: 5,
  sender_address: 'dilnoza@firm.uz',
  name: 'Dilnoza K.',
  is_spam: false,
  sender_verified: true,
  customer: { id: 9, name: 'Dilnoza K.' },
  last_message_at: '2026-06-24T10:00:00+00:00',
  last_message_preview: 'Hello, could you send',
  last_message_subject: 'Contract question',
  last_message_direction: 'inbound',
  unread_count: 1,
  ...extra,
});

export const email = (extra = {}) => ({
  id: 31,
  direction: 'inbound',
  created_at: '2026-06-24T10:00:00+00:00',
  subject: 'Contract question',
  content: 'Hello, could you send the act?',
  quoted_text: null,
  mailbox: 'info@aqua.uz',
  from_address: 'dilnoza@firm.uz',
  reply_to_address: null,
  to_address: null,
  cc: null,
  sender_verified: true,
  content_note: null,
  delivery_status: null,
  delivery_error: null,
  sender_admin_id: null,
  attachments: [],
  ...extra,
});

export const attachment = (extra = {}) => ({
  id: 71, file_name: 'act.pdf', mime_type: 'application/pdf', size: 2048, is_stored: true, opens_inline: false, ...extra,
});

export const replyTarget = (extra = {}) => ({
  message_id: 31, to: 'dilnoza@firm.uz', from: 'info@aqua.uz', ...extra,
});

export const answer = (data) => Promise.resolve({ data: { success: true, data } });
