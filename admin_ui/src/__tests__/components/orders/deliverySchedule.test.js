import { describe, expect, it } from 'vitest';

import {
  DEFAULT_CHECKOUT_WINDOWS,
  buildSchedulePayload,
  formatDeliveryWindowLabel,
  presetFromWindow,
  windowPresets,
} from '../../../components/orders/deliverySchedule';

// The fallback list (equal to the CHECKOUT_WINDOWS setting's default) as the form's presets.
const WINDOW_PRESETS = windowPresets(DEFAULT_CHECKOUT_WINDOWS);

// i18next's `{{token}}` interpolation over the positional English fallback — the shape every
// call in deliverySchedule.js uses.
const t = (key, fallback, options = {}) =>
  fallback.replace(/\{\{(\w+)\}\}/g, (_, token) => String(options[token]));

describe('presetFromWindow', () => {
  it('opens an order with no window on Anytime', () => {
    expect(presetFromWindow(null, WINDOW_PRESETS)).toEqual({ preset: 'anytime', start: null, end: null });
    expect(presetFromWindow({ start: null, end: null, kind: 'anytime', label: 'anytime' }, WINDOW_PRESETS))
      .toEqual({ preset: 'anytime', start: null, end: null });
  });

  it('recognises every preset the form offers from its stored edges', () => {
    for (const [preset, edges] of WINDOW_PRESETS) {
      expect(presetFromWindow({ ...edges, kind: 'between', label: 'x' }, WINDOW_PRESETS))
        .toEqual({ preset, start: edges.start, end: edges.end });
    }
  });

  it('opens any other stored window as Custom, with its own edges', () => {
    expect(presetFromWindow({ start: '10:30', end: null, kind: 'after', label: 'after 10:30' }, WINDOW_PRESETS))
      .toEqual({ preset: 'custom', start: '10:30', end: null });
    expect(presetFromWindow({ start: '09:00', end: '13:00', kind: 'between', label: '09:00-13:00' }, WINDOW_PRESETS))
      .toEqual({ preset: 'custom', start: '09:00', end: '13:00' });
  });

  it('round-trips through buildSchedulePayload, so an untouched form re-sends the stored window', () => {
    // The Reschedule modal's "nothing changed" gate (Task 16) compares exactly this.
    const stored = [
      { start: null, end: null },
      { start: '12:00', end: '18:00' },
      { start: null, end: '10:00' },
      { start: '19:00', end: null },
      { start: '08:15', end: '09:45' },
    ];
    for (const edges of stored) {
      const { preset, start, end } = presetFromWindow(edges, WINDOW_PRESETS);
      expect(buildSchedulePayload({ preset, date: '2026-09-25', start, end }, WINDOW_PRESETS)).toEqual({
        delivery_date: '2026-09-25',
        delivery_window_start: edges.start,
        delivery_window_end: edges.end,
      });
    }
  });
});

describe('windowPresets', () => {
  it('equals the backend default of CHECKOUT_WINDOWS (shared/settings/defs/orders.py) until the setting answers', () => {
    expect([...WINDOW_PRESETS]).toEqual([
      ['anytime', { start: null, end: null }],
      ['morning', { start: '09:00', end: '12:00' }],
      ['afternoon', { start: '12:00', end: '18:00' }],
      ['evening', { start: '18:00', end: '21:00' }],
    ]);
  });

  it('recognises a stored window by the edges the setting publishes now', () => {
    const presets = windowPresets([
      { key: 'anytime', start: null, end: null },
      { key: 'morning', start: '08:00', end: '11:00' },
    ]);
    expect(presetFromWindow({ start: '08:00', end: '11:00', kind: 'between', label: 'x' }, presets))
      .toEqual({ preset: 'morning', start: '08:00', end: '11:00' });
    expect(presetFromWindow({ start: '09:00', end: '12:00', kind: 'between', label: 'x' }, presets))
      .toEqual({ preset: 'custom', start: '09:00', end: '12:00' });
  });
});

describe('formatDeliveryWindowLabel', () => {
  it('builds the label from the published kind, never from the English `label`', () => {
    const shape = (kind, start, end) => ({ kind, start, end, label: 'ENGLISH-ONLY' });
    expect(formatDeliveryWindowLabel(shape('between', '12:00', '18:00'), t)).toBe('12:00–18:00');
    expect(formatDeliveryWindowLabel(shape('until', null, '10:00'), t)).toBe('Before 10:00');
    expect(formatDeliveryWindowLabel(shape('after', '19:00', null), t)).toBe('After 19:00');
    expect(formatDeliveryWindowLabel(shape('anytime', null, null), t)).toBe('Anytime');
    expect(formatDeliveryWindowLabel(null, t)).toBeNull();
  });
});
