// SPDX-License-Identifier: MPL-2.0
// Test helper: the `h` of js/mail-app/* built on the REAL catalogs, so a missing key throws.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { routeHref } from '../js/mail-app/router.js';

const here = dirname(fileURLToPath(import.meta.url));
export function flatCatalog(lang = 'en') {
  const d = JSON.parse(readFileSync(join(here, '..', 'locales', lang + '.json'), 'utf8'));
  const out = {};
  (function walk(o, p) { for (const [k, v] of Object.entries(o)) { const key = p ? p + '.' + k : k; if (v && typeof v === 'object') walk(v, key); else out[key] = v; } })(d, '');
  return out;
}
export function makeH(lang = 'en') {
  const cat = flatCatalog(lang);
  const plural = new Intl.PluralRules(lang);
  const t = (key, vars) => {
    // like the page's t(): a numeric `count` picks `key_one` / `key_other`
    if (vars && typeof vars.count === 'number') {
      const k = `${key}_${plural.select(vars.count)}`;
      key = k in cat ? k : (`${key}_other` in cat ? `${key}_other` : key);
    }
    if (!(key in cat)) throw new Error('missing i18n key ' + key);
    return String(cat[key]).replace(/\{(\w+)\}/g, (_, k) => (vars && k in vars ? vars[k] : k === 'assistantName' ? 'ERI' : '{' + k + '}'));
  };
  return { t, href: routeHref, lang };
}
