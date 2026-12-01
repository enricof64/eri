// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI proattivo (SPEC §164) — pure functions for the settings form and the
 * «Cosa ha fatto ERI oggi» log. No imports, no DOM. Tested in
 * tests/proattivo.test.mjs. The apps read the same API (/v1/proactive/*).
 */

export const SOURCES = ['infra', 'mail', 'documents', 'calendar'];
export const NUMBERS = ['budget_hour', 'budget_day', 'batch_minutes', 'doc_deadline_days'];
export const TIMES = ['quiet_start', 'quiet_end', 'digest_time'];
export const LISTS = ['vip_senders', 'deny_senders', 'important_keywords', 'sensitive_senders', 'digest_senders'];
// event funnel (SPEC §226): switches that change what the person receives start OFF
export const FLAGS = ['funnel_contacts', 'promotion', 'urgent_mail_wakes', 'why_in_push'];
export const SHADOW = ['mail', 'documents'];
export const OWNER_LISTS = ['infra_benign', 'infra_critical'];

const lines = v => (Array.isArray(v) ? v : []).join('\n');
const split = s => String(s || '').split(/[\n,;]/).map(x => x.trim()).filter(Boolean);

/** GET /v1/proactive/prefs → form values (lists one per line). */
export function formFromPrefs(prefs) {
  const p = prefs || {};
  const f = { enabled: p.enabled !== false, digest_enabled: p.digest_enabled !== false,
    sources: {}, infra_agent: p.infra_agent || '', infra_daily_dedup: !!p.infra_daily_dedup, shadow: {} };
  for (const k of FLAGS) f[k] = !!p[k];
  for (const k of SHADOW) f.shadow[k] = !!(p.shadow || {})[k];
  for (const s of SOURCES) f.sources[s] = !!(p.sources || {})[s];
  for (const k of NUMBERS) f[k] = Number.isInteger(p[k]) ? p[k] : (p.defaults || {})[k];
  for (const k of TIMES) f[k] = typeof p[k] === 'string' ? p[k] : '';
  for (const k of [...LISTS, ...OWNER_LISTS]) f[k] = lines(p[k]);
  return f;
}

/**
 * Form values → PUT body. Numbers outside `limits` and malformed times are
 * reported in `errors` (field names) instead of being sent.
 * @param {Object} form
 * @param {{owner?: boolean, limits?: Object}} opts
 */
export function prefsFromForm(form, { owner = false, limits = {} } = {}) {
  const f = form || {};
  const body = { enabled: !!f.enabled, digest_enabled: !!f.digest_enabled, sources: {}, shadow: {} };
  for (const k of FLAGS) body[k] = !!f[k];
  for (const k of SHADOW) body.shadow[k] = !!(f.shadow || {})[k];
  const errors = [];
  for (const s of SOURCES) {
    if (s === 'infra' && !owner) continue;
    body.sources[s] = !!(f.sources || {})[s];
  }
  for (const k of NUMBERS) {
    const n = Number.parseInt(String(f[k] ?? ''), 10);
    const lim = limits[k] || {};
    if (!Number.isInteger(n) || (lim.min !== undefined && n < lim.min) || (lim.max !== undefined && n > lim.max)) {
      errors.push(k);
    } else body[k] = n;
  }
  if (body.budget_hour !== undefined && body.budget_day !== undefined && body.budget_day > 0
      && body.budget_hour > body.budget_day) errors.push('budget_hour');
  for (const k of TIMES) {
    const v = String(f[k] || '').trim();
    if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(v)) errors.push(k);
    else body[k] = v;
  }
  for (const k of LISTS) body[k] = split(f[k]);
  if (owner) {
    for (const k of OWNER_LISTS) body[k] = split(f[k]);
    body.infra_agent = String(f.infra_agent || '').trim();
    body.infra_daily_dedup = !!f.infra_daily_dedup;
  }
  return { body, errors };
}

/** Order of the log groups: what waits for the person first. */
export const GROUPS = ['pending', 'done', 'queued', 'digest', 'resolved', 'dropped', 'failed', 'shadow'];

/** The group an event of the log belongs to. */
export function groupOf(ev) {
  const a = (ev && ev.action) || null;
  if (a && a.state === 'pending' && a.kind !== 'fix') return 'pending';
  return GROUPS.includes(ev && ev.status) ? ev.status : 'done';
}

/** Events → [{group, events}] in GROUPS order, empty groups omitted. */
export function groupEvents(events) {
  const by = {};
  for (const ev of events || []) (by[groupOf(ev)] ||= []).push(ev);
  return GROUPS.filter(g => by[g]).map(g => ({ group: g, events: by[g] }));
}

/** Dropped events counted by rule, most first (the «scartate» line). */
export function dropCounts(events) {
  const c = {};
  for (const ev of events || []) {
    if (ev.status !== 'dropped') continue;
    const r = ev.rule || '—';
    c[r] = (c[r] || 0) + (ev.count || 1);
  }
  return Object.entries(c).sort((a, b) => b[1] - a[1]).map(([rule, count]) => ({ rule, count }));
}

/** What a proposal lets the person do: 'send' | 'remind' | 'approve_on_phone' | null. */
export function actionKind(ev) {
  const a = ev && ev.action;
  if (!a) return null;
  if (a.kind === 'fix') return a.state === 'pending' ? 'approve_on_phone' : null;
  if (a.state !== 'pending') return null;
  return a.kind === 'reply' ? 'send' : a.kind === 'reminder' ? 'remind' : null;
}

/** SPEC §705: «Riprendi in chat» is offered on an infra event only when the server said so (owner, flag on). */
export const canResumeChat = ev => !!ev && ev.source === 'infra' && ev.can_chat === true;

/** Same-origin chat page path of the conversation the server returned (`web_path`), else null. */
export function chatHref(res) {
  const p = res && res.web_path;
  return typeof p === 'string' && /^\/chat\.html\?c=[A-Za-z0-9_-]{1,64}$/.test(p) ? p : null;
}

/** "HH:MM" of an epoch-seconds timestamp in the browser's zone. */
export function hhmm(ts) {
  const d = new Date((ts || 0) * 1000);
  return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
}

// ── «Luoghi e tempi» (SPEC §176): leave-time alerts and place triggers ──────

export const CONTEXT_BOOLS = ['leave_alerts', 'place_triggers', 'shop_reminders', 'home_summary',
  'announce_return', 'llm_phrasing'];
export const PLACE_KINDS = ['home', 'work', 'shop', 'other'];
export const LEAVE_MODES = ['auto', 'bicycle', 'pedestrian'];

/** GET /v1/proactive/context → form values (places as editable rows). */
export function contextForm(ctx) {
  const c = ctx || {};
  const d = c.defaults || {};
  const f = { places: [] };
  for (const k of CONTEXT_BOOLS) f[k] = typeof c[k] === 'boolean' ? c[k] : !!d[k];
  f.leave_margin_min = Number.isInteger(c.leave_margin_min) ? c.leave_margin_min : (d.leave_margin_min ?? 10);
  f.leave_mode = LEAVE_MODES.includes(c.leave_mode) ? c.leave_mode : 'auto';
  for (const p of c.places || []) {
    f.places.push({ id: p.id || '', name: p.name || '', kind: PLACE_KINDS.includes(p.kind) ? p.kind : 'other',
      address: p.address || '', radius_m: p.radius_m ?? '', lat: p.lat, lon: p.lon });
  }
  return f;
}

/**
 * Form values → PUT /v1/proactive/context body. A place keeps its id and
 * coordinates while its address is unchanged (no new geocoding); a changed
 * address drops them so the server geocodes it. Errors: field names, or
 * `place:<n>` for the n-th row (1-based).
 */
export function contextFromForm(form, { limits = {}, original = [] } = {}) {
  const f = form || {};
  const body = { places: [] };
  const errors = [];
  for (const k of CONTEXT_BOOLS) body[k] = !!f[k];
  const m = Number.parseInt(String(f.leave_margin_min ?? ''), 10);
  const lm = limits.leave_margin_min || { min: 0, max: 60 };
  if (!Number.isInteger(m) || m < lm.min || m > lm.max) errors.push('leave_margin_min');
  else body.leave_margin_min = m;
  body.leave_mode = LEAVE_MODES.includes(f.leave_mode) ? f.leave_mode : 'auto';
  const lr = limits.radius_m || { min: 50, max: 1000 };
  const before = new Map((original || []).map(p => [p.id, p]));
  (f.places || []).forEach((p, i) => {
    const name = String(p.name || '').trim();
    const address = String(p.address || '').trim();
    if (!name && !address) return;                       // an empty row: ignored
    const out = { name, kind: PLACE_KINDS.includes(p.kind) ? p.kind : 'other', address };
    if (p.id) out.id = p.id;
    const prev = p.id ? before.get(p.id) : null;
    if (prev && prev.address === address && Number.isFinite(prev.lat) && Number.isFinite(prev.lon)) {
      out.lat = prev.lat; out.lon = prev.lon;
    }
    const r = String(p.radius_m ?? '').trim();
    if (r) {
      const n = Number.parseInt(r, 10);
      if (!Number.isInteger(n) || n < lr.min || n > lr.max) { errors.push('place:' + (i + 1)); return; }
      out.radius_m = n;
    }
    if (!name || (!address && out.lat === undefined)) { errors.push('place:' + (i + 1)); return; }
    body.places.push(out);
  });
  if (body.places.length > (limits.places || 20)) errors.push('places');
  return { body, errors };
}


/** The log row can take «Non urgente» / «Era urgente» (mail and documents only). */
export const canFeedback = ev => !!ev && (ev.source === 'mail' || ev.source === 'documents') && ev.status !== 'dropped';

/** Shadow counters (GET /v1/proactive/shadow) → one line's numbers, or null when no source is in trial. */
export function shadowSummary(rep) {
  const src = (rep && rep.sources) || {};
  const names = Object.keys(src);
  if (!names.length) return null;
  return {
    total: names.reduce((n, k) => n + (src[k].total || 0), 0),
    days: Math.max(...names.map(k => src[k].days_running || 0)),
    target: rep.target_days || 14,
    done: names.every(k => src[k].done),
  };
}
