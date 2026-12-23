import React, { useState } from 'react';
import {
  Alert, Button, Form, InputNumber, Modal, Table, Typography,
} from 'antd';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import vanStockService from '../../services/vanStockService';
import { vanStockBlockText, vanStockRefusalText } from './refusalText';
import { vanLabel } from './vanLabel';

const { Text } = Typography;

// A saved count as the backend publishes it after the submit (`StockCounts.row`): per product what was counted, what
// the record said and the difference. Never drawn before the submit (spec 2026-11-18 §6.15).
export const CountLines = ({ count }) => {
  const { t } = useTranslation();
  const columns = [
    { title: t('staff:van_stock_col_product', 'Product'), dataIndex: 'name' },
    { title: t('staff:van_stock_count_col_counted', 'Counted'), dataIndex: 'counted', align: 'right' },
    { title: t('staff:van_stock_count_col_expected', 'On record'), dataIndex: 'expected', align: 'right' },
    {
      title: t('staff:van_stock_count_col_difference', 'Difference'),
      dataIndex: 'difference',
      align: 'right',
      render: (difference) => (
        <Text type={difference ? 'danger' : undefined}>{difference > 0 ? `+${difference}` : difference}</Text>
      ),
    },
  ];
  return (
    <Table
      rowKey="product_id"
      size="small"
      dataSource={count.lines}
      columns={columns}
      pagination={false}
      scroll={{ x: 'max-content' }}
    />
  );
};

export const CountCases = ({ count }) => {
  const { t } = useTranslation();
  return count.cases.length
    ? <Text type="danger">{t('staff:van_stock_count_cases_opened', 'Cases opened: {{n}}', { n: count.cases.length })}</Text>
    : <Text type="secondary">{t('staff:van_stock_count_no_cases', 'No case opened')}</Text>;
};

/**
 * The blind Count of a van, or of the warehouse (`vehicle` null), spec 2026-11-18 §6.15: one empty box per product
 * the backend's Count screen names (`GET /admin/van-stock/counts/new`), and no figure of the record anywhere until
 * the count is saved. The screen's `block_code` disables the save with its reason; a refusal of the save is worded by
 * `vanStockRefusalText`. `onCounted(count)` makes it step 1 of a load, and the dialog says so (what is already on the
 * van, never the units being loaded: typed here, they would be booked as found): the saved count goes to Load's form,
 * which shows its result; without it the dialog shows the saved count, expected vs counted.
 */
const CountDialog = ({ vehicle, onClose, onDone, onCounted }) => {
  const { t } = useTranslation();
  const [form] = Form.useForm();
  const [refusal, setRefusal] = useState(null);
  const [saved, setSaved] = useState(null);
  const vehicleId = vehicle?.id ?? null;

  const screen = useQuery({
    queryKey: ['vanStock', 'countScreen', vehicleId],
    queryFn: () => vanStockService.counts.new(vehicleId),
    staleTime: 0,
    gcTime: 0,
  });
  const submit = useMutation({
    mutationFn: (body) => vanStockService.counts.submit(body),
    onSuccess: (count) => {
      onDone?.();
      if (onCounted) onCounted(count);
      else setSaved(count);
    },
    onError: (error) => setRefusal(vanStockRefusalText(t, error)),
  });

  const products = screen.data?.products || [];
  const blockCode = screen.data?.block_code;
  const loadStepOne = Boolean(onCounted);
  const countTitle = () => (vehicle
    ? t('staff:van_stock_count_van_title', 'Count {{van}}', { van: vanLabel(vehicle) })
    : t('staff:van_stock_count_warehouse_title', 'Count the warehouse'));
  const title = loadStepOne
    ? t('staff:van_stock_load_count_title', 'Load {{van}} · step 1 of 2: count', { van: vanLabel(vehicle) })
    : countTitle();

  const finish = (values) => {
    setRefusal(null);
    submit.mutate({
      vehicle_id: vehicleId,
      lines: products.map((p) => ({ product_id: p.product_id, counted: values.counted[String(p.product_id)] })),
    });
  };

  const footer = saved
    ? [<Button key="close" type="primary" onClick={onClose}>{t('staff:van_stock_close', 'Close')}</Button>]
    : [
      <Button key="cancel" onClick={onClose}>{t('staff:van_stock_vans_cancel', 'Cancel')}</Button>,
      <Button
        key="save"
        type="primary"
        loading={submit.isPending}
        disabled={!screen.isSuccess || Boolean(blockCode) || !products.length}
        onClick={() => form.submit()}
      >
        {loadStepOne ? t('staff:van_stock_count_save_and_continue', 'Save and continue') : t('staff:van_stock_count_save', 'Save count')}
      </Button>,
    ];

  return (
    <Modal open title={title} onCancel={onClose} footer={footer}>
      {saved ? (
        <div data-testid="van-stock-count-result">
          <div style={{ marginBottom: 8 }}><CountCases count={saved} /></div>
          <CountLines count={saved} />
        </div>
      ) : (
        <>
          {loadStepOne && (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
              message={t('staff:van_stock_load_count_hint', 'First count what is already on the van, before you put anything in it. Type 0 if there is none. You type what you load on the next step.')}
            />
          )}
          <Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
            {t('staff:van_stock_count_hint', 'Count what is there and type every number, 0 for none. The record shows only after you save.')}
          </Text>
          {screen.isError && (
            <Alert type="error" showIcon message={t('staff:van_stock_load_failed', 'Could not load van stock')} style={{ marginBottom: 12 }} />
          )}
          {blockCode && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message={vanStockBlockText(t, 'STOCK_ACTION_BLOCKED', blockCode, t('staff:van_stock_count_cannot', 'This count cannot be made now'))}
            />
          )}
          {refusal && <Alert type="error" showIcon message={refusal} style={{ marginBottom: 12 }} />}
          {screen.isSuccess && !products.length && (
            <Text type="secondary">{t('staff:van_stock_no_accessories', 'No accessories yet')}</Text>
          )}
          <Form form={form} layout="horizontal" onFinish={finish} labelCol={{ flex: '1 1 auto' }} labelAlign="left" colon={false}>
            {products.map((p) => (
              <Form.Item
                key={p.product_id}
                name={['counted', String(p.product_id)]}
                label={p.name}
                rules={[{ required: true, message: t('staff:van_stock_count_required', 'Type the number you counted, 0 if there is none') }]}
              >
                <InputNumber min={0} precision={0} style={{ width: 120 }} />
              </Form.Item>
            ))}
          </Form>
        </>
      )}
    </Modal>
  );
};

export default CountDialog;
