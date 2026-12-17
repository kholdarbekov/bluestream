import React, { useEffect, useId, useState } from 'react';
import {
  Alert, Form, Input, Modal, message,
} from 'antd';
import { useTranslation } from 'react-i18next';

// `OfficeReasonBody` (business_app/serializers/office_action_serializers.py): the trimmed reason, 3 to 500 characters.
const REASON_MIN = 3;
const REASON_MAX = 500;

/**
 * The box the office types its reason in when it settles something without the person (spec 2026-12-16 §5.4): Cancel
 * transfer, Take off this trip, Close without an answer. The page gives the words and the call: `onSubmit(reason)`
 * returns a promise, `onSettled()` reads the lists again after a success and after a refusal, and `errorText(error)`
 * words a refusal, or returns null when api.js has already shown it. A refusal stays here with the reason kept, so the
 * page draws this modal outside its table: the refreshed row no longer has the button that opened it.
 */
const OfficeReasonModal = ({
  open, title, text, okText, doneText, onSubmit, onSettled, errorText, onClose,
}) => {
  const { t } = useTranslation();
  // Two of these can be on one page. Without React's colons, which a CSS selector cannot carry.
  const reasonId = `office-reason-${useId().replace(/:/g, '')}`;
  const [reason, setReason] = useState('');
  const [refusal, setRefusal] = useState(null);
  const [sending, setSending] = useState(false);
  const trimmed = reason.trim();
  const tooShort = trimmed.length < REASON_MIN;

  useEffect(() => {
    if (open) {
      setReason('');
      setRefusal(null);
    }
  }, [open]);

  const submit = async () => {
    // Plain state, not a mutation: the click itself draws it, so the second click of a double click finds it set.
    if (sending) return;
    setSending(true);
    setRefusal(null);
    let failure = null;
    try {
      await onSubmit(trimmed);
    } catch (error) {
      failure = error;
    }
    setSending(false);
    onSettled();
    if (failure) {
      setRefusal(errorText(failure));
      return;
    }
    message.success(doneText);
    onClose();
  };
  // Not while the request runs: its answer must land in the box it was sent from.
  const close = () => {
    if (!sending) onClose();
  };

  return (
    <Modal
      open={open}
      title={title}
      okText={okText}
      okButtonProps={{ danger: true, disabled: tooShort }}
      confirmLoading={sending}
      onOk={submit}
      cancelText={t('staff:office_reason_back', { defaultValue: 'Back' })}
      cancelButtonProps={{ disabled: sending }}
      onCancel={close}
    >
      <p>{text}</p>
      {refusal && <Alert type="error" showIcon message={refusal} style={{ marginBottom: 12 }} />}
      <Form layout="vertical" component="div">
        <Form.Item
          label={t('staff:reason', { defaultValue: 'Reason' })}
          htmlFor={reasonId}
          extra={tooShort ? t('staff:office_reason_short', { defaultValue: 'Write at least 3 characters' }) : null}
        >
          <Input.TextArea
            id={reasonId}
            rows={3}
            maxLength={REASON_MAX}
            showCount
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </Form.Item>
      </Form>
    </Modal>
  );
};

export default OfficeReasonModal;
