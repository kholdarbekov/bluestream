import React, { useState } from 'react';
import { Button, Tooltip } from 'antd';
import { useTranslation } from 'react-i18next';

import { offersRemoval, removalRefusalText } from '../../utils/staffRefusals';
import StaffDepartureDialog from './StaffDepartureDialog';

/**
 * "Remove from staff" and its dialog. `userId` is the users.id, never a profile id; `refusal` is the row's published
 * `removal_refusal`, the only thing that decides whether the button is there and works. `label` is for a page that
 * reads the same words from its own namespace.
 */
const RemoveFromStaffButton = ({
  userId, refusal, onRemoved, size, label,
}) => {
  const { t } = useTranslation(['staff', 'common']);
  const [open, setOpen] = useState(false);

  if (!offersRemoval(refusal)) return null;
  return (
    <>
      <Tooltip title={removalRefusalText(t, refusal)}>
        {/* The span takes the hover: a disabled button gives none. */}
        <span>
          <Button danger size={size} disabled={refusal !== null} onClick={() => setOpen(true)}>
            {label || t('staff:remove_from_staff', 'Remove from staff')}
          </Button>
        </span>
      </Tooltip>
      {open && (
        <StaffDepartureDialog
          userId={userId}
          open
          onClose={() => setOpen(false)}
          onRemoved={() => {
            setOpen(false);
            onRemoved?.();
          }}
        />
      )}
    </>
  );
};

export default RemoveFromStaffButton;
