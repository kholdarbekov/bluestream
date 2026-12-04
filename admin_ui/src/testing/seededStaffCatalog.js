/**
 * The van-stock UI seed (scripts/seed_ui_van_stock_translations.py) as a test catalog, so a test that says "shows
 * the seeded copy" means the row the admin will really see, never a string copied into the test. One reader for
 * every `react-i18next` mock that resolves `staff:` keys. Lives outside `__tests__` (vite.config.js collects every
 * file under it as a test).
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SEED = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  '../../../scripts/seed_ui_van_stock_translations.py',
);
const LANGS = ['en', 'uz', 'ru'];

/** { en, uz, ru }: each a map of bare key (`van_stock_...`) to its seeded text. */
export function loadStaffCatalog() {
  const source = fs.readFileSync(SEED, 'utf8');
  const catalog = {};
  for (const lang of LANGS) {
    const start = source.indexOf(`\n    "${lang}": {\n`);
    const block = source.slice(start, source.indexOf('\n    },', start));
    catalog[lang] = {};
    for (const [, key, value] of block.matchAll(/"(van_stock_[a-z0-9_]+)":\s*"((?:[^"\\]|\\.)*)"/g)) {
      catalog[lang][key] = value.replace(/\\(.)/g, '$1');
    }
  }
  return catalog;
}

/**
 * `t(key, fallback, vars)`: a `staff:` key resolves to its seeded row in `lang` (a string, or a function returning
 * it, so a test can switch language per case); anything else to the call site's English fallback (a string, or
 * `{ defaultValue, ...vars }`), else the key. `{{var}}` is interpolated; an unsupplied token stays visible.
 */
export function staffT(catalog, lang) {
  return (key, fallback, vars) => {
    const code = typeof lang === 'function' ? lang() : lang;
    const seeded = key.startsWith('staff:') ? catalog[code][key.slice('staff:'.length)] : undefined;
    const text = seeded ?? (typeof fallback === 'string' ? fallback : fallback?.defaultValue ?? key);
    const values = (typeof fallback === 'object' ? fallback : vars) || {};
    return text.replace(/\{\{\s*(\w+)\s*\}\}/g, (_, token) => (values[token] !== undefined ? String(values[token]) : `{{${token}}}`));
  };
}
