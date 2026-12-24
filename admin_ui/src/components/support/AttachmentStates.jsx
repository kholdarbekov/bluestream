import React from 'react';
import { Button, Space, Typography } from 'antd';
import { DownloadOutlined } from '@ant-design/icons';
import { useTranslation } from 'react-i18next';

const { Text } = Typography;

export const attachmentFailureText = (status, t) => (status === 404
  ? t('ui.support.attachment_unavailable', { defaultValue: 'Attachment is unavailable' })
  : t('ui.support.attachment_load_failed', { defaultValue: "Couldn't load the attachment" }));

/** A file that did not load. Only a 404 is final: after anything else it may well still be there. */
export const AttachmentFailure = ({ status, onRetry }) => {
  const { t } = useTranslation('common');
  return (
    <Space size={8} wrap>
      <Text type="secondary">{attachmentFailureText(status, t)}</Text>
      {status !== 404 && (
        <Button size="small" onClick={onRetry}>{t('ui.support.retry', { defaultValue: 'Retry' })}</Button>
      )}
    </Space>
  );
};

/** The browser could not decode it (e.g. an HEVC .mov); the admin can still open the file. */
export const CantPlay = ({ url, fileName }) => {
  const { t } = useTranslation('common');
  return (
    <Space size={8} wrap>
      <Text type="secondary">{t('ui.support.media_cant_play', { defaultValue: "This file can't play here" })}</Text>
      <Button size="small" icon={<DownloadOutlined />} href={url} download={fileName}>
        {t('ui.support.download', { defaultValue: 'Download' })}
      </Button>
    </Space>
  );
};
