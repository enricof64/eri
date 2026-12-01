// SPDX-License-Identifier: AGPL-3.0-only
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

import { badge } from './outcome-badge.js';

/** Keep only what the card needs, with safe types. */
export function cleanCard(a) {
  if (!a || typeof a !== 'object' || !HEX32.test(String(a.id || ''))) return null;
  return {
    id: String(a.id),
    kind: String(a.kind || 'ops'),
    title: String(a.title || a.text || ''),
    text: String(a.text || ''),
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
    check: badge(a.outcome_check),          // SPEC §420/§428: the same badge on the card, null unless the server sent a verdict
    // SPEC §157.3: the page with the element to click outlined, and the label
    // of «allow for this session» (only while pending, only when offered)
    image: IMAGE.test(String(a.image || '')) ? String(a.image) : '',
    remember: typeof a.remember === 'string' ? a.remember.slice(0, 120) : '',
    // SPEC §312: the group this request belongs to (only a batchable one has it), its risk flag
    // and the fingerprint the batch call echoes back; the compact outcome row (`display`)
    groupId: HEX24_32.test(String(a.group_id || '')) ? String(a.group_id) : '',
    groupTitle: typeof a.group_title === 'string' ? a.group_title.slice(0, 120) : '',
    risk: a.risk === 'higher' ? 'higher' : 'normal',
    fingerprint: /^[0-9a-f]{8,32}$/.test(String(a.fingerprint || '')) ? String(a.fingerprint) : '',
    display: cleanDisplay(a.display),
  };
}

const HEX24_32 = /^[0-9a-f]{24,32}$/;
const DISPLAY_STATUS = ['done', 'requested', 'failed', 'partial'];

/** The server's readable outcome (SPEC §312.4): `{summary, status, fields[{label,value}]}`, or null. */
export function cleanDisplay(d) {
  if (!d || typeof d !== 'object') return null;
  const fields = (Array.isArray(d.fields) ? d.fields : []).slice(0, 12)
    .filter(f => f && typeof f === 'object' && f.label)
    .map(f => ({ label: String(f.label).slice(0, 60), value: String(f.value ?? '').slice(0, 400) }));
  const out = { summary: String(d.summary || '').slice(0, 300),
    status: DISPLAY_STATUS.includes(d.status) ? d.status : 'done', fields };
  if (d.type === 'progress_list' && Array.isArray(d.items)) { out.type = 'progress_list'; out.raw = d; }
  return out;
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
    groupId: c.groupId || old.groupId, groupTitle: c.groupTitle || old.groupTitle,
    fingerprint: c.status === 'pending' ? (c.fingerprint || old.fingerprint) : '',
    display: c.display || old.display,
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

/**
 * SPEC §393: the note the model reads after an approved MCP tool ran (`kind: "mcp_approval"`, «Done: …» plus the
 * result) repeats what the outcome card shows. `'hide'` = the conversation holds that approval's card or its
 * `approval_outcome` entry; `'trim'` = no card to show: keep only the first line (never the raw result);
 * `null` = not such a note, leave it alone.
 */
export function noteView(m, messages = [], cards = []) {
  if (!m || m.kind !== 'mcp_approval' || m.role === 'user') return null;
  const id = m.approval_id;
  if (id && ((cards || []).some(c => c?.id === id)
    || (messages || []).some(x => x?.kind === 'approval_outcome' && outcomeEvents(x).some(e => e?.approval_id === id)))) return 'hide';
  return 'trim';
}

/** The first line of a note's text («Done: …» / «Failed: …»). */
export function noteFirstLine(text) {
  return String(text || '').split('\n', 1)[0].trim();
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


// ── batch decision (SPEC §312) ──────────────────────────────────────────────

export const BATCH_MAX = 50;

/**
 * What the chat shows for a list of cards: `{type:'single', card}` or, for two or more PENDING cards
 * of the same group that this client can decide and that carry a fingerprint,
 * `{type:'group', id, title, cards}` (placed where the first member is). Everything else stays a
 * single card, as an old client would show it.
 */
export function layout(cards, nowSec = Date.now() / 1000) {
  const byGroup = new Map();
  for (const c of cards) {
    if (c.groupId && c.fingerprint && c.status === 'pending' && actionable(c, nowSec)) {
      (byGroup.get(c.groupId) || byGroup.set(c.groupId, []).get(c.groupId)).push(c);
    }
  }
  const out = [];
  const placed = new Set();
  for (const c of cards) {
    const g = c.groupId ? byGroup.get(c.groupId) : null;
    if (g && g.length >= 2 && g.includes(c)) {
      if (!placed.has(c.groupId)) {
        placed.add(c.groupId);
        out.push({ type: 'group', id: c.groupId, title: g[0].groupTitle, cards: g.slice(0, BATCH_MAX) });
      }
      continue;
    }
    out.push({ type: 'single', card: c });
  }
  return out;
}

/**
 * Selection of a group: every member selected except a `higher`-risk one (it stays unselected
 * and marked until the person ticks it). Keeps the person's own choices when members arrive or
 * leave. `state` = `{on:Set, seen:Set}` or null.
 */
export function syncSelection(state, cards) {
  const ids = new Set(cards.map(c => c.id));
  const on = new Set([...(state?.on || [])].filter(id => ids.has(id)));
  const seen = new Set([...(state?.seen || [])].filter(id => ids.has(id)));
  for (const c of cards) {
    if (seen.has(c.id)) continue;
    seen.add(c.id);
    if (c.risk !== 'higher') on.add(c.id);
  }
  return { on, seen };
}

export function toggleSelection(state, id) {
  const on = new Set(state.on);
  if (on.has(id)) on.delete(id); else on.add(id);
  return { ...state, on };
}

/** «Select all» never selects a higher-risk item; «none» clears. */
export function setAll(state, cards, all) {
  return { ...state, on: new Set(all ? cards.filter(c => c.risk !== 'higher').map(c => c.id) : []) };
}

/** A client-generated id of one decision (kept for a retry). */
export function newBatchId(rand = () => Math.random().toString(16).slice(2)) {
  return `b${rand()}${rand()}`.replace(/[^A-Za-z0-9_-]/g, '').slice(0, 40).padEnd(8, '0');
}

/**
 * The body of `POST /v1/app/approvals/batch`: `approve` = the selected ones (a higher-risk one
 * that is selected carries `confirm_higher`), `deny` = every card of the group. null when empty.
 */
export function batchRequest(group, state, decision, batchId) {
  const pick = decision === 'approve' ? group.cards.filter(c => state?.on?.has(c.id)) : group.cards;
  if (!pick.length || pick.length > BATCH_MAX) return null;
  return {
    group_id: group.id, batch_id: batchId,
    items: pick.map(c => ({
      id: c.id, nonce: c.nonce, decision, fingerprint: c.fingerprint,
      ...(decision === 'approve' && c.risk === 'higher' ? { confirm_higher: true } : {}),
    })),
  };
}

const RESULT_STATUS = { approved: 'approved', denied: 'denied', expired: 'expired' };

/**
 * Apply the per-item results to the cards: approved/denied/expired move the card on (nonce
 * dropped), `already_decided` takes the server's status, an `error` keeps it pending with
 * `errorCode` (shown on its row). Returns `{cards, counts, failed}`; `failed` = the error items.
 */
export function applyBatchResults(cards, results) {
  const counts = {};
  const failed = [];
  let out = cards;
  for (const r of Array.isArray(results) ? results : []) {
    if (!r || typeof r !== 'object') continue;
    counts[r.result] = (counts[r.result] || 0) + 1;
    const i = out.findIndex(c => c.id === r.id);
    if (i < 0) continue;
    if (r.result === 'error') {
      failed.push({ id: r.id, code: String(r.code || 'error') });
      out = out.map((c, j) => (j === i ? { ...c, errorCode: String(r.code || 'error') } : c));
    } else {
      const status = RESULT_STATUS[r.result] || (typeof r.status === 'string' ? r.status : 'approved');
      out = out.map((c, j) => (j === i
        ? { ...c, status, nonce: null, canApprove: false, fingerprint: '', errorCode: '' } : c));
    }
  }
  return { cards: out, counts, failed };
}

/** The i18n key of an item error code (`tab.chat.approval.batch.err.<key>`). */
export function errorKey(code) {
  return ['not_found', 'not_in_group', 'no_batch', 'changed', 'individual_confirmation_required', 'nonce']
    .includes(code) ? code : 'error';
}

// ── compact outcome rows (SPEC §312.4) ──────────────────────────────────────

const ROW_RANK = { failed: 0, partial: 1, expired: 2, cancelled: 3, denied: 4, requested: 5, done: 6 };

/**
 * One executed/failed/denied/expired approval as a compact row: `{key, status, title, summary,
 * fields, tech}`. `status` = done | requested | failed | partial | denied | expired | cancelled.
 * Without a `display` (older server) the row has the title and the summary only.
 */
export function outcomeRow(ev, key = '') {
  const e = ev && typeof ev === 'object' ? ev : {};
  const d = cleanDisplay(e.display);
  let status = 'done';
  if (['denied', 'expired', 'cancelled'].includes(e.status)) status = e.status;
  else if (e.status === 'failed') status = 'failed';
  else if (d) status = d.status;
  return {
    key: String(key || e.approval_id || ''), status,
    title: String(e.title || ''),
    summary: String((d && d.summary) || e.summary || ''),
    fields: d ? d.fields : [],
    progress: d && d.type === 'progress_list' ? d.raw : null,
    tech: details(e.result),
    check: badge(e.outcome_check),          // SPEC §420: null unless the server sent a verdict
  };
}

/** Rows of a batch outcome, failures and things to look at first. */
export function sortOutcomeRows(rows) {
  return rows.map((r, i) => [r, i]).sort((a, b) => (ROW_RANK[a[0].status] - ROW_RANK[b[0].status]) || (a[1] - b[1]))
    .map(x => x[0]);
}

/** `{status: n}` of the rows, in the order shown («12 done, 2 failed, 1 expired»). */
export function outcomeCounts(rows) {
  const c = {};
  for (const r of rows) c[r.status] = (c[r.status] || 0) + 1;
  return Object.keys(ROW_RANK).filter(k => c[k]).map(k => [k, c[k]]);
}

const ROW_ICON = { done: 'task_alt', requested: 'schedule', failed: 'error', partial: 'warning',
  denied: 'block', expired: 'pending', cancelled: 'cancel' };
export function rowIcon(status) { return ROW_ICON[status] || 'task_alt'; }
