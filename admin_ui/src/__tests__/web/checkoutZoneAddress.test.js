// /checkout and the delivery zone (zone refusal, owner 2026-12-14; plan
// docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §3 web rows, Batch E).
//
// The SHIPPED scripts run in jsdom as the page loads them (the same list as checkoutPage.test.js), over the markup and
// data islands tests/integration/test_web_checkout_zone_address.py captured from the rendered page
// (tests/fixtures/web_checkout/zone_shell.html): three saved addresses, the main one (201) outside the zone, 202 inside
// it, 203 saved with no pin. The template drew 201 and 203 disabled from the backend's `in_delivery_zone`; nothing here
// re-derives the zone from coordinates. Only `fetch` is replaced. The wizard's "Use" hands checkout a saved row as the
// API serializes it (`UserAddress.to_dict()`, which carries `in_delivery_zone`).
import fs from 'node:fs';
import path from 'node:path';
import { JSDOM, VirtualConsole } from 'jsdom';

const REPO = path.resolve(process.cwd(), '..');
// Repo files named in this test (never user input).
// eslint-disable-next-line security/detect-non-literal-fs-filename
const read = (file) => fs.readFileSync(path.join(REPO, file), 'utf8');
const SCRIPTS = [
  'business_app/static/js/jquery.js',
  'business_app/static/js/popper.min.js',
  'business_app/static/js/bootstrap.min.js',
  'business_app/static/js/pages/_page-data.js',
  'business_app/static/js/pages/base.js',
  'business_app/static/js/pages/order-actions.js',
  'business_app/static/js/map-helper.js',
  'business_app/static/js/address-wizard.js',
  'business_app/static/js/pages/checkout.js',
].map(read);
const SHELL = read('tests/fixtures/web_checkout/zone_shell.html');
const NEW = JSON.parse(read('tests/fixtures/web_addresses/new_payload.json'));
const escapeJson = (value) => JSON.stringify(value).replace(/</g, '\\u003c');
const ok = (data, status = 200) => ({ status, body: { success: true, data } });

const CART = [{ product_id: 5, quantity: 2 }];
const GEO = {
  center: { latitude: 41.2995, longitude: 69.2401 },
  polygon: [[41.0, 69.0], [41.0, 69.5], [41.5, 69.5], [41.5, 69.0]],
  districts: [{ key: 'chilanzar', name: 'Chilanzar' }],
};
const QUOTE = {
  items: [{ product_id: 5, product_name: '19 litrlik suv', quantity: 2, unit_price: 18000, subtotal: 36000, total_price: 36000 }],
  pricing: { items_subtotal: 36000, delivery_fee: 0, discount_amount: 0, loyalty_discount: 0, tier_discount: 0, cod_savings: 0, final_total: 36000 },
};
const METHODS = { available_methods: [{ method: 'cash', display_name: 'Cash on Delivery' }, { method: 'click', display_name: 'Click' }] };
const PRODUCTS = { products: [{ id: 5, name: 'Pure water 19 L', min_order_quantity: 1, inventory: { min_order_quantity: 1 }, media: { images: ['/p.png'] } }] };
const ESTIMATE = 'POST /api/v1/orders/cart/estimate';
const ORDERS = 'POST /api/v1/orders/';
// The order route's refusal (`_refusal_response`): the sentence in `message`, the code under `data`.
const ZONE_CODE = 'ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE';
const ZONE_SENTENCE = "We don't deliver to this address: it is outside our delivery area (Tashkent). Choose another address or add a new one.";
const ZONE_REFUSED = { status: 400, body: { success: false, message: ZONE_SENTENCE, data: { error_code: ZONE_CODE } } };

async function settle(window, rounds = 40) {
  for (let i = 0; i < rounds; i += 1) {
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
}

/** `answers` maps "METHOD /api/v1/path" to an answer or a queue of answers; every request is recorded.
    `prepare(document)` runs before the scripts (to draw the page as the server would for another customer). */
async function boot(extra = {}, prepare = null) {
  const base = {
    api_base_url: '/api/v1', current_user: { id: 7 }, is_authenticated: true, login_url: '/login', language: 'en',
    money_template: '{amount} UZS', i18n: {},
  };
  const dom = new JSDOM(
    '<!doctype html><html lang="en"><body>' +
    `<script type="application/json" id="base-page-data">${escapeJson(base)}</script>` +
    `<div id="toast-container"></div>${SHELL}</body></html>`,
    { url: 'http://localhost/checkout', runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: new VirtualConsole() },
  );
  const { window } = dom;
  window.document.cookie = 'csrf_access_token=csrf-cookie-value';
  window.localStorage.setItem('cart', JSON.stringify(CART));
  window.HTMLElement.prototype.scrollIntoView = function scrollIntoView() {};
  if (prepare) prepare(window.document);
  const answers = {
    'GET /api/v1/cart/': ok({ cart: { cart_items: CART } }),
    'GET /api/v1/payments/methods': ok(METHODS),
    'POST /api/v1/products/bulk': ok(PRODUCTS),
    [ESTIMATE]: ok(QUOTE),
    'GET /api/v1/addresses/geo-config': ok(GEO),
    ...extra,
  };
  const requests = [];
  window.fetch = (url, options = {}) => {
    const method = (options.method || 'GET').toUpperCase();
    const key = `${method} ${url.split('?')[0]}`;
    requests.push({ key, url, body: options.body ? JSON.parse(options.body) : undefined });
    const queue = answers[key];
    const answer = Array.isArray(queue) ? (queue.length > 1 ? queue.shift() : queue[0]) : queue;
    if (!answer) return Promise.resolve({ ok: false, status: 599, json: async () => ({ success: false }) });
    return Promise.resolve({ ok: answer.status < 400, status: answer.status, json: async () => JSON.parse(JSON.stringify(answer.body)) });
  };
  SCRIPTS.forEach((source) => window.eval(source));
  if (window.document.readyState !== 'loading') window.document.dispatchEvent(new window.Event('DOMContentLoaded'));
  await settle(window);
  const document = window.document;
  const $1 = (selector) => document.querySelector(selector);
  const $$ = (selector) => Array.from(document.querySelectorAll(selector));
  const click = async (selector) => { $1(selector).click(); await settle(window); };
  const type = (selector, value) => {
    const input = $1(selector);
    input.value = value;
    input.dispatchEvent(new window.Event('input', { bubbles: true }));
  };
  const sent = (key) => requests.filter((request) => request.key === key);
  const island = JSON.parse(document.getElementById('page-data').textContent);
  return { window, document, requests, sent, $1, $$, click, type, island };
}

const card = (page, id) => page.$1(`.address-card[data-address-id="${id}"]`);
const radio = (page, id) => card(page, id).querySelector('input[type=radio]');
const zoneLine = (page, id) => card(page, id).querySelector('.ae-co-addr__zone');
// What a refused card looks like: (class, aria-disabled, radio disabled, zone line shown).
const refused = (page, id) => [
  card(page, id).classList.contains('is-disabled'),
  card(page, id).getAttribute('aria-disabled') === 'true',
  radio(page, id).disabled,
  !zoneLine(page, id).hidden,
];
const selected = (page) => page.$$('.address-card.selected').map((el) => el.dataset.addressId);
// Change a radio the way a click or the arrow keys do (a disabled radio would never fire it: the script must not
// count on that).
const change = async (page, id) => {
  const input = radio(page, id);
  input.checked = true;
  input.dispatchEvent(new page.window.Event('change', { bubbles: true }));
  await settle(page.window);
};

// The wizard's 409 "Use" path, driven as checkoutPage.test.js drives it, ending on the candidate's "Use".
async function useCandidate(page, candidateId) {
  await page.click('#address-grid [data-action="show-add-address"]');
  page.type('#addressSearchInput', 'Bunyodkor 5');
  await page.click('#searchAddressBtn');
  await page.click('#wizardNextBtn');
  page.type('#addressTitle', NEW.title);
  await page.click('#wizardNextBtn');
  await page.click('#wizardSaveBtn');
  await page.click(`#addressWizardDuplicate [data-candidate-id="${candidateId}"] [data-action="duplicate-use"]`);
}

const wizardAnswers = (candidate) => ({
  'POST /api/v1/addresses/geocode': ok({ latitude: NEW.latitude, longitude: NEW.longitude, formatted_address: 'x' }),
  'POST /api/v1/addresses/reverse-geocode': ok({ formatted_address: NEW.full_address, district_key: 'chilanzar' }),
  'POST /api/v1/auth/addresses': {
    status: 409,
    body: { success: false, message: 'x', error_code: 'ADDRESS_POSSIBLE_DUPLICATE', details: { move_address_id: null, candidates: [candidate] } },
  },
});

describe('/checkout with an address the delivery zone refuses', () => {
  it('opens on the first in-zone address, quotes and offers ways to pay for it, never the refused main one', async () => {
    const page = await boot();

    expect(refused(page, 201)).toEqual([true, true, true, true]);
    expect(refused(page, 203)).toEqual([true, true, true, true]);
    expect(refused(page, 202)).toEqual([false, false, false, false]);
    expect(zoneLine(page, 201).textContent).toBe(page.island.i18n.address_outside_zone);
    expect(selected(page)).toEqual(['202']);
    expect(radio(page, 202).checked).toBe(true);
    expect(page.sent(ESTIMATE).map((r) => r.body.delivery_address_id)).toEqual([202]);
    expect(page.sent('GET /api/v1/payments/methods').every((r) => r.url.includes('delivery_address_id=202'))).toBe(true);
    expect(page.$1('#place-order-btn').disabled).toBe(false);
  });

  it('a change on a refused card is ignored: the choice, the quote and the menu stay on the in-zone address', async () => {
    const page = await boot();
    const quotes = page.sent(ESTIMATE).length;
    const menus = page.sent('GET /api/v1/payments/methods').length;

    await change(page, 201);

    expect(selected(page)).toEqual(['202']);
    expect(radio(page, 202).checked).toBe(true);
    expect(page.sent(ESTIMATE)).toHaveLength(quotes);
    expect(page.sent('GET /api/v1/payments/methods')).toHaveLength(menus);

    await page.click('#agree-terms');
    await page.click('#place-order-btn');
    expect(page.sent(ORDERS).map((r) => r.body.delivery_address_id)).toEqual([202]);
  });

  it('with no address the zone takes, nothing is selected and Place order asks for an address, sending nothing', async () => {
    const page = await boot({}, (document) => {
      document.querySelector('.address-card[data-address-id="202"]').remove();
    });

    expect(selected(page)).toEqual([]);
    expect(page.$$('#address-grid input[type=radio]').map((el) => [el.checked, el.disabled])).toEqual([[false, true], [false, true]]);
    expect(page.sent(ESTIMATE)[0].body.delivery_address_id).toBeNull();

    await page.click('#agree-terms');
    await page.click('#place-order-btn');

    expect(page.sent(ORDERS)).toHaveLength(0);
    expect(page.$1('#address-error').textContent).toBe(page.island.i18n.select_delivery_address);
  });

  it('the wizard’s “Use” of a saved duplicate the zone refuses draws it disabled, unselected, and says why', async () => {
    const candidate = {
      id: 204, title: 'Dacha 2', display_label: 'Dacha 2', full_address: 'Samarqand, Registon 1', delivery_instructions: null,
      is_default: false, latitude: 39.6542, longitude: 66.9597, in_delivery_zone: false, distance_m: 9,
    };
    const page = await boot(wizardAnswers(candidate));
    const quotes = page.sent(ESTIMATE).length;

    await useCandidate(page, 204);

    expect(page.sent('POST /api/v1/auth/addresses')).toHaveLength(1);
    expect(card(page, 204)).not.toBeNull();
    expect(refused(page, 204)).toEqual([true, true, true, true]);
    expect(radio(page, 204).checked).toBe(false);
    expect(card(page, 204).querySelector('.ae-co-addr__name').textContent).toBe('Dacha 2');
    expect(selected(page)).toEqual(['202']);
    expect(page.sent(ESTIMATE)).toHaveLength(quotes);
    expect(page.$1('#address-error').textContent).toBe(page.island.i18n.address_outside_zone);
  });

  it('the wizard’s “Use” of an in-zone saved duplicate still selects it and quotes it', async () => {
    const candidate = {
      id: 205, title: 'Uy 2', display_label: 'Uy 2', full_address: 'Toshkent, Navoiy 5', delivery_instructions: null,
      is_default: false, latitude: 41.3, longitude: 69.24, in_delivery_zone: true, distance_m: 9,
    };
    const page = await boot(wizardAnswers(candidate));

    await useCandidate(page, 205);

    expect(refused(page, 205)).toEqual([false, false, false, false]);
    expect(selected(page)).toEqual(['205']);
    expect(page.sent(ESTIMATE).at(-1).body.delivery_address_id).toBe(205);
  });

  it.each(['cash', 'click'])('a %s order the server refuses for the zone is said under the address step, and the card is refused', async (method) => {
    const page = await boot({ [ORDERS]: ZONE_REFUSED });
    if (method === 'click') {
      const pick = page.$1('.payment-method[data-method="click"] input[type=radio]');
      pick.checked = true;
      pick.dispatchEvent(new page.window.Event('change', { bubbles: true }));
      await settle(page.window);
    }

    await page.click('#agree-terms');
    await page.click('#place-order-btn');

    expect(page.sent(ORDERS).map((r) => [r.body.delivery_address_id, r.body.payment_method])).toEqual([[202, method]]);
    expect(page.$1('#address-error').textContent).toBe(ZONE_SENTENCE);
    expect(refused(page, 202)).toEqual([true, true, true, true]);
    expect(selected(page)).toEqual([]);
    expect(page.$1('#loading-overlay').style.display).toBe('none');
    // Said in place, not as a toast as well.
    expect(page.$$('.toast-notification')).toHaveLength(0);

    // A second tap asks for an address instead of sending the refused one again.
    await page.click('#place-order-btn');
    expect(page.sent(ORDERS)).toHaveLength(1);
    expect(page.$1('#address-error').textContent).toBe(page.island.i18n.select_delivery_address);
  });
});
