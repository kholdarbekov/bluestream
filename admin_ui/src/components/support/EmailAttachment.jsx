import React, { useEffect, useRef, useState } from 'react';
import { Button, Image, Space, Tag, Typography, message as antdMessage } from 'antd';
import { DownloadOutlined, PlayCircleOutlined } from '@ant-design/icons';
import { useTranslation } from 'react-i18next';
import { saveAs } from 'file-saver';

import adminService from '../../services/adminService';
import useAuthedObjectUrl from '../../hooks/useAuthedObjectUrl';
import { formatSize } from './SupportAttachment';
import { AttachmentFailure, CantPlay, attachmentFailureText } from './AttachmentStates';

const { Text } = Typography;

const label = (attachment) => [attachment.file_name, formatSize(attachment.size)].filter(Boolean).join(' · ');

const DownloadFile = ({ attachment }) => {
  const { t } = useTranslation('common');
  const [loading, setLoading] = useState(false);
  const abort = useRef(null);
  useEffect(() => () => abort.current?.abort(), []);

  const download = async () => {
    abort.current = new AbortController();
    const { signal } = abort.current;
    setLoading(true);
    try {
      saveAs(await adminService.getEmailAttachmentBlob(attachment.id, { signal }), attachment.file_name);
    } catch (error) {
      if (!signal.aborted) antdMessage.error(attachmentFailureText(error?.response?.status, t));
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  };

  return (
    <Button size="small" icon={<DownloadOutlined />} loading={loading} onClick={download}>
      {label(attachment)}
    </Button>
  );
};

// Only for a type the server marks `opens_inline`: a blob URL runs with this page's rights.
const InlineFile = ({ attachment }) => {
  const kind = attachment.mime_type.split('/')[0].toLowerCase();
  // A picture loads by itself; video and audio can be large, so they wait for a click.
  const [requested, setRequested] = useState(kind === 'image');
  // What arrived could not be shown (image) or played (video, audio).
  const [broken, setBroken] = useState(false);
  const { url, failed, errorStatus, loading, retry } = useAuthedObjectUrl(
    attachment.id,
    (signal) => adminService.getEmailAttachmentBlob(attachment.id, { signal }),
    requested,
  );

  if (failed) return <AttachmentFailure status={errorStatus} onRetry={retry} />;
  if (broken) {
    return kind === 'image'
      ? <DownloadFile attachment={attachment} />
      : <CantPlay url={url} fileName={attachment.file_name} />;
  }
  if (!url) {
    return kind === 'image' ? <Text type="secondary">…</Text> : (
      <Button size="small" icon={<PlayCircleOutlined />} loading={loading} onClick={() => setRequested(true)}>
        {label(attachment)}
      </Button>
    );
  }
  if (kind === 'image') {
    return (
      <div>
        <Image
          src={url}
          alt={attachment.file_name}
          onError={() => setBroken(true)}
          style={{ maxWidth: 260, borderRadius: 6 }}
        />
        <div><Text type="secondary">{label(attachment)}</Text></div>
      </div>
    );
  }
  const Player = kind === 'video' ? 'video' : 'audio';
  return (
    <Player
      src={url}
      controls
      autoPlay
      onError={() => setBroken(true)}
      style={{ maxWidth: '100%', borderRadius: 6 }}
    />
  );
};

const EmailAttachment = ({ attachment }) => {
  const { t } = useTranslation('common');

  if (!attachment.is_stored) {
    return (
      <Space size={8} wrap>
        <Text type="secondary">{label(attachment)}</Text>
        <Tag>{t('ui.support.attachment_not_saved', { defaultValue: 'Not saved' })}</Tag>
      </Space>
    );
  }
  return attachment.opens_inline
    ? <InlineFile attachment={attachment} />
    : <DownloadFile attachment={attachment} />;
};

export default EmailAttachment;
