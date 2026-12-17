import { useMemo, useState } from 'react';
import {
  Alert,
  Card,
  Row,
  Col,
  Statistic,
  Select,
  DatePicker,
  Button,
  Space,
  Tabs,
  Table,
  Progress,
  Tag,
  List,
  Avatar,
  InputNumber,
  Switch,
  message
} from 'antd';
import {
  BarChartOutlined,
  RiseOutlined,
  DollarOutlined,
  UserOutlined,
  ShoppingCartOutlined,
  WarningOutlined,
  EnvironmentOutlined,
  LineChartOutlined,
  ExportOutlined,
  CalendarOutlined,
  GiftOutlined,
  StarOutlined
} from '@ant-design/icons';
import { useQuery, keepPreviousData } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import dayjs from 'dayjs';
import { formatDate } from '../utils/dateUtils';
import { formatMoneyUZS } from '../utils/formatMoney';
import { extractApiErrorMessage } from '../utils/apiError';
import LineChart from '../components/charts/LineChart';
import BarChart from '../components/charts/BarChart';
import PieChart from '../components/charts/PieChart';
import adminService from '../services/adminService';
import salesService from '../services/salesService';
import exportUtils from '../utils/exportUtils';
import { useAuthStore } from '../stores/authStore';
import { LAPSED_CUSTOMERS_SUMMARY_KEY } from '../utils/constants';
import { useClientSetting } from '../hooks/useClientSettings';

const { Option } = Select;
const { RangePicker } = DatePicker;

const getTimeframeDateRange = (timeframe) => {
  const end = dayjs();
  const start = dayjs();

  if (timeframe === '7d') {
    return [start.subtract(7, 'day'), end];
  }
  if (timeframe === '90d') {
    return [start.subtract(90, 'day'), end];
  }
  if (timeframe === '1y') {
    return [start.subtract(1, 'year'), end];
  }

  return [start.subtract(30, 'day'), end];
};

// The agent KPI columns, in the backend's METRIC_KEYS order, split into the four groups the card
// is read in. Concatenated they ARE METRIC_KEYS — pinned by
// tests/unit/test_admin_ui_payload_fixture_contracts.py against
// business_app/services/sales/agent_metrics_service.py.
const AGENT_METRICS_VISITS = ['planned_visits', 'completed_visits', 'plan_vs_fact_pct', 'unplanned_visits', 'visits_per_day', 'strike_rate_pct'];
const AGENT_METRICS_OUTLETS = ['assigned_outlets', 'active_outlets', 'active_share_pct', 'new_outlets_registered', 'new_outlets_activated'];
const AGENT_METRICS_ORDERS = ['orders_placed', 'orders_delivered_paid', 'bottles_delivered_paid', 'revenue_delivered_paid', 'agent_orders_cancelled', 'suggested_vs_accepted_pct'];
const AGENT_METRICS_DISCIPLINE = ['out_of_range_checkins', 'skipped_checkins', 'avg_visit_minutes'];

// The four group keys are the backend's METRIC_GROUPS keys, in its order — pinned by
// tests/unit/test_admin_ui_payload_fixture_contracts.py. The labels are presentation.
const AGENT_METRIC_GROUPS = [
  { key: 'visits', label: 'Visits', metrics: AGENT_METRICS_VISITS },
  { key: 'outlets', label: 'Outlets', metrics: AGENT_METRICS_OUTLETS },
  { key: 'orders', label: 'Orders', metrics: AGENT_METRICS_ORDERS },
  { key: 'discipline', label: 'Discipline', metrics: AGENT_METRICS_DISCIPLINE }
];

const AGENT_METRIC_KEYS = AGENT_METRIC_GROUPS.flatMap((group) => group.metrics);

// English fallbacks for `sales_agents:metrics.<key>`: i18n's parseMissingKeyHandler renders the
// call-site default, so an unseeded key reads as English rather than as a raw key. A Map, not an
// object, because eslint's security/detect-object-injection is an error in this project.
const AGENT_METRIC_LABELS = new Map([
  ['planned_visits', 'Planned visits'],
  ['completed_visits', 'Completed visits'],
  ['plan_vs_fact_pct', 'Plan vs fact %'],
  ['unplanned_visits', 'Unplanned visits'],
  ['visits_per_day', 'Visits / day'],
  ['strike_rate_pct', 'Strike rate %'],
  ['assigned_outlets', 'Assigned outlets'],
  ['active_outlets', 'Active outlets'],
  ['active_share_pct', 'Active share %'],
  ['new_outlets_registered', 'New outlets registered'],
  ['new_outlets_activated', 'New outlets activated'],
  ['orders_placed', 'Orders placed'],
  // S-6: the same count the staff-bot card and the weekly email name, in their words.
  ['orders_delivered_paid', 'Placed orders delivered and paid'],
  ['bottles_delivered_paid', 'Bottles on placed orders delivered and paid'],
  ['revenue_delivered_paid', 'Revenue on placed orders delivered and paid'],
  ['agent_orders_cancelled', 'Orders cancelled'],
  ['suggested_vs_accepted_pct', 'Suggested vs accepted %'],
  ['out_of_range_checkins', 'Out-of-range check-ins'],
  ['skipped_checkins', 'Skipped check-ins'],
  ['avg_visit_minutes', 'Avg visit minutes']
]);

// Derived, not copied: every ratio METRIC_KEYS publishes ends in `_pct`, so a 21st one added on
// the backend gets its `%` for free. A hand-listed set would be pinned by nothing — unlike the
// four group arrays above — and would silently drop the suffix while every gate stayed green.
const isPercentMetric = (key) => key.endsWith('_pct');

// The service publishes null for "no denominator" (a week with nothing due, an agent with no
// completed visit). Render the em dash the rest of the admin UI uses — never 0, which would read
// as a real, bad number.
const formatAgentMetric = (key, value) => {
  if (value === null || value === undefined) return '—';
  if (key === 'revenue_delivered_paid') return formatMoneyUZS(value);
  if (isPercentMetric(key)) return `${value}%`;
  return String(value);
};

// CSV rows carry the RAW numbers under translated headers: a spreadsheet must be able to sum the
// column, and `escapeCsvCell` already writes null as an empty cell. The table's agent cell holds
// the name over the phone; the CSV splits that into two columns.
const buildAgentPerformanceExportRows = (agents, labels) =>
  (agents || []).map((agent) => {
    const row = { [labels.agent]: agent.agent_name, [labels.phone]: agent.phone };
    AGENT_METRIC_KEYS.forEach((key) => {
      // eslint-disable-next-line security/detect-object-injection
      row[labels.metrics.get(key)] = agent[key];
    });
    return row;
  });


const buildExportRows = (activeTab, overviewData, salesTrends, churnData, deliveryHeatmap, revenueForecast, loyaltyAnalytics, inactiveData) => {
  if (activeTab === 'sales') {
    return (salesTrends?.labels || []).map((label, index) => ({
      Period: label,
      Revenue: salesTrends?.revenue?.at(index) || 0,
      Orders: salesTrends?.orders?.at(index) || 0
    }));
  }

  if (activeTab === 'churn') {
    return (churnData?.customers || []).map((customer) => ({
      Customer: customer.customer_name,
      Email: customer.customer_email,
      'Risk Score': customer.risk_score,
      'Risk Level': customer.risk_level,
      'Last Order': customer.last_order_date || 'Never',
      'Total Spent': customer.total_spent || 0
    }));
  }

  if (activeTab === 'delivery') {
    return (deliveryHeatmap?.regions || []).map((region) => ({
      Region: region.region,
      Deliveries: region.total_deliveries,
      'On Time Rate': region.on_time_rate,
      'Avg Delivery Time (hrs)': region.avg_delivery_time,
      Performance: region.performance
    }));
  }

  if (activeTab === 'forecast') {
    return (revenueForecast?.labels || []).map((label, index) => ({
      Period: label,
      Historical: revenueForecast?.historical?.at(index) ?? '',
      Forecast: revenueForecast?.forecast?.at(index) ?? ''
    }));
  }

  if (activeTab === 'loyalty') {
    return [
      { Metric: 'Total Loyalty Members', Value: loyaltyAnalytics?.summary?.total_members || 0 },
      { Metric: 'Points In Circulation', Value: loyaltyAnalytics?.summary?.total_points_in_circulation || 0 },
      { Metric: 'Points Earned', Value: loyaltyAnalytics?.summary?.points_earned || 0 },
      { Metric: 'Points Redeemed', Value: loyaltyAnalytics?.summary?.points_redeemed || 0 },
    ];
  }

  if (activeTab === 'inactive') {
    return (inactiveData?.items || []).map((c) => ({
      Name: c.full_name,
      Phone: c.phone,
      'Customer Type': c.entity_subtype || c.customer_type,
      'Total Orders': c.total_orders,
      'Total Spent': c.total_spent,
      'Last Delivery': c.never_ordered ? 'Never' : c.last_order_date,
      'Days Since Last Delivery': c.days_since_last_order
    }));
  }

  return [
    {
      Metric: 'Total Revenue',
      Value: overviewData.total_revenue || 0
    },
    {
      Metric: 'Total Orders',
      Value: overviewData.total_orders || 0
    },
    {
      Metric: 'Active Customers',
      Value: overviewData.active_customers || 0
    },
    {
      Metric: 'Growth Rate',
      Value: `${overviewData.growth_rate || 0}%`
    }
  ];
};

const Analytics = () => {
  const { t } = useTranslation(['analytics', 'sales_agents']);
  const [activeTab, setActiveTab] = useState('overview');
  const [timeframe, setTimeframe] = useState('30d');
  const [dateRange, setDateRange] = useState(getTimeframeDateRange('30d'));
  // The Inactive customers list starts at Settings > System's ANALYTICS_INACTIVE_CUSTOMER_DAYS (GET
  // /admin/settings/client; 30, its default, until that answers) until the operator picks another threshold.
  const defaultInactiveDays = useClientSetting('ANALYTICS_INACTIVE_CUSTOMER_DAYS', 30);
  const [chosenInactiveDays, setInactiveDays] = useState(null);
  const inactiveDays = chosenInactiveDays ?? defaultInactiveDays;
  const [inactiveCustomerType, setInactiveCustomerType] = useState('all');
  const [includeNeverOrdered, setIncludeNeverOrdered] = useState(true);
  const [inactivePage, setInactivePage] = useState(1);
  const [inactivePerPage, setInactivePerPage] = useState(50);
  const { hasPermission } = useAuthStore();
  const canManageLapsedCustomers = hasPermission('can_manage_lapsed_customers');

  const startDate = dateRange?.[0]?.format('YYYY-MM-DD');
  const endDate = dateRange?.[1]?.format('YYYY-MM-DD');
  const analyticsParams = {
    timeframe,
    start_date: startDate,
    end_date: endDate
  };

  // D17: the two lapse cards show the reminder service's counts, read through the same cache entry
  // as the Lapsed customers page and its nav badge (which polls it); no JS arithmetic, no timer here.
  const { data: lapsedSummary } = useQuery({
    queryKey: LAPSED_CUSTOMERS_SUMMARY_KEY,
    queryFn: () => adminService.getReorderReminderSummary(),
    enabled: canManageLapsedCustomers,
    staleTime: 30_000,
  });
  // Absent while loading and when the read failed: a card must never show 0 for "unknown".
  const lapsedCounts = lapsedSummary?.counts;

  const { data: analyticsData = {}, isLoading } = useQuery({
    queryKey: ['analytics', timeframe, startDate, endDate],
    queryFn: () => adminService.getAnalytics(analyticsParams),
    placeholderData: keepPreviousData,
  });

  const { data: salesTrends } = useQuery({
    queryKey: ['sales-trends', timeframe, startDate, endDate],
    queryFn: () => adminService.getSalesTrends(analyticsParams),
    placeholderData: keepPreviousData,
    enabled: activeTab === 'sales',
  });

  const { data: churnData } = useQuery({
    queryKey: ['customer-churn', timeframe, startDate, endDate],
    queryFn: () => adminService.getChurnPrediction(analyticsParams),
    placeholderData: keepPreviousData,
    enabled: activeTab === 'churn',
  });

  const { data: deliveryHeatmap } = useQuery({
    queryKey: ['delivery-heatmap', timeframe, startDate, endDate],
    queryFn: () => adminService.getDeliveryHeatmap(analyticsParams),
    placeholderData: keepPreviousData,
    enabled: activeTab === 'delivery',
  });

  const { data: revenueForecast } = useQuery({
    queryKey: ['revenue-forecast', timeframe, startDate, endDate],
    queryFn: () => adminService.getRevenueForecast(analyticsParams),
    placeholderData: keepPreviousData,
    enabled: activeTab === 'forecast',
  });

  const { data: loyaltyAnalytics } = useQuery({
    queryKey: ['analytics-loyalty', startDate, endDate],

    queryFn: () => adminService.getLoyaltyAnalytics({
      start_date: startDate,
      end_date: endDate,
    }),

    placeholderData: keepPreviousData,
    enabled: activeTab === 'loyalty',
  });

  const { data: inactiveData, isLoading: inactiveLoading } = useQuery({
    queryKey: [
      'inactive-customers',
      inactiveDays,
      inactiveCustomerType,
      includeNeverOrdered,
      inactivePage,
      inactivePerPage
    ],
    queryFn: () => adminService.getInactiveCustomers({
      days_since: inactiveDays,
      customer_type: inactiveCustomerType,
      include_never_ordered: includeNeverOrdered,
      page: inactivePage,
      per_page: inactivePerPage
    }),
    placeholderData: keepPreviousData,
    enabled: activeTab === 'inactive',
  });

  // Every agent of the period (the active ones and those who worked in it) in ONE pass (R17): a
  // 20-row table must never fan out into 20 calls. The window is the page's own period controls —
  // this tab adds no picker of its own.
  const {
    data: agentsMetrics,
    isLoading: agentsMetricsLoading,
    isError: agentsMetricsFailed,
    error: agentsMetricsError,
  } = useQuery({
    queryKey: ['agentsMetrics', startDate, endDate],
    queryFn: () => salesService.getAgentsMetrics({ start_date: startDate, end_date: endDate }),
    placeholderData: keepPreviousData,
    enabled: activeTab === 'agent_performance',
  });

  const agentMetricLabel = (key) => t(`sales_agents:metrics.${key}`, { defaultValue: AGENT_METRIC_LABELS.get(key) });

  const overviewTrendChartData = {
    labels: analyticsData.revenue_trend?.map((item) => item.label) || [],
    datasets: [
      {
        label: t('ui.analytics.revenue'),
        data: analyticsData.revenue_trend?.map((item) => item.value) || []
      },
      {
        label: t('ui.analytics.orders'),
        data: analyticsData.order_trend?.map((item) => item.value) || [],
        yAxisID: 'y1'
      }
    ]
  };

  const salesTrendChartData = {
    labels: salesTrends?.labels || [],
    datasets: [
      {
        label: t('ui.analytics.revenue'),
        data: salesTrends?.revenue || []
      },
      {
        label: t('ui.analytics.orders'),
        data: salesTrends?.orders || [],
        yAxisID: 'y1'
      }
    ]
  };

  const productPerformanceData = {
    labels: analyticsData.top_products?.map((product) => product.name) || [],
    datasets: [{
      label: t('ui.analytics.sales'),
      data: analyticsData.top_products?.map((product) => product.sales) || []
    }]
  };

  const customerSegmentData = {
    labels: [
      t('ui.analytics.segment_new'),
      t('ui.analytics.segment_active'),
      t('ui.analytics.segment_loyal')
    ],
    values: [
      analyticsData.customer_segments?.new || 0,
      analyticsData.customer_segments?.active || 0,
      analyticsData.customer_segments?.loyal || 0
    ]
  };

  const overviewInsights = useMemo(() => {
    const topProduct = analyticsData.top_products?.[0];
    const items = [];

    if (topProduct) {
      items.push({
        title: t('ui.analytics.top_products'),
        description: `${topProduct.name} generated ${formatMoneyUZS(topProduct.sales)} in revenue.`
      });
    }

    items.push({
      title: t('ui.analytics.growth_rate'),
      description: `${(analyticsData.growth_rate || 0).toFixed(1)}% revenue growth for the selected range.`
    });

    items.push({
      title: t('ui.analytics.delivery_performance'),
      description: `${(analyticsData.delivery_success_rate || 0).toFixed(1)}% delivery success rate across the selected period.`
    });

    return items;
  }, [analyticsData, t]);

  const loyaltyTrendChartData = {
    labels: (loyaltyAnalytics?.points_trend || []).map((item) => formatDate(item.date)),
    datasets: [
      {
        label: t('ui.analytics.loyalty_points_earned', { defaultValue: 'Points Earned' }),
        data: (loyaltyAnalytics?.points_trend || []).map((item) => item.earned || 0)
      },
      {
        label: t('ui.analytics.loyalty_points_redeemed', { defaultValue: 'Points Redeemed' }),
        data: (loyaltyAnalytics?.points_trend || []).map((item) => item.redeemed || 0)
      }
    ]
  };

  const loyaltyTierDistributionData = {
    labels: (loyaltyAnalytics?.tier_distribution || []).map((item) => item.tier || 'Unknown'),
    values: (loyaltyAnalytics?.tier_distribution || []).map((item) => item.count || 0)
  };

  const loyaltyTopRewardsData = {
    labels: (loyaltyAnalytics?.top_rewards || []).map((item) => item.name),
    datasets: [{
      label: t('ui.analytics.redemptions', { defaultValue: 'Redemptions' }),
      data: (loyaltyAnalytics?.top_rewards || []).map((item) => item.redemptions || 0)
    }]
  };

  const handleTimeframeChange = (value) => {
    setTimeframe(value);
    setDateRange(getTimeframeDateRange(value));
  };

  const handleDateRangeChange = (dates) => {
    if (dates?.[0] && dates?.[1]) {
      setDateRange(dates);
    }
  };

  const handleExport = () => {
    // The agent KPIs export as real CSV with translated headers; every other tab keeps the
    // page's existing xlsx export.
    if (activeTab === 'agent_performance') {
      const rows = buildAgentPerformanceExportRows(agentsMetrics?.agents, {
        agent: t('sales_agents:agent', 'Agent'),
        phone: t('sales_agents:phone', 'Phone'),
        metrics: new Map(AGENT_METRIC_KEYS.map((key) => [key, agentMetricLabel(key)])),
      });
      if (!rows.length) {
        // `exportToCSV([])` saves a 0-byte file and still answers `{ success: true }`, so the
        // guard below can never fire. Refusing is the honest answer — this is the button an owner
        // presses right after a refused range. The key is the estate's only seeded
        // "No data to export" row (shared `ui` category, so every page resolves it through
        // i18n.js's `fallbackNS: ['common']`); a neutral prefix for it is a backlog line.
        message.warning(t('ui.delivery.no_data_to_export', 'No data to export'));
        return;
      }
      const csvResult = exportUtils.exportToCSV(rows, `agent_performance_${startDate}_${endDate}`);
      if (!csvResult.success) {
        message.error(csvResult.message);
      }
      return;
    }

    const rows = buildExportRows(
      activeTab,
      analyticsData,
      salesTrends,
      churnData,
      deliveryHeatmap,
      revenueForecast,
      loyaltyAnalytics,
      inactiveData
    );

    const exportResult = exportUtils.exportToExcel(
      rows,
      `analytics_${activeTab}_${endDate || dayjs().format('YYYY-MM-DD')}`,
      'Analytics'
    );

    if (!exportResult.success) {
      message.error(exportResult.message);
    }
  };

  const churnColumns = [
    {
      title: t('ui.analytics.customer'),
      dataIndex: 'customer_name',
      key: 'customer_name',
      render: (text, record) => (
        <div>
          <div style={{ fontWeight: 'bold' }}>{text}</div>
          <small style={{ color: '#666' }}>{record.customer_email}</small>
        </div>
      )
    },
    {
      title: t('ui.analytics.risk_score'),
      dataIndex: 'risk_score',
      key: 'risk_score',
      width: 120,
      render: (score) => (
        <div>
          <Progress
            percent={score}
            size="small"
            strokeColor={score > 70 ? '#f5222d' : score > 40 ? '#faad14' : '#52c41a'}
          />
          <span style={{ fontSize: '12px' }}>{score}%</span>
        </div>
      )
    },
    {
      title: t('ui.analytics.risk_level'),
      dataIndex: 'risk_level',
      key: 'risk_level',
      width: 100,
      render: (level) => (
        <Tag color={level === 'high' ? 'red' : level === 'medium' ? 'orange' : 'green'}>
          {t(`ui.analytics.risk_${level || 'low'}`).toUpperCase()}
        </Tag>
      )
    },
    {
      title: t('ui.analytics.last_order'),
      dataIndex: 'last_order_date',
      key: 'last_order_date',
      width: 120,
      render: (date) => (date ? formatDate(date) : t('ui.analytics.never'))
    },
    {
      title: t('ui.analytics.total_spent'),
      dataIndex: 'total_spent',
      key: 'total_spent',
      width: 120,
      render: (amount) => formatMoneyUZS(amount ?? 0)
    }
  ];

  const inactiveColumns = [
    {
      title: t('ui.analytics.name', { defaultValue: 'Name' }),
      dataIndex: 'full_name',
      key: 'full_name'
    },
    {
      title: t('ui.analytics.phone', { defaultValue: 'Phone' }),
      dataIndex: 'phone',
      key: 'phone',
      width: 160
    },
    {
      title: t('ui.analytics.customer_type', { defaultValue: 'Customer Type' }),
      key: 'customer_type',
      width: 140,
      render: (_, r) => {
        if (r.customer_type === 'individual') {
          return <Tag color="blue">{t('ui.analytics.type_individual', { defaultValue: 'Individual' })}</Tag>;
        }
        if (r.entity_subtype === 'workplace') {
          return <Tag color="purple">{t('ui.analytics.type_workplace', { defaultValue: 'Workplace' })}</Tag>;
        }
        if (r.entity_subtype === 'grocery_store') {
          return <Tag color="gold">{t('ui.analytics.type_grocery', { defaultValue: 'Grocery' })}</Tag>;
        }
        return <Tag>{r.customer_type}</Tag>;
      }
    },
    {
      title: t('ui.analytics.total_orders', { defaultValue: 'Total Orders' }),
      dataIndex: 'total_orders',
      key: 'total_orders',
      width: 120
    },
    {
      title: t('ui.analytics.total_spent'),
      dataIndex: 'total_spent',
      key: 'total_spent',
      width: 140,
      render: (v) => formatMoneyUZS(v ?? 0)
    },
    {
      // The backend measures the last DELIVERY of the customer's linked-account cluster (reorder
      // reminders spec §9.3); the payload keys keep their `*_order*` names.
      title: t('ui.analytics.last_delivery', 'Last Delivery'),
      dataIndex: 'last_order_date',
      key: 'last_order_date',
      width: 140,
      render: (d, r) => (r.never_ordered ? <Tag>{t('ui.analytics.never')}</Tag> : formatDate(d))
    },
    {
      title: t('ui.analytics.days_since_last_delivery', 'Days Since Last Delivery'),
      dataIndex: 'days_since_last_order',
      key: 'days_since_last_order',
      width: 160
    }
  ];

  const deliveryPerformanceColumns = [
    {
      title: t('ui.analytics.region'),
      dataIndex: 'region',
      key: 'region'
    },
    {
      title: t('ui.analytics.deliveries'),
      dataIndex: 'total_deliveries',
      key: 'total_deliveries',
      width: 100
    },
    {
      title: t('ui.analytics.on_time_rate'),
      dataIndex: 'on_time_rate',
      key: 'on_time_rate',
      width: 120,
      render: (rate) => (
        <div>
          <Progress
            percent={rate}
            size="small"
            strokeColor={rate > 90 ? '#52c41a' : rate > 70 ? '#faad14' : '#f5222d'}
          />
          <span style={{ fontSize: '12px' }}>{rate}%</span>
        </div>
      )
    },
    {
      title: t('ui.analytics.avg_delivery_time'),
      dataIndex: 'avg_delivery_time',
      key: 'avg_delivery_time',
      width: 140,
      render: (time) => `${time} ${t('ui.analytics.hours')}`
    },
    {
      title: t('ui.analytics.performance'),
      dataIndex: 'performance',
      key: 'performance',
      width: 100,
      render: (performance) => (
        <Tag color={performance === 'excellent' ? 'green' : performance === 'good' ? 'blue' : performance === 'average' ? 'orange' : 'red'}>
          {t(`ui.analytics.performance_${performance || 'average'}`).toUpperCase()}
        </Tag>
      )
    }
  ];

  // C4: plan-vs-fact counts a due outlet only when a verified visit reached it (a real check-in
  // lasting at least the short-visit threshold), and both halves come from snapshotted WORKED
  // days only, so a holiday, an unpaid day, a day outside employment or a night the 01:20 job
  // missed leaves the ratio instead of poisoning it. The header says so, because "Plan vs fact %"
  // on its own reads as a promise about the whole period. A `title` attribute rather than an
  // antd Tooltip: one column needs it, and the native hint needs no portal. The default is the
  // seed's en value.
  const planVsFactHint = t('sales_agents:analytics.agent_performance.plan_vs_fact_hint', {
    defaultValue: 'Due outlets that got a real check-in lasting at least 1 minute, on worked days only',
  });

  const agentPerformanceColumns = [
    {
      title: t('sales_agents:agent', 'Agent'),
      dataIndex: 'agent_name',
      key: 'agent_name',
      width: 200,
      render: (name, record) => (
        <div>
          <div style={{ fontWeight: 'bold' }}>{name}</div>
          <small style={{ color: '#666' }}>{record.phone}</small>
        </div>
      )
    },
    ...AGENT_METRIC_GROUPS.map((group) => ({
      title: t(`sales_agents:analytics.agent_performance.group_${group.key}`, { defaultValue: group.label }),
      key: group.key,
      children: group.metrics.map((metricKey) => ({
        title: metricKey === 'plan_vs_fact_pct'
          ? <span title={planVsFactHint}>{agentMetricLabel(metricKey)}</span>
          : agentMetricLabel(metricKey),
        dataIndex: metricKey,
        key: metricKey,
        width: 150,
        align: 'right',
        render: (value) => formatAgentMetric(metricKey, value)
      }))
    }))
  ];

  const tabItems = [
    {
      key: 'overview',
      label: t('ui.analytics.overview'),
      children: (
        <div>
          <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.total_revenue')}
                  value={analyticsData.total_revenue || 0}
                  precision={2}
                  prefix={<DollarOutlined />}
                  valueStyle={{ color: '#52c41a' }}
                />
              </Card>
            </Col>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.total_orders')}
                  value={analyticsData.total_orders || 0}
                  prefix={<ShoppingCartOutlined />}
                />
              </Card>
            </Col>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.active_customers')}
                  value={analyticsData.active_customers || 0}
                  prefix={<UserOutlined />}
                />
              </Card>
            </Col>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.growth_rate')}
                  value={analyticsData.growth_rate || 0}
                  precision={1}
                  suffix="%"
                  prefix={<RiseOutlined />}
                  valueStyle={{ color: (analyticsData.growth_rate || 0) > 0 ? '#52c41a' : '#f5222d' }}
                />
              </Card>
            </Col>
          </Row>

          {canManageLapsedCustomers && lapsedCounts ? (
            <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
              <Col xs={24} sm={12}>
                <Link to="/lapsed-customers" title={t('ui.lapsed.open_list', 'Open Lapsed customers')}>
                  <Card hoverable>
                    <div data-testid="analytics-being-reminded">
                      <Statistic
                        title={t('ui.lapsed.tab.reminding', 'Being reminded')}
                        value={lapsedCounts.reminding}
                      />
                    </div>
                  </Card>
                </Link>
              </Col>
              <Col xs={24} sm={12}>
                <Link to="/lapsed-customers" title={t('ui.lapsed.open_list', 'Open Lapsed customers')}>
                  <Card hoverable>
                    <div data-testid="analytics-needs-follow-up">
                      <Statistic
                        title={t('ui.lapsed.tab.follow_up', 'Needs follow-up')}
                        value={lapsedCounts.follow_up}
                        prefix={<WarningOutlined />}
                      />
                    </div>
                  </Card>
                </Link>
              </Col>
            </Row>
          ) : null}

          <Row gutter={[16, 16]}>
            <Col xs={24} lg={16}>
              <Card title={t('ui.analytics.revenue_trend')} loading={isLoading}>
                <LineChart data={overviewTrendChartData} height={300} />
              </Card>
            </Col>
            <Col xs={24} lg={8}>
              <Card title={t('ui.analytics.customer_segments')} loading={isLoading}>
                <PieChart data={customerSegmentData} height={300} />
              </Card>
            </Col>
          </Row>

          <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
            <Col xs={24} lg={12}>
              <Card title={t('ui.analytics.top_products')} loading={isLoading}>
                <BarChart data={productPerformanceData} height={300} />
              </Card>
            </Col>
            <Col xs={24} lg={12}>
              <Card title={t('ui.analytics.recent_insights')} loading={isLoading}>
                <List
                  size="small"
                  dataSource={overviewInsights}
                  renderItem={(item) => (
                    <List.Item>
                      <List.Item.Meta
                        avatar={<Avatar icon={<BarChartOutlined />} />}
                        title={item.title}
                        description={item.description}
                      />
                    </List.Item>
                  )}
                />
              </Card>
            </Col>
          </Row>
        </div>
      )
    },
    {
      key: 'sales',
      label: t('ui.analytics.sales_trends'),
      children: (
        <div>
          <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.monthly_revenue')}
                  value={salesTrends?.monthly_revenue || 0}
                  precision={2}
                  prefix="$"
                  valueStyle={{ color: '#52c41a' }}
                />
              </Card>
            </Col>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.monthly_orders')}
                  value={salesTrends?.monthly_orders || 0}
                  prefix={<ShoppingCartOutlined />}
                />
              </Card>
            </Col>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.avg_order_value')}
                  value={salesTrends?.avg_order_value || 0}
                  precision={2}
                  prefix="$"
                />
              </Card>
            </Col>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.conversion_rate')}
                  value={salesTrends?.conversion_rate || 0}
                  precision={1}
                  suffix="%"
                  valueStyle={{ color: '#1890ff' }}
                />
              </Card>
            </Col>
          </Row>

          <Card title={t('ui.analytics.sales_performance_over_time')}>
            <LineChart data={salesTrendChartData} height={400} />
          </Card>
        </div>
      )
    },
    {
      key: 'churn',
      label: t('ui.analytics.customer_churn'),
      children: (
        <div>
          <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
            <Col xs={24} sm={8}>
              <Card>
                <Statistic
                  title={t('ui.analytics.churn_rate')}
                  value={churnData?.churn_rate || 0}
                  precision={1}
                  suffix="%"
                  valueStyle={{ color: '#f5222d' }}
                  prefix={<WarningOutlined />}
                />
              </Card>
            </Col>
            <Col xs={24} sm={8}>
              <Card>
                <Statistic
                  title={t('ui.analytics.at_risk_customers')}
                  value={churnData?.at_risk_count || 0}
                  valueStyle={{ color: '#faad14' }}
                  prefix={<UserOutlined />}
                />
              </Card>
            </Col>
            <Col xs={24} sm={8}>
              <Card>
                <Statistic
                  title={t('ui.analytics.high_risk_customers')}
                  value={churnData?.high_risk_count || 0}
                  valueStyle={{ color: '#f5222d' }}
                  prefix={<WarningOutlined />}
                />
              </Card>
            </Col>
          </Row>

          <Card title={t('ui.analytics.customer_churn_risk_analysis')}>
            <Table
              columns={churnColumns}
              dataSource={churnData?.customers || []}
              rowKey="id"
              pagination={{ pageSize: 10 }}
            />
          </Card>
        </div>
      )
    },
    {
      key: 'delivery',
      label: t('ui.analytics.delivery_performance'),
      children: (
        <div>
          <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
            <Col xs={24} sm={8}>
              <Card>
                <Statistic
                  title={t('ui.analytics.overall_on_time_rate')}
                  value={deliveryHeatmap?.overall_on_time_rate || 0}
                  precision={1}
                  suffix="%"
                  valueStyle={{ color: '#52c41a' }}
                  prefix={<EnvironmentOutlined />}
                />
              </Card>
            </Col>
            <Col xs={24} sm={8}>
              <Card>
                <Statistic
                  title={t('ui.analytics.avg_delivery_time')}
                  value={deliveryHeatmap?.avg_delivery_time || 0}
                  precision={1}
                  suffix={` ${t('ui.analytics.hrs')}`}
                  prefix={<CalendarOutlined />}
                />
              </Card>
            </Col>
            <Col xs={24} sm={8}>
              <Card>
                <Statistic
                  title={t('ui.analytics.failed_deliveries')}
                  value={deliveryHeatmap?.failed_deliveries || 0}
                  valueStyle={{ color: '#f5222d' }}
                  prefix={<WarningOutlined />}
                />
              </Card>
            </Col>
          </Row>

          <Card title={t('ui.analytics.regional_delivery_performance')}>
            <Table
              columns={deliveryPerformanceColumns}
              dataSource={deliveryHeatmap?.regions || []}
              rowKey="region"
              pagination={{ pageSize: 10 }}
            />
          </Card>
        </div>
      )
    },
    {
      key: 'forecast',
      label: t('ui.analytics.revenue_forecast'),
      children: (
        <div>
          <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
            <Col xs={24} sm={8}>
              <Card>
                <Statistic
                  title={t('ui.analytics.next_month_forecast')}
                  value={revenueForecast?.next_month || 0}
                  precision={2}
                  prefix="$"
                  valueStyle={{ color: '#1890ff' }}
                />
              </Card>
            </Col>
            <Col xs={24} sm={8}>
              <Card>
                <Statistic
                  title={t('ui.analytics.next_quarter_forecast')}
                  value={revenueForecast?.next_quarter || 0}
                  precision={2}
                  prefix="$"
                  valueStyle={{ color: '#52c41a' }}
                />
              </Card>
            </Col>
            <Col xs={24} sm={8}>
              <Card>
                <Statistic
                  title={t('ui.analytics.confidence_level')}
                  value={revenueForecast?.confidence_level || 0}
                  precision={1}
                  suffix="%"
                  valueStyle={{ color: '#722ed1' }}
                />
              </Card>
            </Col>
          </Row>

          <Card title={t('ui.analytics.revenue_forecast_analysis')}>
            <LineChart
              data={{
                labels: revenueForecast?.labels || [],
                datasets: [
                  {
                    label: t('ui.analytics.historical_revenue'),
                    data: revenueForecast?.historical || []
                  },
                  {
                    label: t('ui.analytics.forecasted_revenue'),
                    data: revenueForecast?.forecast || []
                  }
                ]
              }}
              height={400}
            />
          </Card>

          <Card title={t('ui.analytics.forecast_factors')} style={{ marginTop: 16 }}>
            <List
              size="small"
              dataSource={revenueForecast?.factors || []}
              renderItem={(item) => (
                <List.Item>
                  <List.Item.Meta
                    avatar={<Avatar icon={<LineChartOutlined />} />}
                    title={item.factor}
                    description={item.impact}
                  />
                  <div>
                    <Tag color={item.trend === 'positive' ? 'green' : item.trend === 'negative' ? 'red' : 'blue'}>
                      {item.weight}% {t('ui.analytics.impact')}
                    </Tag>
                  </div>
                </List.Item>
              )}
            />
          </Card>
        </div>
      )
    },
    {
      key: 'loyalty',
      label: t('ui.analytics.loyalty', { defaultValue: 'Loyalty' }),
      children: (
        <div>
          <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.total_loyalty_members', { defaultValue: 'Total Loyalty Members' })}
                  value={loyaltyAnalytics?.summary?.total_members || 0}
                  prefix={<UserOutlined />}
                />
              </Card>
            </Col>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.points_in_circulation', { defaultValue: 'Points In Circulation' })}
                  value={loyaltyAnalytics?.summary?.total_points_in_circulation || 0}
                  prefix={<GiftOutlined />}
                />
              </Card>
            </Col>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.total_redemptions', { defaultValue: 'Total Redemptions' })}
                  value={loyaltyAnalytics?.summary?.total_redemptions || 0}
                  prefix={<ShoppingCartOutlined />}
                />
              </Card>
            </Col>
            <Col xs={24} sm={6}>
              <Card>
                <Statistic
                  title={t('ui.analytics.avg_redemption_value', { defaultValue: 'Average Redemption Value' })}
                  value={loyaltyAnalytics?.summary?.avg_redemption_value || 0}
                  prefix={<StarOutlined />}
                />
              </Card>
            </Col>
          </Row>

          <Row gutter={[16, 16]}>
            <Col xs={24} lg={16}>
              <Card title={t('ui.analytics.loyalty_points_trend', { defaultValue: 'Loyalty Points Trend' })}>
                <LineChart data={loyaltyTrendChartData} height={320} />
              </Card>
            </Col>
            <Col xs={24} lg={8}>
              <Card title={t('ui.analytics.tier_distribution', { defaultValue: 'Tier Distribution' })}>
                <PieChart data={loyaltyTierDistributionData} height={320} />
              </Card>
            </Col>
          </Row>

          <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
            <Col xs={24} lg={12}>
              <Card title={t('ui.analytics.top_rewards', { defaultValue: 'Top Rewards' })}>
                <BarChart data={loyaltyTopRewardsData} height={300} />
              </Card>
            </Col>
            <Col xs={24} lg={12}>
              <Card title={t('ui.analytics.program_breakdown', { defaultValue: 'Program Breakdown' })}>
                <Table
                  rowKey="program_id"
                  pagination={false}
                  dataSource={loyaltyAnalytics?.program_breakdown || []}
                  columns={[
                    {
                      title: t('ui.analytics.program', { defaultValue: 'Program' }),
                      dataIndex: 'program_name',
                      key: 'program_name'
                    },
                    {
                      title: t('ui.analytics.members', { defaultValue: 'Members' }),
                      dataIndex: 'member_count',
                      key: 'member_count',
                      width: 120
                    },
                    {
                      title: t('ui.analytics.points', { defaultValue: 'Points' }),
                      dataIndex: 'points_in_circulation',
                      key: 'points_in_circulation',
                      width: 160
                    },
                    {
                      title: t('ui.analytics.rewards', { defaultValue: 'Rewards' }),
                      dataIndex: 'reward_count',
                      key: 'reward_count',
                      width: 120
                    }
                  ]}
                />
              </Card>
            </Col>
          </Row>
        </div>
      )
    },
    {
      key: 'inactive',
      label: t('ui.analytics.inactive_customers', { defaultValue: 'Inactive Customers' }),
      children: (
        <div>
          <Card style={{ marginBottom: 16 }}>
            <Space wrap>
              <span>{t('ui.analytics.days_threshold', { defaultValue: 'Days Threshold' })}:</span>
              <InputNumber
                min={0}
                max={3650}
                value={inactiveDays}
                onChange={(v) => { setInactiveDays(v ?? 0); setInactivePage(1); }}
              />
              <Select
                value={inactiveCustomerType}
                onChange={(v) => { setInactiveCustomerType(v); setInactivePage(1); }}
                style={{ width: 180 }}
                options={[
                  { value: 'all', label: t('ui.analytics.type_all', { defaultValue: 'All' }) },
                  { value: 'individual', label: t('ui.analytics.type_individual', { defaultValue: 'Individual' }) },
                  { value: 'workplace', label: t('ui.analytics.type_workplace', { defaultValue: 'Workplace' }) },
                  { value: 'grocery', label: t('ui.analytics.type_grocery', { defaultValue: 'Grocery' }) }
                ]}
              />
              <Switch
                checked={includeNeverOrdered}
                onChange={(v) => { setIncludeNeverOrdered(v); setInactivePage(1); }}
              />
              <span>{t('ui.analytics.include_never_ordered', { defaultValue: 'Include never-ordered' })}</span>
            </Space>
          </Card>

          <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
            <Col xs={24} sm={12}>
              <Card>
                <Statistic
                  title={t('ui.analytics.inactive_total', { defaultValue: 'Total Inactive' })}
                  value={inactiveData?.meta?.total || 0}
                  prefix={<UserOutlined />}
                />
              </Card>
            </Col>
          </Row>

          <Card title={t('ui.analytics.inactive_customers_list', { defaultValue: 'Inactive Customers List' })}>
            <Table
              loading={inactiveLoading}
              columns={inactiveColumns}
              dataSource={inactiveData?.items || []}
              rowKey="user_id"
              pagination={{
                current: inactivePage,
                pageSize: inactivePerPage,
                total: inactiveData?.meta?.total || 0,
                showSizeChanger: true,
                onChange: (p, ps) => { setInactivePage(p); setInactivePerPage(ps); }
              }}
            />
          </Card>
        </div>
      )
    },
    {
      key: 'agent_performance',
      label: t('sales_agents:analytics.agent_performance.title', { defaultValue: 'Agent Performance' }),
      children: (
        <Card
          title={t('sales_agents:analytics.agent_performance.title', { defaultValue: 'Agent Performance' })}
          extra={<span style={{ color: '#666', fontSize: 12 }}>{`${agentsMetrics?.start_date || startDate} — ${agentsMetrics?.end_date || endDate}`}</span>}
        >
          {/* R12 caps the range server-side and this tab shares the page's own picker, whose
              "Last year" option is a 365-day span. The tab does not re-check the cap (one
              expression of the rule, server-side), so the 400's own message is the only honest
              thing to show: an empty table under a header still naming the refused window reads
              as "no agent did anything all year". Same pattern as pages/Visits.js:212. */}
          {agentsMetricsFailed && (
            <Alert
              type="error"
              showIcon
              style={{ marginBottom: 12 }}
              message={extractApiErrorMessage(agentsMetricsError, t('ui.common.error_occurred', 'An error occurred'))}
            />
          )}
          <Table
            loading={agentsMetricsLoading}
            columns={agentPerformanceColumns}
            dataSource={agentsMetrics?.agents || []}
            rowKey="agent_user_id"
            pagination={false}
            size="small"
            scroll={{ x: 2400 }}
          />
          <div style={{ marginTop: 12, color: '#666', fontSize: 12 }}>
            {t('sales_agents:analytics.agent_performance.as_of_note', { defaultValue: 'Delivered-and-paid figures count the orders this agent placed in the period, as of now — a late delivery moves a past period.' })}
          </div>
        </Card>
      )
    }
  ];

  return (
    <div>
      <Card style={{ marginBottom: 16 }}>
        <Row justify="space-between" align="middle">
          <Col>
            <Space>
              <Select
                value={timeframe}
                onChange={handleTimeframeChange}
                style={{ width: 150 }}
                data-testid="analytics-timeframe"
              >
                <Option value="7d">{t('ui.analytics.last_7_days')}</Option>
                <Option value="30d">{t('ui.analytics.last_30_days')}</Option>
                <Option value="90d">{t('ui.analytics.last_90_days')}</Option>
                <Option value="1y">{t('ui.analytics.last_year')}</Option>
              </Select>
              <RangePicker
                allowClear={false}
                value={dateRange}
                onChange={handleDateRangeChange}
                format="YYYY-MM-DD"
              />
            </Space>
          </Col>
          <Col>
            <Button type="primary" icon={<ExportOutlined />} onClick={handleExport}>
              {t('ui.analytics.export_report')}
            </Button>
          </Col>
        </Row>
      </Card>

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={tabItems}
      />
    </div>
  );
};

export default Analytics;
