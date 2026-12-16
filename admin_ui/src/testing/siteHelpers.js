// The website's shared page helpers (`window.AE`) as base.html gives them to every page script: the shipped
// pages/base.js, run once on an empty page. For a test that runs one page script alone, on a page of its own.
import fs from 'node:fs';
import path from 'node:path';
import { JSDOM } from 'jsdom';

const PAGES = path.resolve(process.cwd(), '..', 'business_app/static/js/pages');

export function siteHelpers() {
  const { window } = new JSDOM(
    '<!doctype html><html lang="en"><body>'
    + '<script type="application/json" id="base-page-data">{"api_base_url": "/api/v1", "i18n": {}}</script></body></html>',
    { url: 'http://localhost/', runScripts: 'outside-only' },
  );
  ['_page-data.js', 'base.js'].forEach((file) => {
    // Two repo files named here (never user input).
    // eslint-disable-next-line security/detect-non-literal-fs-filename
    window.eval(fs.readFileSync(path.join(PAGES, file), 'utf8'));
  });
  return window.AE;
}
