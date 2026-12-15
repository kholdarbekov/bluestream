import { describe, expect, it } from 'vitest';
import { DEFAULT_CHECKOUT_WINDOWS, buildSchedulePayload, windowPresets } from '../components/orders/deliverySchedule';

const PRESETS = windowPresets(DEFAULT_CHECKOUT_WINDOWS);

describe('buildSchedulePayload', () => {
  it('maps the Anytime preset to an open window', () => {
    expect(buildSchedulePayload({ preset: 'anytime', date: '2026-08-20' }, PRESETS))
      .toEqual({ delivery_date: '2026-08-20', delivery_window_start: null, delivery_window_end: null });
  });

  it('maps the Afternoon preset to 12:00-18:00', () => {
    expect(buildSchedulePayload({ preset: 'afternoon', date: '2026-08-20' }, PRESETS))
      .toEqual({ delivery_date: '2026-08-20', delivery_window_start: '12:00', delivery_window_end: '18:00' });
  });

  it('maps a custom deadline to an open start', () => {
    expect(buildSchedulePayload({ preset: 'custom', date: '2026-08-20', start: null, end: '10:00' }, PRESETS))
      .toEqual({ delivery_date: '2026-08-20', delivery_window_start: null, delivery_window_end: '10:00' });
  });

  it('maps a custom earliest time to an open end', () => {
    expect(buildSchedulePayload({ preset: 'custom', date: '2026-08-20', start: '19:00', end: null }, PRESETS))
      .toEqual({ delivery_date: '2026-08-20', delivery_window_start: '19:00', delivery_window_end: null });
  });

  it('omits the schedule entirely when no date is chosen', () => {
    expect(buildSchedulePayload({ preset: 'anytime', date: null }, PRESETS)).toEqual({});
  });

  it('maps a preset to the edges the CHECKOUT_WINDOWS setting publishes, not to a copy of its own', () => {
    const presets = windowPresets([
      { key: 'anytime', start: null, end: null },
      { key: 'afternoon', start: '13:00', end: '17:30' },
    ]);
    expect(buildSchedulePayload({ preset: 'afternoon', date: '2026-08-20' }, presets))
      .toEqual({ delivery_date: '2026-08-20', delivery_window_start: '13:00', delivery_window_end: '17:30' });
    // A preset the setting no longer lists sends the open window, never the old edges.
    expect(buildSchedulePayload({ preset: 'evening', date: '2026-08-20' }, presets))
      .toEqual({ delivery_date: '2026-08-20', delivery_window_start: null, delivery_window_end: null });
  });
});
