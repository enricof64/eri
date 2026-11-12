/**
 * Approvals shown in the conversation (SPEC §26.3). When ERI asks to run an
 * action that needs the owner's approval, and the request comes from the
 * conversation on screen, the server sends `approval_request` on the
 * WebSocket (and `approval_update` when it is decided or done).
 *
 * The web chat shows the card; it can approve only if the server says so
 * (`can_approve` + `nonce`): an approver token, or the owner's own web chat
 * after a real login (SPEC §26.3). Otherwise the card says «Approve on the
 * phone» and the phone gets the push. When the web can approve, the button
 * opens an explicit confirmation that repeats the action and its parameters
 * (from the SERVER's structured fields, never from message text).
 *
 * Pure helpers, no DOM: tested in node (mem0-dashboard/tests/approvals.test.mjs).
 */

const HEX32 = /^[0-9a-f]{32}$/;
const IMAGE = /^\/v1\/app\/approvals\/[0-9a-f]{32}\/image$/;

/** Keep only what the card needs, with safe types. */
export function cleanCard(a) {
  if (!a || typeof a !== 'object' || !HEX32.test(String(a.id || ''))) return null;
  return {
    id: String(a.id),
    kind: String(a.kind || 'ops'),
    title: String(a.title || a.text || ''),
    body: String(a.body || ''),
    agent: String(a.agent || ''),
    paramsText: String(a.params_text || ''),
    status: String(a.status || 'pending'),
    expires: Number(a.expires) || 0,
    canApprove: a.can_approve === true && HEX32.test(String(a.nonce || '')),
    nonce: HEX32.test(String(a.nonce || '')) ? String(a.nonce) : null,
    summary: a.summary ? String(a.summary) : '',
    result: a.result ? String(a.result) : '',
    outcomeTitle: a.outcome_title ? String(a.outcome_title) : '',
    // SPEC §157.3: the page with the element to click outlined, and the label
    // of «allow for this session» (only while pending, only when offered)
    image: IMAGE.test(String(a.image || '')) ? String(a.image) : '',
    remember: typeof a.remember === 'string' ? a.remember.slice(0, 120) : '',
  };
}

/** Merge an incoming card into the list (an update never brings the nonce back). */
export function applyCard(cards, incoming) {
  const c = cleanCard(incoming);
  if (!c) return cards;
  const i = cards.findIndex(x => x.id === c.id);
  if (i < 0) return cards.concat([c]);
  const old = cards[i];
  const merged = {
    ...old, ...c,
    title: c.title || old.title, body: c.body || old.body, paramsText: c.paramsText || old.paramsText,
    image: c.image || old.image, remember: c.status === 'pending' ? (c.remember || old.remember) : '',
    nonce: c.nonce || (c.status === 'pending' ? old.nonce : null),
  };
  merged.canApprove = merged.status === 'pending' && !!merged.nonce && (c.canApprove || old.canApprove);
  return cards.map((x, j) => (j === i ? merged : x));
}

/** Can this client answer the card now? */
export function actionable(card, nowSec = Date.now() / 1000) {
  return !!card && card.canApprove && card.status === 'pending' && card.expires > nowSec;
}

// A final outcome (SPEC §26.5): the card leaves the fixed area of the chat
// and the result lives on instead as a normal timeline entry (the server's
// `approval_outcome` note, already placed where it happened in the history).
const TERMINAL = new Set(['executed', 'failed', 'denied', 'expired', 'cancelled']);

/** Still shown in the chat's fixed approval area: pending, or approved and
 * running. A card with a final status is dropped there — SPEC §26.5. */
export function pinned(card) {
  return !!card && !TERMINAL.has(card.status);
}

/**
 * The outcome events of a resolved approval's history message (`kind:
 * "approval_outcome"`): every one of a debounced batch settled together
 * (`m.approvals`, SPEC §26.7), or the single `m.event` (an older server, or
 * a silent note, §26.5). `[]` when neither is there.
 */
export function outcomeEvents(m) {
  if (!m || typeof m !== 'object') return [];
  if (Array.isArray(m.approvals) && m.approvals.length) return m.approvals;
  return m.event && typeof m.event === 'object' ? [m.event] : [];
}

const OUTCOME_ICON = { failed: 'error', denied: 'block', expired: 'schedule', cancelled: 'cancel' };

/** Material icon for an outcome event's status: a check mark unless it failed. */
export function outcomeIcon(status) {
  return OUTCOME_ICON[status] || 'task_alt';
}

/**
 * The explicit confirmation of an in-chat decision (SPEC §26.3): the action
 * and its parameters repeated from the SERVER's structured fields (the
 * card's title = its `text`, and `params_text`), never from message text.
 * `null` when the card is not actionable.
 */
export function confirmCopy(card, nowSec = Date.now() / 1000) {
  if (!card || !actionable(card, nowSec)) return null;
  return {
    action: card.title || card.paramsText || '',
    params: card.paramsText || '',
  };
}

/** «1:45» */
export function countdown(card, nowSec = Date.now() / 1000) {
  const s = Math.max(0, Math.floor(card.expires - nowSec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/** i18n suffix of the card's state (`tab.chat.approval.state.<key>`). */
export function stateKey(card, nowSec = Date.now() / 1000) {
  if (card.status === 'pending') return card.expires > nowSec ? (card.canApprove ? 'pending' : 'phone') : 'expired';
  return ['approved', 'executed', 'failed', 'denied', 'expired', 'cancelled'].includes(card.status)
    ? card.status : 'pending';
}

/** Pretty JSON for «Technical details» (the raw text when it is not JSON). */
export function details(result) {
  const t = String(result || '').trim().replace(/^\[[^\]\n]{1,120}\]\s*\n/, '');
  if (!t) return '';
  try { return JSON.stringify(JSON.parse(t), null, 2); } catch { return t; }
}
