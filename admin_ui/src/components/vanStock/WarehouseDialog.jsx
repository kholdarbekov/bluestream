import React, { useState } from 'react';
import {
  Alert, Form, Input, InputNumber, Modal, Select, Typography, message,
} from 'antd';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import vanStockService from '../../services/vanStockService';
import { stockReasonText } from './reasonText';
import { vanStockRefusalText } from './refusalText';

const { Text } = Typography;

/**
 * The warehouse's two doors (spec 2026-11-18 §6.19): Receive (admins and managers) and Write off (admins only; the
 * page shows it by `can_write_off_stock`). One unit count of one accessory, with a reason and an optional note. The
 * reasons and the note's length are the overview's (`receipt_reasons` / `write_off_reasons`, `note_max_length`: the
 * routes' own rules), labelled by `stockReasonText`. The dialog's own key (`idempotency_key`) goes with every try, so a
 * retry after a lost answer returns the first record instead of writing a second.
 */
const WarehouseDialog = ({ mode, products, reasons, noteMaxLength, onClose, onDone }) => {
  const { t } = useTranslation();
  const [form] = Form.useForm();
  const [refusal, setRefusal] = useState(null);
  const [idempotencyKey] = useState(() => crypto.randomUUID());
  const receiving = mode === 'receive';

  const action = receiving
    ? t('staff:van_stock_action_receive', 'Receive')
    : t('staff:van_stock_action_write_off', 'Write off');

  const save = useMutation({
    mutationFn: (body) => (receiving ? vanStockService.receipt(body) : vanStockService.writeOff(body)),
    onSuccess: () => {
      message.success(receiving
        ? t('staff:van_stock_received', 'Received into the warehouse')
        : t('staff:van_stock_written_off', 'Written off'));
      onDone?.();
      onClose();
    },
    onError: (error) => setRefusal(vanStockRefusalText(t, error)),
  });

  const finish = (values) => {
    setRefusal(null);
    save.mutate({
      product_id: values.product_id,
      quantity: values.quantity,
      reason: values.reason,
      note: values.note?.trim() ? values.note : undefined,
      idempotency_key: idempotencyKey,
    });
  };

  return (
    <Modal
      open
      title={receiving
        ? t('staff:van_stock_receive_title', 'Receive into the warehouse')
        : t('staff:van_stock_write_off_title', 'Write off warehouse stock')}
      okText={action}
      cancelText={t('staff:van_stock_vans_cancel', 'Cancel')}
      okButtonProps={{ danger: !receiving }}
      confirmLoading={save.isPending}
      onOk={() => form.submit()}
      onCancel={onClose}
    >
      {!receiving && (
        <Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
          {t('staff:van_stock_write_off_hint', "Written off at today's catalogue price.")}
        </Text>
      )}
      {refusal && <Alert type="error" showIcon message={refusal} style={{ marginBottom: 12 }} />}
      <Form form={form} layout="vertical" onFinish={finish}>
        <Form.Item
          name="product_id"
          label={t('staff:van_stock_col_product', 'Product')}
          rules={[{ required: true, message: t('staff:van_stock_pick_product', 'Choose the product') }]}
        >
          <Select options={products.map((p) => ({ value: p.product_id, label: p.name }))} />
        </Form.Item>
        <Form.Item
          name="quantity"
          label={t('staff:van_stock_col_quantity', 'Quantity')}
          rules={[{ required: true, message: t('staff:van_stock_quantity_required', 'Type how many, at least 1') }]}
        >
          <InputNumber min={1} precision={0} style={{ width: 160 }} />
        </Form.Item>
        <Form.Item
          name="reason"
          label={t('staff:van_stock_col_reason', 'Reason')}
          rules={[{ required: true, message: t('staff:van_stock_pick_reason', 'Choose the reason') }]}
        >
          <Select options={reasons.map((value) => ({ value, label: stockReasonText(t, value) }))} />
        </Form.Item>
        <Form.Item name="note" label={t('staff:van_stock_col_note', 'Note')}>
          <Input.TextArea rows={2} maxLength={noteMaxLength} />
        </Form.Item>
      </Form>
    </Modal>
  );
};

export default WarehouseDialog;
