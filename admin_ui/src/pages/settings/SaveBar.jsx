import React from 'react';
import { Button, Space, Typography } from 'antd';

const { Text } = Typography;

/** The sticky bar under the page while there are unsaved edits: their count, Discard, and Save (opens the review). */
const SaveBar = ({ count, blocked, saving, onDiscard, onSave, t }) => {
  if (!count) return null;
  return (
    <div
      data-testid="settings-save-bar"
      style={{
        position: 'sticky',
        bottom: 0,
        zIndex: 10,
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 12,
        marginTop: 16,
        padding: '12px 16px',
        background: '#fff',
        borderTop: '1px solid #f0f0f0',
        boxShadow: '0 -2px 8px rgba(0, 0, 0, 0.06)',
      }}
    >
      <div>
        <Text strong>{t('settings:save_bar.unsaved', 'Unsaved changes: {{count}}', { count })}</Text>
        {blocked && (
          <div>
            <Text type="danger">{t('settings:save_bar.fix_errors', 'Fix the highlighted values before saving.')}</Text>
          </div>
        )}
      </div>
      <Space>
        <Button onClick={onDiscard} disabled={saving}>{t('settings:save_bar.discard', 'Discard')}</Button>
        <Button type="primary" onClick={onSave} disabled={blocked} loading={saving}>
          {t('settings:save_bar.save', 'Review and save')}
        </Button>
      </Space>
    </div>
  );
};

export default SaveBar;
