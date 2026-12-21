import React, { useEffect, useMemo, useRef, useState } from 'react';
import { TRYOUT_LINK_PARAM } from '../utils/constants';
import { usePageSize } from '../hooks/useAdminUiSettings';
import {
  Alert,
  Badge,
  Button,
  Card,
  Col,
  Descriptions,
  Drawer,
  Form,
  Input,
  InputNumber,
  Modal,
  Row,
  Select,
  Space,
  Statistic,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd';
import {
  AuditOutlined,
  DollarOutlined,
  EditOutlined,
  ExclamationCircleOutlined,
  EyeOutlined,
  PlusOutlined,
  ReloadOutlined,
  SyncOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router-dom';

import adminService from '../services/adminService';
import { formatDate, formatDateTimeShort } from '../utils/dateUtils';
import { formatMoney } from '../utils/formatMoney';
import { apiErrorCode, apiErrorDetails, extractApiErrorMessage } from '../utils/apiError';
import { linkedId, withoutParam } from '../utils/linkParams';
import OfficeReasonModal from '../components/staff/OfficeReasonModal';
import { vanLabel } from '../components/vanStock/vanLabel';

const { Text } = Typography;

// Page 1 of size 1 is enough: only the `total` is read, for the Bottle Transfers tab badge.
const DISPUTED_COUNT_PARAMS = { status: 'disputed', page: 1, per_page: 1 };

const TABS = ['balances', 'ledger', 'fines', 'sessions', 'transfers'];

const EVENT_TYPE_COLORS = {
  delivery: 'blue',
  return_on_delivery: 'green',
  standalone_collection: 'cyan',
  admin_adjustment: 'purple',
  fine_issued: 'red',
  fine_reversed: 'orange',
  fine_paid: 'green',
  initial_balance: 'geekblue',
  tryout_transfer: 'lime',
};

// Default (English) labels — also used as the t() defaultValue fallback.
const EVENT_TYPE_LABELS = {
  delivery: 'Delivery',
  return_on_delivery: 'Return (Delivery)',
  standalone_collection: 'Standalone Collection',
  admin_adjustment: 'Admin Adjustment',
  fine_issued: 'Fine Issued',
  fine_reversed: 'Fine Reversed',
  fine_paid: 'Fine Paid',
  initial_balance: 'Initial Balance',
  tryout_transfer: 'Try-out transfer',
};

// Page sizes for the two place-ledger drawers. They are part of each drawer's
// query key (same endpoint, same place, different page size ⇒ different cache
// entry). The place detail drawer shows the default page size (usePageSize).
const LEDGER_DRAWER_PAGE_SIZE = 50;

const FINE_STATUS_COLORS = {
  pending: 'orange',
  invoiced: 'blue',
  paid: 'green',
  waived: 'default',
};

// --- Dashboard Tab ---
const DashboardStats = ({ stats, loading }) => {
  const { t } = useTranslation('bottle_tracking');
  return (
    <Row gutter={[16, 16]}>
      <Col xs={12} sm={6}>
        <Card>
          <Statistic
            title={t('total_bottles_out', { defaultValue: 'Total Bottles Out' })}
            value={stats?.total_bottles_out ?? 0}
            prefix={<ExclamationCircleOutlined />}
          />
        </Card>
      </Col>
      <Col xs={12} sm={6}>
        <Card>
          <Statistic
            title={t('places_with_balance', { defaultValue: 'Places with Balance' })}
            value={stats?.places_with_balance ?? 0}
          />
        </Card>
      </Col>
      <Col xs={12} sm={6}>
        <Card>
          <Statistic
            title={t('active_fines', { defaultValue: 'Active Fines' })}
            value={stats?.active_fines ?? 0}
            prefix={<WarningOutlined />}
            valueStyle={stats?.active_fines > 0 ? { color: '#cf1322' } : undefined}
          />
        </Card>
      </Col>
      <Col xs={12} sm={6}>
        <Card>
          <Statistic
            title={t('total_fine_amount', { defaultValue: 'Total Fine Amount' })}
            value={formatMoney(stats?.total_fine_amount ?? 0)}
            prefix={<DollarOutlined />}
          />
        </Card>
      </Col>
    </Row>
  );
};

// --- Place picker for the write modals (Adjust / Initial Balance / Fine) ---
//
// There is no customer field here on purpose. An admin adjusts a PLACE, not a
// member: `bottle_balances` has no `user_id` column, so a shared place's bottles
// are one pool with no coworker slices, and the audit stamp the ledger still
// needs is derived server-side from the place's representative address. Asking
// "which coworker?" would be a choice with no consequence — and a choice with no
// consequence still reads to an admin as if it had one.

/** One option per PLACE, folded from the per-address search hits.
 *
 * `GET /admin/addresses/search` answers per ADDRESS, so a shared place comes
 * back once per member. Offering those separately would put the deleted coworker
 * choice straight back on screen, so they collapse to a single option keyed by
 * `address_group_id` and valued with the LOWEST member id present — matching the
 * backend's representative-address rule, though any member id resolves to the
 * same place.
 */
export const foldSearchHitsToPlaces = (hits) => {
  const byPlace = new Map();
  (hits || []).forEach((hit) => {
    const key = hit.address_group_id != null ? `group:${hit.address_group_id}` : `addr:${hit.address_id}`;
    const kept = byPlace.get(key);
    if (!kept || hit.address_id < kept.address_id) byPlace.set(key, hit);
  });
  return [...byPlace.values()];
};

const PlaceField = ({ onSelect }) => {
  const { t } = useTranslation('bottle_tracking');
  const [searchTerm, setSearchTerm] = useState('');
  const debounceRef = useRef();

  // `exclude_grouped` defaults to TRUE on this endpoint (it was built for the
  // place-group picker, which must not offer an already-grouped address). Here
  // the opposite is needed: a grouped address IS a shared place, and excluding
  // them would make every shared place unreachable from these modals.
  const { data, isFetching } = useQuery({
    queryKey: ['bottle-place-search', searchTerm],
    queryFn: () => adminService.searchAddresses(searchTerm, false),
    enabled: searchTerm.length >= 2,
    placeholderData: keepPreviousData,
  });

  const options = useMemo(() => {
    const places = foldSearchHitsToPlaces(data?.data?.addresses || []);
    return places.map((place) => {
      const where = [place.title, place.full_address].filter(Boolean).join(', ') || `Address #${place.address_id}`;
      if (place.address_group_id != null) {
        return { value: place.address_id, label: `${where} — ${t('shared_place_tag', { defaultValue: 'shared place' })}`, place };
      }
      const owner = place.owner || {};
      const who = [owner.first_name, owner.last_name].filter(Boolean).join(' ').trim();
      return {
        value: place.address_id,
        label: [[who, owner.phone].filter(Boolean).join(' · '), where].filter(Boolean).join(' — '),
        place,
      };
    });
  }, [data, t]);

  const handleSearch = (val) => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => setSearchTerm(val.trim()), 300);
  };

  return (
    <Form.Item
      name="address_id"
      label={t('place', { defaultValue: 'Place' })}
      rules={[{ required: true, message: t('select_place_required', { defaultValue: 'Select a place' }) }]}
    >
      <Select
        showSearch
        placeholder={t('search_place_placeholder', { defaultValue: 'Search by phone, name, or address' })}
        filterOption={false}
        onSearch={handleSearch}
        loading={isFetching}
        options={options}
        onChange={(_value, option) => onSelect && onSelect(option?.place || null)}
        notFoundContent={searchTerm.length < 2 ? t('type_at_least_2_chars', { defaultValue: 'Type at least 2 characters' }) : (isFetching ? t('searching', { defaultValue: 'Searching…' }) : t('no_matches', { defaultValue: 'No matches' }))}
      />
    </Form.Item>
  );
};

// THE rule for turning a balance row into the address id every write/read
// route takes. A shared place has `address_id === null`
// (`ck_bottle_balance_scope`), so `representative_address_id` — any member
// address, which the backend expands back to the whole place — is the only id
// there is to send. Solo places carry `address_id` and no group.
//
// One exported helper, because the row actions and the write-modal prefill both
// need it and two hand-written copies of "which id represents this place" can
// drift apart into a shared place that opens the right drawer but writes to the
// wrong scope.
export const placeAddressIdOf = (record) =>
  record.address_id ?? record.representative_address_id;

// Prefill helper for the place write modals (Adjust / Initial Balance / Fine).
// A balance row is a PLACE, so the address is the whole of the prefill — there
// is no member to seed. (This used to write `user_id: undefined` FIRST, because
// the old customer picker wiped `address_id` on every user change — hazard H8.
// That control is gone, and so is the ordering hazard.)
export const prefillPlaceWriteForm = (form, record) => {
  form.setFieldValue('address_id', placeAddressIdOf(record));
};

// Shows the picked place's balance beneath the place field in the Fine modal.
// There is one pool per place, so this single number is what an admin judges a
// shortage against. Keyed off the picked place's own record (its owner is a
// lookup key for the existing per-customer summary endpoint, not a member the
// admin chose — the fine is still issued against the place).
const FineBalanceContext = ({ place }) => {
  const { t } = useTranslation('bottle_tracking');
  const ownerId = place?.owner?.id;
  const addressId = place?.address_id;

  const { data: balancesData } = useQuery({
    queryKey: ['bottle-fine-balance-context', ownerId],
    queryFn: () => adminService.getCustomerPlaceSummary(ownerId),
    enabled: Boolean(ownerId && addressId),
  });

  const addr = (balancesData?.data?.addresses || []).find((a) => a.address_id === addressId);
  if (!addr) return null;

  return (
    <Space direction="vertical" size={2} style={{ display: 'block', marginBottom: 16 }}>
      <Text>
        {t('balance_label', { defaultValue: 'Balance' })}: {addr.place_balance ?? 0}
        {addr.is_grouped && <Tag color="purple" style={{ marginLeft: 8 }}>{t('grouped_tag', { defaultValue: 'grouped' })}</Tag>}
      </Text>
    </Space>
  );
};

// --- Main Component ---
// The refusal the Resolve modal explains itself (named in the request's handledErrorCodes).
const RESOLVE_CO_DRIVING_CODE = 'BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE';

// The refusals of the two office actions (spec 2026-12-16 §5.4) that their modal explains itself, named in each
// request's handledErrorCodes. The backend's sentence for the stops speaks to the driver, so the page words its own.
const CANCEL_TRANSFER_HANDLED = { handledErrorCodes: ['BOTTLE_TRANSFER_NOT_PENDING'] };
const TAKE_OFF_HANDLED = {
  handledErrorCodes: ['BOTTLE_SESSION_LEAVE_HAS_PROMISED_STOPS', 'BOTTLE_SESSION_MEMBERSHIP_NOT_FOUND'],
};

// Null for any other failure: api.js has already shown it.
const officeRefusalText = (t, error) => {
  switch (apiErrorCode(error)) {
    case 'BOTTLE_TRANSFER_NOT_PENDING':
      return t('transfer_not_pending', { defaultValue: 'This transfer is no longer waiting. The list is up to date now.' });
    case 'BOTTLE_SESSION_LEAVE_HAS_PROMISED_STOPS':
      return t('take_off_has_stops', {
        defaultValue: '{{n}} stops of this driver are on the way. Finish them or give them to another driver first.',
        n: apiErrorDetails(error)?.count,
      });
    case 'BOTTLE_SESSION_MEMBERSHIP_NOT_FOUND':
      return t('take_off_not_member', { defaultValue: 'This driver is no longer on this trip' });
    default:
      return null;
  }
};

// A person in a sentence: his name, else his phone, else `#id`; never blank.
const personLabel = (name, phone, id) => name || phone || `#${id}`;

// The name of a trip or transfer line: its product's, or `#id` when the product row has no name.
const lineName = (line) => line.product_name || `#${line.product_id}`;

// Which column group a trip line belongs to: its product, or, for the returnable line when no single returnable
// product names it (`product_id` null), the name the backend gives that line.
const lineKey = (line) => (line.product_id != null ? `id:${line.product_id}` : `name:${lineName(line)}`);

// The trip's water products across the rows' `lines`, returnable first: the page re-derives no figure, it only
// lists which lines exist so each gets its columns.
const tripProducts = (rows) => {
  const byKey = new Map();
  (rows || []).forEach((row) => (row.lines || []).forEach((l) => {
    const key = lineKey(l);
    if (!byKey.has(key)) {
      byKey.set(key, { key, id: l.product_id, name: lineName(l), returnable: Boolean(l.returnable) });
    }
  }));
  return [...byKey.values()].sort((x, y) => (Number(y.returnable) - Number(x.returnable)) || ((x.id ?? 0) - (y.id ?? 0)));
};

// The lines a force-close answers: the ones the backend says the close asks (`asked_at_close`), one number each.
// A line without a product id (an old returnable tally with no returnable product left) cannot be answered.
const forceCloseLines = (trip) => (trip?.lines || []).filter((l) => l.asked_at_close && l.product_id != null);

const tripLineOf = (row, key) => (row.lines || []).find((l) => lineKey(l) === key);

const DiscrepancyTag = ({ value }) => <Tag color={value === 0 ? 'green' : 'red'}>{value === 0 ? '✓ 0' : value}</Tag>;

// One antd column group per product of the page's trips (returnable first), titled by the product's name. The
// returnable group also has the empties on board; its Returned and Diff are the combined full + empty figures the
// backend publishes. A trip without the product shows a dash in every cell of its group.
const tripLineColumns = (sessions, t) => tripProducts(sessions).map(({ key: groupKey, name, returnable }) => {
  const cell = (read, tag) => (_, row) => {
    const line = tripLineOf(row, groupKey);
    const v = line ? read(line) : null;
    if (v == null) return '—';
    return tag ? <DiscrepancyTag value={v} /> : v;
  };
  const column = (key, title, read, tag = false) => ({
    title, key: `line_${groupKey}_${key}`, align: 'right', render: cell(read, tag),
  });
  return {
    title: name,
    key: `line_${groupKey}`,
    children: [
      column('loaded', t('trip_col_loaded', { defaultValue: 'Loaded' }), (l) => l.loaded),
      column('delivered', t('trip_col_delivered', { defaultValue: 'Delivered' }), (l) => l.delivered),
      column('on_board', t('trip_col_on_board', { defaultValue: 'On board' }), (l) => l.on_board),
      ...(returnable ? [column('empties', t('trip_col_empties', { defaultValue: 'Empties' }), (l) => l.empties?.on_board)] : []),
      column(
        'returned',
        returnable
          ? (
            <Tooltip title={t('trip_col_returned_tooltip', { defaultValue: 'full + empty' })}>
              <span>{t('trip_col_returned', { defaultValue: 'Returned' })}</span>
            </Tooltip>
          )
          : t('trip_col_returned', { defaultValue: 'Returned' }),
        (l) => l.returned,
      ),
      column('discrepancy', t('trip_col_discrepancy', { defaultValue: 'Diff' }), (l) => l.discrepancy, true),
    ],
  };
});

// One unit line of a transfer: what the sender declared, the receiver counted and the admin resolved.
const transferUnitSummary = (t, u) => t('transfer_unit_summary', {
  defaultValue: '{{product}}: declared {{declared}}, counted {{confirmed}}, resolved {{resolved}}',
  product: lineName(u),
  declared: u.declared,
  confirmed: u.confirmed ?? '—',
  resolved: u.resolved ?? '—',
});

// Name of a transfer line: the product's (the full line too); a push from before the deploy has no full line
// name and reads Full bottles.
const transferLineLabel = (t, line) => {
  if (line.kind === 'full' && !line.product_name) return t('line_full', { defaultValue: 'Full bottles' });
  return lineName(line);
};

// The empties row of a transfer's full line, from its nested `empties` (R2: the empties belong to the returnable
// product, so the row carries that line's product).
const fullEmptiesRow = (full) => ({
  ...full.empties, kind: 'full_empties', product_id: full.product_id, product_name: full.product_name,
});

// The lines the Transfers tab and the drawer list: the asked non-empty lines in order, and right after the full
// line its empties row when `full.empties.asked`. The standalone `kind: "empty"` entry is a skew alias and is not
// read. The page judges no line by its numbers.
const transferWaterLines = (transfer) => (transfer.lines || [])
  .filter((l) => l.kind !== 'empty')
  .flatMap((l) => {
    const rows = l.asked ? [l] : [];
    if (l.kind === 'full' && l.empties?.asked) rows.push(fullEmptiesRow(l));
    return rows;
  });

// "{product} (full)" / "{product} (empties)" for a returnable product's two rows; other lines keep their name. A
// full line with no name at all (a payload from before the line was named) reads Full bottles, and its empties
// Empties beside it.
const transferRowLabel = (t, line) => {
  if (line.kind === 'full_empties') {
    if (!line.product_name) return t('line_empty', { defaultValue: 'Empties' });
    return t('transfer_line_empty', { defaultValue: '{{product}} (empties)', product: lineName(line) });
  }
  if (line.kind === 'full' && line.product_name) {
    return t('transfer_line_full', { defaultValue: '{{product}} (full)', product: lineName(line) });
  }
  return transferLineLabel(t, line);
};

// What Resolve offers (Q2): only the transfer's asked lines, one box each, the empties right under their full
// bottles (`boxes`: the form field and the line that names it). The backend publishes `asked`; the page decides
// nothing. An asked full line with no single returnable product cannot be named in `resolvedLines`, so that transfer
// keeps the old body (resolvedFull / resolvedEmpty / resolvedUnits); its two bottle boxes are still named by the
// full line and that line's empties.
const resolveLinesOf = (transfer) => {
  const lines = transfer?.lines || [];
  const asked = lines.filter((l) => l.kind !== 'empty' && l.asked);
  const full = lines.find((l) => l.kind === 'full');
  const legacy = asked.some((l) => l.kind === 'full' && l.product_id == null);
  const boxes = legacy
    ? [
      { name: 'resolvedFull', line: full },
      { name: 'resolvedEmpty', line: fullEmptiesRow(full) },
      ...(transfer.units || []).map((u) => ({ name: `resolved_unit_${u.product_id}`, line: u })),
    ]
    : transferWaterLines({ lines }).map((l) => ({
      name: l.kind === 'full_empties' ? 'resolvedEmpty' : `resolved_line_${l.product_id}`,
      line: l,
    }));
  return {
    legacy,
    water: asked,
    empties: full?.empties?.asked ? fullEmptiesRow(full) : null,
    boxes,
  };
};

// A rejected transfer: the receiver refused it, or the office cancelled it (`cancelled_by_office`), then who and why.
const RejectedStatus = ({ transfer, withTime = false }) => {
  const { t } = useTranslation('bottle_tracking');
  if (transfer.cancelled_by_office) {
    return (
      <>
        <Tag color="orange">{t('office_cancelled', { defaultValue: 'Cancelled by the office' })}</Tag>
        <Text type="secondary" style={{ display: 'block' }}>
          {t('office_cancelled_by', {
            defaultValue: 'Cancelled by the office: {{name}}. {{reason}}',
            name: transfer.resolved_by_name,
            reason: transfer.resolution_notes,
          })}
        </Text>
      </>
    );
  }
  return (
    <>
      <Tag color="orange">{t('transfer_status_rejected', { defaultValue: 'Rejected' })}</Tag>
      {withTime && transfer.rejected_at && (
        <Text type="secondary" style={{ display: 'block' }}>
          {t('rejected_at', { defaultValue: 'Rejected at' })} {formatDateTimeShort(transfer.rejected_at)}
        </Text>
      )}
    </>
  );
};

const BottleTracking = () => {
  const defaultPageSize = usePageSize();
  const { t } = useTranslation('bottle_tracking');
  // eslint-disable-next-line security/detect-object-injection
  const eventTypeLabel = (val) => t(`event_${val}`, { defaultValue: EVENT_TYPE_LABELS[val] || val });

  // A try-out transfer row names its try-out and links to that try-out's drawer.
  const renderEventCell = (val, record) => (
    <>
      {/* eslint-disable-next-line security/detect-object-injection */}
      <Tag color={EVENT_TYPE_COLORS[val] || 'default'}>
        {eventTypeLabel(val)}
      </Tag>
      {record?.entry_metadata?.tryout_id ? (
        <Link to={`/tryouts?${TRYOUT_LINK_PARAM}=${record.entry_metadata.tryout_id}`}>
          {record.entry_metadata.tryout_number || `#${record.entry_metadata.tryout_id}`}
        </Link>
      ) : null}
      {record?.entry_metadata?.driver_name ? (
        <div>
          <Text type="secondary">
            {t('ledger_driver', { defaultValue: 'Driver: {{name}}', name: record.entry_metadata.driver_name })}
          </Text>
        </div>
      ) : null}
    </>
  );

  const queryClient = useQueryClient();
  // The tab and the one driver whose trips and transfers are listed live in the URL (`?tab=sessions&driver=<users.id>`),
  // so a staff page can link to them.
  const [searchParams, setSearchParams] = useSearchParams();
  const activeTab = TABS.includes(searchParams.get('tab')) ? searchParams.get('tab') : 'balances';
  const setActiveTab = (key) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', key);
    setSearchParams(next);
  };
  const driverId = linkedId(searchParams, 'driver');

  // Balances state
  const [balanceSearch, setBalanceSearch] = useState('');
  const [balanceMinBalance, setBalanceMinBalance] = useState();
  const [balancePagination, setBalancePagination] = useState({ page: 1, per_page: defaultPageSize });

  // Ledger state
  const [ledgerEventType, setLedgerEventType] = useState();
  const [ledgerPagination, setLedgerPagination] = useState({ page: 1, per_page: defaultPageSize });

  // Fines state
  const [fineStatus, setFineStatus] = useState();
  const [finePagination, setFinePagination] = useState({ page: 1, per_page: defaultPageSize });

  // Sessions state
  const [sessionPagination, setSessionPagination] = useState({ page: 1, per_page: defaultPageSize });
  const [sessionStatusFilter, setSessionStatusFilter] = useState();
  const [sessionOnlyDiscrepancies, setSessionOnlyDiscrepancies] = useState(false);
  const [sessionDetailOpen, setSessionDetailOpen] = useState(false);
  const [sessionDetailTarget, setSessionDetailTarget] = useState(null);
  const [forceCloseOpen, setForceCloseOpen] = useState(false);
  const [forceCloseTarget, setForceCloseTarget] = useState(null);
  const [forceCloseForm] = Form.useForm();

  // Transfers state
  const [transferPagination, setTransferPagination] = useState({ page: 1, per_page: defaultPageSize });
  const [transferStatusFilter, setTransferStatusFilter] = useState();
  const [resolveOpen, setResolveOpen] = useState(false);
  const [resolveTarget, setResolveTarget] = useState(null);
  const resolveShape = resolveLinesOf(resolveTarget);

  // The office's two actions: the pending transfer being cancelled, the co-driver being taken off the open trip.
  const [cancelTransferTarget, setCancelTransferTarget] = useState(null);
  const [takeOffTarget, setTakeOffTarget] = useState(null);
  const [resolveForm] = Form.useForm();

  // Modals
  const [adjustmentOpen, setAdjustmentOpen] = useState(false);
  const [initialBalanceOpen, setInitialBalanceOpen] = useState(false);
  const [fineCreateOpen, setFineCreateOpen] = useState(false);
  // The place record behind the fine form's picked address — its balance is the
  // context an admin judges a shortage against. Form state holds the address id;
  // this holds the rest of the row so the readout needs no second lookup.
  const [finePlace, setFinePlace] = useState(null);
  const [ledgerDrawerOpen, setLedgerDrawerOpen] = useState(false);
  const [ledgerDrawerTarget, setLedgerDrawerTarget] = useState(null);
  const [placeDetailOpen, setPlaceDetailOpen] = useState(false);
  const [placeDetailTarget, setPlaceDetailTarget] = useState(null);

  // One idempotency key per opening of the Adjust dialog: a retry or double-click re-sends the SAME key (the
  // server replays instead of double-writing); closing and reopening mints a fresh one.
  const adjustmentKeyRef = useRef(null);
  useEffect(() => {
    if (adjustmentOpen) adjustmentKeyRef.current = crypto.randomUUID();
  }, [adjustmentOpen]);

  // Forms
  const [adjustmentForm] = Form.useForm();
  const [initialBalanceForm] = Form.useForm();
  const [fineForm] = Form.useForm();

  // --- Queries ---
  const { data: adjustmentDriversData } = useQuery({
    queryKey: ['bottle-adjustment-drivers'],
    queryFn: () => adminService.getAdjustmentDrivers(),
    enabled: adjustmentOpen,
  });
  // `name` is the backend's one display rule for the driver (full name, else phone), the same the ledger row stores.
  const adjustmentDriverOptions = (adjustmentDriversData?.data?.items || []).map((d) => ({
    value: d.driver_user_id,
    label: `${d.name} — ${t('adjust_driver_trip', { defaultValue: 'trip' })} ${d.session_ref}${
      d.role === 'co_driver' ? ` (${t('adjust_driver_co_driver', { defaultValue: 'co-driver' })})` : ''
    }`,
  }));

  const { data: dashboardData, isLoading: dashboardLoading } = useQuery({
    queryKey: ['bottle-dashboard'],
    queryFn: () => adminService.getBottleDashboard(),
    staleTime: 30_000,
  });

  const balanceFilters = useMemo(
    () => ({
      page: balancePagination.page,
      per_page: balancePagination.per_page,
      search: balanceSearch || undefined,
      min_balance: balanceMinBalance || undefined,
    }),
    [balancePagination, balanceSearch, balanceMinBalance]
  );

  const { data: balancesData, isLoading: balancesLoading } = useQuery({
    queryKey: ['bottle-balances', balanceFilters],
    queryFn: () => adminService.getBottleBalances(balanceFilters),
    placeholderData: keepPreviousData,
  });

  const ledgerFilters = useMemo(
    () => ({
      page: ledgerPagination.page,
      per_page: ledgerPagination.per_page,
      event_type: ledgerEventType || undefined,
    }),
    [ledgerPagination, ledgerEventType]
  );

  const { data: ledgerData, isLoading: ledgerLoading } = useQuery({
    queryKey: ['bottle-ledger', ledgerFilters],
    queryFn: () => adminService.getBottleLedger(ledgerFilters),
    placeholderData: keepPreviousData,
    enabled: activeTab === 'ledger',
  });

  const fineFilters = useMemo(
    () => ({
      page: finePagination.page,
      per_page: finePagination.per_page,
      status: fineStatus || undefined,
    }),
    [finePagination, fineStatus]
  );

  const { data: finesData, isLoading: finesLoading } = useQuery({
    queryKey: ['bottle-fines', fineFilters],
    queryFn: () => adminService.getBottleFines(fineFilters),
    placeholderData: keepPreviousData,
    enabled: activeTab === 'fines',
  });

  const sessionFilters = useMemo(
    () => ({
      page: sessionPagination.page,
      per_page: sessionPagination.per_page,
      status: sessionStatusFilter || undefined,
      only_discrepancies: sessionOnlyDiscrepancies || undefined,
      driver_user_id: driverId || undefined,
    }),
    [sessionPagination, sessionStatusFilter, sessionOnlyDiscrepancies, driverId]
  );

  const { data: sessionsData, isLoading: sessionsLoading } = useQuery({
    queryKey: ['bottle-sessions', sessionFilters],
    queryFn: () => adminService.getBottleSessions(sessionFilters),
    placeholderData: keepPreviousData,
    enabled: activeTab === 'sessions',
  });

  const { data: sessionDetailData, isLoading: sessionDetailLoading } = useQuery({
    queryKey: ['bottle-session-detail', sessionDetailTarget],
    queryFn: () => adminService.getBottleSession(sessionDetailTarget),
    enabled: Boolean(sessionDetailTarget),
  });

  const transferFilters = useMemo(
    () => ({
      page: transferPagination.page,
      per_page: transferPagination.per_page,
      status: transferStatusFilter || undefined,
      driver_user_id: driverId || undefined,
    }),
    [transferPagination, transferStatusFilter, driverId]
  );

  // The Bottle Transfers tab label carries the disputed total, so an admin learns of a dispute without opening
  // the tab. Its key starts with 'bottle-transfers' so the resolve mutation's invalidation refreshes it.
  const { data: disputedTransfersData } = useQuery({
    queryKey: ['bottle-transfers', 'disputed-count'],
    queryFn: () => adminService.getBottleTransfers(DISPUTED_COUNT_PARAMS),
  });

  const { data: transfersData, isLoading: transfersLoading } = useQuery({
    queryKey: ['bottle-transfers', transferFilters],
    queryFn: () => adminService.getBottleTransfers(transferFilters),
    placeholderData: keepPreviousData,
    enabled: activeTab === 'transfers',
  });

  // Ledger drawer query — a place's ledger is address-keyed; the backend
  // expands any member address back to the whole place.
  //
  // Both drawers below read the SAME place through the SAME endpoint, only at
  // different page sizes, so `per_page` is part of the query key: on one shared
  // key React Query would dedupe the in-flight fetch and whichever drawer
  // mounted second would silently render the other's page size.
  const { data: addressLedgerData, isLoading: addressLedgerLoading } = useQuery({
    queryKey: ['bottle-place-ledger', ledgerDrawerTarget?.address_id, LEDGER_DRAWER_PAGE_SIZE],

    queryFn: () => adminService.getPlaceBottleLedger(
      ledgerDrawerTarget.address_id,
      { per_page: LEDGER_DRAWER_PAGE_SIZE }
    ),

    enabled: Boolean(ledgerDrawerTarget?.address_id),
  });

  // Place detail drawer: one pool + that place's own ledger. A balance row has
  // no `user_id` (BLOCKER-2) and nothing user-keyed may hang off it, so the
  // drawer renders the row it was opened from plus the PLACE ledger.
  // `getClusterBottleLedger` — the people axis — is deliberately not used here:
  // it heads a cluster-scoped table with a place total, so for unlinked
  // coworkers it showed "7 at this place" above a ledger that summed to 6.
  const { data: placeLedgerData, isLoading: placeLedgerLoading } = useQuery({
    queryKey: ['bottle-place-ledger', placeDetailTarget?.address_id, defaultPageSize],

    queryFn: () => adminService.getPlaceBottleLedger(
      placeDetailTarget.address_id,
      { per_page: defaultPageSize }
    ),

    enabled: Boolean(placeDetailOpen && placeDetailTarget?.address_id),
  });

  const dashboard = dashboardData?.data || {};
  const balances = balancesData?.data?.items || balancesData?.data || [];
  const balancesTotal = balancesData?.data?.total || balances.length;
  const ledgerEntries = ledgerData?.data?.items || ledgerData?.data || [];
  const ledgerTotal = ledgerData?.data?.total || ledgerEntries.length;
  const fines = finesData?.data?.items || finesData?.data || [];
  const finesTotal = finesData?.data?.total || fines.length;
  const sessions = sessionsData?.data?.items || sessionsData?.data || [];
  const sessionsTotal = sessionsData?.data?.total || sessions.length;
  const sessionDetail = sessionDetailData?.data || null;

  const transfers = transfersData?.data?.items || transfersData?.data || [];

  const transfersTotal = transfersData?.data?.total || transfers.length;
  const disputedTransfersTotal = disputedTransfersData?.data?.total || 0;

  const refreshAll = () => {
    queryClient.invalidateQueries({
      queryKey: ['bottle-dashboard'],
    });
    queryClient.invalidateQueries({
      queryKey: ['bottle-balances'],
    });
    queryClient.invalidateQueries({
      queryKey: ['bottle-ledger'],
    });
    queryClient.invalidateQueries({
      queryKey: ['bottle-fines'],
    });
    queryClient.invalidateQueries({
      queryKey: ['bottle-sessions'],
    });
    queryClient.invalidateQueries({
      queryKey: ['bottle-transfers'],
    });
  };

  // What an office cancel or a Take off changes, read again after a success and after a refusal.
  const refreshAfterOfficeAction = () => {
    queryClient.invalidateQueries({ queryKey: ['bottle-transfers'] });
    queryClient.invalidateQueries({ queryKey: ['bottle-sessions'] });
    queryClient.invalidateQueries({ queryKey: ['bottle-session-detail'] });
  };

  // --- Mutations ---
  const adjustmentMutation = useMutation({
    mutationFn: ({ driver_user_id: driverUserId, ...values }) =>
      adminService.createBottleAdjustment({
        ...values,
        ...(driverUserId ? { driver_user_id: driverUserId } : {}),
        idempotency_key: adjustmentKeyRef.current,
      }),

    onSuccess: () => {
      message.success(t('balance_adjusted', { defaultValue: 'Balance adjusted' }));
      setAdjustmentOpen(false);
      adjustmentForm.resetFields();
      refreshAll();
    },

    // Braces matter: message.error() returns a thenable that resolves when the toast closes, and react-query
    // awaits onError's result, which would keep the dialog's OK button loading (and a retry blocked) for ~3s.
    onError: (err) => {
      message.error(extractApiErrorMessage(err, t('adjust_failed', { defaultValue: 'Failed to adjust balance' })));
    },
  });

  const initialBalanceMutation = useMutation({
    mutationFn: (data) => adminService.setBottleInitialBalance(data),

    onSuccess: () => {
      message.success(t('initial_balance_set', { defaultValue: 'Initial balance set' }));
      setInitialBalanceOpen(false);
      initialBalanceForm.resetFields();
      refreshAll();
    },

    onError: (err) => message.error(err?.response?.data?.error || t('initial_balance_failed', { defaultValue: 'Failed to set initial balance' })),
  });

  const fineCreateMutation = useMutation({
    mutationFn: (data) => adminService.createBottleFine(data),

    onSuccess: () => {
      message.success(t('fine_created', { defaultValue: 'Fine created' }));
      setFineCreateOpen(false);
      fineForm.resetFields();
      setFinePlace(null);
      refreshAll();
    },

    onError: (err) => message.error(err?.response?.data?.error || t('fine_create_failed', { defaultValue: 'Failed to create fine' })),
  });

  const fineUpdateMutation = useMutation({
    mutationFn: ({ fineId, data }) => adminService.updateBottleFine(fineId, data),

    onSuccess: () => {
      message.success(t('fine_updated_msg', { defaultValue: 'Fine updated' }));
      refreshAll();
    },

    onError: (err) => message.error(err?.response?.data?.error || t('fine_update_failed', { defaultValue: 'Failed to update fine' })),
  });

  const reconcileMutation = useMutation({
    mutationFn: ({ addressId }) => adminService.reconcileBottleBalance(addressId),

    onSuccess: (res) => {
      // `reconcile_balance` returns `discrepancy` — `difference` was never a
      // backend key, so this warning branch had never once fired.
      const diff = res?.data?.discrepancy;
      if (diff && diff !== 0) {
        message.warning(t('reconciled_corrected', { diff, defaultValue: 'Reconciled — balance corrected by {{diff}}' }));
      } else {
        message.success(t('balance_consistent', { defaultValue: 'Balance is consistent' }));
      }
      refreshAll();
    },

    onError: (err) => message.error(err?.response?.data?.error || t('reconcile_failed', { defaultValue: 'Reconciliation failed' })),
  });

  const forceCloseMutation = useMutation({
    mutationFn: ({ sessionId, data }) => adminService.forceCloseBottleSession(sessionId, data),

    onSuccess: () => {
      message.success(t('session_force_closed', { defaultValue: 'Trip force-closed' }));
      setForceCloseOpen(false);
      setForceCloseTarget(null);
      forceCloseForm.resetFields();
      queryClient.invalidateQueries({
        queryKey: ['bottle-sessions'],
      });
    },

    onError: (err) => message.error(err?.response?.data?.error || t('force_close_failed', { defaultValue: 'Failed to force-close trip' })),
  });

  const resolveTransferMutation = useMutation({
    mutationFn: ({ transferId, data }) => adminService.resolveBottleTransferDispute(transferId, data, {
      handledErrorCodes: [RESOLVE_CO_DRIVING_CODE],
    }),

    onSuccess: () => {
      message.success(t('transfer_resolved', { defaultValue: 'Transfer dispute resolved' }));
      setResolveOpen(false);
      setResolveTarget(null);
      resolveForm.resetFields();
      queryClient.invalidateQueries({
        queryKey: ['bottle-transfers'],
      });
      queryClient.invalidateQueries({
        queryKey: ['bottle-sessions'],
      });
    },

    onError: (err) => {
      // The receiver co-drives another driver's trip: nothing was written, the modal stays open.
      if (apiErrorCode(err) === RESOLVE_CO_DRIVING_CODE) {
        message.error(t('resolve_receiver_co_driving', {
          defaultValue: "This driver is on {{owner}}'s trip right now. Resolve this transfer after that trip ends.",
          // @handle_api_exception puts `details` at the top of the body.
          owner: err?.response?.data?.details?.owner_name,
        }));
        return;
      }
      message.error(err?.response?.data?.error || t('resolve_failed', { defaultValue: 'Failed to resolve dispute' }));
    },
  });

  // --- Balance columns ---
  const balanceColumns = [
    {
      // A balance row is a PLACE (the address group when grouped, else the
      // address), so it has a label and members — never a single owner.
      title: t('place', { defaultValue: 'Place' }),
      key: 'place',
      render: (_, record) => (
        <Space direction="vertical" size={0}>
          <Space size={4}>
            <Text strong>{record.place_label}</Text>
            {record.is_shared_place && (
              <Tag color="purple">{t('shared_place_tag', { defaultValue: 'shared place' })}</Tag>
            )}
          </Space>
          <Text type="secondary">{(record.member_names || []).join(', ')}</Text>
        </Space>
      ),
    },
    {
      title: t('address', { defaultValue: 'Address' }),
      key: 'address',
      // A shared place spans several addresses and the serializer only carries
      // address details for solo rows, so there is nothing to name here.
      render: (_, record) => (
        record.is_shared_place ? '—' : (record.full_address || record.address_title || '—')
      ),
    },
    {
      title: t('balance', { defaultValue: 'Balance' }),
      dataIndex: 'balance',
      key: 'balance',
      sorter: (a, b) => (a.balance || 0) - (b.balance || 0),
      render: (val) => {
        const num = Number(val) || 0;
        return (
          <Text strong style={num > 0 ? { color: '#cf1322' } : undefined}>
            {num}
          </Text>
        );
      },
    },
    {
      title: t('last_delivery', { defaultValue: 'Last Delivery' }),
      dataIndex: 'last_delivery_at',
      key: 'last_delivery_at',
      render: (val) => (val ? formatDateTimeShort(val) : '—'),
    },
    {
      title: t('last_return', { defaultValue: 'Last Return' }),
      dataIndex: 'last_return_at',
      key: 'last_return_at',
      render: (val) => (val ? formatDateTimeShort(val) : '—'),
    },
    {
      title: t('actions', { defaultValue: 'Actions' }),
      key: 'actions',
      // Every action is address-keyed; `placeAddressIdOf` is the single rule for
      // which id represents this place (see its definition above).
      render: (_, record) => {
        const placeAddressId = placeAddressIdOf(record);
        return (
          <Space>
            <Button
              size="small"
              icon={<AuditOutlined />}
              onClick={() => {
                setPlaceDetailTarget({
                  address_id: placeAddressId,
                  address_group_id: record.address_group_id,
                  place_label: record.place_label,
                  member_names: record.member_names,
                  member_address_ids: record.member_address_ids,
                  is_shared_place: record.is_shared_place,
                  balance: record.balance,
                });
                setPlaceDetailOpen(true);
              }}
            >
              {t('details_button', { defaultValue: 'Details' })}
            </Button>
            <Button
              size="small"
              icon={<EyeOutlined />}
              onClick={() => {
                setLedgerDrawerTarget({ address_id: placeAddressId, place_label: record.place_label });
                setLedgerDrawerOpen(true);
              }}
            >
              {t('ledger_button', { defaultValue: 'Ledger' })}
            </Button>
            <Button
              size="small"
              icon={<EditOutlined />}
              onClick={() => {
                prefillPlaceWriteForm(adjustmentForm, record);
                setAdjustmentOpen(true);
              }}
            >
              {t('adjust_button', { defaultValue: 'Adjust' })}
            </Button>
            <Button
              size="small"
              icon={<SyncOutlined />}
              loading={reconcileMutation.isPending}
              // A group whose every member address has been deleted leaves no
              // id to send; without this the POST goes to `/reconcile/undefined`.
              disabled={!placeAddressId}
              onClick={() => reconcileMutation.mutate({ addressId: placeAddressId })}
            >
              {t('reconcile_button', { defaultValue: 'Reconcile' })}
            </Button>
          </Space>
        );
      },
    },
  ];

  // --- Ledger columns ---
  const ledgerColumns = [
    {
      title: t('date', { defaultValue: 'Date' }),
      dataIndex: 'occurred_at',
      key: 'occurred_at',
      render: (val) => (val ? formatDateTimeShort(val) : '—'),
      width: 160,
    },
    {
      title: t('customer', { defaultValue: 'Customer' }),
      key: 'customer',
      render: (_, record) => record.customer_name || record.user_name || `User #${record.user_id}`,
    },
    {
      title: t('address', { defaultValue: 'Address' }),
      key: 'address',
      render: (_, record) => record.address_title || `Address #${record.address_id}`,
    },
    {
      title: t('event', { defaultValue: 'Event' }),
      dataIndex: 'event_type',
      key: 'event_type',
      render: renderEventCell,
    },
    {
      title: t('quantity', { defaultValue: 'Quantity' }),
      dataIndex: 'quantity',
      key: 'quantity',
      render: (val) => {
        const num = Number(val) || 0;
        const color = num > 0 ? '#cf1322' : num < 0 ? '#389e0d' : undefined;
        return <Text strong style={{ color }}>{num > 0 ? `+${num}` : num}</Text>;
      },
    },
    // No `balance_after` here: this tab is the UNFILTERED ledger, so
    // consecutive rows belong to different places and the column reads as a
    // running total that never was one.
    {
      title: t('actor', { defaultValue: 'Actor' }),
      key: 'actor',
      render: (_, record) => record.actor_name || record.actor_user_name || '—',
    },
    {
      title: t('notes', { defaultValue: 'Notes' }),
      dataIndex: 'notes',
      key: 'notes',
      ellipsis: true,
    },
  ];

  // --- Fine columns ---
  const fineColumns = [
    {
      title: t('customer', { defaultValue: 'Customer' }),
      key: 'customer',
      render: (_, record) => record.customer_name || record.user_name || `User #${record.user_id}`,
    },
    {
      title: t('quantity', { defaultValue: 'Quantity' }),
      dataIndex: 'quantity',
      key: 'quantity',
    },
    {
      title: t('fine_amount', { defaultValue: 'Fine Amount' }),
      dataIndex: 'fine_amount',
      key: 'fine_amount',
      render: (val) => formatMoney(val),
    },
    {
      title: t('status', { defaultValue: 'Status' }),
      dataIndex: 'status',
      key: 'status',
      render: (val) => (
        // eslint-disable-next-line security/detect-object-injection
        <Tag color={FINE_STATUS_COLORS[val] || 'default'}>
          {(val || '').toUpperCase()}
        </Tag>
      ),
    },
    {
      title: t('issued_by', { defaultValue: 'Issued By' }),
      key: 'issued_by',
      render: (_, record) => record.issued_by_name || '—',
    },
    {
      title: t('issued_at', { defaultValue: 'Issued At' }),
      dataIndex: 'issued_at',
      key: 'issued_at',
      render: (val) => (val ? formatDate(val) : '—'),
    },
    {
      title: t('notes', { defaultValue: 'Notes' }),
      dataIndex: 'notes',
      key: 'notes',
      ellipsis: true,
    },
    {
      title: t('actions', { defaultValue: 'Actions' }),
      key: 'actions',
      render: (_, record) => {
        if (record.status === 'paid' || record.status === 'waived') return null;
        return (
          <Space>
            <Button
              size="small"
              type="primary"
              onClick={() => fineUpdateMutation.mutate({ fineId: record.id, data: { action: 'mark_paid' } })}
              loading={fineUpdateMutation.isPending}
            >
              {t('mark_paid', { defaultValue: 'Mark Paid' })}
            </Button>
            <Button
              size="small"
              danger
              onClick={() => fineUpdateMutation.mutate({ fineId: record.id, data: { action: 'waive', notes: 'Waived by admin' } })}
              loading={fineUpdateMutation.isPending}
            >
              {t('waive', { defaultValue: 'Waive' })}
            </Button>
          </Space>
        );
      },
    },
  ];

  // --- Place ledger columns (Ledger drawer) ---
  const addressLedgerColumns = [
    {
      title: t('date', { defaultValue: 'Date' }),
      dataIndex: 'occurred_at',
      key: 'occurred_at',
      render: (val) => (val ? formatDateTimeShort(val) : '—'),
    },
    {
      // A place's rows come from different people at a shared address, so the
      // ledger keeps names even though the balance above them does not.
      title: t('member', { defaultValue: 'Member' }),
      key: 'member',
      render: (_, record) => record.user_name || `User #${record.user_id}`,
    },
    {
      title: t('event', { defaultValue: 'Event' }),
      dataIndex: 'event_type',
      key: 'event_type',
      render: renderEventCell,
    },
    {
      title: t('qty', { defaultValue: 'Qty' }),
      dataIndex: 'quantity',
      key: 'quantity',
      render: (val) => {
        const num = Number(val) || 0;
        const color = num > 0 ? '#cf1322' : num < 0 ? '#389e0d' : undefined;
        return <Text strong style={{ color }}>{num > 0 ? `+${num}` : num}</Text>;
      },
    },
    {
      // Kept here alone: this drawer paginates ONE place's full ledger, so the
      // running balance is genuinely monotonic down the column.
      title: t('balance_after', { defaultValue: 'Balance After' }),
      dataIndex: 'balance_after',
      key: 'balance_after',
    },
    { title: t('notes', { defaultValue: 'Notes' }), dataIndex: 'notes', key: 'notes', ellipsis: true },
  ];

  // --- Place ledger columns (place detail drawer) — the same place ledger as
  // above, shown as an unpaginated newest-first excerpt beside the place total.
  const placeLedgerColumns = [
    {
      title: t('date', { defaultValue: 'Date' }),
      dataIndex: 'occurred_at',
      key: 'occurred_at',
      render: (val) => (val ? formatDateTimeShort(val) : '—'),
    },
    {
      title: t('member', { defaultValue: 'Member' }),
      key: 'member',
      render: (_, record) => record.user_name || `User #${record.user_id}`,
    },
    {
      title: t('address', { defaultValue: 'Address' }),
      key: 'address',
      render: (_, record) => record.address_title || `Address #${record.address_id}`,
    },
    {
      title: t('event', { defaultValue: 'Event' }),
      dataIndex: 'event_type',
      key: 'event_type',
      render: renderEventCell,
    },
    {
      title: t('qty', { defaultValue: 'Qty' }),
      dataIndex: 'quantity',
      key: 'quantity',
      render: (val) => {
        const num = Number(val) || 0;
        const color = num > 0 ? '#cf1322' : num < 0 ? '#389e0d' : undefined;
        return <Text strong style={{ color }}>{num > 0 ? `+${num}` : num}</Text>;
      },
    },
    // No `balance_after`, per the plan's §3.4 (Q4) ruling. NOT because the
    // number would be wrong here: both drawers now read the same newest-first
    // place ledger via `getPlaceBottleLedger`, so this excerpt's top row IS the
    // newest entry and its `balance_after` IS the place total shown above. The
    // reason is editorial — the paginated ledger drawer is the canonical
    // place-ledger view and owns the running-balance column; this panel is a
    // glance at recent activity beside the total, and repeating the total in a
    // column invites reading the excerpt as a complete ledger.
    { title: t('notes', { defaultValue: 'Notes' }), dataIndex: 'notes', key: 'notes', ellipsis: true },
  ];

  const addressLedgerEntries = addressLedgerData?.data?.items || addressLedgerData?.data || [];
  const placeLedgerEntries = placeLedgerData?.data?.items || placeLedgerData?.data || [];

  const showEveryDriver = () => {
    setSessionPagination((p) => ({ ...p, page: 1 }));
    setTransferPagination((p) => ({ ...p, page: 1 }));
    setSearchParams(withoutParam(searchParams, 'driver'), { replace: true });
  };
  const driverTag = driverId ? (
    <Tag closable onClose={showEveryDriver}>{t('staff:only_this_driver', 'Only this driver')}</Tag>
  ) : null;

  // --- Tab items ---
  const tabItems = [
    {
      key: 'balances',
      label: t('tab_balances', { defaultValue: 'Balances' }),
      children: (
        <>
          <Space style={{ marginBottom: 16 }} wrap>
            <Input.Search
              placeholder={t('search_customer_balance_placeholder', { defaultValue: 'Search by any member (name or phone)…' })}
              allowClear
              style={{ width: 250 }}
              onSearch={(val) => {
                setBalanceSearch(val);
                setBalancePagination((p) => ({ ...p, page: 1 }));
              }}
            />
            <InputNumber
              placeholder={t('min_balance_placeholder', { defaultValue: 'Min balance' })}
              min={1}
              style={{ width: 130 }}
              onChange={(val) => {
                setBalanceMinBalance(val);
                setBalancePagination((p) => ({ ...p, page: 1 }));
              }}
            />
            <Button icon={<PlusOutlined />} onClick={() => setInitialBalanceOpen(true)}>
              {t('set_initial_balance', { defaultValue: 'Set Initial Balance' })}
            </Button>
            <Button icon={<EditOutlined />} onClick={() => setAdjustmentOpen(true)}>
              {t('adjust_balance', { defaultValue: 'Adjust Balance' })}
            </Button>
          </Space>
          <Table
            columns={balanceColumns}
            dataSource={balances}
            rowKey={(r) => r.id}
            loading={balancesLoading}
            pagination={{
              current: balancePagination.page,
              pageSize: balancePagination.per_page,
              total: balancesTotal,
              showSizeChanger: true,
              onChange: (page, per_page) => setBalancePagination({ page, per_page }),
            }}
            size="middle"
          />
        </>
      ),
    },
    {
      key: 'ledger',
      label: t('tab_ledger', { defaultValue: 'Ledger' }),
      children: (
        <>
          <Space style={{ marginBottom: 16 }} wrap>
            <Select
              placeholder={t('event_type_placeholder', { defaultValue: 'Event type' })}
              allowClear
              style={{ width: 200 }}
              onChange={(val) => {
                setLedgerEventType(val);
                setLedgerPagination((p) => ({ ...p, page: 1 }));
              }}
              options={Object.keys(EVENT_TYPE_LABELS).map((value) => ({ value, label: eventTypeLabel(value) }))}
            />
          </Space>
          <Table
            columns={ledgerColumns}
            dataSource={ledgerEntries}
            rowKey={(r) => r.id}
            loading={ledgerLoading}
            pagination={{
              current: ledgerPagination.page,
              pageSize: ledgerPagination.per_page,
              total: ledgerTotal,
              showSizeChanger: true,
              onChange: (page, per_page) => setLedgerPagination({ page, per_page }),
            }}
            size="middle"
          />
        </>
      ),
    },
    {
      key: 'fines',
      label: t('tab_fines', { defaultValue: 'Fines' }),
      children: (
        <>
          <Space style={{ marginBottom: 16 }} wrap>
            <Select
              placeholder={t('status_placeholder', { defaultValue: 'Status' })}
              allowClear
              style={{ width: 150 }}
              onChange={(val) => {
                setFineStatus(val);
                setFinePagination((p) => ({ ...p, page: 1 }));
              }}
              options={[
                { value: 'pending', label: t('fine_status_pending', { defaultValue: 'Pending' }) },
                { value: 'invoiced', label: t('fine_status_invoiced', { defaultValue: 'Invoiced' }) },
                { value: 'paid', label: t('fine_status_paid', { defaultValue: 'Paid' }) },
                { value: 'waived', label: t('fine_status_waived', { defaultValue: 'Waived' }) },
              ]}
            />
            <Button icon={<PlusOutlined />} onClick={() => setFineCreateOpen(true)}>
              {t('create_fine', { defaultValue: 'Create Fine' })}
            </Button>
          </Space>
          <Table
            columns={fineColumns}
            dataSource={fines}
            rowKey={(r) => r.id}
            loading={finesLoading}
            pagination={{
              current: finePagination.page,
              pageSize: finePagination.per_page,
              total: finesTotal,
              showSizeChanger: true,
              onChange: (page, per_page) => setFinePagination({ page, per_page }),
            }}
            size="middle"
          />
        </>
      ),
    },
    {
      key: 'sessions',
      label: t('tab_sessions', { defaultValue: 'Driver trips' }),
      children: (
        <>
          <Space wrap style={{ marginBottom: 12 }}>
            <Select
              allowClear
              placeholder={t('status_placeholder', { defaultValue: 'Status' })}
              style={{ width: 140 }}
              value={sessionStatusFilter}
              onChange={(val) => {
                setSessionStatusFilter(val);
                setSessionPagination((p) => ({ ...p, page: 1 }));
              }}
              options={[
                { value: 'open', label: t('session_status_open', { defaultValue: 'Open' }) },
                { value: 'closed', label: t('session_status_closed', { defaultValue: 'Closed' }) },
                { value: 'force_closed', label: t('session_status_force_closed', { defaultValue: 'Force Closed' }) },
                { value: 'cancelled', label: t('session_status_cancelled', { defaultValue: 'Cancelled' }) },
              ]}
            />
            <Button
              type={sessionOnlyDiscrepancies ? 'primary' : 'default'}
              icon={<WarningOutlined />}
              onClick={() => {
                setSessionOnlyDiscrepancies((v) => !v);
                setSessionPagination((p) => ({ ...p, page: 1 }));
              }}
            >
              {t('discrepancies_only', { defaultValue: 'Discrepancies only' })}
            </Button>
            {driverTag}
          </Space>
          <Table
            columns={[
              { title: t('driver', { defaultValue: 'Driver' }), dataIndex: 'driver_name', key: 'driver_name', render: (v, r) => v || r.driver_user_id },
              // The trip's van (`vehicle`, spec 2026-11-18 §6.18), named as the Van stock page names it; a trip opened
              // with no van shows a dash.
              { title: t('staff:van_stock_col_van', 'Van'), dataIndex: 'vehicle', key: 'vehicle', render: (v) => (v ? vanLabel(v) : '—') },
              { title: t('started', { defaultValue: 'Started' }), dataIndex: 'started_at', key: 'started_at', render: (v) => v ? formatDateTimeShort(v) : '—' },
              { title: t('closed', { defaultValue: 'Closed' }), dataIndex: 'closed_at', key: 'closed_at', render: (v) => v ? formatDateTimeShort(v) : '—' },
              ...tripLineColumns(sessions, t),
              {
                title: t('status', { defaultValue: 'Status' }), dataIndex: 'status', key: 'status',
                render: (v) => {
                  const colors = { open: 'blue', closed: 'green', force_closed: 'red', cancelled: 'default' };
                  // eslint-disable-next-line security/detect-object-injection
                  return <Tag color={colors[v] || 'default'}>{(v || '').toUpperCase()}</Tag>;
                },
              },
              {
                title: t('actions', { defaultValue: 'Actions' }), key: 'actions',
                render: (_, record) => (
                  <Space>
                    <Button size="small" icon={<EyeOutlined />} onClick={() => { setSessionDetailTarget(record.id); setSessionDetailOpen(true); }}>
                      {t('detail', { defaultValue: 'Detail' })}
                    </Button>
                    {record.status === 'open' && (
                      <Button size="small" danger icon={<ExclamationCircleOutlined />} onClick={() => { setForceCloseTarget(record); setForceCloseOpen(true); }}>
                        {t('force_close', { defaultValue: 'Force Close' })}
                      </Button>
                    )}
                  </Space>
                ),
              },
            ]}
            dataSource={sessions}
            rowKey="id"
            loading={sessionsLoading}
            rowClassName={(r) => (r.has_discrepancy ? 'ant-table-row-danger' : '')}
            pagination={{
              current: sessionPagination.page,
              pageSize: sessionPagination.per_page,
              total: sessionsTotal,
              showSizeChanger: true,
              onChange: (page, per_page) => setSessionPagination({ page, per_page }),
            }}
            size="middle"
          />
        </>
      ),
    },
    {
      key: 'transfers',
      label: (
        <span>
          {t('tab_transfers', { defaultValue: 'Transfers' })}
          {disputedTransfersTotal > 0 && <Badge count={disputedTransfersTotal} style={{ marginLeft: 8 }} />}
        </span>
      ),
      children: (
        <>
          <Space wrap style={{ marginBottom: 12 }}>
            <Select
              allowClear
              placeholder={t('status_placeholder', { defaultValue: 'Status' })}
              style={{ width: 150 }}
              value={transferStatusFilter}
              onChange={(val) => {
                setTransferStatusFilter(val);
                setTransferPagination((p) => ({ ...p, page: 1 }));
              }}
              options={[
                { value: 'pending', label: t('transfer_status_pending', { defaultValue: 'Pending' }) },
                { value: 'confirmed', label: t('transfer_status_confirmed', { defaultValue: 'Confirmed' }) },
                { value: 'disputed', label: t('transfer_status_disputed', { defaultValue: 'Disputed' }) },
                { value: 'resolved', label: t('transfer_status_resolved', { defaultValue: 'Resolved' }) },
                { value: 'rejected', label: t('transfer_status_rejected', { defaultValue: 'Rejected' }) },
              ]}
            />
            {driverTag}
          </Space>
          <Table
            columns={[
              { title: t('sender', { defaultValue: 'Sender' }), dataIndex: 'sender_name', key: 'sender_name', render: (v, r) => v || r.sender_driver_id },
              { title: t('receiver', { defaultValue: 'Receiver' }), dataIndex: 'receiver_name', key: 'receiver_name', render: (v, r) => v || r.receiver_driver_id },
              {
                title: t('transfer_products', { defaultValue: 'Products' }), key: 'products',
                render: (_, r) => {
                  const water = transferWaterLines(r);
                  return water.length
                    ? water.map((l) => (
                      <div key={`${l.kind}-${l.product_id}`}>{transferUnitSummary(t, { ...l, product_name: transferRowLabel(t, l) })}</div>
                    ))
                    : '—';
                },
              },
              { title: t('sent_at', { defaultValue: 'Sent At' }), dataIndex: 'sent_at', key: 'sent_at', render: (v) => v ? formatDateTimeShort(v) : '—' },
              {
                title: t('status', { defaultValue: 'Status' }), dataIndex: 'status', key: 'status',
                render: (v, r) => {
                  if (v === 'rejected') return <RejectedStatus transfer={r} withTime />;
                  const colors = { pending: 'blue', confirmed: 'green', disputed: 'red', resolved: 'default' };
                  // eslint-disable-next-line security/detect-object-injection
                  return <Tag color={colors[v] || 'default'}>{(v || '').toUpperCase()}</Tag>;
                },
              },
              {
                title: t('actions', { defaultValue: 'Actions' }), key: 'actions',
                render: (_, record) => (
                  <>
                    {record.status === 'disputed' && (
                      <Button size="small" icon={<EditOutlined />} onClick={() => { setResolveTarget(record); setResolveOpen(true); }}>
                        {t('resolve', { defaultValue: 'Resolve' })}
                      </Button>
                    )}
                    {record.status === 'pending' && (
                      <Button size="small" danger onClick={() => setCancelTransferTarget(record)}>
                        {t('cancel_transfer', { defaultValue: 'Cancel transfer' })}
                      </Button>
                    )}
                  </>
                ),
              },
            ]}
            dataSource={transfers}
            rowKey="id"
            loading={transfersLoading}
            pagination={{
              current: transferPagination.page,
              pageSize: transferPagination.per_page,
              total: transfersTotal,
              showSizeChanger: true,
              onChange: (page, per_page) => setTransferPagination({ page, per_page }),
            }}
            size="middle"
          />
        </>
      ),
    },
  ];

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <Typography.Title level={3} style={{ margin: 0 }}>
          {t('page_title', { defaultValue: 'Bottle Tracking' })}
        </Typography.Title>
        <Button icon={<ReloadOutlined />} onClick={refreshAll}>
          {t('refresh', { defaultValue: 'Refresh' })}
        </Button>
      </div>

      <DashboardStats stats={dashboard} loading={dashboardLoading} />

      <Card style={{ marginTop: 16 }}>
        <Tabs activeKey={activeTab} onChange={setActiveTab} items={tabItems} />
      </Card>

      {/* Adjustment Modal */}
      <Modal
        title={t('adjust_balance_title', { defaultValue: 'Adjust Bottle Balance' })}
        open={adjustmentOpen}
        onCancel={() => { setAdjustmentOpen(false); adjustmentForm.resetFields(); }}
        onOk={() => adjustmentForm.submit()}
        confirmLoading={adjustmentMutation.isPending}
      >
        <Form
          form={adjustmentForm}
          layout="vertical"
          onFinish={(values) => adjustmentMutation.mutate(values)}
        >
          <PlaceField />
          <Form.Item
            name="adjustment"
            label={t('adjustment_label', { defaultValue: 'Adjustment (positive = add bottles to customer, negative = remove)' })}
            rules={[{ required: true }]}
          >
            <InputNumber style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item
            name="driver_user_id"
            label={t('adjust_driver_label', { defaultValue: 'Driver (optional)' })}
            extra={t('adjust_driver_help', {
              defaultValue: "+N counts as delivered from this driver's trip, −N as empties collected",
            })}
          >
            <Select
              allowClear
              options={adjustmentDriverOptions}
              placeholder={t('adjust_driver_none', { defaultValue: 'No driver — balance only' })}
            />
          </Form.Item>
          <Form.Item name="notes" label={t('notes', { defaultValue: 'Notes' })} rules={[{ required: true }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>

      {/* Initial Balance Modal */}
      <Modal
        title={t('set_initial_balance_title', { defaultValue: 'Set Initial Bottle Balance' })}
        open={initialBalanceOpen}
        onCancel={() => { setInitialBalanceOpen(false); initialBalanceForm.resetFields(); }}
        onOk={() => initialBalanceForm.submit()}
        confirmLoading={initialBalanceMutation.isPending}
      >
        <Form
          form={initialBalanceForm}
          layout="vertical"
          onFinish={(values) => initialBalanceMutation.mutate(values)}
        >
          <PlaceField />
          <Form.Item name="quantity" label={t('bottle_quantity_label', { defaultValue: 'Bottle Quantity' })} rules={[{ required: true }]}>
            <InputNumber style={{ width: '100%' }} min={0} />
          </Form.Item>
          <Form.Item name="notes" label={t('notes', { defaultValue: 'Notes' })}>
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>

      {/* Create Fine Modal */}
      <Modal
        title={t('create_fine_title', { defaultValue: 'Create Bottle Fine' })}
        open={fineCreateOpen}
        onCancel={() => { setFineCreateOpen(false); fineForm.resetFields(); setFinePlace(null); }}
        onOk={() => fineForm.submit()}
        confirmLoading={fineCreateMutation.isPending}
      >
        <Form
          form={fineForm}
          layout="vertical"
          onFinish={(values) => fineCreateMutation.mutate(values)}
        >
          <PlaceField onSelect={setFinePlace} />
          <FineBalanceContext place={finePlace} />
          <Form.Item name="quantity" label={t('bottles_to_fine_label', { defaultValue: 'Bottles to Fine For' })} rules={[{ required: true }]}>
            <InputNumber style={{ width: '100%' }} min={1} />
          </Form.Item>
          <Form.Item name="fine_amount" label={t('fine_amount', { defaultValue: 'Fine Amount' })} rules={[{ required: true }]}>
            <InputNumber style={{ width: '100%' }} min={0} />
          </Form.Item>
          <Form.Item name="notes" label={t('notes', { defaultValue: 'Notes' })}>
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>

      {/* Place Ledger Drawer — every member's movements at one place */}
      <Drawer
        title={t('place_ledger_title', { defaultValue: 'Place Bottle Ledger' })}
        open={ledgerDrawerOpen}
        onClose={() => { setLedgerDrawerOpen(false); setLedgerDrawerTarget(null); }}
        width={700}
      >
        {ledgerDrawerTarget && (
          <Descriptions column={2} size="small" style={{ marginBottom: 16 }}>
            {/* No user in scope: the ledger is keyed by the place, and the
                address id is the member address it was resolved from. */}
            <Descriptions.Item label={t('place', { defaultValue: 'Place' })}>{ledgerDrawerTarget.place_label}</Descriptions.Item>
            <Descriptions.Item label={t('address_id_label', { defaultValue: 'Address ID' })}>{ledgerDrawerTarget.address_id}</Descriptions.Item>
          </Descriptions>
        )}
        <Table
          columns={addressLedgerColumns}
          dataSource={addressLedgerEntries}
          rowKey={(r) => r.id}
          loading={addressLedgerLoading}
          pagination={false}
          size="small"
        />
      </Drawer>

      {/* Place Bottle Detail Drawer — ONE pool + that place's own ledger */}
      <Drawer
        title={t('customer_detail_title', { defaultValue: 'Customer Bottle Detail' })}
        open={placeDetailOpen}
        onClose={() => { setPlaceDetailOpen(false); setPlaceDetailTarget(null); }}
        width={760}
      >
        {placeDetailTarget && (
          <>
            <Descriptions column={2} size="small" style={{ marginBottom: 16 }}>
              <Descriptions.Item label={t('place', { defaultValue: 'Place' })}>
                {placeDetailTarget.place_label}
              </Descriptions.Item>
              <Descriptions.Item label={t('members', { defaultValue: 'Members' })}>
                {(placeDetailTarget.member_names || []).join(', ') || '—'}
              </Descriptions.Item>
            </Descriptions>

            {placeDetailTarget.is_shared_place && (
              <Alert
                type="info"
                showIcon
                style={{ marginBottom: 16 }}
                message={t('linked_accounts_alert_title', { defaultValue: 'Shared place' })}
                description={t('linked_member_count_label', {
                  count: (placeDetailTarget.member_names || []).length,
                  defaultValue: 'Shared place — one pool across {{count}} accounts',
                })}
              />
            )}

            {/* ONE statistic, not two: there is no scalar per-person bottle
                total any more, so a second number could only be a fiction. */}
            <Card size="small" style={{ marginBottom: 16 }}>
              <Statistic
                title={t('place_balance_label', { defaultValue: 'Bottles at this place' })}
                value={placeDetailTarget.balance ?? 0}
              />
            </Card>

            <Text strong style={{ display: 'block', marginBottom: 8 }}>
              {t('addresses_heading', { defaultValue: 'Addresses' })}
            </Text>
            <Space direction="vertical" style={{ width: '100%', marginBottom: 16 }} size={2}>
              {/* The member addresses this place is made of. They carry no
                  balance of their own — the pool above is the whole place. */}
              {(placeDetailTarget.member_address_ids || []).map((addressId) => (
                <Text key={addressId} type="secondary">{`Address #${addressId}`}</Text>
              ))}
              {!(placeDetailTarget.member_address_ids || []).length && (
                <Text type="secondary">{t('no_addresses', { defaultValue: 'No addresses' })}</Text>
              )}
            </Space>

            <Text strong style={{ display: 'block', marginBottom: 8 }}>
              {t('place_ledger_heading', { defaultValue: 'Place Ledger' })}
            </Text>
            <Table
              columns={placeLedgerColumns}
              dataSource={placeLedgerEntries}
              rowKey={(r) => r.id}
              loading={placeLedgerLoading}
              pagination={false}
              size="small"
            />
          </>
        )}
      </Drawer>

      {/* Trip Detail Drawer */}
      <Drawer
        title={t('session_detail_title', { defaultValue: 'Trip Detail' })}
        open={sessionDetailOpen}
        onClose={() => { setSessionDetailOpen(false); setSessionDetailTarget(null); }}
        width={600}
      >
        {sessionDetail && (
          <>
            <Descriptions column={2} size="small" bordered style={{ marginBottom: 16 }}>
              <Descriptions.Item label={t('driver', { defaultValue: 'Driver' })}>{sessionDetail.driver_name || sessionDetail.driver_user_id}</Descriptions.Item>
              <Descriptions.Item label={t('status', { defaultValue: 'Status' })}>
                <Tag color={{ open: 'blue', closed: 'green', force_closed: 'red', cancelled: 'default' }[sessionDetail.status] || 'default'}>
                  {(sessionDetail.status || '').toUpperCase()}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label={t('started', { defaultValue: 'Started' })}>{sessionDetail.started_at ? formatDateTimeShort(sessionDetail.started_at) : '—'}</Descriptions.Item>
              <Descriptions.Item label={t('closed', { defaultValue: 'Closed' })}>{sessionDetail.closed_at ? formatDateTimeShort(sessionDetail.closed_at) : '—'}</Descriptions.Item>
              {sessionDetail.force_close_reason && (
                <Descriptions.Item label={t('force_close_reason_label', { defaultValue: 'Force Close Reason' })} span={2}>{sessionDetail.force_close_reason}</Descriptions.Item>
              )}
            </Descriptions>
            {/* Spec 2026-11-25 §16.4 Trip Detail: one block per product, the empties inside the 18.9 L block. A
                one-way line shows Sent / Received only when it moved between drivers. */}
            {(sessionDetail.lines || []).map((l) => (
              <Descriptions key={lineKey(l)} title={lineName(l)} column={2} size="small" bordered style={{ marginBottom: 16 }}>
                <Descriptions.Item label={t('detail_loaded', { defaultValue: 'Loaded' })}>{l.loaded}</Descriptions.Item>
                <Descriptions.Item label={t('detail_delivered', { defaultValue: 'Delivered' })}>{l.delivered}</Descriptions.Item>
                {(l.returnable || l.transferred_out || l.transferred_in) ? (
                  <>
                    <Descriptions.Item label={t('detail_sent', { defaultValue: 'Sent' })}>{l.transferred_out}</Descriptions.Item>
                    <Descriptions.Item label={t('detail_received', { defaultValue: 'Received' })}>{l.transferred_in}</Descriptions.Item>
                  </>
                ) : null}
                <Descriptions.Item label={t('detail_on_board', { defaultValue: 'On board' })}>{l.on_board}</Descriptions.Item>
                <Descriptions.Item label={t('detail_free', { defaultValue: 'Free' })}>{l.free}</Descriptions.Item>
                {l.empties && (
                  <Descriptions.Item label={t('detail_empties_label', { defaultValue: 'Empties' })} span={2}>
                    {t('detail_empties', {
                      defaultValue: 'collected {{collected}} · on board {{on_board}}',
                      collected: l.empties.collected,
                      on_board: l.empties.on_board,
                    })}
                  </Descriptions.Item>
                )}
                <Descriptions.Item
                  label={l.returnable
                    ? t('detail_returned_full_and_empty', { defaultValue: 'Returned (full + empty)' })
                    : t('detail_returned', { defaultValue: 'Returned' })}
                >
                  {l.returned ?? '—'}
                </Descriptions.Item>
                <Descriptions.Item label={t('detail_discrepancy', { defaultValue: 'Diff' })}>
                  {l.discrepancy != null ? <DiscrepancyTag value={l.discrepancy} /> : '—'}
                </Descriptions.Item>
              </Descriptions>
            ))}
            {[...(sessionDetail.transfers_out || []), ...(sessionDetail.transfers_in || [])].length > 0 && (
              <Table
                style={{ marginBottom: 16 }}
                size="small"
                pagination={false}
                dataSource={[...(sessionDetail.transfers_out || []), ...(sessionDetail.transfers_in || [])]}
                rowKey="id"
                columns={[
                  { title: t('sender', { defaultValue: 'Sender' }), dataIndex: 'sender_name', render: (v, r) => v || r.sender_driver_id },
                  { title: t('receiver', { defaultValue: 'Receiver' }), dataIndex: 'receiver_name', render: (v, r) => v || r.receiver_driver_id },
                  {
                    title: t('transfer_units', { defaultValue: 'Units' }),
                    key: 'lines',
                    render: (_, r) => transferWaterLines(r).map((line) => (
                      <div key={`${line.kind}-${line.product_id ?? ''}`}>
                        {transferRowLabel(t, line)}: {t('unit_sent', { defaultValue: 'Sent' })} {line.declared} · {t('unit_received', { defaultValue: 'Received' })} {line.resolved ?? line.confirmed ?? '—'}
                      </div>
                    )),
                  },
                  {
                    title: t('status', { defaultValue: 'Status' }),
                    dataIndex: 'status',
                    render: (v, r) => (v === 'rejected'
                      ? <RejectedStatus transfer={r} />
                      : <Tag>{(v || '').toUpperCase()}</Tag>),
                  },
                ]}
              />
            )}
            {sessionDetail.members?.length > 0 && (
              <>
                <Text strong style={{ display: 'block', marginBottom: 8 }}>
                  {t('co_drivers_heading', { count: sessionDetail.members.length, defaultValue: 'Co-Drivers ({{count}})' })}
                </Text>
                <Table
                  style={{ marginBottom: 16 }}
                  size="small"
                  pagination={false}
                  dataSource={sessionDetail.members}
                  rowKey={(r) => r.membership_id || r.member_driver_id}
                  columns={[
                    { title: t('driver', { defaultValue: 'Driver' }), dataIndex: 'member_name', render: (v, r) => personLabel(v, r.member_phone, r.member_driver_id) },
                    {
                      title: t('status', { defaultValue: 'Status' }),
                      dataIndex: 'status',
                      render: (v, r) => (
                        <>
                          {/* eslint-disable-next-line security/detect-object-injection */}
                          <Tag color={{ active: 'blue', left: 'orange', revoked: 'red' }[v] || 'default'}>
                            {(v || '').toUpperCase()}
                          </Tag>
                          {r.notes && <Text type="secondary" style={{ display: 'block', whiteSpace: 'pre-line' }}>{r.notes}</Text>}
                        </>
                      ),
                    },
                    { title: t('joined', { defaultValue: 'Joined' }), dataIndex: 'joined_at', render: (v) => v ? formatDateTimeShort(v) : '—' },
                    { title: t('left', { defaultValue: 'Left' }), dataIndex: 'left_at', render: (v) => v ? formatDateTimeShort(v) : '—' },
                    {
                      title: t('actions', { defaultValue: 'Actions' }),
                      key: 'actions',
                      render: (_, r) => (sessionDetail.status === 'open' && r.status === 'active' ? (
                        <Button size="small" danger onClick={() => setTakeOffTarget({ sessionId: sessionDetail.id, member: r })}>
                          {t('take_off_trip', { defaultValue: 'Take off this trip' })}
                        </Button>
                      ) : null),
                    },
                  ]}
                />
              </>
            )}
            {sessionDetail.orders?.length > 0 && (
              <>
                <Text strong>{t('bound_orders_heading', { count: sessionDetail.orders.length, defaultValue: 'Bound Orders ({{count}})' })}</Text>
                <Table
                  style={{ marginTop: 8 }}
                  size="small"
                  pagination={false}
                  dataSource={sessionDetail.orders}
                  rowKey="order_id"
                  columns={[
                    { title: t('order_number', { defaultValue: 'Order #' }), dataIndex: 'order_number', render: (v) => v ?? '—' },
                    { title: t('customer', { defaultValue: 'Customer' }), dataIndex: 'customer_name', render: (v) => v ?? '—' },
                    {
                      title: t('items', { defaultValue: 'Items' }),
                      dataIndex: 'items',
                      render: (items) =>
                        items?.length
                          ? items.map((i) => `${i.product_name} ×${i.quantity}`).join(', ')
                          : '—',
                    },
                    { title: t('total', { defaultValue: 'Total' }), dataIndex: 'total_amount', render: (v) => formatMoney(v) },
                    { title: t('status', { defaultValue: 'Status' }), dataIndex: 'status', render: (v) => v ? <Tag>{v}</Tag> : '—' },
                    {
                      title: t('accepted_by', { defaultValue: 'Accepted By' }),
                      dataIndex: 'accepted_by_driver_name',
                      render: (v, r) => v || (r.accepted_by_driver_id ? `Driver #${r.accepted_by_driver_id}` : '—'),
                    },
                    { title: t('added_at', { defaultValue: 'Added At' }), dataIndex: 'added_at', render: (v) => v ? formatDateTimeShort(v) : '—' },
                  ]}
                />
              </>
            )}
          </>
        )}
      </Drawer>

      {/* The office's two actions. Drawn here, not in their rows: the refresh after a refusal removes the button. */}
      <OfficeReasonModal
        open={Boolean(cancelTransferTarget)}
        title={t('cancel_transfer', { defaultValue: 'Cancel transfer' })}
        text={t('cancel_transfer_text', {
          defaultValue: "The bottles go back to {{name}}'s trip. Both drivers get a message.",
          name: personLabel(
            cancelTransferTarget?.sender_name, cancelTransferTarget?.sender_phone, cancelTransferTarget?.sender_driver_id,
          ),
        })}
        okText={t('cancel_transfer', { defaultValue: 'Cancel transfer' })}
        doneText={t('transfer_cancelled', { defaultValue: 'Transfer cancelled' })}
        onSubmit={(reason) => adminService.cancelBottleTransfer(cancelTransferTarget.id, reason, CANCEL_TRANSFER_HANDLED)}
        onSettled={refreshAfterOfficeAction}
        errorText={(error) => officeRefusalText(t, error)}
        onClose={() => setCancelTransferTarget(null)}
      />
      <OfficeReasonModal
        open={Boolean(takeOffTarget)}
        title={t('take_off_trip', { defaultValue: 'Take off this trip' })}
        text={t('take_off_trip_text', {
          defaultValue: '{{name}} stops riding on this trip. The trip stays open.',
          name: personLabel(
            takeOffTarget?.member.member_name, takeOffTarget?.member.member_phone, takeOffTarget?.member.member_driver_id,
          ),
        })}
        okText={t('take_off_trip', { defaultValue: 'Take off this trip' })}
        doneText={t('taken_off_trip', { defaultValue: 'Taken off the trip' })}
        onSubmit={(reason) => adminService.removeBottleSessionMember(
          takeOffTarget.sessionId, takeOffTarget.member.member_driver_id, reason, TAKE_OFF_HANDLED,
        )}
        onSettled={refreshAfterOfficeAction}
        errorText={(error) => officeRefusalText(t, error)}
        onClose={() => setTakeOffTarget(null)}
      />

      {/* Force Close Trip Modal */}
      <Modal
        title={t('force_close_title', { defaultValue: 'Force close trip' })}
        open={forceCloseOpen}
        onCancel={() => { setForceCloseOpen(false); setForceCloseTarget(null); forceCloseForm.resetFields(); }}
        onOk={() => forceCloseForm.submit()}
        confirmLoading={forceCloseMutation.isPending}
        okButtonProps={{ danger: true }}
        okText={t('force_close', { defaultValue: 'Force Close' })}
      >
        <p style={{ marginBottom: 16 }}>
          {t('driver_prefix', { defaultValue: 'Driver:' })} <strong>{forceCloseTarget?.driver_name || forceCloseTarget?.driver_user_id}</strong>
          {' '}{t('loaded_prefix', { defaultValue: '| Loaded:' })}{' '}
          <strong>
            {(forceCloseTarget?.lines || []).map((l) => t('force_close_loaded_lines', {
              defaultValue: '{{product}} {{n}}',
              product: lineName(l),
              n: l.loaded,
            })).join(' · ')}
          </strong>
        </p>
        <Form
          form={forceCloseForm}
          layout="vertical"
          onFinish={({ reason, ...rest }) => forceCloseMutation.mutate({
            sessionId: forceCloseTarget.id,
            data: {
              reason,
              lines: forceCloseLines(forceCloseTarget).map((l) => ({
                product_id: l.product_id,
                quantity: rest[`line_${l.product_id}`] ?? 0,
              })),
            },
          })}
        >
          {forceCloseLines(forceCloseTarget).map((l) => (
            <Form.Item
              key={l.product_id}
              name={`line_${l.product_id}`}
              label={l.returnable
                ? t('force_close_returnable_returned_label', { defaultValue: '{{product}} returned (full + empty)', product: lineName(l) })
                : t('force_close_line_returned_label', { defaultValue: '{{product}} returned', product: lineName(l) })}
              initialValue={0}
            >
              <InputNumber style={{ width: '100%' }} min={0} />
            </Form.Item>
          ))}
          <Form.Item name="reason" label={t('reason_label', { defaultValue: 'Reason (required)' })} rules={[{ required: true, message: t('reason_required_msg', { defaultValue: 'Please enter a reason' }) }]}>
            <Input.TextArea rows={3} placeholder={t('reason_placeholder', { defaultValue: 'Why is this trip being force-closed?' })} />
          </Form.Item>
        </Form>
      </Modal>

      {/* Resolve Transfer Dispute Modal */}
      <Modal
        title={t('resolve_dispute_title', { defaultValue: 'Resolve Transfer Dispute' })}
        open={resolveOpen}
        onCancel={() => { setResolveOpen(false); setResolveTarget(null); resolveForm.resetFields(); }}
        onOk={() => resolveForm.submit()}
        confirmLoading={resolveTransferMutation.isPending}
        okText={t('resolve', { defaultValue: 'Resolve' })}
      >
        {resolveTarget && (
          <p style={{ marginBottom: 16 }}>
            {transferWaterLines(resolveTarget).map((l) => (
              <span key={`${l.kind}-${l.product_id ?? ''}`} style={{ display: 'block' }}>
                {t('resolve_line_summary', {
                  defaultValue: '{{product}}: declared {{declared}}, counted {{confirmed}}',
                  product: transferRowLabel(t, l),
                  declared: l.declared,
                  confirmed: l.confirmed ?? '—',
                })}
              </span>
            ))}
          </p>
        )}
        <Form
          form={resolveForm}
          layout="vertical"
          onFinish={({ resolvedFull, resolvedEmpty, resolutionNotes, ...rest }) => resolveTransferMutation.mutate({
            transferId: resolveTarget.id,
            data: resolveShape.legacy
              ? {
                resolvedFull,
                resolvedEmpty,
                resolvedUnits: (resolveTarget.units || []).map((u) => ({
                  productId: u.product_id,
                  quantity: rest[`resolved_unit_${u.product_id}`],
                })),
                resolutionNotes,
              }
              : {
                resolvedLines: resolveShape.water.map((l) => ({
                  productId: l.product_id,
                  quantity: rest[`resolved_line_${l.product_id}`],
                })),
                resolvedEmpty: resolveShape.empties ? resolvedEmpty : 0,
                resolutionNotes,
              },
          })}
        >
          {resolveShape.boxes.map(({ name, line }) => (
            <Form.Item
              key={name}
              name={name}
              label={t('resolved_unit_label', { defaultValue: 'Resolved {{product}}', product: transferRowLabel(t, line) })}
              rules={[{ required: true }]}
            >
              <InputNumber style={{ width: '100%' }} min={0} />
            </Form.Item>
          ))}
          <Form.Item name="resolutionNotes" label={t('resolution_notes_label', { defaultValue: 'Resolution Notes (required)' })} rules={[{ required: true, message: t('resolution_notes_required_msg', { defaultValue: 'Please explain the resolution' }) }]}>
            <Input.TextArea rows={3} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
};

export default BottleTracking;
