// SPDX-License-Identifier: MPL-2.0
/**
 * Code page: opening a session, the embedded (chat) mode and the live event stream.
 * Split out of code-ui.js without behaviour change; see code-ui.js.
 */
import * as C from './code.js';
import { spaceHeader } from '../space-state.js';
import { bindHost, render, stopIo } from './code-ui.js';
import { M, OPEN_TIMEOUT_MS, accessOf, alive, cfg, codeErr, embed, escHtml, host, later, set_embed, set_host, set_stream, stream, t, viewSpaceId } from './code-ui-state.js';
import { loadPlan, renderPlan, schedulePlan } from './code-ui-plan.js';
import { hasPlanTab, loadCodeModels, renderCodeModeChip, renderFiles, renderHeadline, renderModelChips, renderSession } from './code-ui-session.js';
import { bannerHtml, loadDiff, outcomeHtml, renderActivity, renderChanges, renderComposerState, renderLive, riskyHtml, tailHtml } from './code-ui-live.js';
import { act, goHome, send } from './code-ui-events.js';
import { cleanCard } from './approvals.js';

// ── one session ─────────────────────────────────────────────────────────────
/** Opens a session (from the list, right after creating it, or a link). */
export async function openSession(id, known) {
  stopIo();
  hookVisibility();
  M.page = 'session';
  M.open = { session: known || M.sessions.find(s => s.id === id) || { id }, live: C.newLive(), loading: true, connected: false,
    tab: 'activity', diff: null, approvals: {}, caps: null, busy: '', checking: false, prPending: false, finishKey: '', termOpen: false,
    side: '', sideUser: false, codeModeMenu: false, plan: null, reviseOpen: false, reviseText: '', ctxOpen: false };
  render();
  // 19/12: whatever happens to the requests below (an early return, a lost answer), «Opening…» ends
  later(() => {
    if (M.open && M.open.session.id === id && M.open.loading) { M.open.loading = false; M.open.failed = true; renderSession(); }
  }, OPEN_TIMEOUT_MS * 2 + 5000);
  try {
    // a runner that does not answer must not leave the screen on «loading» forever
    const s = await timed(cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}`));
    if (!isOpen(id)) return;
    M.open.session = s;
    if (C.PLANNED.has(C.sessionModeOf(s, null)) || s.plan) loadPlan(id);
    if (s.status !== 'pending_approval' && s.status !== 'denied') {
      const snap = await timed(cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/events?after=0&wait=0`));
      if (!isOpen(id)) return;
      M.open.live = C.reduceAll(M.open.live, snap.events || []);
      listen(id);
    } else if (s.status === 'pending_approval') pollStart(id);
    M.open.loading = false;
    renderSession();
    refreshApprovals(id);
    loadCodeModels(id);
    cfg.assist('/v1/code/capabilities').catch(e => (e && e.status === 404 ? { providers: [] } : null)).then(c => {
      if (isOpen(id)) { M.open.caps = c || { providers: [] }; renderChanges(); }
    });
  } catch (e) {
    const a = accessOf(e);
    if (a && embed && a !== 'forbidden') {
      // 19/12: embedded, `not_configured` used to null M.open with the embed kept: «Opening…» forever
      M.access = a;
      if (isOpen(id)) { M.open.loading = false; M.open.failed = true; renderSession(); }
      cfg.toast(codeErr(e)); return;
    }
    if (a) { M.access = a; M.page = 'home'; M.open = null; render(); return; }
    if (e && e.status === 404) {
      if (embed) { stopIo(); embed.gone = true; M.page = 'home'; M.open = null; repaint(); return; }
      cfg.toast(t('tab.chat.code.not_found')); goHome(); return;
    }
    if (isOpen(id)) { M.open.loading = false; M.open.failed = true; renderSession(); }
    cfg.toast(e && e.code === 'code.open_timeout' ? t('tab.chat.code.chat.timeout') : codeErr(e));
  }
}

function timed(p) {
  let id = null;
  const limit = new Promise((_, reject) => {
    id = setTimeout(() => reject(Object.assign(new Error('timeout'), { code: 'code.open_timeout' })), OPEN_TIMEOUT_MS);
  });
  return Promise.race([p, limit]).finally(() => clearTimeout(id));
}

/**
 * Opens a session where every conversation opens: the chat's view (SPEC §91),
 * through its conversation. A session without one (an old server) opens as a page.
 */
export async function openInChat(id, known) {
  let s = known || M.sessions.find(x => x.id === id) || null;
  if (!s || !s.conversation_id) {
    try { s = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}`); } catch { s = s || null; }
  }
  if (s && s.conversation_id && cfg.openConversation) { cfg.openConversation(s.conversation_id, s.space_id || ''); return; }
  openSession(id, s || undefined);
}

// ── embedded in the chat's view (SPEC §91) ───────────────────────────────────

/** Follow session `id` inside the chat's main column `el`; `hooks` = {onChange, onLeave}. */
export function attach(el, id, hooks) {
  if (embed && host === el && !embed.gone && M.open && M.open.session.id === id) { embed.onChange = hooks.onChange; embed.onLeave = hooks.onLeave; return; }
  stopIo();
  set_embed({ onChange: hooks.onChange, onLeave: hooks.onLeave, gone: false, sid: id });
  set_host(el);
  bindHost(el, true);
  openSession(id);
}

/** The chat moved to another conversation: stop following (the session goes on on the server). */
export function detach() {
  if (!embed) return;
  stopIo();
  set_embed(null); set_host(null);
  M.page = 'home'; M.open = null;
}

/** The session the chat's view follows; null = none. */
export const attachedTo = () => (embed ? embed.sid : null);

let repaintQueued = false;
export function repaint() {
  if (!embed || repaintQueued) return;
  repaintQueued = true;
  requestAnimationFrame(() => { repaintQueued = false; if (embed && embed.onChange) embed.onChange(); });
}

/**
 * What the chat's view shows for the followed session; null = not embedded
 * (or Code is not this person's: the chat shows the conversation as read-only).
 */
export function embedView() {
  if (!embed || M.access === 'forbidden') return null;
  if (embed.gone) return { gone: true, canSend: false, closedKey: 'tab.chat.code.chat.gone' };
  const o = M.open;
  // embedded but nothing is opening (a reset, an error path): «retry», never an endless «Opening…» (19/12)
  if (!o) return { failed: true, canSend: false, closedKey: 'tab.chat.code.chat.load_failed' };
  const s = o.session;
  const st = C.effectiveStatus(s, o.live);
  const active = C.isActive(s, o.live);
  const ready = !o.loading && !o.failed;
  const plan = C.planOf(s, o.live);
  const firstMsg = C.awaitingFirstMessage(s, o.live);
  return {
    loading: o.loading, failed: !!o.failed, active, busy: !!o.busy,
    tab: hasPlanTab(o) || o.tab !== 'plan' ? o.tab : 'activity',
    canSend: ready && !C.CLOSED.has(st) && st !== 'pending_approval',
    closedKey: o.loading ? 'tab.chat.code.chat.loading' : o.failed ? 'tab.chat.code.chat.load_failed'
      : st === 'pending_approval' ? 'tab.chat.code.direct_waiting' : 'tab.chat.code.chat.closed',
    canResume: ready && C.canResume(s, o.live),
    messages: ready && o.live.turns.length ? C.chatMessages(s.id, o.live.turns, active) : null,
    hint: t(firstMsg ? 'tab.chat.code.first_message_hint' : active ? 'tab.chat.code.steer_hint'
      : plan && plan.state === 'proposed' ? 'tab.chat.code.plan.message_proposed'
        : plan && (plan.state === 'blocked' || plan.state === 'failed') ? 'tab.chat.code.plan.message_blocked'
          : 'tab.chat.code.message_hint'),
  };
}

/** Under the chat's head: the session's headline (status, mode, project · model, ring) and its menus. */
export function embedHeadHtml() {
  return '<div class="code-headline"></div>';
}

/** Between the messages and the composer: the live status line (SPEC §90), the terminal, the permission menu. */
export function embedLiveHtml() {
  return '<div class="code-live" hidden></div><div class="code-term"></div><div class="code-permmenu-host"></div>';
}

/** Before the messages: QuERI's banner (SPEC §90.3), or what the session waits for. */
export function embedLeadHtml() {
  const o = M.open;
  if (!embed || !o || o.loading) return '';
  let html = bannerHtml(o);
  if (!o.live.turns.length && o.session.status === 'pending_approval') html += `<p class="code-muted">${escHtml(t('tab.chat.code.direct_waiting'))}</p>`;
  if (C.awaitingFirstMessage(o.session, o.live) && o.session.status !== 'pending_approval') {
    html += `<p class="code-callout code-ready" role="status">${escHtml(t('tab.chat.code.ready', {
      where: [o.session.repo || o.session.path, o.session.branch].filter(Boolean).join(' · ') }))}</p>`;
  }
  return html;
}

/** Under an answer: how its turn ended, or «thinking…» while nothing is written yet. */
export function embedFootHtml(m) {
  const o = M.open;
  if (!embed || !o) return '';
  const i = C.turnOf(m.id);
  const tn = i === null ? null : o.live.turns[i];
  if (!tn) return '';
  if (m.streaming && !String(tn.text || '').trim() && !o.live.activity) {
    return `<div class="chat-step chat-step--running" role="status">${escHtml(t('tab.chat.steps.thinking'))}</div>`;
  }
  return outcomeHtml(tn) + riskyHtml(tn);
}

/** After the messages: approvals, errors, the end of the session. */
export function embedTailHtml() {
  const o = M.open;
  if (!embed || !o) return '';
  return o.loading ? `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>` : tailHtml(o);
}

/** «Modifiche» / «Piano» in the messages' place. */
export function embedPanelHtml(tab) {
  if (tab === 'files') return '<div class="code-pane code-pane--files"></div>';
  return tab === 'plan' ? '<div class="code-pane code-pane--plan"></div>' : '<div class="code-pane code-pane--changes"></div>';
}

/** The tab buttons of the headline row: «Modifiche (n)» and, with a plan, «Piano». */
export function embedTabsHtml(o) {
  const n = Object.keys(o.live.files).length;
  const btn = (k, label) => `<button type="button" class="code-chip code-chip--tab" data-code-tab="${escHtml(k)}" aria-pressed="${String(o.tab === k)}">${escHtml(label)}</button>`;
  return btn('changes', n ? t('tab.chat.code.tab.changes_n', { n }) : t('tab.chat.code.tab.changes'))
    + btn('files', t('tab.chat.code.tab.files'))
    + (hasPlanTab(o) ? btn('plan', t('tab.chat.code.tab.plan')) : '');
}

/** Fills Code's parts the chat just rendered (the permission chip, the panel). */
export function paint() {
  if (!embed || !alive() || !M.open) return;
  renderModelChips(); renderChanges(); renderPlan(); renderFiles();
}

/** The chat's composer: a message (a steer while the agent works), stop, resume. */
export function embedSend(text) { send(text); }
export function embedAbort() { act('abort', id => cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/abort`, { body: {} })); }
export function reopen() { if (embed) { embed.gone = false; openSession(embed.sid); } }

/** The chat deletes a Code conversation: the session (and its workspace) goes first. */
export async function deleteSession() {
  const id = embed && M.open ? M.open.session.id : null;
  if (!id) return;
  await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' });
  M.sessions = M.sessions.filter(s => s.id !== id);
}

export const isOpen = id => M.page === 'session' && M.open && M.open.session.id === id;

/** Follows the SSE stream from the last seq seen; reconnects with a back-off. */
export function listen(id, backoff = 1000) {
  if (stream) stream.abort();
  const ctl = new AbortController();
  set_stream(ctl);
  (async () => {
    let ok = false;
    try {
      const res = await fetch(C.eventsUrl(cfg.base, id, M.open.live.seq, pageVisible()), {
        credentials: 'same-origin', cache: 'no-store', signal: ctl.signal,
        headers: { Accept: 'text/event-stream', ...spaceHeader(viewSpaceId()) },
      });
      if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      const sse = new C.SseParser();
      setConnected(id, true);
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        ok = true;
        for (const item of sse.push(dec.decode(value, { stream: true }))) {
          if (item.type !== 'event') continue;
          let ev;
          try { ev = JSON.parse(item.data); } catch { continue; }
          onEvent(id, ev);
        }
      }
    } catch (e) {
      if (ctl.signal.aborted) return;
    }
    if (stream !== ctl || !isOpen(id)) return;
    setConnected(id, false);
    set_stream(null);
    const next = ok ? 1000 : Math.min(backoff * 2, 15000);
    later(() => { if (isOpen(id) && !stream && pageVisible()) listen(id, next); }, ok ? 500 : backoff);
  })();
}

const pageVisible = () => typeof document === 'undefined' || document.visibilityState !== 'hidden';

let visHooked = false;
/**
 * 19/12: the stream says «this screen shows the session» (`view=1`) only while the page is visible. Hidden
 * (another tab, minimised), the stream closes: the server pushes the pending approvals to the phone after a
 * short grace; visible again, it reopens from the last seq and the cards come back here.
 */
export function hookVisibility() {
  if (visHooked || typeof document === 'undefined') return;
  visHooked = true;
  document.addEventListener('visibilitychange', () => {
    const o = M.open;
    if (!o || M.page !== 'session' || o.loading || o.failed) return;
    if (!pageVisible()) { if (stream) { stream.abort(); set_stream(null); setConnected(o.session.id, false); } return; }
    if (!stream && o.session.status !== 'pending_approval' && o.session.status !== 'denied') listen(o.session.id);
    refreshApprovals(o.session.id);
  });
}

function setConnected(id, on) {
  if (!isOpen(id) || M.open.connected === on) return;
  M.open.connected = on;
  renderHeadline();
}

let paintQueued = false;
function onEvent(id, ev) {
  if (!isOpen(id)) return;
  const before = C.sessionModeOf(M.open.session, M.open.live);
  M.open.live = C.reduce(M.open.live, ev);
  if (ev.type === 'plan' || (ev.type === 'done' && ev.plan)) { schedulePlan(id); renderPlan(); }
  if (ev.type === 'mode' && C.codeModeOf(M.open.session, M.open.live) !== before) {
    M.open.session = { ...M.open.session, code_mode: M.open.live.codeMode,
      ...(ev.session_mode ? { session_mode: ev.session_mode } : {}),
      ...(Array.isArray(ev.code_modes) ? { code_modes: ev.code_modes } : {}) };
    refreshSession(id);
    renderSession();
    renderCodeModeChip();
    if (C.codeModeOf(M.open.session, M.open.live) === 'plan') loadPlan(id);
  }
  // `mode`: a Full-auto request decided elsewhere (the phone) leaves this screen's card too (19/12)
  if (ev.type === 'approval_pending' || ev.type === 'approval_resolved' || ev.type === 'mode') refreshApprovals(id);
  if (ev.type === 'done') { refreshSession(id); if (M.open.diff) loadDiff(); }
  if (ev.type === 'risky_action') {
    const what = String(ev.what || '');
    cfg.toast(t('tab.chat.code.risky.action_executed', { what }));
  }
  if (ev.type === 'finished') { M.open.prPending = false; refreshSession(id); }
  if (ev.type === 'budget_warning') {
    const msg = C.budgetWarningText(ev);
    if (msg) cfg.toast(t(msg.key, msg.params));
    M.open.live.budgetWarned = true;          // «+1 h» shows also outside Auto
  }
  if (ev.type === 'extended') { M.open.live.budgetWarned = false; refreshSession(id); }
  if (ev.type === 'pr_status' || ev.type === 'merged') { refreshSession(id); }
  // SPEC §125: the model changed (here or from another client): the header shows the new model_info
  if (ev.type === 'model') { refreshSession(id); }
  // text deltas arrive many per second: one paint per frame
  if (paintQueued) return;
  paintQueued = true;
  requestAnimationFrame(() => { paintQueued = false; if (isOpen(id)) { renderHeadline(); renderActivity(); renderComposerState(); renderLive(); } });
}

export async function refreshSession(id) {
  try {
    const s = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}`);
    if (!isOpen(id)) return;
    M.open.session = s;
    M.sessions = M.sessions.map(x => (x.id === id ? s : x));
    renderHeadline(); renderComposerState(); renderChanges(); renderPlan();
  } catch { /* the stream will tell */ }
}

/** A direct session waits for the phone: nothing runs (or streams) until it is approved. */
function pollStart(id) {
  later(async () => {
    if (!isOpen(id)) return;
    await refreshSession(id);
    if (!isOpen(id)) return;
    refreshApprovals(id);
    const st = M.open.session.status;
    if (st === 'pending_approval') { pollStart(id); return; }
    renderActivity();
    if (st !== 'denied' && st !== 'error') listen(id);
  }, 3000);
}

export async function refreshApprovals(id, attempt = 0) {
  if (!isOpen(id)) return;
  const o = M.open;
  const keys = C.pendingKeys(o.session, o.live, o.prPending && o.finishKey);
  // 19/12: the cards this login may decide (the server gives the nonce only to an approving login)
  const cards = await loadCards(o.session);
  if (!isOpen(id)) return;
  const match = C.matchCards(cards, o.session, keys);
  o.extraCards = match.extra;
  if (!keys.length) { o.approvals = {}; renderActivity(); return; }
  if (keys.some(k => !(o.session.approvals || {})[k])) {
    try { o.session = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}`); } catch { /* retry below */ }
    if (!isOpen(id)) return;
  }
  // The browser cannot read the phone request (/v1/app/* is not proxied, and
  // only an approver token may): linked = waiting on the phone; the stream and
  // the session status say when it is answered.
  const map = o.session.approvals || {};
  const out = {};
  for (const k of keys) out[k] = C.approvalView(map[k], null, Date.now(), match.byKey[k] || null);
  if (!isOpen(id)) return;
  o.approvals = out;
  renderActivity();
  if (Object.values(out).some(v => v.state === 'preparing') && attempt < 12) later(() => refreshApprovals(id, attempt + 1), attempt < 4 ? 500 : 1500);
  else if (o.prPending) later(async () => { await refreshSession(id); refreshApprovals(id, 0); }, 5000);
}

/** The pending approval cards of the session's conversation, [] when there is none or they cannot be read. */
async function loadCards(session) {
  const cid = session && session.conversation_id;
  if (!cid) return [];
  try {
    const d = await cfg.assist(`/v1/history/conversations/${encodeURIComponent(cid)}/approvals`);
    return ((d && d.results) || []).map(cleanCard).filter(Boolean);
  } catch { return []; }
}

/** Approve / Deny from this screen (19/12), after the explicit confirmation of the card (a real click). */
export async function decideCard(aid, decision) {
  const o = M.open;
  if (!o) return;
  const card = [...Object.values(o.approvals || {}).map(v => v && v.card), ...(o.extraCards || [])]
    .find(c => c && c.id === aid);
  o.apprConfirm = null;
  if (!card || !card.nonce) return;
  const id = o.session.id;
  try {
    await cfg.assist(`/v1/app/approvals/${encodeURIComponent(aid)}`, { body: { decision, nonce: card.nonce } });
  } catch (e) { cfg.toast(codeErr(e)); }
  if (!isOpen(id)) return;
  await refreshSession(id);
  refreshApprovals(id);
}
