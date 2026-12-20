// SPDX-License-Identifier: MPL-2.0
/**
 * Data loading of the Chat page (prefs, models, counts, projects, agents, conversation list) and keeping an open chat live (SPEC §153.1).
 */
import { refreshLive as refreshBoards } from './board.js';
import { normalizePrefs } from '../../tabs/chat-prefs-model.js';
import { togglePin } from '../model-pins.js';
import { t, lang } from '../../i18n.js';
import { escHtml, toast, modal } from '../../ui.js';
import { hasWorkSpaces } from '../../space-state.js';
import * as SC from '../space-chat.js';
import * as IM from '../image-mode.js';
import * as AF from '../agent-filter.js';
import { TurnState, setFileLimits, isServerTurn, liveCheck, shownSeq, uniqueById, mergeOlder } from '../stream.js';
import * as studioUi from '../studio-ui.js';
import { findAgent } from '../agents.js';
import { DEFAULT, newChatReason, pickReason } from '../reasoning.js';
import { stopFor } from '../style.js';
import * as browserUi from '../browser-ui.js';
import {
  chatModelOptions, catalogSurface, pickOption, needsPaidConfirm, rememberConfirmed, paidCost, usageTotal, costPerMtok,
} from '../models.js';
import {
  serializeSeen, markSeen, mergeServerSeen, queueSeen, parseSeenQueue, newChatStartAgent, rememberReason, reasonForConversation,
} from '../layout.js';
import { closeSide } from './actions.js';
import { init, pickProjectForChat } from './boot.js';
import {
  alive, art, assist, errorText, lastEndedTurn, PAGE, projectById, reasoningModel, reasonOption, REATTACH_TRIES,
  reattachTimer, reattachTries, root, S, setPending, setReattachTimer, setReattachTries, socket,
  speakerName, store, viewSpace, viewSpaceId,
} from './core.js';
import {
  codeView, loadChatCost, renderComposer, renderMain, scheduleStreamRender, syncCode,
} from './main.js';
import {
  renderAgentFilter, renderCats, renderHead, renderList, renderPage, renderSideChrome,
} from './render.js';
import { ensureSocket, finishTurn } from './turns.js';

// ── data ─────────────────────────────────────────────────────────────────────
/** The chat models of the registry (paid ones only for who may use them). No list = no selector. */
/** SPEC §37.3: load the person's chat preferences (server-side, shared with the app) */
export async function loadChatPrefs() {
  try {
    S.chatPrefs = normalizePrefs(await assist('/v1/app/chat/prefs'));
    S.showThinking = S.chatPrefs.showThinking;
    S.animations = S.chatPrefs.animations;
  } catch { /* default: shown */ }
}

/** SPEC §73.3: pins or unpins a cloud model from the picker; shown at once, saved on the server, put back if that fails. */
export async function togglePinnedModel(key) {
  if (!key) return;
  const cloud = (S.models || []).filter(o => o.location === 'api').map(o => o.key);
  if (!cloud.includes(key)) return;
  const before = S.chatPrefs.pinnedModels;
  S.chatPrefs.pinnedModels = togglePin(cloud, before, key);
  renderComposer();
  try {
    const stored = normalizePrefs(await assist('/v1/app/chat/prefs', { method: 'PUT', body: { pinned_models: S.chatPrefs.pinnedModels } }));
    S.chatPrefs.pinnedModels = stored.pinnedModels;
  } catch (e) {
    S.chatPrefs.pinnedModels = before;
    toast(errorText(e));
  }
  if (alive()) renderComposer();
}

export async function toggleThinking() {
  const want = !S.showThinking;
  S.showThinking = want;
  S.footMenu = false; renderSideChrome(); renderMain(false);
  try {
    S.showThinking = (await assist('/v1/app/chat/prefs', { method: 'PUT', body: { show_thinking: want } })).show_thinking !== false;
  } catch (e) { S.showThinking = !want; toast(errorText(e)); }
  renderSideChrome(); renderMain(false);
}

/** SPEC §718: the image models this person may use; any failure = the entry is not offered. */
export async function loadImageOffer() {
  try { S.imageOffer = IM.normalizeOffer(await assist('/v1/app/image-models')); } catch { S.imageOffer = null; }
  if (!S.imageOffer) S.imageMode = false;
  if (alive()) renderComposer();
}

// per person (and space): the registry lists BYOK model names, which belong to whoever is signed in
const modelsCacheKey = () => `sb-chat-models-cache:${(S.me && S.me.user_id) || ''}:${(S.me && S.me.space) || ''}`;

/** The last registry that loaded, so a dropped connection keeps the picker (it is data, not a secret). */
function cachedRegistry() {
  try { return JSON.parse(store.get(modelsCacheKey(), '') || 'null'); } catch { return null; }
}

export async function loadModels() {
  try {
    const reg = await assist('/v1/models/registry?use=chat');
    S.models = chatModelOptions(reg);
    S.modelsSurface = catalogSurface(reg, 'chat');
    S.modelsSpaceScoped = !!(reg && reg.space_scoped);      // SPEC §73.2: a work space lists only its own keys
    setFileLimits(reg && reg.attachments);
    store.set(modelsCacheKey(), JSON.stringify(reg));
  } catch {
    const reg = cachedRegistry();
    S.models = chatModelOptions(reg || []);
    S.modelsSurface = catalogSurface(reg, 'chat');
    S.modelsSpaceScoped = !!(reg && reg.space_scoped);
    setFileLimits(reg && reg.attachments);
  }
  const o = pickOption(S.models, S.modelChoice);
  if (!o || o.key !== S.modelChoice) S.modelChoice = '';
  if (alive()) renderComposer();
}

/** The paid model's cost note + price, confirmed once per conversation. Resolves true/false. */
function confirmPaid(o) {
  return new Promise(resolve => {
    const c = costPerMtok(o.cost, lang);
    const bk = modal(`<h2 id="paid-ok-h">${escHtml(t('tab.chat.models.confirm_title', { model: o.label }))}</h2>
      <p>${escHtml(o.costNote || t('tab.chat.models.confirm_note'))}</p>
      ${c ? `<p class="chat-muted">${escHtml(t('tab.chat.models.cost_mtok', c))}</p>` : ''}
      ${o.cloud ? `<p class="chat-muted">${escHtml(t('tab.chat.models.privacy_note'))}</p>` : ''}
      <div class="chat-form-actions">
        <span class="chat-grow"></span>
        <button type="button" class="btn" data-no>${escHtml(t('common.cancel'))}</button>
        <button type="button" class="btn btn--primary" data-yes>${escHtml(t('tab.chat.models.confirm_yes'))}</button>
      </div>`);
    bk.querySelector('.modal').setAttribute('aria-labelledby', 'paid-ok-h');
    let done = false;
    const end = v => { if (done) return; done = true; bk.remove(); resolve(v); };
    bk.querySelector('[data-yes]').onclick = () => end(true);
    bk.querySelector('[data-no]').onclick = () => end(false);
    bk.addEventListener('click', e => { if (e.target === bk) end(false); });
    bk.querySelector('[data-yes]').focus();
  });
}

/** Asks for a paid model before the first paid turn of the conversation. */
export async function paidOk(convId) {
  const o = pickOption(S.models || [], S.modelChoice);
  if (!needsPaidConfirm(o, convId, S.paidConfirmed)) return { ok: true, confirmed: false };
  return { ok: await confirmPaid(o), confirmed: true };
}

export function rememberPaid(convId) {
  S.paidConfirmed = rememberConfirmed(S.paidConfirmed, convId);
  store.set('sb-chat-paid-ok', JSON.stringify(S.paidConfirmed));
}

/** After a paid turn: its cost, then the conversation total. */
export async function notePaidTurn(turn, convId) {
  const p = paidCost(turn && turn.timings);
  if (!p) return;
  if (turn.messageId) S.paidCosts[turn.messageId] = p;
  if (!convId) return;
  try {
    const tot = usageTotal(await assist(`/v1/models/paid/usage?ref=${encodeURIComponent(convId)}&days=366`));
    if (tot) S.paidTotals[convId] = tot;
  } catch { /* the per-answer cost is enough */ }
  if (alive() && S.current?.conv?.id === convId) renderMain(false);
}

export async function loadCounts() {
  try {
    const d = await assist(`/v1/history/categories?scope=${encodeURIComponent(S.scope)}&archived=${S.archived}`);
    S.counts = d.counts || {};
  } catch { S.counts = {}; }
  if (alive()) renderCats();
}

export async function loadProjects() {
  try {
    // ONE list (SPEC §290), as the phone: with a work space, the folders of every space (no space header).
    const d = await assist(SC.projectsListPath(hasWorkSpaces(), S.scope), { space: false });
    S.projects = d.results || [];
  } catch { S.projects = []; }
  if (S.projectId && !projectById(S.projectId)) S.projectId = null;
  if (alive()) { renderHead(); if (S.view === 'projects' || S.view === 'project') renderPage(); }
}

export async function loadAgents() {
  try {
    const d = await assist('/v1/agents');
    S.agents = d.results || [];
    S.agentsFailed = false; S.agentsLoaded = true;
    // an agent deleted since (or another profile's) leaves the filter: nothing could be listed under it
    const kept = AF.prune(S.agentFilter, S.agents);
    if (kept.length !== S.agentFilter.length) setAgentFilter(kept);
  } catch { S.agents = []; S.agentsFailed = true; S.agentsLoaded = true; }
  if (S.pendingAgent && !findAgent(S.agents, S.pendingAgent)) S.pendingAgent = '';
  if (alive()) renderAgentFilter();
  // the Agents tab lists by roster: it could not be asked before the roster was known
  if (alive() && S.category === AF.TAB) { renderCats(); loadConversations(); }
  if (alive() && S.view === 'agents') renderPage();
  if (alive() && S.view === 'studio') studioUi.refresh();
  // names and badges depend on the agents; never under an edit or a streaming turn
  if (alive() && !S.turn && !S.editing) renderMain(false);
}

/**
 * SPEC §191.5: «Recenti» lists the chats of Personal and of every work space together, each work row with
 * its space's chip (the phone's way, §78). Not while searching or filtering by owner (those stay per view),
 * and only with a work space to show.
 */
const everywhere = () => hasWorkSpaces() && S.scope === 'all' && !S.q.trim();

function listQuery(before) {
  if (everywhere()) {
    return SC.everywherePath({ archived: S.archived, limit: PAGE, category: listCategory(), before, agents: agentIds() });
  }
  const p = new URLSearchParams({ scope: S.scope, archived: String(S.archived), limit: String(PAGE) });
  if (listCategory()) p.set('category', listCategory());
  if (agentIds().length) p.set('agent', AF.param(agentIds()));
  if (S.q.trim()) p.set('q', S.q.trim());
  if (before) p.set('before', String(before));
  return `/v1/history/conversations?${p}`;
}

/** The `category=` of the list: the Agents tab is not a server category (it is the `agent` list instead). */
const listCategory = () => (S.category === AF.TAB ? '' : S.category);
/** SPEC §438: the agent ids the list is cut to (all of the roster in the Agents tab, or the narrowed one). */
const agentIds = () => AF.effective(S.category, S.agentFilter, S.agents);

/** Picks a category tab; leaving the Agents tab clears its narrowing (§438). */
export function setCategory(c) {
  S.category = c; store.set('sb-chat-cat2', c);
  if (c !== AF.TAB && S.agentFilter.length) { S.agentFilter = []; store.drop(AF.STORAGE_KEY); }
}

/** SPEC §438: the narrowed agent changed: kept on the device, the list and the chips redrawn. */
export function setAgentFilter(next) {
  S.agentFilter = next;
  if (next.length) store.set(AF.STORAGE_KEY, AF.serialize(next)); else store.drop(AF.STORAGE_KEY);
  if (alive()) { renderAgentFilter(); renderList(); loadConversations(); }
}

export async function loadConversations(more = false) {
  const listEl = root?.querySelector('.chat-list');
  if (!more && listEl && !S.convs.length) listEl.innerHTML = `<div class="chat-muted">${escHtml(t('tab.chat.loading'))}</div>`;
  // the Agents tab with no agent (or the roster not known yet) has nothing to ask the server for
  if (S.category === AF.TAB && (!S.agentsLoaded || AF.noAgents(S.category, S.agents))) {
    if (!more) { S.convs = []; S.nextBefore = null; }
    if (alive()) renderList();
    return;
  }
  try {
    // the lists of every space are the person's own view: never the header of a space (§78)
    const d = await assist(listQuery(more ? S.nextBefore : null), everywhere() ? { space: false } : {});
    // a server before §432 ignores `agent=`: the rows are cut here too (no change on a newer one)
    const rows = (d.results || []).filter(r => AF.matches(r, agentIds()));
    S.convs = more ? S.convs.concat(rows) : rows;
    S.nextBefore = d.next_before || null;
    // SPEC §16.10: the cursors another device set are folded into the local cache (never posted back)
    if (mergeServerSeen(S.seen, rows)) store.set('sb-chat-seen', serializeSeen(S.seen));
    if (Object.keys(queueStore()).length) flushSeen();
  } catch (e) {
    if (!more) S.convs = [];
    if (alive() && listEl) listEl.innerHTML = `<div class="chat-muted">${escHtml(errorText(e))}</div>`;
    return;
  }
  if (alive()) renderList();
}

/**
 * SPEC §191.5: a chat or Code session of ANOTHER space opens in its own space, silently — what the deep links
 * already do (`openLater` + `init`): requests carry that space's header and the socket its `hello.space_id`.
 * The space of a request stays the open conversation's, never a remembered choice (§131).
 */
export function openInSpace(spaceId, convId) {
  if (!root) return;
  setPending({ space: spaceId || '', conversation: convId });
  init(root);
}

/** A row of a list: in this view's space opens here, in another one switches to it first. */
export function openFromList(convId, spaceId) {
  if (spaceId !== viewSpaceId() && hasWorkSpaces()) openInSpace(spaceId, convId);
  else openConversation(convId);
}

export async function openConversation(id, { quiet = false } = {}) {
  S.editing = null; S.imageMode = false; S.secondArmed = ''; S.plusMenu = false; S.pickScreen = '';
  if (S.reply && S.reply.convId !== id) S.reply = null;     // SPEC §350: the chip belongs to its conversation
  S.view = 'chat';
  S.modelMenu = false;
  closeSide();
  try {
    const d = await assist(`/v1/history/conversations/${encodeURIComponent(id)}?limit=60`);
    setCurrent(d);
    loadChatCost(id);
    S.reason = reasonForConversation(d.conversation, S.reasonPrefs, reasoningModel());
    S.style = stopFor(d.conversation, projectById(d.conversation && d.conversation.project_id));   // SPEC §842
    store.set('sb-chat-conv', id);
    // SPEC §157.6: the browser this conversation drives, if any (no feature = null)
    browserUi.forConversation(id).then(b => {
      if (b) S.browser[id] = b; else delete S.browser[id];
      if (b && alive() && S.current?.conv?.id === id) renderMain(false);
    });
  } catch (e) {
    if (!quiet) toast(errorText(e));
    store.set('sb-chat-conv', '');
    S.current = null;
  }
  syncCode();
  if (alive()) { renderSideChrome(); renderList(); renderMain(true); }
  if (S.current?.conv?.id === id && !codeView()) {
    resumeIfRunning(id);
    // tell the server what is on screen: it replays pending approval cards
    socket?.send({ type: 'view', conversation_id: id, visible: true });
  }
}

// ── a chat on screen stays live (SPEC §153.1) ──────────────────────────────
// `GET …/turn` says whether background work is still to come here
// (`bg_pending`). While it is, the socket is opened even with no message sent
// (the server then pushes `conversation_updated` — the job's report,
// «[Lavoro in background finito]» — and streams the continuation turn it
// starts here) and the same cheap call is repeated as a backup; also after a
// reconnect and when the tab is visible again.
let livePoll = null;
let liveReconnect = null;
let liveReconnectTries = 0;
let liveVisibilityHooked = false;
let liveWanted = '';
const LIVE_POLL_MS = 12000;

async function watchLive(id) {
  if (!id || codeView()) return;
  try { await ensureSocket().connect(); } catch { return; }   // the poll still works
  if (S.current?.conv?.id === id && !codeView()) socket?.send({ type: 'view', conversation_id: id, visible: true });
}

function scheduleLivePoll(id) {
  clearTimeout(livePoll);
  livePoll = setTimeout(() => {
    livePoll = null;
    if (!alive() || S.current?.conv?.id !== id) return;
    // a hidden tab does not poll: `visibilitychange` checks again on return
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
    resumeIfRunning(id);
  }, LIVE_POLL_MS);
}

/** The socket closed with no turn of ours running: reconnect while a chat is on screen. */
function reconnectLive() {
  clearTimeout(liveReconnect);
  const delay = Math.min(3000 * 2 ** liveReconnectTries, 60000);
  liveReconnectTries += 1;
  liveReconnect = setTimeout(() => {
    liveReconnect = null;
    const id = S.current?.conv?.id;
    if (!alive() || !id || codeView() || (S.turn && !S.turn.done)) return;
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
    watchLive(id);
  }, delay);
}

export function onSocketState(st) {
  if (st === 'auth') { toast(errorText({ status: 401, code: 'auth.session' }, 'login')); return; }
  const id = S.current?.conv?.id;
  if (st === 'ready') {
    liveReconnectTries = 0;
    // after a reconnect: say again what is on screen and catch up on what was missed
    if (id && !codeView() && (!S.turn || S.turn.done)) {
      socket?.send({ type: 'view', conversation_id: id, visible: true });
      resumeIfRunning(id);
    }
  } else if (st === 'closed' && id && liveWanted === id && !codeView() && (!S.turn || S.turn.done)) {
    reconnectLive();
  }
}

export function hookVisibility() {
  if (liveVisibilityHooked || typeof document === 'undefined') return;
  liveVisibilityHooked = true;
  document.addEventListener('visibilitychange', () => {
    const id = S.current?.conv?.id;
    if (document.visibilityState !== 'visible' || !alive() || !id || codeView()) return;
    if (!S.turn || S.turn.done) resumeIfRunning(id);
  });
}

/** The server says the conversation changed outside our stream (SPEC §153.1). */
export function onConversationUpdated(msg) {
  const id = S.current?.conv?.id;
  if (!id || msg.conversation_id !== id) return;
  refreshBoards();                             // SPEC §915: a board that was running may have ended with this change
  if (S.turn && !S.turn.done) return;          // finishTurn reloads it anyway
  resumeIfRunning(id);
}

/**
 * The conversation may have a turn still running on the server (the page was
 * reloaded or closed mid-answer, SPEC §16.8): show it and re-attach.
 */
export async function resumeIfRunning(id) {
  clearTimeout(livePoll); livePoll = null;
  let st = null;
  try { st = await assist(`/v1/history/conversations/${encodeURIComponent(id)}/turn`); }
  catch { /* the next poll retries */ }
  if (!alive() || S.current?.conv?.id !== id) return;
  const go = liveCheck(st, shownSeq(S.current.messages), !!S.turn);
  if (go.attach && !S.turn && st.turn_id !== lastEndedTurn) {
    S.turn = new TurnState(st.turn_id);
    S.turnKind = 'send';
    S.turn.conversationId = id;
    S.turn.text = st.text || '';
    if (Number(st.age_ms) > 0) S.turn.startedAt = Date.now() - Number(st.age_ms);
    S.turn.status = t('tab.chat.still_answering', { name: speakerName() });
    S.turn.statusFresh = true;
    // a turn the server started answers an entry already in the history (SPEC §153.1)
    if (isServerTurn(st.turn_id)) await reloadCurrent();
    else if (st.user_text) S.current.messages.push({ id: 'local-' + st.turn_id, role: 'user', content: st.user_text, local: true });
    if (alive()) renderMain(true);
    setReattachTries(0);
    scheduleReattach(id);
  } else if (go.reload) {
    await reloadCurrent();
    if (alive() && S.current?.conv?.id === id && !S.turn) { renderMain(true); loadConversations(); }
  }
  liveWanted = go.poll ? id : '';
  if (go.poll) watchLive(id);
  if (go.poll || !st) scheduleLivePoll(id);
}

/** The socket closed mid-turn: the server keeps answering (§16.8), so reconnect and `attach`. */
export function stillAnswering() {
  const cid = S.turn.conversationId || S.current?.conv?.id;
  if (!cid || reattachTries >= REATTACH_TRIES) {
    S.turn.apply({ type: 'error', code: 'ws.closed', message: '' });
    finishTurn();
    return;
  }
  S.turn.status = t('tab.chat.still_answering', { name: speakerName() });
  scheduleStreamRender();
  scheduleReattach(cid);
}

function scheduleReattach(cid) {
  clearTimeout(reattachTimer);
  const delay = reattachTries ? Math.min(1000 * 2 ** reattachTries, 15000) : 300;
  setReattachTries(reattachTries + 1);
  setReattachTimer(setTimeout(async () => {
    if (!S.turn || S.turn.done || S.current?.conv?.id !== cid) return;
    try {
      await ensureSocket().connect();
      if (!socket.send({ type: 'attach', conversation_id: cid })) throw new Error('ws.closed');
    } catch {
      if (!S.turn || S.turn.done) return;
      if (reattachTries >= REATTACH_TRIES) {
        S.turn.apply({ type: 'error', code: 'ws.closed', message: '' });
        finishTurn();
      } else scheduleReattach(cid);
    }
  }, delay));
}

/** Answer to `attach`: still running → keep streaming; finished → reload the conversation. */
export function onTurnState(msg) {
  if (!S.turn || S.turn.done) return;
  if (msg.status === 'streaming') {
    if (msg.turn_id && msg.turn_id !== S.turn.turnId) {
      const prev = S.turn;
      S.turn = new TurnState(msg.turn_id);
      S.turn.conversationId = prev.conversationId;
    }
    setReattachTries(0);
    if (S.turn.apply(msg)) scheduleStreamRender();
    return;
  }
  S.turn.apply({ ...msg, turn_id: S.turn.turnId });
  finishTurn();
}

const SEEN_QUEUE_KEY = 'sb-chat-seen-q';
let seenQueue = null;
let seenTimer = null;
let seenFlushing = false;

function queueStore() {
  if (!seenQueue) seenQueue = parseSeenQueue(store.get(SEEN_QUEUE_KEY, ''));
  return seenQueue;
}

/** Sends the queued seen marks to the server (SPEC §16.10), one request per conversation; a failure keeps
 *  the mark queued for the next try (`online`, the next mark, the next list). Never throws. */
export async function flushSeen() {
  clearTimeout(seenTimer); seenTimer = null;
  const q = queueStore();
  if (seenFlushing || !Object.keys(q).length) return;
  seenFlushing = true;
  try {
    for (const [id, ts] of Object.entries({ ...q })) {
      try {
        await assist(`/v1/history/conversations/${encodeURIComponent(id)}/seen`, { body: { ts } });
        if (q[id] === ts) delete q[id];                 // a newer mark made meanwhile stays queued
      } catch (e) {
        // 404/403/422 will never succeed (gone, not ours, an older server): drop it; anything else retries
        if ([403, 404, 405, 422].includes(e && e.status)) delete q[id]; else break;
      }
    }
  } finally {
    seenFlushing = false;
    store.set(SEEN_QUEUE_KEY, JSON.stringify(q));
  }
}

function scheduleSeen() {
  store.set(SEEN_QUEUE_KEY, JSON.stringify(queueStore()));
  if (!seenTimer) seenTimer = setTimeout(flushSeen, 1500);   // debounce: opening several chats fast = one burst
}
if (typeof window !== 'undefined') window.addEventListener('online', () => { flushSeen(); });

/** The conversation was looked at: it is no longer unread — here at once, on the server in the background. */
export function markRead(conv) {
  if (!conv) return;
  const ts = Math.max(Number(conv.updated_at || 0), Date.now() / 1000);
  markSeen(S.seen, conv.id, ts);
  store.set('sb-chat-seen', serializeSeen(S.seen));
  queueSeen(queueStore(), conv.id, ts);
  scheduleSeen();
}

export function setCurrent(d) {
  S.current = { conv: d.conversation, messages: uniqueById(d.messages || []), hasMore: !!d.has_more,
                nextBeforeSeq: d.next_before_seq ?? null, context: d.context || null };
  markRead(d.conversation);
  art?.setConversation(d.conversation?.id);
  art?.learn(S.current.messages);
}

export async function reloadCurrent() {
  if (!S.current?.conv) return;
  try {
    const d = await assist(`/v1/history/conversations/${encodeURIComponent(S.current.conv.id)}?limit=60`);
    setCurrent(d);
  } catch { /* keep what we have */ }
}

let loadingEarlier = false;
export async function loadEarlier() {
  const c = S.current;
  // one page at a time: a double click used to put the same page in front twice
  if (!c || !c.hasMore || c.nextBeforeSeq == null || loadingEarlier) return;
  loadingEarlier = true;
  try {
    const d = await assist(`/v1/history/conversations/${encodeURIComponent(c.conv.id)}/messages?before_seq=${c.nextBeforeSeq}&limit=60`);
    if (S.current !== c) return;     // another chat (or a reload) meanwhile
    c.messages = mergeOlder(d.messages, c.messages);
    c.hasMore = !!d.has_more; c.nextBeforeSeq = d.next_before_seq ?? null;
    renderMain(false);
  } catch (e) { toast(errorText(e)); }
  finally { loadingEarlier = false; }
}

/** Remembers the «Reason» toggle for a conversation (nothing to keep for a new chat yet). */
export function saveReason(convId) {
  if (!convId) return;
  // SPEC §831: «on, the model's default» is pinned to the level it means NOW, so the conversation keeps one level
  // (a changed reasoning_effort changes byte 0 of the prompt and drops the cached prefix) even if the default moves
  if (S.reason === true || S.reason === DEFAULT) {
    const o = reasonOption();
    S.reason = o && o !== 'on' ? pickReason(o) : (S.reason === DEFAULT ? true : S.reason);
  }
  S.reasonPrefs = rememberReason(S.reasonPrefs, convId, S.reason);
  store.set('sb-chat-reason-convs', JSON.stringify(S.reasonPrefs));
}

/** A new chat: always the plain assistant (ERI), or in a project its default
 * agent — never the agent of the previous chat (pickFromGallery picks one). */
export function newChat(projectId = null, { noProject = false, visibility = '' } = {}) {
  // SPEC §56: in a work space every chat lives in a project — ask which one
  if (viewSpace() && !projectId && !noProject) { pickProjectForChat(); return; }
  S.pendingVisibility = viewSpace() && projectId ? (visibility || 'project') : '';
  S.current = null; S.editing = null; S.reply = null; S.reason = false; S.pendingFolders = []; S.imageMode = false; S.secondArmed = ''; S.plusMenu = false; S.pickScreen = '';
  S.view = 'chat'; S.modelMenu = false; S.ctxMenu = false;
  S.projectId = projectId;
  const p = projectId ? projectById(projectId) : null;
  S.pendingAgent = newChatStartAgent(p, S.agents);
  S.style = stopFor(null, p);       // SPEC §842: a new chat starts at its project's default stop
  store.set('sb-chat-conv', '');
  art?.setConversation(null);
  closeSide();
  syncCode();
  // Load chat prefs (non-blocking): changes made in settings → chat apply here
  loadChatPrefs();
  // Apply chat preferences to the new chat
  // SPEC §831: the person's saved default; none saved = on at the model's recommended level (was off, §123)
  S.reason = newChatReason(S.chatPrefs);
  if (S.chatPrefs.defaultModel && S.models) {
    const opt = pickOption(S.models, S.chatPrefs.defaultModel);
    if (opt && opt.key === S.chatPrefs.defaultModel) S.modelChoice = S.chatPrefs.defaultModel;
  }
  renderSideChrome(); renderList(); renderMain(true);
  root.querySelector('.chat-input')?.focus();
}

// A registry call that failed offline is retried as soon as the browser is back online.
if (typeof window !== 'undefined' && window.addEventListener)
  window.addEventListener('online', () => { if (S.me) loadModels(); });
