import React, { useState } from 'react';
import {
  Alert, Button, Collapse, InputNumber, Modal, Table, Typography, message,
} from 'antd';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import vanStockService from '../../services/vanStockService';
import { CountCases, CountLines } from './CountDialog';
import { vanStockBlockText, vanStockRefusalText } from './refusalText';
import { vanLabel } from './vanLabel';

const { Text } = Typography;

/**
 * The typed boxes of a form of units per product (Load, Take back): `{product_id: n}`, and the body's `lines`, only the
 * boxes with at least one unit (`StockLoadLineIn.quantity > 0`).
 */
export const useQuantities = () => {
  const [quantities, setQuantities] = useState({});
  const set = (productId, value) => setQuantities((current) => ({ ...current, [productId]: value }));
  const lines = (rows) => rows
    .filter((row) => quantities[row.product_id] > 0)
    .map((row) => ({ product_id: row.product_id, quantity: quantities[row.product_id] }));
  return { quantities, set, lines };
};

// The box column of such a form, labelled by the product's name.
export const quantityColumn = (title, { quantities, set }, nameOf) => ({
  title,
  key: 'quantity',
  render: (_, row) => (
    <InputNumber
      aria-label={nameOf(row)}
      min={0}
      precision={0}
      value={quantities[row.product_id] ?? null}
      onChange={(value) => set(row.product_id, value)}
      style={{ width: 100 }}
    />
  ),
});

/**
 * Load step 2 (spec 2026-11-18 §6.13), after the step-1 `count` (the saved row): one box per product the backend's Load form
 * names (`GET /admin/van-stock/vehicles/<id>/load-form`), beside what is on the van after the count and what today's
 * orders need. A count that differed from the record shows its result first (expected vs counted, the cases it
 * opened: step 2 then waits on them, `open_case`). Its published `block_code` (`load_block`) disables Load with its reason; Check again asks the form
 * again for the same count (a manager may decide the count's cases meanwhile). A refusal of the save is worded by
 * `vanStockRefusalText`.
 */
const LoadDialog = ({ vehicle, count, onClose, onDone }) => {
  const { t } = useTranslation();
  const countId = count.id;
  // The backend's `matched` on the saved count (`counts_differing`): the page never works it out from the lines.
  const differed = !count.matched;
  const boxes = useQuantities();
  const [refusal, setRefusal] = useState(null);

  const form = useQuery({
    queryKey: ['vanStock', 'loadForm', vehicle.id, countId],
    queryFn: () => vanStockService.loadForm(vehicle.id, countId),
    staleTime: 0,
    gcTime: 0,
  });
  const save = useMutation({
    mutationFn: (body) => vanStockService.load(vehicle.id, body),
    onSuccess: () => {
      message.success(t('staff:van_stock_loaded', 'Loaded. The driver is asked to confirm it'));
      onDone?.();
      onClose();
    },
    onError: (error) => setRefusal(vanStockRefusalText(t, error)),
  });

  const rows = form.data?.lines || [];
  const blockCode = form.data?.block_code;
  const lines = boxes.lines(rows);

  const columns = [
    { title: t('staff:van_stock_col_product', 'Product'), dataIndex: 'name' },
    { title: t('staff:van_stock_load_col_on_van', 'On the van after the count'), dataIndex: 'on_van_after_count', align: 'right' },
    { title: t('staff:van_stock_load_col_todays_need', "Today's orders need"), dataIndex: 'todays_need', align: 'right' },
    quantityColumn(t('staff:van_stock_action_load', 'Load'), boxes, (row) => row.name),
  ];
  const footer = [
    <Button key="cancel" onClick={onClose}>{t('staff:van_stock_vans_cancel', 'Cancel')}</Button>,
    blockCode && (
      <Button key="again" loading={form.isFetching} onClick={() => form.refetch()}>
        {t('staff:van_stock_check_again', 'Check again')}
      </Button>
    ),
    <Button
      key="load"
      type="primary"
      loading={save.isPending}
      disabled={!form.isSuccess || Boolean(blockCode) || !lines.length}
      onClick={() => { setRefusal(null); save.mutate({ count_id: countId, lines }); }}
    >
      {t('staff:van_stock_action_load', 'Load')}
    </Button>,
  ].filter(Boolean);

  return (
    <Modal
      open
      width={640}
      title={t('staff:van_stock_load_title', 'Load {{van}}', { van: vanLabel(vehicle) })}
      onCancel={onClose}
      footer={footer}
    >
      <Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
        {t('staff:van_stock_load_hint', 'Type how many of each go onto the van. The driver is asked to confirm the load.')}
      </Text>
      {differed && (
        <div data-testid="van-stock-load-count-result" style={{ marginBottom: 12 }}>
          <div style={{ marginBottom: 8 }}><CountCases count={count} /></div>
          <Collapse
            size="small"
            defaultActiveKey={['count']}
            items={[{
              key: 'count',
              label: t('staff:van_stock_load_count_differed', 'The count differed from the record'),
              children: <CountLines count={count} />,
            }]}
          />
        </div>
      )}
      {form.isError && (
        <Alert type="error" showIcon message={t('staff:van_stock_load_failed', 'Could not load van stock')} style={{ marginBottom: 12 }} />
      )}
      {blockCode && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message={vanStockBlockText(t, 'STOCK_ACTION_BLOCKED', blockCode, t('staff:van_stock_load_cannot', 'This van cannot be loaded now'))}
        />
      )}
      {refusal && <Alert type="error" showIcon message={refusal} style={{ marginBottom: 12 }} />}
      <Table
        data-testid="van-stock-load-form"
        rowKey="product_id"
        size="small"
        loading={form.isLoading}
        dataSource={rows}
        columns={columns}
        pagination={false}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: t('staff:van_stock_no_accessories', 'No accessories yet') }}
      />
    </Modal>
  );
};

export default LoadDialog;
