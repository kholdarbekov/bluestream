import { useClientSetting } from './useClientSettings';
import { CLIENT_SETTING_FALLBACKS } from '../utils/constants';

/**
 * The admin UI's own settings (Settings › System › Admin panel; the `_admin_panel` defs of
 * shared/settings/defs/system.py), each falling back to CLIENT_SETTING_FALLBACKS (utils/constants.js) until
 * `GET /admin/settings/client` answers or when it fails. AdminLayout holds its pages back until that answer, so a
 * page's `useState(...)` starts from the saved value.
 */
export const useAdminUiSetting = (key) => useClientSetting(key, CLIENT_SETTING_FALLBACKS[key]); // eslint-disable-line security/detect-object-injection

/** How many rows an admin list shows per page when it opens (ADMIN_DEFAULT_PAGE_SIZE). */
export const usePageSize = () => useAdminUiSetting('ADMIN_DEFAULT_PAGE_SIZE');

/** A `*_POLL_SECONDS` / `*_REFRESH_SECONDS` setting in milliseconds, as react-query's `refetchInterval` takes it. */
export const usePollInterval = (key) => useAdminUiSetting(key) * 1000;

/** The customer map's colour thresholds `{t1, t2}` in days (ADMIN_CUSTOMER_MAP_GREEN_DAYS / _RED_DAYS). */
export const useCustomerMapThresholds = () => {
  const t1 = useAdminUiSetting('ADMIN_CUSTOMER_MAP_GREEN_DAYS');
  const t2 = useAdminUiSetting('ADMIN_CUSTOMER_MAP_RED_DAYS');
  return { t1, t2 };
};
