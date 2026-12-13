import {
  render, screen, within, fireEvent,
} from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import DriverRoutePanel from './DriverRoutePanel';

// Interpolates `{{name}}` from the options argument, as i18next does (Vitest does not init i18n, and react-i18next's
// not-ready `t` returns the default uninterpolated). Same pattern as PlaceGroupPanel.test.jsx; one stable `t`.
vi.mock('react-i18next', () => {
  const t = (key, fallback, options) => (typeof fallback === 'string' ? fallback : key)
    .replace(/{{(\w+)}}/g, (match, name) => (options && name in options ? options[name] : match));
  return { useTranslation: () => ({ t }) };
});

/**
 * What a stop card has to tell a dispatcher without opening the order:
 * which order it is, whose it is, where it goes, what's in it, and how far
 * the driver has to travel to reach it.
 *
 * The leg tests carry most of the weight here, because a distance shown
 * against the wrong stop is worse than no distance at all — and the API
 * deliberately publishes the stop each leg arrives at rather than letting
 * the UI zip two arrays and hope they line up.
 */

const STOPS = [
  {
    delivery_id: 11, position: 0, order_number: 'A-1', customer_name: 'Ann',
    address_label: 'Chilonzor', pinned: false, delivery_status: 'assigned', lat: 41.30, lng: 69.20,
    items: [{ product_id: 1, product_name: 'Pure Water 19L', quantity: 2, is_reward: false }],
    items_total_count: 1, items_hidden_count: 0,
  },
  {
    delivery_id: 22, position: 1, order_number: 'A-2', customer_name: 'Bob',
    address_label: 'Yunusobod', pinned: false, delivery_status: 'assigned', lat: 41.31, lng: 69.21,
    items: [
      { product_id: 1, product_name: 'Pure Water 19L', quantity: 1, is_reward: false },
      { product_id: 2, product_name: 'Cup', quantity: 3, is_reward: false },
    ],
    items_total_count: 5, items_hidden_count: 3,
  },
];

const baseProps = {
  route: {
    route_id: 3, driver_id: 5, manual_override: false, total_distance_km: 18.2, estimated_duration_minutes: 62,
    // The saved order, as the snapshot publishes it; `stops` below is what the panel shows (a draft or the same).
    stops: STOPS,
  },
  drivers: [{ driver_id: 5, full_name: 'Ali' }, { driver_id: 6, full_name: 'Bek' }],
  stops: STOPS,
  pinned: {},
  dirty: false,
  saving: false,
  onReorder: vi.fn(),
  onTogglePin: vi.fn(),
  onMove: vi.fn(),
  onPool: vi.fn(),
  onSave: vi.fn(),
  onDiscard: vi.fn(),
  onReoptimize: vi.fn(),
};

describe('DriverRoutePanel stop card content', () => {
  it('shows the order number and customer name on the stop', () => {
    render(<DriverRoutePanel {...baseProps} />);
    const row = screen.getByTestId('stop-row-11');
    expect(within(row).getByText(/A-1/)).toBeInTheDocument();
    expect(within(row).getByText(/Ann/)).toBeInTheDocument();
  });

  it('shows the order items with their quantities', () => {
    render(<DriverRoutePanel {...baseProps} />);
    expect(screen.getByTestId('stop-items-11')).toHaveTextContent('Pure Water 19L ×2');
  });

  it('says how many item lines it is not showing', () => {
    render(<DriverRoutePanel {...baseProps} />);
    expect(screen.getByTestId('stop-items-22')).toHaveTextContent('+3');
  });

  it('renders no items line for an order with no items', () => {
    const stops = [{ ...STOPS[0], items: [], items_total_count: 0, items_hidden_count: 0 }];
    render(<DriverRoutePanel {...baseProps} stops={stops} />);
    expect(screen.queryByTestId('stop-items-11')).not.toBeInTheDocument();
  });

  it('survives a stop payload that predates the items field', () => {
    // Cached/older responses carry no `items` key at all. A card that assumed
    // an array here would crash the whole dispatch board rather than lose one
    // line of detail.
    const stops = [{ delivery_id: 11, position: 0, order_number: 'A-1', customer_name: 'Ann', address_label: 'X' }];
    render(<DriverRoutePanel {...baseProps} stops={stops} />);
    expect(screen.getByTestId('stop-row-11')).toBeInTheDocument();
    expect(screen.queryByTestId('stop-items-11')).not.toBeInTheDocument();
  });
});

describe('DriverRoutePanel inter-stop legs', () => {
  // The shape the snapshot publishes (`routes[].legs`): each leg names the stop it arrives at and the one it
  // leaves (null = the route's start).
  const legs = [
    { delivery_id: 11, from_delivery_id: null, distance_km: 4.2, duration_minutes: 11 },
    { delivery_id: 22, from_delivery_id: 11, distance_km: 1.8, duration_minutes: 5 },
  ];

  it('shows the travel distance and time to each stop', () => {
    render(<DriverRoutePanel {...baseProps} legs={legs} />);
    expect(screen.getByTestId('stop-leg-11')).toHaveTextContent('4.2 km');
    expect(screen.getByTestId('stop-leg-11')).toHaveTextContent('11 min');
    expect(screen.getByTestId('stop-leg-22')).toHaveTextContent('1.8 km');
  });

  it('attributes each leg by the stop it names, not by position', () => {
    // A stop without coordinates is never measured, so the leg list can be
    // shorter than the stop list and the named stop is the ONLY correct
    // pairing. Here the second leg belongs to stop 22 even though stop 22 is
    // third in a list that includes an unmeasured stop.
    const stops = [
      STOPS[0],
      {
        ...STOPS[0], delivery_id: 99, order_number: 'A-9', customer_name: 'Ungeocoded', position: 1, lat: null, lng: null,
      },
      { ...STOPS[1], position: 2 },
    ];
    render(<DriverRoutePanel {...baseProps} stops={stops} legs={legs} />);

    expect(screen.getByTestId('stop-leg-22')).toHaveTextContent('1.8 km');
    expect(screen.queryByTestId('stop-leg-99')).not.toBeInTheDocument();
  });

  it('shows nothing when the route has no measured legs', () => {
    // Suppression, not estimation: a straight-line guess rendered in the same
    // place as a measured figure is indistinguishable from one.
    render(<DriverRoutePanel {...baseProps} legs={null} />);
    expect(screen.queryByTestId('stop-leg-11')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stop-leg-22')).not.toBeInTheDocument();
  });

  it('shows nothing when legs were never supplied', () => {
    render(<DriverRoutePanel {...baseProps} />);
    expect(screen.queryByTestId('stop-leg-11')).not.toBeInTheDocument();
  });

  it('shows nothing for a stop whose leg was not measured', () => {
    render(<DriverRoutePanel {...baseProps} legs={[legs[1]]} />);
    expect(screen.queryByTestId('stop-leg-11')).not.toBeInTheDocument();
    expect(screen.getByTestId('stop-leg-22')).toHaveTextContent('1.8 km');
  });

  it('qualifies the legs of a stale route the same way as its header', () => {
    render(<DriverRoutePanel {...baseProps} route={{ ...baseProps.route, metrics_stale: true }} legs={legs} />);
    expect(screen.getByTestId('stop-leg-11')).toHaveTextContent('≈4.2 km');
  });

  it('qualifies a straight-line estimate on the header and on every leg', () => {
    render(<DriverRoutePanel {...baseProps} route={{ ...baseProps.route, metrics_approximate: true }} legs={legs} />);
    expect(screen.getByTestId('route-metrics-approximate')).toHaveTextContent('≈18.2 km');
    expect(screen.getByTestId('route-metrics-approximate')).toHaveTextContent('≈62 min');
    expect(screen.getByTestId('stop-leg-11')).toHaveTextContent('≈4.2 km');
    expect(screen.getByTestId('stop-leg-22')).toHaveTextContent('≈1.8 km');
  });
});

describe('DriverRoutePanel legs against a draft order', () => {
  const THIRD = {
    ...STOPS[1], delivery_id: 33, order_number: 'A-3', customer_name: 'Cid', position: 2, lat: 41.32, lng: 69.22,
  };
  const saved = { ...baseProps.route, stops: [STOPS[0], STOPS[1], THIRD] };
  const legs = [
    { delivery_id: 11, from_delivery_id: null, distance_km: 4.2, duration_minutes: 11 },
    { delivery_id: 22, from_delivery_id: 11, distance_km: 1.8, duration_minutes: 5 },
    { delivery_id: 33, from_delivery_id: 22, distance_km: 2.5, duration_minutes: 7 },
  ];

  it('keeps the legs a draft did not change and asks to save for the ones it did', () => {
    // Saved [11, 22, 33] -> draft [11, 33, 22].
    render(<DriverRoutePanel {...baseProps} route={saved} dirty stops={[STOPS[0], THIRD, STOPS[1]]} legs={legs} />);

    expect(screen.getByTestId('stop-leg-11')).toHaveTextContent('4.2 km');
    expect(screen.getByTestId('stop-leg-unmeasured-33')).toHaveTextContent('save to measure');
    expect(screen.getByTestId('stop-leg-unmeasured-22')).toHaveTextContent('save to measure');
    expect(screen.queryByTestId('stop-leg-33')).not.toBeInTheDocument();
  });

  it('a stop never measured gets no save prompt: saving would not measure it either', () => {
    const ungeocoded = { ...STOPS[0], delivery_id: 99, order_number: 'A-9', position: 1, lat: null, lng: null };
    render(<DriverRoutePanel {...baseProps} dirty stops={[STOPS[0], ungeocoded, STOPS[1]]} legs={legs.slice(0, 2)} />);

    expect(screen.queryByTestId('stop-leg-unmeasured-99')).not.toBeInTheDocument();
    // 22 is still reached from 11: the unmeasured stop between them was skipped by the measurement too.
    expect(screen.getByTestId('stop-leg-22')).toHaveTextContent('1.8 km');
  });

  it('without a draft, a hop the backend has not re-measured yet shows nothing rather than a save prompt', () => {
    render(<DriverRoutePanel {...baseProps} stops={[STOPS[1], STOPS[0]]} legs={legs.slice(0, 2)} />);

    expect(screen.queryByTestId('stop-leg-22')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stop-leg-unmeasured-22')).not.toBeInTheDocument();
    expect(screen.queryByTestId('route-metrics-saved')).not.toBeInTheDocument();
  });

  it('a leg from before both ends were published shows only while there is no draft', () => {
    const legacy = [{ delivery_id: 11, distance_km: 4.2, duration_minutes: 11 }];
    const { rerender } = render(<DriverRoutePanel {...baseProps} legs={legacy} />);
    expect(screen.getByTestId('stop-leg-11')).toHaveTextContent('4.2 km');

    rerender(<DriverRoutePanel {...baseProps} dirty legs={legacy} />);
    expect(screen.queryByTestId('stop-leg-11')).not.toBeInTheDocument();
    expect(screen.getByTestId('stop-leg-unmeasured-11')).toBeInTheDocument();
  });

  it('marks the header figures as the saved order only while a draft changes the order', () => {
    const { rerender } = render(<DriverRoutePanel {...baseProps} legs={legs} />);
    expect(screen.queryByTestId('route-metrics-saved')).not.toBeInTheDocument();

    rerender(<DriverRoutePanel {...baseProps} dirty stops={[STOPS[1], STOPS[0]]} legs={legs} />);
    expect(screen.getByTestId('route-metrics-saved')).toHaveTextContent('saved order');
  });

  it('a pins-only draft leaves the figures unmarked: a pin changes no figure', () => {
    render(<DriverRoutePanel {...baseProps} dirty pinned={{ 22: 1 }} legs={legs} />);
    expect(screen.queryByTestId('route-metrics-saved')).not.toBeInTheDocument();
    expect(screen.getByTestId('stop-leg-22')).toHaveTextContent('1.8 km');
  });

  it('a stop that joined after the last measurement still counts as the stop before', () => {
    // Saved [11, 22] measured; 33 joined since (geocoded, no leg yet). Draft puts 33 in front of 22.
    const joined = { ...baseProps.route, stops: [STOPS[0], STOPS[1], THIRD] };
    render(
      <DriverRoutePanel {...baseProps} route={joined} dirty stops={[STOPS[0], THIRD, STOPS[1]]} legs={legs.slice(0, 2)} />,
    );

    expect(screen.queryByTestId('stop-leg-22')).not.toBeInTheDocument();
    expect(screen.getByTestId('stop-leg-unmeasured-22')).toHaveTextContent('save to measure');
  });

  it('a draft on a route with no figures yet has nothing to mark', () => {
    const route = { ...baseProps.route, total_distance_km: null, estimated_duration_minutes: null };
    render(<DriverRoutePanel {...baseProps} route={route} dirty stops={[STOPS[1], STOPS[0]]} />);
    expect(screen.queryByTestId('route-metrics-saved')).not.toBeInTheDocument();
  });
});

describe('DriverRoutePanel planned arrival (D13)', () => {
  // What the snapshot publishes per stop (eta_plan/published.py decides it): an aware UTC instant, and the plan
  // day it falls on. The panel only formats it, at the display offset (+05:00).
  const THIRD = {
    ...STOPS[1], delivery_id: 33, order_number: 'A-3', customer_name: 'Cid', position: 2, lat: 41.32, lng: 69.22,
  };
  const planned = (stop, at, day) => ({ ...stop, planned_arrival_at: at, planned_arrival_day: day });
  const A = planned(STOPS[0], '2026-12-13T08:30:00+00:00', 'today');
  const B = planned(STOPS[1], '2026-12-13T08:45:00+00:00', 'today');
  const C = planned(THIRD, '2026-12-13T09:10:00+00:00', 'today');
  const route = {
    ...baseProps.route,
    stops: [A, B, C],
    planned_finish_at: '2026-12-13T09:10:00+00:00',
    planned_at: '2026-12-13T08:05:00+00:00',
  };
  const props = { ...baseProps, route, stops: [A, B, C] };

  it('shows the planned time at the display offset, on the main line before the order number', () => {
    render(<DriverRoutePanel {...props} />);
    expect(screen.getByTestId('stop-arrival-11')).toHaveTextContent('~13:30');
    expect(screen.getByTestId('stop-arrival-22')).toHaveTextContent('~13:45');
    expect(screen.getByTestId('stop-arrival-33')).toHaveTextContent('~14:10');
    const mainLine = screen.getByTestId('stop-arrival-11').parentElement;
    expect(mainLine.textContent.indexOf('~13:30')).toBeLessThan(mainLine.textContent.indexOf('A-1'));
  });

  it('a stop the plan rolled to the next work day shows "tomorrow" and no time', () => {
    const rolled = planned(STOPS[1], null, 'tomorrow');
    render(<DriverRoutePanel {...props} route={{ ...route, stops: [A, rolled] }} stops={[A, rolled]} />);
    expect(screen.getByTestId('stop-arrival-tomorrow-22')).toHaveTextContent('tomorrow');
    expect(screen.queryByTestId('stop-arrival-22')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stop-arrival-later-22')).not.toBeInTheDocument();
  });

  it('a stop rolled two or more days shows "later" and no time', () => {
    const rolled = planned(STOPS[1], null, 'later');
    render(<DriverRoutePanel {...props} route={{ ...route, stops: [A, rolled] }} stops={[A, rolled]} />);
    expect(screen.getByTestId('stop-arrival-later-22')).toHaveTextContent('later');
    expect(screen.queryByTestId('stop-arrival-22')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stop-arrival-tomorrow-22')).not.toBeInTheDocument();
  });

  it('a stop with nothing published shows neither a time nor a tag', () => {
    const none = planned(STOPS[1], null, null);
    render(<DriverRoutePanel {...props} route={{ ...route, stops: [A, none] }} stops={[A, none]} />);
    expect(screen.queryByTestId('stop-arrival-22')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stop-arrival-tomorrow-22')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stop-arrival-later-22')).not.toBeInTheDocument();
  });

  it('a stop from a payload that predates the fields shows nothing', () => {
    render(<DriverRoutePanel {...baseProps} />);
    expect(screen.queryByTestId('stop-arrival-11')).not.toBeInTheDocument();
    expect(screen.queryByTestId('route-finish')).not.toBeInTheDocument();
  });

  it('a reordered draft keeps the time only for the stops in front of the first move', () => {
    // Saved [11, 22, 33] -> draft [11, 33, 22].
    render(<DriverRoutePanel {...props} dirty stops={[A, C, B]} />);
    expect(screen.getByTestId('stop-arrival-11')).toHaveTextContent('~13:30');
    expect(screen.queryByTestId('stop-arrival-33')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stop-arrival-22')).not.toBeInTheDocument();
  });

  it('a reordered draft hides a rolled tag past the first move too', () => {
    const rolled = planned(THIRD, null, 'tomorrow');
    const saved = { ...route, stops: [A, B, rolled] };
    render(<DriverRoutePanel {...props} route={saved} dirty stops={[B, A, rolled]} />);
    expect(screen.queryByTestId('stop-arrival-tomorrow-33')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stop-arrival-22')).not.toBeInTheDocument();
  });

  it('a pins-only draft keeps every time and the finish', () => {
    render(<DriverRoutePanel {...props} dirty pinned={{ 22: 1 }} />);
    expect(screen.getByTestId('stop-arrival-11')).toHaveTextContent('~13:30');
    expect(screen.getByTestId('stop-arrival-22')).toHaveTextContent('~13:45');
    expect(screen.getByTestId('stop-arrival-33')).toHaveTextContent('~14:10');
    expect(screen.getByTestId('route-finish')).toHaveTextContent('finish ~14:10');
  });

  it('shows the finish in the header and hides it while a draft changes the order', () => {
    const { rerender } = render(<DriverRoutePanel {...props} />);
    expect(screen.getByTestId('route-finish')).toHaveTextContent('finish ~14:10');

    rerender(<DriverRoutePanel {...props} dirty stops={[A, C, B]} />);
    expect(screen.queryByTestId('route-finish')).not.toBeInTheDocument();
  });

  it('shows no finish when the backend publishes none', () => {
    render(<DriverRoutePanel {...props} route={{ ...route, planned_finish_at: null }} />);
    expect(screen.queryByTestId('route-finish')).not.toBeInTheDocument();
  });

  it('the finish is its own element, outside the measured figures', () => {
    render(<DriverRoutePanel {...props} route={{ ...route, metrics_stale: true }} />);
    expect(screen.getByTestId('route-metrics-stale')).not.toHaveTextContent('finish');
    expect(screen.getByTestId('route-metrics-stale')).toHaveTextContent('≈18.2 km');
  });

  it.each([['metrics_stale'], ['metrics_approximate']])(
    'a %s route puts no "≈" on the planned time or the finish',
    (flag) => {
      render(<DriverRoutePanel {...props} route={{ ...route, [flag]: true }} />);
      expect(screen.getByTestId('stop-arrival-11')).toHaveTextContent(/^~13:30$/);
      expect(screen.getByTestId('route-finish')).toHaveTextContent(/^finish ~14:10$/);
    },
  );

  it("labels the time as the plan's estimate, naming when the plan was made", async () => {
    render(<DriverRoutePanel {...props} />);
    fireEvent.mouseEnter(screen.getByTestId('stop-arrival-11'));
    expect(await screen.findByText(
      'Estimate from the delivery plan (updated 13:05), not a road measurement',
    )).toBeInTheDocument();
  });

  it("explains a rolled stop's tag", async () => {
    const rolled = planned(STOPS[1], null, 'tomorrow');
    render(<DriverRoutePanel {...props} route={{ ...route, stops: [A, rolled] }} stops={[A, rolled]} />);
    fireEvent.mouseEnter(screen.getByTestId('stop-arrival-tomorrow-22'));
    expect(await screen.findByText(
      "The delivery plan moves this stop to a later work day: it does not fit in today's shift",
    )).toBeInTheDocument();
  });

  it('the time never appears on the measured leg line', () => {
    const legs = [{ delivery_id: 11, from_delivery_id: null, distance_km: 4.2, duration_minutes: 11 }];
    render(<DriverRoutePanel {...props} legs={legs} />);
    expect(screen.getByTestId('stop-leg-11')).not.toHaveTextContent('13:30');
  });
});
