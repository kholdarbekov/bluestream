import React from 'react';
import { Badge, Input, Menu, Tooltip } from 'antd';
import { SearchOutlined } from '@ant-design/icons';

import { groupLabel } from './settingWords';

/**
 * The left column: the search box (key, label, description) and the groups, each with its count of saved overrides
 * (blue), unsaved edits (orange) and refused values (red). While searching, only the groups with a match are listed,
 * with their match count.
 */
const GroupNav = ({ groups, counts, activeGroup, onSelect, search, onSearch, t }) => {
  const searching = search.trim().length > 0;
  const items = groups
    .filter((group) => !searching || (counts[group.id]?.matches || 0) > 0)
    .map((group) => {
      const count = counts[group.id] || {};
      return {
        key: group.id,
        label: (
          <span
            data-testid={`settings-group-${group.id}`}
            style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}
          >
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{groupLabel(group, t)}</span>
            <span style={{ display: 'inline-flex', gap: 4 }}>
              {searching && (
                <Badge count={count.matches || 0} color="#8c8c8c" size="small" title={t('settings:nav.matches', 'Matches')} />
              )}
              {count.errors > 0 && (
                <Badge count={count.errors} color="#ff4d4f" size="small" title={t('settings:nav.errors', 'Refused values')} />
              )}
              {count.unsaved > 0 && (
                <Badge count={count.unsaved} color="#fa8c16" size="small" title={t('settings:nav.unsaved', 'Unsaved changes')} />
              )}
              {count.modified > 0 && (
                <Tooltip title={t('settings:nav.modified', 'Changed from the default')}>
                  <Badge count={count.modified} color="#1677ff" size="small" />
                </Tooltip>
              )}
            </span>
          </span>
        ),
      };
    });

  return (
    <div>
      <Input
        allowClear
        prefix={<SearchOutlined />}
        value={search}
        placeholder={t('settings:nav.search_placeholder', 'Search settings')}
        aria-label={t('settings:nav.search_placeholder', 'Search settings')}
        onChange={(event) => onSearch(event.target.value)}
        style={{ marginBottom: 12 }}
      />
      <Menu
        mode="inline"
        selectedKeys={searching ? [] : [activeGroup]}
        items={items}
        onClick={({ key }) => onSelect(key)}
        style={{ borderInlineEnd: 'none' }}
      />
    </div>
  );
};

export default GroupNav;
