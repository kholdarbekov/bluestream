import React, { useEffect, useRef, useState } from 'react';
import { Button, Input, Popover, Space, Tag, message as antdMessage } from 'antd';
import { EnvironmentOutlined, PaperClipOutlined, SendOutlined } from '@ant-design/icons';
import { useTranslation } from 'react-i18next';

import { useClientSetting } from '../../hooks/useClientSettings';
import adminService from '../../services/adminService';
import { extractApiErrorMessages } from '../../utils/apiError';
import parseCoordinates from '../../utils/parseCoordinates';
import useWhenAway from '../../hooks/useWhenAway';

const { TextArea } = Input;

// Production's ALLOWED_EXTENSIONS default (business_app/config/production.py): the picker's guide until
// GET /admin/settings/client answers with the Settings-page value (Security).
export const DEFAULT_ALLOWED_EXTENSIONS = ['png', 'jpg', 'jpeg', 'pdf'];

/**
 * The reply box of one chat. It stays mounted, hidden, while the admin is elsewhere, so that a draft and a send in
 * progress stay with the `person` they are for.
 */
const SupportComposer = ({ conversationId, person, visible = true, onSent }) => {
  const { t } = useTranslation('common');
  const whenAway = useWhenAway(visible);
  const lastPerson = useRef(person);
  if (person) lastPerson.current = person;
  const [text, setText] = useState('');
  const [file, setFile] = useState(null);
  const [coords, setCoords] = useState('');
  const [pinOpen, setPinOpen] = useState(false);
  const [sending, setSending] = useState(false);
  const fileInput = useRef();
  // The pin form floats above the page: leaving the box closes it, and the typed coordinates stay.
  useEffect(() => {
    if (!visible) setPinOpen(false);
  }, [visible]);
  const allowedExtensions = useClientSetting('ALLOWED_EXTENSIONS', DEFAULT_ALLOWED_EXTENSIONS);

  // Shared with sendPin below, which must NOT clear text/file: a pin is a
  // side send, not a replacement for a draft reply or a staged attachment.
  const notifyDelivery = (response) => {
    const delivered = response?.data?.delivery?.success;
    const text = delivered
      ? t('ui.support.sent', { defaultValue: 'Message sent' })
      : t('ui.support.delivery_failed', { defaultValue: 'Not delivered' });
    antdMessage[delivered ? 'success' : 'warning'](whenAway(lastPerson.current, text) || text);
    onSent();
  };

  const notifyError = (error) => {
    const text = extractApiErrorMessages(error, t('ui.support.send_failed', { defaultValue: 'Failed to send message' }))[0];
    antdMessage.error(whenAway(lastPerson.current, text) || text);
  };

  const resetFile = () => {
    setFile(null);
    if (fileInput.current) fileInput.current.value = '';
  };

  const finish = (response) => {
    notifyDelivery(response);
    setText('');
    resetFile();
  };

  const send = async () => {
    setSending(true);
    try {
      // A chosen file makes the typed text its caption, so one Send does one thing.
      const response = file
        ? await adminService.sendSupportAttachment(conversationId, file, text.trim() || undefined)
        : await adminService.replySupportMessage(conversationId, text.trim());
      finish(response);
    } catch (error) {
      notifyError(error);
    } finally {
      setSending(false);
    }
  };

  const sendPin = async () => {
    // parseCoordinates returns {latitude, longitude} — NOT {lat, lng}.
    const parsed = parseCoordinates(coords);
    if (!parsed) {
      antdMessage.error(t('ui.support.bad_coordinates', { defaultValue: 'Could not read those coordinates' }));
      return;
    }
    setSending(true);
    try {
      const response = await adminService.sendSupportLocation(conversationId, parsed.latitude, parsed.longitude);
      setPinOpen(false);
      setCoords('');
      notifyDelivery(response);
    } catch (error) {
      notifyError(error);
    } finally {
      setSending(false);
    }
  };

  const pinForm = (
    <Space direction="vertical">
      <Input
        placeholder="41.32, 69.24"
        value={coords}
        onChange={(e) => setCoords(e.target.value)}
        style={{ width: 220 }}
      />
      <Button type="primary" size="small" onClick={sendPin} loading={sending}>
        {t('ui.support.send_pin', { defaultValue: 'Send pin' })}
      </Button>
    </Space>
  );

  return (
    <Space direction="vertical" style={{ width: '100%', marginTop: 12 }}>
      {file && <Tag closable onClose={resetFile}>{file.name}</Tag>}
      <Space.Compact style={{ width: '100%' }}>
        <TextArea
          placeholder={t('ui.support.message_placeholder', { defaultValue: 'Type a message…' })}
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={4096}
          autoSize={{ minRows: 1, maxRows: 4 }}
        />
        <Button
          icon={<PaperClipOutlined />}
          onClick={() => fileInput.current?.click()}
          title={t('ui.support.attach', { defaultValue: 'Attach a file' })}
          aria-label={t('ui.support.attach', { defaultValue: 'Attach a file' })}
        />
        <Popover open={pinOpen} onOpenChange={setPinOpen} trigger="click" content={pinForm}>
          {/* Distinct wording from the submit button below: both are
              accessible-named buttons, and "Send pin" on this trigger would
              collide with the composer's own "Send" button under any
              case-insensitive /Send/ match. */}
          <Button icon={<EnvironmentOutlined />} aria-label={t('ui.support.attach_pin', { defaultValue: 'Attach a pin' })} />
        </Popover>
        <Button
          type="primary"
          icon={<SendOutlined />}
          loading={sending}
          disabled={!text.trim() && !file}
          onClick={send}
        >
          {t('ui.support.send', { defaultValue: 'Send' })}
        </Button>
      </Space.Compact>
      <input
        ref={fileInput}
        data-testid="support-file-input"
        type="file"
        // Guides the picker toward the app's `ALLOWED_EXTENSIONS` allowlist
        // (the Settings-page value this environment enforces) — a UX hint only.
        // The backend is the real gate: it 400s a disallowed type regardless of
        // what the picker let through.
        accept={allowedExtensions.map((extension) => `.${extension}`).join(',')}
        style={{ display: 'none' }}
        onChange={(e) => setFile(e.target.files?.[0] || null)}
      />
    </Space>
  );
};

export default SupportComposer;
