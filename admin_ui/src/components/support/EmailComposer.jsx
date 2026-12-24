import React, { useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Alert, Button, Input, Popconfirm, Space, Tag, Typography, message as antdMessage } from 'antd';
import { PaperClipOutlined, SendOutlined } from '@ant-design/icons';

import adminService from '../../services/adminService';
import { useClientSetting } from '../../hooks/useClientSettings';
import { extractApiErrorMessages } from '../../utils/apiError';
import randomUuid from '../../utils/randomUuid';
import useWhenAway from '../../hooks/useWhenAway';
import { formatSize } from './SupportAttachment';

const { TextArea } = Input;
const { Text } = Typography;

// The server's limits (email_inbox/reply_builder.py), shown before it has to refuse.
const MAX_REPLY_CHARS = 20000;
const MAX_REPLY_FILES = 10;
// The SUPPORT_EMAIL_ATTACHMENT_EXTENSIONS default (shared/settings/defs/security.py): the picker's guide until
// GET /admin/settings/client answers.
const DEFAULT_EXTENSIONS = ['png', 'jpg', 'jpeg', 'pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx'];

// The text as the server sends it (clean_reply_text).
const cleanText = (text) => text.replace(/\r\n?/g, '\n').trim();

/** Is this draft the reply that `attempt` was? Then it may go out again under the same key, and no other may. */
const isSameReply = (attempt, { content, files, replyToMessageId }) => attempt.content === cleanText(content)
  && attempt.replyToMessageId === replyToMessageId
  && attempt.files.length === files.length
  && attempt.files.every((file, index) => file === files.at(index));

/**
 * The reply box of one email conversation. It stays mounted, hidden, while the admin is elsewhere, so that a draft, a
 * send in progress and its outcome stay with the person they belong to.
 *
 * `replyTarget` is the thread's `reply_target`: null when the sender has no address, undefined while the thread is not
 * on screen. A draft holds on to the one it was started with.
 *
 * `reply_key` names one reply: the server answers a key it knows with the saved reply and sends nothing. So the last
 * reply whose outcome is unknown (`unresolved`) keeps its key: a draft equal to it is sent under that key, whatever was
 * typed in between, and any other draft under a new one. When the server itself cannot tell, that key brings nothing
 * new, so "Send as a new email" sends the same draft as another email, after a question.
 */
const EmailComposer = ({ conversationId, senderAddress, replyTarget, visible, onSent }) => {
  const { t } = useTranslation('common');
  const queryClient = useQueryClient();
  const [text, setText] = useState('');
  const [files, setFiles] = useState([]);
  const [heldTarget, setHeldTarget] = useState(null);
  // What was said about the last reply whose outcome is known. `unresolved` carries its own `problem`.
  const [problem, setProblem] = useState(null);
  const [unresolved, setUnresolved] = useState(null);
  const inFlight = useRef(false);
  const fileInput = useRef();
  const extensions = useClientSetting('SUPPORT_EMAIL_ATTACHMENT_EXTENSIONS', DEFAULT_EXTENSIONS);
  const maxBytes = useClientSetting('MAX_CONTENT_LENGTH');
  const target = heldTarget || replyTarget;
  const whenAway = useWhenAway(visible);
  const isEmpty = !text && !files.length;
  const draft = { content: text, files, replyToMessageId: target?.message_id };
  const isUnresolved = Boolean(unresolved) && !isEmpty && isSameReply(unresolved, draft);
  const isAnotherReply = Boolean(unresolved) && !isEmpty && !isUnresolved;
  const limitText = maxBytes
    ? t('ui.support.reply_file_limit', {
      defaultValue: 'Up to {{files}} files, {{size}} in total',
      files: MAX_REPLY_FILES,
      size: formatSize(maxBytes),
    })
    : t('ui.support.reply_file_limit_count', { defaultValue: 'Up to {{files}} files', files: MAX_REPLY_FILES });
  const unknownTitle = t('ui.support.reply_unknown', { defaultValue: 'It is not known whether the reply was sent.' });

  const change = (nextText, nextFiles) => {
    setText(nextText);
    setFiles(nextFiles);
    const emptied = !nextText && !nextFiles.length;
    setHeldTarget(emptied ? null : target);
    if (emptied) setProblem(null);
  };

  const announce = (to, found) => {
    const away = whenAway(to, `${found.title} ${found.detail || ''}`);
    if (away) antdMessage.error(away, 10);
  };

  // `reply` is what was sent; it may or may not have arrived.
  const reportUnknown = (to, reply, found) => {
    setUnresolved({ ...reply, content: cleanText(reply.content), problem: found });
    announce(to, found);
  };
  const reportFailure = (to, found) => {
    setProblem(found);
    announce(to, found);
  };
  const forgetKey = (reply) => setUnresolved((kept) => (kept?.replyKey === reply.replyKey ? null : kept));

  const { mutate, isPending } = useMutation({
    mutationFn: ({ reply }) => adminService.replyEmail(conversationId, reply),
    // A second try must be the admin's own, and one made offline must not leave later by itself.
    retry: false,
    networkMode: 'always',
    onSuccess: ({ data }, { to, reply }) => {
      const { message: saved, delivery } = data;
      if (delivery.success) {
        setUnresolved(null);
        change('', []);
        const sent = t('ui.support.sent', { defaultValue: 'Message sent' });
        antdMessage.success(whenAway(to, sent) || sent);
        onSent();
      } else if (saved.delivery_status === 'pending') {
        reportUnknown(to, reply, {
          type: 'warning',
          title: t('ui.support.delivery_pending', { defaultValue: 'Not confirmed yet' }),
          detail: delivery.error,
          canSendAgain: true,
        });
      } else {
        forgetKey(reply);
        reportFailure(to, {
          type: 'error',
          title: t('ui.support.delivery_failed', { defaultValue: 'Not delivered' }),
          detail: delivery.error,
        });
      }
    },
    onError: (error, { to, reply }) => {
      const status = error?.response?.status;
      // A 4xx is the server turning the request down. Anything else leaves open whether the reply went.
      if (status >= 400 && status < 500) {
        const detail = status === 413 ? limitText : extractApiErrorMessages(error)[0];
        // Turning down a second try says nothing about the first.
        if (unresolved?.replyKey === reply.replyKey) {
          reportUnknown(to, reply, { type: 'warning', title: unknownTitle, detail });
        } else {
          reportFailure(to, {
            type: 'error', title: t('ui.support.send_failed', { defaultValue: 'Failed to send message' }), detail,
          });
        }
        return;
      }
      reportUnknown(to, reply, {
        type: 'warning',
        title: unknownTitle,
        detail: t('ui.support.reply_unknown_hint', {
          defaultValue: 'Check the conversation. Pressing Send again without changing the text or the files will not send it twice.',
        }),
      });
    },
    onSettled: () => {
      inFlight.current = false;
      queryClient.invalidateQueries({ queryKey: ['support-email-thread', conversationId] });
      queryClient.invalidateQueries({ queryKey: ['support-email-conversations'] });
    },
  });

  if (!target) {
    return replyTarget === null ? (
      <Text type="secondary">
        {t('ui.support.no_reply_address', { defaultValue: 'This sender has no address to reply to' })}
      </Text>
    ) : null;
  }

  const tooManyFiles = files.length > MAX_REPLY_FILES;
  const tooLarge = files.reduce((total, file) => total + file.size, 0) > (maxBytes || Infinity);
  const canSend = Boolean(text.trim() || files.length)
    && text.length <= MAX_REPLY_CHARS && !tooManyFiles && !tooLarge;

  const sendUnder = (replyKey) => {
    // The ref, not `isPending`: a second click can come before the page has rendered the first one.
    if (inFlight.current) return;
    inFlight.current = true;
    setProblem(null);
    mutate({ to: target.to, reply: { ...draft, replyKey } });
  };
  const send = () => sendUnder(isUnresolved ? unresolved.replyKey : randomUuid());
  const sendAgain = () => {
    setUnresolved(null);
    sendUnder(randomUuid());
  };

  const addFiles = (event) => {
    const chosen = Array.from(event.target.files || []);
    // Emptied, so that a removed file can be chosen again.
    event.target.value = '';
    if (chosen.length) change(text, [...files, ...chosen]);
  };

  // What was said about one reply is not said above another.
  const shownProblem = isUnresolved ? unresolved.problem : problem;
  const againLabel = t('ui.support.reply_send_again', { defaultValue: 'Send as a new email' });
  const newEmailHint = t('ui.support.reply_new_email_hint', {
    defaultValue: 'The earlier reply may have arrived. Check the conversation first.',
  });
  const attachLabel = t('ui.support.attach', { defaultValue: 'Attach a file' });

  return (
    <Space direction="vertical" style={{ width: '100%', marginTop: 12 }}>
      {target.to.toLowerCase() !== senderAddress?.toLowerCase() && (
        <Text type="warning" style={{ overflowWrap: 'anywhere' }}>
          {t('ui.support.reply_goes_to', { defaultValue: 'Reply goes to {{email}}', email: target.to })}
        </Text>
      )}
      {shownProblem && !isPending && (
        <Alert
          showIcon
          type={shownProblem.type}
          message={shownProblem.title}
          description={shownProblem.detail}
          action={shownProblem.canSendAgain && (
            <Popconfirm
              title={newEmailHint}
              okText={againLabel}
              cancelText={t('ui.common.cancel', { defaultValue: 'Cancel' })}
              onConfirm={sendAgain}
            >
              <Button size="small">{againLabel}</Button>
            </Popconfirm>
          )}
        />
      )}
      {isAnotherReply && (
        <Alert
          showIcon
          type="warning"
          message={t('ui.support.reply_new_email', { defaultValue: 'Send now sends a NEW email.' })}
          description={newEmailHint}
        />
      )}
      <TextArea
        placeholder={t('ui.support.reply_placeholder', { defaultValue: 'Write a reply…' })}
        value={text}
        onChange={(event) => change(event.target.value, files)}
        disabled={isPending}
        // Counted, not cut: `maxLength` would drop the end of a long pasted text without a word.
        count={{ show: true, max: MAX_REPLY_CHARS }}
        autoSize={{ minRows: 3, maxRows: 10 }}
      />
      {files.length > 0 && (
        <div>
          {files.map((file, index) => (
            <Tag
              // eslint-disable-next-line react/no-array-index-key
              key={`${index}-${file.name}`}
              closable={!isPending}
              onClose={(event) => {
                event.preventDefault();
                change(text, files.filter((_, other) => other !== index));
              }}
            >
              {file.name}
            </Tag>
          ))}
        </div>
      )}
      <Space wrap>
        <Button icon={<PaperClipOutlined />} disabled={isPending} onClick={() => fileInput.current?.click()}>
          {attachLabel}
        </Button>
        <Button type="primary" icon={<SendOutlined />} loading={isPending} disabled={!canSend || isPending} onClick={send}>
          {t('ui.support.send', { defaultValue: 'Send' })}
        </Button>
        <Text type={tooManyFiles || tooLarge ? 'danger' : 'secondary'} style={{ fontSize: 12 }}>
          {limitText}
        </Text>
      </Space>
      <input
        ref={fileInput}
        data-testid="email-file-input"
        type="file"
        multiple
        accept={extensions.map((extension) => `.${extension}`).join(',')}
        style={{ display: 'none' }}
        onChange={addFiles}
      />
    </Space>
  );
};

export default EmailComposer;
