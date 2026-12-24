import React, { useState } from 'react';
import { Button, Input, Pagination, Space, Spin } from 'antd';
import { useTranslation } from 'react-i18next';

import ConversationList from './ConversationList';

export const CONVERSATIONS_PER_PAGE = 50;

/** Search box, conversation list and pager: the left column of a Support Inbox tab. */
const ConversationSidebar = ({
  searchPlaceholder, onSearch, loading, conversations, activeId, onSelect, page, total, onPageChange,
}) => {
  const { t } = useTranslation('common');
  const [searchInput, setSearchInput] = useState('');
  const submitSearch = () => onSearch(searchInput.trim());

  return (
    <>
      <Space.Compact style={{ width: '100%', marginBottom: 12 }}>
        <Input
          placeholder={searchPlaceholder}
          value={searchInput}
          onChange={(e) => setSearchInput(e.target.value)}
          onPressEnter={submitSearch}
          allowClear
        />
        <Button onClick={submitSearch}>{t('ui.common.search', 'Search')}</Button>
      </Space.Compact>

      {loading ? (
        <Spin />
      ) : (
        <ConversationList conversations={conversations} activeId={activeId} onSelect={onSelect} />
      )}
      <Pagination
        style={{ marginTop: 12 }}
        size="small"
        align="center"
        current={page}
        pageSize={CONVERSATIONS_PER_PAGE}
        total={total}
        onChange={onPageChange}
        showSizeChanger={false}
        hideOnSinglePage
      />
    </>
  );
};

export default ConversationSidebar;
