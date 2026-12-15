// The Settings page's website values (system > Website) reach the SHIPPED page scripts through base.html's page data
// (`settings`, rendered by business_app/frontend/routes.py website_settings(); tests/integration/
// test_system_website_and_outbound_settings.py pins that render over HTTP). _page-data.js, base.js and the page
// script run in jsdom; only `fetch` and the page's timers are replaced.
import fs from 'node:fs';
import path from 'node:path';
import { JSDOM } from 'jsdom';

const REPO = path.resolve(process.cwd(), '..');
// Repo files named in this test (never user input).
// eslint-disable-next-line security/detect-non-literal-fs-filename
const read = (file) => fs.readFileSync(path.join(REPO, file), 'utf8');
const WEBSITE_SETTINGS = JSON.parse(read('tests/fixtures/website_settings.json'));
const BASE = ['_page-data.js', 'base.js'].map((name) => read(`business_app/static/js/pages/${name}`));
const ORDERS = read('business_app/static/js/pages/orders.js');
const PENDING = read('business_app/static/js/pages/payment-pending.js');

// A page whose base data carries `settings`, its fetch answering `answer(url)` and recording the URLs, its timers
// held for the test to run by hand (`timers`: [{fn, ms}]).
function boot({ settings, body = '', island = {}, scripts, answer }) {
  const base = { api_base_url: '/api/v1', current_user: null, is_authenticated: false, login_url: '/login', settings, i18n: {} };
  const dom = new JSDOM(
    `<!doctype html><html lang="en"><body>` +
    `<script type="application/json" id="base-page-data">${JSON.stringify(base)}</script>` +
    `${body}<script type="application/json" id="page-data">${JSON.stringify(island)}</script></body></html>`,
    { url: 'http://localhost/my-orders', runScripts: 'outside-only', pretendToBeVisual: true },
  );
  const { window } = dom;
  const urls = [];
  const timers = [];
  window.fetch = async (url) => {
    urls.push(String(url));
    return { ok: true, status: 200, json: async () => answer(String(url)) };
  };
  window.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
  window.OrderActions = { render() {}, navigate() {}, isBusy: () => false };
  BASE.concat(scripts).forEach((source) => window.eval(source));
  if (window.document.readyState !== 'loading') window.document.dispatchEvent(new window.Event('DOMContentLoaded'));
  return { window, urls, timers };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 20));

test('the fixture is the shipped defaults the page data carries with no saved values', () => {
  expect(WEBSITE_SETTINGS.WEB_ORDERS_PAGE_SIZE).toBe(10);
  expect(WEBSITE_SETTINGS.WEB_PAYMENT_PENDING_POLL_SECONDS).toBe(6);
});

test.each([[WEBSITE_SETTINGS.WEB_ORDERS_PAGE_SIZE], [25]])('My orders asks for WEB_ORDERS_PAGE_SIZE (%i) rows per page', async (size) => {
  const page = boot({
    settings: { ...WEBSITE_SETTINGS, WEB_ORDERS_PAGE_SIZE: size },
    body: '<ul id="ordersList"></ul><div id="loadingOrders"></div>',
    island: { i18n: {} },
    scripts: [ORDERS],
    answer: () => ({ success: true, data: { orders: [], pagination: { pages: 0, page: 1, total: 0 } } }),
  });
  await flush();
  const list = page.urls.find((url) => url.includes('/orders?'));
  expect(list).toBeTruthy();
  expect(new URL(list, 'http://localhost').searchParams.get('per_page')).toBe(String(size));
});

test('the payment waiting page polls every WEB_PAYMENT_PENDING_POLL_SECONDS, WEB_PAYMENT_PENDING_POLL_ATTEMPTS times', async () => {
  const page = boot({
    settings: { ...WEBSITE_SETTINGS, WEB_PAYMENT_PENDING_POLL_SECONDS: 2, WEB_PAYMENT_PENDING_POLL_ATTEMPTS: 3 },
    body: '<div id="pending-live"></div><div id="pending-timeout" hidden></div>',
    island: { payment_id: 9, i18n: {} },
    scripts: [PENDING],
    answer: () => ({ success: true, data: { payment: { status: 'pending' } } }),
  });
  await flush();
  // The first look waits 3 s (not a setting); each later one the saved interval.
  const delays = [];
  for (let run = 0; run < 10 && page.timers.length; run += 1) {
    const { fn, ms } = page.timers.shift();
    delays.push(ms);
    fn();
    await flush();
  }
  expect(delays).toEqual([3000, 2000, 2000]);
  expect(page.urls.filter((url) => url.includes('/payments/9/status'))).toHaveLength(3);
  expect(page.window.document.getElementById('pending-timeout').hidden).toBe(false);
});
