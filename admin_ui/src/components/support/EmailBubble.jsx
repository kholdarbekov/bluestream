import React, { useState } from 'react';
import { Button, Tag, Typography } from 'antd';
import { useTranslation } from 'react-i18next';

import EmailAttachment from './EmailAttachment';
import MessageBubble from './MessageBubble';

const { Text } = Typography;

// `content_note` (email_inbox_serializers.py): what to say when the text shown is not the whole email.
const CONTENT_NOTES = {
  cut: ['ui.support.email_cut', 'Only the beginning of this email is shown. Ask the sender to send the rest again.'],
  cut_see_gmail: [
    'ui.support.email_cut_see_gmail', 'Only the beginning of this email is shown. Open it in Gmail to read all of it.',
  ],
  see_gmail: ['ui.support.email_see_gmail', "This email can't be shown here. Open it in Gmail."],
  ask_resend: ['ui.support.email_ask_resend', "This email can't be shown here. Ask the sender to send it again."],
};

/**
 * One email of a thread. Its text is a stranger's: React renders it as plain text, never as HTML. `senderAddress` is
 * the person of the conversation, so that a reply that went to another address says so.
 */
const EmailBubble = ({ message, senderAddress }) => {
  const { t } = useTranslation('common');
  const [showQuoted, setShowQuoted] = useState(false);
  const note = CONTENT_NOTES[message.content_note];
  const unsent = message.direction === 'outbound' && message.delivery_status !== 'sent';

  // MessageBubble tags a failed reply "Not delivered" itself; the reason and the pending state go under it.
  const status = unsent && (
    <>
      {message.delivery_status === 'pending' && (
        <Tag color="orange" style={{ marginTop: 4 }}>
          {t('ui.support.delivery_pending', { defaultValue: 'Not confirmed yet' })}
        </Tag>
      )}
      {message.delivery_error && (
        <div><Text type="secondary" style={{ fontSize: 12 }}>{message.delivery_error}</Text></div>
      )}
    </>
  );

  return (
    // `content` is rendered here, so that the quoted history and the files can follow it.
    <MessageBubble message={{ ...message, content: null }} footer={status}>
      <div style={{ overflowWrap: 'anywhere' }}>
        {/* The header speaks for the latest incoming email only; a forged one before it must not look genuine. */}
        {message.direction === 'inbound' && message.sender_verified === false && (
          <Tag color="orange">{t('ui.support.sender_not_verified', { defaultValue: 'Sender not verified' })}</Tag>
        )}
        {message.to_address && message.to_address.toLowerCase() !== senderAddress?.toLowerCase() && (
          <div>
            <Text type="warning">
              {t('ui.support.reply_to_address', { defaultValue: 'To: {{email}}', email: message.to_address })}
            </Text>
          </div>
        )}
        {message.cc && (
          <div>
            <Text type="secondary">
              {t('ui.support.cc', { defaultValue: 'Cc: {{addresses}}', addresses: message.cc })}
            </Text>
          </div>
        )}
        {message.subject && <div style={{ fontWeight: 600 }}>{message.subject}</div>}
        {note && <div><Text type="warning">{t(note[0], { defaultValue: note[1] })}</Text></div>}
        {message.content && <div>{message.content}</div>}
        {message.quoted_text && (
          <>
            <Button type="link" size="small" style={{ padding: 0 }} onClick={() => setShowQuoted((shown) => !shown)}>
              {showQuoted
                ? t('ui.support.hide_quoted', { defaultValue: 'Hide quoted text' })
                : t('ui.support.show_quoted', { defaultValue: 'Show quoted text' })}
            </Button>
            {showQuoted && <div><Text type="secondary">{message.quoted_text}</Text></div>}
          </>
        )}
        {message.attachments.map((attachment) => (
          <div key={attachment.id} style={{ marginTop: 4 }}>
            <EmailAttachment attachment={attachment} />
          </div>
        ))}
      </div>
    </MessageBubble>
  );
};

export default EmailBubble;
