import { useEffect, useMemo, useRef, useState } from 'react';
import { BULK_LOAD_PAGE_SIZE } from '../utils/constants';
import { usePageSize } from '../hooks/useAdminUiSettings';
import { fetchAllPages } from '../utils/pagination';
import {
  Table,
  Card,
  Input,
  Button,
  Space,
  Tag,
  Dropdown,
  Modal,
  Form,
  Select,
  DatePicker,
  Row,
  Col,
  Statistic,
  message,
  Descriptions,
  Divider,
  Spin,
  Alert,
  Switch,
  Checkbox,
  InputNumber,
} from 'antd';
import {
  ShoppingCartOutlined,
  MoreOutlined,
  ExportOutlined,
  EyeOutlined,
  EditOutlined,
  DollarOutlined,
  PlusOutlined,
  UserOutlined,
  MinusCircleOutlined,
  ReloadOutlined,
  LinkOutlined,
  BarcodeOutlined,
  WarningOutlined,
  CalendarOutlined,
  EnvironmentOutlined,
} from '@ant-design/icons';
import { useQuery, useMutation, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import { formatDate, formatDateTimeShort } from '../utils/dateUtils';
import { formatMoney } from '../utils/formatMoney';
import { getOrderStatusColor } from '../utils/orderStatusColor';
import {
  describeAllocationScope,
  CASH_EDIT_HANDLED_ERROR_CODES,
  CASH_EDIT_REFUSAL_CODES,
  describeCashEditWarning,
  hasPlaceScopedAllocation,
} from '../utils/cashScopeDisplay';
import adminService from '../services/adminService';
import api from '../services/api';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { apiErrorCode, extractApiErrorMessages } from '../utils/apiError';
import AsyncButton from '../components/common/AsyncButton';
import EmptyState from '../components/common/EmptyState';
import { usePermissions } from '../components/common/PermissionGuard';
import DeliverySchedulePicker from '../components/orders/DeliverySchedulePicker';
import { buildSchedulePayload, formatDeliveryWindowLabel, useWindowPresets } from '../components/orders/deliverySchedule';
import useScheduleBounds from '../hooks/useScheduleBounds';
import RescheduleOrderModal from '../components/orders/RescheduleOrderModal';
import ChangeAddressModal, { ADDRESS_DISABLED_REASONS } from '../components/orders/ChangeAddressModal';
import { formatAddressLabel } from '../utils/addressLabel';
import OrderQuotePanel from '../components/orders/OrderQuotePanel';
import { courtesyLineParts, priceChangedQuote } from '../utils/priceCourtesy';
import CloseOrderDialog, {
  ADMIN_REASON_ERROR_MESSAGES,
  AdminReasonField,
  AwaitingNewDateNotice,
} from '../components/orders/CloseOrderDialog';
import DeliveredRefusal, { useDeliveredRefusal } from '../components/orders/DeliveredRefusal';
import VanShortfallLines from '../components/vanStock/VanShortfallLines';
import { DELIVERED_REFUSAL_CODES } from '../utils/vanStockRefusals';
import { editReasonText, pairEditReasons } from '../utils/orderEditReasons';

// The ONE builder of the basket lines: the create form's complete rows (a product and a quantity chosen), as the create
// will post them. The pricing body and the payment menu (spec 2026-11-18 §6.4) both read it. Every line here is a paid
// line; reward lines are the server's own and never enter the form.
export const basketLines = (items) => (Array.isArray(items) ? items : [])
  .filter((row) => row?.product_id && row?.quantity)
  .map((row) => ({ product_id: row.product_id, quantity: row.quantity }));

// The ONE builder of the pricing body: the quote asks it and the create's `expected_total` is drawn from the quote of
// the same body, so the total the operator saw is the total of the basket that is sent. Null until a customer and
// every row's product and quantity are chosen.
export const orderPricingPayload = ({ user_id, delivery_address_id, payment_method, items }) => {
  if (!user_id || !Array.isArray(items) || items.length === 0) return null;
  const lines = basketLines(items);
  if (lines.length !== items.length) return null;
  return {
    user_id,
    delivery_address_id,
    payment_method: payment_method || 'cash',
    items: lines,
  };
};

const { Option } = Select;
const { RangePicker } = DatePicker;

const paymentStatusColor = (status) => {
  if (status === 'completed') return 'green';
  if (['pending', 'partially_paid'].includes(status)) return 'orange';
  if (status === 'not_required') return 'default';
  return 'red';
};

const fiscalizationStatusColor = (status) => {
  if (status === 'completed') return 'green';
  if (status === 'processing') return 'processing';
  if (status === 'not_required') return 'default';
  if (status === 'failed') return 'red';
  return 'orange';
};

// Fold free loyalty-reward lines into their matching purchased line as a "+N free"
// bonus; reward products with no purchased counterpart become standalone rows.
const buildRewardDisplayItems = (rawItems) => {
  const raw = rawItems || [];
  const freeByPid = {};
  raw.filter((i) => i.is_reward).forEach((i) => {
    freeByPid[i.product_id] = (freeByPid[i.product_id] || 0) + (i.quantity || 0);
  });
  const paidPids = new Set(raw.filter((i) => !i.is_reward).map((i) => i.product_id));
  const result = [];
  raw.filter((i) => !i.is_reward).forEach((i) => result.push({ ...i, bonusQty: freeByPid[i.product_id] || 0 }));
  const seen = new Set();
  raw.filter((i) => i.is_reward && !paidPids.has(i.product_id)).forEach((i) => {
    if (seen.has(i.product_id)) {
      const existing = result.find((d) => d.standalone && d.product_id === i.product_id);
      if (existing) existing.quantity += i.quantity || 0;
      return;
    }
    seen.add(i.product_id);
    result.push({ ...i, standalone: true });
  });
  return result;
};

// PUT /admin/orders/<id>/status refusals the page explains itself, in the admin's language:
// `data.error_code` -> [translation key, English fallback]. The same Map names the codes the
// request asks api.js not to toast, so each refusal is shown once. A Map because the lookup key
// comes off the wire (security/detect-object-injection).
const STATUS_ERROR_MESSAGES = new Map([
  [
    // F18: Preparing or Out for delivery while the delivery waits for a new date. The page keeps
    // no list of blocked moves. The backend refuses, and this says why.
    'ORDER_AWAITING_NEW_DATE',
    [
      'ui.orders.status_error.ORDER_AWAITING_NEW_DATE',
      "This order's delivery failed and is waiting for a new date. Reschedule it before moving it forward.",
    ],
  ],
  [
    // Zone refusal (OrderZoneService.assert_confirmable): a Confirmed sent from a modal opened before the order
    // became zone-held. The backend's sentence is the customer's, so the admin reads the drawer alert's copy.
    'ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE',
    [
      'ui.orders.zone_hold_alert',
      "This order's address is outside the delivery zone or has no map pin, so it will not be confirmed or sent to drivers. Change the order's address to one inside the zone, or cancel the order.",
    ],
  ],
  // F6: the reason refusals, shared with the Delivery page's Returned.
  ...ADMIN_REASON_ERROR_MESSAGES,
]);

const getMarkingActionColor = (action) => {
  switch (action) {
    case 'reserved':
      return 'blue';
    case 'used':
      return 'geekblue';
    case 'utilised':
      return 'green';
    case 'released':
      return 'orange';
    case 'created':
      return 'cyan';
    case 'imported':
      return 'purple';
    case 'restored':
      return 'gold';
    case 'archived':
    default:
      return 'default';
  }
};

const humanizeAuditAction = (value) =>
  value ? String(value).replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()) : '—';

// What is actually left to COLLECT: gross outstanding minus prepayment the
// customer already handed over and that is reserved against this order. The
// backend computes it in payment_projection.net_open_receivable_amount and
// every settle path allocates against it, so anything the admin is quoted or
// pre-filled with must be this number, never `outstanding_amount`.
// Falls back to the gross for payloads predating the field.
// An unpaid electronic (Click) order is converted to cash when collected offline, which
// re-prices it, so the figure to collect is the server's `cash_settlement_amount` (spec
// 2026-10-09 §6.3) whenever the order carries one. A pure field read, no arithmetic here.
export const collectableOutstanding = (order) =>
  Number(
    order?.cash_settlement_amount ?? order?.net_outstanding_amount ?? order?.outstanding_amount ?? 0
  );

const Orders = () => {
  const defaultPageSize = usePageSize();
  const { t } = useTranslation('orders');
  const queryClient = useQueryClient();

  const [searchText, setSearchText] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [dateRange, setDateRange] = useState(null);
  const [fiscalizationFailedOnly, setFiscalizationFailedOnly] = useState(false);
  const [deliveryFailedOnly, setDeliveryFailedOnly] = useState(false);
  const [zoneHoldOnly, setZoneHoldOnly] = useState(false);
  const [selectedOrder, setSelectedOrder] = useState(null);
  const [isDetailModalVisible, setIsDetailModalVisible] = useState(false);
  const [isStatusModalVisible, setIsStatusModalVisible] = useState(false);
  const [isCreateModalVisible, setIsCreateModalVisible] = useState(false);
  const [selectedUserId, setSelectedUserId] = useState(null);
  const [userAddresses, setUserAddresses] = useState([]);
  const [pagination, setPagination] = useState({ page: 1, per_page: defaultPageSize });
  const [orderDetailsLoading, setOrderDetailsLoading] = useState(false);
  const [createOrderErrors, setCreateOrderErrors] = useState([]);
  // The create answered 409 and the panel was redrawn from the quote it carried: say so, calmly.
  const [priceChangedNote, setPriceChangedNote] = useState(false);
  const [isPersonalCardModalVisible, setIsPersonalCardModalVisible] = useState(false);
  // Live projection of where the transfer lands. The amount can exceed this order's
  // outstanding, in which case the surplus pays the customer's other delivered COD
  // debts — the admin needs to see that before confirming, not after.
  const [personalCardPreview, setPersonalCardPreview] = useState(null);
  const [personalCardPreviewLoading, setPersonalCardPreviewLoading] = useState(false);
  // Order-edit modal (2-step flow): step 1 = form, step 2 = preview/confirm.
  const [isEditItemsModalVisible, setIsEditItemsModalVisible] = useState(false);
  const [editItemsStep, setEditItemsStep] = useState(1);
  const [editPreviewData, setEditPreviewData] = useState(null);
  const [editPreviewLoading, setEditPreviewLoading] = useState(false);
  // Snapshot the validated payload at step 1 → 2 transition. The Form
  // component unmounts when step 2 renders (preview view replaces it), so
  // we cannot rely on editItemsForm.getFieldsValue() in handleEditConfirm.
  const [pendingEditPayload, setPendingEditPayload] = useState(null);
  // Per-order edit history fetched into the detail modal.
  const [editHistoryEntries, setEditHistoryEntries] = useState([]);
  const [editHistoryLoading, setEditHistoryLoading] = useState(false);
  // Collected-cash edit modal (2-step flow): step 1 = form, step 2 = preview/confirm.
  const [isCashEditModalVisible, setIsCashEditModalVisible] = useState(false);
  const [cashEditStep, setCashEditStep] = useState(1);
  const [cashEditPreview, setCashEditPreview] = useState(null);
  // Snapshot the validated {new_amount, reason} at the step 1 → 2 transition.
  // The Form unmounts when step 2 renders, so cashEditForm.getFieldsValue() in
  // confirmCashEdit would return undefined fields (new_amount → NaN → JSON null).
  // Same reason the order-edit flow keeps pendingEditPayload above.
  const [pendingCashEdit, setPendingCashEdit] = useState(null);
  // The apply refused for a code this modal explains itself (a driver expense waiting on the trip).
  const [cashEditRefusal, setCashEditRefusal] = useState(null);
  // Payment-method edit modal (2-step flow): step 1 = form, step 2 = preview/confirm.
  const [isPaymentMethodModalVisible, setIsPaymentMethodModalVisible] = useState(false);
  const [paymentMethodStep, setPaymentMethodStep] = useState(1);
  const [paymentMethodPreviewData, setPaymentMethodPreviewData] = useState(null);
  const [paymentMethodPreviewLoading, setPaymentMethodPreviewLoading] = useState(false);
  // Snapshot the validated {new_method, reason} at the step 1 → 2 transition,
  // same reason pendingEditPayload/pendingCashEdit exist: the Form unmounts
  // when step 2 renders.
  const [pendingPaymentMethodPayload, setPendingPaymentMethodPayload] = useState(null);
  // The order the Reschedule modal is open for; null = closed.
  const [rescheduleOrderId, setRescheduleOrderId] = useState(null);
  // The order the Change address modal is open for; null = closed.
  const [changeAddressOrderId, setChangeAddressOrderId] = useState(null);
  // The admin cancel or return waiting for confirmation (CloseOrderDialog); null = none.
  const [closeRequest, setCloseRequest] = useState(null);

  const { isAdmin, hasPermission } = usePermissions();
  const canReviewAgentOrders = hasPermission('can_review_agent_orders');

  // C14 (§6.6): the backend's `awaiting_staff_approval`, beside the status in the list and the
  // drawer. A held order is confirmed only from the approval queue, so reviewers get the way there.
  const renderStaffApprovalHold = (order) => (order?.awaiting_staff_approval ? (
    <>
      <Tag color="gold" style={{ marginLeft: 4 }}>
        {t('ui.orders.awaiting_staff_approval', 'Awaiting manager approval')}
      </Tag>
      {canReviewAgentOrders ? (
        <Link to="/sales/order-approvals">{t('ui.orders.open_order_approvals', 'Open order approvals')}</Link>
      ) : null}
    </>
  ) : null);

  // Zone refusal: the backend's `delivery_zone_hold`, beside the status in the list. The order
  // drawer says the same in its alert.
  const renderZoneHold = (order) => (order?.delivery_zone_hold ? (
    <Tag color="red" icon={<WarningOutlined />} style={{ marginLeft: 4 }}>
      {t('ui.orders.zone_hold_tag', 'Outside delivery zone')}
    </Tag>
  ) : null);

  const [statusForm] = Form.useForm();
  const [createOrderForm] = Form.useForm();
  const windowPresets = useWindowPresets();
  const [personalCardForm] = Form.useForm();
  const [editItemsForm] = Form.useForm();
  const [cashEditForm] = Form.useForm();
  const [paymentMethodForm] = Form.useForm();
  const watchedPaymentMethod = Form.useWatch('payment_method', createOrderForm);
  const watchedItems = Form.useWatch('items', createOrderForm);
  const watchedAddressId = Form.useWatch('delivery_address_id', createOrderForm);
  const watchedStatusValue = Form.useWatch('status', statusForm);
  // A Delivered the van stock refused (DeliveredRefusal): `{text, canOverride, request}`, where `request` is the status
  // PUT that was refused, re-sent by "Mark delivered anyway"; dropped when the status field changes.
  const deliveredRefusal = useDeliveredRefusal(watchedStatusValue);
  const watchedBypassCodCheck = Form.useWatch('bypass_cod_check', paymentMethodForm);

  // allowed_target_methods comes from OrderPaymentMethodEditService.get_edit_metadata,
  // which previews every target with bypass_cod_check=False. For a customer at the
  // COD active-debt cap that silently drops `cash` from the list — exactly the
  // correction an operator needs when a card payment fails and the driver took the
  // cash anyway. The backend supports and audits the override, so re-offer `cash`
  // once the admin ticks the box. `business_account` is the only method the
  // transition table allows into `cash` (ALLOWED_TRANSITIONS), and a target the
  // backend refuses for any OTHER reason still comes back blocked from preview, so
  // Confirm stays disabled — this can only widen the list, never bypass a check.
  const paymentMethodTargets = useMemo(() => {
    const allowed = selectedOrder?.allowed_target_methods || [];
    if (!watchedBypassCodCheck) return allowed;
    if (allowed.includes('cash') || selectedOrder?.payment_method !== 'business_account') return allowed;
    return [...allowed, 'cash'].sort();
  }, [selectedOrder, watchedBypassCodCheck]);

  const { data, isLoading } = useQuery({
    queryKey: ['orders', pagination, searchText, statusFilter, dateRange, fiscalizationFailedOnly, deliveryFailedOnly, zoneHoldOnly],

    queryFn: () =>
      adminService.getOrders({
        page: pagination.page,
        per_page: pagination.per_page,
        search: searchText,
        status: statusFilter,
        start_date: dateRange?.[0]?.format('YYYY-MM-DD'),
        end_date: dateRange?.[1]?.format('YYYY-MM-DD'),
        ...(fiscalizationFailedOnly ? { fiscalization_failed: 'true' } : {}),
        ...(deliveryFailedOnly ? { delivery_failed: 'true' } : {}),
        ...(zoneHoldOnly ? { zone_hold: 'true' } : {}),
      }),

    placeholderData: keepPreviousData,
  });

  // Debounced server-side user search for the create-order picker.
  // Mirrors the pattern used in BottleTracking.js so admins can find any user,
  // not just the first page. See plan: docs reference per_page<=100 in PaginationMeta.
  const [userSearchTerm, setUserSearchTerm] = useState('');
  const userSearchDebounceRef = useRef();

  // The backend caps per_page at MAX_PAGE_SIZE (100), so a single request would
  // silently truncate the matches. Loop every page for the search term so the
  // picker shows ALL matching users, not just the first page.
  const { data: usersData, isFetching: isUsersFetching } = useQuery({
    queryKey: ['users-for-order', userSearchTerm],
    queryFn: () => fetchAllPages(
      // role=customer keeps staff accounts (admins, operators, drivers) out of
      // the customer picker — the backend search itself is role-agnostic because
      // the staff bot's COD flow deliberately searches every role.
      (page) => adminService.getUsers({ search: userSearchTerm, role: 'customer', page, per_page: BULK_LOAD_PAGE_SIZE }),
      (resp) => resp?.data?.items || [],
      BULK_LOAD_PAGE_SIZE,
    ),
    enabled: isCreateModalVisible && userSearchTerm.length >= 2,
    placeholderData: keepPreviousData,
  });

  const { data: selectedUserData } = useQuery({
    queryKey: ['user-for-order-selected', selectedUserId],
    queryFn: () => adminService.getUserDetails(selectedUserId),
    enabled: Boolean(selectedUserId),
  });

  const selectedUserRecord = selectedUserData?.data?.user || selectedUserData?.data || null;

  const userOptions = useMemo(() => {
    const items = usersData || [];
    const formatLabel = (u) => `${u.first_name || ''} ${u.last_name || ''}`.trim() + (u.phone ? ` - ${u.phone}` : '');
    const options = items.map((u) => ({ value: u.id, label: formatLabel(u) }));
    if (selectedUserRecord && !options.find((o) => o.value === selectedUserRecord.id)) {
      options.unshift({ value: selectedUserRecord.id, label: formatLabel(selectedUserRecord) });
    }
    return options;
  }, [usersData, selectedUserRecord]);

  const handleUserSearch = (value) => {
    if (userSearchDebounceRef.current) clearTimeout(userSearchDebounceRef.current);
    userSearchDebounceRef.current = setTimeout(() => setUserSearchTerm(value.trim()), 300);
  };

  // Clean up debounce timer on unmount.
  useEffect(() => () => {
    if (userSearchDebounceRef.current) clearTimeout(userSearchDebounceRef.current);
  }, []);

  // The listed price is the price of the payment method in play (spec 2026-10-09 §4.3): the
  // create form's chosen method, or the edited order's own method. The server prices it.
  const pricingPaymentMethod = isEditItemsModalVisible ? selectedOrder?.payment_method : watchedPaymentMethod;
  // A contract prices only its own delivery address (spec 2026-12-07): the edited order's recorded contract, else
  // the one covering the address picked in the create form.
  const pricingScope = isEditItemsModalVisible && selectedOrder
    ? { pricing_order_id: selectedOrder.id }
    : (watchedAddressId ? { delivery_address_id: watchedAddressId } : {});
  const { data: productsData } = useQuery({
    queryKey: ['products-for-order', selectedUserId, pricingPaymentMethod || null, pricingScope],

    queryFn: () =>
      adminService.getProducts({
        per_page: 100,
        is_active: true,
        ...(selectedUserId ? { pricing_user_id: selectedUserId, ...pricingScope } : {}),
        ...(selectedUserId && pricingPaymentMethod ? { payment_method: pricingPaymentMethod } : {}),
      }),

    enabled: isCreateModalVisible || isEditItemsModalVisible,
  });

  // The server prices the basket being built (courtesy split, dated line, total); the modal prints it as sent.
  const pricing = orderPricingPayload({
    user_id: selectedUserId,
    delivery_address_id: watchedAddressId,
    payment_method: watchedPaymentMethod,
    items: watchedItems,
  });
  const quoteQuery = useQuery({
    queryKey: ['admin-order-quote', pricing],
    queryFn: () => adminService.quoteAdminOrder(pricing),
    enabled: isCreateModalVisible && Boolean(pricing),
    retry: false,
  });

  // The customer's payment menu for the chosen address and the basket being built (spec 2026-11-18 §6.4), asked again
  // on every address or line change: the menu the create accepts for that address and these lines. Never asked before
  // an address is chosen (Bank Transfer depends on it). The page shows it as published and filters nothing. While the
  // next basket's menu loads, the last one of the same customer and address stays on screen; a new address never
  // shows the old address's menu.
  const basket = basketLines(watchedItems);
  const paymentMenuQuery = useQuery({
    queryKey: ['admin-order-payment-menu', selectedUserId, watchedAddressId || null, basket],
    queryFn: () => adminService.getUserPaymentMethods(selectedUserId, { deliveryAddressId: watchedAddressId, items: basket }),
    enabled: isCreateModalVisible && Boolean(selectedUserId) && Boolean(watchedAddressId),
    placeholderData: (previous, previousQuery) => (
      previousQuery?.queryKey?.[1] === selectedUserId && previousQuery?.queryKey?.[2] === (watchedAddressId || null)
        ? previous
        : undefined
    ),
    retry: false,
  });
  const paymentMenu = selectedUserId && watchedAddressId ? paymentMenuQuery.data?.data || null : null;
  const userPaymentMethods = paymentMenu?.available_methods || [];
  const paymentRestrictions = paymentMenu?.payment_restrictions || null;
  const paymentMethodsLoading = paymentMenuQuery.isFetching;
  // No method takes these lines together: the backend's `basket_restricted` on an empty menu (the bots' no_rails_basket).
  const basketLeavesNoMethod = Boolean(paymentMenu?.basket_restricted) && userPaymentMethods.length === 0;

  // A new menu keeps the chosen method while it is offered; otherwise the menu's default (else its business account,
  // else its first) is chosen, as when the customer is picked.
  useEffect(() => {
    if (!paymentMenu) return;
    const methods = paymentMenu.available_methods || [];
    if (methods.some((method) => method.method === createOrderForm.getFieldValue('payment_method'))) return;
    const choice = methods.find((method) => method.is_default)
      || methods.find((method) => method.method === 'business_account')
      || methods[0];
    createOrderForm.setFieldsValue({ payment_method: choice?.method });
  }, [paymentMenu, createOrderForm]);

  const { data: statusesData } = useQuery({
    queryKey: ['order-statuses'],

    queryFn: async () => {
      const response = await api.get('/orders/statuses');
      return response.data;
    },

    staleTime: 1000 * 60 * 60 * 24,
  });
  const orderStatuses = statusesData?.data?.statuses || [];
  const statusTransitions = statusesData?.data?.transitions || {};
  // F6: the statuses whose PUT must carry an internal reason, behind a confirm, as the backend
  // publishes them. The route asks a reason of every PUT that carries one, changed or not, so
  // the form asks whenever the route will. Refusing stays the backend's job (ADMIN_REASON_REQUIRED).
  const reasonRequiredStatuses = statusesData?.data?.reason_required_statuses || [];
  const closesOrder = (status) => reasonRequiredStatuses.includes(status);
  const isClosingStatus = closesOrder(watchedStatusValue);
  // C14: a held order is confirmed only from the approval queue, and PUT /status refuses it
  // (ORDER_AWAITING_STAFF_APPROVAL), so the form does not offer it. Likewise an order the delivery
  // zone holds: PUT /status refuses its confirm (ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE). Both flags
  // are the backend's.
  const confirmWithheld = Boolean(selectedOrder?.awaiting_staff_approval || selectedOrder?.delivery_zone_hold);
  const allowedNextStatuses = selectedOrder?.status
    ? new Set((statusTransitions[selectedOrder.status] || []).filter(
      (status) => !(confirmWithheld && status === 'confirmed'),
    ))
    : null;

  // Create Order's date range, fetched afresh every time the modal opens. Never read from the
  // ['order-statuses'] entry above: that one is cached for a day, so a tab left open overnight
  // would offer yesterday from it.
  const createScheduleBounds = useScheduleBounds(isCreateModalVisible);

  const updateOrderMutation = useMutation({
    mutationFn: ({ orderId, status, notes, bottles_returned, reason, override_missing_units }) => adminService.updateOrderStatus(orderId, status, notes, {
      bottles_returned,
      reason,
      override_missing_units,
      handledErrorCodes: [...STATUS_ERROR_MESSAGES.keys(), ...DELIVERED_REFUSAL_CODES],
    }),

    onMutate: () => deliveredRefusal.clear(),

    onSuccess: () => {
      message.success(t('ui.orders.status_updated_success', 'Order status updated successfully'));
      queryClient.invalidateQueries({
        queryKey: ['orders'],
      });
      setIsStatusModalVisible(false);
      setCloseRequest(null);
      statusForm.resetFields();
    },

    onError: (error, request) => {
      // A Delivered the van stock refused (spec 2026-11-18 §6.14): said once, in the dialog, with "Mark delivered
      // anyway" when the refusal allows it. It re-sends this same request.
      if (deliveredRefusal.take(error, request)) return;
      // A code this page explains was named in handledErrorCodes, so api.js stayed silent. This is
      // its one message, and the dialog stays open for the admin to act on it.
      const known = STATUS_ERROR_MESSAGES.get(apiErrorCode(error));
      if (known) {
        message.error(t(known[0], known[1]));
        return;
      }
      const errors = extractApiErrorMessages(error, t('ui.orders.status_update_failed', 'Failed to update order status'));
      message.error(errors[0]);
    },
  });

  const createOrderMutation = useMutation({
    mutationFn: (orderData) => adminService.createOrderForUser(orderData, { handledErrorCodes: ['STATE_CHANGED'] }),

    onSuccess: (response) => {
      message.success(t('ui.orders.order_created_success', 'Order created successfully'));
      queryClient.invalidateQueries({
        queryKey: ['orders'],
      });
      setIsCreateModalVisible(false);
      createOrderForm.resetFields();
      setCreateOrderErrors([]);
      setPriceChangedNote(false);
      setSelectedUserId(null);
      setUserAddresses([]);
      if (userSearchDebounceRef.current) clearTimeout(userSearchDebounceRef.current);
      setUserSearchTerm('');

      const paymentUrl = response?.data?.payment_url;
      if (paymentUrl) {
        Modal.success({
          title: t('ui.orders.payment_link_ready', 'Payment link created'),
          content: (
            <a href={paymentUrl} target="_blank" rel="noreferrer">
              {paymentUrl}
            </a>
          ),
        });
      }
    },

    onError: (error, variables) => {
      // The shown total no longer holds: redraw the panel from the quote the refusal carries and keep the modal open.
      const freshQuote = priceChangedQuote(error);
      if (freshQuote) {
        queryClient.setQueryData(['admin-order-quote', orderPricingPayload(variables)], freshQuote);
        setPriceChangedNote(true);
        return;
      }
      const errorMessages = extractApiErrorMessages(
        error,
        t('ui.orders.order_create_failed', 'Failed to create order'),
      );
      setCreateOrderErrors(errorMessages);
      message.error(errorMessages[0]);
    },
  });

  const personalCardPreviewTimer = useRef(null);
  const personalCardPreviewSeq = useRef(0);

  const requestPersonalCardPreview = (rawAmount) => {
    if (personalCardPreviewTimer.current) {
      clearTimeout(personalCardPreviewTimer.current);
    }
    const amount = Number(rawAmount);
    if (!selectedOrder?.id || !Number.isFinite(amount) || amount <= 0) {
      // Invalidate any already-dispatched request too: clearing the field must not
      // let an in-flight response repaint a projection for an amount that is no
      // longer entered.
      personalCardPreviewSeq.current += 1;
      setPersonalCardPreview(null);
      setPersonalCardPreviewLoading(false);
      return;
    }
    setPersonalCardPreviewLoading(true);
    personalCardPreviewTimer.current = setTimeout(async () => {
      // Responses can land out of order while the admin is still typing; only the
      // newest request may write state.
      const seq = (personalCardPreviewSeq.current += 1);
      try {
        const response = await adminService.previewPersonalCardTransfer(selectedOrder.id, { amount });
        if (seq !== personalCardPreviewSeq.current) return;
        setPersonalCardPreview(response.data);
      } catch (_error) {
        if (seq !== personalCardPreviewSeq.current) return;
        // The preview is advisory; a failure must not block recording the payment.
        setPersonalCardPreview(null);
      } finally {
        if (seq === personalCardPreviewSeq.current) setPersonalCardPreviewLoading(false);
      }
    }, 400);
  };

  const closePersonalCardModal = () => {
    if (personalCardPreviewTimer.current) {
      clearTimeout(personalCardPreviewTimer.current);
    }
    personalCardPreviewSeq.current += 1;
    setIsPersonalCardModalVisible(false);
    setPersonalCardPreview(null);
    setPersonalCardPreviewLoading(false);
    personalCardForm.resetFields();
  };

  const recordPersonalCardPaymentMutation = useMutation({
    mutationFn: (payload) => adminService.recordStaffCashCollection(payload),

    onSuccess: async () => {
      message.success(t('ui.orders.personal_card_payment_recorded', 'Personal card payment recorded'));
      queryClient.invalidateQueries({
        queryKey: ['orders'],
      });
      closePersonalCardModal();

      if (selectedOrder?.id) {
        try {
          const response = await adminService.getOrderDetails(selectedOrder.id);
          if (response.success && response.data?.order) {
            setSelectedOrder(response.data.order);
          }
        } catch (_error) {
          // Keep the current modal state when refresh fails.
        }
      }
    },

    onError: (error) => {
      const errorMessages = extractApiErrorMessages(
        error,
        t('ui.orders.personal_card_payment_failed', 'Failed to record personal card payment'),
      );
      message.error(errorMessages[0]);
    },
  });

  // Every order-edit reason and warning the page prints (the previews, the apply's warnings, the edit history) goes
  // through utils/orderEditReasons.js: in the admin's language when its code has copy, else as published.
  const renderEditReasons = (reasons) => (
    <ul style={{ margin: 0, paddingLeft: 18 }}>
      {reasons.map(({ reason, remedy }) => (
        <li key={reason}>
          {editReasonText(t, reason)}
          {remedy !== undefined ? ` — ${editReasonText(t, remedy)}` : null}
        </li>
      ))}
    </ul>
  );
  const renderEditWarnings = (warnings) => (
    <ul style={{ margin: 0, paddingLeft: 18 }}>
      {warnings.map((warning) => <li key={warning}>{editReasonText(t, warning)}</li>)}
    </ul>
  );

  const submitOrderEditMutation = useMutation({
    mutationFn: ({ orderId, payload }) => adminService.submitOrderEdit(orderId, payload),
    onSuccess: async (response) => {
      const summary = response?.data?.cascade_summary || {};
      const warnings = response?.data?.warnings || [];
      message.success(t('ui.orders.edit_applied_success', 'Order updated successfully'));
      if (warnings.length) {
        Modal.warning({
          title: t('ui.orders.edit_warnings_title', 'Order updated with warnings'),
          content: (
            <>
              {renderEditWarnings(warnings)}
              <VanShortfallLines lines={response?.data?.van_shortfall} />
            </>
          ),
        });
      }
      queryClient.invalidateQueries({ queryKey: ['orders'] });
      // Refresh the detail modal payload + history.
      if (selectedOrder?.id) {
        try {
          const refreshed = await adminService.getOrderDetails(selectedOrder.id);
          if (refreshed.success && refreshed.data?.order) {
            setSelectedOrder(refreshed.data.order);
          }
          const history = await adminService.getOrderEditHistory(selectedOrder.id);
          if (history.success) {
            setEditHistoryEntries(history.data?.entries || []);
          }
        } catch (_err) {
          // best-effort refresh
        }
      }
      setIsEditItemsModalVisible(false);
      setEditItemsStep(1);
      setEditPreviewData(null);
      setPendingEditPayload(null);
      editItemsForm.resetFields();
      // Surface cascade impact so admin sees what happened at a glance.
      const cashAction = summary?.cash?.action;
      if (cashAction === 'prepayment_created') {
        message.info(
          t(
            'ui.orders.edit_prepayment_created',
            'Prepayment credit of {{amount}} UZS recorded for the customer.',
            { amount: formatMoney(summary.cash.prepayment_amount ?? summary.cash.amount) },
          ),
        );
      } else if (cashAction === 'additional_cash_collection_required') {
        message.info(
          t(
            'ui.orders.edit_collect_extra_cash',
            'Collect {{amount}} UZS extra via Personal Card Payment.',
            { amount: formatMoney(summary.cash.additional_cash_required ?? summary.cash.amount) },
          ),
        );
      }
    },
    onError: (error) => {
      const errors = extractApiErrorMessages(
        error,
        t('ui.orders.edit_failed', 'Failed to apply order edit'),
      );
      message.error(errors[0]);
    },
  });

  const openCashEdit = () => {
    cashEditForm.resetFields();
    // Seed from the cash event this edit adjusts. amount_collected may be funded from
    // another source (card transfer, prepaid credit) and would seed a figure the edit
    // cannot move.
    cashEditForm.setFieldsValue({
      new_amount: Number(selectedOrder.collected_cash_event_amount ?? 0),
      reason: '',
    });
    setCashEditPreview(null);
    setPendingCashEdit(null);
    setCashEditRefusal(null);
    setCashEditStep(1);
    setIsCashEditModalVisible(true);
  };

  // Which scope will the correction replay against? A place-funded order
  // settles the PLACE's oldest unpaid order first (a coworker's included), not
  // just this customer's — say so before the admin types an amount.
  const cashEditScopeCopy = hasPlaceScopedAllocation(selectedOrder?.payment_timeline?.timeline)
    ? t('ui.orders.cash_edit_scope_place', "Settles this place's oldest unpaid order first")
    : t(
      'ui.orders.cash_edit_scope_cluster',
      "Settles the customer's (and linked accounts') oldest unpaid order first",
    );

  // The floor the backend publishes while the driver's expense waits; never derived here.
  const cashEditMinAmount = Number(selectedOrder?.collected_cash_edit_min_amount ?? 0);

  const handleCashEditPreview = async () => {
    let values;
    try {
      values = await cashEditForm.validateFields();
    } catch (e) {
      return; // invalid form — antd shows inline field errors, nothing else to do
    }
    // Snapshot the validated values NOW, while the Form (step 1) is still
    // mounted. confirmCashEdit reads this snapshot, not the unmounted form.
    const snapshot = { new_amount: Number(values.new_amount), reason: values.reason };
    setPendingCashEdit(snapshot);
    try {
      const resp = await adminService.previewCollectedCashEdit(selectedOrder.id, {
        new_amount: snapshot.new_amount,
      });
      setCashEditPreview(resp.data);
      setCashEditStep(2);
    } catch (err) {
      message.error(
        err?.response?.data?.message ||
          t('ui.orders.collected_cash_failed', 'Failed to preview collected cash')
      );
    }
  };

  const cashEditMutation = useMutation({
    mutationFn: ({ orderId, payload }) => adminService.editCollectedCash(
      orderId,
      payload,
      { handledErrorCodes: CASH_EDIT_HANDLED_ERROR_CODES },
    ),
    onSuccess: async (resp) => {
      message.success(t('ui.orders.collected_cash_updated', 'Collected cash updated'));
      const warnings = resp?.data?.warnings || [];
      if (warnings.length) {
        Modal.warning({
          title: t('ui.orders.collected_cash_warnings', 'Please note'),
          content: warnings.map((w) => describeCashEditWarning(w, t)).join('\n'),
        });
      }
      queryClient.invalidateQueries({ queryKey: ['orders'] });
      try {
        const refreshed = await adminService.getOrderDetails(selectedOrder.id);
        if (refreshed.success && refreshed.data?.order) {
          setSelectedOrder(refreshed.data.order);
        }
      } catch (_err) {
        // best-effort refresh
      }
      setIsCashEditModalVisible(false);
    },
    onError: (err) => {
      // Named in handledErrorCodes, so api.js stayed silent: the modal's own copy is the one message.
      const refusal = CASH_EDIT_REFUSAL_CODES.get(apiErrorCode(err));
      if (refusal) {
        setCashEditRefusal(describeCashEditWarning(refusal, t));
        return;
      }
      message.error(err?.response?.data?.message || t('ui.orders.collected_cash_failed', 'Failed to update collected cash'));
    },
  });

  const confirmCashEdit = () => {
    if (!pendingCashEdit) {
      message.error(t('ui.orders.edit_preview_missing', 'Preview the change before applying.'));
      setCashEditStep(1);
      return;
    }
    setCashEditRefusal(null);
    cashEditMutation.mutate({
      orderId: selectedOrder.id,
      payload: pendingCashEdit,
    });
  };

  const handleOpenPaymentMethodEdit = () => {
    if (!selectedOrder) return;
    paymentMethodForm.resetFields();
    paymentMethodForm.setFieldsValue({
      new_method: (selectedOrder.allowed_target_methods || [])[0],
      reason: '',
      // Always OFF on open: the cap override must be a deliberate per-edit act.
      bypass_cod_check: false,
    });
    setPaymentMethodPreviewData(null);
    setPendingPaymentMethodPayload(null);
    setPaymentMethodStep(1);
    setIsPaymentMethodModalVisible(true);
  };

  const handleClosePaymentMethodEdit = () => {
    setIsPaymentMethodModalVisible(false);
    setPaymentMethodStep(1);
    setPaymentMethodPreviewData(null);
    setPendingPaymentMethodPayload(null);
    paymentMethodForm.resetFields();
  };

  const handlePaymentMethodPreview = async () => {
    if (!selectedOrder?.id) return;
    try {
      const values = await paymentMethodForm.validateFields();
      setPaymentMethodPreviewLoading(true);
      // The override has to reach BOTH calls: preview computes blocking_reasons
      // (which gate the Confirm button) and apply re-runs the very same preview.
      const bypassCodCheck = Boolean(values.bypass_cod_check);
      const payload = { new_method: values.new_method, reason: values.reason, bypass_cod_check: bypassCodCheck };
      const response = await adminService.previewOrderPaymentMethod(selectedOrder.id, {
        new_method: payload.new_method,
        bypass_cod_check: bypassCodCheck,
      });
      setPaymentMethodPreviewData(response?.data || null);
      // Cache the validated payload so handlePaymentMethodConfirm doesn't depend
      // on the Form component (which unmounts when step 2 renders).
      setPendingPaymentMethodPayload(payload);
      setPaymentMethodStep(2);
    } catch (error) {
      if (error?.errorFields) {
        // antd Form validation — let the form surface the issue.
        return;
      }
      const errors = extractApiErrorMessages(
        error,
        t('ui.orders.payment_method_preview_failed', 'Failed to preview payment-method change'),
      );
      message.error(errors[0]);
    } finally {
      setPaymentMethodPreviewLoading(false);
    }
  };

  const submitPaymentMethodMutation = useMutation({
    mutationFn: ({ orderId, payload }) => adminService.submitOrderPaymentMethod(orderId, payload),
    onSuccess: async (response) => {
      const warnings = response?.data?.warnings || [];
      const paymentLink = response?.data?.payment_link;
      message.success(t('ui.orders.payment_method_updated_success', 'Payment method updated successfully'));
      if (warnings.length) {
        Modal.warning({
          title: t('ui.orders.payment_method_warnings_title', 'Payment method updated with warnings'),
          content: renderEditWarnings(warnings),
        });
      }
      if (paymentLink?.payment_url) {
        message.info(
          <span>
            {t('ui.orders.payment_method_link_ready', 'New payment link created: ')}
            <a href={paymentLink.payment_url} target="_blank" rel="noreferrer">
              {paymentLink.payment_url}
            </a>
          </span>,
        );
      }
      queryClient.invalidateQueries({ queryKey: ['orders'] });
      // Refresh the detail modal payload so the new method/eligibility show up.
      if (selectedOrder?.id) {
        try {
          const refreshed = await adminService.getOrderDetails(selectedOrder.id);
          if (refreshed.success && refreshed.data?.order) {
            setSelectedOrder(refreshed.data.order);
          }
        } catch (_err) {
          // best-effort refresh
        }
      }
      setIsPaymentMethodModalVisible(false);
      setPaymentMethodStep(1);
      setPaymentMethodPreviewData(null);
      setPendingPaymentMethodPayload(null);
      paymentMethodForm.resetFields();
    },
    onError: (error) => {
      const errors = extractApiErrorMessages(
        error,
        t('ui.orders.payment_method_update_failed', 'Failed to update payment method'),
      );
      message.error(errors[0]);
    },
  });

  const handlePaymentMethodConfirm = () => {
    if (!pendingPaymentMethodPayload) {
      message.error(t('ui.orders.edit_preview_missing', 'Preview the change before applying.'));
      setPaymentMethodStep(1);
      return;
    }
    submitPaymentMethodMutation.mutate({
      orderId: selectedOrder.id,
      payload: pendingPaymentMethodPayload,
    });
  };

  const retryFiscalizationMutation = useMutation({
    mutationFn: (paymentId) => adminService.retryPaymentFiscalization(paymentId),

    onSuccess: async () => {
      message.success(t('ui.orders.fiscalization_retry_success', 'Fiscalization retry queued successfully'));
      queryClient.invalidateQueries({
        queryKey: ['orders'],
      });
      if (selectedOrder?.id) {
        const response = await adminService.getOrderDetails(selectedOrder.id);
        if (response.success && response.data?.order) {
          setSelectedOrder(response.data.order);
        }
      }
    },

    onError: (error) => {
      const errors = extractApiErrorMessages(error, t('ui.orders.fiscalization_retry_failed', 'Failed to retry fiscalization'));
      message.error(errors[0]);
    },
  });

  // The customer's addresses; his payment menu is `paymentMenuQuery`, which asks again whenever the basket changes.
  const handleUserSelect = async (userId) => {
    setSelectedUserId(userId);
    createOrderForm.setFieldsValue({
      delivery_address_id: undefined,
      payment_method: undefined,
      consume_marking_codes: false,
    });

    if (!userId) {
      setUserAddresses([]);
      return;
    }

    try {
      const addressResponse = await adminService.getUserAddresses(userId);
      setUserAddresses(addressResponse.data?.addresses || []);
    } catch (error) {
      message.error(t('ui.orders.load_customer_context_failed', 'Failed to load customer payment context'));
      setUserAddresses([]);
    }
  };

  const handleCreateOrderSubmit = (values) => {
    const allowedMethods = userPaymentMethods.map((method) => method.method);
    if (allowedMethods.length > 0 && !allowedMethods.includes(values.payment_method)) {
      message.error(t('ui.orders.payment_method_unavailable', 'Selected payment method is not available for this user'));
      return;
    }

    if (quoteQuery.isFetching || paymentMenuQuery.isFetching) return;
    // No published menu for this address (it failed to load): nothing says what the create accepts.
    if (!paymentMenu || paymentMenuQuery.isError) return;

    setCreateOrderErrors([]);
    setPriceChangedNote(false);
    createOrderMutation.mutate({
      user_id: values.user_id,
      delivery_address_id: values.delivery_address_id,
      payment_method: values.payment_method || 'cash',
      delivery_notes: values.delivery_notes || '',
      consume_marking_codes: values.payment_method === 'business_account' ? Boolean(values.consume_marking_codes) : false,
      items: values.items.map((item) => ({
        product_id: item.product_id,
        quantity: item.quantity,
      })),
      ...(quoteQuery.data ? { expected_total: quoteQuery.data.total_amount } : {}),
      ...buildSchedulePayload({
        preset: values.window_preset,
        date: values.delivery_date ? values.delivery_date.format('YYYY-MM-DD') : null,
        start: values.window_start ? values.window_start.format('HH:mm') : null,
        end: values.window_end ? values.window_end.format('HH:mm') : null,
      }, windowPresets),
    });
  };

  const handleViewOrder = async (order) => {
    setSelectedOrder(order);
    setIsDetailModalVisible(true);
    setOrderDetailsLoading(true);
    setEditHistoryEntries([]);
    setEditHistoryLoading(true);

    try {
      const response = await adminService.getOrderDetails(order.id);
      if (response.success && response.data?.order) {
        setSelectedOrder(response.data.order);
      }
    } catch (error) {
      // Keep lightweight table data if the detail request fails.
    } finally {
      setOrderDetailsLoading(false);
    }

    try {
      const historyResponse = await adminService.getOrderEditHistory(order.id);
      if (historyResponse.success) {
        setEditHistoryEntries(historyResponse.data?.entries || []);
      }
    } catch (_error) {
      // Order edit history is supplementary — fail soft.
    } finally {
      setEditHistoryLoading(false);
    }
  };

  const handleOpenEditItems = () => {
    if (!selectedOrder) return;
    const currentItems = (selectedOrder.items || []).map((item) => ({
      order_item_id: item.id,
      product_id: item.product_id,
      quantity: item.quantity,
    }));
    editItemsForm.resetFields();
    editItemsForm.setFieldsValue({ items: currentItems, reason: '' });
    setEditPreviewData(null);
    setEditItemsStep(1);
    setIsEditItemsModalVisible(true);
  };

  const handleCloseEditItems = () => {
    setIsEditItemsModalVisible(false);
    setEditItemsStep(1);
    setEditPreviewData(null);
    setPendingEditPayload(null);
    editItemsForm.resetFields();
  };

  const handleEditPreview = async () => {
    if (!selectedOrder?.id) return;
    try {
      const values = await editItemsForm.validateFields();
      setEditPreviewLoading(true);
      const formItems = values.items || [];
      // The backend reads an existing line missing from the payload as unchanged, so a row the
      // admin dropped with its minus button is sent as quantity 0 (the same as typing 0).
      const kept = new Set(formItems.map((entry) => String(entry.order_item_id ?? '')));
      // A row the admin added without an id (via "Add Item") binds to an original line BY
      // PRODUCT — the same rule the backend's edit-plan builder uses for a null order_item_id.
      // So when the admin presses minus on a line and then re-adds its product as a new row,
      // that line isn't actually being removed; it's being re-bound to the new quantity. Sending
      // both the re-add and an appended quantity-0 removal for the same line would give the
      // backend two specs for one line, which it now refuses outright as a duplicate.
      const reAddedProductIds = new Set(
        formItems.filter((entry) => !entry.order_item_id).map((entry) => String(entry.product_id)),
      );
      const removed = (selectedOrder.items || [])
        .filter((item) => !kept.has(String(item.id)) && !reAddedProductIds.has(String(item.product_id)))
        .map((item) => ({ orderItemId: item.id, productId: item.product_id, quantity: 0 }));
      const payload = {
        items: [
          ...formItems.map((entry) => ({
            orderItemId: entry.order_item_id || null,
            productId: entry.product_id,
            quantity: Number(entry.quantity || 0),
          })),
          ...removed,
        ],
        reason: values.reason,
      };
      const response = await adminService.previewOrderEdit(selectedOrder.id, payload);
      setEditPreviewData(response?.data || null);
      // Cache the validated payload so handleEditConfirm doesn't depend on
      // the Form component (which unmounts when step 2 renders).
      setPendingEditPayload(payload);
      setEditItemsStep(2);
    } catch (error) {
      if (error?.errorFields) {
        // antd Form validation — let the form surface the issue.
        return;
      }
      const errors = extractApiErrorMessages(
        error,
        t('ui.orders.edit_preview_failed', 'Failed to preview order edit'),
      );
      message.error(errors[0]);
    } finally {
      setEditPreviewLoading(false);
    }
  };

  const handleEditConfirm = () => {
    if (!pendingEditPayload) {
      message.error(t('ui.orders.edit_preview_missing', 'Preview the change before applying.'));
      setEditItemsStep(1);
      return;
    }
    submitOrderEditMutation.mutate({
      orderId: selectedOrder.id,
      payload: pendingEditPayload,
    });
  };

  const handleUpdateStatus = (order) => {
    setSelectedOrder(order);
    deliveredRefusal.clear();
    statusForm.setFieldsValue({
      status: order.status,
      notes: '',
      reason: '',
    });
    setIsStatusModalVisible(true);
  };

  const handleCancelOrder = (order) => {
    setCloseRequest({ order, status: 'cancelled' });
  };

  // CloseOrderDialog's confirm, for both of its callers. The reason goes in `reason`, which only
  // admins read. `notes` is the Update Status modal's customer note; the row menu sends none (F6).
  const handleConfirmClose = (reason) => {
    updateOrderMutation.mutate({
      orderId: closeRequest.order.id,
      status: closeRequest.status,
      notes: closeRequest.notes,
      reason,
    });
  };

  // "Reschedule instead" (F6): drop the cancel or return, and open the re-date the order is
  // waiting for.
  const handleRescheduleInstead = (order) => {
    setCloseRequest(null);
    setIsStatusModalVisible(false);
    setRescheduleOrderId(order.id);
  };

  // After an address change: the detail's address row and flags, and its Order Changes table,
  // are stale. The PATCH answers with the list-row shape, so re-read the detail and the history.
  const handleAddressChanged = async () => {
    if (!isDetailModalVisible || selectedOrder?.id !== changeAddressOrderId) return;
    try {
      const refreshed = await adminService.getOrderDetails(selectedOrder.id);
      if (refreshed.success && refreshed.data?.order) {
        setSelectedOrder(refreshed.data.order);
      }
      const history = await adminService.getOrderEditHistory(selectedOrder.id);
      if (history.success) {
        setEditHistoryEntries(history.data?.entries || []);
      }
    } catch (_err) {
      // best-effort refresh
    }
  };

  // After a reschedule opened from the detail footer, refresh the detail modal the way every
  // other detail mutation does. The PATCH answers with the list-row shape, which has none of the
  // detail's payment, fiscal or item sections, so the modal re-reads GET /admin/orders/<id>.
  const handleRescheduled = async () => {
    if (!isDetailModalVisible || selectedOrder?.id !== rescheduleOrderId) return;
    try {
      const refreshed = await adminService.getOrderDetails(selectedOrder.id);
      if (refreshed.success && refreshed.data?.order) {
        setSelectedOrder(refreshed.data.order);
      }
    } catch (_err) {
      // best-effort refresh
    }
  };

  const orders = data?.data?.items || [];
  const totalRevenue = orders
    .filter((order) => !['cancelled', 'refunded'].includes(order.status))
    .reduce((sum, order) => sum + (order.total_amount || 0), 0);
  const pendingOrders = orders.filter((order) => order.status === 'pending').length;
  const clickOrders = orders.filter((order) => ['click', 'card'].includes(order.payment_provider || order.payment_method)).length;

  const getEffectiveProductPrice = (product) => {
    if (selectedUserId && product?.effective_unit_price !== undefined && product?.effective_unit_price !== null) {
      return product.effective_unit_price;
    }
    return product?.price;
  };

  const selectedOrderFiscalization = selectedOrder?.fiscalization || null;
  const selectedOrderMarkingSummary = useMemo(
    () => selectedOrder?.marking_code_summary || { events: {}, codes_by_order_item: {} },
    [selectedOrder?.marking_code_summary],
  );
  const selectedOrderPaymentTransactions = selectedOrder?.payment_transactions || [];
  const selectedOrderClickCallbacks = selectedOrder?.click_callback_history || [];
  const selectedOrderFiscalizationTrail = selectedOrder?.fiscalization_audit_trail || [];
  const selectedOrderMarkingActivity = selectedOrder?.marking_code_activity || [];

  // Derive merged display items for the detail modal: fold reward lines into their
  // matching purchased line as "+N free" bonus; standalone reward products get their
  // own row flagged as `standalone: true`.
  const detailDisplayItems = useMemo(
    () => buildRewardDisplayItems(selectedOrder?.items || selectedOrder?.items_summary || []),
    [selectedOrder?.items, selectedOrder?.items_summary],
  );

  const orderColumns = [
    {
      title: t('ui.orders.order_number', 'Order Number'),
      dataIndex: 'order_number',
      key: 'order_number',
      width: 140,
      render: (text) => <span style={{ fontFamily: 'monospace', fontWeight: 600 }}>{text}</span>,
    },
    {
      title: t('ui.orders.customer', 'Customer'),
      dataIndex: 'customer',
      key: 'customer',
      render: (_, record) => (
        <div>
          <div>{record.customer_name}</div>
          <small style={{ color: '#666' }}>{record.customer_email}</small>
        </div>
      ),
    },
    {
      title: t('ui.orders.items', 'Items'),
      dataIndex: 'items_summary',
      key: 'items_summary',
      width: 220,
      render: (items, record) => {
        if (!items || items.length === 0) {
          return <Tag color="blue">{record.items_count || 0} {t('ui.orders.items_count', 'items')}</Tag>;
        }
        // Merge reward lines into their paid counterparts for display
        const mergedItems = buildRewardDisplayItems(items);
        return (
          <div style={{ fontSize: 12 }}>
            {mergedItems.slice(0, 2).map((item) => (
              <div key={`${item.product_id || 'product'}-${item.product_name || 'item'}-${item.standalone ? 'r' : 'p'}`} style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                {item.standalone
                  ? `🎁 ${item.product_name} ${t('ui.orders.free', 'Free')}`
                  : `${item.quantity}x ${item.product_name}${item.bonusQty > 0 ? ` (+${item.bonusQty} ${t('ui.orders.free', 'free')} 🎁)` : ''}`}
              </div>
            ))}
            {mergedItems.length > 2 ? <span style={{ color: '#999' }}>+{mergedItems.length - 2} {t('ui.orders.more_items', 'more')}</span> : null}
          </div>
        );
      },
    },
    {
      title: t('ui.orders.total_amount', 'Total Amount'),
      dataIndex: 'total_amount',
      key: 'total_amount',
      width: 130,
      render: (amount) => <span style={{ fontWeight: 600, color: '#52c41a' }}>{formatMoney(amount)} UZS</span>,
    },
    {
      title: t('ui.orders.status', 'Status'),
      dataIndex: 'status',
      key: 'status',
      width: 120,
      render: (status, record) => (
        <>
          <Tag color={getOrderStatusColor(status)}>{t(`ui.orders.status_${status}`, status)}</Tag>
          {renderStaffApprovalHold(record)}
          {renderZoneHold(record)}
        </>
      ),
    },
    {
      title: t('ui.orders.payment', 'Payment'),
      dataIndex: 'payment_status',
      key: 'payment_status',
      width: 120,
      render: (status) => <Tag color={paymentStatusColor(status)}>{t(`ui.orders.payment_${status}`, status || 'pending')}</Tag>,
    },
    {
      title: t('ui.orders.payment_provider', 'Provider'),
      dataIndex: 'payment_provider',
      key: 'payment_provider',
      width: 130,
      render: (value, record) => (value || record.payment_method || '—'),
    },
    {
      title: t('ui.orders.alerts', 'Alerts'),
      key: 'alerts',
      width: 200,
      render: (_, record) => {
        const tags = [];
        if (record.has_loyalty_reward) {
          tags.push(
            <Tag key="reward" color="gold" style={{ margin: '0 4px 2px 0' }}>
              🎁 {t('ui.orders.reward', 'Reward')}
            </Tag>,
          );
        }
        if (record.fiscalization_retries_exhausted) {
          tags.push(
            <Tag key="fisc" color="red" icon={<WarningOutlined />} style={{ margin: '0 4px 2px 0' }}>
              {t('ui.orders.fiscalization_retries_exhausted', 'Fiscalization Failed')}
            </Tag>,
          );
        }
        // F8: the backend's `awaiting_new_date` (F1 predicate), published on every row.
        if (record.awaiting_new_date) {
          tags.push(
            <Tag key="awaiting" color="red" icon={<CalendarOutlined />} style={{ margin: '0 4px 2px 0' }}>
              {t('ui.orders.delivery_failed_needs_new_date', 'Delivery failed: needs a new date')}
            </Tag>,
          );
        }
        return tags.length > 0 ? <span>{tags}</span> : null;
      },
    },
    {
      title: t('ui.orders.order_date', 'Order Date'),
      dataIndex: 'created_at',
      key: 'created_at',
      width: 140,
      render: (date) => formatDate(date),
    },
    {
      title: t('ui.orders.delivery_schedule', 'Delivery schedule'),
      key: 'delivery_schedule',
      width: 180,
      render: (_, record) => {
        if (!record.delivery_date) return '—';
        return (
          <div>
            <div>{formatDate(record.delivery_date)}</div>
            <small style={{ color: '#666' }}>{formatDeliveryWindowLabel(record.delivery_window, t)}</small>
            {record.awaiting_release ? (
              <div>
                <Tag color="blue" style={{ marginTop: 2 }}>{t('ui.orders.awaiting_release', 'Scheduled')}</Tag>
              </div>
            ) : null}
          </div>
        );
      },
    },
    {
      title: t('ui.orders.actions', 'Actions'),
      key: 'actions',
      width: 100,
      render: (_, record) => (
        <Dropdown
          trigger={['click']}
          menu={{
            items: [
              {
                key: 'view',
                label: t('ui.orders.view_details', 'View Details'),
                icon: <EyeOutlined />,
                onClick: () => handleViewOrder(record),
              },
              {
                key: 'status',
                label: t('ui.orders.update_status', 'Update Status'),
                icon: <EditOutlined />,
                onClick: () => handleUpdateStatus(record),
              },
              ...(record.can_reschedule
                ? [{
                  key: 'reschedule',
                  label: t('ui.orders.reschedule', 'Reschedule'),
                  icon: <CalendarOutlined />,
                  onClick: () => setRescheduleOrderId(record.id),
                }]
                : []),
              { type: 'divider' },
              {
                key: 'cancel',
                label: t('ui.orders.cancel_order', 'Cancel Order'),
                danger: true,
                disabled: !(statusTransitions[record.status] || []).includes('cancelled'),
                onClick: () => handleCancelOrder(record),
              },
            ],
          }}
        >
          <Button type="text" icon={<MoreOutlined />} />
        </Dropdown>
      ),
    },
  ];

  // The edit previews' reasons (utils/orderEditReasons.js): each blocking reason in the admin's language with its remedy
  // beside it, then the warnings no reason took.
  const editPreviewReasons = pairEditReasons(editPreviewData?.blocking_reasons, editPreviewData?.warnings);
  const paymentMethodPreviewReasons = pairEditReasons(
    paymentMethodPreviewData?.blocking_reasons,
    paymentMethodPreviewData?.warnings,
  );

  const createOrderReset = () => {
    setIsCreateModalVisible(false);
    createOrderForm.resetFields();
    setCreateOrderErrors([]);
    setPriceChangedNote(false);
    setSelectedUserId(null);
    setUserAddresses([]);
    if (userSearchDebounceRef.current) clearTimeout(userSearchDebounceRef.current);
    setUserSearchTerm('');
  };

  const markingCodeRows = useMemo(() => {
    const entries = Object.entries(selectedOrderMarkingSummary.codes_by_order_item || {});
    return entries.map(([orderItemId, codes]) => ({
      orderItemId,
      codes,
    }));
  }, [selectedOrderMarkingSummary]);

  return (
    <div>
      <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
        <Col xs={24} sm={8}>
          <Card>
            <Statistic title={t('ui.orders.total_orders', 'Total Orders')} value={data?.meta?.total || 0} prefix={<ShoppingCartOutlined />} />
          </Card>
        </Col>
        <Col xs={24} sm={8}>
          <Card>
            <Statistic title={t('ui.orders.total_revenue', 'Total Revenue')} value={totalRevenue} precision={2} prefix={<DollarOutlined />} suffix="UZS" />
          </Card>
        </Col>
        <Col xs={24} sm={8}>
          <Card>
            <Statistic title={t('ui.orders.click_orders', 'Click/Card Orders')} value={clickOrders} prefix={<BarcodeOutlined />} />
          </Card>
        </Col>
      </Row>

      <Card style={{ marginBottom: 24 }}>
        <Statistic title={t('ui.orders.pending_orders', 'Pending Orders')} value={pendingOrders} valueStyle={{ color: '#faad14' }} />
      </Card>

      <Card>
        <div className="table-actions">
          <Space wrap>
            <Input.Search
              placeholder={t('ui.orders.search_placeholder', 'Search orders')}
              allowClear
              onSearch={(value) => {
                setSearchText(value);
                setPagination((current) => ({ ...current, page: 1 }));
              }}
              style={{ width: 250 }}
            />
            <Select
              placeholder={t('ui.orders.filter_by_status', 'Filter by status')}
              allowClear
              onChange={(value) => {
                setStatusFilter(value || '');
                setPagination((current) => ({ ...current, page: 1 }));
              }}
              style={{ width: 180 }}
            >
              {orderStatuses.map((status) => (
                <Option key={status.value} value={status.value}>
                  {t(`ui.orders.status_${status.value}`, status.label)}
                </Option>
              ))}
            </Select>
            <RangePicker
              onChange={(dates) => {
                setDateRange(dates);
                setPagination((current) => ({ ...current, page: 1 }));
              }}
              format="YYYY-MM-DD"
              placeholder={[t('ui.orders.start_date', 'Start date'), t('ui.orders.end_date', 'End date')]}
            />
            <Space size={6}>
              <WarningOutlined style={{ color: fiscalizationFailedOnly ? '#cf1322' : '#bfbfbf' }} />
              <span>{t('ui.orders.fiscalization_failed_only', 'Fiscalization failed only')}</span>
              <Switch
                checked={fiscalizationFailedOnly}
                onChange={(checked) => {
                  setFiscalizationFailedOnly(checked);
                  setPagination((current) => ({ ...current, page: 1 }));
                }}
              />
            </Space>
            {/* F8: orders whose delivery failed and wait for a new date. The backend selects them
                with the SQL twin of the predicate that raises the Alerts tag. */}
            <Space size={6}>
              <CalendarOutlined style={{ color: deliveryFailedOnly ? '#cf1322' : '#bfbfbf' }} />
              <span>{t('ui.orders.delivery_failed_only', 'Delivery failed')}</span>
              <Switch
                aria-label={t('ui.orders.delivery_failed_only', 'Delivery failed')}
                checked={deliveryFailedOnly}
                onChange={(checked) => {
                  setDeliveryFailedOnly(checked);
                  setPagination((current) => ({ ...current, page: 1 }));
                }}
              />
            </Space>
            {/* Zone refusal: the orders the delivery zone holds. The backend selects them with
                the rule each row publishes as `delivery_zone_hold`. */}
            <Space size={6}>
              <EnvironmentOutlined style={{ color: zoneHoldOnly ? '#cf1322' : '#bfbfbf' }} />
              <span>{t('ui.orders.zone_hold_only', 'Outside delivery zone')}</span>
              <Switch
                aria-label={t('ui.orders.zone_hold_only', 'Outside delivery zone')}
                checked={zoneHoldOnly}
                onChange={(checked) => {
                  setZoneHoldOnly(checked);
                  setPagination((current) => ({ ...current, page: 1 }));
                }}
              />
            </Space>
          </Space>

          <Space>
            <Button icon={<ExportOutlined />} disabled>
              {t('ui.orders.export_orders', 'Export Orders')}
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setIsCreateModalVisible(true)}>
              {t('ui.orders.create_order', 'Create Order')}
            </Button>
          </Space>
        </div>

        <Table
          columns={orderColumns}
          dataSource={orders}
          loading={isLoading}
          rowKey="id"
          locale={{
            emptyText: <EmptyState description={t('ui.orders.no_orders', 'No orders found')} />,
          }}
          pagination={{
            current: pagination.page,
            pageSize: pagination.per_page,
            total: data?.meta?.total || 0,
            showSizeChanger: true,
            showQuickJumper: true,
            showTotal: (total, range) => `${range[0]}-${range[1]} of ${total} ${t('ui.orders.pagination_text', 'orders')}`,
          }}
          onChange={(paginationInfo) => {
            setPagination({
              page: paginationInfo.current,
              per_page: paginationInfo.pageSize,
            });
          }}
          className="admin-table"
          scroll={{ x: 1200 }}
        />
      </Card>

      <Modal
        title={`${t('ui.orders.order_details', 'Order Details')} - ${selectedOrder?.order_number || ''}`}
        open={isDetailModalVisible}
        onCancel={() => setIsDetailModalVisible(false)}
        footer={null}
        width={980}
      >
        {selectedOrder ? (
          <div>
            {/* Zone refusal: the backend's `delivery_zone_hold` (OrderZoneService.zone_hold), the flag the
                list's tag and the "Outside delivery zone" toggle read too. */}
            {selectedOrder.delivery_zone_hold ? (
              <Alert
                type="error"
                showIcon
                style={{ marginBottom: 12 }}
                message={t(
                  'ui.orders.zone_hold_alert',
                  "This order's address is outside the delivery zone or has no map pin, so it will not be confirmed or sent to drivers. Change the order's address to one inside the zone, or cancel the order.",
                )}
              />
            ) : null}
            <Descriptions column={2} bordered>
              <Descriptions.Item label={t('ui.orders.order_number', 'Order Number')}>
                {selectedOrder.order_number}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.status', 'Status')}>
                <Tag color={getOrderStatusColor(selectedOrder.status)}>
                  {t(`ui.orders.status_${selectedOrder.status}`, selectedOrder.status)}
                </Tag>
                {renderStaffApprovalHold(selectedOrder)}
                {selectedOrder.has_loyalty_reward ? (
                  <Tag color="gold" style={{ marginLeft: 4 }}>
                    🎁 {t('ui.orders.reward', 'Reward')}
                  </Tag>
                ) : null}
                {/* F19: the latest admin cancel or return, with its internal reason. Admin-only:
                    no customer read carries it. */}
                {selectedOrder.closing_reason ? (
                  <div style={{ marginTop: 4 }}>
                    <div>
                      {t('ui.orders.closing_reason', 'Internal reason: {{reason}}', {
                        reason: selectedOrder.closing_reason.reason,
                      })}
                    </div>
                    <small style={{ color: '#666' }}>
                      {[
                        t(`ui.orders.status_${selectedOrder.closing_reason.status}`, selectedOrder.closing_reason.status),
                        selectedOrder.closing_reason.changed_by_name,
                        selectedOrder.closing_reason.changed_at
                          ? formatDateTimeShort(selectedOrder.closing_reason.changed_at)
                          : null,
                      ].filter(Boolean).join(' · ')}
                    </small>
                  </div>
                ) : null}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.customer', 'Customer')}>
                {selectedOrder.customer_name}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.email', 'Email')}>
                {selectedOrder.customer_email || '—'}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.phone', 'Phone')}>
                {selectedOrder.customer_phone || '—'}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.total_amount', 'Total Amount')}>
                <span style={{ fontWeight: 600, color: '#52c41a' }}>{formatMoney(selectedOrder.total_amount)} UZS</span>
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.payment_status', 'Payment Status')}>
                <Tag color={paymentStatusColor(selectedOrder.payment_status)}>
                  {t(`ui.orders.payment_${selectedOrder.payment_status}`, selectedOrder.payment_status || 'pending')}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.payment_method', 'Payment Method')}>
                {selectedOrder.payment_method || '—'}
                {isAdmin() && selectedOrder.is_payment_method_editable ? (
                  <Button
                    type="link"
                    size="small"
                    icon={<EditOutlined />}
                    onClick={handleOpenPaymentMethodEdit}
                    style={{ marginLeft: 8, padding: 0 }}
                  >
                    {t('ui.orders.edit_payment_method', 'Change')}
                  </Button>
                ) : null}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.origin', 'Origin')}>
                {selectedOrder.is_subscription_order ? (
                  <Tag color="blue">
                    {t('ui.orders.from_subscription', 'Subscription')} #{selectedOrder.subscription_id}
                  </Tag>
                ) : (
                  t('ui.orders.one_off', 'One-off')
                )}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.payment_provider', 'Payment Provider')}>
                {selectedOrder.payment_provider || '—'}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.provider_transaction_id', 'Provider Transaction ID')}>
                {selectedOrder.provider_transaction_id || '—'}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.order_date', 'Order Date')}>
                {formatDateTimeShort(selectedOrder.created_at)}
              </Descriptions.Item>
              {/* The schedule as the backend publishes it. While a delivery waits for its day
                  (`awaiting_release`, which covers a held `rescheduled` delivery too) the
                  "Scheduled" tag carries the moment it is released to drivers. */}
              <Descriptions.Item label={t('ui.orders.delivery_schedule', 'Delivery schedule')}>
                {selectedOrder.delivery_date ? (
                  <div>
                    {[formatDate(selectedOrder.delivery_date), formatDeliveryWindowLabel(selectedOrder.delivery_window, t)]
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                ) : '—'}
                {selectedOrder.awaiting_release ? (
                  <div>
                    <Tag color="blue" style={{ marginTop: 2 }}>{t('ui.orders.awaiting_release', 'Scheduled')}</Tag>
                    {selectedOrder.release_at ? <span>{formatDateTimeShort(selectedOrder.release_at)}</span> : null}
                  </div>
                ) : null}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.delivery_status', 'Delivery status')}>
                {selectedOrder.delivery?.status ? (
                  <Tag>{t(`ui.delivery.status_${selectedOrder.delivery.status}`, selectedOrder.delivery.status)}</Tag>
                ) : '—'}
                {selectedOrder.awaiting_new_date ? (
                  <Tag color="red" icon={<CalendarOutlined />}>
                    {t('ui.orders.delivery_failed_needs_new_date', 'Delivery failed: needs a new date')}
                  </Tag>
                ) : null}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.delivery_address', 'Delivery address')} span={2}>
                {formatAddressLabel(selectedOrder.delivery_address, t) || '—'}
              </Descriptions.Item>
            </Descriptions>

            {/* Money breakdown. Every line is PUBLISHED by the backend — the modal
                must never derive one figure by subtracting others, because the
                three discounts are independent columns and the total is computed
                once by compute_order_total. Discount rows render only when
                non-zero so an ordinary order keeps a compact breakdown. */}
            <Divider>{t('ui.orders.money_breakdown', 'Money Breakdown')}</Divider>
            <Descriptions column={2} bordered size="small">
              <Descriptions.Item label={t('ui.orders.subtotal', 'Subtotal')}>
                {formatMoney(selectedOrder.subtotal)} UZS
              </Descriptions.Item>
              {Number(selectedOrder.discount_amount) > 0 ? (
                <Descriptions.Item
                  label={t('ui.orders.subscription_discount', 'Subscription discount')}
                >
                  −{formatMoney(selectedOrder.discount_amount)} UZS
                </Descriptions.Item>
              ) : null}
              {Number(selectedOrder.loyalty_discount) > 0 ? (
                <Descriptions.Item label={t('ui.orders.loyalty_discount', 'Reward discount')}>
                  −{formatMoney(selectedOrder.loyalty_discount)} UZS
                </Descriptions.Item>
              ) : null}
              {Number(selectedOrder.tier_discount) > 0 ? (
                <Descriptions.Item
                  label={t('ui.orders.tier_discount', "Tier discount (customer's bot/web order)")}
                >
                  −{formatMoney(selectedOrder.tier_discount)} UZS
                </Descriptions.Item>
              ) : null}
              <Descriptions.Item label={t('ui.orders.delivery_fee', 'Delivery fee')}>
                {formatMoney(selectedOrder.delivery_fee)} UZS
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.order_total', 'Order Total')}>
                <strong>{formatMoney(selectedOrder.total_amount)} UZS</strong>
              </Descriptions.Item>
            </Descriptions>

            <Divider>{t('ui.orders.payment_summary', 'Payment Summary')}</Divider>
            <Descriptions column={3} bordered size="small">
              <Descriptions.Item label={t('ui.orders.total_amount', 'Total Amount')}>
                {formatMoney(selectedOrder.total_amount)} UZS
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.amount_collected', 'Collected')}>
                {formatMoney(selectedOrder.amount_collected)} UZS
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.outstanding_amount', 'Outstanding')}>
                {formatMoney(selectedOrder.outstanding_amount)} UZS
              </Descriptions.Item>
              {/* Reserved prepayment is cash the customer already handed over.
                  Showing only the gross made this modal disagree with the
                  driver's screen and the customer's COD statement, and the
                  Record Personal Card Payment button below pre-fills from
                  here — so the gross invited collecting it twice. */}
              {Number(selectedOrder.reserved_prepayment_amount) > 0 ? (
                <>
                  <Descriptions.Item
                    label={t('ui.orders.reserved_prepayment_amount', 'Covered by prepayment')}
                  >
                    {formatMoney(selectedOrder.reserved_prepayment_amount)} UZS
                  </Descriptions.Item>
                  <Descriptions.Item
                    label={t('ui.orders.net_outstanding_amount', 'Left to collect')}
                    span={2}
                  >
                    <strong>{formatMoney(selectedOrder.net_outstanding_amount)} UZS</strong>
                    <div style={{ color: '#8c8c8c' }}>
                      {t(
                        'ui.orders.net_outstanding_hint',
                        'The customer has already prepaid part of this order.',
                      )}
                    </div>
                  </Descriptions.Item>
                </>
              ) : null}
            </Descriptions>
            {isAdmin() && selectedOrder.is_collected_cash_editable ? (
              <Button
                icon={<EditOutlined />}
                onClick={openCashEdit}
                style={{ marginTop: 8 }}
              >
                {t('ui.orders.edit_collected_cash', 'Edit collected cash')}
                {selectedOrder.collected_cash_edit_window_remaining_hours != null
                  ? ` (${selectedOrder.collected_cash_edit_window_remaining_hours.toFixed(1)}h left)`
                  : ''}
              </Button>
            ) : isAdmin() && selectedOrder.collected_cash_edit_block_code ? (
              // Not hidden silently: the backend names why the edit is closed, and any code it
              // publishes is shown through its copy (describeCashEditWarning).
              <Alert
                type="info"
                showIcon
                style={{ marginTop: 8 }}
                data-testid="cash-edit-blocked"
                message={describeCashEditWarning(selectedOrder.collected_cash_edit_block_code, t)}
              />
            ) : null}

            <Divider>{t('ui.orders.fiscalization', 'Fiscalization')}</Divider>
            <Descriptions column={2} bordered size="small">
              <Descriptions.Item label={t('ui.orders.fiscalization_status', 'Fiscalization Status')}>
                <Tag color={fiscalizationStatusColor(selectedOrder.fiscalization_status)}>
                  {t(`ui.orders.fiscalization_${selectedOrder.fiscalization_status}`, selectedOrder.fiscalization_status || 'pending')}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.consume_marking_codes', 'Consume Marking Codes')}>
                {selectedOrder.consume_marking_codes ? t('ui.common.yes', 'Yes') : t('ui.common.no', 'No')}
              </Descriptions.Item>
              {/* B3: `payment_link` is an ARCHIVAL column — it survives
                  cancellation, delivery, settlement in cash at the door and a
                  rail conversion, so its truthiness never meant "payable". The
                  backend publishes `payable_payment_link`: the same URL, but
                  non-null only when `order_is_payable_online` says following it
                  works, so the gate and the href are one value. The raw column
                  is still read HERE and only here, to keep "issued, now dead"
                  distinguishable from "never issued" — the audit signal that is
                  the reason two fields exist instead of one boolean. */}
              <Descriptions.Item label={t('ui.orders.payment_link', 'Payment Link')}>
                {selectedOrder.payable_payment_link ? (
                  <a href={selectedOrder.payable_payment_link} target="_blank" rel="noreferrer">
                    {t('ui.orders.open_payment_link', 'Open payment link')}
                  </a>
                ) : selectedOrder.payment_link ? (
                  <span style={{ color: 'rgba(0, 0, 0, 0.45)' }}>
                    {t('ui.orders.payment_link_not_payable', 'Link issued, no longer payable')}
                  </span>
                ) : '—'}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.receipt_link', 'Receipt Link')}>
                {selectedOrderFiscalization?.provider_receipt_url ? (
                  <a href={selectedOrderFiscalization.provider_receipt_url} target="_blank" rel="noreferrer">
                    {t('ui.orders.open_receipt', 'Open receipt')}
                  </a>
                ) : '—'}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.receipt_id', 'Receipt ID')}>
                {selectedOrderFiscalization?.provider_receipt_id || '—'}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.fiscalization_failure_reason', 'Failure Reason')}>
                {selectedOrderFiscalization?.failure_reason || '—'}
              </Descriptions.Item>
            </Descriptions>

            {selectedOrder?.payment_provider && ['click', 'card'].includes(selectedOrder.payment_provider) && selectedOrder.fiscalization_status !== 'completed' && selectedOrder.fiscalization_status !== 'not_required' ? (
              <div style={{ marginTop: 16 }}>
                <AsyncButton
                  icon={<ReloadOutlined />}
                  disabled={!selectedOrder.payment_id}
                  loading={retryFiscalizationMutation.isPending}
                  onClick={() => retryFiscalizationMutation.mutateAsync(selectedOrder.payment_id)}
                >
                  {t('ui.orders.retry_fiscalization', 'Retry Fiscalization')}
                </AsyncButton>
              </div>
            ) : null}

            <Divider>{t('ui.orders.fiscalization_audit_trail', 'Fiscalization Audit Trail')}</Divider>
            {selectedOrderFiscalizationTrail.length ? (
              <Table
                dataSource={selectedOrderFiscalizationTrail}
                rowKey={(record) => `${record.action || 'event'}-${record.occurred_at || 'unknown'}-${record.actor_user_id ?? 'na'}`}
                pagination={false}
                size="small"
                columns={[
                  {
                    title: t('ui.orders.audit_action', 'Action'),
                    dataIndex: 'action',
                    key: 'action',
                    render: (value) => humanizeAuditAction(value),
                  },
                  {
                    title: t('ui.orders.audit_status', 'Status'),
                    dataIndex: 'success',
                    key: 'success',
                    render: (value) => (
                      <Tag color={value ? 'green' : 'red'}>
                        {value ? t('ui.common.success', 'Success') : t('ui.common.failed', 'Failed')}
                      </Tag>
                    ),
                  },
                  {
                    title: t('ui.orders.receipt_id', 'Receipt ID'),
                    key: 'provider_receipt_id',
                    render: (_, record) => record?.additional_data?.provider_receipt_id || '—',
                  },
                  {
                    title: t('ui.orders.error', 'Error'),
                    dataIndex: 'error_message',
                    key: 'error_message',
                    render: (value) => value || '—',
                  },
                  {
                    title: t('ui.orders.time', 'Time'),
                    dataIndex: 'occurred_at',
                    key: 'occurred_at',
                    render: (value) => formatDateTimeShort(value),
                  },
                ]}
              />
            ) : (
              <Alert type="info" showIcon message={t('ui.orders.no_fiscalization_audit_trail', 'No fiscalization audit trail recorded yet')} />
            )}

            <Divider>{t('ui.orders.payment_transactions', 'Payment Transactions')}</Divider>
            {selectedOrderPaymentTransactions.length ? (
              <Table
                dataSource={selectedOrderPaymentTransactions}
                rowKey="id"
                pagination={false}
                size="small"
                columns={[
                  {
                    title: t('ui.orders.transaction_type', 'Type'),
                    dataIndex: 'transaction_type',
                    key: 'transaction_type',
                  },
                  {
                    title: t('ui.orders.transaction_status', 'Status'),
                    dataIndex: 'status',
                    key: 'status',
                    render: (value, record) => (
                      <Tag color={record?.success ? 'green' : 'red'}>
                        {value || '—'}
                      </Tag>
                    ),
                  },
                  {
                    title: t('ui.orders.provider_transaction_id', 'Provider Transaction ID'),
                    dataIndex: 'provider_transaction_id',
                    key: 'provider_transaction_id',
                    render: (value) => value || '—',
                  },
                  {
                    title: t('ui.orders.notes', 'Notes'),
                    key: 'notes',
                    render: (_, record) => record.failure_reason || record.notes || '—',
                  },
                  {
                    title: t('ui.orders.time', 'Time'),
                    dataIndex: 'created_at',
                    key: 'created_at',
                    render: (value) => formatDateTimeShort(value),
                  },
                ]}
              />
            ) : (
              <Alert type="info" showIcon message={t('ui.orders.no_payment_transactions', 'No payment transactions recorded yet')} />
            )}

            <Divider>{t('ui.orders.click_callback_history', 'Click Callback History')}</Divider>
            {selectedOrderClickCallbacks.length ? (
              <Table
                dataSource={selectedOrderClickCallbacks}
                rowKey={(record) => `${record.stage || 'callback'}-${record.received_at || 'unknown'}-${record?.response?.error ?? 'na'}`}
                pagination={false}
                size="small"
                columns={[
                  {
                    title: t('ui.orders.callback_stage', 'Stage'),
                    dataIndex: 'stage',
                    key: 'stage',
                  },
                  {
                    title: t('ui.orders.callback_result', 'Result'),
                    key: 'result',
                    render: (_, record) => {
                      const responseError = record?.response?.error;
                      if (responseError === 0) {
                        return <Tag color="green">{t('ui.common.success', 'Success')}</Tag>;
                      }
                      if (responseError !== undefined && responseError !== null) {
                        return <Tag color="red">{`${responseError}`}</Tag>;
                      }
                      return '—';
                    },
                  },
                  {
                    title: t('ui.orders.callback_note', 'Note'),
                    key: 'note',
                    render: (_, record) => record?.response?.error_note || record?.request?.error_note || '—',
                  },
                  {
                    title: t('ui.orders.time', 'Time'),
                    dataIndex: 'received_at',
                    key: 'received_at',
                    render: (value) => formatDateTimeShort(value),
                  },
                ]}
              />
            ) : (
              <Alert type="info" showIcon message={t('ui.orders.no_click_callbacks', 'No Click callback history recorded yet')} />
            )}

            <Divider>{t('ui.orders.marking_code_summary', 'Marking-Code Summary')}</Divider>
            <Row gutter={[16, 16]}>
              {Object.entries(selectedOrderMarkingSummary.events || {}).length ? (
                Object.entries(selectedOrderMarkingSummary.events || {}).map(([event, count]) => (
                  <Col xs={12} md={6} key={event}>
                    <Card>
                      <Statistic title={t(`ui.orders.marking_code_event_${event}`, event)} value={count} />
                    </Card>
                  </Col>
                ))
              ) : (
                <Col span={24}>
                  <Alert type="info" showIcon message={t('ui.orders.no_marking_code_activity', 'No marking-code activity recorded for this order')} />
                </Col>
              )}
            </Row>

            {markingCodeRows.length ? (
              <Table
                style={{ marginTop: 16 }}
                dataSource={markingCodeRows}
                rowKey="orderItemId"
                pagination={false}
                size="small"
                columns={[
                  {
                    title: t('ui.orders.order_item', 'Order Item'),
                    dataIndex: 'orderItemId',
                    key: 'orderItemId',
                    render: (value) => `#${value}`,
                  },
                  {
                    title: t('ui.orders.marking_codes', 'Marking Codes'),
                    dataIndex: 'codes',
                    key: 'codes',
                    render: (codes) => (
                      <Space wrap>
                        <Tag color="blue">
                          {t('ui.orders.marking_codes_count', '{{count}} codes').replace('{{count}}', (codes || []).length)}
                        </Tag>
                        {(codes || []).map((code) => (
                          <Tag key={code} style={{ fontFamily: 'monospace' }}>{code}</Tag>
                        ))}
                      </Space>
                    ),
                  },
                ]}
              />
            ) : null}

            <Divider>{t('ui.orders.marking_code_activity', 'Marking-Code Activity')}</Divider>
            {selectedOrderMarkingActivity.length ? (
              <Table
                dataSource={selectedOrderMarkingActivity}
                rowKey="id"
                pagination={false}
                size="small"
                columns={[
                  {
                    title: t('ui.orders.action', 'Action'),
                    dataIndex: 'action',
                    key: 'action',
                    render: (value) => value ? (
                      <Tag color={getMarkingActionColor(value)}>
                        {t(`ui.orders.marking_code_event_${value}`, value)}
                      </Tag>
                    ) : '—',
                  },
                  {
                    title: t('ui.orders.marking_code', 'Marking Code'),
                    dataIndex: 'code',
                    key: 'code',
                    render: (value) => value ? <Tag style={{ fontFamily: 'monospace' }}>{value}</Tag> : '—',
                  },
                  {
                    title: t('ui.orders.order_item', 'Order Item'),
                    dataIndex: 'order_item_id',
                    key: 'order_item_id',
                    render: (value) => `#${value}`,
                  },
                  {
                    title: t('ui.orders.notes', 'Notes'),
                    key: 'notes',
                    render: (_, record) => record.notes || record?.event_metadata?.reason || '—',
                  },
                  {
                    title: t('ui.orders.time', 'Time'),
                    dataIndex: 'occurred_at',
                    key: 'occurred_at',
                    render: (value) => formatDateTimeShort(value),
                  },
                ]}
              />
            ) : (
              <Alert type="info" showIcon message={t('ui.orders.no_marking_code_activity', 'No marking-code activity recorded for this order')} />
            )}

            <Divider>{t('ui.orders.order_items', 'Order Items')}</Divider>
            <Spin spinning={orderDetailsLoading}>
              <Table
                dataSource={detailDisplayItems}
                rowKey={(record) => record.id ?? `${record.product_id}-${record.standalone ? 'r' : 'p'}`}
                pagination={false}
                size="small"
                columns={[
                  {
                    title: t('ui.orders.product_name', 'Product'),
                    dataIndex: 'product_name',
                    key: 'product_name',
                    render: (name, record) => (
                      <span>
                        {name}
                        {(record.bonusQty > 0 || record.standalone) ? (
                          <Tag color="gold" style={{ marginLeft: 6 }}>
                            🎁 {t('ui.orders.reward', 'Reward')}
                          </Tag>
                        ) : null}
                      </span>
                    ),
                  },
                  {
                    title: t('ui.orders.quantity', 'Qty'),
                    dataIndex: 'quantity',
                    key: 'quantity',
                    width: 120,
                    align: 'center',
                    render: (qty, record) => (
                      <span>
                        {qty}
                        {record.bonusQty > 0 ? ` (+${record.bonusQty} ${t('ui.orders.free', 'free')})` : ''}
                      </span>
                    ),
                  },
                  {
                    title: t('ui.orders.unit_price', 'Unit Price'),
                    dataIndex: 'unit_price',
                    key: 'unit_price',
                    width: 140,
                    align: 'right',
                    render: (price, record) =>
                      record.standalone
                        ? <span style={{ color: '#52c41a', fontWeight: 600 }}>{t('ui.orders.free', 'Free')}</span>
                        : record.courtesy_quantity > 0
                          ? courtesyLineParts(record)
                            .map((part) => `${part.quantity} × ${formatMoney(part.unitPrice)} UZS`)
                            .join(' + ')
                          : `${formatMoney(price)} UZS`,
                  },
                  {
                    title: t('ui.orders.total_price', 'Total'),
                    dataIndex: 'total_price',
                    key: 'total_price',
                    width: 140,
                    align: 'right',
                    render: (price, record) =>
                      record.standalone
                        ? <span style={{ fontWeight: 600, color: '#52c41a' }}>{t('ui.orders.free', 'Free')}</span>
                        : <span style={{ fontWeight: 600 }}>{formatMoney(price)} UZS</span>,
                  },
                ]}
                footer={() => (
                  <div style={{ textAlign: 'right' }}>
                    <strong>{t('ui.orders.order_total', 'Order Total')}: </strong>
                    <span style={{ fontSize: 16, color: '#52c41a', fontWeight: 600 }}>
                      {formatMoney(selectedOrder.total_amount)} UZS
                    </span>
                  </div>
                )}
              />
            </Spin>

            <Divider>{t('ui.orders.order_changes', 'Order Changes')}</Divider>
            {editHistoryLoading ? (
              <Spin />
            ) : editHistoryEntries.length ? (
              <Table
                dataSource={editHistoryEntries}
                rowKey="id"
                pagination={false}
                size="small"
                expandable={{
                  expandedRowRender: (record) => (record.diff?.kind === 'address_change' ? (
                    <div style={{ padding: 8 }}>
                      <div>
                        {t('ui.orders.history_address_change', 'Address: {{before}} → {{after}}', {
                          before: formatAddressLabel(record.diff.address_before, t) || '—',
                          after: formatAddressLabel(record.diff.address_after, t) || '—',
                        })}
                      </div>
                      {/* A branch line only when the order moved between outlets (C4). */}
                      {record.diff.branch_before?.outlet_id !== record.diff.branch_after?.outlet_id ? (
                        <div>
                          {t('ui.orders.history_branch_change', 'Branch: {{before}} → {{after}}', {
                            before: record.diff.branch_before?.outlet_name || '—',
                            after: record.diff.branch_after?.outlet_name || '—',
                          })}
                        </div>
                      ) : null}
                      {typeof record.diff.pin_moved_m === 'number' ? (
                        <div>
                          {t('ui.orders.history_pin_moved', 'Pin moved ~{{distance}} m', { distance: record.diff.pin_moved_m })}
                        </div>
                      ) : null}
                    </div>
                  ) : (
                    <div style={{ padding: 8 }}>
                      <Descriptions size="small" column={2} bordered>
                        <Descriptions.Item label={t('ui.orders.totals_before', 'Totals before')}>
                          {formatMoney(record.diff?.totals_before?.total_amount)} UZS
                        </Descriptions.Item>
                        <Descriptions.Item label={t('ui.orders.totals_after', 'Totals after')}>
                          {formatMoney(record.diff?.totals_after?.total_amount)} UZS
                        </Descriptions.Item>
                      </Descriptions>
                      <div style={{ marginTop: 8 }}>
                        <strong>{t('ui.orders.items_before', 'Items before')}:</strong>
                        <ul style={{ margin: '4px 0 8px 16px' }}>
                          {(record.diff?.items_before || []).map((it, idx) => (
                            <li key={`b-${idx}`}>
                              {it.product_name || it.product?.name || `#${it.product_id}`} × {it.quantity}
                            </li>
                          ))}
                        </ul>
                        <strong>{t('ui.orders.items_after', 'Items after')}:</strong>
                        <ul style={{ margin: '4px 0 8px 16px' }}>
                          {(record.diff?.items_after || []).map((it, idx) => (
                            <li key={`a-${idx}`}>
                              {it.product_name || it.product?.name || `#${it.product_id}`} × {it.quantity}
                            </li>
                          ))}
                        </ul>
                        {(record.diff?.warnings || []).length ? (
                          <Alert
                            type="warning"
                            showIcon
                            message={t('ui.orders.edit_warnings', 'Warnings')}
                            description={renderEditWarnings(record.diff.warnings || [])}
                          />
                        ) : null}
                      </div>
                    </div>
                  )),
                }}
                columns={[
                  {
                    title: t('ui.orders.edited_at', 'When'),
                    dataIndex: 'edited_at',
                    key: 'edited_at',
                    render: (value) => formatDateTimeShort(value),
                  },
                  {
                    title: t('ui.orders.edited_by', 'By'),
                    key: 'edited_by',
                    render: (_, record) => record.edited_by_user?.name || record.edited_by_user_id,
                  },
                  {
                    title: t('ui.orders.edit_reason', 'Reason'),
                    dataIndex: 'reason',
                    key: 'reason',
                  },
                  {
                    title: t('ui.orders.edit_post_delivery', 'Post-delivery'),
                    dataIndex: 'is_post_delivery',
                    key: 'is_post_delivery',
                    render: (value) => (
                      <Tag color={value ? 'orange' : 'default'}>
                        {value ? t('ui.common.yes', 'Yes') : t('ui.common.no', 'No')}
                      </Tag>
                    ),
                  },
                ]}
              />
            ) : (
              <Alert type="info" showIcon message={t('ui.orders.no_edit_history', 'No admin edits recorded for this order')} />
            )}

            {selectedOrder.payment_timeline?.timeline?.length ? (
              <>
                <Divider>{t('ui.orders.payment_timeline', 'Payment Timeline')}</Divider>
                <Table
                  dataSource={selectedOrder.payment_timeline.timeline}
                  rowKey={(record) => `${record.type}-${record.timestamp || record.notes || 'row'}`}
                  pagination={false}
                  size="small"
                  columns={[
                    {
                      title: t('ui.orders.timeline_type', 'Type'),
                      dataIndex: 'type',
                      key: 'type',
                    },
                    {
                      title: t('ui.orders.timeline_timestamp', 'Timestamp'),
                      dataIndex: 'timestamp',
                      key: 'timestamp',
                    },
                    {
                      title: t('ui.orders.timeline_amount', 'Amount'),
                      key: 'amount',
                      render: (_, record) => `${formatMoney(record.allocated_amount ?? record.amount)} UZS`,
                    },
                    {
                      // Scope + dual attribution stamps (spec §9): a workplace
                      // collection must not read as personal cash, and a
                      // cross-customer settlement must be traceable.
                      title: t('ui.orders.timeline_scope', 'Scope'),
                      key: 'scope',
                      render: (_, record) => {
                        const label = describeAllocationScope(record, t);
                        return label ? <Tag color="purple">{label}</Tag> : '—';
                      },
                    },
                    {
                      title: t('ui.orders.timeline_notes', 'Notes'),
                      dataIndex: 'notes',
                      key: 'notes',
                      render: (value) => value || '—',
                    },
                  ]}
                />
              </>
            ) : null}

            <div style={{ marginTop: 16, textAlign: 'right' }}>
              <Space>
                {/* Same published answer as the Payment Link row above. An
                    action button has no audit duty, so there is no dead-link
                    branch here — it simply is not offered. */}
                {selectedOrder.payable_payment_link ? (
                  <Button
                    icon={<LinkOutlined />}
                    href={selectedOrder.payable_payment_link}
                    target="_blank"
                  >
                    {t('ui.orders.open_payment_link', 'Open Payment Link')}
                  </Button>
                ) : null}
                {/* Rail-agnostic: any order that still owes money can be settled.
                    Was `payment_method === 'cash' || (electronic && payment_status
                    in pending|cancelled|failed)`, which hid this button for a
                    `partially_paid` electronic order — exactly the case the
                    order-edit cascade tells the admin to use it for. Prod order
                    961: a Click order edited upward at the door had a real
                    30,000 outstanding and no way to settle it anywhere in the UI.
                    Backend settles it in place, leaving the rail and the fiscal
                    receipt untouched.
                    See docs/superpowers/plans/2026-08-08-open-receivable-ssot.md */}
                {(selectedOrder.payment_method === 'cash' ||
                  Number(selectedOrder.outstanding_amount) > 0) ? (
                  <Button
                    icon={<DollarOutlined />}
                    // A held order's money waits with it (O7): the backend refuses the recording with
                    // ORDER_AWAITING_STAFF_APPROVAL, so the button reads the backend's own flag.
                    disabled={
                      ['cancelled', 'returned'].includes(selectedOrder.status)
                      || Boolean(selectedOrder.awaiting_staff_approval)
                    }
                    onClick={() => {
                      const due = collectableOutstanding(selectedOrder);
                      personalCardForm.setFieldsValue({
                        amount: due,
                        notes: '',
                      });
                      setPersonalCardPreview(null);
                      setIsPersonalCardModalVisible(true);
                      // setFieldsValue doesn't fire onChange, so project the
                      // pre-filled amount explicitly — otherwise the preview stays
                      // blank until the admin edits the field.
                      requestPersonalCardPreview(due);
                    }}
                  >
                    {t('ui.orders.record_personal_card_payment', 'Record Personal Card Payment')}
                  </Button>
                ) : null}
                {selectedOrder.is_editable ? (
                  <Button
                    icon={<EditOutlined />}
                    onClick={handleOpenEditItems}
                  >
                    {t('ui.orders.edit_items', 'Edit Items')}
                    {selectedOrder.edit_window_remaining_hours != null
                      ? ` (${selectedOrder.edit_window_remaining_hours.toFixed(1)}h left)`
                      : ''}
                  </Button>
                ) : null}
                {selectedOrder.can_reschedule ? (
                  <Button icon={<CalendarOutlined />} onClick={() => setRescheduleOrderId(selectedOrder.id)}>
                    {t('ui.orders.reschedule', 'Reschedule')}
                  </Button>
                ) : null}
                {selectedOrder.can_change_address ? (
                  <Button icon={<EnvironmentOutlined />} onClick={() => setChangeAddressOrderId(selectedOrder.id)}>
                    {t('ui.orders.change_address', 'Change address')}
                  </Button>
                ) : null}
                <Button
                  type="primary"
                  onClick={() => {
                    setIsDetailModalVisible(false);
                    handleUpdateStatus(selectedOrder);
                  }}
                >
                  {t('ui.orders.update_status', 'Update Status')}
                </Button>
                <Button onClick={() => setIsDetailModalVisible(false)}>{t('ui.orders.close', 'Close')}</Button>
              </Space>
            </div>
          </div>
        ) : null}
      </Modal>

      {/* Mounted per open. Its portal is appended after the detail modal's, so it stacks on top
          when opened from the detail footer, and each open re-reads the order from scratch. */}
      {rescheduleOrderId != null ? (
        <RescheduleOrderModal
          orderId={rescheduleOrderId}
          open
          onClose={() => setRescheduleOrderId(null)}
          onRescheduled={handleRescheduled}
        />
      ) : null}

      {/* Mounted per open, like the reschedule modal: each open re-reads the options. */}
      {changeAddressOrderId != null ? (
        <ChangeAddressModal
          orderId={changeAddressOrderId}
          open
          onClose={() => setChangeAddressOrderId(null)}
          onChanged={handleAddressChanged}
        />
      ) : null}

      <Modal
        title={`${t('ui.orders.update_order_status', 'Update Order Status')} - ${selectedOrder?.order_number || ''}`}
        open={isStatusModalVisible}
        onCancel={() => setIsStatusModalVisible(false)}
        footer={null}
      >
        <Form form={statusForm} layout="vertical" onFinish={(values) => {
          // F6: a cancel or return is confirmed first. CloseOrderDialog sends it, with the reason
          // typed here.
          if (closesOrder(values.status)) {
            setCloseRequest({ order: selectedOrder, status: values.status, reason: values.reason, notes: values.notes });
            return;
          }
          updateOrderMutation.mutate({
            orderId: selectedOrder.id,
            status: values.status,
            notes: values.notes,
            ...(values.status === 'delivered' && values.bottles_returned != null
              ? { bottles_returned: values.bottles_returned }
              : {}),
          });
        }}>
          {selectedOrder?.awaiting_new_date ? (
            <AwaitingNewDateNotice onRescheduleInstead={() => handleRescheduleInstead(selectedOrder)} />
          ) : null}
          <Form.Item
            name="status"
            label={t('ui.orders.new_status', 'New Status')}
            rules={[{ required: true, message: t('ui.orders.select_status_required', 'Please select a status') }]}
            extra={
              allowedNextStatuses && allowedNextStatuses.size === 0
                ? t('ui.orders.no_valid_transitions', 'This order is in a terminal state and cannot be updated.')
                : undefined
            }
          >
            <Select
              disabled={allowedNextStatuses ? allowedNextStatuses.size === 0 : false}
              notFoundContent={t('ui.orders.no_valid_transitions', 'No valid transitions available.')}
            >
              {orderStatuses
                .filter((status) => (allowedNextStatuses ? allowedNextStatuses.has(status.value) : true))
                .map((status) => (
                  <Option key={status.value} value={status.value}>
                    {t(`ui.orders.status_${status.value}`, status.label)}
                  </Option>
                ))}
            </Select>
          </Form.Item>
          {watchedStatusValue === 'delivered' && (
            <Form.Item
              name="bottles_returned"
              label={t('ui.orders.bottles_returned', 'Bottles Returned')}
              extra={t('ui.orders.bottles_returned_hint', 'Number of returnable bottles collected from customer (optional)')}
            >
              <InputNumber min={0} style={{ width: '100%' }} placeholder="0" />
            </Form.Item>
          )}
          {isClosingStatus ? <AdminReasonField /> : null}
          {/* Whatever the status, this text is written to the history `notes`, which the
              customer's order timeline prints. */}
          <Form.Item name="notes" label={t('ui.orders.notes_customer_visible', 'Note to the customer (optional)')}>
            <Input.TextArea rows={3} placeholder={t('ui.orders.notes_placeholder', 'Notes')} />
          </Form.Item>
          <DeliveredRefusal
            refusal={deliveredRefusal.refusal}
            overriding={updateOrderMutation.isPending}
            onOverride={() => updateOrderMutation.mutate({ ...deliveredRefusal.refusal.request, override_missing_units: true })}
          />
          <Form.Item style={{ marginBottom: 0, textAlign: 'right' }}>
            <Space>
              <Button onClick={() => setIsStatusModalVisible(false)}>{t('ui.orders.close', 'Close')}</Button>
              {/* While the order waits for a new date, Reschedule instead is the primary action. */}
              <AsyncButton
                type={selectedOrder?.awaiting_new_date ? 'default' : 'primary'}
                htmlType="submit"
                loading={updateOrderMutation.isPending}
              >
                {t('ui.orders.update_status', 'Update Status')}
              </AsyncButton>
            </Space>
          </Form.Item>
        </Form>
      </Modal>

      {/* Mounted per open, like RescheduleOrderModal above. Its portal is appended after the Update
          Status modal's, so the confirmation stacks on top of the modal that asked for it, and
          each open starts with an empty reason. */}
      {closeRequest ? (
        <CloseOrderDialog
          request={closeRequest}
          loading={updateOrderMutation.isPending}
          onConfirm={handleConfirmClose}
          onRescheduleInstead={() => handleRescheduleInstead(closeRequest.order)}
          onClose={() => setCloseRequest(null)}
        />
      ) : null}

      <Modal
        title={t('ui.orders.create_order', 'Create Order')}
        open={isCreateModalVisible}
        onCancel={createOrderReset}
        footer={null}
        width={760}
      >
        <Form form={createOrderForm} layout="vertical" onFinish={handleCreateOrderSubmit} initialValues={{ items: [{}], consume_marking_codes: false, window_preset: 'anytime' }}>
          {createOrderErrors.length > 0 ? (
            <Alert
              type="error"
              showIcon
              style={{ marginBottom: 16 }}
              message={t('ui.orders.order_create_validation_title', 'Could not create order')}
              description={
                <ul style={{ margin: 0, paddingLeft: 18 }}>
                  {createOrderErrors.map((errorText) => (
                    <li key={errorText}>{errorText}</li>
                  ))}
                </ul>
              }
            />
          ) : null}

          <Form.Item
            name="user_id"
            label={t('ui.orders.select_customer', 'Select Customer')}
            rules={[{ required: true, message: t('ui.orders.customer_required', 'Please select a customer') }]}
          >
            <Select
              showSearch
              placeholder={t('ui.orders.search_customer', 'Search customer by name or phone')}
              filterOption={false}
              onSearch={handleUserSearch}
              onChange={handleUserSelect}
              loading={isUsersFetching}
              options={userOptions}
              notFoundContent={
                isUsersFetching
                  ? t('ui.common.searching', 'Searching...')
                  : userSearchTerm.length < 2
                    ? t('ui.orders.search_customer_hint', 'Type at least 2 characters to search')
                    : t('ui.orders.no_customers_found', 'No users found')
              }
            />
          </Form.Item>

          <Form.Item
            name="delivery_address_id"
            label={t('ui.orders.select_address', 'Select Delivery Address')}
            rules={[{ required: true, message: t('ui.orders.address_required', 'Please select a delivery address') }]}
          >
            <Select
              placeholder={
                selectedUserId
                  ? userAddresses.length > 0
                    ? t('ui.orders.select_address_placeholder', 'Select an address')
                    : t('ui.orders.no_addresses', 'No addresses found for this user')
                  : t('ui.orders.select_customer_first', 'Select a customer first')
              }
              disabled={!selectedUserId || userAddresses.length === 0}
            >
              {/* The backend's `in_delivery_zone` answer: the create refuses an address outside
                  the zone (ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE), so the picker never offers one. */}
              {userAddresses.map((address) => (
                <Option key={address.id} value={address.id} disabled={address.in_delivery_zone === false}>
                  {address.in_delivery_zone === false
                    ? `${formatAddressLabel(address, t)} — ${t(...ADDRESS_DISABLED_REASONS.OUTSIDE_ZONE)}`
                    : formatAddressLabel(address, t)}
                </Option>
              ))}
            </Select>
          </Form.Item>

          {selectedUserId && userAddresses.length === 0 ? (
            <div
              style={{
                background: '#fff7e6',
                border: '1px solid #ffd591',
                borderRadius: 6,
                padding: 12,
                marginBottom: 16,
              }}
            >
              <UserOutlined style={{ marginRight: 8 }} />
              {t('ui.orders.no_address_hint', 'This user has no saved addresses. Please add an address from the Users page first.')}
            </div>
          ) : null}

          {selectedUserId && paymentRestrictions?.cod_restricted ? (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 16 }}
              message={t('ui.orders.cod_restricted', 'Cash on delivery is restricted for this customer')}
              description={t(
                'ui.orders.cod_restricted_description',
                'This customer has reached the active COD debt limit. Use one of the prepaid methods below.',
              )}
            />
          ) : null}

          <Divider>{t('ui.orders.order_items', 'Order Items')}</Divider>
          <Form.List name="items">
            {(fields, { add, remove }) => (
              <>
                {fields.map(({ key, name, ...restField }) => (
                  <Row key={key} gutter={16} align="middle">
                    <Col span={14}>
                      <Form.Item
                        {...restField}
                        name={[name, 'product_id']}
                        rules={[{ required: true, message: t('ui.orders.product_required', 'Select product') }]}
                      >
                        <Select
                          showSearch
                          placeholder={t('ui.orders.select_product', 'Select product')}
                          optionFilterProp="children"
                          filterOption={(input, option) => String(option.children).toLowerCase().includes(input.toLowerCase())}
                        >
                          {(productsData?.data?.items || []).map((product) => {
                            const effectivePrice = getEffectiveProductPrice(product);
                            return (
                              <Option key={product.id} value={product.id}>
                                {product.name} - {formatMoney(effectivePrice)} UZS
                                {String(product.pricing_source || '').startsWith('contract') ? ' (Contract)' : ''}
                              </Option>
                            );
                          })}
                        </Select>
                      </Form.Item>
                    </Col>
                    <Col span={6}>
                      <Form.Item
                        {...restField}
                        name={[name, 'quantity']}
                        rules={[{ required: true, message: t('ui.orders.quantity_required', 'Qty') }]}
                        initialValue={1}
                      >
                        <Select placeholder={t('ui.orders.quantity', 'Qty')}>
                          {Array.from({ length: 100 }, (_, index) => index + 1).map((value) => (
                            <Option key={value} value={value}>{value}</Option>
                          ))}
                        </Select>
                      </Form.Item>
                    </Col>
                    <Col span={4}>
                      {fields.length > 1 ? (
                        <Button type="text" danger icon={<MinusCircleOutlined />} onClick={() => remove(name)} />
                      ) : null}
                    </Col>
                  </Row>
                ))}
                <Form.Item>
                  <Button type="dashed" onClick={() => add()} block icon={<PlusOutlined />}>
                    {t('ui.orders.add_item', 'Add Item')}
                  </Button>
                </Form.Item>
              </>
            )}
          </Form.List>

          <Form.Item
            name="payment_method"
            label={t('ui.orders.payment_method', 'Payment Method')}
            rules={[{ required: true, message: t('ui.orders.payment_method_required', 'Please select a payment method') }]}
          >
            <Select
              loading={paymentMethodsLoading}
              disabled={!selectedUserId || !watchedAddressId || userPaymentMethods.length === 0}
              placeholder={
                !selectedUserId
                  ? t('ui.orders.select_customer_first', 'Select a customer first')
                  : !watchedAddressId
                    ? t('ui.orders.address_required', 'Please select a delivery address')
                    : t('ui.orders.select_payment_method', 'Select a payment method')
              }
            >
              {userPaymentMethods.map((method) => (
                <Option key={method.method} value={method.method}>
                  {t(`ui.orders.payment_${method.method}`, method.name || method.method)}
                </Option>
              ))}
            </Select>
          </Form.Item>

          {/* A failed menu read is said once: the API interceptor toasts the failed request, and the form keeps this
              line under the method field while the read fails (a toast here repeated on every line change). */}
          {paymentMenuQuery.isError ? (
            <Alert
              type="error"
              showIcon
              style={{ marginBottom: 16 }}
              message={t('ui.orders.load_customer_context_failed', 'Failed to load customer payment context')}
            />
          ) : null}

          {basketLeavesNoMethod ? (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 16 }}
              message={t('ui.orders.no_rails_basket', 'No payment method fits all of these items together. Change the items to go on.')}
            />
          ) : null}

          {watchedPaymentMethod === 'business_account' ? (
            <Form.Item
              name="consume_marking_codes"
              label={t('ui.orders.consume_marking_codes', 'Consume Marking Codes')}
              valuePropName="checked"
              extra={t(
                'ui.orders.consume_marking_codes_help',
                'Leave disabled unless this business-account order should permanently consume product marking codes.',
              )}
            >
              <Switch />
            </Form.Item>
          ) : null}

          <DeliverySchedulePicker
            minDate={createScheduleBounds.minDate}
            maxDate={createScheduleBounds.maxDate}
          />

          <Form.Item name="delivery_notes" label={t('ui.orders.delivery_notes', 'Delivery Notes')}>
            <Input.TextArea rows={2} placeholder={t('ui.orders.delivery_notes_placeholder', 'Any special delivery instructions...')} />
          </Form.Item>

          <OrderQuotePanel
            quote={quoteQuery.data}
            loading={quoteQuery.isFetching}
            error={quoteQuery.error}
            priceChanged={priceChangedNote}
          />

          <Form.Item style={{ marginBottom: 0, textAlign: 'right' }}>
            <Space>
              <Button onClick={createOrderReset}>{t('ui.common.cancel', 'Cancel')}</Button>
              <AsyncButton
                type="primary"
                htmlType="submit"
                loading={createOrderMutation.isPending}
                disabled={quoteQuery.isFetching || paymentMenuQuery.isFetching}
                icon={<ShoppingCartOutlined />}
              >
                {t('ui.orders.create_order', 'Create Order')}
              </AsyncButton>
            </Space>
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={t('ui.orders.record_personal_card_payment', 'Record Personal Card Payment')}
        open={isPersonalCardModalVisible}
        onCancel={closePersonalCardModal}
        onOk={() => personalCardForm.submit()}
        confirmLoading={recordPersonalCardPaymentMutation.isPending}
      >
        <Form
          form={personalCardForm}
          layout="vertical"
          onFinish={(values) => {
            if (!selectedOrder?.id || !selectedOrder?.user_id) {
              message.error(t('ui.orders.order_context_missing', 'Order context is missing'));
              return;
            }
            recordPersonalCardPaymentMutation.mutate({
              customer_id: selectedOrder.user_id,
              order_id: selectedOrder.id,
              amount: values.amount,
              notes: values.notes,
              source: 'personal_card_transfer',
              proof_data: { channel: 'admin_ui_orders' },
            });
          }}
        >
          <Form.Item label={t('ui.orders.order_number', 'Order Number')}>
            <Input value={selectedOrder?.order_number} disabled />
          </Form.Item>
          <Form.Item label={t('ui.orders.outstanding_amount', 'Outstanding')}>
            <Input value={`${formatMoney(collectableOutstanding(selectedOrder))} UZS`} disabled />
          </Form.Item>
          <Form.Item name="amount" label={t('ui.orders.amount', 'Amount')} rules={[{ required: true, message: t('ui.orders.amount_required', 'Amount is required') }]}>
            <Input type="number" min={0} onChange={(e) => requestPersonalCardPreview(e.target.value)} />
          </Form.Item>

          {personalCardPreviewLoading && (
            <div style={{ marginBottom: 16 }}>
              <Spin size="small" />{' '}
              <span style={{ color: '#8c8c8c' }}>
                {t('ui.orders.personal_card_preview_loading', 'Calculating allocation…')}
              </span>
            </div>
          )}

          {!personalCardPreviewLoading && personalCardPreview && (
            <Alert
              type={personalCardPreview.remaining_as_credit > 0 ? 'warning' : 'info'}
              style={{ marginBottom: 16 }}
              message={t('ui.orders.personal_card_preview_title', 'Where this payment will go')}
              description={
                <Descriptions column={1} size="small" style={{ marginTop: 4 }}>
                  <Descriptions.Item label={t('ui.orders.personal_card_preview_this_order', 'Applied to this order')}>
                    {formatMoney(personalCardPreview.applied_to_order)} UZS
                    {personalCardPreview.order_outstanding_after > 0 && (
                      <span style={{ color: '#8c8c8c' }}>
                        {' '}
                        ({t('ui.orders.personal_card_preview_still_owing', 'still owing')}{' '}
                        {formatMoney(personalCardPreview.order_outstanding_after)} UZS)
                      </span>
                    )}
                  </Descriptions.Item>

                  {(personalCardPreview.spill_allocations || []).map((spill) => (
                    <Descriptions.Item
                      key={spill.order_id}
                      label={
                        <>
                          {t('ui.orders.personal_card_preview_other_debt', 'Applied to debt')}{' '}
                          <Tag>{spill.order_number}</Tag>
                        </>
                      }
                    >
                      {formatMoney(spill.amount)} UZS
                      <span style={{ color: '#8c8c8c' }}>
                        {' '}
                        ({formatMoney(spill.outstanding_before)} → {formatMoney(spill.outstanding_after)} UZS)
                      </span>
                    </Descriptions.Item>
                  ))}

                  {personalCardPreview.remaining_as_credit > 0 && (
                    <Descriptions.Item
                      label={t('ui.orders.personal_card_preview_credit', 'Left as customer credit')}
                    >
                      {formatMoney(personalCardPreview.remaining_as_credit)} UZS
                      <div style={{ color: '#8c8c8c' }}>
                        {t(
                          'ui.orders.personal_card_preview_credit_hint',
                          'No outstanding delivered order can absorb this. It stays as prepaid credit for future orders.',
                        )}
                      </div>
                    </Descriptions.Item>
                  )}
                </Descriptions>
              }
            />
          )}

          <Form.Item name="notes" label={t('ui.orders.notes', 'Notes')} rules={[{ required: true, message: t('ui.orders.notes_required', 'Notes are required') }]}>
            <Input.TextArea rows={3} placeholder={t('ui.orders.personal_card_notes_placeholder', 'Example: Customer transferred to owner personal card')} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={
          editItemsStep === 1
            ? `${t('ui.orders.edit_items', 'Edit Items')} — ${selectedOrder?.order_number || ''}`
            : `${t('ui.orders.edit_preview_title', 'Confirm Order Edit')} — ${selectedOrder?.order_number || ''}`
        }
        open={isEditItemsModalVisible}
        onCancel={handleCloseEditItems}
        footer={null}
        width={820}
        destroyOnClose
      >
        {editItemsStep === 1 ? (
          <Form form={editItemsForm} layout="vertical">
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 16 }}
              message={t(
                'ui.orders.edit_items_hint',
                'Set the FINAL desired quantity per line. 0 removes a line. Add new rows to insert new line items.',
              )}
            />
            <Form.List name="items">
              {(fields, { add, remove }) => (
                <>
                  {fields.map(({ key, name, ...restField }) => (
                    <Row key={key} gutter={16} align="middle">
                      <Col span={2} style={{ textAlign: 'right', color: '#999' }}>#{name + 1}</Col>
                      <Col span={12}>
                        <Form.Item
                          {...restField}
                          name={[name, 'product_id']}
                          rules={[{ required: true, message: t('ui.orders.product_required', 'Select product') }]}
                        >
                          <Select
                            showSearch
                            placeholder={t('ui.orders.select_product', 'Select product')}
                            optionFilterProp="children"
                            filterOption={(input, option) => String(option.children).toLowerCase().includes(input.toLowerCase())}
                          >
                            {(productsData?.data?.items || []).map((product) => {
                              const effectivePrice = getEffectiveProductPrice(product);
                              return (
                                <Option key={product.id} value={product.id}>
                                  {product.name} - {formatMoney(effectivePrice)} UZS
                                </Option>
                              );
                            })}
                          </Select>
                        </Form.Item>
                      </Col>
                      <Col span={6}>
                        <Form.Item
                          {...restField}
                          name={[name, 'quantity']}
                          rules={[{ required: true, message: t('ui.orders.quantity_required', 'Qty') }]}
                        >
                          <InputNumber
                            min={0}
                            style={{ width: '100%' }}
                            placeholder={t('ui.orders.quantity', 'Qty')}
                          />
                        </Form.Item>
                      </Col>
                      <Col span={2}>
                        <Form.Item {...restField} name={[name, 'order_item_id']} hidden>
                          <Input />
                        </Form.Item>
                        <Button type="text" danger icon={<MinusCircleOutlined />} onClick={() => remove(name)} />
                      </Col>
                    </Row>
                  ))}
                  <Form.Item>
                    <Button type="dashed" onClick={() => add({ order_item_id: null })} block icon={<PlusOutlined />}>
                      {t('ui.orders.add_item', 'Add Item')}
                    </Button>
                  </Form.Item>
                </>
              )}
            </Form.List>

            <Form.Item
              name="reason"
              label={t('ui.orders.edit_reason', 'Reason')}
              rules={[
                { required: true, message: t('ui.orders.reason_required', 'Reason is required') },
                { min: 3, message: t('ui.orders.reason_min_length', 'Reason must be at least 3 characters') },
              ]}
            >
              <Input.TextArea
                rows={2}
                placeholder={t(
                  'ui.orders.reason_placeholder',
                  'Example: customer asked for 2 extra bottles on arrival',
                )}
              />
            </Form.Item>

            <Form.Item style={{ marginBottom: 0, textAlign: 'right' }}>
              <Space>
                <Button onClick={handleCloseEditItems}>{t('ui.common.cancel', 'Cancel')}</Button>
                <AsyncButton type="primary" loading={editPreviewLoading} onClick={handleEditPreview}>
                  {t('ui.orders.preview_impacts', 'Preview impacts')}
                </AsyncButton>
              </Space>
            </Form.Item>
          </Form>
        ) : (
          <div>
            {(editPreviewData?.blocking_reasons || []).length ? (
              <Alert
                type="error"
                showIcon
                style={{ marginBottom: 16 }}
                message={t('ui.orders.edit_blocked', 'This edit cannot proceed')}
                description={renderEditReasons(editPreviewReasons.reasons)}
              />
            ) : null}

            {editPreviewReasons.warnings.length ? (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 16 }}
                message={t('ui.orders.edit_warnings', 'Warnings')}
                description={(
                  <>
                    {renderEditWarnings(editPreviewReasons.warnings)}
                    <VanShortfallLines lines={editPreviewData?.van_shortfall} />
                  </>
                )}
              />
            ) : null}

            <Descriptions column={2} bordered size="small" style={{ marginBottom: 16 }}>
              <Descriptions.Item label={t('ui.orders.total_before', 'Total before')}>
                {formatMoney(editPreviewData?.totals_before?.total_amount)} UZS
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.total_after', 'Total after')}>
                <strong>
                  {formatMoney(editPreviewData?.totals_after?.total_amount)} UZS
                </strong>
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.subtotal_before', 'Subtotal before')}>
                {formatMoney(editPreviewData?.totals_before?.subtotal)} UZS
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.subtotal_after', 'Subtotal after')}>
                {formatMoney(editPreviewData?.totals_after?.subtotal)} UZS
              </Descriptions.Item>
              {/* The backend re-quotes the tier discount for the edited lines; shown so the admin sees why the total moved. */}
              {Number(editPreviewData?.totals_before?.tier_discount) > 0
                || Number(editPreviewData?.totals_after?.tier_discount) > 0 ? (
                  <>
                    <Descriptions.Item label={t('ui.orders.tier_discount_before', 'Tier discount before')}>
                      {formatMoney(editPreviewData?.totals_before?.tier_discount)} UZS
                    </Descriptions.Item>
                    <Descriptions.Item label={t('ui.orders.tier_discount_after', 'Tier discount after')}>
                      {formatMoney(editPreviewData?.totals_after?.tier_discount)} UZS
                    </Descriptions.Item>
                  </>
                ) : null}
            </Descriptions>

            <Divider>{t('ui.orders.cascade_impact', 'Cascade Impact')}</Divider>
            <Descriptions column={1} bordered size="small">
              <Descriptions.Item label={t('ui.orders.payment_impact', 'Payment')}>
                {(() => {
                  const summary = editPreviewData?.cascade_summary?.payment;
                  const action = summary?.action;
                  const originalMethod = summary?.payment_method_original;
                  const amount = summary?.prepayment_amount ?? summary?.additional_charge;
                  // The extra is a cash amount the customer's balance pays first (owner rule 3): the server
                  // publishes what the edit takes from the balance net of what it hands back (`balance_spent`), the
                  // twin it adds to the balance net (`balance_gained`, O15) and what is left to collect; the page
                  // only shows them, computing no difference. A delivered order's rest is a debt, not something the
                  // driver collects on delivery.
                  if (action === 'covered_by_prepayment_credit' || action === 'partially_covered_by_prepayment_credit') {
                    let balanceLine;
                    if (Number(summary?.balance_spent) > 0) {
                      balanceLine = `${t('ui.orders.payment_from_balance', "Paid from the customer's balance")}: ${formatMoney(summary.balance_spent)} UZS`;
                    } else if (Number(summary?.balance_gained) > 0) {
                      balanceLine = `${t('ui.orders.payment_returned_to_balance', "Returned to the customer's balance")}: ${formatMoney(summary.balance_gained)} UZS`;
                    } else {
                      balanceLine = t('ui.orders.payment_balance_unchanged', "The customer's balance does not change");
                    }
                    if (!(Number(summary?.additional_cash_required) > 0)) return balanceLine;
                    const rest = editPreviewData?.is_post_delivery
                      ? t('ui.orders.net_outstanding_amount', 'Left to collect')
                      : t('ui.orders.payment_collect_on_delivery', 'collect on delivery');
                    return `${balanceLine}; ${rest}: ${formatMoney(summary?.additional_cash_required)} UZS`;
                  }
                  if (action === 'create_prepayment_credit') {
                    // A card order's credit is its own whole sentence: the card payment is not refunded.
                    return originalMethod && originalMethod !== 'cash'
                      ? t(
                        'ui.orders.payment_prepayment_card',
                        "Prepayment credit of {{amount}} UZS will be recorded (the card payment is not refunded; the credit pays the customer's next cash orders)",
                        { amount: formatMoney(amount) },
                      )
                      : t(
                        'ui.orders.payment_prepayment',
                        'Prepayment credit of {{amount}} UZS will be recorded',
                        { amount: formatMoney(amount) },
                      );
                  }
                  if (action === 'manual_cash_collection_required') {
                    return t(
                      'ui.orders.payment_extra_cash',
                      'Collect {{amount}} UZS extra in CASH via Personal Card Payment (card will not be re-charged)',
                      { amount: formatMoney(summary?.additional_cash_required ?? amount) },
                    );
                  }
                  if (action === 'totals_only') {
                    return t('ui.orders.payment_totals_only', 'Totals updated; no payment change');
                  }
                  return action || '—';
                })()}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.loyalty_impact', 'Loyalty')}>
                {(() => {
                  const loy = editPreviewData?.cascade_summary?.loyalty;
                  if (!loy) return '—';
                  return t(
                    'ui.orders.loyalty_change',
                    '{{old}} AquaCoins → {{new}} AquaCoins',
                    { old: loy.old_points_earned || 0, new: loy.new_points_earned || 0 },
                  );
                })()}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.bottle_impact', 'Bottle balance')}>
                {(() => {
                  const changes = editPreviewData?.cascade_summary?.bottle_balance?.changes || [];
                  if (!changes.length) {
                    return t('ui.orders.no_bottle_change', 'No bottle balance change');
                  }
                  return (
                    <div>
                      {/* A reward line and a paid line of one product are two entries with one product_id. */}
                      {changes.map((change, idx) => (
                        <div key={`${change.product_id}-${idx}`}>
                          {change.product_name}: {change.delta_bottles > 0 ? '+' : ''}
                          {change.delta_bottles} {t('ui.orders.bottles', 'bottles')}
                        </div>
                      ))}
                    </div>
                  );
                })()}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.trip_impact', 'Driver trip')}>
                {(() => {
                  // What the apply books on the driver's trip, and whether it reopens it: the backend decides
                  // both (`trip_effect`), so this only shows them.
                  const trip = editPreviewData?.cascade_summary?.trip_effect;
                  const lines = trip?.lines || [];
                  const signed = (value) => `${value > 0 ? '+' : ''}${value}`;
                  return (
                    <div>
                      {!lines.length ? (
                        <div>{t('ui.orders.no_trip_change', "No change on the driver's trip")}</div>
                      ) : null}
                      {/* The returnable line has no product id when no returnable product is left (row 11). */}
                      {lines.map((line, idx) => (
                        <div key={`${line.product_id ?? 'returnable'}-${idx}`}>
                          {line.product_name}: {signed(line.delta)}
                        </div>
                      ))}
                      {trip?.reopens ? (
                        <div style={{ color: '#fa8c16' }}>
                          {t(
                            'ui.orders.session_will_reopen',
                            "Driver's trip will be reopened",
                          )}
                        </div>
                      ) : null}
                      {trip?.reopen_refusal ? (
                        <div style={{ color: '#cf1322' }}>
                          {t(
                            'ui.orders.trip_reopen_refused',
                            'The driver has another open trip or rides on one: this edit will be refused until they close or leave it.',
                          )}
                        </div>
                      ) : null}
                    </div>
                  );
                })()}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.corporate_impact', 'Corporate contract')}>
                {editPreviewData?.cascade_summary?.corporate?.manual_reconciliation_required
                  ? t('ui.orders.corporate_manual', 'Finance must reconcile contract ledger manually')
                  : editPreviewData?.cascade_summary?.corporate?.adjusted
                    ? t('ui.orders.corporate_adjusted', 'Contract reserve ledger will be adjusted')
                    : t('ui.orders.no_corporate_change', 'No corporate ledger change')}
              </Descriptions.Item>
            </Descriptions>

            <div style={{ marginTop: 16, textAlign: 'right' }}>
              <Space>
                <Button onClick={() => setEditItemsStep(1)}>
                  {t('ui.orders.back_to_edit', 'Back to edit')}
                </Button>
                <AsyncButton
                  type="primary"
                  loading={submitOrderEditMutation.isPending}
                  disabled={
                    (editPreviewData?.blocking_reasons || []).length > 0 ||
                    Boolean(editPreviewData?.cascade_summary?.trip_effect?.reopen_refusal)
                  }
                  onClick={handleEditConfirm}
                >
                  {t('ui.orders.confirm_apply', 'Confirm and apply')}
                </AsyncButton>
              </Space>
            </div>
          </div>
        )}
      </Modal>

      <Modal
        title={cashEditStep === 1
          ? `${t('ui.orders.edit_collected_cash', 'Edit collected cash')} — ${selectedOrder?.order_number || ''}`
          : `${t('ui.orders.collected_cash_confirm', 'Confirm cash correction')} — ${selectedOrder?.order_number || ''}`}
        open={isCashEditModalVisible}
        onCancel={() => setIsCashEditModalVisible(false)}
        footer={null}
        destroyOnClose
      >
        {cashEditStep === 1 ? (
          <Form form={cashEditForm} layout="vertical">
            <Alert type="info" showIcon style={{ marginBottom: 12 }}
              message={t('ui.orders.collected_cash_hint',
                'Enter the actual cash the driver collected. Any surplus over the order total becomes the customer\'s prepaid credit.')}
              description={cashEditScopeCopy} />
            <Descriptions column={2} size="small" bordered style={{ marginBottom: 12 }}>
              <Descriptions.Item label={t('ui.orders.total_amount', 'Total Amount')}>
                {formatMoney(selectedOrder?.total_amount)} UZS
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.amount_collected', 'Collected')}>
                {formatMoney(selectedOrder?.amount_collected)} UZS
              </Descriptions.Item>
            </Descriptions>
            <Form.Item name="new_amount" label={t('ui.orders.new_collected_amount', 'Actual collected amount')}
              extra={cashEditMinAmount > 0
                ? t('ui.orders.cash_edit_min_amount', "At least {{amount}} while the driver's expense waits for a decision", {
                  amount: formatMoney(cashEditMinAmount),
                })
                : undefined}
              rules={[{ required: true, message: t('ui.orders.collected_cash_amount_required', 'Enter the collected amount') }]}>
              <InputNumber min={cashEditMinAmount} style={{ width: '100%' }} addonAfter="UZS" />
            </Form.Item>
            <Form.Item name="reason" label={t('ui.orders.collected_cash_reason', 'Reason')}
              rules={[{ required: true, min: 5, message: t('ui.orders.collected_cash_reason_required', 'Reason (min 5 chars) is required') }]}>
              <Input.TextArea rows={2} />
            </Form.Item>
            <div style={{ textAlign: 'right' }}>
              <Button onClick={() => setIsCashEditModalVisible(false)} style={{ marginRight: 8 }}>
                {t('ui.common.cancel', 'Cancel')}
              </Button>
              <Button type="primary" onClick={handleCashEditPreview}>
                {t('ui.orders.preview_impact', 'Preview impact')}
              </Button>
            </div>
          </Form>
        ) : (
          <div>
            <Descriptions column={1} size="small" bordered style={{ marginBottom: 12 }}>
              <Descriptions.Item label={t('ui.orders.new_collected_amount', 'Actual collected amount')}>
                {formatMoney(cashEditPreview?.new_amount)} UZS
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.applied_to_order', 'Applied to this order')}>
                {formatMoney(cashEditPreview?.applied_to_order)} UZS
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.projected_outstanding', 'Order still unpaid')}>
                {formatMoney(cashEditPreview?.projected_outstanding)} UZS
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.customer_credit', 'Customer credit change')}>
                {formatMoney(cashEditPreview?.customer_credit_delta)} UZS
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.cash_session_will_reopen', 'Driver session reopen')}>
                {cashEditPreview?.session_will_reopen ? t('ui.common.yes', 'Yes') : t('ui.common.no', 'No')}
              </Descriptions.Item>
            </Descriptions>
            <Alert type="info" showIcon style={{ marginBottom: 6 }} message={cashEditScopeCopy} />
            {cashEditRefusal && (
              <Alert type="error" showIcon message={cashEditRefusal} style={{ marginBottom: 6 }} />
            )}
            {(cashEditPreview?.blocking_reasons || []).map((r, i) => (
              <Alert key={i} type="error" showIcon message={describeCashEditWarning(r, t)} style={{ marginBottom: 6 }} />
            ))}
            {(cashEditPreview?.warnings || []).map((w, i) => (
              <Alert
                key={i}
                type="warning"
                showIcon
                message={describeCashEditWarning(w, t)}
                style={{ marginBottom: 6 }}
              />
            ))}
            <div style={{ textAlign: 'right' }}>
              <Button onClick={() => setCashEditStep(1)} style={{ marginRight: 8 }}>
                {t('ui.common.back', 'Back')}
              </Button>
              <Button type="primary" loading={cashEditMutation.isPending} onClick={confirmCashEdit}
                disabled={(cashEditPreview?.blocking_reasons || []).length > 0}>
                {t('ui.orders.apply_correction', 'Apply correction')}
              </Button>
            </div>
          </div>
        )}
      </Modal>

      <Modal
        title={
          paymentMethodStep === 1
            ? `${t('ui.orders.edit_payment_method', 'Change')} — ${selectedOrder?.order_number || ''}`
            : `${t('ui.orders.payment_method_preview_title', 'Confirm Payment Method Change')} — ${selectedOrder?.order_number || ''}`
        }
        open={isPaymentMethodModalVisible}
        onCancel={handleClosePaymentMethodEdit}
        footer={null}
        destroyOnClose
      >
        {paymentMethodStep === 1 ? (
          <Form form={paymentMethodForm} layout="vertical">
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 16 }}
              message={t(
                'ui.orders.payment_method_edit_hint',
                'Changing the payment method reconciles the corporate ledger and money side automatically. Preview the impact before applying.',
              )}
            />
            <Form.Item
              name="new_method"
              label={t('ui.orders.new_payment_method', 'New payment method')}
              rules={[{ required: true, message: t('ui.orders.payment_method_required', 'Please select a payment method') }]}
            >
              <Select placeholder={t('ui.orders.select_payment_method', 'Select a payment method')}>
                {paymentMethodTargets.map((method) => (
                  <Option key={method} value={method}>
                    {t(`ui.orders.payment_${method}`, method)}
                  </Option>
                ))}
              </Select>
            </Form.Item>
            <Form.Item name="bypass_cod_check" valuePropName="checked" style={{ marginBottom: 8 }}>
              <Checkbox
                onChange={(event) => {
                  // Un-ticking withdraws `cash` from the option list; don't leave
                  // it selected as a value the dropdown no longer offers.
                  if (!event.target.checked && paymentMethodForm.getFieldValue('new_method') === 'cash') {
                    paymentMethodForm.setFieldsValue({ new_method: undefined });
                  }
                }}
              >
                {t('ui.orders.payment_method_cod_override', 'Override the cash-on-delivery debt cap')}
              </Checkbox>
            </Form.Item>
            <Alert
              type={watchedBypassCodCheck ? 'warning' : 'info'}
              showIcon
              style={{ marginBottom: 16 }}
              message={t(
                'ui.orders.payment_method_cod_override_hint',
                'Tick this only to deliberately exceed the customer\'s COD active-debt cap — for example when a card payment failed and the driver already took the cash. It re-enables "cash" as a target and is recorded in the order audit trail.',
              )}
            />
            <Form.Item
              name="reason"
              label={t('ui.orders.edit_reason', 'Reason')}
              rules={[
                { required: true, message: t('ui.orders.reason_required', 'Reason is required') },
                { min: 5, message: t('ui.orders.payment_method_reason_min_length', 'Reason must be at least 5 characters') },
              ]}
            >
              <Input.TextArea
                rows={2}
                placeholder={t(
                  'ui.orders.payment_method_reason_placeholder',
                  'Example: customer requested switch to corporate billing',
                )}
              />
            </Form.Item>

            <Form.Item style={{ marginBottom: 0, textAlign: 'right' }}>
              <Space>
                <Button onClick={handleClosePaymentMethodEdit}>{t('ui.common.cancel', 'Cancel')}</Button>
                <AsyncButton type="primary" loading={paymentMethodPreviewLoading} onClick={handlePaymentMethodPreview}>
                  {t('ui.orders.preview_impacts', 'Preview impacts')}
                </AsyncButton>
              </Space>
            </Form.Item>
          </Form>
        ) : (
          <div>
            {(paymentMethodPreviewData?.blocking_reasons || []).length ? (
              <Alert
                type="error"
                showIcon
                style={{ marginBottom: 16 }}
                message={t('ui.orders.edit_blocked', 'This edit cannot proceed')}
                description={renderEditReasons(paymentMethodPreviewReasons.reasons)}
              />
            ) : null}

            {(paymentMethodPreviewData?.blocking_reasons || []).some((reason) =>
              String(reason).startsWith('cod_debt_limit_reached'),
            ) ? (
              <Alert
                type="info"
                showIcon
                style={{ marginBottom: 16 }}
                message={t(
                  'ui.orders.payment_method_cod_override_available',
                  'This customer is at their cash-on-delivery debt cap. Go back and tick "Override the cash-on-delivery debt cap" to apply the change anyway — the override is recorded in the audit trail.',
                )}
              />
            ) : null}

            {paymentMethodPreviewReasons.warnings.length ? (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 16 }}
                message={t('ui.orders.edit_warnings', 'Warnings')}
                description={renderEditWarnings(paymentMethodPreviewReasons.warnings)}
              />
            ) : null}

            <Descriptions column={2} bordered size="small" style={{ marginBottom: 16 }}>
              <Descriptions.Item label={t('ui.orders.current_payment_method', 'Current method')}>
                {paymentMethodPreviewData?.current_method || '—'}
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.new_payment_method', 'New payment method')}>
                <strong>{paymentMethodPreviewData?.new_method || '—'}</strong>
              </Descriptions.Item>
              <Descriptions.Item label={t('ui.orders.order_delivered', 'Order delivered')} span={2}>
                {paymentMethodPreviewData?.is_delivered ? t('ui.common.yes', 'Yes') : t('ui.common.no', 'No')}
              </Descriptions.Item>
              {paymentMethodPreviewData?.new_total !== undefined && paymentMethodPreviewData?.new_total !== null ? (
                <Descriptions.Item label={t('ui.orders.payment_method_total_change', 'Total')} span={2}>
                  {formatMoney(paymentMethodPreviewData.current_total)} → <strong>{formatMoney(paymentMethodPreviewData.new_total)}</strong> UZS
                </Descriptions.Item>
              ) : null}
              <Descriptions.Item
                label={t('ui.orders.payment_method_cod_override', 'Override the cash-on-delivery debt cap')}
                span={2}
              >
                {pendingPaymentMethodPayload?.bypass_cod_check ? (
                  <Tag color="orange">
                    {t('ui.orders.payment_method_cod_override_active', 'Applied — recorded in the audit trail')}
                  </Tag>
                ) : (
                  t('ui.common.no', 'No')
                )}
              </Descriptions.Item>
            </Descriptions>

            <div style={{ marginTop: 16, textAlign: 'right' }}>
              <Space>
                <Button onClick={() => setPaymentMethodStep(1)}>
                  {t('ui.orders.back_to_edit', 'Back to edit')}
                </Button>
                <AsyncButton
                  type="primary"
                  loading={submitPaymentMethodMutation.isPending}
                  disabled={(paymentMethodPreviewData?.blocking_reasons || []).length > 0}
                  onClick={handlePaymentMethodConfirm}
                >
                  {t('ui.orders.confirm_apply', 'Confirm and apply')}
                </AsyncButton>
              </Space>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
};

export default Orders;
