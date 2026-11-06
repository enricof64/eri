/**
 * ERI proattivo (SPEC §164) — pure functions for the settings form and the
 * «Cosa ha fatto ERI oggi» log. No imports, no DOM. Tested in
 * tests/proattivo.test.mjs. The apps read the same API (/v1/proactive/*).
 */

export const SOURCES = ['infra', 'mail', 'documents', 'calendar'];
export const NUMBERS = ['budget_hour', 'budget_day', 'batch_minutes', 'doc_deadline_days'];
export const TIMES = ['quiet_start', 'quiet_end', 'digest_time'];
export const LISTS = ['vip_senders', 'deny_senders', 'important_keywords'];
export const OWNER_LISTS = ['infra_benign', 'infra_critical'];

const lines = v => (Array.isArray(v) ? v : []).join('\n');
const split = s => String(s || '').split(/[\n,;]/).map(x => x.trim()).filter(Boolean);

/** GET /v1/proactive/prefs → form values (lists one per line). */
export function formFromPrefs(prefs) {
  const p = prefs || {};
  const f = { enabled: p.enabled !== false, digest_enabled: p.digest_enabled !== false,
    sources: {}, infra_agent: p.infra_agent || '' };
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
  const body = { enabled: !!f.enabled, digest_enabled: !!f.digest_enabled, sources: {} };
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
  }
  return { body, errors };
}

/** Order of the log groups: what waits for the person first. */
export const GROUPS = ['pending', 'done', 'queued', 'digest', 'resolved', 'dropped', 'failed'];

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

/** "HH:MM" of an epoch-seconds timestamp in the browser's zone. */
export function hhmm(ts) {
  const d = new Date((ts || 0) * 1000);
  return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
}
