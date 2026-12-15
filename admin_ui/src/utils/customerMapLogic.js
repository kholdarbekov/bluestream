import { CLIENT_SETTING_FALLBACKS } from './constants';

// The fallback of the settings ADMIN_CUSTOMER_MAP_GREEN_DAYS / _RED_DAYS (useCustomerMapThresholds), which are the
// thresholds of every browser that has not saved its own on the map.
export const DEFAULT_THRESHOLDS = Object.freeze({
  t1: CLIENT_SETTING_FALLBACKS.ADMIN_CUSTOMER_MAP_GREEN_DAYS,
  t2: CLIENT_SETTING_FALLBACKS.ADMIN_CUSTOMER_MAP_RED_DAYS,
});
const STORAGE_KEY = 'customerMap.thresholds';
const NEVER_COLOR = '#9ca3af';

export function daysSince(lastOrderDate, now = new Date()) {
  if (!lastOrderDate) return null;
  const then = new Date(lastOrderDate).getTime();
  if (Number.isNaN(then)) return null;
  return Math.floor((now.getTime() - then) / 86400000);
}

export function colorForDays(days, t1, t2) {
  if (days === null || days === undefined) return NEVER_COLOR;
  let hue;
  if (days <= t1) hue = 120;
  else if (days >= t2) hue = 0;
  else hue = 120 * (1 - (days - t1) / (t2 - t1));
  return `hsl(${hue}, 70%, 45%)`;
}

/** This browser's saved thresholds, else `defaults` (the admin settings, DEFAULT_THRESHOLDS until they load). */
export function loadThresholds(defaults = DEFAULT_THRESHOLDS) {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return { ...defaults };
    const parsed = JSON.parse(raw);
    if (typeof parsed.t1 === 'number' && typeof parsed.t2 === 'number' && parsed.t1 < parsed.t2) {
      return { t1: parsed.t1, t2: parsed.t2 };
    }
  } catch { /* fall through to default */ }
  return { ...defaults };
}

export function saveThresholds({ t1, t2 }) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify({ t1, t2 }));
}

export function applyFilters(pins, filters = {}, now = new Date()) {
  const { idleMinDays = 0, bottleOnly = false, debtOnly = false, type = 'all' } = filters;
  return pins.filter((p) => {
    if (bottleOnly && !(Number(p.bottleBalance) > 0)) return false;
    if (debtOnly && !p.hasDebt) return false;
    if (type && type !== 'all' && p.userType !== type) return false;
    if (idleMinDays > 0) {
      const d = daysSince(p.lastOrderDate, now);
      if (d === null || d < idleMinDays) return false;
    }
    return true;
  });
}
