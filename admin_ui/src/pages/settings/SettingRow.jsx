import React from 'react';
import { Button, Popconfirm, Space, Tag, Tooltip, Typography } from 'antd';
import { WarningOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';

import SettingControl from './SettingControl';
import { formatValue } from './settingValues';
import { restartText, settingDescription, settingLabel, settingWarning, unitLabel } from './settingWords';

const { Text } = Typography;

/**
 * One setting: its words, its state tags (Modified / From .env / Restart / Unsaved), its default, the typed control,
 * the refusal of the last save, and the row actions (undo the unsaved edit, reset the override to the default).
 */
const SettingRow = ({
  setting,
  value,
  raw,
  onRaw,
  hasDraft,
  error,
  onChange,
  onInvalid,
  onUndo,
  onReset,
  resetting,
  t,
}) => {
  const unitText = unitLabel(setting, t);
  const warning = settingWarning(setting, t);
  const overridden = setting.source === 'override';
  const label = settingLabel(setting, t);
  // A row button's accessible name is its action plus the setting ("Reset to default Minimum order amount"), so a
  // screen reader's button list tells the rows apart. (Not aria-describedby: Popconfirm overwrites it.)
  const labelId = `setting-label-${setting.key}`;
  const undoId = `setting-undo-${setting.key}`;
  const resetId = `setting-reset-${setting.key}`;
  return (
    <div
      data-testid={`setting-row-${setting.key}`}
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        gap: 16,
        padding: '14px 0',
        borderBottom: '1px solid #f0f0f0',
      }}
    >
      <div style={{ flex: '1 1 320px', minWidth: 0 }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 6 }}>
          <Text strong id={labelId}>{label}</Text>
          {warning && (
            <Tooltip title={warning}>
              <WarningOutlined style={{ color: '#faad14' }} aria-label={t('settings:row.has_warning', 'Has a warning')} />
            </Tooltip>
          )}
          {overridden && <Tag color="blue">{t('settings:tag.modified', 'Modified')}</Tag>}
          {setting.source === 'environment' && <Tag color="purple">{t('settings:tag.from_env', 'From .env')}</Tag>}
          {setting.apply === 'restart' && (
            <Tag color="gold">{restartText(setting.restart_services, t)}</Tag>
          )}
          {hasDraft && <Tag color="orange">{t('settings:tag.unsaved', 'Unsaved')}</Tag>}
        </div>
        {settingDescription(setting, t) && (
          <div><Text type="secondary">{settingDescription(setting, t)}</Text></div>
        )}
        <div style={{ fontSize: 12, marginTop: 2 }}>
          <Text type="secondary" copyable={{ text: setting.key }} style={{ fontSize: 12 }}>
            <code>{setting.key}</code>
          </Text>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {' · '}
            {t('settings:row.default', 'Default: {{value}}', {
              value: formatValue(setting, setting.default_value, t, unitText),
            })}
          </Text>
          {overridden && setting.updated_at && (
            <Text type="secondary" style={{ fontSize: 12 }}>
              {' · '}
              {t('settings:row.changed_by', 'Changed by {{name}} on {{date}}', {
                name: setting.updated_by || t('settings:row.unknown_user', 'unknown'),
                date: dayjs(setting.updated_at).format('YYYY-MM-DD HH:mm'),
              })}
            </Text>
          )}
        </div>
      </div>
      <div style={{ flex: '0 1 380px', minWidth: 240 }}>
        <SettingControl
          setting={setting}
          label={label}
          value={value}
          raw={raw}
          onRaw={onRaw}
          onChange={onChange}
          onInvalid={onInvalid}
          status={error ? 'error' : undefined}
          unitText={unitText}
          t={t}
        />
        {error && (
          <div role="alert" style={{ color: '#ff4d4f', fontSize: 12, marginTop: 4 }}>{error}</div>
        )}
        {(hasDraft || overridden) && (
          <Space size={4} style={{ marginTop: 4 }}>
            {hasDraft && (
              <Button size="small" type="link" style={{ padding: 0 }} aria-labelledby={`${undoId} ${labelId}`} onClick={onUndo}>
                <span id={undoId}>{t('settings:row.undo', 'Undo change')}</span>
              </Button>
            )}
            {overridden && (
              <Popconfirm
                title={t('settings:row.reset_confirm', 'Reset to the default ({{value}})?', {
                  value: formatValue(setting, setting.default_value, t, unitText),
                })}
                okText={t('settings:row.reset', 'Reset to default')}
                cancelText={t('settings:action.cancel', 'Cancel')}
                onConfirm={onReset}
              >
                <Button
                  size="small"
                  type="link"
                  style={{ padding: 0 }}
                  aria-labelledby={`${resetId} ${labelId}`}
                  loading={resetting}
                >
                  <span id={resetId}>{t('settings:row.reset', 'Reset to default')}</span>
                </Button>
              </Popconfirm>
            )}
          </Space>
        )}
      </div>
    </div>
  );
};

export default SettingRow;
