import React from 'react';
import { Alert, Modal, Tag, Typography } from 'antd';
import { ArrowRightOutlined } from '@ant-design/icons';

import { formatValue } from './settingValues';
import { restartText, settingLabel, settingWarning, unitLabel } from './settingWords';

const { Text } = Typography;

/**
 * The review before a save: every edit as `old → new`, the services it waits for, and the warning of a dangerous
 * setting. Confirming sends the one PATCH.
 */
const ConfirmChangesModal = ({ open, changes, saving, onConfirm, onCancel, t }) => (
  <Modal
    open={open}
    title={t('settings:confirm.title', 'Review changes')}
    okText={t('settings:confirm.ok', 'Save changes')}
    cancelText={t('settings:action.cancel', 'Cancel')}
    confirmLoading={saving}
    onOk={onConfirm}
    onCancel={onCancel}
    width={640}
    destroyOnHidden
  >
    <Text type="secondary">
      {t('settings:confirm.intro', 'These values apply to every service. Check them before saving.')}
    </Text>
    <div style={{ marginTop: 12 }}>
      {changes.map(({ setting, value }) => {
        const unitText = unitLabel(setting, t);
        const warning = settingWarning(setting, t);
        return (
          <div
            key={setting.key}
            data-testid={`settings-change-${setting.key}`}
            style={{ padding: '10px 0', borderBottom: '1px solid #f0f0f0' }}
          >
            <div>
              <Text strong>{settingLabel(setting, t)}</Text>{' '}
              <Text type="secondary" style={{ fontSize: 12 }}><code>{setting.key}</code></Text>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, marginTop: 4 }}>
              <Text delete type="secondary" data-testid="settings-change-old">
                {formatValue(setting, setting.effective_value, t, unitText)}
              </Text>
              <ArrowRightOutlined aria-hidden />
              <Text strong data-testid="settings-change-new">{formatValue(setting, value, t, unitText)}</Text>
              {setting.apply === 'restart' && <Tag color="gold">{restartText(setting.restart_services, t)}</Tag>}
            </div>
            {warning && <Alert type="warning" showIcon message={warning} style={{ marginTop: 8 }} />}
          </div>
        );
      })}
    </div>
  </Modal>
);

export default ConfirmChangesModal;
