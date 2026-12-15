/**
 * Delivery-schedule helpers shared by Create Order and the Reschedule modal.
 *
 * Moved out of pages/Orders.js when the Reschedule modal became their second caller. The backend
 * owns what a schedule MEANS (business_app/utils/delivery_window.py); these only fill the two
 * window fields it stores and render the `kind` it publishes.
 */
import { useMemo } from 'react';

import { useClientSetting } from '../../hooks/useClientSettings';

// The window presets are the admin setting CHECKOUT_WINDOWS (Settings page, group Orders), the same list the
// website checkout offers: `[{ key, start, end }]`, validated on save. This literal is only the fallback until
// GET /admin/settings/client answers (useClientSettings), equal to the setting's default.
export const DEFAULT_CHECKOUT_WINDOWS = [
  { key: 'anytime', start: null, end: null },
  { key: 'morning', start: '09:00', end: '12:00' },
  { key: 'afternoon', start: '12:00', end: '18:00' },
  { key: 'evening', start: '18:00', end: '21:00' },
];

// A Map, not a plain object, because the lookup key below comes from form
// state: `presets[preset]` is a prototype-pollution sink (a `preset` of
// `__proto__` or `constructor` returns something that is not a preset), which
// is what security/detect-object-injection flags. Map.get() only ever returns
// own entries, so this is a real fix rather than a silenced rule.
export const windowPresets = (windows) => new Map(
  (Array.isArray(windows) ? windows : DEFAULT_CHECKOUT_WINDOWS).map(({ key, start, end }) => [
    key,
    { start: start ?? null, end: end ?? null },
  ]),
);

// The presets the Settings page publishes, in its order (one Map per published list).
export const useWindowPresets = () => {
  const windows = useClientSetting('CHECKOUT_WINDOWS', DEFAULT_CHECKOUT_WINDOWS);
  return useMemo(() => windowPresets(windows), [windows]);
};

const ANYTIME = { start: null, end: null };

// The admin UI never decides what a window MEANS — it only fills the two fields
// the backend stores. `kind` and the human label come back from the API.
// `presets` is `useWindowPresets()`: the caller's current list, never a copy of it.
export function buildSchedulePayload({ preset, date, start = null, end = null }, presets) {
  if (!date) return {};
  const window = preset === 'custom' ? { start, end } : presets.get(preset) || ANYTIME;
  return {
    delivery_date: date,
    delivery_window_start: window.start,
    delivery_window_end: window.end,
  };
}

// The reverse of buildSchedulePayload, for a form that opens on a stored schedule: the preset
// whose edges are the stored ones, else Custom carrying them. This matches edges against the
// form's own presets; it does not classify the window — that is the backend's `kind`, which
// formatDeliveryWindowLabel reads.
export const presetFromWindow = (deliveryWindow, presets) => {
  const start = deliveryWindow?.start ?? null;
  const end = deliveryWindow?.end ?? null;
  for (const [preset, edges] of presets) {
    if (edges.start === start && edges.end === end) return { preset, start, end };
  }
  return { preset: 'custom', start, end };
};

// business_app/utils/delivery_window.py publishes `kind` as the machine-readable
// shape and `label` as an English-only log/fallback string. Rendering `label`
// to an operator is how English leaks into a Russian/Uzbek UI, so this builds
// the display string from `kind` + `start`/`end` and lets i18n own the wording.
// Branch on `kind`, never render `label`, never re-derive the shape from
// `start`/`end` (the backend is the one place that names the four shapes).
export const formatDeliveryWindowLabel = (deliveryWindow, t) => {
  if (!deliveryWindow) return null;
  const { kind, start, end } = deliveryWindow;
  switch (kind) {
    case 'between':
      return t('ui.orders.window_between', '{{start}}–{{end}}', { start, end });
    case 'until':
      return t('ui.orders.window_until', 'Before {{end}}', { end });
    case 'after':
      return t('ui.orders.window_after', 'After {{start}}', { start });
    case 'anytime':
    default:
      return t('ui.orders.window_anytime', 'Anytime');
  }
};
