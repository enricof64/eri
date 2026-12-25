// SPDX-License-Identifier: MPL-2.0
/**
 * Files > To tidy (SPEC §999.5): the decision cards and the weekly «sistemiamo» session, pure part: no DOM, no fetch, so `node --test` covers it.
 * The server decides and validates everything again; this file only turns its answers into things to draw and its buttons into request bodies.
 * File and folder names are CONTENT: they never go through t(), only through escHtml where they are drawn.
 */

// Every URL is written out in full: the allowlist test reads these literals and checks them against nginx and the server's routes.
export const CARDS_URL = '/assist/v1/filing/cards';
export const SESSION_URL = '/assist/v1/filing/session';
export const SESSION_START_URL = '/assist/v1/filing/session/start';
export const cardUrl = (id, action) => ({
  approve: `/assist/v1/filing/cards/${encodeURIComponent(id)}/approve`,
  other: `/assist/v1/filing/cards/${encodeURIComponent(id)}/other`,
  keep: `/assist/v1/filing/cards/${encodeURIComponent(id)}/keep`,
  later: `/assist/v1/filing/cards/${encodeURIComponent(id)}/later`,
})[action];
export const sessionAnswerUrl = sid => `/assist/v1/filing/session/${encodeURIComponent(sid)}/answer`;

/** The four buttons of a card. «never» is the server's `keep`: this file stays where it is and the card closes (it does not forbid the next one). */
export const CARD_ACTIONS = ['approve', 'other', 'keep', 'later'];

const pathText = path => (Array.isArray(path) ? path : []).join(' / ');

/** What to draw for one card; `null` for anything that is not a card. */
export function cardView(card) {
  if (!card || typeof card.id !== 'string' || typeof card.nonce !== 'string') return null;
  const f = card.folder || {};
  return {
    id: card.id, nonce: card.nonce, name: String(card.name || ''), source: String(card.source || ''),
    space: String(f.space || ''), uid: String(f.uid || ''), path: pathText(f.path), reason: String(card.reason || ''), warning: String(card.warning || ''),
    // a shared-space warning turns the default into «keep it where it is»; the folder becomes an explicit «anyway»
    keepFirst: card.default === 'keep',
    others: (card.others || []).map(o => ({ space: String(o.space || ''), uid: String(o.uid || ''), path: pathText(o.path) })).filter(o => o.uid),
    anyway: (card.anyway || []).map(o => ({ space: String(o.space || ''), uid: String(o.uid || ''), path: pathText(o.path) })).filter(o => o.uid),
  };
}

/** The body of a tap. `pick` = `{space, uid}` of the folder chosen with «another place» (or the «anyway» one); `anyway` is the explicit word for a warned folder. */
export function cardBody(view, action, pick = null, anyway = false) {
  const body = { nonce: view.nonce };
  if (action === 'other' && pick) { body.space = pick.space; body.folder = pick.uid; }
  if (anyway) body.anyway = true;
  return body;
}

/** The folders a person may pick for «another place»: only folders the policies list with a uid (the server refuses any other), filtered by what was typed. */
export function folderChoices(policies, query = '', limit = 8) {
  const q = String(query || '').trim().toLocaleLowerCase();
  const out = [];
  const walk = (nodes, space, trail) => (nodes || []).forEach(n => {
    const path = [...trail, n.name];
    if (n.uid && !(n.role === 'archive')) out.push({ space, uid: n.uid, path: pathText(path) });
    walk(n.children, space, path);
  });
  for (const [space, pol] of Object.entries(policies || {})) walk(pol?.taxonomy, space, []);
  const hit = q ? out.filter(f => f.path.toLocaleLowerCase().includes(q)) : out;
  return hit.slice(0, limit);
}

/** `mm:ss` for the timer the person sees. */
export function clock(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}

export const STEP_KINDS = ['card', 'group', 'rule', 'audit', 'backlog'];
const ACTIONS_OF = { card: ['yes', 'skip'], group: ['yes', 'skip'], backlog: ['yes', 'no', 'skip'], rule: ['yes', 'no'], audit: ['yes', 'no'] };

/** What to draw for one step of the session. An unknown kind (a newer server) is drawn as «skip or stop» only: it can never be answered with a yes by mistake. */
export function stepView(step) {
  if (!step || typeof step !== 'object') return null;
  if (step.closed) return { closed: true, session: String(step.session || ''), message: String(step.message || ''), left: Number(step.left) || 0, seconds: Number(step.seconds_left) || 0 };
  const known = STEP_KINDS.includes(step.kind);
  return {
    closed: false, known, kind: String(step.kind || ''), id: String(step.id || ''), session: String(step.session || ''), seconds: Number(step.seconds_left) || 0,
    actions: known ? ACTIONS_OF[step.kind] : ['skip'],
    folder: pathText(step.folder), space: String(step.space || ''), reason: String(step.reason || step.warning || ''), warning: String(step.warning || ''),
    domain: String(step.domain || ''), docType: String(step.doc_type || ''), correspondent: String(step.correspondent || ''),
    items: (step.items || []).map(i => ({ id: String(i.id || ''), name: String(i.name || i.path || ''), fp: String(i.fp || ''), needsAnyway: !!i.needs_anyway, kind: String(i.kind || ''), to: String(i.to || ''), actionable: i.actionable !== false })),
  };
}

/** The body of an answer: every item with the fingerprint the server gave (a changed fingerprint refuses that item), `anyway` only when the person said so. */
export function answerBody(view, action, anyway = false) {
  const body = { step: view.id, action };
  if (action === 'yes') body.items = view.items.filter(i => i.fp && i.actionable).map(i => ({ id: i.id, fp: i.fp }));
  if (anyway) body.anyway = true;
  return body;
}

/** Whether a step carries the warning that needs an explicit «anyway» before a yes moves anything. */
export const needsAnyway = view => !!view && (view.items || []).some(i => i.needsAnyway);

/** The key of the sentence for a failed request: the status and the server's stable code, never the server's text. */
export function errorKey(status, code) {
  switch (code) {
    case 'filing.bad_nonce': return 'tab.files.tidy_reload';
    case 'filing.sensitive_shared': return 'tab.files.tidy_sensitive';
    case 'filing.folder_gone': return 'tab.files.tidy_folder_gone';
    case 'filing.not_open': case 'filing.duplicate': return 'tab.files.tidy_done_already';
    case 'filing.fetch_blocked': case 'filing.fetch_gate_needed': return 'tab.files.tidy_blocked';
    case 'filing.owner_only': return 'tab.files.org_owner_only';
    case 'filing.no_such_card': return 'tab.files.tidy_reload';
    default: break;
  }
  if (status === 0) return 'tab.files.org_offline';
  if (status >= 500) return 'tab.files.org_unavailable';
  return 'tab.files.tidy_error';
}

/** The sentence after a session answer: how many were done and how many refused (never a list). */
export function outcomeKey(res) {
  if (res?.detail === 'sensitive_shared') return 'tab.files.tidy_sensitive';
  if (res?.detail === 'folder_gone') return 'tab.files.tidy_folder_gone';
  if (res?.refused && !res?.done) return 'tab.files.tidy_refused';
  return res?.done ? 'tab.files.tidy_done' : '';
}
