import React from 'react';
import { Modal } from 'antd';

import HoldingsWarning from './HoldingsWarning';

/**
 * Ask before a staff page switches a person off (spec 2026-12-16 R3, §6.7) and list what they still hold. OK runs
 * `onConfirm` (the page's own write) at once, whether or not the list has loaded; Cancel leaves everything as it was.
 * `userId` is the users.id, never the driver profile's id; `name` may be empty, and the title then says `#<id>`.
 */
const confirmDeactivate = ({ t, userId, name, onConfirm }) => {
  Modal.confirm({
    title: t('staff:deactivate_title', 'Deactivate {{name}}?', { name: name || `#${userId}` }),
    content: (
      <>
        <p>
          {t('staff:deactivate_body', 'They lose staff access now. Anything listed below stays in their name until the office settles it.')}
        </p>
        <HoldingsWarning userId={userId} t={t} />
      </>
    ),
    okText: t('staff:deactivate', 'Deactivate'),
    okButtonProps: { danger: true },
    cancelText: t('ui.common.cancel', 'Cancel'),
    onOk: () => { onConfirm(); },
  });
};

export default confirmDeactivate;
