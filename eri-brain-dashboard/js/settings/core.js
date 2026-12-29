// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni — state and helpers shared by every settings section.
 *
 * Split out of tabs/sistema.js. Nothing here knows which section is open: the
 * sections (js/settings/<section>.js) and the entry (tabs/sistema.js) import
 * from here, never the other way round.
 */
import { assist } from '../chat/client.js';
import { api } from '../api.js';
import { escHtml } from '../ui.js';
import { d, lang, t } from '../i18n.js';

/** Mutable state every section reads; one object because an ES module cannot reassign another's `let`. */
export const S = {
  root: undefined,     // the element the tab is drawn into
  overview: null,      // cache of /v1/ingest/overview for the tab session
  catalog: null,       // GET /v1/connectors — the UI is drawn from here
  me: null,            // GET /v1/me — identity and privileges of the current user
  renderSection: null, // set by tabs/sistema.js: redraw the open section (grants call it, core cannot import it)
};

// ── Connector catalog: text that is born in Python and shown here ────────────
// The API serves `label`/`summary`/`fields[].label`/`fields[].help` in English
// (packages/brain_core/connectors/). We do not translate them server-side: here
// we derive a key from the connector's stable key and ask t() for the
// translation, passing the API string as the fallback. Effect: a language
// without `connector.*` shows English, and a third-party connector — which is
// not in our translation catalog and cannot be — works anyway.
//
// Fallback '' and not undefined: an empty field in the catalog must stay empty,
// not turn into the raw key on screen.
//
// Since 2026-07-29 the whole tab goes through t(): it was the biggest tab left
// with hard-wired Italian (~80 strings over 1.300 lines).
export const cText = (key, kind, fallback) => t(`connector.${key}.${kind}`, null, fallback ?? '');

export const cField = (key, f, attr) =>
  t(`connector.${key}.field.${f.key}.${attr}`, null, f[attr] ?? '');

export async function getCatalog() {
  if (!S.catalog) {
    const d = await api('/v1/connectors');
    S.catalog = d.connectors || {};
    S.me = d.actor || S.me;
  }
  return S.catalog;
}

export async function getMe() {
  if (!S.me) { try { S.me = await api('/v1/me'); } catch { S.me = { user_id: '', is_admin: false }; } }
  return S.me;
}

export function connectorsByScope(scope) {
  return Object.entries(S.catalog || {})
    .filter(([, c]) => c.scope === scope)
    // Sorted on the *translated* text and with the active language's collator:
    // sorting on English would give a list that looks random in Italian.
    .sort((a, b) => cText(a[0], 'label', a[1].label)
      .localeCompare(cText(b[0], 'label', b[1].label), lang));
}

// ── Helpers ──────────────────────────────────────────────────────────────────
export const row = (k, v) =>
  `<div class="settings-row"><span class="settings-key">${k}</span><span class="settings-val">${v}</span></div>`;

export const sect = (title, body) =>
  `<div class="settings-section"><div class="settings-title">${escHtml(title)}</div>${body}</div>`;

export function copyable(txt) {
  return `<code class="copyable" data-action="copy" data-text="${escHtml(txt)}"
              title="${escHtml(t('tab.sistema.copy_hint'))}" style="cursor:pointer">${escHtml(txt)}</code>`;
}

// These three used to hard-wire 'it-IT': the kind of thing that survives a
// translation and makes it look half done. Now they delegate to d() and n() of
// i18n.js, which use Intl with the active language.
export function fmtDt(value) {
  return value ? d(value, { dateStyle: 'short', timeStyle: 'short' }) : t('tab.sistema.never');
}

export function fmtAgo(value) {
  if (!value) return t('tab.sistema.never');
  const s = (Date.now() - new Date(value).getTime()) / 1000;
  if (s < 0) return fmtDt(value);
  if (s < 90) return t('tab.sistema.ago.now');
  if (s < 5400) return t('tab.sistema.ago.minutes', { count: Math.round(s / 60) });
  if (s < 172800) return t('tab.sistema.ago.hours', { count: Math.round(s / 3600) });
  return t('tab.sistema.ago.days', { count: Math.round(s / 86400) });
}

// Stable colour per user: same user = same colour in every bar.
//
// They were six hexadecimals of the Dracula palette, hard-wired: the last
// hard-wired colours left in this file, and the most insidious, because they
// were designed for a dark background and on the light theme's bars became
// unreadable pastels. Now they are token references, which the light theme
// already redefines as dark and saturated (css/tokens.css). They stay CSS
// strings and not classes because the index depends on a hash of the user name:
// we would need six classes saying the same thing as this array.
//
// `--red` is last on purpose: with four users in the registry it is never
// picked, and a user coloured red in a breakdown bar reads as an alarm.
const USER_COLORS = ['var(--cyan)', 'var(--violet)', 'var(--amber)',
                     'var(--green)', 'var(--accent-2)', 'var(--red)'];

export function userColor(uid) {
  let h = 0;
  for (const c of String(uid)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return USER_COLORS[h % USER_COLORS.length];
}

// The endpoint does a GROUP BY on ~200k chunks and costs ~2.5s: it is cached for
// 60s, so moving between sections is instant without showing half-hour-old
// numbers when one comes back to the tab later.
let overviewAt = 0;

export async function getOverview() {
  if (!S.overview || Date.now() - overviewAt > 60000) {
    S.overview = await api('/v1/ingest/overview');
    overviewAt = Date.now();
  }
  return S.overview;
}

// 30 s cache per user; any error → null (callers fall back to old behaviour)
let integrations = null, integrationsFor = '', integrationsAt = 0;

/** The next `getIntegrations` asks the server again (a «Try again» must not be answered from the 30 s cache). */
export function invalidateIntegrations() { integrationsAt = 0; }

export async function getIntegrations(uid) {
  if (integrations && integrationsFor === uid && Date.now() - integrationsAt < 30000) return integrations;
  try {
    integrations = await assist(`/v1/integrations?user_id=${encodeURIComponent(uid)}`, { space: false });
  } catch {
    integrations = null;
  }
  integrationsFor = uid;
  integrationsAt = Date.now();
  return integrations;
}
