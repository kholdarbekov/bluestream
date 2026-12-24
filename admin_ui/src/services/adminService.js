import api, { getCookie } from './api';
import { PRODUCT_SAVE_REFUSAL_CODES } from '../utils/productRefusals';
import { STAFF_ACCOUNT_CODES } from '../utils/staffRefusals';
import { CONTRACT_UPDATE_ERROR_CODES, USER_TYPE_CONTRACT_CODES } from '../utils/contractRefusals';
import { STAFF_HOLDS_STOCK_CODES } from '../utils/vanStockRefusals';
import { IMAGE_REFUSAL_CODES } from '../utils/imageRefusals';

// A customer's video (up to Telegram's 20 MB) comes through the Pi and Telegram; the instance-wide
// 10 s cut an 11 MB one off mid-download in production.
const SUPPORT_ATTACHMENT_TIMEOUT_MS = 60000;
// Every call that sends a file. The instance-wide 10 s (api.js) also counts the time the browser spends sending, so
// it cut off a phone photo on an ordinary connection before the server had received it.
const UPLOAD_TIMEOUT_MS = 120000;
// The duplicate-address guard's 409 is explained by a dialog on the Users page, so api.js stays silent for it.
const ADDRESS_DUPLICATE_CONFIG = { handledErrorCodes: ['ADDRESS_POSSIBLE_DUPLICATE'] };
// An edit may also be refused because an outlet holds the address's pin (ADDRESS_PIN_OUTLET); the Users page opens a dialog
// that sends the admin to the outlet. Create never raises it (a new address has no outlet), so it keeps the config above.
const ADDRESS_EDIT_CONFIG = { handledErrorCodes: ['ADDRESS_POSSIBLE_DUPLICATE', 'ADDRESS_PIN_OUTLET'] };
// The coded refusals of a product save: the Products page says them in the admin's language (the bottle-trip
// setting's two with the open trips that block the change, the accessory and van-stock ones from productRefusals.js),
// so api.js does not toast the backend's English sentence too.
const PRODUCT_SAVE_CONFIG = {
  handledErrorCodes: ['TRIP_UNIT_ON_RETURNABLE', 'TRIP_UNIT_SETTING_BLOCKED', ...PRODUCT_SAVE_REFUSAL_CODES],
};
// The refusals the other water-only pickers' pages word themselves (spec 2026-11-18 §6.8, §6.23).
const CATEGORY_SAVE_CONFIG = { handledErrorCodes: ['PRODUCT_CATEGORY_KIND_LOCKED'] };
const SUBSCRIPTION_ITEMS_CONFIG = { handledErrorCodes: ['SUBSCRIPTION_PRODUCT_NOT_SUBSCRIBABLE'] };
const REWARD_SAVE_CONFIG = { handledErrorCodes: ['REWARD_PRODUCT_NOT_ELIGIBLE'] };
const CONTRACT_PRICES_CONFIG = { handledErrorCodes: ['CONTRACT_BANK_PRICE_CASH_ONLY'] };
// The contract's addresses window words its own refusals (ContractAddressesModal `ADDRESS_ERROR_COPY`).
export const CONTRACT_ADDRESSES_CONFIG = {
  handledErrorCodes: ['CONTRACT_ADDRESS_OVERLAP', 'CONTRACT_ADDRESS_FOREIGN'],
};
// A contract save's locked customer and number and its refused legal details: the Contracts page shows the backend's
// sentence itself.
const CONTRACT_UPDATE_CONFIG = { handledErrorCodes: CONTRACT_UPDATE_ERROR_CODES };
// A status change that deactivates a driver who still has van stock business (STAFF_DRIVER_HOLDS_STOCK) or the only
// active admin (LAST_ADMIN) is refused; the Users page words every refusal named here itself (`staffRefusalText`).
const USER_STATUS_CONFIG = { handledErrorCodes: [...STAFF_HOLDS_STOCK_CODES, ...STAFF_ACCOUNT_CODES] };
// A type change its contracts forbid (USER_TYPE_CONTRACT_CONFLICT): the Users page shows the backend's sentence itself.
const USER_UPDATE_CONFIG = { handledErrorCodes: USER_TYPE_CONTRACT_CODES };

// The `error_code`s the basket quote refuses with, read off `_admin_order_request` and `OrderService.price_order`: the
// order's lines and minimums. The quote panel prints their sentence itself, so api.js does not toast them too.
export const QUOTE_REFUSAL_CODES = [
  'ORDER_ITEM_BELOW_MIN_QUANTITY',
  'ORDER_MIN_AMOUNT',
  'ORDER_PRODUCT_UNAVAILABLE',
  'ORDER_STOCK_UNAVAILABLE',
];

const TIMEFRAME_TO_PERIOD = {
  '7d': 'week',
  '30d': 'month',
  '90d': 'quarter',
  '1y': 'year'
};

const buildAnalyticsParams = (params = {}) => {
  const queryParams = { ...params };
  if (!queryParams.period) {
    queryParams.period = TIMEFRAME_TO_PERIOD[queryParams.timeframe] || 'month';
  }
  delete queryParams.timeframe;
  return queryParams;
};

const formatChartLabel = (value) => {
  if (!value) {
    return '';
  }

  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }

  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
};

const toNumber = (value, fallback = 0) => {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : fallback;
};

const normalizeOverviewAnalytics = (dashboardPayload, productsPayload, customersPayload) => {
  const dashboard = dashboardPayload?.dashboard || {};
  const revenue = dashboard.revenue || {};
  const orders = dashboard.orders || {};
  const customers = dashboard.customers || {};
  const delivery = dashboard.delivery || {};
  const growth = dashboard.growth || {};
  const customerAnalytics = customersPayload?.customer_analytics || {};
  const retention = customerAnalytics.retention || {};
  const acquisition = customerAnalytics.acquisition || {};

  return {
    total_revenue: toNumber(revenue.total_revenue),
    total_orders: toNumber(orders.total_orders),
    active_customers: toNumber(customers.active_customers),
    growth_rate: toNumber(revenue.growth_rate),
    revenue_trend: (growth.daily_revenue || []).map((item) => ({
      label: formatChartLabel(item.date),
      value: toNumber(item.revenue)
    })),
    order_trend: (growth.daily_orders || []).map((item) => ({
      label: formatChartLabel(item.date),
      value: toNumber(item.count)
    })),
    top_products: (productsPayload?.product_analytics || []).slice(0, 5).map((product) => ({
      id: product.product_id,
      name: product.product_name,
      sales: toNumber(product.revenue),
      quantity_sold: toNumber(product.quantity_sold),
      order_count: toNumber(product.order_count)
    })),
    // At-risk and inactive counts are the reorder-reminder service's (D17): the Analytics cards
    // read `summary.counts`, so nothing here re-derives a lapse rule.
    customer_segments: {
      new: toNumber(acquisition.total_new_customers),
      active: toNumber(retention.current_period_customers),
      loyal: toNumber(retention.retained_customers)
    },
    average_order_value: toNumber(revenue.average_order_value),
    completion_rate: toNumber(orders.completion_rate),
    repeat_rate: toNumber(customers.repeat_rate),
    delivery_success_rate: toNumber(delivery.success_rate)
  };
};

const normalizeSalesAnalytics = (revenuePayload, conversionPayload) => {
  const revenueAnalytics = revenuePayload?.revenue_analytics || {};
  const trend = revenueAnalytics.trend || [];
  const conversionRates = conversionPayload?.conversion_funnel?.conversion_rates || {};

  return {
    monthly_revenue: toNumber(revenueAnalytics.total_revenue),
    monthly_orders: trend.reduce((sum, item) => sum + toNumber(item.orders), 0),
    avg_order_value: toNumber(revenueAnalytics.average_order_value),
    conversion_rate: toNumber(conversionRates.overall),
    labels: trend.map((item) => formatChartLabel(item.date || item.hour || item.day_name)),
    revenue: trend.map((item) => toNumber(item.revenue)),
    orders: trend.map((item) => toNumber(item.orders))
  };
};

const normalizeChurnPrediction = (predictionPayload) => {
  const predictions = predictionPayload?.predictions || {};
  return {
    churn_rate: toNumber(predictions.churn_rate),
    at_risk_count: toNumber(predictions.at_risk_count),
    high_risk_count: toNumber(predictions.high_risk_count),
    customers: (predictions.customers || []).map((customer) => ({
      ...customer,
      total_spent: toNumber(customer.total_spent),
      risk_score: toNumber(customer.risk_score)
    }))
  };
};

const normalizeDeliveryAnalytics = (deliveryPayload) => {
  const deliveryAnalytics = deliveryPayload?.delivery_analytics || {};
  const performance = deliveryAnalytics.performance || {};
  const regions = deliveryAnalytics.geographic_patterns?.by_city || [];

  return {
    overall_on_time_rate: toNumber(performance.success_rate),
    avg_delivery_time: toNumber(performance.average_delivery_time_hours),
    failed_deliveries: Math.max(
      0,
      toNumber(performance.total_deliveries) - toNumber(performance.successful_deliveries)
    ),
    regions: regions.map((region) => ({
      region: region.city || 'Unknown',
      total_deliveries: toNumber(region.orders),
      on_time_rate: toNumber(performance.success_rate),
      avg_delivery_time: toNumber(performance.average_delivery_time_hours),
      performance:
        toNumber(performance.success_rate) >= 95
          ? 'excellent'
          : toNumber(performance.success_rate) >= 85
            ? 'good'
            : toNumber(performance.success_rate) >= 70
              ? 'average'
              : 'poor'
    }))
  };
};

const normalizeRevenueForecast = (predictionPayload) => {
  const predictions = predictionPayload?.predictions || {};
  const historical = predictions.historical || [];
  const forecast = predictions.predictions || [];

  return {
    next_month: toNumber(predictions.next_month_revenue),
    next_quarter: toNumber(predictions.next_quarter_revenue),
    confidence_level: toNumber(predictions.confidence_level),
    labels: [
      ...historical.map((item) => formatChartLabel(item.date)),
      ...forecast.map((item) => formatChartLabel(item.date))
    ],
    historical: historical.map((item) => toNumber(item.revenue)),
    forecast: [
      ...new Array(historical.length).fill(null),
      ...forecast.map((item) => toNumber(item.predicted_revenue))
    ],
    factors: (predictions.drivers || []).map((driver) => ({
      factor: driver.factor,
      impact: driver.impact,
      trend: driver.trend,
      weight: toNumber(driver.weight)
    }))
  };
};

const normalizeAdminCollectionResponse = (payload = {}) => {
  const envelope = payload || {};
  const data = envelope.data || {};
  const meta = envelope.meta || {};
  const items = data.items || data.programs || data.rewards || data.tiers || [];

  return {
    items,
    meta,
    summary: meta.summary || data.summary || {},
    total: meta.total ?? data.total ?? items.length,
    page: meta.page ?? 1,
    per_page: meta.per_page ?? items.length,
  };
};

const buildLegacyPaginationShape = (normalized) => ({
  total: normalized.total,
  page: normalized.page,
  per_page: normalized.per_page,
  pages: normalized.meta.pages ?? 1,
  has_next: normalized.meta.has_next ?? false,
  has_prev: normalized.meta.has_prev ?? false,
});

const notificationTypeCategory = (notificationType) => {
  const value = `${notificationType || ''}`.toLowerCase();
  if (value.startsWith('order_')) return 'order';
  if (value.startsWith('delivery_')) return 'delivery';
  if (value.startsWith('payment_')) return 'payment';
  if (value.includes('loyalty') || value.includes('reward')) return 'loyalty';
  if (value.startsWith('subscription_')) return 'subscription';
  if (value.includes('security')) return 'security';
  if (value.includes('promotional')) return 'promotion';
  if (value.includes('reminder')) return 'reminder';
  if (value.includes('system')) return 'system';
  return 'general';
};

const normalizeNotificationCampaign = (campaign = {}) => ({
  ...campaign,
  category: campaign.category || notificationTypeCategory(campaign.notification_type),
  sent_count: toNumber(campaign.sent_count ?? campaign.summary?.sent),
  delivered_count: toNumber(campaign.delivered_count ?? campaign.summary?.delivered),
  failed_count: toNumber(campaign.failed_count ?? campaign.summary?.failed),
  pending_count: toNumber(campaign.pending_count ?? campaign.summary?.pending),
  recipient_count: toNumber(campaign.recipient_count),
  specific_user_ids: campaign.specific_user_ids || [],
  recipient_ids_snapshot: campaign.recipient_ids_snapshot || [],
  summary: {
    total: toNumber(campaign.summary?.total),
    sent: toNumber(campaign.summary?.sent),
    delivered: toNumber(campaign.summary?.delivered),
    failed: toNumber(campaign.summary?.failed),
    pending: toNumber(campaign.summary?.pending),
    delivery_rate: toNumber(campaign.summary?.delivery_rate),
  },
  recent_notifications: campaign.recent_notifications || [],
});

const normalizeNotificationTemplate = (template = {}) => ({
  ...template,
  description: template.description || template.subject || '',
  category: template.category || notificationTypeCategory(template.notification_type),
  usage_count: toNumber(template.usage_count),
  translations: template.translations || {},
});

const normalizeNotificationCampaignCollection = (payload = {}) => {
  const normalized = normalizeAdminCollectionResponse(payload);

  return {
    campaigns: normalized.items.map(normalizeNotificationCampaign),
    pagination: buildLegacyPaginationShape(normalized),
  };
};

const normalizeNotificationTemplateCollection = (payload = {}) => {
  const normalized = normalizeAdminCollectionResponse(payload);

  return {
    templates: normalized.items.map(normalizeNotificationTemplate),
    pagination: buildLegacyPaginationShape(normalized),
  };
};

class AdminService {
  // Dashboard API calls
  async getDashboardData(params = {}) {
    const response = await api.get('/admin/dashboard', { params });
    return response.data;
  }

  async getAnalyticsData(params = {}) {
    const response = await api.get('/admin/analytics', { params });
    return response.data;
  }

  // User management
  async getUsers(params = {}) {
    const response = await api.get('/admin/users', { params });
    return response.data;
  }

  async getCustomerMapPins() {
    const response = await api.get('/admin/customers/map-pins');
    return response.data;
  }

  async getDispatchSnapshot(params = {}) {
    const response = await api.get('/admin/dispatch/snapshot', { params });
    return response.data;
  }

  async getDispatchRouteGeometry(driverId, params = {}) {
    const response = await api.get(`/admin/dispatch/routes/${driverId}/geometry`, { params });
    return response.data;
  }

  async setDispatchStops(driverId, payload) {
    const response = await api.put(`/admin/dispatch/routes/${driverId}/stops`, payload);
    return response.data;
  }

  async reoptimizeDispatchRoute(driverId) {
    const response = await api.post(`/admin/dispatch/routes/${driverId}/reoptimize`);
    return response.data;
  }

  async assignDispatchStop(deliveryId, body) {
    const response = await api.post(`/admin/dispatch/stops/${deliveryId}/assign`, body);
    return response.data;
  }

  async unassignDispatchStop(deliveryId, body) {
    const response = await api.post(`/admin/dispatch/stops/${deliveryId}/unassign`, body);
    return response.data;
  }

  async getUserDetails(userId) {
    const response = await api.get(`/admin/users/${userId}`);
    return response.data;
  }

  // The customer's order menu at the chosen delivery address and basket: the menu the create accepts for that address
  // and those lines (Bank Transfer depends on the address). `deliveryAddressId` is sent as `delivery_address_id`.
  // `items` is the basket being built (`[{product_id, quantity}]`, the paid lines the create will post): sent as the
  // `items` query (`product_id:quantity`, comma-joined, spec 2026-11-18 §6.4). No complete line yet asks with no basket.
  async getUserPaymentMethods(userId, { deliveryAddressId, items } = {}) {
    const params = {};
    if (deliveryAddressId) params.delivery_address_id = deliveryAddressId;
    const basket = (items || []).map((line) => `${line.product_id}:${line.quantity}`).join(',');
    if (basket) params.items = basket;
    const url = `/admin/users/${userId}/payment-methods`;
    const response = Object.keys(params).length ? await api.get(url, { params }) : await api.get(url);
    return response.data;
  }

  // The CUSTOMER's subscription payment menu at this address: the list the backend's subscription write
  // guard checks (spec 2026-10-26 §8.1, B8), never the signed-in admin's own menu.
  async getCustomerSubscriptionPaymentMethods(userId, deliveryAddressId) {
    const params = { context: 'subscription' };
    if (deliveryAddressId) params.delivery_address_id = deliveryAddressId;
    const response = await api.get(`/admin/users/${userId}/payment-methods`, { params });
    return response.data?.data?.available_methods || [];
  }

  async getUserNotificationSettings(userId) {
    const response = await api.get(`/admin/users/${userId}/notification-settings`);
    return response.data;
  }

  async updateUserNotificationSettings(userId, payload) {
    const response = await api.put(`/admin/users/${userId}/notification-settings`, payload);
    return response.data;
  }

  // Delivery time accuracy report (honest-ETA Phase 2, spec §9); no dates asks for the backend's default window
  async getEtaAccuracy({ start_date, end_date } = {}) {
    const response = await api.get('/admin/eta/accuracy', { params: { start_date, end_date } });
    return response.data?.data;
  }

  // Unfinished sign-ups / address / checkout reminders (unfinished-reminders spec §11)
  async getOnboardingRemindersSummary() {
    const response = await api.get('/admin/onboarding-reminders/summary');
    return response.data?.data;
  }

  // Lapsed customers worklist (reorder-reminders spec §9.1)
  async getReorderReminderSummary() {
    const response = await api.get('/admin/reorder-reminders/summary');
    return response.data?.data;
  }

  async listReorderReminderEpisodes({ tab, flag, search, page, perPage } = {}) {
    const params = { tab, page, per_page: perPage };
    if (flag) params.flag = flag;
    if (search) params.search = search;
    const response = await api.get('/admin/reorder-reminders/episodes', { params });
    return response.data?.data;
  }

  // The backend strips the note and then caps it, so the caller sends it as typed (trimmed);
  // a blank note is no note. `handledErrorCodes`: refusal codes the caller explains itself, so
  // api.js does not toast them as well (see rescheduleOrder).
  async resolveReorderReminderEpisode(episodeId, { outcome, note, handledErrorCodes } = {}) {
    const body = { outcome };
    if (note) body.note = note;
    const response = await api.post(`/admin/reorder-reminders/episodes/${episodeId}/resolve`, body, { handledErrorCodes });
    return response.data?.data;
  }

  async updateUserStatus(userId, status, reason) {
    const response = await api.put(`/admin/users/${userId}/status`, { status, reason }, USER_STATUS_CONFIG);
    return response.data;
  }

  // Create new user (for call center operations)
  async createUser(userData) {
    const response = await api.post('/admin/users', userData);
    return response.data;
  }

  async updateUser(userId, userData) {
    const response = await api.put(`/admin/users/${userId}`, userData, USER_UPDATE_CONFIG);
    return response.data;
  }

  // Unlock a locked user account
  async unlockUserAccount(userId) {
    const response = await api.post(`/admin/users/${userId}/unlock`);
    return response.data;
  }

  // Multi-phone customer linking
  async getLinkSuggestions(userId) {
    const response = await api.get(`/admin/users/${userId}/link-suggestions`);
    return response.data;
  }

  async getLinkedAccounts(userId) {
    const response = await api.get(`/admin/users/${userId}/linked-accounts`);
    return response.data;
  }

  async linkAccounts(userId, secondaryUserId, reason) {
    const response = await api.post(`/admin/users/${userId}/link`, { secondaryUserId, reason });
    return response.data;
  }

  async unlinkAccount(userId, reason) {
    const response = await api.post(`/admin/users/${userId}/unlink`, { reason });
    return response.data;
  }

  async getCustomerPriceCourtesy(userId) {
    const response = await api.get(`/admin/customers/${userId}/price-courtesy`);
    return response.data.data;
  }

  async grantCustomerPriceCourtesy(userId, reason) {
    const response = await api.post(`/admin/customers/${userId}/price-courtesy`, { reason });
    return response.data.data;
  }

  async dismissCustomerLink(userIdA, userIdB) {
    const response = await api.post('/admin/customer-links/dismiss', { userIdA, userIdB });
    return response.data;
  }

  async createAddressGroup(canonicalId, addressIds, label, reason) {
    const response = await api.post(`/admin/canonical-customers/${canonicalId}/address-groups`, { addressIds, label, reason });
    return response.data;
  }

  // Place groups (Phase 2c): ownerless "same physical place" groups that may
  // span customers — the WHERE axis, independent of identity linking.
  //
  // `merge` is spec 7.4's review — `{ excludedLedgerEntryIds, resultingBalance,
  // previewEntryIds }` — and defaults to `{}` so a plain join stays byte for
  // byte the request it always was. Widened, never re-ordered: every existing
  // call site keeps working unchanged.
  //
  // `notes` (the place note) rides only when the caller states it, so a plain
  // create keeps its exact body.
  async createPlaceGroup(addressIds, label, reason, merge = {}, { notes } = {}) {
    const body = { addressIds, label, reason, ...merge };
    if (notes !== undefined) body.notes = notes;
    const response = await api.post('/admin/place-groups', body);
    return response.data;
  }

  async getPlaceGroup(groupId) {
    const response = await api.get(`/admin/place-groups/${groupId}`);
    return response.data;
  }

  // Every place group, estate-wide, with the COD exposure it carries — the
  // reader behind the "Grouped Addresses" tab. READ-ONLY: creating a group
  // stays `createPlaceGroup` above, with its mandatory `reason`. `per_page` is
  // clamped to 100 by the backend, which is the SSOT for the cap.
  async listPlaceGroups({ page = 1, perPage = 20, search = '' } = {}) {
    const params = { page, per_page: perPage };
    if (search) params.search = search;
    const response = await api.get('/admin/place-groups', { params });
    return response.data;
  }

  // Co-located candidates with NO user anchor. `getPlaceGroupSuggestions`
  // below can only answer "who might share a place with THIS customer", so an
  // admin had to suspect someone before they could look. A suggestion is not a
  // grouping: every row still needs `createPlaceGroup` with a reason.
  // `kind` ('shared_place' | 'same_customer') narrows the list; omitted = both.
  async getGlobalPlaceGroupSuggestions({ limit = 20, kind } = {}) {
    const params = { limit };
    if (kind) params.kind = kind;
    const response = await api.get('/admin/place-group-suggestions', { params });
    return response.data;
  }

  async addPlaceGroupAddresses(groupId, addressIds, reason, merge = {}) {
    const response = await api.post(`/admin/place-groups/${groupId}/addresses`, { addressIds, reason, ...merge });
    return response.data;
  }

  // `bottlesLeaving` is spec 7.1's split: that many bottles leave WITH the
  // address as one conserving move. 0 keeps them all with the PLACE. An
  // impossible quantity is REJECTED by the backend (PLACE_SPLIT_INVALID), never
  // clamped, so the panel must send what the admin actually confirmed.
  async removePlaceGroupAddress(groupId, addressId, reason, bottlesLeaving = 0) {
    const response = await api.delete(`/admin/place-groups/${groupId}/addresses/${addressId}`, { data: { reason, bottlesLeaving } });
    return response.data;
  }

  // Rename is reason-gated like every other group edit; the backend trims the
  // label and records the old -> new pair in the group history.
  // `notes` is sent only when stated; a missing key means "keep" server-side.
  async renamePlaceGroup(groupId, label, reason, { notes } = {}) {
    const body = { label, reason };
    if (notes !== undefined) body.notes = notes;
    const response = await api.patch(`/admin/place-groups/${groupId}`, body);
    return response.data;
  }

  // Shared-place cases (a first-order customer handed back empties): the
  // review queue, one case's detail, and the admin's resolution.
  async listSharedPlaceCases({ status = 'open', page = 1, perPage = 20 } = {}) {
    const response = await api.get('/admin/shared-place-cases', {
      params: { status, page, per_page: perPage },
    });
    return response.data?.data;
  }

  async getSharedPlaceCase(caseId) {
    const response = await api.get(`/admin/shared-place-cases/${caseId}`);
    return response.data?.data;
  }

  async resolveSharedPlaceCase(caseId, payload, { handledErrorCodes } = {}) {
    const response = await api.post(`/admin/shared-place-cases/${caseId}/resolve`, payload, {
      handledErrorCodes,
    });
    return response.data?.data;
  }

  // The merged bottle history an admin reviews before joining (spec 7.4). The
  // preview accepts the exclusions so the figures it returns are the ones the
  // admin is actually deciding against.
  async getPlaceGroupMergePreview(addressIds, { groupId, exclude } = {}) {
    const params = { address_ids: addressIds.join(',') };
    if (groupId != null) params.group_id = groupId;
    if (exclude?.length) params.exclude = exclude.join(',');
    const response = await api.get('/admin/place-groups/merge-preview', { params });
    return response.data;
  }

  async getPlaceGroupSuggestions(userId, { kind } = {}) {
    const params = {};
    if (kind) params.kind = kind;
    const response = await api.get(`/admin/users/${userId}/place-group-suggestions`, { params });
    return response.data;
  }

  async dismissPlaceGroupSuggestion(addressIdA, addressIdB, reason) {
    const response = await api.post('/admin/place-group-suggestions/dismiss', { addressIdA, addressIdB, reason });
    return response.data;
  }

  // Cross-user address search powering the manual place-group picker: without
  // it an admin can only act on pairs the co-location engine surfaced.
  async searchAddresses(q, excludeGrouped = true) {
    const response = await api.get('/admin/addresses/search', { params: { q, exclude_grouped: excludeGrouped ? 1 : 0 } });
    return response.data;
  }

  // User address management
  async getUserAddresses(userId) {
    const response = await api.get(`/admin/users/${userId}/addresses`);
    return response.data;
  }

  async getUserCart(userId) {
    const response = await api.get(`/admin/users/${userId}/cart`);
    return response.data;
  }

  // The guard's 409 is explained by a dialog on the page, so api.js stays silent for it.
  async createUserAddress(userId, addressData) {
    const response = await api.post(`/admin/users/${userId}/addresses`, addressData, ADDRESS_DUPLICATE_CONFIG);
    return response.data;
  }

  async updateUserAddress(userId, addressId, addressData) {
    const response = await api.put(`/admin/users/${userId}/addresses/${addressId}`, addressData, ADDRESS_EDIT_CONFIG);
    return response.data;
  }

  async deleteUserAddress(userId, addressId) {
    const response = await api.delete(`/admin/users/${userId}/addresses/${addressId}`);
    return response.data;
  }

  // Create order for user (call center operations)
  // `handledErrorCodes`: refusal codes the caller explains itself (the create modal redraws on STATE_CHANGED), so
  // api.js does not toast them too.
  async createOrderForUser(orderData, { handledErrorCodes } = {}) {
    const response = await api.post('/admin/orders', orderData, { handledErrorCodes });
    return response.data;
  }

  // The server's pricing of the basket the create modal is building (courtesy split, totals, courtesy status).
  // The refusals in QUOTE_REFUSAL_CODES are printed by the quote panel itself.
  async quoteAdminOrder(payload) {
    const response = await api.post('/admin/orders/quote', payload, { handledErrorCodes: QUOTE_REFUSAL_CODES });
    return response.data?.data;
  }

  // Re-date or re-window an order's delivery. `delivery_date` must always be a
  // key in `payload` (even `null` to clear the schedule) — the endpoint 400s
  // if the key is absent, since absent and null mean different things.
  // `handledErrorCodes`: refusal codes (`data.error_code`) the caller explains
  // itself, in the admin's language. api.js does not toast those, so the admin
  // reads one message.
  async rescheduleOrder(orderId, payload, { handledErrorCodes } = {}) {
    const response = await api.patch(`/admin/orders/${orderId}/schedule`, payload, { handledErrorCodes });
    return response.data;
  }

  // The customer's saved addresses as the order can take them: each carries `selectable`, its
  // `disabled_reason` and the branch it would count under. Refusal codes in `handledErrorCodes`
  // are explained by the caller, so api.js does not toast them.
  async getOrderAddressOptions(orderId, { handledErrorCodes } = {}) {
    const response = await api.get(`/admin/orders/${orderId}/address-options`, { handledErrorCodes });
    return response.data;
  }

  // Move an order's delivery to another saved address. `payload`: { address_id, note? }.
  async changeOrderAddress(orderId, payload, { handledErrorCodes } = {}) {
    const response = await api.patch(`/admin/orders/${orderId}/delivery-address`, payload, { handledErrorCodes });
    return response.data;
  }

  // Order management
  async getOrders(params = {}) {
    const response = await api.get('/admin/orders', { params });
    return response.data;
  }

  async getOrderDetails(orderId) {
    const response = await api.get(`/admin/orders/${orderId}`);
    return response.data;
  }

  async retryPaymentFiscalization(paymentId) {
    const response = await api.post(`/admin/payments/${paymentId}/fiscalization/retry`);
    return response.data;
  }

  // `notes` is customer-visible: the customer's order timeline prints it. `reason` is the internal
  // reason every admin cancel or return must give (F6). It is stored for admins only, and sent
  // only when given. `handledErrorCodes`: refusal codes the caller explains itself (see
  // rescheduleOrder). `override_missing_units`: "Mark delivered anyway" (spec 2026-11-18 §6.14), sent only when true.
  async updateOrderStatus(orderId, status, notes, {
    bottles_returned, reason, override_missing_units, handledErrorCodes,
  } = {}) {
    const body = { status, notes };
    if (bottles_returned != null) body.bottles_returned = bottles_returned;
    if (reason != null) body.reason = reason;
    if (override_missing_units === true) body.override_missing_units = true;
    const response = await api.put(`/admin/orders/${orderId}/status`, body, { handledErrorCodes });
    return response.data;
  }

  async recordStaffCashCollection(payload) {
    const response = await api.post('/admin/staff/cash-reconciliation/collections', payload);
    return response.data;
  }

  async previewPersonalCardTransfer(orderId, payload) {
    const response = await api.post(`/admin/orders/${orderId}/personal-card-transfer/preview`, payload);
    return response.data;
  }

  // Order edit (admin)
  async previewOrderEdit(orderId, payload) {
    const response = await api.post(`/admin/orders/${orderId}/edit-preview`, payload);
    return response.data;
  }

  async submitOrderEdit(orderId, payload) {
    const response = await api.post(`/admin/orders/${orderId}/edit`, payload);
    return response.data;
  }

  async previewCollectedCashEdit(orderId, payload) {
    const response = await api.post(`/admin/orders/${orderId}/collected-cash/preview`, payload);
    return response.data;
  }

  // `config.handledErrorCodes`: refusal codes the caller explains itself (api.js then skips its toast).
  async editCollectedCash(orderId, payload, config) {
    const response = await api.post(`/admin/orders/${orderId}/collected-cash`, payload, config);
    return response.data;
  }

  // `bypass_cod_check` is the explicit, audited admin override of the customer's
  // COD active-debt cap. It MUST be sent on BOTH calls: preview owns
  // blocking_reasons (which gate the Confirm button and the target dropdown) and
  // apply re-runs the very same preview server-side, so dropping it on either
  // call silently loses the override. Normalised to a boolean here so it is never
  // absent from the request body.
  async previewOrderPaymentMethod(orderId, payload = {}) {
    const response = await api.post(`/admin/orders/${orderId}/payment-method/preview`, {
      ...payload,
      bypass_cod_check: Boolean(payload.bypass_cod_check),
    });
    return response.data;
  }

  async submitOrderPaymentMethod(orderId, payload = {}) {
    const response = await api.post(`/admin/orders/${orderId}/payment-method`, {
      ...payload,
      bypass_cod_check: Boolean(payload.bypass_cod_check),
    });
    return response.data;
  }

  async getOrderEditHistory(orderId) {
    const response = await api.get(`/admin/orders/${orderId}/edit-history`);
    return response.data;
  }

  // Corporate contract management
  async getCorporateContracts(params = {}) {
    const response = await api.get('/admin/corporate/contracts', { params });
    return response.data;
  }

  async createCorporateContract(contractData) {
    const response = await api.post('/admin/corporate/contracts', contractData);
    return response.data;
  }

  async getCorporateContract(contractId) {
    const response = await api.get(`/admin/corporate/contracts/${contractId}`);
    return response.data;
  }

  async updateCorporateContract(contractId, contractData) {
    const response = await api.put(`/admin/corporate/contracts/${contractId}`, contractData, CONTRACT_UPDATE_CONFIG);
    return response.data;
  }

  // What is still open on a contract the save would end, and whether it ends (`ends`): the backend decides both.
  // The Contracts page says a failed preview in its own words ("Nothing was saved"), so api.js toasts nothing.
  async getCorporateContractEndPreview(contractId, { status, is_active }) {
    const response = await api.get(`/admin/corporate/contracts/${contractId}/end-preview`, {
      params: { status, is_active },
      callerShowsFailure: true,
    });
    return response.data;
  }

  async updateCorporateContractPrices(contractId, prices) {
    const response = await api.put(`/admin/corporate/contracts/${contractId}/prices`, { prices }, CONTRACT_PRICES_CONFIG);
    return response.data;
  }

  // The addresses a contract covers (spec 2026-12-07 §6): it applies only to deliveries there.
  async getCorporateContractAddresses(contractId) {
    const response = await api.get(`/admin/corporate/contracts/${contractId}/addresses`);
    return response.data;
  }

  async setCorporateContractAddresses(contractId, addressIds) {
    const response = await api.put(
      `/admin/corporate/contracts/${contractId}/addresses`,
      { address_ids: addressIds },
      CONTRACT_ADDRESSES_CONFIG,
    );
    return response.data;
  }

  async getUnboundCorporateContracts() {
    const response = await api.get('/admin/corporate/contracts/unbound');
    return response.data;
  }

  async previewCorporateContractOverlaps(previewData) {
    const response = await api.post('/admin/corporate/contracts/overlap-preview', previewData);
    return response.data;
  }

  async topupCorporateContract(contractId, topupData) {
    const response = await api.post(`/admin/corporate/contracts/${contractId}/prepayments/topup`, topupData);
    return response.data;
  }

  async adjustCorporateContractAmount(contractId, payload) {
    const response = await api.post(`/admin/corporate/contracts/${contractId}/adjustments`, payload);
    return response.data;
  }

  async getCorporateContractBalance(contractId) {
    const response = await api.get(`/admin/corporate/contracts/${contractId}/balance`);
    return response.data;
  }

  async getCorporateContractLedger(contractId, params = {}) {
    const response = await api.get(`/admin/corporate/contracts/${contractId}/ledger`, { params });
    return response.data;
  }

  // Product management
  async getProducts(params = {}) {
    const response = await api.get('/admin/products', { params });
    return response.data;
  }

  async updateProductStock(productId, stockQuantity, reason) {
    const response = await api.put(`/admin/products/${productId}/stock`, {
      stock_quantity: stockQuantity,
      reason
    });
    return response.data;
  }

  async createProduct(productData) {
    const response = await api.post('/admin/products', productData, PRODUCT_SAVE_CONFIG);
    return response.data;
  }

  async updateProduct(productId, productData) {
    const response = await api.put(`/admin/products/${productId}`, productData, PRODUCT_SAVE_CONFIG);
    return response.data;
  }

  async deleteProduct(productId) {
    const response = await api.delete(`/admin/products/${productId}`);
    return response.data;
  }

  // Price changes (price-change spec §5.2)
  async listPriceChanges() {
    const response = await api.get('/admin/price-changes');
    return response.data?.data;
  }

  async getPriceChange(priceChangeId) {
    const response = await api.get(`/admin/price-changes/${priceChangeId}`);
    return response.data?.data;
  }

  async listPriceChangeUnreachable(priceChangeId, { page, perPage } = {}) {
    const response = await api.get(`/admin/price-changes/${priceChangeId}/unreachable`, {
      params: { page, per_page: perPage },
    });
    return response.data?.data;
  }

  async listPriceChangeExceptions(priceChangeId) {
    const response = await api.get(`/admin/price-changes/${priceChangeId}/exceptions`);
    return response.data?.data?.items;
  }

  // FORM in, `{price_change: ROW}` out (Task 8); each resolves to the row.
  async createPriceChange(payload) {
    const response = await api.post('/admin/price-changes', payload);
    return response.data?.data?.price_change;
  }

  async updatePriceChange(priceChangeId, payload) {
    const response = await api.put(`/admin/price-changes/${priceChangeId}`, payload);
    return response.data?.data?.price_change;
  }

  async cancelPriceChange(priceChangeId) {
    const response = await api.post(`/admin/price-changes/${priceChangeId}/cancel`, {});
    return response.data?.data?.price_change;
  }

  async listProductMarkingCodes(productId, params = {}) {
    const response = await api.get(`/admin/products/${productId}/marking-codes`, { params });
    return response.data;
  }

  async createProductMarkingCodes(productId, payload) {
    const response = await api.post(`/admin/products/${productId}/marking-codes`, payload);
    return response.data;
  }

  async updateProductMarkingCode(productId, markingCodeId, payload) {
    const response = await api.put(
      `/admin/products/${productId}/marking-codes/${markingCodeId}`,
      payload,
    );
    return response.data;
  }

  async importProductMarkingCodesCsv(productId, input) {
    if (input instanceof File || input instanceof Blob) {
      const formData = new FormData();
      formData.append('file', input);

      const csrfToken = getCookie('csrf_access_token');
      const response = await api.post(
        `/admin/products/${productId}/marking-codes/import`,
        formData,
        {
          headers: {
            'Content-Type': 'multipart/form-data',
            'X-CSRF-TOKEN': csrfToken,
          },
          timeout: UPLOAD_TIMEOUT_MS,
          withCredentials: true,
        },
      );
      return response.data;
    }

    const response = await api.post(`/admin/products/${productId}/marking-codes/import`, input);
    return response.data;
  }

  async exportProductMarkingCodes(productId, params = {}) {
    const response = await api.get(`/admin/products/${productId}/marking-codes/export`, {
      params,
      responseType: 'blob',
    });
    return response.data;
  }

  // Product Category management
  async getCategories(params = {}) {
    const response = await api.get('/admin/categories', { params });
    return response.data;
  }

  async getCategory(categoryId) {
    const response = await api.get(`/admin/categories/${categoryId}`);
    return response.data;
  }

  async createCategory(categoryData) {
    const response = await api.post('/admin/categories', categoryData, CATEGORY_SAVE_CONFIG);
    return response.data;
  }

  async updateCategory(categoryId, categoryData) {
    const response = await api.put(`/admin/categories/${categoryId}`, categoryData, CATEGORY_SAVE_CONFIG);
    return response.data;
  }

  async deleteCategory(categoryId, force = false) {
    const response = await api.delete(`/admin/categories/${categoryId}`, {
      params: { force }
    });
    return response.data;
  }

  // Subscription management
  async getSubscriptions(params = {}) {
    const response = await api.get('/admin/subscriptions', { params });
    return normalizeAdminCollectionResponse(response.data);
  }

  async getSubscription(subscriptionId) {
    const response = await api.get(`/admin/subscriptions/${subscriptionId}`);
    return response.data?.data?.subscription || {};
  }

  async createSubscription(payload) {
    const response = await api.post('/admin/subscriptions', payload, SUBSCRIPTION_ITEMS_CONFIG);
    return response.data?.data?.subscription || response.data;
  }

  async updateSubscription(subscriptionId, payload) {
    const response = await api.put(`/admin/subscriptions/${subscriptionId}`, payload, SUBSCRIPTION_ITEMS_CONFIG);
    return response.data?.data?.subscription || response.data;
  }

  async pauseSubscription(subscriptionId, payload = {}) {
    const response = await api.post(`/admin/subscriptions/${subscriptionId}/pause`, payload);
    return response.data;
  }

  async resumeSubscription(subscriptionId, payload = {}) {
    const response = await api.post(`/admin/subscriptions/${subscriptionId}/resume`, payload);
    return response.data;
  }

  async cancelSubscription(subscriptionId, payload = {}) {
    const response = await api.post(`/admin/subscriptions/${subscriptionId}/cancel`, payload);
    return response.data;
  }

  async processSubscriptionBilling(subscriptionId) {
    const response = await api.post(`/admin/subscriptions/${subscriptionId}/billing/process`, {});
    return response.data;
  }

  async addSubscriptionItem(subscriptionId, payload) {
    const response = await api.post(`/admin/subscriptions/${subscriptionId}/items`, payload, SUBSCRIPTION_ITEMS_CONFIG);
    return response.data;
  }

  async updateSubscriptionItem(subscriptionId, itemId, payload) {
    const response = await api.put(`/admin/subscriptions/${subscriptionId}/items/${itemId}`, payload, SUBSCRIPTION_ITEMS_CONFIG);
    return response.data;
  }

  async removeSubscriptionItem(subscriptionId, itemId) {
    const response = await api.delete(`/admin/subscriptions/${subscriptionId}/items/${itemId}`);
    return response.data;
  }

  // Delivery management
  async getDeliveryPersonnel(params = {}) {
    const response = await api.get('/admin/delivery-personnel', { params });
    return response.data;
  }

  async getDeliveries(params = {}) {
    const response = await api.get('/admin/deliveries', { params });
    return response.data;
  }

  async updateDelivery(deliveryId, data, { handledErrorCodes } = {}) {
    const response = await api.put(`/admin/deliveries/${deliveryId}`, data, { handledErrorCodes });
    return response.data;
  }

  // Delivery Time Slot management
  // The slots a recurring delivery may use on `weekday` (0 = Monday, or 'any') for `frequency`: the backend's
  // own rule, the one subscription create and update enforce (spec 2026-10-26 §8.2).
  async getSubscriptionTimeSlots({ weekday, frequency }) {
    const response = await api.get('/delivery/time-slots', { params: { weekday, frequency } });
    return response.data?.time_slots || [];
  }

  // The delivery days (0 = Monday) a recurring delivery may fall on: the backend publishes them with the slot list
  // (spec 2026-10-27 §6.4), and the weekly and biweekly day select offers only these.
  async getDeliveryWeekdays() {
    const response = await api.get('/delivery/time-slots', { params: { weekday: 'any' } });
    return response.data?.delivery_weekdays || [];
  }

  async getTimeSlots(params = {}) {
    const response = await api.get('/admin/delivery/time-slots', { params });
    return response.data;
  }

  async getTimeSlot(slotId) {
    const response = await api.get(`/admin/delivery/time-slots/${slotId}`);
    return response.data;
  }

  async createTimeSlot(slotData) {
    const response = await api.post('/admin/delivery/time-slots', slotData);
    return response.data;
  }

  async updateTimeSlot(slotId, slotData) {
    const response = await api.put(`/admin/delivery/time-slots/${slotId}`, slotData);
    return response.data;
  }

  async deleteTimeSlot(slotId) {
    const response = await api.delete(`/admin/delivery/time-slots/${slotId}`);
    return response.data;
  }

  // Loyalty Program management
  async getLoyaltyMembers(params = {}) {
    const response = await api.get('/admin/loyalty/members', { params });
    return normalizeAdminCollectionResponse(response.data);
  }

  async getLoyaltyMember(userId) {
    const response = await api.get(`/admin/loyalty/members/${userId}`);
    return response.data?.data || {};
  }

  async getLoyaltyMemberTransactions(userId, params = {}) {
    const response = await api.get(`/admin/loyalty/members/${userId}/transactions`, { params });
    return normalizeAdminCollectionResponse(response.data);
  }

  async getLoyaltyPrograms(params = {}) {
    const response = await api.get('/admin/loyalty/programs', { params });
    return normalizeAdminCollectionResponse(response.data);
  }

  async createLoyaltyProgram(programData) {
    const response = await api.post('/admin/loyalty/programs', programData);
    return response.data?.data?.program || response.data;
  }

  async updateLoyaltyProgram(programId, programData) {
    const response = await api.put(`/admin/loyalty/programs/${programId}`, programData);
    return response.data?.data?.program || response.data;
  }

  async deleteLoyaltyProgram(programId) {
    const response = await api.delete(`/admin/loyalty/programs/${programId}`);
    return response.data;
  }

  // Loyalty Tier management
  async getLoyaltyTiers(params = {}) {
    const response = await api.get('/admin/loyalty/tiers', { params });
    return normalizeAdminCollectionResponse(response.data);
  }

  async createLoyaltyTier(tierData) {
    const response = await api.post('/admin/loyalty/tiers', tierData);
    return response.data?.data?.tier || response.data;
  }

  async updateLoyaltyTier(tierId, tierData) {
    const response = await api.put(`/admin/loyalty/tiers/${tierId}`, tierData);
    return response.data?.data?.tier || response.data;
  }

  async deleteLoyaltyTier(tierId, payload) {
    // Axios sends a DELETE body via the `data` config key, not a positional
    // argument. Omitting it (the common case) keeps sending a bodyless
    // DELETE exactly as before — the backend reads it defensively.
    const response = await api.delete(`/admin/loyalty/tiers/${tierId}`, payload ? { data: payload } : undefined);
    return response.data;
  }

  // Loyalty Streak Rule management
  async getLoyaltyStreakRules(params = {}) {
    const response = await api.get('/admin/loyalty/streak-rules', { params });
    return response.data?.data || { streak_rules: [], streak_rule_count: 0 };
  }

  async createLoyaltyStreakRule(ruleData) {
    const response = await api.post('/admin/loyalty/streak-rules', ruleData);
    return response.data?.data?.streak_rule || response.data;
  }

  async updateLoyaltyStreakRule(ruleId, ruleData) {
    const response = await api.put(`/admin/loyalty/streak-rules/${ruleId}`, ruleData);
    return response.data?.data?.streak_rule || response.data;
  }

  async deleteLoyaltyStreakRule(ruleId) {
    const response = await api.delete(`/admin/loyalty/streak-rules/${ruleId}`);
    return response.data;
  }

  // Loyalty Consecutive-Strike Rule management
  async getLoyaltyConsecutiveStrikeRules(params = {}) {
    const response = await api.get('/admin/loyalty/consecutive-strike-rules', { params });
    return response.data?.data || { consecutive_strike_rules: [], count: 0 };
  }

  async createLoyaltyConsecutiveStrikeRule(ruleData) {
    const response = await api.post('/admin/loyalty/consecutive-strike-rules', ruleData);
    return response.data?.data?.consecutive_strike_rule || response.data;
  }

  async updateLoyaltyConsecutiveStrikeRule(ruleId, ruleData) {
    const response = await api.put(`/admin/loyalty/consecutive-strike-rules/${ruleId}`, ruleData);
    return response.data?.data?.consecutive_strike_rule || response.data;
  }

  async deleteLoyaltyConsecutiveStrikeRule(ruleId) {
    const response = await api.delete(`/admin/loyalty/consecutive-strike-rules/${ruleId}`);
    return response.data;
  }

  async getLoyaltyRewards(params = {}) {
    const response = await api.get('/admin/loyalty/rewards', { params });
    return normalizeAdminCollectionResponse(response.data);
  }

  async getLoyaltyReward(rewardId) {
    const response = await api.get(`/admin/loyalty/rewards/${rewardId}`);
    return response.data?.data?.reward || {};
  }

  async createLoyaltyReward(rewardData) {
    const response = await api.post('/admin/loyalty/rewards', rewardData, REWARD_SAVE_CONFIG);
    return response.data?.data?.reward || response.data;
  }

  async updateLoyaltyReward(rewardId, rewardData) {
    const response = await api.put(`/admin/loyalty/rewards/${rewardId}`, rewardData, REWARD_SAVE_CONFIG);
    return response.data?.data?.reward || response.data;
  }

  async deleteLoyaltyReward(rewardId) {
    const response = await api.delete(`/admin/loyalty/rewards/${rewardId}`);
    return response.data;
  }

  async getLoyaltyAnalytics(params = {}) {
    const response = await api.get('/admin/loyalty/analytics', { params });
    return response.data?.data || {};
  }

  // Notification management
  async getNotificationCampaigns(params = {}) {
    const response = await api.get('/admin/notification-campaigns', { params });
    return normalizeNotificationCampaignCollection(response.data);
  }

  async getNotificationCampaign(campaignId) {
    const response = await api.get(`/admin/notification-campaigns/${campaignId}`);
    return normalizeNotificationCampaign(response.data?.data?.campaign || {});
  }

  async getNotificationTemplates(params = {}) {
    const response = await api.get('/admin/notification-templates', { params });
    return normalizeNotificationTemplateCollection(response.data);
  }

  async getNotificationTemplate(templateId) {
    const response = await api.get(`/admin/notification-templates/${templateId}`);
    return normalizeNotificationTemplate(response.data?.data?.template || {});
  }

  async createNotificationCampaign(campaignData) {
    const response = await api.post('/admin/notification-campaigns', campaignData);
    return normalizeNotificationCampaign(response.data?.data?.campaign || {});
  }

  async createNotificationTemplate(templateData) {
    const response = await api.post('/admin/notification-templates', templateData);
    return normalizeNotificationTemplate(response.data?.data?.template || {});
  }

  async updateNotificationCampaign(campaignId, campaignData) {
    const response = await api.put(`/admin/notification-campaigns/${campaignId}`, campaignData);
    return normalizeNotificationCampaign(response.data?.data?.campaign || {});
  }

  async deleteNotificationCampaign(campaignId) {
    const response = await api.delete(`/admin/notification-campaigns/${campaignId}`);
    return response.data;
  }

  async duplicateNotificationCampaign(campaignId) {
    const response = await api.post(`/admin/notification-campaigns/${campaignId}/duplicate`);
    return normalizeNotificationCampaign(response.data?.data?.campaign || {});
  }

  async sendNotificationCampaign(campaignId, payload = {}) {
    const response = await api.post(`/admin/notification-campaigns/${campaignId}/send`, payload);
    return normalizeNotificationCampaign(response.data?.data?.campaign || {});
  }

  async cancelNotificationCampaign(campaignId) {
    const response = await api.post(`/admin/notification-campaigns/${campaignId}/cancel`);
    return normalizeNotificationCampaign(response.data?.data?.campaign || {});
  }

  async updateNotificationTemplate(templateId, templateData) {
    const response = await api.put(`/admin/notification-templates/${templateId}`, templateData);
    return normalizeNotificationTemplate(response.data?.data?.template || {});
  }

  async deleteNotificationTemplate(templateId, reactivate = false) {
    const response = await api.delete(`/admin/notification-templates/${templateId}`, {
      data: reactivate ? { reactivate: true } : undefined
    });
    return normalizeNotificationTemplate(response.data?.data?.template || {});
  }

  async previewNotificationTemplate(templateId, payload = {}) {
    const response = await api.post(`/admin/notification-templates/${templateId}/preview`, payload);
    return response.data?.data?.preview || {};
  }

  async testSendNotificationTemplate(templateId, payload = {}) {
    const response = await api.post(`/admin/notification-templates/${templateId}/test-send`, payload);
    return response.data?.data?.test_send || {};
  }

  async getNotificationTemplateTypes() {
    const response = await api.get('/admin/notification-templates/types');
    return response.data?.data?.types || [];
  }

  async getNotificationTemplateChannels() {
    const response = await api.get('/admin/notification-templates/channels');
    return response.data?.data?.channels || [];
  }

  async getNotificationCampaignSegments() {
    const response = await api.get('/admin/notification-campaign-segments');
    return response.data?.data?.segments || [];
  }

  // Advanced Analytics
  async getAnalytics(params = {}) {
    const queryParams = buildAnalyticsParams(params);
    const [dashboardResponse, productsResponse, customersResponse] = await Promise.all([
      api.get('/analytics/dashboard', { params: queryParams }),
      api.get('/analytics/products', { params: queryParams }),
      api.get('/analytics/customers', { params: queryParams })
    ]);

    return normalizeOverviewAnalytics(
      dashboardResponse.data,
      productsResponse.data,
      customersResponse.data
    );
  }

  async getSalesTrends(params = {}) {
    const queryParams = buildAnalyticsParams(params);
    const [revenueResponse, conversionResponse] = await Promise.all([
      api.get('/analytics/revenue', {
        params: {
          ...queryParams,
          granularity: 'daily'
        }
      }),
      api.get('/analytics/conversion-funnel', { params: queryParams })
    ]);

    return normalizeSalesAnalytics(revenueResponse.data, conversionResponse.data);
  }

  async getChurnPrediction(params = {}) {
    const response = await api.get('/analytics/predictions', {
      params: {
        ...buildAnalyticsParams(params),
        type: 'churn'
      }
    });
    return normalizeChurnPrediction(response.data);
  }

  async getDeliveryHeatmap(params = {}) {
    const response = await api.get('/analytics/delivery', {
      params: buildAnalyticsParams(params)
    });
    return normalizeDeliveryAnalytics(response.data);
  }

  async getRevenueForecast(params = {}) {
    const response = await api.get('/analytics/predictions', {
      params: {
        ...buildAnalyticsParams(params),
        // No horizon: the backend covers at least REVENUE_FORECAST_DAYS (Settings > System).
        type: 'revenue'
      }
    });
    return normalizeRevenueForecast(response.data);
  }

  async getInactiveCustomers(params = {}) {
    const response = await api.get('/admin/analytics/inactive-customers', { params });
    const payload = response.data?.data || {};
    return {
      items: payload.items || [],
      meta: response.data?.meta || { page: 1, per_page: 50, total: 0 }
    };
  }

  // Export functionality
  async exportData(type, params = {}) {
    const response = await api.get(`/admin/export/${type}`, {
      params,
      responseType: 'blob'
    });
    return response.data;
  }

  async exportReportPDF(reportType, filters = {}) {
    const response = await api.post('/admin/export/pdf', {
      report_type: reportType,
      ...filters
    }, {
      responseType: 'blob'
    });
    return response.data;
  }

  async exportReportExcel(reportType, filters = {}) {
    const response = await api.post('/admin/export/excel', {
      report_type: reportType,
      ...filters
    }, {
      responseType: 'blob'
    });
    return response.data;
  }

  // Campaign management
  async getCampaigns(params = {}) {
    const response = await api.get('/admin/campaigns', { params });
    return response.data;
  }

  // Reports
  async generateReport(reportType, filters = {}) {
    const response = await api.post('/admin/reports/generate', {
      report_type: reportType,
      ...filters
    });
    return response.data;
  }

  // Bulk actions
  async performBulkAction(action, targetType, targetIds, parameters = {}) {
    const response = await api.post('/admin/bulk-actions', {
      action,
      target_type: targetType,
      target_ids: targetIds,
      parameters
    });
    return response.data;
  }

  // Audit logs
  async getAuditLogs(params = {}) {
    const response = await api.get('/admin/audit-logs', { params });
    return response.data;
  }

  // Announcements
  async sendAnnouncement(title, message, targetUsers, channels) {
    const response = await api.post('/admin/send-announcement', {
      title,
      message,
      target_users: targetUsers,
      channels
    });
    return response.data;
  }

  // Backup
  async createBackup(type, includeFiles) {
    const response = await api.post('/admin/backup', {
      type,
      include_files: includeFiles
    });
    return response.data;
  }

  // Translation Management
  async getTranslations(params = {}) {
    const response = await api.get('/admin/translations', { params });
    return response.data;
  }

  async getTranslation(id) {
    const response = await api.get(`/admin/translations/${id}`);
    return response.data;
  }

  async createTranslation(translationData) {
    const response = await api.post('/admin/translations', translationData);
    return response.data;
  }

  async updateTranslation({ id, data }) {
    const response = await api.put(`/admin/translations/${id}`, data);
    return response.data;
  }

  async deleteTranslation(id) {
    const response = await api.delete(`/admin/translations/${id}`);
    return response.data;
  }

  async getTranslatableEntities() {
    const response = await api.get('/admin/translations/entities');
    return response.data;
  }

  async syncEntityTranslations({ entityType, data }) {
    if (!entityType) {
      throw new Error('Entity type is required');
    }
    const response = await api.post(`/admin/translations/sync/${entityType}`, data);
    return response.data;
  }

  async exportTranslations(params = {}) {
    const response = await api.get('/admin/translations/export', {
      params,
      responseType: 'blob'
    });
    return response.data;
  }

  async importTranslations(data) {
    const response = await api.post('/admin/translations/import', data);
    return response.data;
  }

  async getTranslationCompletion(params = {}) {
    const response = await api.get('/admin/translations/completion', { params });
    return response.data;
  }

  async getMissingTranslations(params = {}) {
    const response = await api.get('/admin/translations/missing', { params });
    return response.data;
  }

  // Blog management
  async getBlogPosts(params = {}) {
    const response = await api.get('/admin/blog/posts', { params });
    return response.data;
  }

  async getBlogPost(postId) {
    const response = await api.get(`/admin/blog/posts/${postId}`);
    return response.data;
  }

  async createBlogPost(postData) {
    const response = await api.post('/admin/blog/posts', postData);
    return response.data;
  }

  async updateBlogPost(postId, postData) {
    const response = await api.put(`/admin/blog/posts/${postId}`, postData);
    return response.data;
  }

  async deleteBlogPost(postId) {
    const response = await api.delete(`/admin/blog/posts/${postId}`);
    return response.data;
  }

  async publishBlogPost(postId) {
    const response = await api.post(`/admin/blog/posts/${postId}/publish`);
    return response.data;
  }

  async unpublishBlogPost(postId) {
    const response = await api.post(`/admin/blog/posts/${postId}/unpublish`);
    return response.data;
  }

  // File upload. The caller words a refused photo (`imageRefusalText`), so api.js stays silent for those codes.
  async uploadImage(file, options = {}) {
    const formData = new FormData();
    formData.append('file', file);

    // Add optional parameters
    if (options.folder) formData.append('folder', options.folder);
    if (options.resize !== undefined) formData.append('resize', options.resize);
    if (options.max_width) formData.append('max_width', options.max_width);
    if (options.max_height) formData.append('max_height', options.max_height);
    if (options.quality) formData.append('quality', options.quality);

    const csrfToken = getCookie('csrf_access_token');

    const response = await api.post('/admin/upload/image', formData, {
      headers: {
        'Content-Type': 'multipart/form-data',
        'X-CSRF-TOKEN': csrfToken,
      },
      handledErrorCodes: IMAGE_REFUSAL_CODES,
      timeout: UPLOAD_TIMEOUT_MS,
      withCredentials: true,
    });
    return response.data;
  }

  async uploadFile(file, folder = 'documents') {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('folder', folder);

    const response = await api.post('/admin/upload/file', formData, {
      headers: {
        'Content-Type': 'multipart/form-data',
      },
      timeout: UPLOAD_TIMEOUT_MS,
    });
    return response.data;
  }

  // --- Bottle Tracking ---

  async getBottleDashboard() {
    const response = await api.get('/admin/bottles/dashboard');
    return response.data;
  }

  async getBottleBalances(params = {}) {
    const response = await api.get('/admin/bottles/balances', { params });
    return response.data;
  }

  async getCustomerPlaceSummary(userId) {
    const response = await api.get(`/admin/bottles/balances/${userId}`);
    return response.data;
  }

  async getBottleLedger(params = {}) {
    const response = await api.get('/admin/bottles/ledger', { params });
    return response.data;
  }

  async getPlaceBottleLedger(addressId, params = {}) {
    const response = await api.get(`/admin/bottles/ledger/${addressId}`, { params });
    return response.data;
  }

  async getClusterBottleLedger(userId, params = {}) {
    const response = await api.get(`/admin/bottles/ledger/cluster/${userId}`, { params });
    return response.data;
  }

  async createBottleAdjustment(data) {
    const response = await api.post('/admin/bottles/adjustment', data);
    return response.data;
  }

  async getAdjustmentDrivers() {
    const response = await api.get('/admin/bottles/adjustment-drivers');
    return response.data;
  }

  async setBottleInitialBalance(data) {
    const response = await api.post('/admin/bottles/initial-balance', data);
    return response.data;
  }

  async getBottleFines(params = {}) {
    const response = await api.get('/admin/bottles/fines', { params });
    return response.data;
  }

  async createBottleFine(data) {
    const response = await api.post('/admin/bottles/fines', data);
    return response.data;
  }

  async updateBottleFine(fineId, data) {
    const response = await api.put(`/admin/bottles/fines/${fineId}`, data);
    return response.data;
  }

  async reconcileBottleBalance(addressId) {
    const response = await api.post(`/admin/bottles/reconcile/${addressId}`);
    return response.data;
  }

  // --- Bottle Sessions ---

  async getBottleSessions(params = {}) {
    const response = await api.get('/admin/bottles/sessions', { params });
    return response.data;
  }

  async getBottleSession(sessionId) {
    const response = await api.get(`/admin/bottles/sessions/${sessionId}`);
    return response.data;
  }

  async forceCloseBottleSession(sessionId, data) {
    const response = await api.post(`/admin/bottles/sessions/${sessionId}/force-close`, data);
    return response.data;
  }

  // The office takes a co-driver off an open trip (`driverUserId` is the member row's `member_driver_id`).
  async removeBottleSessionMember(sessionId, driverUserId, reason, config) {
    const response = await api.post(`/admin/bottles/sessions/${sessionId}/members/${driverUserId}/remove`, { reason }, config);
    return response.data;
  }

  // --- Bottle Transfers ---

  async getBottleTransfers(params = {}) {
    const response = await api.get('/admin/bottles/transfers', { params });
    return response.data;
  }

  // `config.handledErrorCodes`: refusals the Resolve modal explains itself (see rescheduleOrder).
  async resolveBottleTransferDispute(transferId, data, config) {
    const response = await api.post(`/admin/bottles/transfers/${transferId}/resolve`, data, config);
    return response.data;
  }

  // The office cancels a transfer its receiver has not answered.
  async cancelBottleTransfer(transferId, reason, config) {
    const response = await api.post(`/admin/bottles/transfers/${transferId}/cancel`, { reason }, config);
    return response.data;
  }

  // --- Marking-code utilisation task ---

  async getMarkingCodeTaskConfig() {
    const response = await api.get('/admin/marking-code-task/config');
    return response.data;
  }

  async updateMarkingCodeTaskConfig(payload) {
    const response = await api.put('/admin/marking-code-task/config', payload);
    return response.data;
  }

  async updateProductMarkingCodeOverrides(productId, payload) {
    const response = await api.put(
      `/admin/marking-code-task/config/products/${productId}`,
      payload,
    );
    return response.data;
  }

  async listMarkingCodeTaskRuns(params = {}) {
    const response = await api.get('/admin/marking-code-task/runs', { params });
    return response.data;
  }

  async getMarkingCodeTaskRun(runId) {
    const response = await api.get(`/admin/marking-code-task/runs/${runId}`);
    return response.data;
  }

  async getMarkingCodeTaskStats(days = 7) {
    const response = await api.get('/admin/marking-code-task/stats', {
      params: { days },
    });
    return response.data;
  }

  async getMarkingCodePoolStatus() {
    const response = await api.get('/admin/marking-code-task/pool-status');
    return response.data;
  }

  async triggerMarkingCodeTaskRun(payload) {
    const response = await api.post('/admin/marking-code-task/run', payload);
    return response.data;
  }

  // Support inbox
  async getSupportConversations(params = {}) {
    const response = await api.get('/admin/support/conversations', { params });
    return response.data;
  }

  async getSupportThread(conversationId, params = {}) {
    const response = await api.get(`/admin/support/conversations/${conversationId}/messages`, { params });
    return response.data;
  }

  async markSupportRead(conversationId) {
    const response = await api.post(`/admin/support/conversations/${conversationId}/read`);
    return response.data;
  }

  async replySupportMessage(conversationId, content) {
    const response = await api.post(`/admin/support/conversations/${conversationId}/reply`, { content });
    return response.data;
  }

  async startSupportConversation(userId, content) {
    const response = await api.post('/admin/support/conversations', { user_id: userId, content });
    return response.data;
  }

  // `signal` lets the inbox abort a download the admin walked away from.
  async getSupportAttachmentBlob(messageId, { signal } = {}) {
    const response = await api.get(`/admin/support/messages/${messageId}/attachment`, {
      responseType: 'blob',
      timeout: SUPPORT_ATTACHMENT_TIMEOUT_MS,
      signal,
    });
    return response.data;
  }

  async sendSupportAttachment(conversationId, file, caption) {
    const formData = new FormData();
    formData.append('file', file);
    if (caption) formData.append('caption', caption);
    const response = await api.post(
      `/admin/support/conversations/${conversationId}/attachment`,
      formData,
      { headers: { 'Content-Type': 'multipart/form-data' }, timeout: UPLOAD_TIMEOUT_MS, withCredentials: true },
    );
    return response.data;
  }

  async sendSupportLocation(conversationId, latitude, longitude) {
    const response = await api.post(
      `/admin/support/conversations/${conversationId}/location`,
      { latitude, longitude },
    );
    return response.data;
  }

  // Support inbox: email
  async getEmailConversations(params = {}) {
    const response = await api.get('/admin/support/email/conversations', { params });
    return response.data;
  }

  async getEmailThread(conversationId, params = {}) {
    const response = await api.get(`/admin/support/email/conversations/${conversationId}/messages`, { params });
    return response.data;
  }

  async markEmailRead(conversationId) {
    const response = await api.post(`/admin/support/email/conversations/${conversationId}/read`);
    return response.data;
  }

  async setEmailSpam(conversationId, isSpam) {
    const response = await api.post(`/admin/support/email/conversations/${conversationId}/spam`, { is_spam: isSpam });
    return response.data;
  }

  // The same `replyKey` again sends nothing: the server answers with the reply it saved.
  async replyEmail(conversationId, { content, files = [], replyToMessageId, replyKey }) {
    const formData = new FormData();
    formData.append('content', content);
    formData.append('reply_to_message_id', replyToMessageId);
    formData.append('reply_key', replyKey);
    files.forEach((file) => formData.append('files', file));
    const response = await api.post(
      `/admin/support/email/conversations/${conversationId}/reply`,
      formData,
      {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: UPLOAD_TIMEOUT_MS,
        withCredentials: true,
        callerShowsFailure: true,
      },
    );
    return response.data;
  }

  async getEmailAttachmentBlob(attachmentId, { signal } = {}) {
    const response = await api.get(`/admin/support/email/attachments/${attachmentId}`, {
      responseType: 'blob',
      timeout: SUPPORT_ATTACHMENT_TIMEOUT_MS,
      signal,
    });
    return response.data;
  }
}

const adminService = new AdminService();

export default adminService;
