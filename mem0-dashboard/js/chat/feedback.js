// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «Non va» on an ERI answer (SPEC §152): no DOM, unit-tested in
 * tests/chat-feedback.test.mjs. The dialog is in feedback-ui.js.
 *
 * The server decides (only the conversation's owner, only answers); these
 * helpers only hide the button where it would be refused, and turn the
 * report into what the dialog shows.
 */

/** May the viewer report this conversation's answers? Its owner only:
 * not a shared account's chat, and in a work space only the chat's author. */
export function canReport(conv, me) {
  if (!conv || conv.shared || conv.read_only) return false;
  if (conv.space_id) return !!conv.author && !!me && conv.author === me.user_id;
  return true;
}

export function feedbackPath(cid, mid) {
  return `/v1/history/conversations/${encodeURIComponent(cid)}/messages/${encodeURIComponent(mid)}/feedback`;
}

/** POST body: the optional one-line note, spaces collapsed, at most 300 characters. */
export function feedbackBody(note) {
  return { note: String(note || '').replace(/\s+/g, ' ').trim().slice(0, 300) };
}

const CATEGORIES = ['retrieval', 'tool_error', 'timeout', 'reasoning', 'prompt', 'ux', 'data'];
const LEVELS = ['low', 'medium', 'high'];

/**
 * GET/POST answer → the dialog's view:
 * { state: 'none'|'queued'|'running'|'done'|'failed', note, verdict: {…}|null,
 *   ticket: {key}|null, ticketSkipped: '' | code }.
 * Unknown categories/levels fall back to safe values (keys exist for them).
 */
export function feedbackView(raw) {
  const f = raw && typeof raw === 'object' ? (raw.feedback !== undefined ? raw.feedback : raw) : null;
  if (!f) return { state: 'none', note: '', verdict: null, ticket: null, ticketSkipped: '' };
  const state = ['queued', 'running', 'done', 'failed'].includes(f.status) ? f.status : 'queued';
  let verdict = null;
  if (f.verdict && typeof f.verdict === 'object') {
    const v = f.verdict;
    verdict = {
      whatWentWrong: String(v.what_went_wrong || ''),
      cause: String(v.cause || ''),
      evidence: Array.isArray(v.evidence) ? v.evidence.map(String).filter(Boolean) : [],
      category: CATEGORIES.includes(v.category) ? v.category : 'reasoning',
      severity: LEVELS.includes(v.severity) ? v.severity : 'medium',
      confidence: LEVELS.includes(v.confidence) ? v.confidence : 'low',
      fix: String(v.fix || ''),
    };
  }
  const ticket = f.ticket && (f.ticket.key || f.ticket.id)
    ? { key: String(f.ticket.key || f.ticket.id), spaceId: f.ticket.space_id || '', projectId: f.ticket.project_id || '' }
    : null;
  return { state, note: String(f.note || ''), verdict, ticket, ticketSkipped: f.ticket_skipped ? String(f.ticket_skipped) : '' };
}

/** Still working: the dialog polls again. */
export const pending = view => view.state === 'queued' || view.state === 'running';

/** The settings menu of «Progetto per le segnalazioni»: '' (none) then one
 * entry per project of each active work space, value `ws_…/<project id>`. */
export function feedbackProjectChoices(spaceProjects) {
  const out = [{ id: '', label: null }];
  for (const sp of Array.isArray(spaceProjects) ? spaceProjects : []) {
    if (!sp || !sp.space || !sp.space.id) continue;
    for (const p of Array.isArray(sp.projects) ? sp.projects : []) {
      if (!p || !p.id || p.status === 'archived') continue;
      out.push({ id: `${sp.space.id}/${p.id}`, label: `${sp.space.name || sp.space.id} › ${p.name || p.key || p.id}` });
    }
  }
  return out;
}
