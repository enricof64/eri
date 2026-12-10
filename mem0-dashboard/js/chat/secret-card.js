// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The secure setup card of the web chat — the pure part, covered by tests/secret-card.test.mjs. No DOM here.
 * Design: docs/design/2026-11-17-conversational-setup.md §9-§11; server: SPEC §838.
 *
 * The model asks for a card (`request_connector_setup`); the chat shows a form built from the connector's own field
 * list; the person types the key and presses Save; the browser posts it to `/v1/secret-cards/{id}/save`, a route
 * that is NOT part of the agent loop, and receives only an outcome. The value lives in an <input> for as long as
 * the person types and is cleared right after the request leaves: this module never stores it in a variable that
 * outlives the call, never in storage, never in a log.
 */

export const OUTCOMES = new Set(['connected', 'auth_failed', 'unreachable', 'wrong_url', 'blocked', 'timeout', 'failed',
  'saved_unverified', 'cancelled', 'stored', 'shown']);
export const FINAL = new Set(['done', 'failed', 'expired', 'cancelled', 'readonly']);

/** `{id, nonce}` of a message's card, or null. */
export function cleanSecretCard(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const id = String(raw.id || '');
  const nonce = String(raw.nonce || '');
  if (!/^sc_[0-9a-f]{32}$/.test(id) || !/^[0-9a-f]{8,64}$/.test(nonce)) return null;
  return { id, nonce };
}

/** What the card view (from the server) allows the form to do. */
export function formState(view) {
  const state = String(view?.state || '');
  return {
    open: state === 'open',
    final: FINAL.has(state),
    readonly: state === 'readonly',
    triesLeft: Math.max(0, (view?.max_tries || 3) - (view?.tries || 0)),
  };
}

/** A required field the person has not filled (a secret already stored counts as filled). Returns the key or ''. */
export function missingField(view, values) {
  for (const f of view?.fields || []) {
    if (!f.required) continue;
    const v = String(values?.[f.key] ?? '').trim();
    if (v) continue;
    if (f.secret && f.is_set) continue;       // blank = keep the stored one
    return f.key;
  }
  return '';
}

/** The body of Save: only fields with a value (a blank means «keep what is stored»), trimmed. */
export function saveBody(nonce, values) {
  const out = {};
  for (const [k, v] of Object.entries(values || {})) {
    const s = String(v ?? '').trim();
    if (s) out[k] = s;
  }
  return { nonce, values: out };
}

/** The i18n key of an outcome line, or '' while nothing happened. */
export function outcomeKey(view) {
  const o = view?.outcome;
  if (!o || !OUTCOMES.has(o.status)) return view?.state === 'expired' ? 'expired' : (view?.state === 'readonly' ? 'readonly' : '');
  return o.status;
}

/** Same-origin docs link only when it is http(s): the link comes from the connector registry, never the model. */
export function safeDocs(url) {
  try {
    const u = new URL(String(url || ''));
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : '';
  } catch { return ''; }
}
