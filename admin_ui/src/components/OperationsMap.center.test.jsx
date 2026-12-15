/**
 * Where the admin maps open: the admin settings MAP_CENTER_LATITUDE / MAP_CENTER_LONGITUDE (Settings page, group
 * Delivery), published on GET /admin/settings/client. Until that answers, or when it fails, the map opens at the
 * settings' default (today's Tashkent centre); a centre that arrives after the map opened moves the view there.
 */
import React from 'react';
import axios, { AxiosError } from 'axios';
import { render, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const opened = [];
const setView = vi.fn();

vi.mock('react-leaflet', async () => {
  const ReactModule = await import('react');
  return {
    MapContainer: ({ children, center }) => {
      opened.push(center);
      return ReactModule.createElement('div', { 'data-testid': 'map' }, children);
    },
    TileLayer: () => null,
    CircleMarker: () => null,
    Marker: () => null,
    Polyline: () => null,
    Popup: () => null,
    useMap: () => ({ setView, getZoom: () => 11 }),
  };
});
vi.mock('./HeatLayer', () => ({ default: () => null }));
vi.mock('react-hot-toast', () => ({ __esModule: true, default: { error: vi.fn(), success: vi.fn() } }));

let api;
let OperationsMap;

beforeAll(async () => {
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { csrf_token: 'test-csrf' } });
  api = (await import('../services/api')).default;
  OperationsMap = (await import('./OperationsMap')).default;
});

beforeEach(() => {
  opened.length = 0;
  setView.mockClear();
});

const renderMap = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <OperationsMap />
  </QueryClientProvider>,
);

it('opens at the default centre, then moves to the centre the admin saved', async () => {
  const calls = [];
  api.defaults.adapter = async (config) => {
    calls.push(`${config.method} ${config.url}`);
    return {
      data: { success: true, data: { MAP_CENTER_LATITUDE: 40.7821, MAP_CENTER_LONGITUDE: 72.3442 } },
      status: 200, headers: {}, config,
    };
  };
  renderMap();

  expect(opened[0]).toEqual([41.2995, 69.2401]);
  await waitFor(() => expect(setView).toHaveBeenCalledWith([40.7821, 72.3442], 11));
  expect(setView).toHaveBeenCalledTimes(1);
  expect(calls).toEqual(['get /admin/settings/client']);
});

it('stays at the default centre when the settings request fails', async () => {
  api.defaults.adapter = (config) => Promise.reject(
    new AxiosError('Request failed with status code 500', AxiosError.ERR_BAD_RESPONSE, config, null, {
      status: 500, statusText: '', data: { message: 'boom' }, headers: {}, config,
    }),
  );
  renderMap();

  await new Promise((resolve) => { setTimeout(resolve, 50); });
  expect(opened.every((center) => center[0] === 41.2995 && center[1] === 69.2401)).toBe(true);
  expect(setView).not.toHaveBeenCalled();
});
