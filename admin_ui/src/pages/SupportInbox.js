// admin_ui/src/pages/SupportInbox.js
import React, { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Button, Card, Tabs } from 'antd';
import { PlusOutlined } from '@ant-design/icons';
import TelegramInbox from '../components/support/TelegramInbox';
import EmailInbox from '../components/support/EmailInbox';

const SupportInbox = () => {
  const { t } = useTranslation('common');
  const [searchParams, setSearchParams] = useSearchParams();
  const activeTab = searchParams.get('tab') === 'email' ? 'email' : 'telegram';
  const [newOpen, setNewOpen] = useState(false);
  const [telegramUnread, setTelegramUnread] = useState();
  const [emailUnread, setEmailUnread] = useState();

  const setActiveTab = (key) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', key);
    setSearchParams(next);
  };
  const label = (name, unread) => (unread ? `${name} (${unread})` : name);

  return (
    <Card
      title={t('ui.support.title', 'Support Inbox')}
      extra={activeTab === 'telegram' && (
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setNewOpen(true)}>
          {t('ui.support.new_message', 'New message')}
        </Button>
      )}
    >
      {/* Both tabs are rendered from the start and stay so: each keeps its open chat and draft, and counts its own
          unread. */}
      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: 'telegram',
            label: label(t('ui.support.tab_telegram', 'Telegram'), telegramUnread),
            forceRender: true,
            children: (
              <TelegramInbox
                isActive={activeTab === 'telegram'}
                onUnread={setTelegramUnread}
                newOpen={newOpen && activeTab === 'telegram'}
                onNewClose={() => setNewOpen(false)}
              />
            ),
          },
          {
            key: 'email',
            label: label(t('ui.support.tab_email', 'Email'), emailUnread),
            forceRender: true,
            children: <EmailInbox isActive={activeTab === 'email'} onUnread={setEmailUnread} />,
          },
        ]}
      />
    </Card>
  );
};

export default SupportInbox;
