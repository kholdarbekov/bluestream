import React, { useState } from 'react';
import {
  Alert, Button, Modal, Table, Typography, message,
} from 'antd';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import vanStockService from '../../services/vanStockService';
import { quantityColumn, useQuantities } from './LoadDialog';
import { vanStockRefusalText } from './refusalText';
import { vanLabel } from './vanLabel';

const { Text } = Typography;

/**
 * Take back (spec 2026-11-18 §6.13): what the office physically took off the van, back into the warehouse at once.
 * No count and no block published for it: the save is refused only for `self_record` or the van holding fewer, worded
 * by `vanStockRefusalText`. The boxes are the van's lines of the Van stock page (`vehicle.lines`, on board per
 * product).
 */
const TakeBackDialog = ({ vehicle, names, onClose, onDone }) => {
  const { t } = useTranslation();
  const boxes = useQuantities();
  const [refusal, setRefusal] = useState(null);
  const rows = vehicle.lines || [];
  const nameOf = (row) => names[row.product_id] ?? `#${row.product_id}`;
  const lines = boxes.lines(rows);

  const save = useMutation({
    mutationFn: (body) => vanStockService.takeBack(vehicle.id, body),
    onSuccess: () => {
      message.success(t('staff:van_stock_taken_back', 'Taken back to the warehouse'));
      onDone?.();
      onClose();
    },
    onError: (error) => setRefusal(vanStockRefusalText(t, error)),
  });

  const columns = [
    { title: t('staff:van_stock_col_product', 'Product'), key: 'name', render: (_, row) => nameOf(row) },
    { title: t('staff:van_stock_col_on_board', 'On board'), dataIndex: 'balance', align: 'right' },
    quantityColumn(t('staff:van_stock_action_take_back', 'Take back'), boxes, nameOf),
  ];
  const footer = [
    <Button key="cancel" onClick={onClose}>{t('staff:van_stock_vans_cancel', 'Cancel')}</Button>,
    <Button
      key="save"
      type="primary"
      loading={save.isPending}
      disabled={!lines.length}
      onClick={() => { setRefusal(null); save.mutate({ lines }); }}
    >
      {t('staff:van_stock_action_take_back', 'Take back')}
    </Button>,
  ];

  return (
    <Modal
      open
      title={t('staff:van_stock_take_back_title', 'Take back from {{van}}', { van: vanLabel(vehicle) })}
      onCancel={onClose}
      footer={footer}
    >
      <Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
        {t('staff:van_stock_take_back_hint', 'Type what you took off the van. It goes back to the warehouse at once; the driver is asked to confirm.')}
      </Text>
      {refusal && <Alert type="error" showIcon message={refusal} style={{ marginBottom: 12 }} />}
      <Table
        rowKey="product_id"
        size="small"
        dataSource={rows}
        columns={columns}
        pagination={false}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: t('staff:van_stock_nothing_on_board', 'Nothing on board') }}
      />
    </Modal>
  );
};

export default TakeBackDialog;
