import React, { useState } from 'react';
import {
  Alert, Card, Table, Tag, Typography,
} from 'antd';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import vanStockService from '../../services/vanStockService';
import { formatDateTime } from '../../utils/dateUtils';
import { CountCases, CountLines } from './CountDialog';
import { useCountWords } from './countWords';
import { usePageSize } from '../../hooks/useAdminUiSettings';

const { Text } = Typography;

export const COUNTS_KEY = ['vanStock', 'counts'];

// An admin's recount of his own count (spec §6.15, §6.27): the row's stored `flagged_self`, as Slack and the digest
// show it.
const OwnRecountTag = ({ count }) => {
  const { t } = useTranslation();
  return count.flagged_self ? (
    <Tag color="orange" data-testid="van-stock-own-recount">
      {t('staff:van_stock_counts_flagged_own_recount', 'Admin recounted his own count: flagged')}
    </Tag>
  ) : null;
};

// The count a Slack alert links to (`?count=<id>`), read through the Counts list by id: one item, or none.
const LinkedCount = ({ id }) => {
  const { t } = useTranslation();
  const words = useCountWords();
  const linked = useQuery({
    queryKey: [...COUNTS_KEY, 'one', id],
    queryFn: () => vanStockService.counts.list({ id }),
  });
  const count = linked.data?.items?.[0];
  return (
    <Card
      size="small"
      data-testid="van-stock-linked-count"
      title={t('staff:van_stock_counts_linked_title', 'Count #{{id}}', { id })}
      style={{ marginBottom: 16, borderColor: '#1677ff' }}
    >
      {linked.isError && <Alert type="error" showIcon message={t('staff:van_stock_load_failed', 'Could not load van stock')} />}
      {linked.isSuccess && !count && (
        <Text type="secondary">{t('staff:van_stock_counts_linked_missing', 'This count was not found')}</Text>
      )}
      {count && (
        <div>
          <div><Text strong>{words.place(count)}</Text></div>
          <div>
            <Text type="secondary">
              {t('staff:van_stock_counts_facts', '{{kind}} · {{date}} · by {{name}}', {
                kind: words.kind(count), date: formatDateTime(count.counted_at), name: count.counter_name ?? '—',
              })}
            </Text>
          </div>
          <OwnRecountTag count={count} />
          {count.vehicle && <div><Text>{words.answerText(count.answer)}</Text></div>}
          <div style={{ margin: '8px 0' }}><CountCases count={count} /></div>
          <CountLines count={count} />
        </div>
      )}
    </Card>
  );
};

/**
 * The Counts tab (spec 2026-11-18 §6.23): every count, newest first as the backend pages them, each opening to
 * expected vs counted. `linkedId` is a Slack alert's `?count=<id>`: that count is shown first, opened.
 */
const CountsTab = ({ linkedId }) => {
  const perPage = usePageSize();
  const { t } = useTranslation();
  const words = useCountWords();
  const [page, setPage] = useState(1);
  const history = useQuery({
    queryKey: [...COUNTS_KEY, 'page', page],
    queryFn: () => vanStockService.counts.list({ page, per_page: perPage }),
  });

  const columns = [
    { title: t('staff:van_stock_counts_col_when', 'When'), dataIndex: 'counted_at', render: (when) => formatDateTime(when) },
    { title: t('staff:van_stock_counts_col_place', 'Place'), key: 'place', render: (_, count) => words.place(count) },
    {
      title: t('staff:van_stock_counts_col_kind', 'Kind'),
      key: 'kind',
      render: (_, count) => <>{words.kind(count)} <OwnRecountTag count={count} /></>,
    },
    { title: t('staff:van_stock_counts_col_counter', 'Counted by'), dataIndex: 'counter_name', render: (name) => name ?? '—' },
    {
      title: t('staff:van_stock_counts_col_answer', "Driver's answer"),
      key: 'answer',
      render: (_, count) => (count.vehicle ? words.answerText(count.answer) : '—'),
    },
    {
      title: t('staff:van_stock_counts_col_result', 'Result'),
      dataIndex: 'matched',
      // Published per count (`counts_differing`, the rule the Stock tab's last count reads).
      render: (matched) => (
        <Text type={matched ? 'success' : 'danger'}>
          {matched
            ? t('staff:van_stock_count_matched', 'Matched the record')
            : t('staff:van_stock_count_differed', 'Differed from the record')}
        </Text>
      ),
    },
    { title: t('staff:van_stock_counts_col_cases', 'Cases'), key: 'cases', align: 'right', render: (_, count) => count.cases.length },
  ];

  return (
    <div>
      {linkedId && <LinkedCount id={linkedId} />}
      {history.isError && (
        <Alert type="error" showIcon message={t('staff:van_stock_load_failed', 'Could not load van stock')} style={{ marginBottom: 16 }} />
      )}
      <Table
        data-testid="van-stock-counts"
        rowKey="id"
        size="small"
        loading={history.isLoading}
        dataSource={history.data?.items || []}
        columns={columns}
        expandable={{ expandedRowRender: (count) => <CountLines count={count} /> }}
        pagination={{
          current: page,
          pageSize: perPage,
          total: history.data?.total || 0,
          showSizeChanger: false,
          onChange: setPage,
        }}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: t('staff:van_stock_counts_empty', 'No counts yet') }}
      />
    </div>
  );
};

export default CountsTab;
