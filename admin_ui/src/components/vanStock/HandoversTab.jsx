import React, { useState } from 'react';
import {
  Alert, Space, Table, Typography,
} from 'antd';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import vanStockService from '../../services/vanStockService';
import { formatDateTime } from '../../utils/dateUtils';
import { CountLines } from './CountDialog';
import FilterSelect from './FilterSelect';
import { listParams, useVanOptions } from './filterOptions';
import { useCountWords } from './countWords';
import { vanLabel } from './vanLabel';
import { usePageSize } from '../../hooks/useAdminUiSettings';

const { Text } = Typography;

export const HANDOVERS_KEY = ['vanStock', 'handovers'];

/**
 * The Handovers tab (spec 2026-11-18 §6.18, §6.23): the trips on a van whose previous trip had another driver, newest
 * first as the backend pages them (`GET /admin/van-stock/handovers`), each with the handover count the open took
 * (expected vs counted, the outgoing driver's answer) or "nothing on record" (`nothing_on_record`: no count was
 * asked).
 */
const HandoversTab = () => {
  const perPage = usePageSize();
  const { t } = useTranslation();
  const words = useCountWords();
  const vanOptions = useVanOptions();
  const [vehicleId, setVehicleId] = useState(undefined);
  const [page, setPage] = useState(1);
  const params = listParams(page, perPage, { vehicle_id: vehicleId });
  const list = useQuery({
    queryKey: [...HANDOVERS_KEY, params],
    queryFn: () => vanStockService.handovers(params),
    placeholderData: keepPreviousData,
  });

  const columns = [
    { title: t('staff:van_stock_handovers_col_started', 'Trip opened'), dataIndex: 'started_at', render: (when) => formatDateTime(when) },
    { title: t('staff:van_stock_col_van', 'Van'), dataIndex: 'vehicle', render: (van) => vanLabel(van) },
    { title: t('staff:van_stock_handovers_col_driver', 'Took the van'), dataIndex: 'driver', render: (driver) => driver?.name ?? '—' },
    { title: t('staff:van_stock_handovers_col_previous', 'After'), dataIndex: 'previous_driver', render: (driver) => driver?.name ?? '—' },
    {
      title: t('staff:van_stock_handovers_col_count', 'Handover count'),
      key: 'count',
      render: (_, row) => (row.nothing_on_record ? (
        <Text type="secondary">{t('staff:van_stock_handovers_nothing_on_record', 'Nothing on record: no count was asked')}</Text>
      ) : (
        <div>
          <div>{t('staff:van_stock_counts_linked_title', 'Count #{{id}}', { id: row.count.id })}</div>
          <Text type="secondary">{words.answerText(row.count.answer)}</Text>
        </div>
      )),
    },
  ];

  return (
    <div>
      <Space wrap style={{ marginBottom: 16 }}>
        <FilterSelect label={t('staff:van_stock_col_van', 'Van')} value={vehicleId} onChange={(value) => { setVehicleId(value); setPage(1); }} options={vanOptions} />
      </Space>
      {list.isError && (
        <Alert type="error" showIcon message={t('staff:van_stock_load_failed', 'Could not load van stock')} style={{ marginBottom: 16 }} />
      )}
      <Table
        data-testid="van-stock-handovers"
        rowKey="trip_id"
        size="small"
        loading={list.isLoading}
        dataSource={list.data?.items || []}
        columns={columns}
        expandable={{
          expandedRowRender: (row) => <CountLines count={row.count} />,
          rowExpandable: (row) => Boolean(row.count),
        }}
        pagination={{
          current: page,
          pageSize: perPage,
          total: list.data?.total || 0,
          showSizeChanger: false,
          onChange: setPage,
        }}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: t('staff:van_stock_handovers_empty', 'No handovers yet') }}
      />
    </div>
  );
};

export default HandoversTab;
