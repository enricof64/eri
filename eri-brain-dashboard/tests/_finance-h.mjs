// SPDX-License-Identifier: MPL-2.0
// Test helper: the helper object `h` of js/finance/screens.js built on the REAL English catalog, so a missing key throws.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { fmtMoney, fmtPct, fmtDay } from '../js/finance/format.js';

const here = dirname(fileURLToPath(import.meta.url));

export function catalog(lang = 'en') {
  const d = JSON.parse(readFileSync(join(here, '..', 'locales', lang + '.json'), 'utf8'));
  const out = {};
  (function walk(o, p) { for (const [k, v] of Object.entries(o)) { const key = p ? p + '.' + k : k; if (v && typeof v === 'object') walk(v, key); else out[key] = v; } })(d.finance || {}, 'finance');
  return out;
}

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export function makeH(lang = 'en', currency = 'EUR') {
  const cat = catalog(lang);
  const t = (key, vars) => {
    if (!(key in cat)) throw new Error('missing i18n key ' + key);
    return String(cat[key]).replace(/\{(\w+)\}/g, (_, k) => (vars && k in vars ? vars[k] : k === 'assistantName' ? 'ERI' : '{' + k + '}'));
  };
  return {
    t, has: k => k in cat, loc: lang, esc, orb: size => `<eri-orb size="${size}"></eri-orb>`,
    cur: meta => (meta && meta.currency) || currency,
    money: (v, o = {}) => fmtMoney(v, o.currency || currency, o, lang),
    pct: (r, o = {}) => fmtPct(r, o, lang),
    day: (iso, style) => fmtDay(iso, style, lang),
  };
}
