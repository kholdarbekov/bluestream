import { useQuery } from '@tanstack/react-query';

import settingsService, { CLIENT_SETTINGS_QUERY_KEY } from '../services/settingsService';

/**
 * The settings the admin UI itself reads (spec 2026-12-13 §6: `GET /admin/settings/client`, the `client=True` defs),
 * fetched once per session. Until the answer arrives, when the request fails, or for a key the backend does not
 * publish, every value is the caller's fallback: today's constant (utils/constants.js), so the UI behaves as before.
 *
 *   const { get } = useClientSettings();
 *   const pageSize = get('ADMIN_DEFAULT_PAGE_SIZE', CLIENT_SETTING_FALLBACKS.ADMIN_DEFAULT_PAGE_SIZE);
 *
 * (The system group's own admin-panel values have named hooks: hooks/useAdminUiSettings.js.) `settled` turns true
 * once the request answered or failed for good; AdminLayout waits for it before rendering a page.
 */
export const useClientSettings = () => {
  const { data, isSuccess, isError } = useQuery({
    queryKey: CLIENT_SETTINGS_QUERY_KEY,
    queryFn: settingsService.client,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: 1,
    refetchOnWindowFocus: false,
  });
  const values = data && typeof data === 'object' && !Array.isArray(data) ? data : {};
  const get = (key, fallback) => {
    const value = Object.prototype.hasOwnProperty.call(values, key) ? values[key] : undefined; // eslint-disable-line security/detect-object-injection
    return value === undefined || value === null ? fallback : value;
  };
  return { values, get, loaded: isSuccess, settled: isSuccess || isError };
};

/** One client setting, or `fallback` (today's constant) until and unless the backend publishes it. */
export const useClientSetting = (key, fallback) => useClientSettings().get(key, fallback);

export default useClientSettings;
