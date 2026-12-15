/**
 * The admin UI's client settings (spec 2026-12-13 §6): one GET of `/admin/settings/client` per session; every value
 * falls back to the caller's constant until, unless, or for a key the backend does not publish.
 */
import React from 'react';
import axios, { AxiosError } from 'axios';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-hot-toast', () => ({ __esModule: true, default: { error: vi.fn(), success: vi.fn() } }));

let api;
let useClientSetting;

beforeAll(async () => {
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { csrf_token: 'test-csrf' } });
  api = (await import('../services/api')).default;
  ({ useClientSetting } = await import('./useClientSettings'));
});

const Probe = ({ name, fallback }) => <div data-testid={name}>{String(useClientSetting(name, fallback))}</div>;

const renderProbes = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <Probe name="ADMIN_POLL_INTERVAL_MS" fallback={30000} />
    <Probe name="ADMIN_PAGE_SIZE" fallback={20} />
    <Probe name="NOT_PUBLISHED" fallback="kept" />
  </QueryClientProvider>,
);

it('reads the published values once and keeps the fallback for the rest', async () => {
  const calls = [];
  let release;
  const answered = new Promise((resolve) => { release = resolve; });
  api.defaults.adapter = async (config) => {
    calls.push(`${config.method} ${config.url}`);
    await answered;
    return { data: { success: true, data: { ADMIN_POLL_INTERVAL_MS: 15000, ADMIN_PAGE_SIZE: null } }, status: 200, headers: {}, config };
  };
  renderProbes();

  // Before the answer: today's constants.
  expect(screen.getByTestId('ADMIN_POLL_INTERVAL_MS')).toHaveTextContent('30000');
  release();

  await waitFor(() => expect(screen.getByTestId('ADMIN_POLL_INTERVAL_MS')).toHaveTextContent('15000'));
  expect(screen.getByTestId('ADMIN_PAGE_SIZE')).toHaveTextContent('20');
  expect(screen.getByTestId('NOT_PUBLISHED')).toHaveTextContent('kept');
  expect(calls).toEqual(['get /admin/settings/client']);
});

it('keeps every fallback when the request fails', async () => {
  api.defaults.adapter = (config) => Promise.reject(
    new AxiosError('Request failed with status code 500', AxiosError.ERR_BAD_RESPONSE, config, null, {
      status: 500, statusText: '', data: { message: 'boom' }, headers: {}, config,
    }),
  );
  renderProbes();

  await new Promise((resolve) => { setTimeout(resolve, 50); });
  expect(screen.getByTestId('ADMIN_POLL_INTERVAL_MS')).toHaveTextContent('30000');
  expect(screen.getByTestId('ADMIN_PAGE_SIZE')).toHaveTextContent('20');
});
