import React, { useState } from 'react';
import { Modal, Typography, message } from 'antd';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import AddressMapPicker from '../AddressMapPicker';
import confirmPossibleDuplicate from '../addressDuplicateConfirm';
import salesService from '../../services/salesService';

const { Text } = Typography;

// Moves an outlet's pin; the backend moves the pin of the address it holds in the same write. The duplicate
// question is the shared dialog (its OK re-sends with confirm_duplicate); every other refusal goes to the page's
// `onError`, which words SALES_PAY_SELF_DECISION and shows the server's message for the rest.
const OutletPinModal = ({ outlet, open, onClose, onMoved, onError }) => {
  const { t } = useTranslation(['sales_agents', 'common']);
  // The confirm dialog's copy lives under `ui.users.*`, which only a default-namespace translator resolves.
  const { t: tUi } = useTranslation();
  const [coords, setCoords] = useState(null);

  const start = outlet?.latitude != null && outlet?.longitude != null
    ? { latitude: outlet.latitude, longitude: outlet.longitude }
    : null;
  const picked = coords || start;

  const moveMutation = useMutation({
    mutationFn: (payload) => salesService.moveOutletPin(outlet.id, payload),
    onSuccess: () => {
      message.success(t('sales_agents:outlets.pin_moved', 'Pin moved'));
      setCoords(null);
      onMoved();
    },
    onError: (error, payload) => {
      const asked = confirmPossibleDuplicate({
        t: tUi,
        error,
        okText: tUi('ui.users.address_duplicate_save_anyway', 'Save anyway'),
        onConfirm: () => moveMutation.mutate({ ...payload, confirm_duplicate: true }),
      });
      if (!asked) onError(error);
    },
  });

  const close = () => {
    setCoords(null);
    onClose();
  };

  return (
    <Modal
      title={t('sales_agents:outlets.move_pin_title', "Move the outlet's pin")}
      open={open}
      onCancel={close}
      onOk={() => moveMutation.mutate({ latitude: picked.latitude, longitude: picked.longitude })}
      okText={t('ui.common.save', 'Save')}
      okButtonProps={{ disabled: !picked }}
      confirmLoading={moveMutation.isPending}
      destroyOnClose
      width={760}
    >
      <Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
        {t('sales_agents:outlets.move_pin_help', "The outlet's pin and its delivery address pin move together. A driver carrying an order here is told.")}
      </Text>
      <AddressMapPicker value={picked} onChange={setCoords} height={380} isVisible={open} />
    </Modal>
  );
};

export default OutletPinModal;
