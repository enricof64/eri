// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Proposals inbox (docs/brain-assist/SPEC.md §264, §423) — the pure part: grouping across agents, the frozen
 * call as readable text, ages, which errors get a friendly message. No DOM, so `node --test` covers it
 * (tests/proposals.test.mjs); the page is js/chat/proposals-ui.js.
 *
 * Nothing here decides anything: approving/rejecting is the server's call (strong approver, the person the
 * run acted for, once only). A state this build does not know renders as «open» and gets no buttons.
 */

export const STATES = ['pending', 'approved', 'rejected', 'executed', 'failed'];

/** Known state, else `open` (additive states must never break an older client). */
export const stateOf = s => (STATES.includes(s) ? s : 'open');
/** Only a pending proposal can be decided. */
export const canDecide = r => !!r && r.status === 'pending';

/** Rows grouped by agent: biggest queue first, oldest proposal first inside a group. */
export function groupByAgent(rows) {
  const by = new Map();
  for (const r of rows || []) {
    if (!r || !r.id) continue;
    const k = r.agent_id || '';
    if (!by.has(k)) by.set(k, { agent_id: k, name: r.agent_name || '', rows: [] });
    by.get(k).rows.push(r);
  }
  const out = [...by.values()];
  for (const g of out) g.rows.sort((a, b) => (a.created || 0) - (b.created || 0));
  return out.sort((a, b) => b.rows.length - a.rows.length || a.name.localeCompare(b.name));
}

const clip = (s, n) => (s.length > n ? s.slice(0, n - 1) + '…' : s);

/** The frozen call as lines `name: value` (values are already redacted by the server). */
export function paramLines(params, max = 12) {
  if (!params || typeof params !== 'object') return [];
  return Object.entries(params).slice(0, max).map(([k, v]) => ({
    name: k, value: clip(typeof v === 'string' ? v : JSON.stringify(v) ?? '', 240),
  }));
}

/** `{unit, n}` for an age in seconds: unit is `m`, `h` or `d` (a minute at least). */
export function ageParts(sec) {
  const s = Math.max(0, Number(sec) || 0);
  if (s < 3600) return { unit: 'm', n: Math.max(1, Math.floor(s / 60)) };
  if (s < 86400) return { unit: 'h', n: Math.floor(s / 3600) };
  return { unit: 'd', n: Math.floor(s / 86400) };
}

/** Age of a row: the server's `age_s`, else computed from `created` (epoch seconds). */
export const rowAge = (r, nowMs = Date.now()) => (r && typeof r.age_s === 'number' ? r.age_s : Math.max(0, nowMs / 1000 - ((r && r.created) || 0)));

/** i18n key suffix of the message for a failed decision, or '' to show the server's own text. */
export function decideErrorKey(err) {
  const c = err && err.code;
  if (c === 'agents.proposal_decided') return 'decided';
  if (c === 'agents.proposal_forbidden') return 'forbidden';
  if (c === 'agents.proposal_not_found') return 'gone';
  return '';
}

/** Tab badge: the number waiting (0 hides it). */
export const badgeCount = d => Math.max(0, Number(d && d.pending) || 0);
