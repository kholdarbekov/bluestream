import { holdsStockRefusalText } from '../components/vanStock/refusalText';
import { apiErrorCode } from './apiError';

// The refusals about the account itself that the staff pages and the Users page word: the only active admin cannot be
// switched off (`check_leaves_an_active_admin`, 409). Their requests name these beside `STAFF_HOLDS_STOCK_CODES` in
// `handledErrorCodes`, so api.js does not toast the backend's English sentence as well.
export const STAFF_ACCOUNT_CODES = ['LAST_ADMIN'];

// The text of a refused staff write the page words itself; null for any other failure, which the page explains as it
// always did.
export const staffRefusalText = (t, error) => (
  apiErrorCode(error) === 'LAST_ADMIN'
    ? t('staff:error_last_admin', 'This is the only active admin. Make someone else an admin first.')
    : holdsStockRefusalText(t, error)
);
