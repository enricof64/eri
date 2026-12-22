// SPDX-License-Identifier: MPL-2.0
/**
 * Pure helpers of the Connections page (no DOM, no network): status of a card,
 * the identity line, grouping by category and the search filter. Kept apart so
 * node:test can cover them.
 */

export const STATUS = { CONNECTED: 'connected', ATTENTION: 'attention', OFF: 'off' };

/**
 * One of connected / attention / off.
 * `it` is the item of GET /v1/integrations when there is one (it wins: it is what
 * the server actually verified), `configured`/`missing` come from the catalog
 * status of the services.
 */
export function statusOf({ it, configured, missing, instances } = {}) {
  if (it) {
    if (it.state === 'connected' || it.state === 'provided_by_server') return STATUS.CONNECTED;
    if (it.state === 'needs_action') return STATUS.ATTENTION;
    return STATUS.OFF;
  }
  if (typeof instances === 'number') {
    if (!instances) return STATUS.OFF;
    return missing && missing.length ? STATUS.ATTENTION : STATUS.CONNECTED;
  }
  if (!configured) return STATUS.OFF;
  return missing && missing.length ? STATUS.ATTENTION : STATUS.CONNECTED;
}

/** `https://cloud.example.org/x` → `cloud.example.org`; anything else unchanged. */
export function hostOf(value) {
  const s = String(value || '').trim();
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(s)) return s;
  try { return new URL(s).host || s; } catch { return s; }
}

const IDENTITY_KEYS = ['address', 'login', 'username', 'user', 'email', 'host', 'url', 'base_url', 'workspace_id', 'path'];

/**
 * Who/where the connection points at, for the card's second line: the first
 * non-secret field with a value, in a fixed order. Never a secret (the API
 * masks them, and we skip them as well).
 */
export function identityOf(connector, cfg) {
  const fields = (connector && connector.fields) || [];
  const secret = new Set(fields.filter(f => f.secret || f.type === 'secret').map(f => f.key));
  for (const k of IDENTITY_KEYS) {
    if (secret.has(k)) continue;
    const v = cfg && cfg[k];
    if (v !== undefined && v !== null && String(v).trim() !== '') return hostOf(v);
  }
  return '';
}

/** Lower-cased, accent-free text for matching. */
export const norm = s => String(s || '').normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

/** Every word of the query must appear in the haystack. Empty query matches. */
export function matches(query, haystack) {
  const words = norm(query).split(/\s+/).filter(Boolean);
  const h = norm(haystack);
  return words.every(w => h.includes(w));
}

/**
 * Entries `[key, connector]` → `[{category, items}]`, groups in the order of
 * `order` (known categories first), unknown ones after, entries keep their order.
 */
export function groupByCategory(entries, order = []) {
  const map = new Map();
  for (const e of entries) {
    const cat = (e[1] && e[1].category) || 'other';
    if (!map.has(cat)) map.set(cat, []);
    map.get(cat).push(e);
  }
  const rank = c => { const i = order.indexOf(c); return i < 0 ? order.length : i; };
  return [...map.entries()].sort((a, b) => rank(a[0]) - rank(b[0]) || (a[0] === 'other') - (b[0] === 'other'))
    .map(([category, items]) => ({ category, items }));
}

/** Display order of the categories (backend slugs). */
export const CATEGORY_ORDER = ['posta', 'eventi', 'contatti', 'documenti', 'note', 'wiki', 'foto', 'media',
  'casa', 'cucina', 'finanza', 'salute', 'posizione', 'viaggi', 'notifiche', 'ai'];
