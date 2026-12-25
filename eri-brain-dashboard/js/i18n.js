// SPDX-License-Identifier: MPL-2.0
/**
 * Interface localisation. No dependencies, no build step, no framework.
 *
 * WHY A TOP-LEVEL AWAIT HERE IS SAFE (and is fatal in app.js)
 * -----------------------------------------------------------
 * app.js deliberately avoids top-level await: it is a *hub* — nearly every tab
 * imports it back, so awaiting there leaves app.js mid-evaluation while a tab
 * waits for app.js to finish, and neither ever completes (see the comment at the
 * bottom of app.js).
 *
 * This module is the opposite: it is a *leaf*. It imports nothing. Its top-level
 * await depends only on `fetch`, never on another module, so it always settles.
 * Every importer simply waits for it before evaluating — which is exactly what we
 * want, because it means `t()` is a plain synchronous function everywhere else.
 * That is the whole trick: pay the asynchrony once, in the only place where it
 * cannot deadlock, and keep the other ~5.700 lines synchronous.
 *
 * Rule for contributors: NEVER add an import to this file.
 *
 * ESCAPING: `t()` returns plain text and never escapes. Interpolated values may
 * come from the API or the user, so in an HTML context always write
 * escHtml(t(<key>, { name })) — same discipline the rest of the code already
 * follows for API data.
 */

// Languages shipped in ../locales/. Adding one = add the JSON file + one line here.
export const AVAILABLE = {
  en: 'English',
  it: 'Italiano',
};

const FALLBACK_LANG = 'en';
const STORE_KEY = 'sb-lang';
const LOCALES_URL = new URL('../locales/', import.meta.url);

/** 'it-CH' → 'it' if we ship it, '' otherwise. */
function normalise(tag) {
  const base = String(tag || '').toLowerCase().split('-')[0];
  return Object.hasOwn(AVAILABLE, base) ? base : '';
}

/** Explicit choice wins, then the browser preference list, then English. */
function detect() {
  // Blocked storage (some private modes, site data off) throws: this module is
  // a leaf every other one awaits, so a throw here would blank the dashboard.
  let stored = '';
  try { stored = normalise(localStorage.getItem(STORE_KEY)); } catch { /* no storage */ }
  if (stored) return stored;
  for (const tag of navigator.languages?.length ? navigator.languages : [navigator.language])
    if (normalise(tag)) return normalise(tag);
  return FALLBACK_LANG;
}

/** The active language code, e.g. 'it'. Fixed for the lifetime of the page. */
export const lang = detect();

/** Nested JSON → flat dotted map, so lookups are one property access. */
function flatten(obj, prefix = '', out = {}) {
  for (const [k, v] of Object.entries(obj || {})) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === 'object' && !Array.isArray(v)) flatten(v, key, out);
    else out[key] = String(v);
  }
  return out;
}

async function loadCatalog(code) {
  try {
    const res = await fetch(new URL(`${code}.json`, LOCALES_URL));
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return flatten(await res.json());
  } catch (e) {
    // A missing catalog must degrade, never blank the page: we continue with
    // whatever else loaded. If *English* is the one that failed, keys show
    // through — ugly, loud, and impossible to mistake for a working page.
    console.warn(`[i18n] locale '${code}' not loaded: ${e.message}`);
    return {};
  }
}

// ── the assistant's name ─────────────────────────────────────────────────────
// ERI is the fixed name of the platform; the ASSISTANT has a per-user name.
// Catalog strings in the assistant's voice carry `{assistantName}` and t() fills
// it from here, so no call site has to pass it (an explicit `assistantName` var
// still wins). The page sets it once the server has said what it is
// (setAssistantName, from /v1/me); until then, and for everyone who did not
// choose one, it is the product default and the text is byte-identical to the
// old hand-written 'ERI'. Convention: docs/dev/i18n-assistant-name.md.
export const DEFAULT_ASSISTANT_NAME = 'ERI';
let assistantLabel = DEFAULT_ASSISTANT_NAME;

/**
 * The single name cleaner of the web client: the same alphabet the server accepts (letters, marks,
 * digits, space, hyphen, apostrophes), so control, format and bidi characters never survive. Returns ''
 * when nothing usable is left (assistant.js `cleanName` adds "or the product default").
 */
export function cleanAssistantName(raw) {
  const s = String(raw ?? '').normalize('NFC').replace(/[^\p{L}\p{M}\p{N} '\u2019-]/gu, '').trim().slice(0, 40);
  return /\p{L}/u.test(s) ? s : '';
}

/**
 * The name for display next to text in another direction: wrapped in first-strong isolate / pop
 * (U+2068 ... U+2069) so an Arabic or Hebrew name cannot reorder the surrounding sentence, nor the
 * other way round. Rendering only: search, comparisons and prompts take the plain name.
 */
export function isolateName(name) {
  return `\u2068${name}\u2069`;
}

/**
 * Set the name t() puts into `{assistantName}`. Anything but the default is
 * wrapped in bidi isolates (FSI … PDI) so a right-to-left name cannot reorder the
 * text around it. t() still returns plain text: in an HTML context keep writing
 * escHtml(t(…)).
 */
export function setAssistantName(name) {
  const c = cleanAssistantName(name);
  assistantLabel = !c || c === DEFAULT_ASSISTANT_NAME ? DEFAULT_ASSISTANT_NAME : isolateName(c);
}

/**
 * Ask the server for the caller's assistant name ONCE, in parallel with the
 * catalog, so the very first render of every page (dashboard, chat, mail,
 * finance, files, wiki) already says the right name and no entry point has to
 * remember to call setAssistantName. Best effort: a short timeout, any failure
 * (not signed in, no /assist route, offline) leaves the product default. The
 * sign-in pages are skipped: there is nobody to ask yet.
 */
async function loadAssistantName() {
  if (typeof location !== 'undefined' && /\/(desktop-login|second-factor)/.test(location.pathname)) return;
  try {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 1500);
    try {
      const r = await fetch('/assist/v1/me', { headers: { Accept: 'application/json' }, signal: ctl.signal });
      if (r.ok) setAssistantName((await r.json())?.assistant_name);
    } finally { clearTimeout(timer); }
  } catch { /* stays the product default */ }
}

// ── the only await in the module graph ───────────────────────────────────────
// Only the active catalog blocks the first render. The English fallback (the
// other ~400 KB) is fetched in the background for a non-English user: the
// Italian catalog carries every key English has, so the fallback is needed only
// for a key added to en.json first, and it is merged in as soon as it lands.
const [strings] = await Promise.all([loadCatalog(lang), loadAssistantName()]);
/** English catalog, used whenever the active language has no entry for a key. */
let english = lang === FALLBACK_LANG ? strings : {};
let englishReady = lang === FALLBACK_LANG;
if (!englishReady)
  loadCatalog(FALLBACK_LANG).then(c => { english = c; englishReady = true; });

document.documentElement.lang = lang;

const plurals = new Intl.PluralRules(lang);
const warned = new Set();

function interpolate(str, vars) {
  if (!vars && !str.includes('{assistantName}')) return str;
  return str.replace(/\{(\w+)\}/g, (m, name) => {
    if (vars && Object.hasOwn(vars, name)) return String(vars[name]);
    return name === 'assistantName' ? assistantLabel : m;
  });
}

function lookup(key) {
  const hit = strings[key];
  return hit !== undefined ? hit : english[key];
}

/**
 * Translate `key`.
 *
 * @param {string} key           dotted key, e.g. 'tab.cerca.placeholder'
 * @param {object} [vars]        values for `{placeholders}`; a numeric `count`
 *                               also selects the plural form (`key_one`, …).
 * @param {string} [fallbackText] last resort before showing the raw key — used
 *                               for text the backend already sends in English
 *                               (connector labels), so an unknown key still
 *                               renders something a human can read.
 *
 * Resolution order: active language → English → fallbackText → the key itself.
 */
export function t(key, vars, fallbackText) {
  let k = key;
  if (vars && typeof vars.count === 'number') {
    const cat = `${key}_${plurals.select(vars.count)}`;
    k = lookup(cat) !== undefined ? cat
      : (lookup(`${key}_other`) !== undefined ? `${key}_other` : key);
  }
  let s = lookup(k);
  if (s === undefined) s = fallbackText;
  if (s === undefined) {
    // Until the English fallback has arrived a miss may be transient: no warning.
    if (englishReady && !warned.has(key)) { warned.add(key); console.warn(`[i18n] missing key: ${key}`); }
    return key;
  }
  return interpolate(s, vars);
}

/** True when the key exists in either catalog. For conditional UI, not for text. */
export function has(key) { return lookup(key) !== undefined; }

/** Locale-aware number. Never hand-format numbers into a translation string. */
export function n(value, opts) {
  return new Intl.NumberFormat(lang, opts).format(value);
}

/**
 * Locale-aware date/time. Accepts a Date, an ISO string, or anything `Date`
 * parses; returns the input unchanged when it is not a date (the API sometimes
 * sends already-formatted labels) and an em dash when it is empty.
 */
export function d(value, opts = { dateStyle: 'short', timeStyle: 'short' }) {
  if (value === null || value === undefined || value === '') return '—';
  const dt = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(dt.getTime())) return String(value);
  return new Intl.DateTimeFormat(lang, opts).format(dt);
}

/**
 * Translate static markup in place.
 *
 *   <span data-i18n="nav.more">                  → textContent
 *   <button data-i18n-attrs="aria-label=nav.more;title=nav.more">
 *
 * Only elements carrying those attributes are touched, so an element can keep
 * literal children (an icon glyph) next to a translated `<span>`.
 */
export function applyStatic(root = document) {
  for (const el of root.querySelectorAll('[data-i18n]'))
    el.textContent = t(el.dataset.i18n);
  for (const el of root.querySelectorAll('[data-i18n-attrs]'))
    for (const pair of el.dataset.i18nAttrs.split(';')) {
      const [attr, key] = pair.split('=').map(s => s && s.trim());
      if (attr && key) el.setAttribute(attr, t(key));
    }
}

/**
 * Persist a language choice and reload.
 *
 * Reloading is deliberate. Tabs render to HTML strings and keep the result in
 * the DOM; there is no reactive layer to re-run them, and a "re-render
 * everything" bus would be a framework in disguise — precisely what this
 * codebase is built to avoid. Changing language is a rare, explicit act, and a
 * reload costs ~200 ms against 16 tabs of re-render plumbing.
 */
export function setLang(code) {
  if (!Object.hasOwn(AVAILABLE, code) || code === lang) return;
  try { localStorage.setItem(STORE_KEY, code); } catch { /* no storage: reload keeps the browser language */ }
  location.reload();
}

/** Render the language `<select>` into `el`. Built with DOM nodes, not HTML. */
export function mountLanguagePicker(el) {
  if (!el) return;
  el.textContent = '';
  const label = document.createElement('label');
  label.className = 'lang-picker';
  const hint = document.createElement('span');
  hint.className = 'visually-hidden';
  hint.textContent = t('lang.label');
  const select = document.createElement('select');
  select.className = 'lang-select';
  select.title = t('lang.label');
  for (const [code, name] of Object.entries(AVAILABLE)) {
    const opt = document.createElement('option');
    opt.value = code;
    opt.textContent = name;          // language names stay in their own language
    opt.selected = code === lang;
    select.appendChild(opt);
  }
  select.addEventListener('change', e => setLang(e.target.value));
  label.append(hint, select);
  el.appendChild(label);
}
