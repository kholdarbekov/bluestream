import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import dayjs from 'dayjs';

// Exposes the props the wiring tests need to observe: the `geometry` map the
// page built, a way to simulate picking a driver (which is normally done by
// clicking a driver marker inside OperationsMap itself — out of scope for
// this mock, so it's exposed as a plain button), and a way to simulate
// clicking an unassigned order marker via `onSelectStop`.
vi.mock('../components/OperationsMap', () => ({
  default: ({ geometry, onSelectDriver, onSelectStop }) => (
    <div data-testid="ops-map">
      <div data-testid="ops-map-geometry">{JSON.stringify(geometry)}</div>
      <button type="button" data-testid="ops-map-select-driver" onClick={() => onSelectDriver(5)}>
        select driver 5
      </button>
      <button
        type="button"
        data-testid="ops-map-select-stop"
        disabled={typeof onSelectStop !== 'function'}
        onClick={() => onSelectStop({ delivery_id: 33 })}
      >
        select stop 33
      </button>
    </div>
  ),
}));

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));
// Interpolates `{{name}}` from the options argument, as i18next does (Vitest does not init i18n, and react-i18next's
// not-ready `t` returns the default uninterpolated). Same pattern as PlaceGroupPanel.test.jsx; one stable `t`.
vi.mock('react-i18next', () => {
  const t = (key, fallback, options) => (typeof fallback === 'string' ? fallback : key)
    .replace(/{{(\w+)}}/g, (match, name) => (options && name in options ? options[name] : match));
  return { useTranslation: () => ({ t }) };
});

const SNAPSHOT = {
  data: {
    date: '2026-08-06',
    orders: [],
    unmapped: [{ order_id: 4, order_number: 'A-9', customer_name: 'Zed', address_label: '', reason: 'no_coordinates' }],
    pool: [{
      delivery_id: 33, order_id: 44, order_number: 'A-3', customer_name: 'Cid', customer_phone: '',
      address_label: 'z', lat: 41.32, lng: 69.22, total_amount: 20000, is_cod: true, is_overdue: false,
      delivery_window: { start: null, end: null, kind: 'anytime', label: 'anytime' },
    }],
    drivers: [{ driver_id: 5, full_name: 'Ali', lat: 41.3, lng: 69.2, location_status: 'fresh', active_count: 2, phone: '' }],
    routes: [{
      route_id: 1,
      driver_id: 5,
      driver_name: 'Ali',
      manual_override: false,
      total_distance_km: 18.2,
      estimated_duration_minutes: 62,
      geometry_key: 'line-1',
      stops: [
        { delivery_id: 11, position: 0, order_number: 'A-1', customer_name: 'Ann', address_label: 'x', pinned: false, lat: 41.3, lng: 69.2, delivery_status: 'assigned' },
        { delivery_id: 22, position: 1, order_number: 'A-2', customer_name: 'Bob', address_label: 'y', pinned: false, lat: 41.31, lng: 69.21, delivery_status: 'assigned' },
      ],
    }],
  },
};

vi.mock('../services/adminService', () => {
  const explicit = {
    getDispatchSnapshot: vi.fn(),
    getDispatchRouteGeometry: vi.fn().mockResolvedValue({ data: { geometry: null, approximate: false } }),
    setDispatchStops: vi.fn().mockResolvedValue({ data: {} }),
    reoptimizeDispatchRoute: vi.fn().mockResolvedValue({ data: {} }),
    assignDispatchStop: vi.fn().mockResolvedValue({ data: {} }),
    unassignDispatchStop: vi.fn().mockResolvedValue({ data: {} }),
  };
  return { default: new Proxy(explicit, { get: (t, p) => (p in t ? t[p] : vi.fn().mockResolvedValue({ data: {} })) }) };
});

import adminService from '../services/adminService';
import toast from 'react-hot-toast';
import Dispatch from './Dispatch';

// The board's date picker defaults to today, and the geometry endpoint now
// takes the same `date` the snapshot does — the polyline layer and the panels
// above it have to describe the same day.
const today = () => dayjs().format('YYYY-MM-DD');

const renderPage = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><Dispatch /></MemoryRouter>
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  adminService.getDispatchSnapshot.mockResolvedValue(SNAPSHOT);
});

describe('Dispatch page', () => {
  it('renders the map and the driver panel', async () => {
    renderPage();
    expect(await screen.findByTestId('ops-map')).toBeInTheDocument();
    expect(await screen.findByTestId('stop-row-11')).toBeInTheDocument();
  });

  // `drivers[]` holds active drivers only, so the name comes with the route.
  it('names the driver of a route who is not in the drivers list', async () => {
    adminService.getDispatchSnapshot.mockResolvedValueOnce({
      data: {
        ...SNAPSHOT.data,
        drivers: [],
        routes: [{ ...SNAPSHOT.data.routes[0], driver_id: 41, driver_name: 'Bobur Karimov' }],
      },
    });
    renderPage();

    expect(await screen.findByText('Bobur Karimov')).toBeInTheDocument();
    expect(screen.queryByText('#41')).not.toBeInTheDocument();
  });

  it('surfaces the ungeocoded-order count instead of hiding it', async () => {
    renderPage();
    expect(await screen.findByTestId('unmapped-count')).toHaveTextContent('1');
  });

  // Regression for bug #5: the unmapped card used to hardcode "no
  // coordinates" for every row, which was false for orders that were simply
  // unscheduled. `DispatchService` now emits a `reason` per row
  // (`not_scheduled` / `no_coordinates`) and the panel must show which one
  // actually applies, not a single blanket claim.
  it('shows the per-row reason instead of a single hardcoded "no coordinates" claim', async () => {
    adminService.getDispatchSnapshot.mockResolvedValueOnce({
      data: {
        ...SNAPSHOT.data,
        unmapped: [
          { order_id: 4, order_number: 'A-9', customer_name: 'Zed', address_label: '', reason: 'no_coordinates' },
          { order_id: 8, order_number: 'A-11', customer_name: 'Wex', address_label: '', reason: 'not_scheduled' },
        ],
      },
    });
    renderPage();

    await waitFor(() => expect(screen.getByTestId('unmapped-reason-4')).toHaveTextContent('No coordinates'));
    expect(screen.getByTestId('unmapped-reason-8')).toHaveTextContent('Not scheduled');
  });

  // Zone refusal (owner 2026-12-14): the backend's `delivery_zone_hold` on an unmapped row (an order with no map pin
  // is outside the zone too) draws the same red tag as the map pin and the Orders page; a row without it gets none.
  it('tags a zone-held unmapped order Outside delivery zone, and only that one', async () => {
    adminService.getDispatchSnapshot.mockResolvedValueOnce({
      data: {
        ...SNAPSHOT.data,
        unmapped: [
          { order_id: 4, order_number: 'A-9', customer_name: 'Zed', address_label: '', reason: 'no_coordinates', delivery_zone_hold: true },
          { order_id: 8, order_number: 'A-11', customer_name: 'Wex', address_label: '', reason: 'not_scheduled', delivery_zone_hold: false },
        ],
      },
    });
    renderPage();

    await waitFor(() => expect(screen.getByTestId('zone-hold-4')).toHaveTextContent('Outside delivery zone'));
    expect(screen.queryByTestId('zone-hold-8')).not.toBeInTheDocument();
  });

  // A reason that is neither of the two the backend currently emits must not
  // be relabelled as one of them with false confidence — that mislabelling
  // IS bug #5 (a row shown under a heading that doesn't describe it). Proves
  // the match is an explicit two-way check with a neutral fallback, not a
  // ternary that defaults anything unrecognised to "Not scheduled".
  it('shows a neutral fallback for a reason the frontend does not recognise', async () => {
    adminService.getDispatchSnapshot.mockResolvedValueOnce({
      data: {
        ...SNAPSHOT.data,
        unmapped: [
          { order_id: 9, order_number: 'A-12', customer_name: 'Yui', address_label: '', reason: 'some_future_reason' },
        ],
      },
    });
    renderPage();

    await waitFor(() => expect(screen.getByTestId('unmapped-reason-9')).toHaveTextContent('Unknown reason'));
  });

  it('saving a reorder sends the draft order and the server set as the guard', async () => {
    renderPage();
    fireEvent.click(await screen.findByTestId('stop-down-11'));
    fireEvent.click(screen.getByTestId('route-save'));

    await waitFor(() => expect(adminService.setDispatchStops).toHaveBeenCalledTimes(1));
    expect(adminService.setDispatchStops).toHaveBeenCalledWith(5, {
      ordered_delivery_ids: [22, 11],
      pinned: {},
      expected_delivery_ids: [11, 22],
    });
  });

  it('pinning a stop is included in the saved payload', async () => {
    renderPage();
    fireEvent.click(await screen.findByTestId('stop-pin-22'));
    fireEvent.click(screen.getByTestId('route-save'));

    await waitFor(() => expect(adminService.setDispatchStops).toHaveBeenCalledTimes(1));
    expect(adminService.setDispatchStops.mock.calls[0][1].pinned).toEqual({ 22: 1 });
  });

  it('does not save until the admin presses Save', async () => {
    renderPage();
    fireEvent.click(await screen.findByTestId('stop-down-11'));
    expect(adminService.setDispatchStops).not.toHaveBeenCalled();
  });

  // A driver with live work but no route row yet: nothing to save onto, so
  // nothing to draft either; the board keeps refreshing.
  it('starts no draft for a driver with no route yet', async () => {
    adminService.getDispatchSnapshot.mockResolvedValue({
      data: { ...SNAPSHOT.data, routes: [{ ...SNAPSHOT.data.routes[0], route_id: null }] },
    });
    renderPage();
    const down = await screen.findByTestId('stop-down-11');
    expect(down).toBeDisabled();
    fireEvent.click(down);
    expect(screen.getByTestId('route-save')).toBeDisabled();
    expect(screen.getByRole('button', { name: /discard/i })).toBeDisabled();
  });

  it('pooling a stop calls unassign immediately with the delivery id', async () => {
    renderPage();
    fireEvent.click(await screen.findByTestId('stop-pool-22'));
    fireEvent.click(await screen.findByText('OK'));

    await waitFor(() => expect(adminService.unassignDispatchStop).toHaveBeenCalledWith(22, { reason: null }));
  });

  it('a 409 surfaces the conflict notice', async () => {
    adminService.setDispatchStops.mockRejectedValueOnce({
      response: { status: 409, data: { error_code: 'DISPATCH_ROUTE_STALE', data: { current_delivery_ids: [22] } } },
    });
    renderPage();
    fireEvent.click(await screen.findByTestId('stop-down-11'));
    fireEvent.click(screen.getByTestId('route-save'));

    expect(await screen.findByTestId('route-conflict')).toBeInTheDocument();
  });
});

describe('Dispatch page legs while a reorder is unsaved (route-engine audit B17)', () => {
  // What the snapshot publishes: each leg names the stop it arrives at and the one it leaves (null = the start).
  const MEASURED = {
    data: {
      ...SNAPSHOT.data,
      routes: [{
        ...SNAPSHOT.data.routes[0],
        legs: [
          { delivery_id: 11, from_delivery_id: null, distance_km: 4.2, duration_minutes: 11 },
          { delivery_id: 22, from_delivery_id: 11, distance_km: 1.8, duration_minutes: 5 },
        ],
      }],
    },
  };

  it('shows the measured legs and no saved-order mark before any edit', async () => {
    adminService.getDispatchSnapshot.mockResolvedValue(MEASURED);
    renderPage();

    expect(await screen.findByTestId('stop-leg-11')).toHaveTextContent('4.2 km');
    expect(screen.getByTestId('stop-leg-22')).toHaveTextContent('1.8 km');
    expect(screen.queryByTestId('route-metrics-saved')).not.toBeInTheDocument();
  });

  it('a reordered draft asks to save to measure the hops it changed, and marks the header as the saved order', async () => {
    adminService.getDispatchSnapshot.mockResolvedValue(MEASURED);
    renderPage();
    fireEvent.click(await screen.findByTestId('stop-down-11'));

    // Draft [22, 11]: neither stop is reached the way it was measured.
    expect(screen.queryByTestId('stop-leg-11')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stop-leg-22')).not.toBeInTheDocument();
    expect(screen.getByTestId('stop-leg-unmeasured-11')).toHaveTextContent('save to measure');
    expect(screen.getByTestId('stop-leg-unmeasured-22')).toHaveTextContent('save to measure');
    expect(screen.getByTestId('route-metrics-saved')).toHaveTextContent('saved order');
  });

  it('discarding the draft brings the measured legs back', async () => {
    adminService.getDispatchSnapshot.mockResolvedValue(MEASURED);
    renderPage();
    fireEvent.click(await screen.findByTestId('stop-down-11'));
    fireEvent.click(screen.getByText('Discard'));

    expect(await screen.findByTestId('stop-leg-11')).toHaveTextContent('4.2 km');
    expect(screen.queryByTestId('stop-leg-unmeasured-22')).not.toBeInTheDocument();
    expect(screen.queryByTestId('route-metrics-saved')).not.toBeInTheDocument();
  });
});

describe('Dispatch page planned arrivals (D13)', () => {
  // What the snapshot publishes (eta_plan/published.py decides it): per stop an aware UTC instant and its plan
  // day, per route the plan's finish and when the plan was made. The board shows them at +05:00.
  const route = SNAPSHOT.data.routes[0];
  const third = {
    delivery_id: 55, position: 2, order_number: 'A-5', customer_name: 'Dan', address_label: 'w', pinned: false,
    lat: 41.33, lng: 69.23, delivery_status: 'assigned',
  };
  const PLANNED = {
    data: {
      ...SNAPSHOT.data,
      routes: [{
        ...route,
        planned_finish_at: '2026-12-13T09:10:00+00:00',
        planned_at: '2026-12-13T08:05:00+00:00',
        stops: [
          { ...route.stops[0], planned_arrival_at: '2026-12-13T08:30:00+00:00', planned_arrival_day: 'today' },
          { ...route.stops[1], planned_arrival_at: '2026-12-13T08:45:00+00:00', planned_arrival_day: 'today' },
          { ...third, planned_arrival_at: null, planned_arrival_day: 'tomorrow' },
        ],
      }],
    },
  };

  it('shows each planned time, the rolled stop, and the finish', async () => {
    adminService.getDispatchSnapshot.mockResolvedValue(PLANNED);
    renderPage();

    expect(await screen.findByTestId('stop-arrival-11')).toHaveTextContent('~13:30');
    expect(screen.getByTestId('stop-arrival-22')).toHaveTextContent('~13:45');
    expect(screen.getByTestId('stop-arrival-tomorrow-55')).toHaveTextContent('tomorrow');
    expect(screen.getByTestId('route-finish')).toHaveTextContent('finish ~14:10');
  });

  it('a reorder hides the times from the moved position on, and the finish', async () => {
    adminService.getDispatchSnapshot.mockResolvedValue(PLANNED);
    renderPage();
    fireEvent.click(await screen.findByTestId('stop-down-22'));

    // Draft [11, 55, 22]: nothing in front of 11 moved.
    expect(screen.getByTestId('stop-arrival-11')).toHaveTextContent('~13:30');
    expect(screen.queryByTestId('stop-arrival-22')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stop-arrival-tomorrow-55')).not.toBeInTheDocument();
    expect(screen.queryByTestId('route-finish')).not.toBeInTheDocument();
  });

  it('pinning a stop keeps every time and the finish', async () => {
    adminService.getDispatchSnapshot.mockResolvedValue(PLANNED);
    renderPage();
    fireEvent.click(await screen.findByTestId('stop-pin-22'));

    expect(screen.getByTestId('route-save')).not.toBeDisabled();
    expect(screen.getByTestId('stop-arrival-22')).toHaveTextContent('~13:45');
    expect(screen.getByTestId('stop-arrival-tomorrow-55')).toBeInTheDocument();
    expect(screen.getByTestId('route-finish')).toHaveTextContent('finish ~14:10');
  });

  it('discarding the draft brings the times and the finish back', async () => {
    adminService.getDispatchSnapshot.mockResolvedValue(PLANNED);
    renderPage();
    fireEvent.click(await screen.findByTestId('stop-down-11'));
    expect(screen.queryByTestId('stop-arrival-11')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('Discard'));

    expect(await screen.findByTestId('stop-arrival-11')).toHaveTextContent('~13:30');
    expect(screen.getByTestId('stop-arrival-22')).toHaveTextContent('~13:45');
    expect(screen.getByTestId('stop-arrival-tomorrow-55')).toBeInTheDocument();
    expect(screen.getByTestId('route-finish')).toHaveTextContent('finish ~14:10');
  });

  it('a snapshot with nothing planned (another day, or no plan) shows no time and no finish', async () => {
    adminService.getDispatchSnapshot.mockResolvedValue({
      data: {
        ...SNAPSHOT.data,
        routes: [{
          ...route,
          planned_finish_at: null,
          planned_at: null,
          stops: route.stops.map((stop) => ({ ...stop, planned_arrival_at: null, planned_arrival_day: null })),
        }],
      },
    });
    renderPage();
    await screen.findByTestId('stop-row-11');
    expect(screen.queryByTestId('stop-arrival-11')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stop-arrival-22')).not.toBeInTheDocument();
    expect(screen.queryByTestId('route-finish')).not.toBeInTheDocument();
  });
});

describe('Dispatch page pool panel', () => {
  it('renders the pool panel with the unassigned stop', async () => {
    renderPage();
    expect(await screen.findByTestId('pool-panel')).toBeInTheDocument();
    expect(await screen.findByTestId('pool-row-33')).toBeInTheDocument();
  });

  it('assigning a pool stop calls assignDispatchStop with exactly the delivery id and driver id', async () => {
    renderPage();
    fireEvent.click(await screen.findByTestId('pool-assign-33'));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Ali' }));

    await waitFor(() => expect(adminService.assignDispatchStop).toHaveBeenCalledWith(33, { driver_id: 5 }));
  });

  it("a rejected pool assignment surfaces the server's message, not a generic failure", async () => {
    adminService.assignDispatchStop.mockRejectedValueOnce({
      response: { data: { message: 'This driver is COD-blocked' } },
    });
    renderPage();
    fireEvent.click(await screen.findByTestId('pool-assign-33'));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Ali' }));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('This driver is COD-blocked'));
  });

  // OperationsMap already renders unassigned order markers and already
  // accepts `onSelectStop` — it was simply never passed one. Proving the
  // page passes a real callback (not just any truthy value) that lands on
  // the matching pool row is the meaningful assertion here; a prop-existence
  // check alone could pass against a no-op.
  it('passes a working onSelectStop to the map that selects the matching pool row', async () => {
    renderPage();
    await screen.findByTestId('pool-row-33');
    expect(screen.getByTestId('ops-map-select-stop')).not.toBeDisabled();

    fireEvent.click(screen.getByTestId('ops-map-select-stop'));
    expect(screen.getByTestId('pool-row-33')).toHaveAttribute('data-selected', 'true');
  });
});

describe('Dispatch page route geometry (fetched for every visible route)', () => {
  // The bug: geometry fetching was gated on `selectedDriverId != null`, and
  // nothing selects a driver by default, so every route always rendered the
  // dashed straight-leg fallback. The fix fetches geometry for every route in
  // the snapshot's `routes`, independent of selection — proven here by NOT
  // selecting a driver at all.
  it('fetches geometry for a rendered route without any driver being selected', async () => {
    renderPage();
    await screen.findByTestId('stop-row-11');

    await waitFor(() => expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledWith(5, { date: today() }));
  });

  it('fetches geometry for every route when more than one is visible, not just one', async () => {
    adminService.getDispatchSnapshot.mockResolvedValueOnce({
      data: {
        ...SNAPSHOT.data,
        routes: [
          ...SNAPSHOT.data.routes,
          {
            route_id: 2,
            driver_id: 6,
            driver_name: 'Vali',
            manual_override: false,
            total_distance_km: 5.4,
            estimated_duration_minutes: 21,
            stops: [
              {
                delivery_id: 77, position: 0, order_number: 'A-7', customer_name: 'Gia',
                address_label: 'g', pinned: false, lat: 41.33, lng: 69.23, delivery_status: 'assigned',
              },
            ],
          },
        ],
      },
    });
    renderPage();
    await screen.findByTestId('stop-row-77');

    await waitFor(() => expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledWith(5, { date: today() }));
    await waitFor(() => expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledWith(6, { date: today() }));
  });

  it('feeds the fetched geometry to OperationsMap keyed by driver id', async () => {
    renderPage();
    await screen.findByTestId('stop-row-11');

    await waitFor(() => expect(screen.getByTestId('ops-map-geometry')).toHaveTextContent(
      JSON.stringify({ 5: { geometry: null, approximate: false } }),
    ));
  });

  it('re-fetches every visible route geometry after a successful save', async () => {
    renderPage();
    await waitFor(() => expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledTimes(1));

    fireEvent.click(await screen.findByTestId('stop-down-11'));
    fireEvent.click(screen.getByTestId('route-save'));

    await waitFor(() => expect(adminService.setDispatchStops).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledTimes(2));
  });
});

describe('Dispatch page redraws a road the engine could not draw (route-engine audit B23)', () => {
  // `clearAllMocks` keeps implementations: put the shared default back for the tests after these.
  afterEach(() => {
    adminService.getDispatchRouteGeometry.mockResolvedValue({ data: { geometry: null, approximate: false } });
  });

  it('asks again when the endpoint names a retry, and stops once the road is drawn', async () => {
    // Real responses say 60 s; a fraction of a second keeps the test off fake timers.
    adminService.getDispatchRouteGeometry
      .mockResolvedValueOnce({ data: { geometry: null, approximate: true, retry_after_seconds: 0.05 } })
      .mockResolvedValue({ data: { geometry: [[41.3, 69.2], [41.31, 69.21]], approximate: false, retry_after_seconds: null } });
    renderPage();

    await waitFor(() => expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledTimes(2));
    await new Promise((resolve) => { setTimeout(resolve, 200); });
    expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledTimes(2);
  });

  it('a drawn road is never polled: only a new geometry_key asks again', async () => {
    adminService.getDispatchRouteGeometry.mockResolvedValue({
      data: { geometry: [[41.3, 69.2], [41.31, 69.21]], approximate: false, retry_after_seconds: null },
    });
    renderPage();

    await waitFor(() => expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => { setTimeout(resolve, 200); });
    expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledTimes(1);
  });
});

describe('Dispatch page route geometry follows the geometry_key the snapshot publishes', () => {
  // The polyline is the first thing an admin reads the city from, and it was
  // the last thing to notice a change made elsewhere: a reassignment from the
  // Delivery page, a bulk action, a driver claiming in the staff bot, a second
  // admin's browser, or the driver simply moving on (route audit 2026-12-12,
  // §2D: the line kept starting where he had been). The backend publishes one
  // identity of the line, `geometry_key` (`DispatchService.geometry_key`: the
  // route's start on a ~150 m grid and its stops in order), and the page keys
  // the query on it; it never decides for itself what "the same line" is.
  //
  // `setQueryData` here IS the 30-second snapshot poll landing — the same
  // cache write react-query performs when the interval refetch returns
  // changed data, without depending on timer faking inside jsdom.
  const renderPageWithClient = () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter><Dispatch /></MemoryRouter>
      </QueryClientProvider>,
    );
    return qc;
  };

  const poll = (qc, route) => {
    const [snapshotQuery] = qc.getQueryCache().findAll({ queryKey: ['dispatchSnapshot'] });
    qc.setQueryData(snapshotQuery.queryKey, {
      data: { ...SNAPSHOT.data, routes: [{ ...SNAPSHOT.data.routes[0], ...route }] },
    });
  };

  const loaded = async () => {
    const qc = renderPageWithClient();
    await screen.findByTestId('stop-row-22');
    await waitFor(() => expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledTimes(1));
    return qc;
  };

  it('re-fetches geometry when a poll drops a stop from the route, with no local mutation', async () => {
    const qc = await loaded();
    poll(qc, { stops: [SNAPSHOT.data.routes[0].stops[0]], geometry_key: 'line-2' });

    await waitFor(() => expect(screen.queryByTestId('stop-row-22')).toBeNull());
    await waitFor(() => expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledTimes(2));
  });

  it('re-fetches geometry when the driver moved on: a new start, a new key, the new legs', async () => {
    // The route was re-measured from where he now is (150 m or more away):
    // the backend gave the line a new key, so the line is asked for again
    // from the new start, and the per-stop legs follow the same measurement.
    const qc = await loaded();
    poll(qc, {
      start_lat: 41.305,
      start_lng: 69.27,
      geometry_key: 'line-2',
      legs: [{ delivery_id: 11, from_delivery_id: null, distance_km: 0.7, duration_minutes: 3 }],
    });

    await waitFor(() => expect(screen.getByTestId('stop-leg-11')).toHaveTextContent('0.7 km'));
    await waitFor(() => expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledTimes(2));
  });

  it('does not re-fetch geometry while the key stands, but still shows the new legs', async () => {
    // GPS jitter at a status tap moves the start a few metres: same grid cell,
    // same key, the cached line stands; the legs still come fresh from the
    // snapshot.
    const qc = await loaded();
    poll(qc, {
      start_lat: 41.3001,
      start_lng: 69.2001,
      legs: [{ delivery_id: 11, from_delivery_id: null, distance_km: 0.7, duration_minutes: 3 }],
    });

    await waitFor(() => expect(screen.getByTestId('stop-leg-11')).toHaveTextContent('0.7 km'));
    await new Promise((resolve) => { setTimeout(resolve, 100); });
    expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledTimes(1);
  });

  it('does not re-fetch geometry when a poll changes nothing', async () => {
    // The counterweight: the board polls every 30 seconds; an unchanged route
    // must reuse the cached line.
    const qc = await loaded();
    poll(qc, { stops: [...SNAPSHOT.data.routes[0].stops] });

    await waitFor(() => expect(screen.getByTestId('stop-row-22')).toBeInTheDocument());
    await new Promise((resolve) => { setTimeout(resolve, 100); });
    expect(adminService.getDispatchRouteGeometry).toHaveBeenCalledTimes(1);
  });
});
