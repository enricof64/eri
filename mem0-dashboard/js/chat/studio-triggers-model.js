// SPDX-License-Identifier: AGPL-3.0-only
// Agent triggers (SPEC §426/§428): the pure part of the Studio «Triggers» panel, no DOM and no i18n import,
// so `node --test mem0-dashboard/tests/` can run it. Nothing here decides anything: the mode (shadow or on), the
// limits and every refusal are the server's; this only shapes what it sent and what the person typed.

export const KINDS = ['webhook', 'event', 'mail'];
/** The mode the server reports: `shadow` records and runs nothing, `on` runs the agent. Anything else = off. */
export const MODES = ['shadow', 'on'];
/** How long the old secret stays valid after a rotation (the server's `previous_valid_for_s`, 600 s). */
export const GRACE_FALLBACK_S = 600;

/** The panel is offered only when the catalogue says so (`autonomy.triggers` = shadow | on). */
export const modeOf = caps => { const m = caps && caps.triggers; return MODES.includes(m) ? m : ''; };
/** The e-mail trigger is offered only when the catalogue says so too. */
export const mailOf = caps => !!(caps && caps.mail_trigger);

/** The agents whose triggers the person may open: editable, not archived, not a work-space agent. */
export function editableAgents(rows) {
  return (Array.isArray(rows) ? rows : []).filter(a => a && a.editable && !a.archived && !a.space_id)
    .map(a => ({ id: a.id, name: a.name || '', emoji: a.emoji || '' }));
}

const list = v => (Array.isArray(v) ? v.map(x => String(x)).filter(Boolean) : []);
const num = v => (Number.isFinite(Number(v)) && Number(v) > 0 ? Number(v) : 0);

/** One hook as the panel draws it. A kind this build does not know is drawn as a webhook label, never acted on. */
export function hookView(h) {
  const x = h && typeof h === 'object' ? h : {};
  return {
    id: String(x.id || ''),
    kind: KINDS.includes(x.kind) ? x.kind : 'webhook',
    name: String(x.name || ''),
    enabled: !!x.enabled,
    rate: num(x.rate_per_min),
    allow: list(x.allow),
    fields: list(x.fields),
    lastFired: num(x.last_fired),
    path: typeof x.url === 'string' && x.url.startsWith('/') ? x.url : '',
    address: typeof x.address === 'string' ? x.address : '',
    rotating: !!x.rotating,
    hasSecret: !!x.has_secret,
  };
}

/** GET /v1/agents/{id}/hooks → `{available, mode, mail, hooks, counters}`; `available:false` when the route is off. */
export function panelState(view) {
  if (!view || typeof view !== 'object' || !Array.isArray(view.hooks)) return { available: false, hooks: [], counters: [] };
  const c = view.counters && typeof view.counters === 'object' ? view.counters : {};
  return {
    available: true,
    mode: MODES.includes(view.mode) ? view.mode : 'shadow',
    mail: !!view.mail,
    hooks: view.hooks.map(hookView).filter(h => h.id),
    counters: Object.keys(c).filter(k => num(c[k])).sort().map(k => ({ reason: k, n: num(c[k]) })),
  };
}

/** «a, b\nc» → ['a','b','c'] (trimmed, empty dropped, no duplicates). The server validates again. */
export function splitList(text) {
  const out = [];
  for (const p of String(text || '').split(/[\n,]/)) { const s = p.trim(); if (s && !out.includes(s)) out.push(s); }
  return out;
}

/** The creation form → body of POST /v1/agents/{id}/hooks, or `{error}` naming the field (`kind`, `rate`, `allow`). */
export function createBody(f, { mail = false } = {}) {
  const kind = String((f && f.kind) || '');
  if (!KINDS.includes(kind) || (kind === 'mail' && !mail)) return { error: 'kind' };
  const rateText = String((f && f.rate) ?? '').trim();
  const rate = rateText === '' ? 6 : Number(rateText);
  if (!Number.isInteger(rate) || rate < 1 || rate > 60) return { error: 'rate' };
  const allow = splitList(f && f.allow);
  if (kind === 'mail' && !allow.length) return { error: 'allow' };   // an empty allow-list accepts nobody
  const body = { kind, rate_per_min: rate };
  const name = String((f && f.name) || '').trim().slice(0, 80);
  if (name) body.name = name;
  if (kind === 'webhook') body.fields = splitList(f && f.fields);
  if (kind === 'mail' || kind === 'event') body.allow = allow;
  return { body };
}

/** What to show once after a create or a rotation: the secret and (rotation only) how long the old one lives. */
export function secretNotice(answer, rotated) {
  const s = answer && typeof answer.secret === 'string' ? answer.secret : '';
  if (!s) return null;
  const sec = rotated ? (num(answer.previous_valid_for_s) || GRACE_FALLBACK_S) : 0;
  return { id: String(answer.id || ''), secret: s, rotated: !!rotated, graceMinutes: sec ? Math.max(1, Math.round(sec / 60)) : 0 };
}

/** i18n key suffix of a server refusal (`tab.chat.triggers.err.<key>`), or '' to show the server's own text. */
export function errorKey(err) {
  const m = /^triggers\.(.+)$/.exec(String((err && err.code) || ''));
  if (m && m[1] === 'too_many') return 'limit';   // (the locale key avoids the plural-suffix name)
  return m && ['off', 'person_only', 'owner_only', 'not_found', 'mail_off', 'no_key', 'fields_invalid', 'allow_invalid',
    'rate_invalid', 'kind_invalid', 'space_unsupported', 'mail_alias', 'mail_domain'].includes(m[1]) ? m[1] : '';
}
