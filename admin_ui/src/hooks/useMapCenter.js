import { useMemo } from 'react';

import { useClientSetting } from './useClientSettings';

// The fallback until GET /admin/settings/client answers (useClientSettings): equal to the settings' default
// (shared/constants.py TASHKENT_COORDINATES).
export const DEFAULT_MAP_CENTER = [41.2995, 69.2401];

/**
 * Where the admin maps open: the admin settings MAP_CENTER_LATITUDE / MAP_CENTER_LONGITUDE (Settings page, group
 * Delivery), the same centre the website's maps get from GET /addresses/geo-config. `[lat, lng]`, stable between
 * renders while the values do not change.
 */
const useMapCenter = () => {
  const latitude = useClientSetting('MAP_CENTER_LATITUDE', DEFAULT_MAP_CENTER[0]);
  const longitude = useClientSetting('MAP_CENTER_LONGITUDE', DEFAULT_MAP_CENTER[1]);
  return useMemo(() => [latitude, longitude], [latitude, longitude]);
};

export default useMapCenter;
