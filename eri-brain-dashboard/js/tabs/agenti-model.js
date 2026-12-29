// SPDX-License-Identifier: MPL-2.0
/**
 * Agents page: pure functions over `GET /v1/agents/activity`. No imports, no DOM. Tested in tests/agenti.test.mjs.
 * The page is a view; the server decides every state and the order.
 */

export const STATES = ['waiting', 'working', 'failed', 'paused', 'idle'];
export const KINDS = ['agent', 'crew', 'consult', 'code', 'mail'];
export const KIND_ICON = { agent: 'smart_toy', crew: 'account_tree', consult: 'forum', code: 'code', mail: 'mail' };
export const SOURCES = ['roster', 'crews', 'consults', 'code', 'mail'];

/** Tolerant decode: junk rows dropped, unknown kind/state tamed, never throws. */
export function normalize(d) {
  const o = d && typeof d === 'object' ? d : {};
  const rows = (Array.isArray(o.rows) ? o.rows : [])
    .filter(r => r && typeof r.id === 'string' && r.id && typeof r.name === 'string')
    .map(r => ({
      kind: KINDS.includes(r.kind) ? r.kind : 'agent', id: r.id, name: r.name || r.id,
      state: STATES.includes(r.state) ? r.state : 'idle', detail: typeof r.detail === 'string' ? r.detail : '',
      since: Number.isFinite(r.since) ? r.since : 0,
      steps: Number.isInteger(r.step_count) ? r.step_count : 0,
      route: r.open && typeof r.open.route === 'string' ? r.open.route : '',
    }));
  return { rows, degraded: (Array.isArray(o.degraded) ? o.degraded : []).filter(x => typeof x === 'string') };
}

/** The «in progress now» list: what runs or failed; idle and paused agents are only counted. */
export function split(d) {
  const live = d.rows.filter(r => r.state === 'working' || r.state === 'failed' || r.state === 'waiting');
  const quiet = d.rows.filter(r => r.state === 'idle' || r.state === 'paused').length;
  return { live, quiet };
}

export const iconFor = kind => KIND_ICON[kind] || 'smart_toy';

/** Where a row opens in the dashboard (`{tab, conversation?, code?, studio?}`) or null. */
export function destination(row) {
  const r = row.route || '';
  let m;
  if ((m = /^brain:\/\/chat\/([A-Za-z0-9_-]+)/.exec(r))) return { tab: 'chat', conversation: m[1] };
  if (row.kind === 'crew') return { tab: 'crews' };
  if (row.kind === 'agent') return { tab: 'chat', studio: 'roster' };
  if (row.kind === 'code' && /^[A-Za-z0-9_-]{1,64}$/.test(row.id)) return { tab: 'chat', code: row.id };
  return null;
}
