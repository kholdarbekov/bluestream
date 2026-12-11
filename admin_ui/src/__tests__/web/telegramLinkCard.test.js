// The Connect-Telegram card (spec 2026-12-10 §12.2, D7): business_app/static/js/telegram-link-card.js, run in jsdom
// over the markup tests/integration/test_telegram_link_card_pages.py captured from the rendered /my-account page
// (tests/fixtures/web_telegram_link_card/card.html). Only `fetch` and the navigation seam are replaced.
import fs from 'node:fs';
import path from 'node:path';
import { JSDOM, VirtualConsole } from 'jsdom';

const REPO = path.resolve(process.cwd(), '..');
// Repo files named in this test (never user input).
// eslint-disable-next-line security/detect-non-literal-fs-filename
const read = (file) => fs.readFileSync(path.join(REPO, file), 'utf8');
const SCRIPTS = [
  'business_app/static/js/pages/_page-data.js',
  'business_app/static/js/pages/base.js',
  'business_app/static/js/telegram-link-card.js',
].map(read);
// The fixture's own <script src> tag is inert here (runScripts is outside-only); the script is evaluated below.
const CARD = read('tests/fixtures/web_telegram_link_card/card.html');
const escapeJson = (value) => JSON.stringify(value).replace(/</g, '\\u003c');
const ok = (data, status = 200) => ({ status, body: { success: true, data } });

async function settle(window, rounds = 40) {
  for (let i = 0; i < rounds; i += 1) {
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
}

async function boot(answers = {}, { fetchRejects = false } = {}) {
  const base = {
    api_base_url: '/api/v1', current_user: { id: 7 }, is_authenticated: true, login_url: '/login', language: 'en',
    money_template: '{amount} UZS', i18n: {},
  };
  const dom = new JSDOM(
    '<!doctype html><html lang="en"><body>' +
    `<script type="application/json" id="base-page-data">${escapeJson(base)}</script>` +
    `<div id="toast-container"></div>${CARD}</body></html>`,
    { url: 'http://localhost/my-account', runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: new VirtualConsole() },
  );
  const { window } = dom;
  window.document.cookie = 'csrf_access_token=csrf-cookie-value';
  const requests = [];
  window.fetch = (url, options = {}) => {
    const method = (options.method || 'GET').toUpperCase();
    requests.push({ key: `${method} ${url.split('?')[0]}`, url });
    if (fetchRejects) return Promise.reject(new Error('offline'));
    const answer = answers[`${method} ${url.split('?')[0]}`];
    if (!answer) return Promise.resolve({ ok: false, status: 599, json: async () => ({ success: false }) });
    return Promise.resolve({ ok: answer.status < 400, status: answer.status, json: async () => answer.body });
  };
  SCRIPTS.forEach((source) => window.eval(source));
  if (window.document.readyState !== 'loading') window.document.dispatchEvent(new window.Event('DOMContentLoaded'));
  await settle(window);
  requests.length = 0; // base.js's own start-up calls are not the card's
  const navigate = vi.fn();
  window.TelegramLinkCard.navigate = navigate;
  const $1 = (selector) => window.document.querySelector(selector);
  const click = async (selector) => { $1(selector).click(); await settle(window); };
  return { window, requests, navigate, $1, click };
}

describe('Connect-Telegram card', () => {
  it('asks the backend for the one-time link in the card language and opens it', async () => {
    const page = await boot({ 'POST /api/v1/auth/telegram-link': ok({ telegram_link: 'https://t.me/aqua_element_bot?start=web_tok', expires_in: 600 }) });
    await page.click('[data-action="connect-telegram"]');
    expect(page.requests.map((r) => r.url)).toEqual(['/api/v1/auth/telegram-link?lang=en']);
    expect(page.navigate).toHaveBeenCalledWith('https://t.me/aqua_element_bot?start=web_tok');
  });

  it('a refused link shows the backend sentence and does not navigate', async () => {
    const page = await boot({ 'POST /api/v1/auth/telegram-link': { status: 409, body: { success: false, message: 'Telegram is already connected' } } });
    await page.click('[data-action="connect-telegram"]');
    expect(page.$1('#toast-container').textContent).toContain('Telegram is already connected');
    expect(page.navigate).not.toHaveBeenCalled();
    expect(page.$1('[data-action="connect-telegram"]').disabled).toBe(false);
    expect(page.$1('[data-action="connect-telegram"]').hasAttribute('aria-busy')).toBe(false);
  });

  it("a network failure shows the card's failure text", async () => {
    const page = await boot({}, { fetchRejects: true });
    await page.click('[data-action="connect-telegram"]');
    expect(page.$1('#toast-container').textContent).toContain(page.$1('#telegram-link-card').dataset.failedText);
    expect(page.navigate).not.toHaveBeenCalled();
  });
});
