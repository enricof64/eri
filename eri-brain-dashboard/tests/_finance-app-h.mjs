// SPDX-License-Identifier: MPL-2.0
// Test helper: the `h` of js/finance-app/* built on the REAL catalogs, so a missing key throws (like _finance-h.mjs for the classic views).
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { makeFmt } from '../js/finance-app/fmt.js';
import { routeHref } from '../js/finance-app/router.js';

const here = dirname(fileURLToPath(import.meta.url));

export function flatCatalog(lang = 'en') {
  const d = JSON.parse(readFileSync(join(here, '..', 'locales', lang + '.json'), 'utf8'));
  const out = {};
  (function walk(o, p) { for (const [k, v] of Object.entries(o)) { const key = p ? p + '.' + k : k; if (v && typeof v === 'object') walk(v, key); else out[key] = v; } })(d, '');
  return out;
}

export function makeApp(lang = 'en', { hidden = false, currency = 'EUR' } = {}) {
  const cat = flatCatalog(lang);
  const t = (key, vars) => {
    let k = key;
    if (vars && typeof vars.count === 'number') { const p = `${key}_${vars.count === 1 ? 'one' : 'other'}`; if (p in cat) k = p; }
    if (!(k in cat)) throw new Error('missing i18n key ' + key);
    return String(cat[k]).replace(/\{(\w+)\}/g, (_, k) => (vars && k in vars ? vars[k] : k === 'assistantName' ? 'ERI' : '{' + k + '}'));
  };
  return { t, href: routeHref, f: makeFmt({ loc: lang, currency, hidden }), lang };
}
