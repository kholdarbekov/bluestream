import React, { useState } from 'react';
import {
  Alert, Button, Card, Space, Table, Tag, Typography,
} from 'antd';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import vanStockService from '../../services/vanStockService';
import { formatDateTime } from '../../utils/dateUtils';
import OfficeReasonModal from '../staff/OfficeReasonModal';
import FilterSelect from './FilterSelect';
import { listParams } from './filterOptions';
import { handledRefusalText } from './refusalText';
import { TRANSFER_STATUSES, stockWord, stockWordOptions } from './stockWords';
import { vanLabel } from './vanLabel';
import { usePageSize } from '../../hooks/useAdminUiSettings';

const { Text } = Typography;

export const TRANSFERS_KEY = ['vanStock', 'transfers'];
const LINKED_BORDER = '#1677ff';

// How long a pending transfer has waited for the receiver's answer, the backend's `age_hours` (the one clock, never the
// browser's): hours on its first day, then days.
const ageText = (t, hours) => {
  if (hours == null) return null;
  return hours < 24
    ? t('staff:van_stock_transfers_age_hours', '{{n}} h', { n: hours })
    : t('staff:van_stock_transfers_age_days', '{{n}} d', { n: Math.floor(hours / 24) });
};

const people = (row) => `${row.sender_name ?? '—'} → ${row.receiver_name ?? '—'}`;
const vans = (row) => [row.from_vehicle, row.to_vehicle].filter(Boolean).map(vanLabel).join(' → ');

const Lines = ({ row }) => {
  const { t } = useTranslation();
  return row.lines.map((line) => (
    <div key={line.product_id}>
      {line.counted == null
        ? t('staff:van_stock_transfers_line_sent', '{{name}}: sent {{sent}}', { name: line.name, sent: line.sent })
        : t('staff:van_stock_transfers_line_counted', '{{name}}: sent {{sent}} · received {{counted}}', {
          name: line.name, sent: line.sent, counted: line.counted,
        })}
    </div>
  ));
};

// A pending transfer's age; an answered one's answer time. A transfer Slack was told about is marked.
const Waiting = ({ row }) => {
  const { t } = useTranslation();
  return (
    <Space size={4} wrap>
      {row.answered_at ? <Text>{formatDateTime(row.answered_at)}</Text> : <Text strong>{ageText(t, row.age_hours)}</Text>}
      {row.alert_sent_at && <Tag color="orange">{t('staff:van_stock_transfers_alerted', 'Slack was told')}</Tag>}
    </Space>
  );
};

// Who in the office cancelled it, and why; nothing for any other end.
const OfficeCancel = ({ row }) => {
  const { t } = useTranslation();
  return row.cancelled_by_name ? (
    <div>
      <Text type="secondary">
        {t('staff:van_stock_office_cancelled_by', 'Cancelled by the office: {{name}}. {{reason}}', {
          name: row.cancelled_by_name, reason: row.cancel_reason,
        })}
      </Text>
    </div>
  ) : null;
};

const CancelButton = ({ row, onCancel }) => {
  const { t } = useTranslation();
  return row.status === 'pending' ? (
    <Button size="small" danger onClick={() => onCancel(row)}>{t('staff:van_stock_cancel_transfer', 'Cancel transfer')}</Button>
  ) : null;
};

// The transfer a Slack alert links to (`?transfer=<id>`), read through the Transfers list by id: one item, or none.
const LinkedTransfer = ({ id, onCancel }) => {
  const { t } = useTranslation();
  const linked = useQuery({
    queryKey: [...TRANSFERS_KEY, 'one', id],
    queryFn: () => vanStockService.transfers({ id }),
  });
  const row = linked.data?.items?.[0];
  return (
    <Card
      size="small"
      data-testid="van-stock-linked-transfer"
      title={t('staff:van_stock_transfers_linked_title', 'Transfer #{{id}}', { id })}
      style={{ marginBottom: 16, borderColor: LINKED_BORDER }}
    >
      {linked.isError && <Alert type="error" showIcon message={t('staff:van_stock_load_failed', 'Could not load van stock')} />}
      {linked.isSuccess && !row && (
        <Text type="secondary">{t('staff:van_stock_transfers_linked_missing', 'This transfer was not found')}</Text>
      )}
      {row && (
        <div>
          <div><Text strong>{people(row)}</Text></div>
          <div><Text type="secondary">{vans(row)}</Text></div>
          <Space size={8} wrap style={{ margin: '8px 0' }}>
            <Tag>{stockWord(t, 'transferStatus', row.status)}</Tag>
            <Text type="secondary">{formatDateTime(row.sent_at)}</Text>
            <Waiting row={row} />
          </Space>
          <OfficeCancel row={row} />
          <Lines row={row} />
          <div style={{ marginTop: 8 }}><CancelButton row={row} onCancel={onCancel} /></div>
        </div>
      )}
    </Card>
  );
};

/**
 * The Transfers tab (spec 2026-11-18 §6.17, §6.23): van-to-van transfers as the backend pages them, newest first, by
 * status (pending until the admin picks another, or clears it for every transfer), with how long each pending one has
 * waited. `linkedId` is a Slack alert's `?transfer=<id>`: that transfer is
 * shown first and its row in the list is marked. A pending one can be cancelled by the office (spec 2026-12-16 §5.4);
 * `onChanged` reads the page's lists again.
 */
const TransfersTab = ({ linkedId, onChanged }) => {
  const perPage = usePageSize();
  const { t } = useTranslation();
  const [status, setStatus] = useState('pending');
  const [page, setPage] = useState(1);
  const [cancelling, setCancelling] = useState(null);
  const params = listParams(page, perPage, { status });
  const list = useQuery({
    queryKey: [...TRANSFERS_KEY, 'page', params],
    queryFn: () => vanStockService.transfers(params),
    placeholderData: keepPreviousData,
  });

  const columns = [
    { title: t('staff:van_stock_transfers_col_sent', 'Sent'), dataIndex: 'sent_at', render: (when) => formatDateTime(when) },
    { title: t('staff:van_stock_transfers_col_people', 'From → to'), key: 'people', render: (_, row) => people(row) },
    { title: t('staff:van_stock_vans_label', 'Vans'), key: 'vans', render: (_, row) => vans(row) },
    { title: t('staff:van_stock_col_product', 'Product'), key: 'lines', render: (_, row) => <Lines row={row} /> },
    {
      title: t('staff:van_stock_vans_col_status', 'Status'),
      key: 'status',
      render: (_, row) => <>{stockWord(t, 'transferStatus', row.status)}<OfficeCancel row={row} /></>,
    },
    { title: t('staff:van_stock_transfers_col_waiting', 'Waiting / answered'), key: 'waiting', render: (_, row) => <Waiting row={row} /> },
    { title: t('staff:van_stock_col_actions', 'Actions'), key: 'actions', render: (_, row) => <CancelButton row={row} onCancel={setCancelling} /> },
  ];

  return (
    <div>
      {linkedId && <LinkedTransfer id={linkedId} onCancel={setCancelling} />}
      <Space wrap style={{ marginBottom: 16 }}>
        <FilterSelect
          label={t('staff:van_stock_transfers_status', 'Transfer status')}
          value={status}
          onChange={(value) => { setStatus(value); setPage(1); }}
          options={stockWordOptions(t, 'transferStatus', TRANSFER_STATUSES)}
          width={220}
        />
      </Space>
      {list.isError && (
        <Alert type="error" showIcon message={t('staff:van_stock_load_failed', 'Could not load van stock')} style={{ marginBottom: 16 }} />
      )}
      <Table
        data-testid="van-stock-transfers"
        rowKey="id"
        size="small"
        loading={list.isLoading}
        dataSource={list.data?.items || []}
        columns={columns}
        onRow={(row) => (String(row.id) === String(linkedId)
          ? { 'data-linked': 'true', style: { outline: `2px solid ${LINKED_BORDER}` } }
          : {})}
        pagination={{
          current: page,
          pageSize: perPage,
          total: list.data?.total || 0,
          showSizeChanger: false,
          onChange: setPage,
        }}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: t('staff:van_stock_transfers_empty', 'No transfers yet') }}
      />
      <OfficeReasonModal
        open={Boolean(cancelling)}
        title={t('staff:van_stock_cancel_transfer', 'Cancel transfer')}
        text={t('staff:van_stock_cancel_transfer_text', "The units go back to {{name}}'s van. Both drivers get a message.", {
          name: cancelling?.sender_name,
        })}
        okText={t('staff:van_stock_cancel_transfer', 'Cancel transfer')}
        doneText={t('staff:van_stock_transfer_cancelled', 'Transfer cancelled')}
        onSubmit={(reason) => vanStockService.cancelTransfer(cancelling.id, reason)}
        onSettled={onChanged}
        errorText={(error) => handledRefusalText(t, error)}
        onClose={() => setCancelling(null)}
      />
    </div>
  );
};

export default TransfersTab;
