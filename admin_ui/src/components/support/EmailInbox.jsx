import React, { useEffect, useState } from 'react';
import { useQuery, useMutation, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Button, Checkbox, Col, Empty, Popconfirm, Row, Tag, Typography } from 'antd';
import { MailOutlined } from '@ant-design/icons';

import adminService from '../../services/adminService';
import ConversationSidebar, { CONVERSATIONS_PER_PAGE } from './ConversationSidebar';
import EmailBubble from './EmailBubble';
import EmailComposer from './EmailComposer';
import MessageThread from './MessageThread';
import ThreadScroll from './ThreadScroll';
import senderLabel from './senderLabel';
import { usePollInterval } from '../../hooks/useAdminUiSettings';
import useThreadPages from '../../hooks/useThreadPages';
import useSilentWhileHidden from '../../hooks/useSilentWhileHidden';

const { Text } = Typography;

const MESSAGES_PER_PAGE = 50;

const SpamButton = ({ isSpam, loading, onChange }) => {
  const { t } = useTranslation('common');

  if (isSpam) {
    return (
      <Button size="small" loading={loading} onClick={() => onChange(false)}>
        {t('ui.support.not_spam', { defaultValue: 'Not spam' })}
      </Button>
    );
  }
  const markLabel = t('ui.support.mark_spam', { defaultValue: 'Mark as spam' });
  return (
    <Popconfirm
      title={t('ui.support.mark_spam_confirm', {
        defaultValue: 'Hide this sender as spam? Later emails from them stay hidden too.',
      })}
      okText={markLabel}
      cancelText={t('ui.common.cancel', { defaultValue: 'Cancel' })}
      onConfirm={() => onChange(true)}
    >
      <Button size="small" loading={loading}>{markLabel}</Button>
    </Popconfirm>
  );
};

const EmailHeader = ({ conversation, mailbox, spamButton }) => {
  const { t } = useTranslation('common');
  const { customer } = conversation;
  const sender = senderLabel(conversation.sender_address, t);

  return (
    <div style={{ marginBottom: 8, overflowWrap: 'anywhere' }}>
      <div style={{ fontWeight: 600 }}>
        <MailOutlined /> <span>{mailbox ? `${sender} → ${mailbox}` : sender}</span>
      </div>
      {customer && (
        <div>
          <Text type="secondary">
            {t('ui.support.matches_customer', { defaultValue: 'Matches customer: {{name}}', name: customer.name })}
          </Text>
        </div>
      )}
      {!customer && !conversation.sender_verified && (
        <Tag color="orange">{t('ui.support.sender_not_verified', { defaultValue: 'Sender not verified' })}</Tag>
      )}
      {conversation.last_message_subject && <div>{conversation.last_message_subject}</div>}
      <div style={{ textAlign: 'right' }}>{spamButton}</div>
    </div>
  );
};

/** The Email tab. `isActive` is false while the other tab is on screen: then nothing here counts as seen. */
const EmailInbox = ({ isActive, onUnread }) => {
  const { t } = useTranslation('common');
  const queryClient = useQueryClient();

  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [activeId, setActiveId] = useState(null);
  const [showSpam, setShowSpam] = useState(false);
  // Every conversation opened so far: each keeps its own reply box, and with it its draft.
  const [openedIds, setOpenedIds] = useState([]);
  const media = useSilentWhileHidden(isActive);

  const inboxPollMs = usePollInterval('ADMIN_SUPPORT_INBOX_POLL_SECONDS');
  const threadPollMs = usePollInterval('ADMIN_SUPPORT_THREAD_POLL_SECONDS');

  const { data: convData, isLoading: convLoading, isFetching: convFetching } = useQuery({
    queryKey: ['support-email-conversations', search, page, showSpam],
    queryFn: () => adminService.getEmailConversations({
      search: search || undefined, page, per_page: CONVERSATIONS_PER_PAGE, spam: showSpam || undefined,
    }),
    refetchInterval: inboxPollMs,
    placeholderData: keepPreviousData,
  });
  const conversations = convData?.data?.items || [];
  const totalUnread = convData?.data?.total_unread;
  useEffect(() => onUnread(totalUnread), [onUnread, totalUnread]);
  // Marking or unmarking spam can empty the last page, which would then have no pager to leave it by.
  const total = convData?.data?.total || 0;
  // Not while it is being read: what is shown until then may be older than the page's new conversations.
  const pageIsGone = page > 1 && !convFetching && convData?.data?.items?.length === 0;
  useEffect(() => {
    if (pageIsGone) setPage(Math.max(1, Math.ceil(total / CONVERSATIONS_PER_PAGE)));
  }, [pageIsGone, total]);

  const { thread, messages, hasEarlier, loadEarlier, loadingEarlier } = useThreadPages({
    queryKey: 'support-email-thread',
    activeId,
    fetchPage: (id, threadPage) => adminService.getEmailThread(id, { page: threadPage, per_page: MESSAGES_PER_PAGE }),
    pollMs: threadPollMs,
    enabled: isActive,
  });
  const activeConv = thread?.conversation || conversations.find((c) => c.id === activeId);
  const mailbox = [...messages].reverse().find((m) => m.direction === 'inbound')?.mailbox;

  const markReadMutation = useMutation({
    mutationFn: (id) => adminService.markEmailRead(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['support-email-conversations'] }),
  });
  useEffect(() => {
    if (isActive && activeId) markReadMutation.mutate(activeId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId, isActive]);
  // Not when an email arrives in the open conversation: nobody may be sitting there. A click on it says somebody is.
  const select = (id) => {
    if (id === activeId) markReadMutation.mutate(id);
    setActiveId(id);
    setOpenedIds((ids) => (ids.includes(id) ? ids : [...ids, id]));
  };

  const spamMutation = useMutation({
    mutationFn: ({ id, isSpam }) => adminService.setEmailSpam(id, isSpam),
    // The conversation has left the list on screen. A failure is announced by the API client.
    onSuccess: (_, { id }) => {
      setActiveId((current) => (current === id ? null : current));
      queryClient.removeQueries({ queryKey: ['support-email-thread', id] });
      queryClient.invalidateQueries({ queryKey: ['support-email-conversations'] });
    },
  });

  return (
    <Row gutter={16} {...media}>
      <Col xs={24} md={9}>
        <ConversationSidebar
          searchPlaceholder={t('ui.support.email_search_placeholder', 'Search by email, name or subject')}
          onSearch={(query) => { setSearch(query); setPage(1); }}
          loading={convLoading}
          conversations={conversations}
          activeId={activeId}
          onSelect={select}
          page={page}
          total={total}
          onPageChange={setPage}
        />
        <Checkbox
          style={{ marginTop: 12 }}
          checked={showSpam}
          onChange={(event) => { setShowSpam(event.target.checked); setPage(1); setActiveId(null); }}
        >
          {t('ui.support.show_spam', { defaultValue: 'Show spam' })}
        </Checkbox>
      </Col>

      <Col xs={24} md={15}>
        {!activeId ? (
          <Empty description={t('ui.support.select_conversation', 'Select a conversation to view messages')} />
        ) : (
          <div>
            {activeConv && (
              <EmailHeader
                conversation={activeConv}
                mailbox={mailbox}
                spamButton={(
                  <SpamButton
                    isSpam={activeConv.is_spam}
                    loading={spamMutation.isPending}
                    onChange={(isSpam) => spamMutation.mutate({ id: activeId, isSpam })}
                  />
                )}
              />
            )}
            <ThreadScroll hasEarlier={hasEarlier} loadingEarlier={loadingEarlier} onLoadEarlier={loadEarlier}>
              <MessageThread
                messages={messages}
                Bubble={EmailBubble}
                bubbleProps={{ senderAddress: activeConv?.sender_address }}
              />
            </ThreadScroll>
          </div>
        )}
        {openedIds.map((id) => (
          <div key={id} hidden={id !== activeId}>
            <EmailComposer
              conversationId={id}
              senderAddress={id === activeId ? activeConv?.sender_address : undefined}
              replyTarget={id === activeId && thread ? thread.reply_target ?? null : undefined}
              visible={isActive && id === activeId}
              onSent={() => markReadMutation.mutate(id)}
            />
          </div>
        ))}
      </Col>
    </Row>
  );
};

export default EmailInbox;
