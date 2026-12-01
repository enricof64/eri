#!/usr/bin/env node
// SPDX-License-Identifier: AGPL-3.0-only
/**
 * i18n-lint — keeps the locale catalogs and the code from drifting apart.
 *
 *   node scripts/i18n-lint.mjs            report, exit 1 only on real errors
 *   node scripts/i18n-lint.mjs --strict   warnings become errors too
 *   node scripts/i18n-lint.mjs --json     machine-readable output
 *
 * ERRORS (exit 1)
 *   · a key used in the code that is missing from en.json — it would render as
 *     a raw dotted key on screen;
 *   · a locale file that is not valid JSON, or whose values are not strings;
 *   · a translated string whose {placeholders} do not match the English ones —
 *     the classic way a translation silently loses a number;
 *   · plural sets that are incomplete for their language.
 *
 * WARNINGS (exit 0, unless --strict)
 *   · keys missing from a translation (they fall back to English by design —
 *     this is the progress report, not a failure);
 *   · keys present in a translation but not in en.json (leftovers);
 *   · keys in en.json that no code path seems to use (dead weight).
 *
 * No dependencies: Node's own JSON and fs, nothing else. Run it before opening a
 * translation PR; see docs/i18n.md.
 */

import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, dirname, relative, extname } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const DASH = join(ROOT, 'mem0-dashboard');
const LOCALES = join(DASH, 'locales');
const REFERENCE = 'en';

// Sources scanned for `t('…')`, `data-i18n="…"` and template-literal keys.
const SCAN_DIRS = [join(DASH, 'js')];
const SCAN_FILES = [join(DASH, 'index.html'), join(DASH, 'chat.html'), join(DASH, 'desktop-login.html')];

// Namespaces whose English lives in the backend, not in en.json: the dashboard
// derives the key from the connector key and passes the API string as fallback
// (see docs/i18n.md § "Connector catalog"). Keys here may exist in a translation
// without existing in en.json, and are never reported as unused.
const BACKEND_FALLBACK_PREFIXES = ['connector.'];

const args = new Set(process.argv.slice(2));
const STRICT = args.has('--strict');
const JSON_OUT = args.has('--json');

// ── locale files ─────────────────────────────────────────────────────────────
const errors = [];
const warnings = [];

function flatten(obj, prefix = '', out = {}, where = '') {
  for (const [k, v] of Object.entries(obj ?? {})) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === 'object' && !Array.isArray(v)) flatten(v, key, out, where);
    else if (typeof v === 'string') out[key] = v;
    else errors.push(`${where}: '${key}' is ${Array.isArray(v) ? 'an array' : typeof v}; only strings and nested objects are allowed`);
  }
  return out;
}

const catalogs = {};
for (const file of readdirSync(LOCALES).filter(f => f.endsWith('.json')).sort()) {
  const code = file.slice(0, -5);
  const path = join(LOCALES, file);
  try {
    catalogs[code] = flatten(JSON.parse(readFileSync(path, 'utf8')), '', {}, `locales/${file}`);
  } catch (e) {
    errors.push(`locales/${file}: not valid JSON — ${e.message}`);
  }
}
if (!catalogs[REFERENCE]) {
  console.error(`fatal: locales/${REFERENCE}.json is missing or unreadable — it is the reference catalog.`);
  process.exit(2);
}

// ── keys used in the code ────────────────────────────────────────────────────
function walk(dir, acc = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, acc);
    else if (['.js', '.mjs', '.html'].includes(extname(p))) acc.push(p);
  }
  return acc;
}

const sources = [...SCAN_DIRS.flatMap(d => walk(d)), ...SCAN_FILES];

const usedKeys = new Set();     // literal keys: t('a.b.c')
const usedPrefixes = new Set(); // dynamic keys: t(`a.b.${x}`) → 'a.b.'
const useSite = new Map();

const LITERAL = /\bt\(\s*['"]([\w.]+)['"]/g;
// The key is not always a hand-written first argument: it is often picked with a
// ternary, `t(ok ? 'tab.x.on' : 'tab.x.off')`. With LITERAL alone those keys came
// out as "not referenced by any code path" — 18 false warnings in a single tab,
// which is how a linter stops being read. So look inside the whole call: any
// string that looks like a key (two dotted segments, no spaces) counts as used.
// Deliberately permissive: a false "used" leaves a dead key lying around, a
// false "unused" teaches people to ignore warnings.
//
// The condition nearly always contains a call — `t(fromEnv.has(k) ? 'a' : 'b')` —
// so `[^)]` stopped at the paren of `has(k)` and both keys stayed invisible,
// which was the very case this regex existed to cover. One level of nesting is
// allowed, enough for `x.has(k)`, `f(a, b)` and `(a || b)`; no real call in the
// dashboard goes deeper.
const TERNARY = /\bt\(((?:[^()]|\([^()]*\)){0,400}?)\)/gs;
const KEYISH = /['"]([a-z][\w]*(?:\.[\w]+)+)['"]/g;
const TEMPLATE = /\bt\(\s*`([\w.]*?)\$\{/g;
const ATTR = /data-i18n\s*=\s*["']([\w.]+)["']/g;
const ATTRS = /data-i18n-attrs\s*=\s*["']([^"']+)["']/g;

for (const file of sources) {
  const src = readFileSync(file, 'utf8');
  const rel = relative(ROOT, file);
  const add = k => { usedKeys.add(k); if (!useSite.has(k)) useSite.set(k, rel); };
  for (const m of src.matchAll(LITERAL)) add(m[1]);
  for (const call of src.matchAll(TERNARY))
    for (const k of call[1].matchAll(KEYISH)) add(k[1]);
  for (const m of src.matchAll(ATTR)) add(m[1]);
  for (const m of src.matchAll(ATTRS))
    for (const pair of m[1].split(';')) {
      const key = pair.split('=')[1];
      if (key) add(key.trim());
    }
  // A template-literal key contributes its static prefix: everything under it is
  // considered reachable, which is why prefixes must be meaningful (`nav.tab.`,
  // `layer.`, `connector.`) and never just `''`.
  for (const m of src.matchAll(TEMPLATE)) {
    const prefix = m[1];
    if (!prefix) errors.push(`${rel}: t(\`\${…}\`) with no static prefix — the linter cannot verify this key`);
    else usedPrefixes.add(prefix);
  }
}

const isBackend = k => BACKEND_FALLBACK_PREFIXES.some(p => k.startsWith(p));
const coveredByPrefix = k => [...usedPrefixes].some(p => k.startsWith(p));

// Plural variants are addressed as `key` in the code and stored as `key_one`…
const PLURAL_SUFFIX = /_(zero|one|two|few|many|other)$/;
const stem = k => k.replace(PLURAL_SUFFIX, '');

// ── check 1: every key used in the code exists in English ────────────────────
for (const key of [...usedKeys].sort()) {
  if (isBackend(key)) continue;
  const known = key in catalogs[REFERENCE] ||
    Object.keys(catalogs[REFERENCE]).some(k => stem(k) === key);
  if (!known)
    errors.push(`${useSite.get(key)}: key '${key}' is used in the code but missing from locales/${REFERENCE}.json`);
}

// ── check 2: per-locale completeness, placeholders, plurals ──────────────────
const refKeys = Object.keys(catalogs[REFERENCE]);
const placeholders = s => new Set([...s.matchAll(/\{(\w+)\}/g)].map(m => m[1]));
const PLURAL_CATEGORIES = code =>
  new Intl.PluralRules(code).resolvedOptions().pluralCategories;

const report = {};
for (const [code, cat] of Object.entries(catalogs)) {
  const missing = [], extra = [];
  if (code !== REFERENCE) {
    for (const k of refKeys) if (!(k in cat)) missing.push(k);
    for (const k of Object.keys(cat)) {
      if (k in catalogs[REFERENCE] || isBackend(k)) continue;
      // A language may legitimately need plural forms English does not have
      // (Italian has 'many', Polish has 'few'): a form whose stem exists in the
      // reference is not stale.
      if (PLURAL_SUFFIX.test(k) && refKeys.some(r => stem(r) === stem(k))) continue;
      extra.push(k);
    }
  }

  for (const [k, v] of Object.entries(cat)) {
    const ref = catalogs[REFERENCE][k];
    if (ref) {
      const a = placeholders(ref), b = placeholders(v);
      const lost = [...a].filter(x => !b.has(x));
      const invented = [...b].filter(x => !a.has(x));
      if (lost.length || invented.length)
        errors.push(`locales/${code}.json: '${k}' placeholder mismatch` +
          (lost.length ? ` — missing {${lost.join('}, {')}}` : '') +
          (invented.length ? ` — unknown {${invented.join('}, {')}}` : ''));
    }
  }

  // A plural set must cover every category the language actually uses.
  const stems = new Set(Object.keys(cat).filter(k => PLURAL_SUFFIX.test(k)).map(stem));
  for (const s of stems)
    for (const c of PLURAL_CATEGORIES(code))
      if (!(`${s}_${c}` in cat))
        errors.push(`locales/${code}.json: plural '${s}' is missing the '${c}' form (required for '${code}')`);

  const total = refKeys.length;
  const done = code === REFERENCE ? total : total - missing.length;
  report[code] = { total, translated: done,
                   percent: total ? Math.round(done / total * 100) : 100,
                   missing, extra };
  for (const k of missing) warnings.push(`locales/${code}.json: missing '${k}' (falls back to ${REFERENCE})`);
  for (const k of extra) warnings.push(`locales/${code}.json: '${k}' is not in ${REFERENCE}.json — stale key?`);
}

// ── check 3: keys defined but never used ─────────────────────────────────────
const unused = refKeys.filter(k =>
  !isBackend(k) && !usedKeys.has(k) && !usedKeys.has(stem(k)) && !coveredByPrefix(k));
for (const k of unused) warnings.push(`locales/${REFERENCE}.json: '${k}' is not referenced by any code path`);

// ── output ───────────────────────────────────────────────────────────────────
if (JSON_OUT) {
  console.log(JSON.stringify({ report, errors, warnings, unused }, null, 2));
} else {
  console.log(`i18n-lint — ${sources.length} source files, ${Object.keys(catalogs).length} locales\n`);
  for (const [code, r] of Object.entries(report))
    console.log(`  ${code.padEnd(6)} ${String(r.percent).padStart(3)}%  ` +
      `${r.translated}/${r.total} keys` +
      (r.missing.length ? `  · ${r.missing.length} missing` : '') +
      (r.extra.length ? `  · ${r.extra.length} stale` : ''));
  console.log();
  for (const w of warnings) console.log(`  warning  ${w}`);
  for (const e of errors) console.log(`  ERROR    ${e}`);
  console.log(`\n${errors.length} error(s), ${warnings.length} warning(s)`);
}

process.exit(errors.length || (STRICT && warnings.length) ? 1 : 0);
