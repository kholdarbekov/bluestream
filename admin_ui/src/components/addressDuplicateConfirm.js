import React from 'react';
import { Modal } from 'antd';

import { apiErrorCode } from '../utils/apiError';

// The duplicate-address guard's 409 (ADDRESS_POSSIBLE_DUPLICATE): list the close addresses and let the admin
// confirm. OK runs `onConfirm` (the caller re-sends the same body with confirm_duplicate: true); Cancel leaves the
// caller's form open. Each candidate is its display_label, plus its street line only when it has a title (without
// one, the label already is the street line), as the bots and the website list them.
// `t` must resolve `ui.users.*` (a default-namespace translator); `okText` is the caller's own "anyway" label.
// Returns true when the error was this refusal (so the caller shows no toast).
const confirmPossibleDuplicate = ({ t, error, okText, onConfirm }) => {
  if (apiErrorCode(error) !== 'ADDRESS_POSSIBLE_DUPLICATE') return false;
  const candidates = error.response?.data?.details?.candidates || [];
  Modal.confirm({
    title: t('ui.users.address_duplicate_title', 'Possible duplicate address'),
    content: (
      <div>
        <div>{t('ui.users.address_duplicate_body', 'This customer already has an address close to this pin:')}</div>
        <ul>
          {candidates.map((candidate) => (
            <li key={candidate.id}>
              {[
                candidate.display_label,
                candidate.title ? candidate.full_address : null,
                `~${candidate.distance_m} m`,
              ].filter(Boolean).join(' · ')}
            </li>
          ))}
        </ul>
      </div>
    ),
    okText,
    cancelText: t('ui.common.cancel', 'Cancel'),
    onOk: onConfirm,
  });
  return true;
};

export default confirmPossibleDuplicate;
