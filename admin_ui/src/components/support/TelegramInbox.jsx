import React, { useState, useMemo, useEffect, useRef } from 'react';
import { useQuery, useMutation, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  Row, Col, Input, Space, Empty, Modal, Select, message, Typography,
} from 'antd';
import { MessageOutlined } from '@ant-design/icons';
import adminService from '../../services/adminService';
import { extractApiErrorMessages } from '../../utils/apiError';
import ConversationSidebar, { CONVERSATIONS_PER_PAGE } from './ConversationSidebar';
import ThreadScroll from './ThreadScroll';
import MessageThread from './MessageThread';
import SupportAttachment from './SupportAttachment';
import LocationBubble from './LocationBubble';
import SupportComposer from './SupportComposer';
import useSilentWhileHidden from '../../hooks/useSilentWhileHidden';
import { usePollInterval } from '../../hooks/useAdminUiSettings';
import useThreadPages from '../../hooks/useThreadPages';

const { TextArea } = Input;
const { Text } = Typography;

const MESSAGES_PER_PAGE = 100;

/**
 * The Telegram tab. `isActive` is false while the other tab is on screen: then nothing here counts as seen. The page
 * owns the "New message" button, so it says when the dialog is open.
 */
const TelegramInbox = ({ isActive, onUnread, newOpen, onNewClose }) => {
  const { t } = useTranslation('common');
  const queryClient = useQueryClient();

  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [activeId, setActiveId] = useState(null);
  const [newUserId, setNewUserId] = useState(null);
  const [newContent, setNewContent] = useState('');
  const [userSearch, setUserSearch] = useState('');
  // Every chat opened so far: each keeps its own reply box, and with it its draft.
  const [openedIds, setOpenedIds] = useState([]);
  const select = (id) => {
    setActiveId(id);
    setOpenedIds((ids) => (ids.includes(id) ? ids : [...ids, id]));
  };
  const media = useSilentWhileHidden(isActive);
  const userDebounce = useRef();

  const inboxPollMs = usePollInterval('ADMIN_SUPPORT_INBOX_POLL_SECONDS');
  const threadPollMs = usePollInterval('ADMIN_SUPPORT_THREAD_POLL_SECONDS');

  // Conversation list (polls every ADMIN_SUPPORT_INBOX_POLL_SECONDS)
  const { data: convData, isLoading: convLoading } = useQuery({
    queryKey: ['support-conversations', search, page],
    queryFn: () => adminService.getSupportConversations({
      search: search || undefined, page, per_page: CONVERSATIONS_PER_PAGE,
    }),
    refetchInterval: inboxPollMs,
    placeholderData: keepPreviousData,
  });
  const conversations = convData?.data?.items || [];
  const conversationsTotal = convData?.data?.total || 0;
  const totalUnread = convData?.data?.total_unread;
  useEffect(() => onUnread(totalUnread), [onUnread, totalUnread]);

  // Thread (polls every ADMIN_SUPPORT_THREAD_POLL_SECONDS while open)
  const { thread, messages, hasEarlier, loadEarlier, loadingEarlier } = useThreadPages({
    queryKey: 'support-thread',
    activeId,
    fetchPage: (id, threadPage) => adminService.getSupportThread(id, { page: threadPage, per_page: MESSAGES_PER_PAGE }),
    pollMs: threadPollMs,
    enabled: isActive,
  });
  const activeConv = thread?.conversation || conversations.find((c) => c.id === activeId);

  // Mark read when opening a conversation
  const markReadMutation = useMutation({
    mutationFn: (id) => adminService.markSupportRead(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['support-conversations'] }),
  });
  useEffect(() => {
    if (isActive && activeId) markReadMutation.mutate(activeId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId, isActive]);

  const startMutation = useMutation({
    mutationFn: ({ userId, content }) => adminService.startSupportConversation(userId, content),
    onSuccess: (resp) => {
      message.success(t('ui.support.sent', 'Message sent'));
      onNewClose();
      setNewUserId(null);
      setNewContent('');
      const newId = resp?.data?.conversation_id;
      queryClient.invalidateQueries({ queryKey: ['support-conversations'] });
      if (newId) select(newId);
    },
    onError: (error) => message.error(extractApiErrorMessages(error, t('ui.support.send_failed', 'Failed to send message'))[0]),
  });

  // User search for "new message"
  const { data: usersData, isFetching: usersFetching } = useQuery({
    queryKey: ['support-users', userSearch],
    queryFn: () => adminService.getUsers({ search: userSearch, per_page: 50 }),
    enabled: newOpen && userSearch.length >= 2,
    placeholderData: keepPreviousData,
  });
  const userOptions = useMemo(() => {
    const items = usersData?.data?.items || [];
    return items
      .filter((u) => u.telegram_id)
      .map((u) => ({ value: u.id, label: `${u.first_name || ''} ${u.last_name || ''}`.trim() + (u.phone ? ` - ${u.phone}` : '') }));
  }, [usersData]);
  const handleUserSearch = (val) => {
    if (userDebounce.current) clearTimeout(userDebounce.current);
    userDebounce.current = setTimeout(() => setUserSearch(val.trim()), 300);
  };

  const renderBody = (m) => {
    if (m.message_type === 'location') return <LocationBubble message={m} />;
    if (m.has_attachment) return <SupportAttachment message={m} />;
    // An `unsupported` message (a sticker, animation, poll, dice) has no
    // attachment and no content — without this branch it renders as an
    // empty bubble with just a timestamp, which reads as a blank message.
    if (m.message_type === 'unsupported') {
      return (
        <Text type="secondary" italic>
          {t('ui.support.unsupported_attachment', 'Unsupported attachment')}
        </Text>
      );
    }
    return null;
  };

  return (
    <div {...media}>
      <Row gutter={16}>
        <Col xs={24} md={9}>
          <ConversationSidebar
            searchPlaceholder={t('ui.support.search_placeholder', 'Search by name or phone')}
            onSearch={(query) => { setSearch(query); setPage(1); }}
            loading={convLoading}
            conversations={conversations}
            activeId={activeId}
            onSelect={select}
            page={page}
            total={conversationsTotal}
            onPageChange={setPage}
          />
        </Col>

        <Col xs={24} md={15}>
          {!activeId ? (
            <Empty description={t('ui.support.select_conversation', 'Select a conversation to view messages')} />
          ) : (
            <div>
              <div style={{ fontWeight: 600, marginBottom: 8 }}>
                <MessageOutlined /> {activeConv?.user?.name}
              </div>
              <ThreadScroll hasEarlier={hasEarlier} loadingEarlier={loadingEarlier} onLoadEarlier={loadEarlier}>
                <MessageThread messages={messages} renderBody={renderBody} />
              </ThreadScroll>
            </div>
          )}
          {openedIds.map((id) => (
            <div key={id} hidden={id !== activeId}>
              <SupportComposer
                conversationId={id}
                person={id === activeId ? activeConv?.user?.name : undefined}
                visible={isActive && id === activeId}
                onSent={() => {
                  queryClient.invalidateQueries({ queryKey: ['support-thread', id] });
                  queryClient.invalidateQueries({ queryKey: ['support-conversations'] });
                }}
              />
            </div>
          ))}
        </Col>
      </Row>

      <Modal
        title={t('ui.support.new_message', 'New message')}
        open={newOpen}
        onCancel={onNewClose}
        onOk={() => startMutation.mutate({ userId: newUserId, content: newContent.trim() })}
        okButtonProps={{ disabled: !newUserId || !newContent.trim(), loading: startMutation.isPending }}
        okText={t('ui.support.send', 'Send')}
      >
        <Space direction="vertical" style={{ width: '100%' }}>
          <Select
            showSearch
            style={{ width: '100%' }}
            placeholder={t('ui.support.select_user', 'Select a Telegram-connected user')}
            filterOption={false}
            onSearch={handleUserSearch}
            onChange={setNewUserId}
            loading={usersFetching}
            options={userOptions}
            notFoundContent={usersFetching ? '…' : (userSearch.length < 2 ? t('ui.support.search_placeholder', 'Search by name or phone') : t('ui.support.no_conversations', 'No users found'))}
          />
          <TextArea
            placeholder={t('ui.support.message_placeholder', 'Type a message…')}
            value={newContent}
            onChange={(e) => setNewContent(e.target.value)}
            maxLength={4096}
            autoSize={{ minRows: 2, maxRows: 6 }}
          />
        </Space>
      </Modal>
    </div>
  );
};

export default TelegramInbox;
