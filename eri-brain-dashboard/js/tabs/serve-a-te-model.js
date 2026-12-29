// SPDX-License-Identifier: MPL-2.0
/**
 * «Serve a te» (SPEC §421) — pure functions for the section and the nav probe. No imports, no DOM. Tested in
 * tests/serve-a-te.test.mjs. The card is a VIEW of `GET /v1/app/needs-you` (the apps read the same JSON); nothing
 * here is stored, and a count of 0 draws nothing.
 */

export const KINDS = ['approval', 'ask', 'agent_proposal', 'failed_run', 'connector', 'draft', 'digest', 'proposed_done',
  'crew_gate', 'code_waiting', 'bank_consent'];

/** Material Symbols name of a kind (fonts/material-symbols.txt). */
export const KIND_ICON = {
  approval: 'task_alt', ask: 'help', agent_proposal: 'smart_toy', failed_run: 'error',
  connector: 'link_off', draft: 'edit_note', digest: 'inbox', proposed_done: 'task_alt',
  crew_gate: 'rate_review', code_waiting: 'terminal', bank_consent: 'account_balance_wallet',
};

/** Sources the server may report in `degraded` (collector names). */
export const SOURCES = ['approvals', 'ask', 'proposals', 'schedules', 'connectors', 'proactive', 'crew_gates', 'code_sessions', 'bank',
  'integrations'];

/**
 * The server's JSON → what the section draws. Tolerant on purpose: a missing field is empty, an unknown kind keeps
 * its row with a generic icon, a row without id or title is dropped (it could not be told apart or read).
 */
export function normalize(d) {
  const o = d && typeof d === 'object' ? d : {};
  const items = (Array.isArray(o.items) ? o.items : [])
    .filter(i => i && typeof i.id === 'string' && i.id && typeof i.title === 'string' && i.title)
    .map(i => ({
      id: i.id, kind: KINDS.includes(i.kind) ? i.kind : 'other', title: i.title,
      since: Number.isFinite(i.since) ? i.since : 0,
      severity: ['info', 'normal', 'warning'].includes(i.severity) ? i.severity : 'normal',
      action: i.action && typeof i.action === 'object' ? { target: String(i.action.target || ''), id: String(i.action.id || '') } : { target: '', id: '' },
    }));
  const count = Number.isInteger(o.count) && o.count >= items.length ? o.count : items.length;
  return { count, items, more: Math.max(0, count - items.length),
    degraded: (Array.isArray(o.degraded) ? o.degraded : []).filter(x => typeof x === 'string') };
}

/** The nav badge: the true count, 0 when the card is empty. */
export const badgeCount = d => normalize(d).count;

/** The icon of a kind. */
export const iconFor = kind => KIND_ICON[kind] || 'notifications';

/**
 * Where a row's one action goes in the dashboard: `{tab, conversation?, section?}`, or null when it has no place
 * here (the row then shows no button). Approvals and proposals are decided in the chat, connectors and the
 * proactive log live in Impostazioni.
 */
export function destination(item) {
  const a = (item && item.action) || {};
  switch (a.target) {
    case 'conversation': return a.id ? { tab: 'chat', conversation: a.id } : { tab: 'chat' };
    case 'agent_proposals': return { tab: 'chat', studio: 'proposals' };   // SPEC §428: straight to the Studio's Proposals tab
    case 'approvals': return { tab: 'chat' };   // the card waits in its conversation: the list is one tap away
    case 'schedule': return { tab: 'chat', view: 'auto-schedules' };   // the Scheduled page, where the failed run is listed
    case 'connector': return { tab: 'sistema', section: 'servizi' };
    case 'proactive': return { tab: 'sistema', section: 'proattivo' };
    case 'crew_run': return { tab: 'crews' };   // the run and its gate are on the crew's page
    case 'code_session': return { tab: 'chat' };   // a session without a chat: ERI Code lives in the chat
    case 'finance': return { tab: 'finanza' };   // the bank connections are on the Finance page
    default: return null;
  }
}

/**
 * What a failed read of the endpoint means for the menu and the section:
 *  - `off`: 404 `needs_you.disabled` (or an old server's plain 404): the entry is not offered and nothing is said;
 *  - `refused`: 403: a token that cannot have the card (a service token): same, nothing offered;
 *  - `error`: anything else (network, 5xx): the entry stays if it was offered, and the section says what failed.
 */
export function classifyError(e) {
  const status = e && e.status;
  if (status === 404) return 'off';
  if (status === 403) return 'refused';
  return 'error';
}
