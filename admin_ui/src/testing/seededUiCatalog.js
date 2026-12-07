/**
 * The admin `ui.*` seed rows as a test catalog, so a test that says "shows the seeded copy" means the row the admin
 * will really see, never a string copied into the test. Read from the two seeds that write `ui.*` rows the Orders page
 * and the customer-link panel use:
 *   - scripts/seed_backend_translations.py: `'ui.…': _ui_tr(en, uz, ru)`, or the older `'ui.…': {'en': …, 'uz': …,
 *     'ru': …}` (a locale left out or `None` is seeded as the English text, as `_resolve_seed_value` writes a missing
 *     DB row);
 *   - scripts/seed_customer_link_translations.py: `"ui.…": (en, uz, ru)`.
 * Lives outside `__tests__` (vite.config.js collects every file under it as a test).
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import i18next from 'i18next';

import { createParseMissingKeyHandler } from '../utils/missingTranslation';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const BACKEND_SEED = fs.readFileSync(path.resolve(HERE, '../../../scripts/seed_backend_translations.py'), 'utf8');
const CUSTOMER_LINK_SEED = fs.readFileSync(
  path.resolve(HERE, '../../../scripts/seed_customer_link_translations.py'),
  'utf8',
);
const SEEDS = [
  { source: BACKEND_SEED, opener: /_ui_tr\(|\{/y },
  { source: CUSTOMER_LINK_SEED, opener: /\(/y },
];
const LANGS = ['en', 'uz', 'ru'];

const ESCAPES = { n: '\n', t: '\t', '\\': '\\', "'": "'", '"': '"' };

/**
 * Reads a Python call/tuple's arguments, or a `{'en': …}` dict's values, starting at `index` (just past the opening
 * paren or brace): strings and `None`. Returns `[en, uz, ru]`.
 */
function readArguments(source, index) {
  const args = [];
  const byLanguage = {};
  let cursor = index;
  let current;
  let language;
  for (;;) {
    const char = source[cursor];
    if (/\s/.test(char)) {
      cursor += 1;
    } else if (char === '#') {
      cursor = source.indexOf('\n', cursor);
    } else if (char === "'" || char === '"') {
      // Adjacent literals are one string (Python's implicit concatenation).
      let text = '';
      cursor += 1;
      while (source[cursor] !== char) {
        if (source[cursor] === '\\') {
          const escaped = source[cursor + 1];
          if (!(escaped in ESCAPES)) throw new Error(`seededUiCatalog: unsupported escape \\${escaped}`);
          text += ESCAPES[escaped];
          cursor += 2;
        } else {
          text += source[cursor];
          cursor += 1;
        }
      }
      cursor += 1;
      current = (current ?? '') + text;
    } else if (source.startsWith('None', cursor)) {
      current = null;
      cursor += 4;
    } else if (char === ':') {
      language = current;
      current = undefined;
      cursor += 1;
    } else if (char === ',' || char === ')' || char === '}') {
      if (language !== undefined) byLanguage[language] = current;
      else if (current !== undefined) args.push(current);
      current = undefined;
      language = undefined;
      cursor += 1;
      if (char !== ',') return 'en' in byLanguage ? LANGS.map((code) => byLanguage[code]) : args;
    } else {
      throw new Error(`seededUiCatalog: cannot read ${JSON.stringify(source.slice(cursor, cursor + 40))}`);
    }
  }
}

/**
 * `{ en, uz, ru }`: each a map of the named keys to their seeded text. A key seeded nowhere, or seeded twice, is an
 * error: the catalog never falls back silently to the call site's English.
 */
export function loadUiCatalog(keys) {
  const catalog = { en: {}, uz: {}, ru: {} };
  for (const key of keys) {
    const rows = [];
    for (const { source, opener } of SEEDS) {
      for (const quote of ["'", '"']) {
        const head = `${quote}${key}${quote}:`;
        for (let at = source.indexOf(head); at !== -1; at = source.indexOf(head, at + 1)) {
          let cursor = at + head.length;
          while (/\s/.test(source[cursor])) cursor += 1;
          opener.lastIndex = cursor;
          const match = opener.exec(source);
          if (match) rows.push(readArguments(source, cursor + match[0].length));
        }
      }
    }
    if (rows.length !== 1) throw new Error(`seededUiCatalog: ${key} is seeded ${rows.length} times`);
    const [en, uz, ru] = rows[0];
    catalog.en[key] = en;
    catalog.uz[key] = uz ?? en;
    catalog.ru[key] = ru ?? en;
  }
  return catalog;
}

/**
 * `t(key, fallback, vars)` of a real i18next instance configured as admin_ui/src/i18n.js (fallback language uz,
 * `escapeValue: false`, the production missing-key handler that keeps the call site's English default) whose only
 * rows are `catalog`. `lang` is a code, or a function returning one so a test can switch language per case. A key
 * outside the catalog reads the call site's default, interpolated as the app interpolates it.
 */
export function uiT(catalog, lang) {
  const instance = i18next.createInstance();
  instance.init({
    resources: Object.fromEntries(LANGS.map((code) => [code, { common: catalog[code] }])),
    lng: 'uz',
    fallbackLng: 'uz',
    supportedLngs: LANGS,
    ns: ['common'],
    defaultNS: 'common',
    initAsync: false,
    interpolation: { escapeValue: false },
    parseMissingKeyHandler: createParseMissingKeyHandler(false),
  });
  return (key, ...rest) => instance.getFixedT(typeof lang === 'function' ? lang() : lang)(key, ...rest);
}
