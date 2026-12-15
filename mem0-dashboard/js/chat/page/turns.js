// SPDX-License-Identifier: MPL-2.0
/**
 * Turns of the Chat page: socket messages, in-chat approval cards (SPEC §26.3), sending, stopping, regenerating and branching.
 */
import { t, lang } from '../../i18n.js';
import { escHtml, toast, icon } from '../../ui.js';
import { ChatSocket, BASE } from '../client.js';
import * as SC from '../space-chat.js';
import {
  TurnState, newTurnId, fileMessages, checkFiles, fileLimits, siblingTarget, adoptsResearchTurn,
} from '../stream.js';
import { findAgent } from '../agents.js';
import * as appr from '../approvals.js';
import { localAtt } from '../attachment-model.js';
import * as RP from '../reply.js';
import * as IM from '../image-mode.js';
import { jumpTo } from '../reply-ui.js';
import { newChatAgent } from '../layout.js';
import { refreshLists } from './boot.js';
import {
  alive, art, assist, errorText, findMessage, projectById, root, S, setLastEndedTurn, setSocket, socket,
  speakerName, store, turnReasoning, turnStyleField, viewSpace, viewSpaceId,
} from './core.js';
import {
  loadConversations, loadCounts, loadEarlier, markRead, notePaidTurn, onConversationUpdated, onSocketState,
  onTurnState, paidOk, reloadCurrent, rememberPaid, resumeIfRunning, saveReason, setCategory, setCurrent,
  stillAnswering,
} from './data.js';
import { codeView, renderComposer, renderMain, renderStream, scheduleStreamRender } from './main.js';
import { outcomeCheckHtml } from './messages.js';
import { loads } from './files.js';
import { renderAll, renderHead, renderList } from './render.js';
import { onBoardUpdate } from './board.js';

// ── turns ────────────────────────────────────────────────────────────────────
export function ensureSocket() {
  if (!socket) {
    setSocket(new ChatSocket({
      lang,
      space: viewSpaceId,
      onMessage: onSocketMessage,
      onState: onSocketState,
    }));
  }
  return socket;
}

function onSocketMessage(msg) {
  if (msg.type === 'device_action') {
    // The web chat announces no device tools; never leave the server waiting.
    socket?.send({ type: 'action_result', id: msg.id, ok: false, error: 'unsupported' });
    return;
  }
  if (msg.type === 'error' && msg.code === 'ws.closed' && !msg.turn_id
      && S.turn && !S.turn.done && S.turnKind !== 'regenerate') {
    stillAnswering();
    return;
  }
  if (msg.type === 'turn_state') { onTurnState(msg); return; }
  // SPEC §915: a board card changed: redraw it from the snapshot, no request (every card change announces)
  if (msg.type === 'conversation_updated' && msg.reason === 'board_update') { onBoardUpdate(msg); return; }
  if (msg.type === 'conversation_updated') { onConversationUpdated(msg); return; }
  if (msg.type === 'approval_request' || msg.type === 'approval_update') { onApproval(msg); return; }
  if (msg.type === 'browser') { onBrowser(msg); return; }
  if (msg.type === 'artifact' && msg.artifact && (!S.turn || msg.turn_id === S.turn.turnId)) {
    art?.onEvent(msg.artifact);
    renderHead();
  }
  if (adoptsResearchTurn(msg, S.turn, S.current?.conv?.id)) {
    // SPEC §76.5: the Deep Research streams its steps here; «Stop» cancels it.
    // SPEC §153.1: so does the continuation after a background job or an approval
    S.turn = new TurnState(msg.turn_id);
    S.turnKind = 'send';
    S.turn.conversationId = msg.conversation_id;
    if (alive()) renderMain(true);
    if (!msg.turn_id.startsWith('research-')) {
      // the entry it answers («[Lavoro in background finito]») is in the history already
      reloadCurrent().then(() => { if (alive()) renderMain(true); });
    }
    return;
  }
  if (!S.turn) return;
  if (S.turn.apply(msg)) {
    if (S.turn.done) finishTurn();
    else if (msg.type === 'context_condensed') renderMain(true);
    else scheduleStreamRender();
  }
}

/** An approval asked from a conversation (SPEC §26.3): a card in it. */
function onApproval(msg) {
  const cid = msg.conversation_id || msg.approval?.conversation_id || S.turn?.conversationId || S.current?.conv?.id;
  if (!cid) return;
  // SPEC §26.5: a final outcome leaves the fixed area (bug: it used to stay
  // there forever, stacking under the answer — the history's own
  // `approval_outcome` note, already inline where it happened, is the
  // timeline event the card turns into).
  S.approvals[cid] = appr.applyCard(S.approvals[cid] || [], msg.approval).filter(appr.pinned);
  if (cid === S.current?.conv?.id) {
    renderMain(true);
    if (msg.type === 'approval_request' && !msg.replay) startApprovalTicker();
  }
}

/** SPEC §157.6: ERI's browser moved (a page opened, a step done): the chip shows it. */
function onBrowser(msg) {
  const cid = msg.conversation_id || S.turn?.conversationId || S.current?.conv?.id;
  if (!cid || !msg.session) return;
  S.browser[cid] = { id: msg.session, url: msg.url, title: msg.title };
  S.browserTs = Date.now();
  if (cid === S.current?.conv?.id && alive()) renderMain(false);
}

let approvalTicker = null;
/** Keep the countdown of pending cards moving (stops when none is pending). */
function startApprovalTicker() {
  if (approvalTicker) return;
  approvalTicker = setInterval(() => {
    const cards = S.approvals[S.current?.conv?.id] || [];
    if (!alive() || !cards.some(c => c.status === 'pending')) { clearInterval(approvalTicker); approvalTicker = null; }
    const box = root?.querySelector('.chat-approvals');
    if (!box) return;
    // Only the countdown texts move: a full re-render every second would drop the focus
    // from a checkbox or a button (SPEC §312, keyboard use of the group card).
    const now = Date.now() / 1000;
    let expired = false;
    box.querySelectorAll('[data-countdown]').forEach(el => {
      const left = Number(el.dataset.countdown) - now;
      if (left <= 0) { expired = true; return; }
      el.textContent = t('tab.chat.approval.expires', { time: appr.countdown({ expires: Number(el.dataset.countdown) }, now) });
    });
    if (expired) box.outerHTML = approvalsHtml();
  }, 1000);
}

export function approvalsHtml() {
  const cid = S.current?.conv?.id;
  const cards = S.approvals[cid] || [];
  const last = S.batchLast[cid];
  if (!cards.length && !last) return '';
  const now = Date.now() / 1000;
  const items = appr.layout(cards, now).map(it => it.type === 'group'
    ? groupCardHtml(it, now) : singleCardHtml(it.card, now));
  return '<div class="chat-approvals">' + items.join('') + (last ? batchResultHtml(last) : '') + '</div>';
}

function singleCardHtml(c, now) {
  const st = appr.stateKey(c, now);
  const left = c.status === 'pending' && c.expires > now
    ? ` · <span data-countdown="${escHtml(c.expires)}">${escHtml(t('tab.chat.approval.expires', { time: appr.countdown(c, now) }))}</span>` : '';
  const buttons = appr.actionable(c, now)
    ? `<div class="chat-form-actions">
        <button type="button" class="btn" data-approval="deny" data-id="${escHtml(c.id)}">${escHtml(t('tab.chat.approval.deny'))}</button>
        ${c.remember ? `<button type="button" class="btn" data-approval="approve" data-remember="1" data-id="${escHtml(c.id)}">${escHtml(c.remember)}</button>` : ''}
        <button type="button" class="btn btn--primary" data-approval="approve" data-id="${escHtml(c.id)}">${escHtml(t('tab.chat.approval.approve'))}</button>
      </div>` : '';
  const det = appr.details(c.result);
  // SPEC §157.3: what will be clicked, outlined on the page (also when only the phone can approve)
  const imgHtml = c.image ? `<img class="chat-approval-img" src="${escHtml(BASE + c.image)}" alt="${escHtml(t('tab.chat.approval.image'))}" loading="lazy">` : '';
  // The explicit confirmation (SPEC §26.3): repeats the action and its
  // parameters from the server's structured fields (title + params_text).
  const confirmHtml = S.approvalConfirm?.id === c.id
    ? approvalConfirmHtml(c, now) : '';
  return `<div class="chat-confirm chat-approval" role="group" aria-label="${escHtml(t('tab.chat.approval.label'))}">
    <p><strong>${escHtml(c.outcomeTitle || c.title)}</strong></p>
    ${imgHtml}
    ${c.status === 'pending' && c.remember && !appr.actionable(c, now) ? `<small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.approval.remember_phone', { what: c.remember }))}</small>` : ''}
    ${c.paramsText ? `<pre class="chat-muted chat-muted--s">${escHtml(c.paramsText)}</pre>` : ''}
    ${c.summary ? `<p>${escHtml(c.summary)}</p>` : ''}
    ${outcomeCheckHtml(c.check)}
    ${det ? `<details><summary>${escHtml(t('tab.chat.approval.details'))}</summary><pre>${escHtml(det)}</pre></details>` : ''}
    <small class="chat-muted chat-muted--s">${escHtml(t(`tab.chat.approval.state.${st}`))}${left}</small>
    ${buttons}${confirmHtml}</div>`;
}

/**
 * SPEC §312: several pending requests of one group = ONE card. The summary line, a list that shows
 * EVERY item with its real parameters, a checkbox per item (a higher-risk one starts unselected and
 * marked), «Approve selected (N)», «Deny all» and a per-item «Deny».
 */
function groupCardHtml(g, now) {
  const sel = (S.approvalSel[g.id] = appr.syncSelection(S.approvalSel[g.id], g.cards));
  const n = g.cards.length;
  const picked = g.cards.filter(c => sel.on.has(c.id));
  const agent = g.cards[0].agent;
  const head = g.title ? t('tab.chat.approval.batch.summary', { n, title: g.title })
    : t('tab.chat.approval.batch.summary_notitle', { n, agent });
  const openHtml = n <= 8 ? ' open' : '';
  const soonest = Math.min(...g.cards.map(c => c.expires));
  const rowsHtml = g.cards.map(c => {
    const hi = c.risk === 'higher';
    const checkedHtml = sel.on.has(c.id) ? ' checked' : '';
    const errHtml = c.errorCode ? `<small class="chat-batch-err" role="alert">${escHtml(t(`tab.chat.approval.batch.err.${appr.errorKey(c.errorCode)}`))}</small>` : '';
    return `<li class="chat-batch-item${hi ? ' chat-batch-item--higher' : ''}">
      <label class="chat-batch-pick"><input type="checkbox" data-batch-item="${escHtml(c.id)}"${checkedHtml}>
        <span class="chat-batch-name">${escHtml(c.text || c.title)}</span></label>
      ${hi ? `<span class="chat-batch-risk">${icon('warning', { size: 15 })} ${escHtml(t('tab.chat.approval.batch.risk'))}</span>` : ''}
      ${c.paramsText ? `<pre class="chat-muted chat-muted--s">${escHtml(c.paramsText)}</pre>` : ''}
      ${errHtml}
      <button type="button" class="btn btn--s" data-batch-deny-one="${escHtml(c.id)}">${escHtml(t('tab.chat.approval.batch.deny_item'))}</button>
    </li>`;
  }).join('');
  const confirmHtml = S.approvalConfirm?.group === g.id ? batchConfirmHtml(g, picked) : '';
  return `<div class="chat-confirm chat-approval chat-approval--group" role="group" data-group="${escHtml(g.id)}" aria-label="${escHtml(head)}">
    <p><strong>${escHtml(head)}</strong></p>
    <details class="chat-batch-list"${openHtml}>
      <summary>${escHtml(t('tab.chat.approval.batch.show_all', { n }))}</summary>
      <div class="chat-batch-tools">
        <button type="button" class="btn btn--s" data-batch-all="1" data-group="${escHtml(g.id)}">${escHtml(t('tab.chat.approval.batch.select_all'))}</button>
        <button type="button" class="btn btn--s" data-batch-all="0" data-group="${escHtml(g.id)}">${escHtml(t('tab.chat.approval.batch.select_none'))}</button>
      </div>
      <ul class="chat-batch-items">${rowsHtml}</ul>
    </details>
    <small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.approval.state.pending'))} · <span data-countdown="${escHtml(soonest)}">${escHtml(t('tab.chat.approval.expires', { time: appr.countdown({ expires: soonest }, now) }))}</span></small>
    <div class="chat-form-actions">
      <button type="button" class="btn" data-batch-deny-all="${escHtml(g.id)}">${escHtml(t('tab.chat.approval.batch.deny_all'))}</button>
      <button type="button" class="btn btn--primary" data-batch-approve="${escHtml(g.id)}"${picked.length ? '' : ' disabled'}>${escHtml(t('tab.chat.approval.batch.approve', { n: picked.length }))}</button>
    </div>${confirmHtml}</div>`;
}

/** The explicit confirmation of a group approve: EVERY selected item, with its parameters. */
function batchConfirmHtml(g, picked) {
  if (!picked.length) return '';
  const itemsHtml = picked.map(c => `<li><strong>${escHtml(c.text || c.title)}</strong>${c.risk === 'higher' ? ` <span class="chat-batch-risk">${icon('warning', { size: 14 })} ${escHtml(t('tab.chat.approval.batch.risk'))}</span>` : ''}${c.paramsText ? `<pre class="chat-muted chat-muted--s">${escHtml(c.paramsText)}</pre>` : ''}</li>`).join('');
  return `<div class="chat-approval-confirm" role="alertdialog" aria-label="${escHtml(t('tab.chat.approval.batch.confirm.title', { n: picked.length }))}">
    <p>${escHtml(t('tab.chat.approval.batch.confirm.title', { n: picked.length }))}</p>
    <ul class="chat-batch-confirm-items">${itemsHtml}</ul>
    <div class="chat-form-actions">
      <button type="button" class="btn" data-approval-cancel="1">${escHtml(t('tab.chat.approval.confirm.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-batch-confirm="${escHtml(g.id)}">${escHtml(t('tab.chat.approval.batch.confirm.approve', { n: picked.length }))}</button>
    </div></div>`;
}

/** The last group decision: counts (polite live region), failures first, per-item rows under the expander. */
function batchResultHtml(last) {
  const counts = ['approved', 'denied', 'expired', 'already_decided', 'error'].filter(k => last.counts[k])
    .map(k => t(`tab.chat.approval.batch.result.${k}`, { n: last.counts[k] })).join(', ');
  const rowsHtml = last.rows.map(r => `<li class="chat-outcome-row chat-outcome-row--${escHtml(r.state)}">
    <span class="chat-outcome-ico">${icon(r.state === 'error' ? 'error' : appr.rowIcon(r.state === 'approved' ? 'requested' : r.state), { size: 16 })}</span>
    <span class="chat-outcome-main"><strong>${escHtml(r.name)}</strong>${r.note ? `<small>${escHtml(r.note)}</small>` : ''}</span></li>`).join('');
  return `<div class="chat-confirm chat-approval chat-approval--result">
    <p role="status" aria-live="polite"><strong>${escHtml(t('tab.chat.approval.batch.result_title'))}</strong> · ${escHtml(counts)}</p>
    <details><summary>${escHtml(t('tab.chat.approval.outcome.expand'))}</summary><ul class="chat-outcome-rows">${rowsHtml}</ul></details>
    <div class="chat-form-actions"><button type="button" class="btn btn--s" data-batch-dismiss="1">${escHtml(t('tab.chat.approval.batch.dismiss'))}</button></div></div>`;
}

/** «Approve selected (N)» follows the checkboxes without a re-render. */
export function syncGroupButtons(gid) {
  const n = S.approvalSel[gid]?.on.size || 0;
  const b = root?.querySelector(`[data-batch-approve="${CSS.escape(gid)}"]`);
  if (!b) return;
  b.textContent = t('tab.chat.approval.batch.approve', { n });
  b.disabled = n === 0;
}

/** The confirmation modal of one card's decision (SPEC §26.3). */
function approvalConfirmHtml(c, now) {
  const copy = appr.confirmCopy(c, now);
  if (!copy) return '';
  const { decision, remember } = S.approvalConfirm;
  return `<div class="chat-approval-confirm" role="alertdialog" aria-label="${escHtml(t('tab.chat.approval.confirm.title'))}">
    <p>${escHtml(t('tab.chat.approval.confirm.title'))}</p>
    <p><strong>${escHtml(copy.action)}</strong></p>
    ${copy.params ? `<pre class="chat-muted chat-muted--s">${escHtml(copy.params)}</pre>` : ''}
    <div class="chat-form-actions">
      <button type="button" class="btn" data-approval-cancel="1">${escHtml(t('tab.chat.approval.confirm.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-approval-confirm="${escHtml(decision)}" data-id="${escHtml(c.id)}"${remember ? ' data-remember="1"' : ''}>${escHtml(decision === 'approve' ? t('tab.chat.approval.confirm.approve') : t('tab.chat.approval.confirm.deny'))}</button>
    </div></div>`;
}

export async function decideApproval(id, decision, remember = false) {
  S.approvalConfirm = null;
  const cid = S.current?.conv?.id;
  const card = (S.approvals[cid] || []).find(c => c.id === id);
  if (!card?.nonce) return;
  try {
    const body = { decision, nonce: card.nonce };
    if (remember && decision === 'approve' && card.remember) body.remember = true;
    const r = await assist(`/v1/app/approvals/${encodeURIComponent(id)}`, { body });
    S.approvals[cid] = appr.applyCard(S.approvals[cid], { ...r, nonce: null, can_approve: false }).filter(appr.pinned);
  } catch (e) { toast(errorText(e)); }
  renderMain(false);
}

/**
 * SPEC §312.2: ONE call for a group. `decision` = approve (the selected items) | deny (every item).
 * Each item is verified alone by the server; the answer is a result per item, applied to the cards,
 * with failures first in the summary.
 */
export async function decideBatch(gid, decision, onlyId = '') {
  S.approvalConfirm = null;
  const cid = S.current?.conv?.id;
  const cards = S.approvals[cid] || [];
  const group = appr.layout(cards).find(x => x.type === 'group' && x.id === gid);
  if (!group) return;
  const g = onlyId ? { ...group, cards: group.cards.filter(c => c.id === onlyId) } : group;
  const body = appr.batchRequest(g, S.approvalSel[gid], decision, appr.newBatchId());
  if (!body) return;
  try {
    const r = await assist('/v1/app/approvals/batch', { body });
    const done = appr.applyBatchResults(cards, r.results);
    const name = id => { const c = cards.find(x => x.id === id); return c ? (c.text || c.title) : id; };
    const rows = (r.results || []).map(x => ({
      id: x.id, name: name(x.id), state: x.result,
      note: x.result === 'error' ? t(`tab.chat.approval.batch.err.${appr.errorKey(x.code)}`) : '',
    })).sort((a, b) => (a.state === 'error' ? 0 : 1) - (b.state === 'error' ? 0 : 1));
    S.batchLast[cid] = { counts: done.counts, rows };
    S.approvals[cid] = done.cards.filter(appr.pinned);
  } catch (e) { toast(errorText(e)); }
  renderMain(false);
}

/** Create the conversation first, so that the turn names it explicitly. */
async function ensureConversation() {
  if (S.current?.conv) return S.current.conv;
  const proj = S.projectId ? projectById(S.projectId) : null;
  const body = {};
  if (proj && !proj.system) body.project_id = proj.id;
  const agentId = newChatAgent(findAgent(S.agents, S.pendingAgent) ? S.pendingAgent : '', proj);
  if (agentId) body.agent_id = agentId;
  if (S.pendingFolders.length) body.knowledge_folders = S.pendingFolders;
  const conv = await assist('/v1/history/conversations',
                            { body: SC.withVisibility(body, !!viewSpace(), S.pendingVisibility) });
  S.pendingVisibility = '';
  S.pendingFolders = [];
  S.current = { conv, messages: [], hasMore: false, nextBeforeSeq: null };
  store.set('sb-chat-conv', conv.id);
  saveReason(conv.id);   // the toggle chosen before the first message belongs to it
  art?.setConversation(conv.id);
  // a brand-new conversation is a `chat`: show it where it lives
  if (S.category && S.category !== 'chat') setCategory('');
  return conv;
}

export const replyNames = () => ({ you: t('tab.chat.you'), eri: speakerName() });

/** SPEC §350: start answering a message (menu, swipe, key `r`): the composer shows its quote. */
export function startReply(id) {
  const m = findMessage(id);
  if (!m || !S.current?.conv || !RP.canReply(m, { readOnly: !!S.current.conv.read_only })) return;
  S.reply = { convId: S.current.conv.id, quote: RP.quoteOf(m, '') };
  renderComposer();
  root.querySelector('.chat-input')?.focus();
}

/** Tap on a quoted block: jump to the original, loading earlier pages while it is missing. */
export async function gotoQuoted(id) {
  for (let i = 0; i < 6; i++) {
    if (jumpTo(root, id)) return;
    if (!S.current?.hasMore) break;
    await loadEarlier();
  }
  toast(t('tab.chat.reply.gone'));
}

export async function send(text, { edit = null, kind = 'send', askAnswer = null, secretCardId = '' } = {}) {
  if (S.turn && !S.turn.done) return;
  const files = kind === 'send' ? S.files.slice() : [];
  const why = checkFiles(files);
  if (why) { toast(t(`tab.chat.files.${why}`, { max: why === 'count' ? fileLimits().files : fileLimits().mb })); return; }
  if (!text.trim() && !files.length && !secretCardId) return;
  const paid = await paidOk(S.current?.conv?.id || '');
  if (!paid.ok) return;
  let conv;
  try { conv = await ensureConversation(); }
  catch (e) { toast(errorText(e)); return; }
  if (conv.read_only) { toast(t('tab.chat.read_only')); return; }
  if (paid.confirmed) rememberPaid(conv.id);
  // «Deep Search» (SPEC §29.1): only a plain send of typed text, one-shot —
  // off again before this very message renders, never for an edit or an
  // answer to a question card.
  const deepResearch = kind === 'send' && !askAnswer && S.deepResearch;
  if (deepResearch) S.deepResearch = false;
  // «Generate image» (SPEC §712): one message only, plain typed text; a paid alias answers with a Yes card
  const imageFields = IM.turnFields({ offer: S.imageOffer, on: S.imageMode && !deepResearch, picked: S.imageModel,
    text, askAnswer: !!askAnswer, kind, files: files.length });
  if (S.imageMode && kind === 'send' && !askAnswer) S.imageMode = false;

  const turnId = newTurnId();
  S.turn = new TurnState(turnId);
  S.turnKind = kind;
  S.editing = null;
  // optimistic user message
  const optimistic = {
    id: 'local-' + turnId, role: 'user', content: secretCardId ? t('tab.chat.secret.sent') : text, local: true,
    ask_answer: askAnswer || undefined,
    attachments: files.map(f => localAtt(f)),
    ...(imageFields.mode ? { mode: 'image' } : {}),
  };
  // SPEC §350: the quote of this message (not for an edit or a card's answer)
  const replyId = kind === 'send' && !askAnswer ? RP.replyTarget(S.reply, conv.id) : undefined;
  if (replyId) optimistic.reply_to = S.reply.quote;
  S.reply = null;
  if (kind === 'edit') {
    const i = S.current.messages.findIndex(m => m.id === edit.editedId);
    if (i >= 0) S.current.messages = S.current.messages.slice(0, i);
  }
  S.current.messages.push(optimistic);
  const pre = files.map(f => loads.take(f));     // SPEC §894.3: the bytes read at the pick go with the turn
  S.files = [];
  loads.sync(S.files);
  renderMain(true);
  renderList();

  try {
    const msgs = [];
    for (const [i, f] of files.entries()) {
      const bytes = pre[i] || new Uint8Array(await f.arrayBuffer());
      msgs.push(...fileMessages(turnId, f.name, f.type || 'application/octet-stream', bytes));
    }
    const turn = { type: 'text', turn_id: turnId, text, conversation_id: conv.id };
    if (kind === 'edit') turn.parent_id = edit.parent;
    // SPEC §22: the answer to a question card; the server rewrites the text from it
    if (askAnswer) turn.ask_answer = askAnswer;
    // SPEC §838: the outcome of a secure setup card; the server writes the text from the card's own row
    if (secretCardId) turn.secret_card_id = secretCardId;
    if (deepResearch) turn.mode = 'deep_research';
    Object.assign(turn, imageFields);
    if (replyId) turn.reply_to = replyId;
    // the chat's own model/reasoning choices do not apply to a picture request (the app hides them too)
    const { model, thinking, reasoning_level: level } = imageFields.mode ? {} : turnReasoning();
    if (model) turn.model = model;
    if (typeof thinking === 'boolean') turn.thinking = thinking;
    if (level) turn.reasoning_level = level;
    if (!imageFields.mode) Object.assign(turn, turnStyleField());     // SPEC §842: only the stop's id, never a temperature
    msgs.push(turn);
    await ensureSocket().sendAll(msgs);
  } catch (e) {
    S.turn.apply({ type: 'error', code: e.message === 'auth' ? 'auth.invalid' : 'ws.closed', message: '' });
    finishTurn();
  }
}

export function stop() {
  if (!S.turn || S.turn.done) return;
  if (S.turnKind === 'regenerate') return;     // REST: nothing to cancel server-side
  socket?.send({ type: 'cancel', turn_id: S.turn.turnId });
}

export async function finishTurn() {
  const turn = S.turn;
  const turnWhat = S.turnKind === 'regenerate' ? 'regen' : 'send';
  renderStream();
  const convId = turn?.conversationId || S.current?.conv?.id;
  notePaidTurn(turn, convId);
  if (turn?.context && S.current) S.current.context = turn.context;
  if (turn?.error && !/^(file|image)\./.test(turn.error.code) && turn.error.code !== 'ws.closed')
    toast(errorText({ code: turn.error.code, message: turn.error.message }, turnWhat));
  await reloadCurrent();
  const confirm = turn?.confirm || null;
  const err = turn?.error || null;
  S.turn = null; S.turnKind = '';
  S.askDraft = null;
  markRead(S.current?.conv);
  if (S.current) S.current.confirm = confirm;
  if (S.current && err) S.current.lastError = { ...err, what: turnWhat };
  if (alive()) renderMain(true);
  loadConversations(); loadCounts();
  // SPEC §153.1: the turn may have started background work: keep watching for it
  setLastEndedTurn(turn?.turnId || '');
  if (convId && S.current?.conv?.id === convId && !codeView()) resumeIfRunning(convId);
  // The automatic title arrives a moment after the first exchange (§16.3).
  if (convId && S.current?.conv?.title_source !== 'user')
    setTimeout(async () => {
      if (S.current?.conv?.id !== convId) return;
      const before = S.current.conv.title;
      await reloadCurrent();
      if (S.current?.conv?.title !== before && alive()) { renderHead(); loadConversations(); }
    }, 5000);
}

export async function regenerate() {
  const c = S.current;
  if (!c?.conv || (S.turn && !S.turn.done)) return;
  const paid = await paidOk(c.conv.id);
  if (!paid.ok) return;
  if (paid.confirmed) rememberPaid(c.conv.id);
  S.turn = new TurnState('regen');
  S.turnKind = 'regenerate';
  c.lastError = null;
  // hide the answer being replaced, show the streaming placeholder
  const last = c.messages[c.messages.length - 1];
  if (last && last.role === 'assistant') c.messages = c.messages.slice(0, -1);
  S.turn.status = t('tab.chat.regenerating');
  renderMain(true);
  try {
    const { model, ...think } = turnReasoning();
    const r = await assist(`/v1/history/conversations/${encodeURIComponent(c.conv.id)}/regenerate`,
                           { body: { ...(model ? { model } : {}), ...think } });
    S.turn.apply({ type: 'done', timings: (r && r.timings) || null, message_id: (r && r.message_id) || undefined });
  } catch (e) {
    S.turn.apply({ type: 'error', code: e.code || 'internal', message: e.message });
  }
  finishTurn();
}

export async function switchBranch(msg, dir) {
  const target = siblingTarget(msg, dir);
  if (!target || (S.turn && !S.turn.done)) return;
  try {
    const d = await assist(`/v1/history/conversations/${encodeURIComponent(S.current.conv.id)}/branch`,
                           { body: { message_id: target } });
    setCurrent(d);
    renderMain(false);
  } catch (e) { toast(errorText(e)); }
}

export async function promote(msg) {
  try {
    const d = await assist(`/v1/history/conversations/${encodeURIComponent(S.current.conv.id)}/promote`,
                           { body: { message_id: msg.id } });
    if (S.category && S.category !== 'chat') setCategory('');
    setCurrent(d);
    store.set('sb-chat-conv', d.conversation.id);
    toast(t('tab.chat.promoted'));
    renderAll();
    refreshLists();
  } catch (e) { toast(errorText(e)); }
}
