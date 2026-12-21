import React, { useState } from 'react';
import {
  Alert, Button, Checkbox, Modal, Space, Typography, message,
} from 'antd';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import staffService from '../../services/staffService';
import { invalidateStaffQueries } from '../../utils/staffQueries';
import { returnErrorText } from '../../utils/staffRefusals';
import { roleNames } from '../../utils/staffRoles';

const { Text } = Typography;

// `ReturnToStaffPayload` refuses the two together: an account holds one of them.
const EXCLUDES = new Map([['admin', 'manager'], ['manager', 'admin']]);

/**
 * Bringing a former staff member back (spec 2026-12-16 §5.9). `person` is a row of GET /admin/staff/former and
 * `assignableRoles` its `meta.assignable_roles`: the roles this admin may give. Mount it only while it is open, so each
 * opening starts with the roles the person held. `onReturned` runs once the staff lists are told to read again.
 */
const StaffReturnDialog = ({
  person, assignableRoles, onClose, onReturned,
}) => {
  const { t } = useTranslation(['staff', 'common']);
  const queryClient = useQueryClient();
  const [roles, setRoles] = useState(() => assignableRoles.filter((role) => person.roles_before.includes(role)));
  const [refusal, setRefusal] = useState(null);
  const [sending, setSending] = useState(false);

  const changeRoles = (next) => {
    const excluded = EXCLUDES.get(next.find((role) => !roles.includes(role)));
    setRoles(next.filter((role) => role !== excluded));
  };

  const submit = async () => {
    // Plain state, not a mutation: the click itself draws it, so the second click of a double click finds it set.
    if (sending) return;
    setSending(true);
    setRefusal(null);
    try {
      await staffService.returnToStaff(person.user_id, roles);
    } catch (error) {
      setSending(false);
      setRefusal(returnErrorText(t, error));
      return;
    }
    message.success(t('staff:returned', '{{name}} is staff again', { name: person.name }));
    invalidateStaffQueries(queryClient);
    onReturned();
  };

  const close = () => {
    // Not while the request runs: its answer must land in the box it was sent from.
    if (!sending) onClose();
  };

  return (
    <Modal
      open
      title={t('staff:return_title', 'Return {{name}} to staff', { name: person.name })}
      onCancel={close}
      footer={(
        <>
          <Button onClick={close} disabled={sending}>{t('ui.common.cancel', 'Cancel')}</Button>
          <Button type="primary" disabled={roles.length === 0} loading={sending} onClick={submit}>
            {t('staff:return_to_staff', 'Return to staff')}
          </Button>
        </>
      )}
    >
      <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        {refusal && <Alert type="error" showIcon message={refusal} />}
        <Text strong>{t('staff:return_pick_roles', 'What will they do?')}</Text>
        <Checkbox.Group value={roles} onChange={changeRoles} disabled={sending}>
          <Space direction="vertical">
            {assignableRoles.map((role) => <Checkbox key={role} value={role}>{roleNames(t, [role])}</Checkbox>)}
          </Space>
        </Checkbox.Group>
        {roles.length === 0 && (
          <Text type="danger">{t('staff:return_role_required', 'Choose at least one role')}</Text>
        )}
        {roles.includes('admin') && (
          <Alert
            type="info"
            showIcon
            message={t('staff:return_admin_telegram', 'An admin who worked in the staff bot has to connect Telegram again.')}
          />
        )}
        <div>
          {t('staff:return_body', 'Their logins end and they sign in again. Their old shops do not come back by themselves.')}
        </div>
      </Space>
    </Modal>
  );
};

export default StaffReturnDialog;
