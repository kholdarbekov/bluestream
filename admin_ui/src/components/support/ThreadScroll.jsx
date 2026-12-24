import React from 'react';
import { Button } from 'antd';
import { useTranslation } from 'react-i18next';

/** The scrolling box around a thread, with "Load earlier messages" on top. */
const ThreadScroll = ({ hasEarlier, loadingEarlier, onLoadEarlier, children }) => {
  const { t } = useTranslation('common');

  return (
    // column-reverse: the box opens at its end, on the newest message, and stays in place when earlier messages are
    // added above.
    <div
      style={{
        display: 'flex', flexDirection: 'column-reverse', maxHeight: 420, overflowY: 'auto',
        padding: 8, background: '#fafafa', borderRadius: 6,
      }}
    >
      <div>
        {hasEarlier && (
          <div style={{ textAlign: 'center' }}>
            <Button size="small" loading={loadingEarlier} onClick={() => onLoadEarlier()}>
              {t('ui.support.load_earlier', 'Load earlier messages')}
            </Button>
          </div>
        )}
        {children}
      </div>
    </div>
  );
};

export default ThreadScroll;
