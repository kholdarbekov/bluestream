import React, { useEffect, useState } from 'react';
import {
  Alert, Button, Card, Spin, Table, Tabs, Tag, Typography,
} from 'antd';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';

import vanStockService from '../services/vanStockService';
import { usePermissions } from '../components/common/PermissionGuard';
import VansTab, { VEHICLES_KEY } from '../components/vanStock/VansTab';
import CasesTab from '../components/vanStock/CasesTab';
import { CASES_KEY } from '../components/vanStock/caseParts';
import HandoversTab, { HANDOVERS_KEY } from '../components/vanStock/HandoversTab';
import MovementsTab, { MOVEMENTS_KEY } from '../components/vanStock/MovementsTab';
import TransfersTab, { TRANSFERS_KEY } from '../components/vanStock/TransfersTab';
import CountDialog from '../components/vanStock/CountDialog';
import CountsTab, { COUNTS_KEY } from '../components/vanStock/CountsTab';
import { useCountWords } from '../components/vanStock/countWords';
import { vanStockBlockText } from '../components/vanStock/refusalText';
import LoadDialog from '../components/vanStock/LoadDialog';
import TakeBackDialog from '../components/vanStock/TakeBackDialog';
import WarehouseDialog from '../components/vanStock/WarehouseDialog';
import { formatDateTime } from '../utils/dateUtils';

const { Title, Text } = Typography;

export const OVERVIEW_KEY = ['vanStock', 'overview'];

// The Slack alerts link here with one of these (business_app/services/van_stock/alerts.py ADMIN_*_PATH); each names
// the tab its item opens on, and the tab reads its item through its own list by `id` (`?case=` also opens the case's
// decision dialog). The query string is never rewritten.
export const DEEP_LINK_TABS = { case: 'cases', count: 'counts', transfer: 'transfers' };

export const deepLinkOf = (searchParams) => {
  const link = Object.entries(DEEP_LINK_TABS).find(([name]) => searchParams.get(name));
  return link ? { param: link[0], tab: link[1], id: searchParams.get(link[0]) } : null;
};

// Every number and flag below is the backend's (`VanStockService.overview`): the page never works out Available,
// "over-promised", balances or free units itself.
const LastCount = ({ count, withAnswer }) => {
  const { t } = useTranslation();
  const words = useCountWords();
  if (!count) return <Text type="secondary">{t('staff:van_stock_never_counted', 'Never counted')}</Text>;
  return (
    <div>
      <div>{formatDateTime(count.counted_at)}</div>
      <Text type={count.matched ? 'success' : 'danger'}>
        {count.matched
          ? t('staff:van_stock_count_matched', 'Matched the record')
          : t('staff:van_stock_count_differed', 'Differed from the record')}
      </Text>
      {withAnswer && (
        <div>
          <Text type="secondary">
            {words.answerText(count.answer)}
          </Text>
        </div>
      )}
    </div>
  );
};

const StockTab = ({ overview, canWriteOff, onAction }) => {
  const { t } = useTranslation();
  const products = overview?.products || [];
  const names = Object.fromEntries(products.map((p) => [p.product_id, p.name]));
  const number = (title, dataIndex) => ({ title, dataIndex, align: 'right' });

  const productColumns = [
    { title: t('staff:van_stock_col_product', 'Product'), dataIndex: 'name' },
    number(t('staff:van_stock_col_warehouse', 'Warehouse'), 'warehouse'),
    number(t('staff:van_stock_col_on_vans', 'On vans'), 'on_vans'),
    number(t('staff:van_stock_col_in_transit', 'In transit'), 'in_transit'),
    number(t('staff:van_stock_col_in_cases', 'In cases'), 'in_cases'),
    number(t('staff:van_stock_col_on_open_orders', 'On open orders'), 'on_open_orders'),
    {
      title: t('staff:van_stock_col_available', 'Available'),
      dataIndex: 'available',
      align: 'right',
      render: (available, row) => (
        <>
          <Text type={row.over_promised ? 'danger' : undefined}>{available}</Text>
          {row.over_promised && (
            <Tag color="red" style={{ marginLeft: 8, marginRight: 0 }}>
              {t('staff:van_stock_over_promised', 'Over-promised')}
            </Tag>
          )}
        </>
      ),
    },
    number(t('staff:van_stock_col_alert_at', 'Alert at'), 'alert_at'),
  ];

  const vanColumns = [
    {
      title: t('staff:van_stock_col_van', 'Van'),
      dataIndex: 'name',
      render: (name, van) => (
        <div>
          <Text strong>{name}</Text>
          {van.plate_number && <div><Text type="secondary">{van.plate_number}</Text></div>}
        </div>
      ),
    },
    {
      title: t('staff:van_stock_col_accountable', 'Accountable driver'),
      dataIndex: 'accountable_driver',
      render: (driver) => (driver ? (
        <div>
          <div>{driver.name}</div>
          <Text type="secondary">
            {t('staff:van_stock_accountable_since', 'since {{date}}', { date: formatDateTime(driver.since) })}
          </Text>
        </div>
      ) : <Text type="secondary">{t('staff:van_stock_no_accountable', 'Nobody answers for this van')}</Text>),
    },
    {
      title: t('staff:van_stock_col_open_trip', 'Open trip'),
      dataIndex: 'open_trip',
      render: (trip) => (trip
        ? t('staff:van_stock_open_trip', 'Trip #{{id}}: {{crew}}', { id: trip.id, crew: trip.crew.filter(Boolean).join(', ') })
        : <Text type="secondary">{t('staff:van_stock_no_open_trip', 'No open trip')}</Text>),
    },
    {
      title: t('staff:van_stock_col_on_board', 'On board'),
      dataIndex: 'lines',
      render: (lines) => (lines?.length ? lines.map((line) => (
        <div key={line.product_id}>
          {t('staff:van_stock_line', '{{name}}: {{balance}} · free {{free}}', {
            name: names[line.product_id] ?? `#${line.product_id}`, balance: line.balance, free: line.free,
          })}
        </div>
      )) : <Text type="secondary">{t('staff:van_stock_nothing_on_board', 'Nothing on board')}</Text>),
    },
    {
      title: t('staff:van_stock_col_last_count', 'Last count'),
      dataIndex: 'last_count',
      render: (count) => <LastCount count={count} withAnswer />,
    },
    number(t('staff:van_stock_col_open_cases', 'Open cases'), 'open_cases'),
    number(t('staff:van_stock_col_pending_transfers', 'Pending transfers'), 'pending_transfers'),
    {
      title: t('staff:van_stock_col_actions', 'Actions'),
      key: 'actions',
      render: (_, van) => (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          <Button
            size="small"
            type="primary"
            disabled={Boolean(van.load_block_code)}
            onClick={() => onAction({ kind: 'loadCount', vehicle: van })}
          >
            {t('staff:van_stock_action_load', 'Load')}
          </Button>
          <Button size="small" onClick={() => onAction({ kind: 'takeBack', vehicle: van })}>
            {t('staff:van_stock_action_take_back', 'Take back')}
          </Button>
          <Button size="small" onClick={() => onAction({ kind: 'count', vehicle: van })}>
            {t('staff:van_stock_action_count', 'Count')}
          </Button>
          {van.load_block_code && (
            // Published per van for this admin (`load_block`'s checks that need no count): nobody counts a van that
            // could not be loaded anyway.
            <Text type="secondary" style={{ flexBasis: '100%' }}>
              {vanStockBlockText(t, 'STOCK_ACTION_BLOCKED', van.load_block_code, t('staff:van_stock_load_cannot', 'This van cannot be loaded now'))}
            </Text>
          )}
        </div>
      ),
    },
  ];

  return (
    <div>
      <Card size="small" title={t('staff:van_stock_products_title', 'Accessories')} style={{ marginBottom: 16 }}>
        <Table
          data-testid="van-stock-products"
          rowKey="product_id"
          size="small"
          dataSource={products}
          columns={productColumns}
          pagination={false}
          scroll={{ x: 'max-content' }}
          locale={{ emptyText: t('staff:van_stock_no_accessories', 'No accessories yet') }}
        />
      </Card>
      <Card size="small" title={t('staff:van_stock_warehouse_title', 'Warehouse')} style={{ marginBottom: 16 }}>
        <div data-testid="van-stock-warehouse">
          <Text type="secondary">{t('staff:van_stock_col_last_count', 'Last count')}: </Text>
          <LastCount count={overview?.warehouse?.last_count} withAnswer={false} />
        </div>
        <div data-testid="van-stock-warehouse-actions" style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 12 }}>
          <Button size="small" type="primary" onClick={() => onAction({ kind: 'receive' })}>
            {t('staff:van_stock_action_receive', 'Receive')}
          </Button>
          {canWriteOff && (
            <Button size="small" danger onClick={() => onAction({ kind: 'writeOff' })}>
              {t('staff:van_stock_action_write_off', 'Write off')}
            </Button>
          )}
          <Button size="small" onClick={() => onAction({ kind: 'count', vehicle: null })}>
            {t('staff:van_stock_action_count', 'Count')}
          </Button>
        </div>
      </Card>
      <Card size="small" title={t('staff:van_stock_vans_label', 'Vans')}>
        <Table
          data-testid="van-stock-vans"
          rowKey="id"
          size="small"
          dataSource={overview?.vans || []}
          columns={vanColumns}
          pagination={false}
          scroll={{ x: 'max-content' }}
          locale={{ emptyText: t('staff:van_stock_no_vans', 'No vans in service') }}
        />
      </Card>
    </div>
  );
};

const TABS = ['stock', 'vans', 'handovers', 'movements', 'cases', 'counts', 'transfers'];
// What a stock action, a case decision or an office close / cancel changes: the overview, the Vans tab (what keeps a van in
// service) and every history list.
const REFRESHED = [OVERVIEW_KEY, VEHICLES_KEY, COUNTS_KEY, CASES_KEY, MOVEMENTS_KEY, TRANSFERS_KEY, HANDOVERS_KEY];

// The stock actions (spec 2026-11-18 §6.13, §6.15, §6.19): which dialog is open, for which van. Load is two dialogs:
// the blind count (`loadCount`), then the load form after that count (`load`).
const StockActions = ({ action, overview, setAction, onDone }) => {
  if (!action) return null;
  const close = () => setAction(null);
  const products = overview?.products || [];
  switch (action.kind) {
    case 'count':
      return <CountDialog vehicle={action.vehicle} onClose={close} onDone={onDone} />;
    case 'loadCount':
      return (
        <CountDialog
          vehicle={action.vehicle}
          onClose={close}
          onDone={onDone}
          onCounted={(count) => setAction({ kind: 'load', vehicle: action.vehicle, count })}
        />
      );
    case 'load':
      return <LoadDialog vehicle={action.vehicle} count={action.count} onClose={close} onDone={onDone} />;
    case 'takeBack':
      return (
        <TakeBackDialog
          vehicle={action.vehicle}
          names={Object.fromEntries(products.map((p) => [p.product_id, p.name]))}
          onClose={close}
          onDone={onDone}
        />
      );
    case 'receive':
    case 'writeOff':
      return (
        <WarehouseDialog
          mode={action.kind}
          products={products}
          reasons={(action.kind === 'receive' ? overview?.receipt_reasons : overview?.write_off_reasons) || []}
          noteMaxLength={overview?.note_max_length}
          onClose={close}
          onDone={onDone}
        />
      );
    default:
      return null;
  }
};

// Van stock (spec 2026-11-18 §6.23): where every accessory is, the vans and their tabs. Admins and managers only
// (`can_manage_van_stock`, the route's guard and the backend's); Write off for admins (`can_write_off_stock`, the
// one flag: the overview carries none).
const VanStock = () => {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { hasPermission } = usePermissions();
  const [searchParams] = useSearchParams();
  const link = deepLinkOf(searchParams);
  const linkTab = link && TABS.includes(link.tab) ? link.tab : null;
  const [tab, setTab] = useState(linkTab || 'stock');
  const [action, setAction] = useState(null);

  // A link followed while the page is open (another Slack alert) switches to its tab.
  useEffect(() => {
    if (linkTab) setTab(linkTab);
  }, [linkTab, link?.id]);

  const overview = useQuery({ queryKey: OVERVIEW_KEY, queryFn: () => vanStockService.overview() });
  const refresh = () => REFRESHED.forEach((queryKey) => queryClient.invalidateQueries({ queryKey }));
  const linkedOf = (param) => (link?.param === param ? link.id : null);

  const items = [
    {
      key: 'stock',
      label: t('staff:van_stock_tab_stock', 'Stock'),
      children: overview.isError
        ? <Alert type="error" showIcon message={t('staff:van_stock_load_failed', 'Could not load van stock')} />
        : overview.isLoading ? <Spin /> : (
          <StockTab overview={overview.data} canWriteOff={hasPermission('can_write_off_stock')} onAction={setAction} />
        ),
    },
    { key: 'vans', label: t('staff:van_stock_vans_label', 'Vans'), children: <VansTab /> },
    { key: 'handovers', label: t('staff:van_stock_tab_handovers', 'Handovers'), children: <HandoversTab /> },
    {
      key: 'movements',
      label: t('staff:van_stock_tab_movements', 'Movements'),
      children: <MovementsTab products={overview.data?.products} />,
    },
    {
      key: 'cases',
      label: t('staff:van_stock_tab_cases', 'Cases'),
      children: <CasesTab linkedId={linkedOf('case')} overview={overview.data} onChanged={refresh} />,
    },
    {
      key: 'counts',
      label: t('staff:van_stock_tab_counts', 'Counts'),
      children: <CountsTab linkedId={linkedOf('count')} onChanged={refresh} />,
    },
    {
      key: 'transfers',
      label: t('staff:van_stock_tab_transfers', 'Transfers'),
      children: <TransfersTab linkedId={linkedOf('transfer')} onChanged={refresh} />,
    },
  ];

  return (
    <div>
      <Title level={2}>{t('staff:van_stock_page_title', 'Van stock')}</Title>
      <Tabs activeKey={tab} onChange={setTab} items={items} />
      <StockActions action={action} overview={overview.data} setAction={setAction} onDone={refresh} />
    </div>
  );
};

export default VanStock;
