// SPDX-License-Identifier: MPL-2.0
/**
 * Agent ledger view (docs/dev/agent-ledger.md): the pure part. What the server sends for a project's entries, grouped and
 * labelled for a person who judges them. No DOM, no network: tests/ledger.test.mjs. The server decides every rule (scope,
 * trust, expiry); this only keeps junk out of the page and says what a button may do.
 */
export const OUTCOMES = ['failed', 'partial', 'worked'];
export const TRUSTS = ['machine_verified', 'agent_reported', 'person_confirmed'];
export const ACTIONS = ['confirm', 'correct', 'archive'];

const str = v => (typeof v === 'string' ? v : '');
const num = v => (Number.isFinite(Number(v)) ? Number(v) : 0);

/** Is the ledger off on this server? (503 `ledger.disabled`/`ledger.unavailable`, or an older server without the route.) */
export const isOff = e => !!e && (e.status === 503 || e.status === 404);

export function normalizeEntry(e) {
  e = e && typeof e === 'object' ? e : {};
  return {
    id: num(e.id), subject: str(e.subject), outcome: OUTCOMES.includes(e.outcome) ? e.outcome : 'partial',
    approach: str(e.approach), reason: str(e.reason),
    trust: TRUSTS.includes(e.trust) ? e.trust : 'agent_reported', confidence: num(e.confidence),
    times: Math.max(1, num(e.times) || 1), afterWarning: num(e.repeated_after_warning),
    contradicted: e.contradicted === true, stale: e.stale === true, support: num(e.support),
    lastSeen: str(e.last_seen), expires: str(e.expires), status: ['live', 'expired', 'archived'].includes(e.status) ? e.status : 'live',
    agent: str(e.agent), evidence: (Array.isArray(e.evidence) ? e.evidence : []).map(str).filter(Boolean).slice(0, 8),
  };
}

export function normalize(d) {
  const rows = d && Array.isArray(d.entries) ? d.entries : [];
  return { entries: rows.map(normalizeEntry).filter(x => x.id > 0), more: !!(d && d.more) };
}

/** `{failed: [...], partial: [...], worked: [...]}`, the order inside each group kept. */
export function group(entries) {
  const out = { failed: [], partial: [], worked: [] };
  for (const e of entries) out[e.outcome].push(e);
  return out;
}

/** How many times the same failure came back: `times - 1` for a failed entry, 0 otherwise. */
export const sameFailureAgain = e => (e.outcome === 'failed' ? Math.max(0, e.times - 1) : 0);

/** Whole days until the entry expires (0 when today or past), or null when the date is unknown. */
export function daysLeft(e, now = Date.now()) {
  const ms = Date.parse(e.expires);
  return Number.isFinite(ms) ? Math.max(0, Math.ceil((ms - now) / 86400000)) : null;
}

/** The totals shown above the list. */
export function totals(entries) {
  const g = group(entries);
  return { failed: g.failed.length, partial: g.partial.length, worked: g.worked.length,
    again: entries.reduce((n, e) => n + sameFailureAgain(e), 0),
    afterWarning: entries.reduce((n, e) => n + (e.outcome === 'failed' ? e.afterWarning : 0), 0) };
}

/** What the person may do with an entry: a live one can be confirmed (unless already), corrected and archived. */
export function actionsFor(e) {
  if (e.status !== 'live') return [];
  return e.trust === 'person_confirmed' ? ['correct', 'archive'] : ['confirm', 'correct', 'archive'];
}

/** The body of a review request; the reason is only sent for a correction and must not be empty for a failure. */
export function reviewBody(project, action, { outcome = '', reason = '', current } = {}) {
  if (!ACTIONS.includes(action)) throw new Error('bad action');
  const body = { project, action };
  if (action === 'correct') {
    if (outcome && OUTCOMES.includes(outcome)) body.outcome = outcome;
    body.reason = str(reason).trim();
    if ((body.outcome || current?.outcome) === 'failed' && !body.reason && !current?.reason) throw new Error('reason_required');
  }
  return body;
}
