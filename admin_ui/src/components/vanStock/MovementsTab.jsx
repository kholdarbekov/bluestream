import React, { useState } from 'react';
import {
  Alert, DatePicker, Space, Table, Tag, Typography,
} from 'antd';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import vanStockService from '../../services/vanStockService';
import { formatDateTime } from '../../utils/dateUtils';
import FilterSelect from './FilterSelect';
import {
  listParams, useDriverOptions, useListFilters, useVanOptions,
} from './filterOptions';
import { stockReasonText } from './reasonText';
import { MOVEMENT_TYPES, stockWord, stockWordOptions } from './stockWords';
import { usePageSize } from '../../hooks/useAdminUiSettings';

const { Text } = Typography;
const { RangePicker } = DatePicker;

export const MOVEMENTS_KEY = ['vanStock', 'movements'];

// One end of a movement: the van by name, any other place by its word.
const placeText = (t, place, vanName) => (place === 'vehicle' && vanName ? vanName : stockWord(t, 'place', place));

// The records a movement belongs to (`StockMovementRow`'s ids).
const References = ({ row }) => {
  const { t } = useTranslation();
  const refs = [
    row.order_id && t('staff:van_stock_movements_ref_order', 'Order #{{id}}', { id: row.order_id }),
    row.count_id && t('staff:van_stock_movements_ref_count', 'Count #{{id}}', { id: row.count_id }),
    row.case_id && t('staff:van_stock_movements_ref_case', 'Case #{{id}}', { id: row.case_id }),
    row.transfer_id && t('staff:van_stock_movements_ref_transfer', 'Transfer #{{id}}', { id: row.transfer_id }),
    row.load_id && t('staff:van_stock_movements_ref_load', 'Load #{{id}}', { id: row.load_id }),
  ].filter(Boolean);
  return refs.length ? refs.map((ref) => <div key={ref}>{ref}</div>) : '—';
};

/**
 * The Movements tab (spec 2026-11-18 §6.23): the stock ledger as the backend pages it, newest first, filtered by
 * product, van, driver, type and Tashkent days (`GET /admin/van-stock/movements`). A movement recorded by someone it
 * concerns carries `flagged_self` and is marked.
 */
const MovementsTab = ({ products = [] }) => {
  const perPage = usePageSize();
  const { t } = useTranslation();
  const vanOptions = useVanOptions();
  const driverOptions = useDriverOptions();
  const [period, setPeriod] = useState(null);
  const [page, setPage] = useState(1);
  const filters = useListFilters(() => setPage(1));

  const params = listParams(page, perPage, {
    ...filters.values,
    start_date: period?.[0]?.format('YYYY-MM-DD'),
    end_date: period?.[1]?.format('YYYY-MM-DD'),
  });
  const list = useQuery({
    queryKey: [...MOVEMENTS_KEY, params],
    queryFn: () => vanStockService.movements(params),
    placeholderData: keepPreviousData,
  });

  const filterSelect = (name, label, options, width) => (
    <FilterSelect label={label} value={filters.value(name)} onChange={filters.set(name)} options={options} width={width} />
  );

  const columns = [
    { title: t('staff:van_stock_counts_col_when', 'When'), dataIndex: 'occurred_at', render: (when) => formatDateTime(when) },
    { title: t('staff:van_stock_movements_col_type', 'Type'), dataIndex: 'type', render: (type) => stockWord(t, 'movement', type) },
    { title: t('staff:van_stock_col_product', 'Product'), dataIndex: 'product_name' },
    { title: t('staff:van_stock_col_quantity', 'Quantity'), dataIndex: 'quantity', align: 'right' },
    {
      title: t('staff:van_stock_movements_col_route', 'From → to'),
      key: 'route',
      render: (_, row) => `${placeText(t, row.from_place, row.from_vehicle_name)} → ${placeText(t, row.to_place, row.to_vehicle_name)}`,
    },
    {
      title: t('staff:van_stock_movements_col_drivers', 'Drivers'),
      key: 'drivers',
      render: (_, row) => [row.accountable_driver_name, row.delivering_driver_name].filter(Boolean).join(', ') || '—',
    },
    { title: t('staff:van_stock_movements_col_actor', 'Recorded by'), dataIndex: 'actor_name', render: (name) => name ?? '—' },
    {
      title: t('staff:van_stock_col_reason', 'Reason'),
      key: 'reason',
      render: (_, row) => (
        <div>
          {row.reason ? stockReasonText(t, row.reason) : '—'}
          {row.notes && <div><Text type="secondary">{row.notes}</Text></div>}
          {row.flagged_self && (
            <div><Tag color="orange">{t('staff:van_stock_movements_flagged', 'Recorded by someone it concerns: flagged')}</Tag></div>
          )}
        </div>
      ),
    },
    { title: t('staff:van_stock_movements_col_refs', 'Records'), key: 'refs', render: (_, row) => <References row={row} /> },
  ];

  return (
    <div>
      <Space wrap style={{ marginBottom: 16 }}>
        {filterSelect('product_id', t('staff:van_stock_col_product', 'Product'), products.map((p) => ({ value: p.product_id, label: p.name })))}
        {filterSelect('vehicle_id', t('staff:van_stock_col_van', 'Van'), vanOptions)}
        {filterSelect('driver_id', t('staff:van_stock_cases_col_driver', 'Driver'), driverOptions)}
        {filterSelect('type', t('staff:van_stock_movements_col_type', 'Type'), stockWordOptions(t, 'movement', MOVEMENT_TYPES), 200)}
        <RangePicker value={period} onChange={(value) => { setPeriod(value); setPage(1); }} />
      </Space>
      {list.isError && (
        <Alert type="error" showIcon message={t('staff:van_stock_load_failed', 'Could not load van stock')} style={{ marginBottom: 16 }} />
      )}
      <Table
        data-testid="van-stock-movements"
        rowKey="id"
        size="small"
        loading={list.isLoading}
        dataSource={list.data?.items || []}
        columns={columns}
        pagination={{
          current: page,
          pageSize: perPage,
          total: list.data?.total || 0,
          showSizeChanger: false,
          onChange: setPage,
        }}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: t('staff:van_stock_movements_empty', 'No movements yet') }}
      />
    </div>
  );
};

export default MovementsTab;
