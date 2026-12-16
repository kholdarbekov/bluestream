// The subscription pages and the delivery zone (zone refusal, owner 2026-12-14; plan
// docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §3 web rows, Batch E).
//
// Both pages read `GET /api/v1/auth/addresses`, whose rows carry the backend's answer `in_delivery_zone`
// (UserAddress.to_dict()); an address it refuses is a disabled tile with the zone line and is never chosen. Nothing here
// re-derives the zone from coordinates: the rows below are the recorded `/auth/addresses` answer
// (tests/fixtures/web_subscription_management/write_address_move.json) with one row's published answer set to false,
// as the API answers for a legacy pin outside the polygon.
// - the home page's builder (static/js/subscription-constructor.js) on the template's own builder markup, as
//   homeBuilderUi.test.js runs it, with the island the page renders in ru;
// - /my-subscriptions (static/js/pages/my-subscriptions.js) over the server's shell, as mySubscriptions.test.js runs
//   it, Address editor open.
// The zone line's words are the island's (`address_outside_zone` / `address.outside_zone`, seeded by
// scripts/seed_backend_translations.py); when a fixture predates the key, the seeded English is put in its place.
import fs from 'node:fs';
import path from 'node:path';
import { JSDOM } from 'jsdom';

import { siteHelpers } from '../../testing/siteHelpers';

const REPO = path.resolve(process.cwd(), '..');
// Repo files named in this test (never user input).
// eslint-disable-next-line security/detect-non-literal-fs-filename
const read = (file) => fs.readFileSync(path.join(REPO, file), 'utf8');

const settle = async (window, rounds = 30) => {
  for (let i = 0; i < rounds; i += 1) {
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
};

// The recorded `/auth/addresses` answer: 1 (main, "1 Test St, Tashkent") and 2 ("Office"), both in the zone.
const RECORDED = JSON.parse(read('tests/fixtures/web_subscription_management/write_address_move.json'))
  .exchanges.find((e) => e.path.endsWith('/auth/addresses')).response;
const addressesAnswer = (refusedIds) => ({
  ...RECORDED,
  data: {
    addresses: RECORDED.data.addresses.map((a) => ({ ...a, in_delivery_zone: !refusedIds.includes(a.id) })),
  },
});

// ------------------------------------------------------------------ the home page's builder

const BUILDER_SOURCE = read('business_app/static/js/subscription-constructor.js');
const TEMPLATE = read('business_app/templates/frontend/index.html');
const BUILDER_FIXTURE = JSON.parse(read('tests/fixtures/web_subscription_builder_island.json')).ru;
const BUILDER_ISLAND = {
  ...BUILDER_FIXTURE,
  i18n: { address_outside_zone: 'Вне зоны доставки', ...BUILDER_FIXTURE.i18n },
};

// The builder card as the template ships it: each `{{ 'key'|t }}` prints the key's last part, `{% %}` tags go.
const CARD = (() => {
  const start = TEMPLATE.indexOf('<div class="constructor-container sc-card">');
  const end = TEMPLATE.indexOf('<div class="more-btn sc-more">');
  return TEMPLATE.slice(start, end)
    .replace(/\{\{\s*'([\w.]+)'\s*\|\s*t(?:\([^)]*\)|)\s*\}\}/g, (m, key) => key.split('.').pop())
    .replace(/\{\{[^}]*\}\}/g, '1')
    .replace(/\{%-?[^%]*-?%\}/g, '');
})();

const builderPage = async () => {
  const dom = new JSDOM(
    `<!doctype html><html lang="ru"><body><section id="subscription-constructor"><div class="ae-container">${CARD}`
    + '</div></section></body></html>',
    { url: 'http://localhost/', runScripts: 'outside-only' },
  );
  const { window } = dom;
  const asked = [];
  window.AE = siteHelpers();
  window.CURRENT_USER = { id: 7 };
  window.API_BASE_URL = '/api/v1';
  window.getPageData = (id) => (id === 'subscription-constructor-data' ? BUILDER_ISLAND : null);
  window.showNotification = () => {};
  window.apiRequest = async (url) => {
    asked.push(url);
    if (url === '/auth/addresses') return { ok: true, json: async () => addressesAnswer([2]) };
    return { ok: true, json: async () => ({ time_slots: [] }) };
  };
  await new Promise((resolve) => {
    if (window.document.readyState === 'loading') window.document.addEventListener('DOMContentLoaded', resolve);
    else resolve();
  });
  window.eval(`${BUILDER_SOURCE}\n;window.SubscriptionConstructor = SubscriptionConstructor;`);
  const builder = Object.create(window.SubscriptionConstructor.prototype);
  Object.assign(builder, {
    currentStep: 3, totalSteps: 5, selectedProducts: new Map(), selectedFrequency: null, selectedWeekday: null,
    selectedDayOfMonth: null, selectedTimeSlot: null, selectedAddress: null, selectedPaymentMethod: null,
    subscriptionName: '', preview: null, products: [], timeSlots: [], addresses: [], paymentMethods: [],
    isAuthenticated: true, stateKey: 'k',
  });
  builder.setupEventListeners();
  const $1 = (selector) => window.document.querySelector(selector);
  const click = (el) => el.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  return { window, builder, asked, $1, click };
};

describe('the builder’s address step', () => {
  it('draws an address the zone refuses as a disabled card with the zone line; the in-zone one stays open', async () => {
    const { builder, $1 } = await builderPage();
    await builder.loadAddresses();

    const office = $1('.address-card[data-address-id="2"]');
    const home = $1('.address-card[data-address-id="1"]');
    expect([office.disabled, office.getAttribute('aria-disabled'), office.classList.contains('is-disabled')])
      .toEqual([true, 'true', true]);
    expect(office.querySelector('.address-zone').textContent).toBe(BUILDER_ISLAND.i18n.address_outside_zone);
    expect([home.disabled, home.getAttribute('aria-disabled'), home.classList.contains('is-disabled')])
      .toEqual([false, null, false]);
    expect(home.querySelector('.address-zone')).toBeNull();
  });

  it('a click on the refused card picks nothing, and Next still asks for an address; the in-zone card is picked', async () => {
    const { builder, $1, click } = await builderPage();
    await builder.loadAddresses();

    click($1('.address-card[data-address-id="2"] .address-type'));
    builder.selectAddress($1('.address-card[data-address-id="2"]'));  // even when reached around the disabled button
    expect(builder.selectedAddress).toBeNull();
    expect(builder.validateStep(3)).toBe(false);
    expect($1('#sc-error .sc-error__text').textContent).toBe(BUILDER_ISLAND.i18n.error_address);

    click($1('.address-card[data-address-id="1"]'));
    expect(builder.selectedAddress.id).toBe(1);
    expect($1('.address-card[data-address-id="1"]').getAttribute('aria-pressed')).toBe('true');
    expect(builder.validateStep(3)).toBe(true);
  });

  it('a choice kept from earlier in the tab that the zone now refuses is dropped when the addresses are read', async () => {
    const { builder, $1, asked } = await builderPage();
    builder.selectedAddress = { ...RECORDED.data.addresses[1] };  // saved in sessionStorage before the answer turned

    await builder.loadAddresses();

    expect(asked).toEqual(['/auth/addresses']);
    expect(builder.selectedAddress).toBeNull();
    expect($1('.address-card.selected')).toBeNull();
    expect(builder.validateStep(3)).toBe(false);
  });
});

// ------------------------------------------------------------------ /my-subscriptions, Address editor

const WEBSITE_SETTINGS = JSON.parse(read('tests/fixtures/website_settings.json'));
const BASE_SCRIPTS = [
  'business_app/static/js/jquery.js',
  'business_app/static/js/popper.min.js',
  'business_app/static/js/bootstrap.min.js',
  'business_app/static/js/pages/_page-data.js',
  'business_app/static/js/pages/base.js',
  'business_app/static/js/pages/order-actions.js',
].map(read);
const PAGE_SCRIPT = read('business_app/static/js/pages/my-subscriptions.js');
const FIXTURES = 'tests/fixtures/web_subscription_management';
const SHELL = JSON.parse(read(`${FIXTURES}/shell.json`));
const READ_CASE = JSON.parse(read(`${FIXTURES}/needs_payment.json`));
const ADDRESSES = 'GET /api/v1/auth/addresses';

async function subscriptionsPage(refusedIds) {
  const shell = SHELL[READ_CASE.language];
  const words = { 'address.outside_zone': 'Outside our delivery area', ...shell.island.i18n };
  const base = { api_base_url: '/api/v1', current_user: null, is_authenticated: false, login_url: '/login', settings: WEBSITE_SETTINGS, i18n: {}, ...shell.base };
  const island = JSON.stringify({ ...shell.island, i18n: words }).replace(/</g, '\\u003c');
  const dom = new JSDOM(
    `<!doctype html><html lang="${READ_CASE.language}"><body>` +
    `<script type="application/json" id="base-page-data">${JSON.stringify(base)}</script>` +
    `${shell.html}<script type="application/json" id="page-data">${island}</script></body></html>`,
    { url: `http://localhost/my-subscriptions${READ_CASE.search || ''}`, runScripts: 'outside-only', pretendToBeVisual: true },
  );
  const { window } = dom;
  window.document.cookie = 'csrf_access_token=csrf-cookie-value';
  const requests = [];
  const answers = { ...READ_CASE.requests, [ADDRESSES]: { status: 200, body: addressesAnswer(refusedIds) } };
  window.fetch = async (url, options = {}) => {
    const method = (options.method || 'GET').toUpperCase();
    const key = `${method} ${url}`;
    requests.push({ key, method, body: options.body ? JSON.parse(options.body) : null });
    const answer = answers[key];
    if (!answer) return { ok: false, status: 599, json: async () => ({ success: false, message: `unexpected ${key}` }) };
    return { ok: answer.status < 400, status: answer.status, json: async () => JSON.parse(JSON.stringify(answer.body)) };
  };
  window.showOrderDetail = () => {};
  window.confirm = () => true;
  BASE_SCRIPTS.forEach((source) => window.eval(source));
  window.eval(PAGE_SCRIPT);
  await settle(window);
  const $1 = (selector) => window.document.querySelector(selector);
  const $$ = (selector) => Array.from(window.document.querySelectorAll(selector));
  $1('#subs-sec-address [data-action="change"]').click();
  await settle(window);
  return { window, requests, $1, $$, words };
}

const tile = (page, id) => page.$1(`input[name="subs-address"][value="${id}"]`).closest('.subs-tile');
// A tile as a reader meets it: (checked, disabled, aria-disabled, the zone line).
const tileState = (page, id) => {
  const el = tile(page, id);
  const refusedLine = el.querySelector('.subs-tile__refused');
  return [
    el.querySelector('input').checked,
    el.querySelector('input').disabled,
    el.getAttribute('aria-disabled'),
    refusedLine ? refusedLine.textContent : null,
  ];
};
const wait = (window, ms) => new Promise((resolve) => window.setTimeout(resolve, ms));
const writes = (page) => page.requests.filter((r) => r.method !== 'GET');

describe('/my-subscriptions Address editor', () => {
  it('draws an address the zone refuses as a disabled tile with the zone line, the current one still checked', async () => {
    const page = await subscriptionsPage([2]);

    expect(page.requests.map((r) => r.key)).toContain(ADDRESSES);
    expect(tileState(page, 1)).toEqual([true, false, null, null]);
    expect(tileState(page, 2)).toEqual([false, true, 'true', page.words['address.outside_zone']]);
    expect(tile(page, 2).classList.contains('is-disabled')).toBe(true);
  });

  it('a change on the refused tile is never the draft: nothing is previewed and Save never appears', async () => {
    const page = await subscriptionsPage([2]);
    const input = page.$1('input[name="subs-address"][value="2"]');

    input.checked = true;
    input.dispatchEvent(new page.window.Event('change', { bubbles: true }));
    await wait(page.window, 340);
    await settle(page.window);

    expect(writes(page)).toEqual([]);
    expect(page.$1('#subs-savebar')).toBeNull();
  });

  it('a subscription whose own address the zone now refuses can move to an in-zone one', async () => {
    const page = await subscriptionsPage([1]);
    expect(tileState(page, 1)).toEqual([true, true, 'true', page.words['address.outside_zone']]);
    expect(tileState(page, 2)).toEqual([false, false, null, null]);

    const input = page.$1('input[name="subs-address"][value="2"]');
    input.focus();
    input.click();
    await wait(page.window, 340);
    await settle(page.window);

    expect(writes(page).map((w) => w.body.delivery_address_id)).toEqual([2]);
  });
});
