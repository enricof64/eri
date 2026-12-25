// SPDX-License-Identifier: MPL-2.0
/**
 * Shared helpers for the central i18n tooling (see i18n/README.md).
 * No dependencies: Node's own fs/JSON/Intl only.
 */
import { readFileSync, readdirSync, existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

export const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
export const I18N = join(ROOT, 'i18n');
export const SRC = join(I18N, 'src');
export const LOCALES = join(ROOT, 'eri-brain-dashboard', 'locales');
export const ORDER_FILE = join(I18N, 'legacy', 'web-order.json');
export const BASELINE_FILE = join(I18N, 'baseline.json');
export const CONFIG_FILE = join(I18N, 'config.json');

export const readJson = (p) => JSON.parse(readFileSync(p, 'utf8'));
// Same bytes the dashboard catalogs have today: 2-space indent + final newline.
export const serialize = (o) => JSON.stringify(o, null, 2) + '\n';

// ── keys ─────────────────────────────────────────────────────────────────────
// Dotted key = path in the nested object. A literal dot inside a segment
// (5 legacy keys such as "maps.network") is written `\.`, a backslash `\\`.
const escSeg = (s) => s.replace(/\\/g, '\\\\').replace(/\./g, '\\.');
export function splitKey(key) {
  const out = [];
  let cur = '';
  for (let i = 0; i < key.length; i++) {
    const c = key[i];
    if (c === '\\' && i + 1 < key.length) cur += key[++i];
    else if (c === '.') { out.push(cur); cur = ''; }
    else cur += c;
  }
  out.push(cur);
  return out;
}
export const topLevel = (key) => splitKey(key)[0];

/** nested object -> [[flatKey, string]] in document order. */
export function flatten(obj, prefix = '', out = []) {
  for (const [k, v] of Object.entries(obj)) {
    const key = prefix ? `${prefix}.${escSeg(k)}` : escSeg(k);
    if (v && typeof v === 'object' && !Array.isArray(v)) flatten(v, key, out);
    else if (typeof v === 'string') out.push([key, v]);
    else throw new Error(`'${key}' is ${Array.isArray(v) ? 'an array' : typeof v}; only strings and objects are allowed`);
  }
  return out;
}

/** [[flatKey, string]] -> nested object, keys inserted in the given order. */
export function unflatten(pairs) {
  const root = {};
  for (const [key, value] of pairs) {
    const segs = splitKey(key);
    let node = root;
    segs.slice(0, -1).forEach((s) => {
      if (typeof node[s] !== 'object') node[s] = {};
      node = node[s];
    });
    node[segs[segs.length - 1]] = value;
  }
  return root;
}

// ── entries: a string, or { text, context } ──────────────────────────────────
export const entryText = (e) => (typeof e === 'string' ? e : e.text);
export const entryContext = (e) => (typeof e === 'string' ? undefined : e.context);

// ── config / src ─────────────────────────────────────────────────────────────
export const loadConfig = () => readJson(CONFIG_FILE);

export function domainOf(key, config) {
  const top = topLevel(key);
  for (const [name, d] of Object.entries(config.domains)) {
    if ((d.topLevels || []).includes(top)) return name;
  }
  return config.defaultDomain;
}

/** { lang: { domain: [[key, entry]] } } read from i18n/src. */
export function loadSrc(srcDir = SRC) {
  const out = {};
  if (!existsSync(srcDir)) return out;
  for (const lang of readdirSync(srcDir, { withFileTypes: true }).filter((d) => d.isDirectory()).map((d) => d.name).sort()) {
    out[lang] = {};
    for (const f of readdirSync(join(srcDir, lang)).filter((x) => x.endsWith('.json')).sort()) {
      out[lang][f.slice(0, -5)] = Object.entries(readJson(join(srcDir, lang, f)));
    }
  }
  return out;
}

// ── legacy importer / generator (eri-brain-dashboard/locales <-> i18n/src) ────────
/**
 * Pure: { lang: nestedObject } -> { files: {relPath: text}, order: {lang: [top]} }.
 * Idempotent and re-runnable: output depends only on the input and on the
 * `context` fields already present in the existing src (preserved, never lost).
 */
export function importLocales(locales, config, existingSrc = {}) {
  const files = {};
  const order = {};
  for (const [lang, nested] of Object.entries(locales)) {
    order[lang] = Object.keys(nested);
    const byDomain = {};
    const old = {};
    for (const entries of Object.values(existingSrc[lang] || {})) for (const [k, e] of entries) old[k] = e;
    for (const [key, text] of flatten(nested)) {
      const dom = domainOf(key, config);
      const prev = old[key];
      const ctx = prev && typeof prev === 'object' ? prev.context : undefined;
      (byDomain[dom] ||= {})[key] = ctx ? { text, context: ctx } : text;
    }
    for (const [dom, obj] of Object.entries(byDomain)) files[`${lang}/${dom}.json`] = serialize(obj);
  }
  return { files, order };
}

/** Pure: loaded src -> { lang: nestedObject } ready to serialize as locales/<lang>.json. */
export function generateLocales(src, order, langs) {
  const out = {};
  for (const lang of langs) {
    const flat = [];
    for (const entries of Object.values(src[lang] || {})) for (const [k, e] of entries) flat.push([k, entryText(e)]);
    const rank = new Map((order[lang] || []).map((t, i) => [t, i]));
    // Stable sort by recorded top-level position; unknown top-levels go last.
    const idx = flat.map((p, i) => [p, i]);
    idx.sort((a, b) => (rank.get(topLevel(a[0][0])) ?? 1e9) - (rank.get(topLevel(b[0][0])) ?? 1e9) || a[1] - b[1]);
    out[lang] = unflatten(idx.map(([p]) => p));
  }
  return out;
}

export function readLocales(dir = LOCALES) {
  const out = {};
  for (const f of readdirSync(dir).filter((x) => x.endsWith('.json')).sort()) out[f.slice(0, -5)] = readJson(join(dir, f));
  return out;
}

export function writeFiles(base, files) {
  for (const [rel, text] of Object.entries(files)) {
    const p = join(base, rel);
    mkdirSync(dirname(p), { recursive: true });
    writeFileSync(p, text);
  }
}

// ── ICU MessageFormat (the subset we allow) ──────────────────────────────────
const SIMPLE_TYPES = new Set(['number', 'date', 'time']);
const SELECT_TYPES = new Set(['plural', 'select', 'selectordinal']);
const CATEGORIES = new Set(['zero', 'one', 'two', 'few', 'many', 'other']);

/**
 * Parse one message. Returns { args: {name: type}, plurals: [{name, type, options}], errors: [] }.
 * Apostrophes follow ICU "double optional": `'` only quotes when followed by
 * `{` or `}` (or `#`/`|` inside a plural); `''` is a literal apostrophe.
 */
export function parseIcu(msg) {
  const res = { args: {}, plurals: [], errors: [] };
  let i = 0;
  const fail = (m) => { res.errors.push(`${m} (at ${i})`); return false; };
  const noteArg = (name, type) => {
    if (res.args[name] && res.args[name] !== type && !(res.args[name] === 'string' || type === 'string')) {
      res.errors.push(`argument '${name}' used as both ${res.args[name]} and ${type}`);
    }
    if (!res.args[name] || type !== 'string') res.args[name] = type;
  };
  const skipWs = () => { while (i < msg.length && /\s/.test(msg[i])) i++; };
  const word = () => { const s = i; while (i < msg.length && /[^\s{},]/.test(msg[i])) i++; return msg.slice(s, i); };

  function message(nested, pluralArg) {
    while (i < msg.length) {
      const c = msg[i];
      if (c === "'") {
        const n = msg[i + 1];
        if (n === "'") { i += 2; continue; }
        if (n === '{' || n === '}' || (pluralArg && (n === '#' || n === '|'))) {
          i++;
          while (i < msg.length) { if (msg[i] === "'") { if (msg[i + 1] === "'") i += 2; else break; } else i++; }
          if (i >= msg.length) return fail('unterminated quoted text');
          i++;
          continue;
        }
        i++; continue;
      }
      if (c === '{') { i++; if (!argument()) return false; continue; }
      if (c === '}') { if (nested) return true; return fail('unmatched }'); }
      if (c === '#' && pluralArg) noteArg(pluralArg, 'number');
      i++;
    }
    if (nested) return fail('missing closing }');
    return true;
  }

  function argument() {
    skipWs();
    const start = i;
    const name = word();
    if (!/^[A-Za-z0-9_]+$/.test(name)) { i = start; return fail(`bad argument name '${name}'`); }
    skipWs();
    if (msg[i] === '}') { i++; noteArg(name, 'string'); return true; }
    if (msg[i] !== ',') return fail('expected , or }');
    i++; skipWs();
    const type = word();
    skipWs();
    if (SIMPLE_TYPES.has(type)) {
      noteArg(name, type);
      if (msg[i] === ',') { i++; while (i < msg.length && msg[i] !== '}') i++; }
      if (msg[i] !== '}') return fail('missing closing }');
      i++; return true;
    }
    if (!SELECT_TYPES.has(type)) return fail(`unsupported argument type '${type}'`);
    if (msg[i] !== ',') return fail(`expected , after ${type}`);
    i++; skipWs();
    noteArg(name, type === 'select' ? 'select' : 'number');
    const options = [];
    if (type !== 'select' && msg.startsWith('offset:', i)) { i += 7; word(); skipWs(); }
    while (i < msg.length && msg[i] !== '}') {
      const sel = word();
      if (!sel) return fail('empty selector');
      if (type !== 'select' && !CATEGORIES.has(sel) && !/^=\d+$/.test(sel)) return fail(`bad plural selector '${sel}'`);
      skipWs();
      if (msg[i] !== '{') return fail(`expected { after '${sel}'`);
      i++;
      if (!message(true, type === 'select' ? null : name)) return false;
      i++; // closing }
      options.push(sel);
      skipWs();
    }
    if (msg[i] !== '}') return fail('missing closing }');
    i++;
    if (!options.includes('other')) return fail(`'${name}' ${type} has no 'other' branch`);
    res.plurals.push({ name, type, options });
    return true;
  }

  message(false, null);
  return res;
}

/** Plural categories a language needs (CLDR via Intl). Falls back to en. */
export function pluralCategories(lang) {
  try { return new Intl.PluralRules(lang).resolvedOptions().pluralCategories; }
  catch { return ['one', 'other']; }
}

// ── assistant name (speaker voice) ───────────────────────────────────────────
// The assistant (the conversational agent) has a per-user name; ERI is the fixed
// name of the platform. See docs/dev/i18n-assistant-name.md.
export const ASSISTANT_NAME_FILE = join(I18N, 'assistant-name.json');
export const ASSISTANT_PLACEHOLDER = 'assistantName';

export function loadAssistantNameManifest() {
  const m = existsSync(ASSISTANT_NAME_FILE) ? readJson(ASSISTANT_NAME_FILE) : {};
  return {
    modulePatterns: (m.modulePatterns || []).map((p) => new RegExp(p, 'g')),
    platformKeys: new Set(m.platformKeys || []),
    speakerKeys: new Set(m.speakerKeys || []),
  };
}

/** Number of bare `ERI` words left once product / module names are masked. */
export function bareEriCount(text, manifest) {
  let s = String(text);
  for (const re of manifest.modulePatterns) s = s.replace(re, ' ');
  return (s.match(/\bERI\b/g) || []).length;
}
