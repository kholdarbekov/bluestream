/**
 * Staff Service for Admin Panel
 * API client for staff management operations (Phase 6)
 */
import api from './api';
import { STAFF_ACCOUNT_CODES, STAFF_DEPARTURE_CODES, STAFF_RETURN_CODES } from '../utils/staffRefusals';
import { STAFF_HOLDS_STOCK_CODES } from '../utils/vanStockRefusals';

// Every write of the staff pages: the refusals about the person (a driver who still has van stock business, the only
// active admin, former staff, a role only Remove from staff takes away). Every caller words them itself
// (`staffRefusalText`), so api.js stays silent.
const STAFF_WRITE_CONFIG = { handledErrorCodes: [...STAFF_HOLDS_STOCK_CODES, ...STAFF_ACCOUNT_CODES] };

class StaffServiceClass {
  // ─── Delivery Persons ─────────────────────────────────

  /**
   * List delivery persons with filtering and pagination
   * @param {Object} params - { page, per_page, search, status, available }
   */
  getDeliveryPersons(params = {}) {
    return api.get('/admin/staff/delivery-persons', { params });
  }

  /**
   * Create delivery person (user + delivery profile)
   * @param {Object} payload
   */
  createDeliveryPerson(payload) {
    return api.post('/admin/staff/delivery-persons', payload, STAFF_WRITE_CONFIG);
  }

  /**
   * Get delivery person details with performance stats
   * @param {number} id - DeliveryPerson ID
   */
  getDeliveryPerson(id) {
    return api.get(`/admin/staff/delivery-persons/${id}`);
  }

  /**
   * Update delivery person profile
   * @param {number} id - DeliveryPerson ID
   * @param {Object} payload
   */
  updateDeliveryPerson(id, payload) {
    return api.put(`/admin/staff/delivery-persons/${id}`, payload, STAFF_WRITE_CONFIG);
  }

  /**
   * Toggle notification muting for a delivery person
   * @param {number} id - DeliveryPerson ID
   * @param {boolean} muted - true to mute, false to unmute
   */
  muteNotifications(id, muted) {
    return api.put(`/admin/staff/delivery-persons/${id}/mute`, { muted }, STAFF_WRITE_CONFIG);
  }

  // ─── Operators ────────────────────────────────────────

  /**
   * List operators with filtering and pagination
   * @param {Object} params - { page, per_page, search, status }
   */
  getOperators(params = {}) {
    return api.get('/admin/staff/operators', { params });
  }

  /**
   * Create operator account (or add operator role to existing user)
   * @param {Object} payload
   */
  createOperator(payload) {
    return api.post('/admin/staff/operators', payload, STAFF_WRITE_CONFIG);
  }

  /**
   * Update operator profile and roles
   * @param {number} id - User ID
   * @param {Object} payload
   */
  updateOperator(id, payload) {
    return api.put(`/admin/staff/operators/${id}`, payload, STAFF_WRITE_CONFIG);
  }

  /**
   * Update staff roles (dual-role management)
   * @param {number} userId
   * @param {string[]} staffRoles
   */
  updateStaffRoles(userId, staffRoles) {
    return api.put(`/admin/staff/users/${userId}/roles`, { staff_roles: staffRoles }, STAFF_WRITE_CONFIG);
  }

  /**
   * What a person still holds, for the Deactivate warning: `blocks[]` of { code, count, amount, ids }.
   * The warning itself says when the list cannot be read (HoldingsWarning.js), so api.js stays silent.
   * @param {number} userId - User ID, never a delivery person (profile) ID
   */
  getStaffHoldings(userId) {
    return api.get(`/admin/staff/users/${userId}/holdings`, { callerShowsFailure: true });
  }

  /**
   * What removing a person from staff would do: `StaffDepartureService.preview`.
   * The dialog says when it cannot be read (StaffDepartureDialog.js), so api.js stays silent.
   * @param {number} userId - User ID, never a delivery person (profile) ID
   */
  getStaffDeparture(userId) {
    return api.get(`/admin/staff/users/${userId}/departure`, { callerShowsFailure: true });
  }

  /**
   * Remove a person from staff. The dialog words every refusal it names here (`departureRefusalText`).
   * @param {number} userId - User ID, never a delivery person (profile) ID
   * @param {Object} payload - { reason, stop_reminders, last_working_day?, outlets_to? }; `outlets_to` null is no agent
   */
  removeFromStaff(userId, payload) {
    return api.post(`/admin/staff/users/${userId}/departure`, payload, { handledErrorCodes: STAFF_DEPARTURE_CODES });
  }

  /**
   * Who left staff and has not come back, the latest first, with `meta.assignable_roles`.
   * @param {Object} params - { page, per_page (at most 50), search }
   */
  getFormerStaff(params = {}) {
    return api.get('/admin/staff/former', { params });
  }

  /**
   * Bring a former staff member back. The dialog words every refusal it names here (`returnErrorText`).
   * @param {number} userId - User ID
   * @param {string[]} roles - at least one, from `meta.assignable_roles`; never admin and manager together
   */
  returnToStaff(userId, roles) {
    return api.post(`/admin/staff/users/${userId}/return`, { roles }, { handledErrorCodes: STAFF_RETURN_CODES });
  }

  // ─── Sales Agents ─────────────────────────────────────

  /**
   * List sales agents with filtering and pagination
   * @param {Object} params - { page, per_page, search, status }
   */
  getSalesAgents(params = {}) {
    return api.get('/admin/staff/sales-agents', { params });
  }

  /**
   * Create sales agent (user + sales agent profile), or grant the role to an existing user
   * @param {Object} payload
   */
  createSalesAgent(payload) {
    return api.post('/admin/staff/sales-agents', payload, STAFF_WRITE_CONFIG);
  }

  /**
   * Get a single sales agent
   * @param {number} userId - User ID
   */
  getSalesAgent(userId) {
    return api.get(`/admin/staff/sales-agents/${userId}`);
  }

  /**
   * Update sales agent user fields and profile.
   * NOTE: never send `is_active` here — `UpdateSalesAgentPayload` drops it on
   * purpose; activation has its own route so it writes its own audit entry.
   * @param {number} userId - User ID
   * @param {Object} payload
   */
  updateSalesAgent(userId, payload) {
    return api.put(`/admin/staff/sales-agents/${userId}`, payload, STAFF_WRITE_CONFIG);
  }

  /**
   * Activate/deactivate a sales agent (the single door onto SalesAgentProfile.is_active)
   * @param {number} userId - User ID
   * @param {boolean} isActive
   */
  setSalesAgentActive(userId, isActive) {
    return api.put(`/admin/staff/sales-agents/${userId}/active`, { is_active: isActive }, STAFF_WRITE_CONFIG);
  }

  // ─── Staff Overview ───────────────────────────────────

  /**
   * Get unified staff overview (all roles)
   */
  getStaffOverview() {
    return api.get('/admin/staff/overview');
  }

  // ─── Delivery Assignment ──────────────────────────────

  /**
   * Assign a delivery to a delivery person
   * @param {number} deliveryId
   * @param {number} deliveryPersonId - user_id of the delivery person
   */
  assignDelivery(deliveryId, deliveryPersonId) {
    return api.post(`/admin/staff/delivery/assign/${deliveryId}`, {
      delivery_person_id: deliveryPersonId,
    });
  }

  /**
   * Reassign a delivery to a different delivery person
   * @param {number} deliveryId
   * @param {number} newDeliveryPersonId - user_id of the new person
   */
  reassignDelivery(deliveryId, newDeliveryPersonId) {
    return api.put(`/admin/staff/delivery/reassign/${deliveryId}`, {
      new_delivery_person_id: newDeliveryPersonId,
    });
  }

  // ─── Cash Reconciliation ──────────────────────────────

  /**
   * Get cash reconciliation report
   * @param {Object} params - { period: 'day'|'week'|'month', driver_id?, status?, warning_only? }
   */
  getCashReconciliation(params = {}) {
    return api.get('/admin/staff/cash-reconciliation', { params });
  }

  recordCashCollection(payload) {
    return api.post('/admin/staff/cash-reconciliation/collections', payload);
  }

  /**
   * What a collection with no target order would do (no write): the debts it pays, and what becomes prepayment.
   * @param {{ customer_id: number, amount: number }} payload
   */
  previewCashCollection(payload) {
    return api.post('/admin/staff/cash-reconciliation/collections/preview', payload);
  }

  getCodCollectionUsersWithOpenDebts(params = {}) {
    return api.get('/admin/staff/cash-reconciliation/users/with-open-cod', { params });
  }

  getCashReconciliationSession(sessionId) {
    return api.get(`/admin/staff/cash-reconciliation/sessions/${sessionId}`);
  }

  verifyCashReconciliationSession(sessionId, payload) {
    return api.post(`/admin/staff/cash-reconciliation/sessions/${sessionId}/verify`, payload);
  }

  resolveCashReconciliationSession(sessionId, payload) {
    return api.post(`/admin/staff/cash-reconciliation/sessions/${sessionId}/resolve`, payload);
  }

  /**
   * Admin-only: force-close a stuck active driver cash session.
   * @param {number} sessionId
   * @param {{ reason: string, verified_cash?: number }} payload
   */
  forceCloseCashReconciliationSession(sessionId, payload) {
    return api.post(`/admin/staff/cash-reconciliation/sessions/${sessionId}/force-close`, payload);
  }

  /**
   * Admin correction for a recorded cash collection event amount.
   * Super-admin only. Voids the original event and creates a replacement
   * with the corrected amount; surplus auto-routes to customer prepayment,
   * shortfalls reverse any downstream prepayment auto-applications.
   * @param {number} eventId
   * @param {{ new_amount: number, reason: string }} payload
   */
  adjustCashCollectionEvent(eventId, payload) {
    return api.post(`/admin/staff/cash-reconciliation/events/${eventId}/adjust`, payload);
  }

  getCustomerCodStatement(customerId) {
    return api.get(`/admin/staff/cash-reconciliation/customers/${customerId}/statement`);
  }

  /**
   * Fetch a customer's full COD cash-collection ledger.
   * @param {number} customerId
   * @param {Object} [params] - { include_voided: 0|1, include_fully_applied: 0|1, limit }
   */
  getCustomerPrepaymentHistory(customerId, params = {}) {
    return api.get(
      `/admin/staff/cash-reconciliation/customers/${customerId}/prepayment-history`,
      { params },
    );
  }

  /**
   * List customers carrying an unapplied COD over-collection (prepayment) balance.
   * @param {Object} [params] - { limit, search }
   */
  listCustomersWithPrepaymentBalance(params = {}) {
    return api.get(
      '/admin/staff/cash-reconciliation/customers/with-prepayment-balance',
      { params },
    );
  }

  /**
   * Preview returning a customer's free prepayment (no write).
   * @param {number} customerId
   * @param {{ amount?: number, target_balance?: number, paid_by: string, driver_user_id?: number, paid_at?: string }} payload
   */
  previewPrepaymentPayout(customerId, payload, config) {
    return api.post(
      `/admin/staff/cash-reconciliation/customers/${customerId}/prepayment-payouts/preview`,
      payload,
      config,
    );
  }

  /**
   * Return a customer's prepayment: the preview body plus `reason` and `idempotency_key`.
   * @param {number} customerId
   * @param {Object} payload
   */
  returnPrepayment(customerId, payload, config) {
    return api.post(
      `/admin/staff/cash-reconciliation/customers/${customerId}/prepayment-payouts`,
      payload,
      config,
    );
  }

  /**
   * Undo a recorded prepayment return.
   * @param {number} payoutId
   * @param {{ reason: string }} payload
   */
  undoPrepaymentPayout(payoutId, payload, config) {
    return api.post(
      `/admin/staff/cash-reconciliation/prepayment-payouts/${payoutId}/undo`,
      payload,
      config,
    );
  }

  getOrderPaymentTimeline(orderId) {
    return api.get(`/admin/staff/cash-reconciliation/orders/${orderId}/timeline`);
  }

  // ─── Invite Link ──────────────────────────────────────

  /**
   * Generate staff bot invite link
   * @param {Object|string} payloadOrRole - payload object or role string
   * @param {number|null} userId - user id when role string is used
   */
  generateInviteLink(payloadOrRole = 'delivery_driver', userId = null) {
    let payload;
    if (typeof payloadOrRole === 'object' && payloadOrRole !== null) {
      payload = { ...payloadOrRole };
    } else {
      payload = { role: payloadOrRole };
      if (userId) {
        payload.user_id = userId;
      }
    }
    return api.post('/admin/staff/invite-link', payload, STAFF_WRITE_CONFIG);
  }
}

const staffService = new StaffServiceClass();
export default staffService;
