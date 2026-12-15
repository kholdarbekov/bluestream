import React, { useEffect, useState } from 'react';
import {
  Alert, Button, Card, DatePicker, Space, Table, Tag, Typography,
} from 'antd';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import vanStockService from '../../services/vanStockService';
import { formatDateTime } from '../../utils/dateUtils';
import { formatMoney } from '../../utils/formatMoney';
import CaseDecisionDialog from './CaseDecisionDialog';
import {
  CASES_KEY, caseDrivers, casePlace, caseQuery, deadlineText,
} from './caseParts';
import FilterSelect from './FilterSelect';
import {
  listParams, useDriverOptions, useListFilters, useVanOptions,
} from './filterOptions';
import {
  CASE_DECISIONS, CASE_KINDS, CASE_STATUSES, stockWord, stockWordOptions,
} from './stockWords';
import { usePageSize } from '../../hooks/useAdminUiSettings';

const { Text } = Typography;


const Status = ({ row }) => {
  const { t } = useTranslation();
  return (
    <div>
      <Space size={4} wrap>
        <Tag color={row.status === 'open' ? 'red' : undefined}>{stockWord(t, 'caseStatus', row.status)}</Tag>
        {row.decision && row.decision !== 'superseded' && <Text>{stockWord(t, 'decision', row.decision)}</Text>}
        {row.flagged_self && <Tag color="orange">{t('staff:van_stock_cases_flagged_self', 'Decided by someone the case names: flagged')}</Tag>}
      </Space>
      {row.status === 'superseded' && (
        <div>
          <Text type="secondary">
            {t('staff:van_stock_cases_superseded_text', 'Closed by itself: the driver disagreed with the count, so its units went back on the van and the recount decides')}
          </Text>
        </div>
      )}
    </div>
  );
};

/**
 * The Cases tab (spec 2026-11-18 §6.16, §6.23): every stock case as the backend pages them, filtered by van, driver,
 * the month of the decision (the payroll month), kind, decision and status. With decision "charge" the backend's
 * `charged_total` for the filter is shown. `linkedId` is a Slack alert's `?case=<id>`: that case is read through the
 * list by id and its decision dialog opens.
 */
const CasesTab = ({ linkedId, overview, onChanged }) => {
  const perPage = usePageSize();
  const { t } = useTranslation();
  const vanOptions = useVanOptions();
  const driverOptions = useDriverOptions();
  const [month, setMonth] = useState(null);
  const [page, setPage] = useState(1);
  const filters = useListFilters(() => setPage(1));
  const [opened, setOpened] = useState(null);

  const params = listParams(page, perPage, { ...filters.values, month: month?.format('YYYY-MM') });
  const list = useQuery({
    queryKey: [...CASES_KEY, 'page', params],
    queryFn: () => vanStockService.cases.list(params),
    placeholderData: keepPreviousData,
  });
  const linked = useQuery({ ...caseQuery(linkedId), enabled: Boolean(linkedId) });
  const linkedCase = linked.data?.items?.[0];

  // The linked case's dialog opens once per link, not again when its row is read afresh after a decision.
  const [shownFor, setShownFor] = useState(null);
  useEffect(() => {
    if (linkedCase && shownFor !== linkedId) {
      setShownFor(linkedId);
      setOpened(linkedCase);
    }
  }, [linkedCase, linkedId, shownFor]);

  const filterSelect = (name, label, options, width) => (
    <FilterSelect label={label} value={filters.value(name)} onChange={filters.set(name)} options={options} width={width} />
  );

  const columns = [
    { title: '#', dataIndex: 'id', render: (id) => `#${id}` },
    { title: t('staff:van_stock_cases_col_discovered', 'Discovered'), dataIndex: 'discovered_at', render: (when) => formatDateTime(when) },
    { title: t('staff:van_stock_counts_col_kind', 'Kind'), dataIndex: 'kind', render: (kind) => stockWord(t, 'caseKind', kind) },
    {
      title: t('staff:van_stock_col_product', 'Product'),
      key: 'product',
      render: (_, row) => `${row.product_name ?? `#${row.product_id}`} × ${row.quantity}`,
    },
    { title: t('staff:van_stock_col_van', 'Van'), key: 'place', render: (_, row) => casePlace(t, row) },
    { title: t('staff:van_stock_cases_col_driver', 'Driver'), key: 'drivers', render: (_, row) => caseDrivers(row) },
    { title: t('staff:van_stock_cases_col_value', 'Value'), dataIndex: 'value', align: 'right', render: (value) => formatMoney(value) },
    { title: t('staff:van_stock_cases_col_deadline', 'Charge deadline'), key: 'deadline', render: (_, row) => deadlineText(t, row) },
    { title: t('staff:van_stock_vans_col_status', 'Status'), key: 'status', render: (_, row) => <Status row={row} /> },
    {
      title: t('staff:van_stock_col_actions', 'Actions'),
      key: 'open',
      render: (_, row) => (
        <Button size="small" type={row.case_rules?.can_decide ? 'primary' : 'default'} onClick={() => setOpened(row)}>
          {t('staff:van_stock_cases_open', 'Open')}
        </Button>
      ),
    },
  ];

  const chargedTotal = list.data?.charged_total;
  return (
    <div>
      {linkedId && linked.isSuccess && !linkedCase && (
        <Alert type="warning" showIcon style={{ marginBottom: 16 }} message={t('staff:van_stock_cases_linked_missing', 'This case was not found')} />
      )}
      <Space wrap style={{ marginBottom: 16 }}>
        {filterSelect('vehicle_id', t('staff:van_stock_col_van', 'Van'), vanOptions)}
        {filterSelect('driver_id', t('staff:van_stock_cases_col_driver', 'Driver'), driverOptions)}
        <DatePicker
          picker="month"
          format="MM.YYYY"
          aria-label={t('staff:van_stock_cases_month', 'Decision month')}
          placeholder={t('staff:van_stock_cases_month', 'Decision month')}
          value={month}
          onChange={(value) => { setMonth(value); setPage(1); }}
        />
        {filterSelect('kind', t('staff:van_stock_counts_col_kind', 'Kind'), stockWordOptions(t, 'caseKind', CASE_KINDS), 220)}
        {filterSelect('decision', t('staff:van_stock_decide_decision', 'Decision'), stockWordOptions(t, 'decision', CASE_DECISIONS), 220)}
        {filterSelect('status', t('staff:van_stock_vans_col_status', 'Status'), stockWordOptions(t, 'caseStatus', CASE_STATUSES), 160)}
      </Space>
      {chargedTotal != null && (
        // The backend's sum of the filtered charges (`charged_total`, set with decision "charge"): for payroll.
        <Card size="small" style={{ marginBottom: 16 }}>
          <Text strong data-testid="van-stock-charged-total">
            {t('staff:van_stock_cases_charged_total', 'Charged total: {{total}}', { total: formatMoney(chargedTotal) })}
          </Text>
        </Card>
      )}
      {list.isError && (
        <Alert type="error" showIcon message={t('staff:van_stock_load_failed', 'Could not load van stock')} style={{ marginBottom: 16 }} />
      )}
      <Table
        data-testid="van-stock-cases"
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
        locale={{ emptyText: t('staff:van_stock_cases_empty', 'No cases') }}
      />
      {opened && (
        <CaseDecisionDialog
          key={opened.id}
          caseRow={opened}
          writeOffReasons={overview?.write_off_reasons || []}
          noteMaxLength={overview?.note_max_length}
          onClose={() => setOpened(null)}
          onDone={onChanged}
        />
      )}
    </div>
  );
};

export default CasesTab;
