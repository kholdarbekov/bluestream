import { monthLabel } from '../components/sales/pay/payFormat';
import { holdsStockRefusalText } from '../components/vanStock/refusalText';
import { apiErrorCode, apiErrorDetails } from './apiError';
import { roleNames } from './staffRoles';

// Why a person may not be given a staff role back (`return_refused`, business_app/services/staff_departure/former.py), and
// its English, the seeded `staff:return_refusal_<reason>` byte for byte.
const RETURN_REFUSAL_TEXT = new Map([
  ['admin_only', 'Only an admin can do this for this person.'],
  ['self', 'You cannot do this for yourself.'],
  ['not_former_staff', 'This person is not former staff. Refresh the page.'],
  ['account_banned', 'The account is banned. Unban it on the Users page first.'],
  ['pay_month_approved', 'They cannot be a sales agent again: pay is already approved for {{months}}.'],
]);

/** The text of a `STAFF_RETURN_REFUSED` reason, or null when there is none. `months` are the approved ones ("2026-11"). */
export const returnRefusalText = (t, reason, months = []) => (
  RETURN_REFUSAL_TEXT.has(reason)
    ? t(`staff:return_refusal_${reason}`, RETURN_REFUSAL_TEXT.get(reason), { months: months.map(monthLabel).join(', ') })
    : null
);

// The refusals about the account itself that the staff pages and the Users page word: the only active admin cannot be
// switched off, former staff come back only through Return to staff, a role leaves only through Remove from staff, and
// a role may be refused as Return would refuse it. Their requests name these beside `STAFF_HOLDS_STOCK_CODES` in
// `handledErrorCodes`, so api.js does not toast the backend's English sentence as well.
const ACCOUNT_TEXT = new Map([
  ['LAST_ADMIN', (t) => t('staff:error_last_admin', 'This is the only active admin. Make someone else an admin first.')],
  ['STAFF_FORMER', (t, details) => t('staff:error_staff_former', '{{name}} is former staff. Use Return to staff on the Former staff tab.', { name: details?.name })],
  ['STAFF_ROLE_NEEDS_REMOVAL', (t, details) => t('staff:error_role_needs_removal', 'A role cannot be taken away here ({{roles}}). Use Remove from staff.', { roles: roleNames(t, details?.roles ?? []) })],
  ['STAFF_RETURN_REFUSED', (t, details) => returnRefusalText(t, details?.reason, details?.months)],
]);
export const STAFF_ACCOUNT_CODES = [...ACCOUNT_TEXT.keys()];

// The text of a refused staff write the page words itself; null for any other failure, which the page explains as it
// always did.
export const staffRefusalText = (t, error) => (
  ACCOUNT_TEXT.get(apiErrorCode(error))?.(t, apiErrorDetails(error)) ?? holdsStockRefusalText(t, error)
);

// `REMOVAL_REFUSALS` (business_app/services/staff_departure/service.py): why the reader may not remove a person, and
// its English, the seeded `staff:remove_refusal_<code>` byte for byte.
const REMOVAL_REFUSAL_TEXT = new Map([
  ['not_staff', 'This person is not staff.'],
  ['self', 'You cannot remove yourself.'],
  ['last_admin', 'This is the only active admin.'],
  ['admin_only', 'Only an admin can remove this person.'],
]);

/** The text of a published `removal_refusal`, or null when there is none. */
export const removalRefusalText = (t, code) => (
  REMOVAL_REFUSAL_TEXT.has(code) ? t(`staff:remove_refusal_${code}`, REMOVAL_REFUSAL_TEXT.get(code)) : null
);

/**
 * Whether a row offers "Remove from staff" at all, by its published `removal_refusal`: not for somebody who is not
 * staff, nor for a row without the field. It works only when the value is null.
 */
export const offersRemoval = (refusal) => refusal !== undefined && refusal !== 'not_staff';

const busyText = (t) => t('staff:remove_busy', 'Their work is changing right now. Nothing was changed. Try again in a moment.');
const dayText = (t) => t('staff:remove_error_day', 'This day cannot be used. The month may already be approved. Choose another day.');

// The refusals of POST /admin/staff/users/<id>/departure, each with its words.
const DEPARTURE_TEXT = new Map([
  ['STAFF_DEPARTURE_REFUSED', (t, details) => removalRefusalText(t, details?.reason)],
  ['STAFF_DEPARTURE_BLOCKED', (t) => t('staff:remove_blocked', 'Something new is in their name. The list is updated.')],
  ['STAFF_DEPARTURE_BUSY', busyText],
  ['STAFF_DEPARTURE_OUTLETS_REQUIRED', (t) => t('staff:outlets_to_required', 'Choose an agent, or No agent')],
  ['SALES_PAY_DATE_INVALID', dayText],
  ['SALES_PAY_MONTH_LOCKED', dayText],
  ['SALES_AGENT_PROFILE_REQUIRED', (t) => t('staff:remove_error_agent', 'This agent cannot take the shops. Choose another one.')],
  ['SALES_PAY_SELF_DECISION', (t) => t('staff:remove_error_self_pay', 'This changes your own pay. Another manager or an admin must do it.')],
]);
export const STAFF_DEPARTURE_CODES = [...DEPARTURE_TEXT.keys()];

/** The text of a refused removal; null for any other failure, which api.js has already shown. */
export const departureRefusalText = (t, error) => (
  DEPARTURE_TEXT.get(apiErrorCode(error))?.(t, apiErrorDetails(error)) ?? null
);

// The refusals of POST /admin/staff/users/<id>/return, each with its words.
const RETURN_TEXT = new Map([
  ['STAFF_RETURN_REFUSED', ACCOUNT_TEXT.get('STAFF_RETURN_REFUSED')],
  ['STAFF_PHONE_REQUIRED', (t) => t('staff:return_phone_required', 'Add a phone number to the account first.')],
  ['STAFF_DEPARTURE_BUSY', busyText],
]);
export const STAFF_RETURN_CODES = [...RETURN_TEXT.keys()];

/** The text of a refused return; null for any other failure, which api.js has already shown. */
export const returnErrorText = (t, error) => (
  RETURN_TEXT.get(apiErrorCode(error))?.(t, apiErrorDetails(error)) ?? null
);
