// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «Code» page of the web chat (SPEC §25): the Code sessions, a new session,
 * one session live (step timeline, terminal, approvals, follow-ups), its diff,
 * the check and how it ends. Pure logic in ./code.js.
 *
 * Owner only: brain-assist answers 403 `code.forbidden` to anyone else, and
 * the page then says so in one sentence (the side-panel entry is hidden).
 *
 * Approvals are never decided here: the decision needs the approver phone's
 * unlock (SPEC §15). The page shows what is asked and «waiting for approval on
 * the phone»; the event stream says when it is answered.
 *
 * Leaving the page only stops LISTENING: the session goes on on the server and
 * its end is notified on the phone (`brain://code/<id>`).
 */
import * as C from './code.js';
import { mountCodeSecrets } from './code-secret-ui.js';
import * as CLI from './code-cli.js';
import * as F from './forks.js';
import * as Ring from './context-ring.js';
import * as NP from './new-project.js';
import * as A from './artifacts.js';
import { sourceOf as filesSource } from './code-files.js';
import { mountCodeFiles } from './code-files-ui.js';
import { costPerMtok, modelLocation, fmtMoney, priceLine } from './models.js';
import { menuHtml } from './model-menu.js';
import { spaceHeader, hasWorkSpaces } from '../space-state.js';
import { orb } from '../orb-ui.js';
import { queriSvg } from './queri.js';

let cfg = null;      // {assist, base, t, escHtml, toast, stepsHtml, pageHead, icons, spaceId}
let host = null;     // the .chat-page element the page renders into
let stream = null;   // AbortController of the live event stream
let timers = [];
let liveTimer = null;   // ticks the activity line's seconds (SPEC §90), only while it shows
/**
 * SPEC §91: the session open INSIDE the chat's view (one conversation view):
 * {onChange, onLeave, gone}. The chat renders the messages and the composer;
 * this module keeps the session live and fills Code's extras (headline, mode
 * menu, permission chip, status line, terminal, «Modifiche»). null = page mode.
 */
let embed = null;
const OPEN_TIMEOUT_MS = 30000;

const M = {
  page: 'home',          // home | new | session
  access: 'unknown',     // unknown | ok | forbidden | not_configured
  sessions: [],
  loading: false,
  error: '',
  form: null,
  open: null,            // {session, live, connected, tab, diff, approvals, caps, busy, checking, prPending, termOpen}
  maint: null,           // maintenance panel: {loading, data, view, error, selected: Set, running, result}
  forks: {},             // SPEC §86, the picker: folder -> {open, loading, data, error, busy, result}
  codeModels: null,      // SPEC §125: GET /v1/code/models, for the in-session model chips
};

export function configure(c) { cfg = c; }

/** The active space changed (SPEC §56): sessions and access are the new space's. */
export function reset() {
  stopIo();
  embed = null;
  M.page = 'home'; M.access = 'unknown'; M.accessCode = ''; M.sessions = [];
  M.form = null; M.open = null; M.maint = null; M.error = ''; M.workNames = null; M.forks = {}; M.codeModels = null;
}

/** The work space the chat shows (SPEC §131), or '' (personal). */
const viewSpaceId = () => (cfg && cfg.spaceId ? cfg.spaceId() || '' : '');
/** In a work space (SPEC §55): project sessions, worktree only, a visibility. */
const inWork = () => !!viewSpaceId();

/**
 * SPEC §191.5: the sessions of Personal and of every work space together (the phone's way), each work row with
 * its space; without a work space the list is the personal one, as before. The list is the person's own view:
 * no space header.
 */
const listSessions = () => (hasWorkSpaces()
  ? cfg.assist('/v1/code/sessions?limit=50&all_spaces=true&include=cli', { space: false })
  : cfg.assist('/v1/code/sessions?limit=50&include=cli'));

/** Access as last seen (the side panel hides the entry when 'forbidden'). */
export function access() { return M.access; }

const t = (...a) => cfg.t(...a);
const escHtml = s => cfg.escHtml(s);
const lang = () => (cfg.lang ? cfg.lang() : 'en');

/** ERI Code error codes in the person's language (P3 §4); anything else as the chat says it. */
function codeErr(e) {
  const k = C.errorKey(e && e.code);
  return k ? t(k) : cfg.errorText(e);
}

function accessOf(e) {
  if (e && e.status === 403 && String(e.code || '').startsWith('code.')) { M.accessCode = e.code; return 'forbidden'; }
  if (e && e.code === 'code.not_configured') return 'not_configured';
  return null;
}

/** Asks once whether this person may use Code. */
export async function probe() {
  if (M.access !== 'unknown') return M.access;
  try {
    const d = await listSessions();
    M.sessions = d.results || [];
    M.access = 'ok';
  } catch (e) {
    M.access = accessOf(e) || 'unknown';
  }
  return M.access;
}

/**
 * The listeners of a host element: the Code page (`.chat-page`) or, embedded,
 * the chat's main column. The page sits inside the main column, so each
 * binding answers only in its own mode (never twice for one click).
 */
function bindHost(el, forEmbed) {
  const key = forEmbed ? 'codeBoundEmbed' : 'codeBound';
  if (el.dataset[key]) return;
  const on = f => e => { if (!!embed === forEmbed) f(e); };
  el.addEventListener('click', on(onClick));
  el.addEventListener('input', on(onInput));
  el.addEventListener('change', on(onChange));
  el.addEventListener('submit', on(onSubmit));
  el.addEventListener('keydown', on(onKey));
  // a pick in the model menu (coloured tags, SPEC §197) = a pick in the old select
  el.addEventListener('mmenu-pick', on(e => {
    const { attr, key } = e.detail;
    if (attr === 'code-model' && M.open) changeModel({ dataset: { codeModelPick: '' }, value: key });
    else if (attr === 'code-advisor' && M.open) changeAdvisor({ value: key });
    else if (attr.startsWith('form:')) onChange({ target: { tagName: 'SELECT', name: attr.slice(5), value: key, dataset: {} } });
  }));
  el.addEventListener('toggle', on(onToggle), true);
  el.dataset[key] = '1';
}

export function mount(el) {
  if (embed) detach();
  host = el;
  el.classList.add('code-host');
  bindHost(el, false);
  render();
  if (M.page === 'home') refresh();
  else if (M.page === 'session' && M.open && !stream) listen(M.open.session.id);
}

/** The page is left: stop listening (the session keeps running on the server). */
export function unmount() {
  if (embed) return;           // the chat's view follows a session: it is not the page's
  stopIo();
  if (host) host.classList.remove('code-host', 'code-session');
  host = null;
}

function stopIo() {
  stopCliLive();
  if (stream) { stream.abort(); stream = null; }
  timers.forEach(clearTimeout); timers = [];
  if (liveTimer) { clearInterval(liveTimer); liveTimer = null; }
}

let liveCli = null;
const alive = () => host && host.isConnected;
const later = (fn, ms) => { const id = setTimeout(fn, ms); timers.push(id); return id; };

async function refresh() {
  M.loading = true; M.error = '';
  if (inWork() && !M.workNames) loadWorkNames();
  try {
    const d = await listSessions();
    M.sessions = d.results || []; M.access = 'ok';
  } catch (e) {
    const a = accessOf(e);
    if (a) M.access = a; else M.error = codeErr(e);
  }
  M.loading = false;
  if (alive() && M.page === 'home') render();
}

// ── rendering ───────────────────────────────────────────────────────────────
function render() {
  if (!alive()) return;
  if (embed) { repaint(); return; }
  host.classList.toggle('code-session', M.page === 'session');
  if (M.access === 'forbidden' || M.access === 'not_configured') {
    const why = M.access !== 'forbidden' ? 'tab.chat.code.not_configured'
      : M.accessCode === 'code.space_forbidden' ? 'tab.chat.code.err.space_forbidden' : 'tab.chat.code.forbidden';
    host.innerHTML = cfg.pageHead(t('tab.chat.nav.code')) + '<div class="chat-soon"><div class="chat-soon-ico" aria-hidden="true">'
      + cfg.icons.code + `</div><p>${escHtml(t(why))}</p></div>`;
    return;
  }
  if (M.page === 'new') { renderNew(); return; }
  if (M.page === 'session' && M.open) { renderSession(); return; }
  if (M.page === 'cli' && M.cli) { renderCli(); return; }
  renderHome();
}

const STATUS_KEYS = {
  running: 'tab.chat.code.status.running', starting: 'tab.chat.code.status.running',
  queued: 'tab.chat.code.status.queued',
  waiting_approval: 'tab.chat.code.status.waiting', pending_approval: 'tab.chat.code.status.waiting',
  idle: 'tab.chat.code.status.idle', finished: 'tab.chat.code.status.done',
  discarded: 'tab.chat.code.status.discarded', denied: 'tab.chat.code.status.denied',
  error: 'tab.chat.code.status.error',
};
const STATUS_TONE = {
  running: 'run', starting: 'run', queued: 'run', waiting_approval: 'wait', pending_approval: 'wait',
  idle: 'idle', finished: 'done', discarded: 'done', denied: 'bad', error: 'bad',
};

function statusChip(st) {
  const key = STATUS_KEYS[st] || 'tab.chat.code.status.idle';
  return `<span class="code-chip code-chip--${escHtml(STATUS_TONE[st] || 'idle')}">${escHtml(t(key))}</span>`;
}

function agoText(sec) {
  if (sec < 60) return t('tab.chat.code.ago.now');
  if (sec < 3600) return t('tab.chat.code.ago.min', { n: Math.floor(sec / 60) });
  if (sec < 86400) return t('tab.chat.code.ago.h', { n: Math.floor(sec / 3600) });
  return t('tab.chat.code.ago.d', { n: Math.floor(sec / 86400) });
}

function renderHome() {
  const now = Date.now();
  const head = cfg.pageHead(t('tab.chat.nav.code'),
    `<button type="button" class="btn chat-page-btn" data-code-act="refresh">${escHtml(t('tab.chat.code.refresh'))}</button>`
    // maintenance is the personal Code's (SPEC §55.1: code.personal_only)
    + (inWork() ? '' : `<button type="button" class="btn chat-page-btn" data-code-act="maint" aria-expanded="${M.maint ? 'true' : 'false'}">${escHtml(t('tab.chat.code.maint.button'))}</button>`)
    // «Nuovo progetto» (SPEC §112) is the owner's, from the personal context
    + (inWork() ? '' : `<button type="button" class="btn chat-page-btn" data-code-act="new-project">` + cfg.icons.plus
    + `<span>${escHtml(t('tab.chat.code.newproj.title'))}</span></button>`)
    + `<button type="button" class="btn btn--primary chat-page-btn" data-code-act="new">` + cfg.icons.plus
    + `<span>${escHtml(t('tab.chat.code.new'))}</span></button>`);
  let body;
  if (!M.sessions.length && M.loading) body = `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`;
  else if (!M.sessions.length && M.error) body = `<p class="code-err">${escHtml(M.error)}</p>`;
  else if (!M.sessions.length) body = `<div class="chat-soon"><div class="chat-soon-ico" aria-hidden="true">` + cfg.icons.code
    + `</div><p>${escHtml(t('tab.chat.code.empty'))}</p></div>`;
  else {
    body = '<div class="code-list">' + M.sessions.map(s => {
      if (CLI.isCli(s)) {
        // SPEC §253: a terminal session, mirrored read-only: its own card, never a Code session's actions
        return `<button type="button" class="chat-card code-card" data-code-cli-open="${escHtml(s.id)}">
        <span class="chat-card-top">` + CLI.cliBadge(s, t, escHtml, queriSvg())
          + `<strong>${escHtml(s.title || s.path || s.id.slice(0, 8))}</strong>`
          + `<span class="code-chip">${escHtml(t('tab.chat.code.cli.terminal'))}</span></span>
        <span class="chat-card-meta code-mono">${escHtml(CLI.cliMeta(s, t, agoText(C.ago(s.updated, now))))}</span></button>`;
      }
      const q = C.queueView(s, null);
      const meta = [s.path, s.branch, agoText(C.ago(s.updated, now)), C.costText(s, lang()),
        q ? queueText(q) : '', s.parked ? t('tab.chat.code.parked_short') : ''].filter(Boolean).join(' · ');
      return `<button type="button" class="chat-card code-card" data-code-open="${escHtml(s.id)}">
        <span class="chat-card-top"><strong>${escHtml(s.title || s.path || s.id.slice(0, 8))}</strong>`
        + (s.paid ? paidChip() : '') + modeChip(s.session_mode, true)
        + (s.plan_state ? planChip(s.plan_state) : '') + workChips(s) + statusChip(s.status) + `</span>
        <span class="chat-card-meta code-mono">${escHtml(meta)}</span>`
        + (s.error && s.error.code ? `<span class="code-err code-card-err">${escHtml(errorText(s.error))}</span>` : '')
        + '</button>';
    }).join('') + '</div>';
  }
  host.innerHTML = head + maintHtml() + body;
}

/** A mirrored CLI session: the transcript, read-only (SPEC §253). */
function renderCli() {
  const s = M.cli.session;
  host.innerHTML = cfg.pageHead(s.title || s.path || t('tab.chat.code.cli.title'),
    `<button type="button" class="btn chat-page-btn" data-code-cli-back>${escHtml(t('tab.chat.code.cli.back'))}</button>`
    + `<button type="button" class="btn chat-page-btn" data-code-cli-del>${escHtml(t('tab.chat.code.cli.delete'))}</button>`)
    + '<p class="code-muted">' + CLI.cliBadge(s, t, escHtml, queriSvg())
    + ` ${escHtml(t('tab.chat.code.cli.note'))} ${escHtml(CLI.cliMeta(s, t, ''))}</p>`
    + (M.cli.error ? `<p class="code-err">${escHtml(t('tab.chat.code.cli.error'))}</p>` : '<div data-code-cli-log>' + CLI.transcriptHtml(M.cli.events || [], t, escHtml) + '</div>')
    + CLI.remoteHtml(M.cli.remote || { state: 'off' }, t, escHtml, M.cli.last, M.cli.live);
}

async function openCli(id) {
  const s = M.sessions.find(x => x.id === id);
  if (!s) return;
  M.page = 'cli'; M.cli = { session: s, events: [], error: false, remote: { state: 'off' }, last: null, live: { state: '', mode: '', requests: [] } };
  render();
  try {
    const d = await cfg.assist(`/v1/code/cli/sessions/${encodeURIComponent(id)}/events?limit=500`);
    M.cli.events = d.results || [];
  } catch { M.cli.error = true; }
  await loadCliRemote();
  if (alive() && M.page === 'cli') render();
  startCliLive(id);
}

/** SPEC §580: can this session be messaged from here? Off (and invisible) unless the server says so. */
async function loadCliRemote() {
  const c = M.cli;
  if (!c) return;
  try {
    const conf = await cfg.assist('/v1/code/cli/remote/config');
    if (!conf || !conf.enabled) { c.remote = { state: 'off' }; return; }
    const ms = await cfg.assist('/v1/code/cli/remote/machines');
    c.remote = CLI.remoteView(conf, ms.results || [], c.session);
    if (c.remote.machine) {
      const st = await cfg.assist(`/v1/code/cli/remote/machines/${encodeURIComponent(c.remote.machine.id)}/messages?limit=1`);
      c.last = (st.results || [])[0] || null;
    }
  } catch { c.remote = { state: 'off' }; }
}

/** The composer is redrawn only when its shape changes; a draft in the textarea is kept. */
function redrawCliRemote() {
  const box = host && host.querySelector('[data-code-cli-remote]');
  if (!box || !M.cli) return;
  const draft = box.querySelector('textarea') ? box.querySelector('textarea').value : '';
  box.outerHTML = CLI.remoteHtml(M.cli.remote, t, escHtml, M.cli.last, M.cli.live) || '<div data-code-cli-remote></div>';
  const ta = host.querySelector('[data-code-cli-remote] textarea');
  if (ta && draft) ta.value = draft;
}

function redrawCliRequests() {
  const box = host && host.querySelector('[data-code-cli-requests]');
  if (box && M.cli) box.innerHTML = CLI.requestsHtml(M.cli.live.requests, t, escHtml);
}

function redrawCliLog() {
  const log = host && host.querySelector('[data-code-cli-log]');
  if (log && M.cli) log.innerHTML = CLI.transcriptHtml(M.cli.events || [], t, escHtml);
}

/** SPEC §771: what a frame of the stream changes on the page. */
function applyCliFrame(fr) {
  const c = M.cli;
  if (!c || !fr) return;
  if (fr.type === 'mirror') {
    const last = c.events.length ? c.events[c.events.length - 1].seq : -1;
    if (fr.event.seq <= last) return;
    c.events.push(fr.event);
    redrawCliLog();
  } else if (fr.type === 'state') {
    const changed = c.live.state !== fr.state || c.live.mode !== fr.mode;
    c.live.state = fr.state; c.live.mode = fr.mode;
    if (changed) redrawCliRemote();
  } else if (fr.type === 'request') {
    const r = { ...fr.request, _at: Date.now(), _in: Number(fr.request.expires_in) || 0 };
    c.live.requests = c.live.requests.filter(x => x.id !== r.id).concat(r.status === 'open' ? [r] : []);
    redrawCliRequests();
  } else if (fr.type === 'ack') {
    c.last = { status: fr.ack.status };
    const st = host && host.querySelector('[data-code-cli-remote-status]');
    if (st) st.textContent = CLI.remoteStatus(c.last, t);
  }
}

let cliEs = null;
let cliTick = null;

function stopCliLive() {
  if (liveCli) { clearInterval(liveCli); liveCli = null; }
  if (cliTick) { clearInterval(cliTick); cliTick = null; }
  if (cliEs) { cliEs.close(); cliEs = null; }
}

/**
 * Live view of a mirrored session (SPEC §771): the server's SSE stream (events, state, approval requests, the fate of
 * what was sent), with a 3 s poll as the fallback when the stream cannot be had. A countdown keeps the cards honest.
 */
function startCliLive(id) {
  stopCliLive();
  const off = () => !alive() || M.page !== 'cli' || !M.cli || M.cli.session.id !== id;
  cliTick = setInterval(() => {
    if (off()) { stopCliLive(); return; }
    const reqs = M.cli.live.requests;
    const left = reqs.filter(r => Date.now() - r._at < r._in * 1000);
    if (left.length !== reqs.length) { M.cli.live.requests = left; redrawCliRequests(); return; }
    host.querySelectorAll('[data-code-cli-request]').forEach(el => {
      const r = reqs.find(x => x.id === el.dataset.codeCliRequest);
      const ttl = el.querySelector('[data-code-cli-ttl]');
      if (r && ttl) ttl.textContent = t('tab.chat.code.cli.remote.expires', { s: Math.max(0, Math.ceil(r._in - (Date.now() - r._at) / 1000)) });
    });
  }, 1000);
  if (typeof EventSource === 'function') {
    const after = M.cli.events.length ? M.cli.events[M.cli.events.length - 1].seq : -1;
    const es = new EventSource(`/assist/v1/code/cli/sessions/${encodeURIComponent(id)}/stream?after=${after}`, { withCredentials: true });
    cliEs = es;
    for (const ev of ['mirror', 'state', 'request', 'ack']) {
      es.addEventListener(ev, m => { if (!off()) applyCliFrame(CLI.parseFrame(ev, m.data)); });
    }
    // a non-200 closes it for good (404 off, 429 too many streams): the poll takes over
    es.addEventListener('error', () => { if (es.readyState === EventSource.CLOSED && cliEs === es) { cliEs = null; pollCliLive(id); } });
    return;
  }
  pollCliLive(id);
}

function pollCliLive(id) {
  if (liveCli) clearInterval(liveCli);
  liveCli = setInterval(async () => {
    if (!alive() || M.page !== 'cli' || !M.cli || M.cli.session.id !== id) { stopCliLive(); return; }
    try {
      const evs = M.cli.events || [];
      const after = evs.length ? evs[evs.length - 1].seq : -1;
      const d = await cfg.assist(`/v1/code/cli/sessions/${encodeURIComponent(id)}/events?after=${after}&limit=200`);
      const fresh = d.results || [];
      const before = M.cli.remote && M.cli.remote.state;
      await loadCliRemote();
      if (!alive() || M.page !== 'cli' || !M.cli) return;
      if (fresh.length) { M.cli.events = evs.concat(fresh); redrawCliLog(); }
      const m = M.cli.remote && M.cli.remote.machine;
      if (m) {
        M.cli.live.state = m.state || M.cli.live.state; M.cli.live.mode = m.mode || M.cli.live.mode;
        try {
          const rq = await cfg.assist(`/v1/code/cli/remote/machines/${encodeURIComponent(m.id)}/requests`);
          M.cli.live.requests = (rq.results || []).map(r => ({ ...r, _at: Date.now(), _in: Number(r.expires_in) || 0 }));
        } catch { /* older server: no requests */ }
      }
      if ((M.cli.remote && M.cli.remote.state) !== before) redrawCliRemote();
      else {
        redrawCliRequests();
        const st = host.querySelector('[data-code-cli-remote-status]');
        if (st) st.textContent = CLI.remoteStatus(M.cli.last, t);
      }
    } catch { /* a missed tick is fine */ }
  }, 3000);
}

async function postCliMessage(body) {
  const c = M.cli;
  return cfg.assist(`/v1/code/cli/remote/machines/${encodeURIComponent(c.remote.machine.id)}/message`, { method: 'POST', body });
}

async function sendCliControl(body, doneKey) {
  const c = M.cli;
  if (!c || !c.remote || c.remote.state !== 'ready') return;
  try { await postCliMessage(body); if (doneKey) cfg.toast(t(doneKey)); } catch (e) { cfg.toast(cfg.errorText(e)); }
}

async function answerCliRequest(id, how) {
  const c = M.cli;
  if (!c || !c.remote || c.remote.state !== 'ready' || !id) return;
  const decision = how === 'deny' ? 'deny' : 'allow';
  c.live.requests = c.live.requests.filter(r => r.id !== id);   // the card closes at once; the server has the last word
  redrawCliRequests();
  try {
    await postCliMessage(CLI.answerBody(c.session.id, id, decision, how === 'allow-remember', CLI.newNonce()));
  } catch (e) {
    cfg.toast(e && e.code === 'remote.question_closed' ? t('tab.chat.code.cli.remote.answer_closed') : cfg.errorText(e));
  }
}

async function changeCliMode(sel) {
  const c = M.cli;
  if (!c || !c.remote || c.remote.state !== 'ready') return;
  const target = CLI.MODES.includes(sel.value) ? sel.value : null;
  if (!target) return;
  if (CLI.AUTO_MODES.has(target) && !window.confirm(t(`tab.chat.code.mode.switch_confirm.${target}`))) { sel.value = c.live.mode || 'classic'; return; }
  try {
    await postCliMessage(CLI.modeBody(c.session.id, target, CLI.newNonce()));
    c.live.mode = target;
  } catch (e) { sel.value = c.live.mode || 'classic'; cfg.toast(cfg.errorText(e)); }
}

async function sendCliRemote(form) {
  const c = M.cli;
  const ta = form.querySelector('textarea');
  const text = ta ? ta.value.trim() : '';
  if (!c || !c.remote || c.remote.state !== 'ready' || !text) return;
  try {
    const r = await cfg.assist(`/v1/code/cli/remote/machines/${encodeURIComponent(c.remote.machine.id)}/message`,
      { method: 'POST', body: CLI.promptBody(c.session.id, text, CLI.newNonce()) });
    c.last = { status: r && r.status };
    if (ta) ta.value = '';
    const st = host.querySelector('[data-code-cli-remote-status]');
    if (st) st.textContent = t('tab.chat.code.cli.remote.sent');
  } catch (e) { cfg.toast(cfg.errorText(e)); }
}

async function revokeCliMachine() {
  const c = M.cli;
  if (!c || !c.remote || !c.remote.machine || !window.confirm(t('tab.chat.code.cli.remote.revoke_confirm'))) return;
  try {
    await cfg.assist(`/v1/code/cli/remote/machines/${encodeURIComponent(c.remote.machine.id)}/revoke`, { method: 'POST', body: {} });
    cfg.toast(t('tab.chat.code.cli.remote.revoked'));
    await loadCliRemote();
    render();
  } catch (e) { cfg.toast(cfg.errorText(e)); }
}

async function deleteCli() {
  const id = M.cli && M.cli.session.id;
  if (!id || !window.confirm(t('tab.chat.code.cli.confirm'))) return;
  try {
    await cfg.assist(`/v1/code/cli/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' });
    M.sessions = M.sessions.filter(x => x.id !== id);
    cfg.toast(t('tab.chat.code.cli.deleted'));
  } catch (e) { cfg.toast(cfg.errorText(e)); return; }
  M.page = 'home'; M.cli = null; render();
}

/** A work session's project and «private» (SPEC §55.3); nothing on a personal one. */
function workChips(s) {
  if (!s || !s.space_id) return '';
  const p = projectName(s);
  return (s.space && s.space.name ? `<span class="space-tag space-tag--work">${escHtml(s.space.name)}</span>` : '')
    + (p ? `<span class="space-tag">${escHtml(p)}</span>` : '')
    + (s.visibility === 'private' ? `<span class="space-tag">${escHtml(t('tab.chat.space.private'))}</span>` : '');
}

/** The project's name: a work session carries only `project_id`. */
function projectName(s) {
  if (s.project && s.project.name) return s.project.name;
  return (M.workNames && M.workNames[s.project_id]) || '';
}

/** project_id → name, from the work catalog's folders (SPEC §55.2). */
async function loadWorkNames() {
  M.workNames = {};
  try {
    const d = await cfg.assist('/v1/code/projects?details=true');
    for (const r of d.results || []) if (r.project_id && r.project) M.workNames[r.project_id] = r.project.name || '';
  } catch { /* names are a nicety */ }
  if (alive() && M.page === 'home') render();
}

/** The session-mode badge (§25.16); `quiet`: nothing for classic (the list). */
function modeChip(mode, quiet) {
  if (quiet && mode === 'classic') return '';
  return `<span class="code-chip code-chip--mode code-chip--mode-${escHtml(mode)}" title="${escHtml(t('tab.chat.code.modechip.label'))}">${escHtml(
    t(CODE_MODE_TITLE[mode]))}</span>`;
}

function planChip(state) {
  return `<span class="code-chip code-chip--${escHtml(C.planStateTone(state))}">${escHtml(t(C.planStateKey(state)))}</span>`;
}

function prChipHtml(chip) {
  if (!chip) return '';
  const labels = Array.isArray(chip.label) ? chip.label.map(k => t(k)) : [chip.label];
  const url = /^https:\/\//.test(chip.url || '') ? chip.url : '#';
  return `<a href="${escHtml(url)}" target="_blank" rel="noopener noreferrer" class="code-chip code-chip--${escHtml(chip.tone)}" title="PR #${escHtml(String(chip.number))}">${escHtml(
    labels.join(' · '))}</a>`;
}

const CODE_MODE_TITLE = { classic: 'tab.chat.code.mode.classic', plan: 'tab.chat.code.mode.plan',
  semi_auto: 'tab.chat.code.mode.semi_auto', full_auto: 'tab.chat.code.mode.full_auto' };
const CODE_MODE_HELP = { classic: 'tab.chat.code.mode.classic_help', plan: 'tab.chat.code.mode.plan_help',
  semi_auto: 'tab.chat.code.mode.semi_auto_help', full_auto: 'tab.chat.code.mode.full_auto_help' };

const paidChip = () => `<span class="code-chip code-chip--paid">${escHtml(t('tab.chat.code.paid'))}</span>`;

function queueText(q) {
  return q.length ? t('tab.chat.code.queued_of', { n: q.position, total: q.length }) : t('tab.chat.code.queued_at', { n: q.position });
}

/** `{code, message}` (session.error / done.error_code) → text. */
function errorText(err) {
  const k = C.errorKey(err && err.code);
  return k ? t(k) : (err && (err.message || err.code)) || '';
}

// ── maintenance (owner only, P3 §3) ─────────────────────────────────────────
async function loadMaint() {
  M.maint = { loading: true, data: null, view: null, error: '', selected: new Set(), running: false, result: null };
  render();
  try {
    const d = await cfg.assist('/v1/code/maintenance');
    if (!M.maint) return;
    M.maint.data = d; M.maint.view = C.maintenanceView(d);
  } catch (e) {
    if (!M.maint) return;
    M.maint.error = e && e.status === 403 ? t('tab.chat.code.maint.forbidden') : codeErr(e);
  }
  M.maint.loading = false;
  if (alive() && M.page === 'home') render();
}

async function runGc() {
  const m = M.maint;
  if (!m || !m.view || m.running) return;
  const body = C.gcBody(m.view, [...m.selected]);
  if (body.delete_branches && !window.confirm(t('tab.chat.code.maint.delete_confirm', { n: body.delete_branches.length }))) return;
  m.running = true; m.result = null; render();
  try {
    const r = C.gcResult(await cfg.assist('/v1/code/maintenance/gc', { body }));
    if (M.maint !== m) return;
    m.result = r.pending ? t('tab.chat.code.maint.approval_pending')
      : t('tab.chat.code.maint.done', { parked: r.parked, deleted: r.deleted, skipped: r.skipped });
    m.selected = new Set();
    const d = await cfg.assist('/v1/code/maintenance').catch(() => null);
    if (d && M.maint === m) { m.data = d; m.view = C.maintenanceView(d); }
  } catch (e) {
    if (M.maint === m) m.result = codeErr(e);
  }
  if (M.maint === m) m.running = false;
  if (alive() && M.page === 'home') render();
}

function maintHtml() {
  const m = M.maint;
  if (!m) return '';
  let html = `<section class="code-maint" aria-label="${escHtml(t('tab.chat.code.maint.title'))}"><h3>${escHtml(t('tab.chat.code.maint.title'))}</h3>`;
  if (m.loading) return html + `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p></section>`;
  if (m.error) return html + `<p class="code-err">${escHtml(m.error)}</p></section>`;
  const v = m.view;
  if (v.disk) {
    html += `<p class="${v.disk.ok ? 'code-muted' : 'code-err'}">${escHtml(t(v.disk.ok ? 'tab.chat.code.maint.disk' : 'tab.chat.code.maint.disk_low',
      { free: v.disk.free, total: v.disk.total, min: v.disk.min }))}</p>`;
    if (v.disk.pct !== null) {
      html += `<div class="code-bar${v.disk.ok ? '' : ' code-bar--over'}" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${escHtml(String(v.disk.pct))}"
        aria-label="${escHtml(t('tab.chat.code.maint.disk_used'))}"><span style="width:${escHtml(String(v.disk.pct))}%"></span></div>`;
    }
  }
  html += `<p class="code-muted">${escHtml(v.gc.enabled ? t('tab.chat.code.maint.gc_auto', { days: v.gc.days }) : t('tab.chat.code.maint.gc_off'))}`
    + (v.gc.lastRun ? ` · ${escHtml(t('tab.chat.code.maint.last_run', { when: agoText(C.ago(v.gc.lastRun, Date.now())) }))}` : '') + '</p>';
  if (!v.stale.length) html += `<p class="code-muted">${escHtml(t('tab.chat.code.maint.none'))}</p>`;
  else {
    html += '<ul class="code-maint-list">' + v.stale.map(x => {
      const detail = [x.branch, t('tab.chat.code.maint.age', { n: x.age }), x.unpushed ? t('tab.chat.code.maint.unpushed', { n: x.unpushed }) : '',
        x.dirty ? t('tab.chat.code.maint.dirty') : ''].filter(Boolean).join(' · ');
      const box = x.selectable ? `<label class="code-maint-del"><input type="checkbox" data-maint-del="${escHtml(x.id)}"${escHtml(m.selected.has(x.id) ? ' checked' : '')}>
        ${escHtml(t('tab.chat.code.maint.also_delete'))}</label>` : '';
      return `<li><strong>${escHtml(x.title)}</strong> <span class="code-chip code-chip--${escHtml(x.action === 'skip_dirty' || x.action === 'needs_approval' ? 'wait' : 'idle')}">${escHtml(t(x.key))}</span>
        <small class="code-mono code-muted">${escHtml(detail)}</small>` + box + '</li>';
    }).join('') + '</ul>';
  }
  html += `<div class="code-actions"><button type="button" class="btn btn--primary" data-code-act="gc"${m.running ? ' disabled' : ''}>${escHtml(
    t(m.running ? 'tab.chat.loading' : 'tab.chat.code.maint.run'))}</button></div>`;
  if (m.selected.size) html += `<p class="code-warn">${escHtml(t('tab.chat.code.maint.needs_phone'))}</p>`;
  if (m.result) html += `<p class="code-muted" role="status">${escHtml(m.result)}</p>`;
  return html + '</section>';
}

// ── new session ─────────────────────────────────────────────────────────────
function newForm() {
  return { loading: true, error: '', projects: [], models: [], mode: 'worktree', project: null, slug: '', visibility: 'project',
    executor: null, execReasoning: null, planner: '', planReasoning: null, task: '', check: '', creating: false,
    codeMode: 'classic', planTasks: false, openspecInit: false, confirmMode: false };
}

/** «Nuova sessione» on [project], branching from [base] (a fork's branch, SPEC §87). */
export async function startNewOn(project, base) {
  await startNew();
  const f = M.form;
  if (!f || !f.projects.some(p => p.path === project)) return;
  f.project = project; f.mode = 'worktree';
  f.base = /^[A-Za-z0-9._\/-]{1,100}$/.test(base || '') ? base : '';
  if (alive() && M.page === 'new') render();
}

/**
 * SPEC §147: «Manda a ERI Code» from an artifact — the form with [task] as the
 * first message, [artifact] sent to the session (its read_artifact may read
 * it) and the folder of [projectId] picked; none found: the person picks it.
 */
export async function startNewFor({ projectId = '', task = '', artifact = null } = {}) {
  await startNew();
  const f = M.form;
  if (!f || f.error) return;
  f.task = String(task || '');
  const id = A.artifactId(artifact && artifact.id);
  f.artifact = id ? { id, title: String((artifact && artifact.title) || '') } : null;
  let path = A.folderFor(f.projects, projectId, null);
  if (!path && projectId) {
    try {
      path = A.folderFor(f.projects, projectId,
        await cfg.assist(`/v1/code/projects/${encodeURIComponent(projectId)}/checkout`));
    } catch { path = null; }
  }
  f.project = path;
  f.pickProject = !path;
  if (path) {
    const p = f.projects.find(x => x.path === path);
    f.mode = p && !p.git && !inWork() ? 'direct' : 'worktree';
  }
  if (alive() && M.page === 'new') render();
}

async function startNew() {
  M.page = 'new'; M.form = newForm(); render();
  try {
    const [p, m] = await Promise.all([cfg.assist('/v1/code/projects?details=true'), cfg.assist('/v1/code/models')]);
    const f = M.form;
    if (!f) return;
    f.projects = p.results || [];
    f.models = m.results || [];
    const first = f.projects[0];
    f.project = first ? first.path : null;
    if (first && !first.git && !inWork()) f.mode = 'direct';
    M.codeModels = m;
    // SPEC §125: a default pointing at a thinking variant selects its base + the variant's reasoning
    const execs = C.codeModelChoices(f.models, 'executor');
    const def = C.resolveStoredChoice(f.models, (m.defaults || {}).code_executor);
    const ch = (def && execs.find(x => x.id === def.model)) || execs.find(x => x.available) || null;
    f.executor = ch ? ch.id : null;
    f.execReasoning = ch ? C.reasoningOf(ch, def && def.model === ch.id ? def.reasoning : null) : null;
    f.loading = false;
  } catch (e) {
    const a = accessOf(e);
    if (a) M.access = a;
    if (M.form) { M.form.loading = false; M.form.error = codeErr(e); }
  }
  if (alive() && M.page === 'new') render();
}

/** Open the «Nuovo progetto» dialog for creating a new project. */
function openNewProjectDialog() {
  NP.openNewProjectDialog({
    spaceId: null,  // personal context
    onDone: (result) => {
      if (result && result.session_id) {
        openInChat(result.session_id);
      } else if (result) {
        refresh();
      }
    },
    toast: cfg.toast,
    t,
    escHtml,
    assist: cfg.assist,
  });
}

const formProject = f => (f.mode === 'new' ? null : f.projects.find(x => x.path === f.project) || null);

function formValid(f) {
  // no task needed: an empty session opens ready, the first message is written in it (SPEC §28.5)
  if (f.creating) return false;
  if (!C.modeReady(f, formProject(f))) return false;
  if (f.mode === 'new') return C.validSlug(f.slug);
  const p = formProject(f);
  return !!p && (f.mode !== 'worktree' || p.git);
}

/** Code mode picker + warnings + OpenSpec consent / note (§25.16). */
function codeModeHtml(f) {
  const sel = formProject(f);
  let html = `<fieldset class="code-fs code-modes"><legend>${escHtml(t('tab.chat.code.codemode.label'))}</legend>`
    + C.CODE_MODES.map(m => {
      const ok = C.modeAvailable(m, f.mode);
      const help = ok ? t(CODE_MODE_HELP[m]) : t('tab.chat.code.codemode.needs_git');
      return radio('codemode', m, f.codeMode === m, t(CODE_MODE_TITLE[m]), help, ok ? '' : 'disabled')
        .replace('class="code-choice', `class="code-choice code-choice--${m}${ok ? '' : ' code-choice--off'}`);
    }).join('');
  // Plan mode: show checkbox for plan_tasks, show OpenSpec consent/note
  if (f.codeMode === 'plan') {
    html += `<label class="code-consent"><input type="checkbox" name="plan_tasks"${f.planTasks ? ' checked' : ''}>
      <span>${escHtml(t('tab.chat.code.mode.plan_tasks'))}</span></label>`;
    if (C.openspecConsentNeeded(f.codeMode, f.mode, sel)) {
      html += `<label class="code-consent"><input type="checkbox" name="openspec_init"${f.openspecInit ? ' checked' : ''}>
        <span>${escHtml(t('tab.chat.code.mode.openspec_consent'))}</span></label>`;
    }
    const note = C.openspecNote(f.codeMode, f.mode, sel);
    if (note) html += `<p class="code-muted">${escHtml(t('tab.chat.code.mode.openspec_note', { n: note.specs }))}</p>`;
  }
  // Semi-auto and full-auto: show warning
  if (C.AUTO_MODES.has(f.codeMode)) {
    html += `<p class="code-callout code-callout--warn" role="note">${escHtml(t('tab.chat.code.mode.auto_warning'))}</p>`;
    if (f.codeMode === 'full_auto') {
      html += `<p class="code-callout code-callout--warn" role="note">${escHtml(t('tab.chat.code.mode.full_auto_text'))}</p>`;
    }
  }
  return html + '</fieldset>';
}

/** The confirm step semi_auto/full_auto need before the session is created. */
function modeConfirmDialogHtml(mode) {
  const isFullAuto = mode === 'full_auto';
  const titleKey = isFullAuto ? 'tab.chat.code.mode.full_auto_confirm_title' : 'tab.chat.code.mode.semi_auto_confirm_title';
  const descKey = isFullAuto ? 'tab.chat.code.mode.full_auto_warning' : 'tab.chat.code.mode.semi_auto_warning';
  const bodyKey = isFullAuto ? 'tab.chat.code.mode.full_auto_confirm_body' : 'tab.chat.code.mode.semi_auto_confirm_body';
  return `<div class="code-dialog-back"><div class="code-dialog" role="alertdialog" aria-modal="true" aria-labelledby="code-mode-confirm-title" aria-describedby="code-mode-confirm-desc">
    <h3 id="code-mode-confirm-title">${escHtml(t(titleKey))}</h3>
    <p id="code-mode-confirm-desc">${escHtml(t(descKey))}</p>
    <p class="code-muted">${escHtml(t(bodyKey))}</p>
    <div class="code-finish-row"><button type="button" class="btn" data-code-act="mode-confirm-cancel">${escHtml(t('common.cancel'))}</button>
      <button type="button" class="btn btn--primary code-btn-warn" data-code-act="mode-confirm-ok">${escHtml(t('tab.chat.code.mode.confirm_ok'))}</button></div>
  </div></div>`;
}

function radio(name, value, checked, title, detail, extra = '') {
  return `<label class="code-choice${checked ? ' on' : ''}"><input type="radio" name="${escHtml(name)}" value="${escHtml(value)}"`
    + (checked ? ' checked' : '') + (extra ? ' ' + extra : '') + `>
    <span><strong>${escHtml(title)}</strong>${detail ? `<small>${escHtml(detail)}</small>` : ''}</span></label>`;
}

/** The reasoning selector's <option>s of a choice ('' = the choice has no reasoning). */
function reasoningOptionsHtml(choice, option) {
  if (!choice || !choice.caps) return '';
  const cur = C.reasoningOf(choice, option);
  return choice.caps.options.map(o => `<option value="${escHtml(o)}"${o === cur ? ' selected' : ''}>${escHtml(C.reasoningText(o, t, choice.caps.details))}</option>`).join('');
}

/** New session (SPEC §125): one model select («none» first for the planner) + the reasoning select. */
function modelFieldHtml(name, legend, choices, value, reasoning, none, detail, help = '') {
  const cur = choices.find(m => m.id === value) || null;
  // SPEC §197: the model's own name and a coloured tag of where it runs (the same menu as the chat's)
  const menu = menuHtml({
    attr: 'form:' + name, current: value || '', label: legend, down: true, t, escHtml,
    options: (none !== null ? [{ key: '', label: none, location: null, available: true }] : [])
      .concat(choices.map(m => ({ key: m.id, label: m.label, location: m.location, available: m.available, price: priceLine(m, lang(), t) }))),
  });
  const reasonHtml = reasoningOptionsHtml(cur, reasoning);
  const more = [detail(cur), help].filter(Boolean).join(' · ');
  return `<fieldset class="code-fs"><legend>${escHtml(legend)}</legend><div class="code-modelpick">`
    + menu
    + (reasonHtml ? `<select name="${escHtml(name)}_reasoning" class="chat-model-pick chat-reason-pick" aria-label="${escHtml(
      t('tab.chat.reason_select.label'))}">${reasonHtml}</select>` : '')
    + '</div>'
    + (more ? `<small class="code-muted">${escHtml(more)}</small>` : '') + '</fieldset>';
}

function renderNew() {
  const f = M.form;
  const head = cfg.pageHead(t('tab.chat.code.new'),
    `<button type="button" class="btn chat-page-btn" data-code-act="home">${escHtml(t('common.cancel'))}</button>`);
  if (f.loading) { host.innerHTML = head + `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`; return; }
  // a work space: a project's repository in a worktree, nothing else (SPEC §55.2)
  const modes = inWork() ? [['worktree', 'tab.chat.code.mode.worktree', 'tab.chat.code.mode.worktree_help']]
    : [['worktree', 'tab.chat.code.mode.worktree', 'tab.chat.code.mode.worktree_help'],
      ['new', 'tab.chat.code.mode.new', 'tab.chat.code.mode.new_help'],
      ['direct', 'tab.chat.code.mode.direct', 'tab.chat.code.mode.direct_help']];
  const sel = f.projects.find(x => x.path === f.project);
  const projects = f.mode === 'new'
    ? `<label class="code-field"><span>${escHtml(t('tab.chat.code.slug'))}</span>
        <input type="text" name="slug" value="${escHtml(f.slug)}" maxlength="63" class="code-mono" autocomplete="off">
        <small>${escHtml(t('tab.chat.code.slug_help'))}</small></label>`
    : `<fieldset class="code-fs"><legend>${escHtml(t('tab.chat.code.project'))}</legend>`
      + (f.projects.length ? f.projects.map(p => radio('project', p.path, p.path === f.project,
        p.project && p.project.name ? `${p.project.name} · ${p.path}` : p.path,
        !p.git ? t('tab.chat.code.project_folder')
          : p.dirty ? t('tab.chat.code.project_dirty', { branch: p.branch || '?' }) : t('tab.chat.code.project_git', { branch: p.branch || '?' }))
        + forksBoxHtml(p))
        .join('') : `<p class="code-muted">${escHtml(t(inWork() ? 'tab.chat.code.work_no_projects' : 'tab.chat.code.no_projects'))}</p>`)
      + (f.mode === 'worktree' && sel && !sel.git ? `<p class="code-err">${escHtml(t('tab.chat.code.mode.needs_git'))}</p>` : '')
      + (f.base && f.mode === 'worktree' ? `<p class="code-muted">${escHtml(t('tab.chat.code.forks.base', { branch: f.base }))}</p>` : '')
      + '</fieldset>';
  // SPEC §125: the chat's compact picker — «label · tag» per base model, then its reasoning selector
  const execs = C.codeModelChoices(f.models, 'executor');
  const plans = C.codeModelChoices(f.models, 'planner');
  const detail = m => {
    if (!m) return '';
    const c = m.paid ? costPerMtok(m.cost, lang()) : null;
    return [c ? t('tab.chat.code.cost_mtok', c) : '',
      m.available === false ? t('tab.chat.code.unavailable', { why: m.reason || '' }) : ''].filter(Boolean).join(' · ');
  };
  const valid = formValid(f);
  const notes = [f.executor, f.planner].filter(Boolean).map(id => f.models.find(m => m.id === id && m.paid)).filter(Boolean)
    .map(m => `<p class="code-warn">${escHtml(m.cost_note || t('tab.chat.code.paid_note'))}</p>`).join('');
  host.innerHTML = head + `<form class="code-form" data-code-form="new">`
    + (f.error ? `<p class="code-err">${escHtml(f.error)}</p>` : '')
    + (f.artifact ? `<p class="code-callout" role="note">${escHtml(t('tab.chat.code.artifact_sent', { title: f.artifact.title || f.artifact.id }))}`
      + (f.pickProject ? ' ' + escHtml(t('tab.chat.code.artifact_pick_project')) : '') + '</p>' : '')
    + codeModeHtml(f)
    + `<fieldset class="code-fs"><legend>${escHtml(t('tab.chat.code.workspace.label'))}</legend>`
    + modes.map(([v, k, h]) => radio('workspace', v, f.mode === v, t(k), t(h))).join('') + '</fieldset>'
    + projects
    + (inWork() ? `<fieldset class="code-fs"><legend>${escHtml(t('tab.chat.space.visibility'))}</legend>`
      + radio('visibility', 'project', f.visibility !== 'private', t('tab.chat.space.vis_project'), t('tab.chat.code.vis_project_help'))
      + radio('visibility', 'private', f.visibility === 'private', t('tab.chat.space.vis_private'), t('tab.chat.code.vis_private_help'))
      + '</fieldset>' : '')
    + modelFieldHtml('executor', t('tab.chat.code.model'), execs, f.executor, f.execReasoning, null, detail)
    + modelFieldHtml('planner', t('tab.chat.code.planner'), plans, f.planner, f.planReasoning, t('tab.chat.code.planner_none'), detail,
      f.planner ? '' : t('tab.chat.code.planner_none_help'))
    + notes
    + `<label class="code-field"><span>${escHtml(t('tab.chat.code.first_message'))}</span>
        <textarea name="task" rows="3" placeholder="${escHtml(t('tab.chat.code.task_hint'))}">${escHtml(f.task)}</textarea>
        <small>${escHtml(t('tab.chat.code.first_message_help'))}</small></label>
      <label class="code-field"><span>${escHtml(t('tab.chat.code.check_cmd'))}</span>
        <input type="text" name="check" value="${escHtml(f.check)}" class="code-mono" autocomplete="off" placeholder="pytest -q">
        <small>${escHtml(t('tab.chat.code.check_cmd_help'))}</small></label>
      <div class="code-actions"><button class="btn btn--primary" type="submit"${valid ? '' : ' disabled'}>${escHtml(
        t(f.creating ? 'tab.chat.loading' : C.AUTO_MODES.has(f.codeMode) ? 'tab.chat.code.mode.start_auto'
          : f.mode === 'direct' ? 'tab.chat.code.start_direct'
            : f.task.trim() ? 'tab.chat.code.start' : 'tab.chat.code.open_session'))}</button></div>
    </form>` + (f.confirmMode ? modeConfirmDialogHtml(f.codeMode) : '');
  if (f.confirmMode) host.querySelector('[data-code-act="mode-confirm-cancel"]')?.focus();
}

// ── local forks of a project (SPEC §86) ─────────────────────────────────────
/** Under a main project of the picker: «N fork attivi», tap to see them. */
function forksBoxHtml(p) {
  if (!p.forks) return '';
  const st = M.forks[p.path] || {};
  let bodyHtml = '';
  if (st.open) {
    bodyHtml = st.loading ? `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`
      : st.error ? `<p class="code-err">${escHtml(st.error)}</p>`
        : F.listHtml(st.data, { t, escHtml, attr: 'data-code-act', project: p.path, canClean: !st.busy });
    if (st.result) bodyHtml += `<p class="code-muted" role="status">${escHtml(st.result)}</p>`;
  }
  return `<div class="fork-box"><button type="button" class="code-chip fork-chip" data-code-act="forks" data-project="${escHtml(p.path)}"
    aria-expanded="${st.open ? 'true' : 'false'}">${escHtml(t('tab.chat.code.forks.chip', { count: p.forks }))}</button>${bodyHtml}</div>`;
}

async function loadForks(path, fresh = false) {
  const st = M.forks[path] || (M.forks[path] = {});
  st.loading = !st.data; st.error = '';
  if (alive() && M.page === 'new') render();
  try {
    st.data = await cfg.assist(`/v1/code/forks?project=${encodeURIComponent(path)}${fresh ? '&fresh=true' : ''}`);
  } catch (e) { st.error = codeErr(e); }
  st.loading = false;
  if (alive() && M.page === 'new') render();
}

function toggleForks(path) {
  const st = M.forks[path] || (M.forks[path] = {});
  st.open = !st.open; st.result = '';
  if (st.open && !st.data) loadForks(path); else render();
}

async function cleanForks(path, fork) {
  const st = M.forks[path];
  if (!st || st.busy) return;
  const n = fork ? 1 : F.counts(st.data && st.data.forks).cleanable;
  if (!n || !window.confirm(F.confirmText(t, n))) return;
  st.busy = true; st.result = ''; render();
  try {
    const r = F.result(await cfg.assist('/v1/code/forks/cleanup', { body: F.cleanBody(path, fork ? [fork] : []) }));
    st.result = t('tab.chat.code.forks.done', r);
  } catch (e) { st.result = codeErr(e); }
  st.busy = false;
  await loadForks(path, true);
}

async function create(confirmed = false) {
  const f = M.form;
  if (!f || !formValid(f)) return;
  // Auto modes: a confirm step first; `confirmed` is sent only after it
  if (C.AUTO_MODES.has(f.codeMode) && !confirmed) { f.confirmMode = true; render(); return; }
  f.confirmMode = false;
  f.creating = true; f.error = ''; render();
  const ex = C.codeModelChoices(f.models, 'executor').find(m => m.id === f.executor);
  const pl = f.planner ? C.codeModelChoices(f.models, 'planner').find(m => m.id === f.planner) : null;
  const body = { mode: f.mode, task: f.task.trim(), model: f.executor || undefined, planner_model: f.planner || undefined,
    // SPEC §125: an option of that model's reasoning selector (omitted for a model without one)
    reasoning: C.reasoningOf(ex, f.execReasoning) || undefined, planner_reasoning: C.reasoningOf(pl, f.planReasoning) || undefined,
    check: f.check.trim() || undefined, ...C.modeFields(f, formProject(f), confirmed) };
  if (f.mode === 'new') body.slug = f.slug; else body.path = f.project;
  if (f.base && f.mode === 'worktree') body.base = f.base;
  if (f.artifact && A.artifactId(f.artifact.id)) body.artifact_id = f.artifact.id;   // SPEC §147
  if (inWork()) {
    // the project of the folder (SPEC §55.2) and who sees the session
    const p = formProject(f);
    if (p && p.project_id) body.project_id = p.project_id;
    body.visibility = f.visibility === 'private' ? 'private' : 'project';
  }
  try {
    const s = await cfg.assist('/v1/code/sessions', { body });
    M.form = null;
    M.sessions = [s].concat(M.sessions.filter(x => x.id !== s.id));
    openInChat(s.id, s);
    // Full-auto starts in Semi-auto until the phone approval (SPEC §25.22)
    if (s.full_auto && s.full_auto.status === 'approval_pending') cfg.toast(t('tab.chat.code.mode.full_auto_pending'));
    else if (s.full_auto && s.full_auto.status === 'unavailable') {
      cfg.toast(t('tab.chat.code.mode.full_auto_unavailable', { reason: String(s.full_auto.reason || '') }));
    }
  } catch (e) {
    if (M.form) { M.form.creating = false; M.form.error = codeErr(e); }
    render();
  }
}

// ── one session ─────────────────────────────────────────────────────────────
/** Opens a session (from the list, right after creating it, or a link). */
export async function openSession(id, known) {
  stopIo();
  M.page = 'session';
  M.open = { session: known || M.sessions.find(s => s.id === id) || { id }, live: C.newLive(), loading: true, connected: false,
    tab: 'activity', diff: null, approvals: {}, caps: null, busy: '', checking: false, prPending: false, finishKey: '', termOpen: false,
    side: '', sideUser: false, codeModeMenu: false, plan: null, reviseOpen: false, reviseText: '', ctxOpen: false };
  render();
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
  embed = { onChange: hooks.onChange, onLeave: hooks.onLeave, gone: false, sid: id };
  host = el;
  bindHost(el, true);
  openSession(id);
}

/** The chat moved to another conversation: stop following (the session goes on on the server). */
export function detach() {
  if (!embed) return;
  stopIo();
  embed = null; host = null;
  M.page = 'home'; M.open = null;
}

/** The session the chat's view follows; null = none. */
export const attachedTo = () => (embed ? embed.sid : null);

let repaintQueued = false;
function repaint() {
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
  if (!o) return { loading: true, canSend: false, closedKey: 'tab.chat.code.chat.loading' };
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
function embedTabsHtml(o) {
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

const isOpen = id => M.page === 'session' && M.open && M.open.session.id === id;

/** Follows the SSE stream from the last seq seen; reconnects with a back-off. */
function listen(id, backoff = 1000) {
  if (stream) stream.abort();
  const ctl = new AbortController();
  stream = ctl;
  (async () => {
    let ok = false;
    try {
      const res = await fetch(`${cfg.base}/v1/code/sessions/${encodeURIComponent(id)}/events?after=${M.open.live.seq}`, {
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
    stream = null;
    const next = ok ? 1000 : Math.min(backoff * 2, 15000);
    later(() => { if (isOpen(id) && !stream) listen(id, next); }, ok ? 500 : backoff);
  })();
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
  if (ev.type === 'approval_pending' || ev.type === 'approval_resolved') refreshApprovals(id);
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

async function refreshSession(id) {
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

async function refreshApprovals(id, attempt = 0) {
  if (!isOpen(id)) return;
  const o = M.open;
  const keys = C.pendingKeys(o.session, o.live, o.prPending && o.finishKey);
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
  for (const k of keys) out[k] = C.approvalView(map[k], null, Date.now());
  if (!isOpen(id)) return;
  o.approvals = out;
  renderActivity();
  if (Object.values(out).some(v => v.state === 'preparing') && attempt < 12) later(() => refreshApprovals(id, attempt + 1), attempt < 4 ? 500 : 1500);
  else if (o.prPending) later(async () => { await refreshSession(id); refreshApprovals(id, 0); }, 5000);
}

function renderSession() {
  if (embed) { renderHeadline(); renderCodeModeChip(); renderLive(); renderTerminal(); repaint(); return; }
  const o = M.open;
  const s = o.session;
  const wide = host.clientWidth >= 1100;
  const draft = host.querySelector('.code-composer textarea')?.value || '';
  const planned = hasPlanTab(o);
  if (!planned && o.tab === 'plan') o.tab = 'activity';
  // wide: the right column shows the plan of a Plan/Task session unless the person picked «Modifiche»
  if (!o.sideUser) o.side = planned ? 'plan' : 'changes';
  else if (!planned && o.side === 'plan') o.side = 'changes';
  const tabBtn = (k, label) => `<button type="button" role="tab" data-code-tab="${escHtml(k)}">${escHtml(t(label))}</button>`;
  // SPEC §147: «File», the session's workspace read-only, next to «Modifiche»
  const tabs = wide
    ? '<div class="code-tabs code-tabs--side" role="tablist">' + (planned ? tabBtn('plan', 'tab.chat.code.tab.plan') : '')
      + tabBtn('changes', 'tab.chat.code.tab.changes') + tabBtn('files', 'tab.chat.code.tab.files') + '</div>'
    : '<div class="code-tabs" role="tablist">' + tabBtn('activity', 'tab.chat.code.tab.activity')
      + (planned ? tabBtn('plan', 'tab.chat.code.tab.plan') : '') + tabBtn('changes', 'tab.chat.code.tab.changes')
      + tabBtn('files', 'tab.chat.code.tab.files') + '</div>';
  host.innerHTML = cfg.pageHead(s.title || s.path || t('tab.chat.nav.code'),
    `<button type="button" class="btn chat-page-btn" data-code-act="home">${escHtml(t('tab.chat.code.all_sessions'))}</button>`
    // SPEC §85: the session of a ticket leads back to it
    + (s.space_id && s.ticket_id ? `<button type="button" class="btn chat-page-btn" data-code-act="ticket">${escHtml(t('tab.chat.code.ticket'))}</button>` : '')
    + (s.space_id && s.can_manage ? `<button type="button" class="btn chat-page-btn" data-code-act="visibility">${escHtml(
      t(s.visibility === 'private' ? 'tab.chat.space.make_shared' : 'tab.chat.space.make_private'))}</button>` : '')
    + (!s.space_id || s.can_manage ? `<button type="button" class="btn chat-page-btn" data-code-act="delete">${escHtml(t('tab.chat.code.delete'))}</button>` : ''))
    + (s.space_id ? '<p class="code-muted">' + workChips(s) + '</p>' : '')
    + '<div class="code-headline"></div>'
    + tabs
    // `data-pane`, never `data-tab`: app.js turns a click inside any [data-tab] into a page switch
    + `<div class="code-sess${wide ? ' code-sess--wide' : ''}" data-pane="${escHtml(o.tab)}" data-side="${escHtml(o.side)}">
        <div class="code-pane code-pane--activity"><div class="code-log" role="log" aria-live="polite"></div>
          <div class="code-live" hidden></div>
          <div class="code-term"></div>
          <p class="code-callout code-ready" role="status" hidden></p>
          <p class="code-callout code-callout--warn code-paused" role="status" hidden></p>
          <div class="code-modechip-menu-host"></div>
          <form class="code-composer" data-code-form="message" autocomplete="off">
            <button type="button" class="code-modechip" data-code-act="codemode-menu" aria-haspopup="menu" aria-expanded="false"></button>
            <textarea name="text" rows="1" aria-label="${escHtml(t('tab.chat.code.message_hint'))}"></textarea>
            <button type="button" class="btn" data-code-act="resume" hidden>${escHtml(t('tab.chat.code.resume'))}</button>
            <button type="button" class="btn code-stop" data-code-act="abort" hidden>${escHtml(t('tab.chat.code.stop'))}</button>
            <button type="submit" class="btn btn--primary">${escHtml(t('tab.chat.send'))}</button>
          </form></div>
        <div class="code-pane code-pane--changes"></div><div class="code-pane code-pane--plan"></div>
        <div class="code-pane code-pane--files"></div></div>`;
  const ta = host.querySelector('.code-composer textarea');
  if (ta && draft) ta.value = draft;
  if (wide && !o.diff && o.side === 'changes') loadDiff();
  renderHeadline(); renderCodeModeChip(); renderActivity(); renderComposerState(); renderChanges(); renderPlan(); renderLive();
  if ((wide ? o.side : o.tab) === 'files') renderFiles();
}

/** «File»: the session's workspace, read-only (SPEC §147); mounted when shown. */
function renderFiles() {
  if (!alive() || !M.open) return;
  const el = host.querySelector('.code-pane--files');
  if (!el) return;
  const s = M.open.session;
  mountCodeFiles(el, filesSource({ session: s.id, space: s.space_id }), { rootName: s.path || s.title || '' });
}

// ── code mode chip in the composer (§25.16) ─────────────────────────────────

function renderCodeModeChip() {
  if (!alive() || !M.open) return;
  const o = M.open;
  const chip = host.querySelector('.code-modechip');
  const menu = host.querySelector('.code-modechip-menu-host');
  if (!chip || !menu) return;
  const cm = C.codeModeOf(o.session, o.live);
  const label = t(CODE_MODE_TITLE[cm] || 'tab.chat.code.mode.classic');
  chip.className = `code-modechip code-modechip--${cm}`;
  chip.title = t('tab.chat.code.modechip.hint');
  chip.setAttribute('aria-expanded', String(!!o.codeModeMenu));
  chip.setAttribute('aria-label', `${t('tab.chat.code.modechip.label')}: ${label}`);
  chip.textContent = label;
  if (!o.codeModeMenu) { menu.innerHTML = ''; return; }
  const options = C.codeModeOptions(o.session);
  menu.innerHTML = `<div class="code-modemenu" role="menu" aria-label="${escHtml(t('tab.chat.code.modechip.label'))}">`
    + options.map(m => `<button type="button" role="menuitemradio" aria-checked="${String(m === cm)}" class="code-modemenu-item" data-code-act="codemode-set" data-codemode="${escHtml(m)}">`
      + `<strong>${escHtml(t(CODE_MODE_TITLE[m]))}</strong><small>${escHtml(t(CODE_MODE_HELP[m]))}</small></button>`).join('')
    + '</div>';
}

// ── model + reasoning chips in the composer (SPEC §125) ──────────────────────

/** The model choices of the in-session chips (once per space; the new-session form refreshes them). */
async function loadCodeModels(id) {
  if (M.codeModels) { renderModelChips(); return; }
  try { M.codeModels = await cfg.assist('/v1/code/models'); } catch { return; /* no chips: the header still says the model */ }
  if (isOpen(id)) renderModelChips();
}

/**
 * Next to the composer's chips: «Qwen 3.8 27B · Server» and «Ragiona · Alto»,
 * enabled only between prompts. Embedded, the chat's composer is redrawn on
 * every render: the chips are put back after its permission chip each time.
 */
function renderModelChips() {
  if (!alive() || !M.open || !host) return;
  const o = M.open;
  const anchor = embed ? host.querySelector('.chat-composer .code-permchip') : host.querySelector('.code-composer .code-modechip');
  host.querySelectorAll('.code-modelchips').forEach(x => x.remove());
  const choices = C.codeModelChoices(M.codeModels, 'executor');
  const cur = C.sessionChoice(o.session, M.codeModels);
  if (!anchor || !choices.length || !cur || o.loading) return;
  let list = choices;
  if (!list.some(m => m.id === cur.model)) {
    // a model no longer offered (or not of this role): shown, not pickable
    const info = o.session.model_info || {};
    list = [{ id: cur.model, label: info.label || cur.model, location: modelLocation(info.cloud === true, info.paid === true), available: false, caps: null }].concat(list);
  }
  const ch = list.find(m => m.id === cur.model);
  const off = !C.canChangeModel(o.session, o.live) || !!o.busy;
  const title = off ? t('tab.chat.code.model_idle_only') : t('tab.chat.models.label');
  const reasonHtml = reasoningOptionsHtml(ch, cur.reasoning);
  const thinking = C.reasoningOf(ch, cur.reasoning) !== 'off';
  const span = document.createElement('span');
  span.className = 'code-modelchips';
  // SPEC §197: the model's own name and a coloured tag of where it runs, not a yellow «paid» select
  span.innerHTML = menuHtml({
    attr: 'code-model', current: cur.model, disabled: off, label: t('tab.chat.models.label'), title, t, escHtml,
    options: list.map(m => ({ key: m.id, label: m.label, location: m.location, available: m.available,
      price: priceLine(m, lang(), t) })),
  })
    + (reasonHtml ? `<select class="chat-model-pick chat-reason-pick${thinking ? ' chat-reason-pick--on' : ''}" data-code-reason-pick
      aria-label="${escHtml(t('tab.chat.reason_select.label'))}" title="${escHtml(title)}"${off ? ' disabled' : ''}>${reasonHtml}</select>` : '');
  span.insertAdjacentHTML('beforeend', advisorPickHtml(o, choices));
  anchor.insertAdjacentElement('afterend', span);
}

/**
 * SPEC §193: the advisor — a stronger API model the agent can consult for a second opinion (Pi's advisor tool),
 * switched on and off by the person, any time, for this session; it applies from the next message. Offered only
 * with an API model of the person's own to pick.
 */
function advisorPickHtml(o, choices) {
  const apis = (choices || []).filter(m => m.paid && m.available);
  if (!apis.length) return '';
  const adv = o.session.advisor || {};
  const cur = adv.enabled ? adv.model : '';
  const closed = ['finished', 'discarded'].includes(o.session.status);
  return menuHtml({
    attr: 'code-advisor', current: cur || '', disabled: closed, label: t('tab.chat.code.advisor.label'),
    title: t('tab.chat.code.advisor.hint'), t, escHtml,
    options: [{ key: '', label: t('tab.chat.code.advisor.off'), location: null, available: true }]
      .concat(apis.map(m => ({ key: m.id, label: m.label, button: `${t('tab.chat.code.advisor.label')}: ${m.label}`,
        location: m.location, available: true }))),
  });
}

/** A pick of the advisor: `POST …/advisor` (an API model is confirmed first; it applies from the next message). */
function changeAdvisor(el) {
  const o = M.open;
  if (!o) return;
  const model = el.value;
  const ch = C.codeModelChoices(M.codeModels, 'executor').find(m => m.id === model);
  if (model && ch) {
    const c = costPerMtok(ch.cost, lang());
    const msg = [t('tab.chat.code.advisor.confirm', { model: ch.label }), ch.costNote || t('tab.chat.code.paid_note'),
      c ? t('tab.chat.code.cost_mtok', c) : ''].filter(Boolean).join('\n\n');
    if (!window.confirm(msg)) { renderModelChips(); return; }
  }
  act('advisor', async id => {
    let r;
    try {
      r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/advisor`,
        { body: model ? { enabled: true, model } : { enabled: false } });
    } finally { if (isOpen(id)) renderModelChips(); }
    if (!isOpen(id) || !r || typeof r !== 'object') return;
    M.open.session = { ...M.open.session, advisor: r, ...(r.enabled ? { paid: true } : {}) };
    M.sessions = M.sessions.map(x => (x.id === id ? M.open.session : x));
    renderModelChips(); renderHeadline();
    cfg.toast(t(r.enabled ? 'tab.chat.code.advisor.on_next' : 'tab.chat.code.advisor.off_next'));
  });
}

/** A pick in the chips: `POST …/model` between prompts (a paid model is confirmed first). */
function changeModel(el) {
  const o = M.open;
  const cur = C.sessionChoice(o.session, M.codeModels);
  const choices = C.codeModelChoices(M.codeModels, 'executor');
  if (!cur || !C.canChangeModel(o.session, o.live) || o.busy) { renderModelChips(); return; }
  const isModel = el.dataset.codeModelPick !== undefined;
  const model = isModel ? el.value : cur.model;
  const ch = choices.find(m => m.id === model);
  const reasoning = isModel ? C.startOption(ch) : C.reasoningOf(ch, el.value);
  const body = C.modelChangeBody(cur, model, reasoning);
  if (!body) return;
  if (body.model && ch && ch.paid) {
    const c = costPerMtok(ch.cost, lang());
    const msg = [t('tab.chat.code.model_paid_confirm', { model: ch.label }), ch.costNote || t('tab.chat.code.paid_note'),
      c ? t('tab.chat.code.cost_mtok', c) : ''].filter(Boolean).join('\n\n');
    if (!window.confirm(msg)) { renderModelChips(); return; }
  }
  act('model', async id => {
    let r;
    try {
      r = await cfg.assist(C.modelChangePath(id), { body });
    } catch (e) {
      // 409 while the session works: say it in this action's words; the chips go back to the session's model
      if (e && e.code === 'session.busy') { cfg.toast(t('tab.chat.code.err.model_busy')); return; }
      throw e;
    } finally { if (isOpen(id)) renderModelChips(); }
    if (!isOpen(id) || !r || typeof r !== 'object') return;
    const { changed, ...s } = r;
    if (s.id === id) {
      M.open.session = { ...M.open.session, ...s };
      M.sessions = M.sessions.map(x => (x.id === id ? M.open.session : x));
    }
    renderHeadline(); renderModelChips(); repaint();
  });
}

/** The person switches the code mode; it applies from the agent's next action. */
function switchCodeMode(target) {
  const o = M.open;
  if (!o) return;
  const from = C.codeModeOf(o.session, o.live);
  o.codeModeMenu = false; renderCodeModeChip();
  if (target === from) return;
  let confirmed = false;
  if (C.modeNeedsConfirm(from, target)) {
    const msg = t(`tab.chat.code.mode.switch_confirm.${target}`);
    if (!window.confirm(msg)) return;
    confirmed = true;
  }
  const body = C.modeSwitchBody(target, { confirmed });
  if (!body) return;
  act('codemode', async id => {
    const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/mode`, { body });
    if (!isOpen(id)) return;
    const cm = (r && r.code_mode) || target;
    if (r && r.full_auto && r.full_auto.status === 'approval_pending') {
      cfg.toast(t('tab.chat.code.mode.full_auto_pending'));
    }
    M.open.live = { ...M.open.live, codeMode: cm };
    M.open.session = { ...M.open.session, code_mode: cm,
      ...(r && Array.isArray(r.code_modes) ? { code_modes: r.code_modes } : {}),
      ...(r && r.session_mode ? { session_mode: r.session_mode } : {}) };
    renderCodeModeChip(); renderHeadline();
  });
}

/** The session has (or will have) a plan: plan mode, or a plan object. */
const hasPlanTab = o => C.codeModeOf(o.session, o.live) === 'plan' || !!C.planOf(o.session, o.live);

function renderHeadline() {
  if (!alive() || !M.open) return;
  const el = host.querySelector('.code-headline');
  if (!el) return;
  const o = M.open;
  const s = o.session;
  const st = C.effectiveStatus(s, o.live);
  const meta = [s.path, s.branch, C.sessionModelText(s, 'executor', t)].filter(Boolean).join(' · ');
  const q = C.queueView(s, o.live);
  const b = C.isActive(s, o.live) ? C.budgetView(s, o.live) : null;
  const cost = C.costText(s, lang());
  const ctx = C.contextParts(o.live.context || s.memory).map(x => t(x.key, x.params));
  const sm = C.codeModeOf(s, o.live);
  const plan = C.planOf(s, o.live);
  const av = C.AUTO_MODES.has(sm) ? C.autoView(s, o.live) : null;
  const pr = C.prChip(s);
  el.innerHTML = statusChip(st) + modeChip(sm, false)
    + (plan && plan.state ? planChip(plan.state) : '')
    + prChipHtml(pr)
    // SPEC §97: «Mergia» (a phone approval follows) and «+1 h», next to the PR / the Auto caps
    + (C.canMerge(s) ? `<button type="button" class="code-modebtn" data-code-act="merge">${escHtml(t('tab.chat.code.merge'))}</button>` : '')
    + (C.canExtend(s, o.live) && !C.CLOSED.has(st) ? `<button type="button" class="code-modebtn" data-code-act="extend" title="${escHtml(
      t('tab.chat.code.extend_hint'))}">${escHtml(t('tab.chat.code.extend'))}</button>` : '')
    + (av ? `<span class="${escHtml(av.pct >= 90 ? 'code-autocaps code-autocaps--over' : 'code-autocaps')}" title="${escHtml(t('tab.chat.code.auto.caps_hint'))}">${escHtml(
      t('tab.chat.code.auto.caps', { calls: av.calls, max_calls: av.maxCalls, min: av.min, max_min: av.maxMin,
        failures: av.failures, max_failures: av.maxFailures }))}`
      + (av.approved ? ` · ${escHtml(t('tab.chat.code.auto.approved', { n: av.approved }))}` : '') + '</span>' : '')
    + (s.paid ? paidChip() : '') + `<span class="code-mono code-muted">${escHtml(meta)}</span>`
    + (q ? `<span class="code-muted">${escHtml(queueText(q))}</span>` : '')
    + (C.isActive(s, o.live) && !o.connected && !o.loading ? `<span class="code-warn">${escHtml(t('tab.chat.code.reconnecting'))}</span>` : '')
    + (ctx.length ? `<span class="code-chip code-chip--idle" title="${escHtml(t('tab.chat.code.context.hint'))}">${escHtml(t('tab.chat.code.context.label', { what: ctx.join(' · ') }))}</span>` : '')
    + (cost ? `<span class="code-muted code-cost" title="${escHtml(t('tab.chat.code.cost_hint'))}">${escHtml(cost)}</span>` : '')
    + (b ? `<span class="code-budget" title="${escHtml(t('tab.chat.code.budget_hint'))}"><span class="code-bar${escHtml(b.pct >= 90 ? ' code-bar--over' : '')}" role="meter" aria-valuemin="0" aria-valuemax="100"
        aria-valuenow="${escHtml(String(b.pct))}" aria-label="${escHtml(t('tab.chat.code.budget_hint'))}"><span style="width:${escHtml(String(b.pct))}%"></span></span>`
        + `<span class="code-muted code-usage">${escHtml(b.text)}</span></span>`
      : o.live.usage ? `<span class="code-muted code-usage">${escHtml(t('tab.chat.code.usage', { n: o.live.usage.llm_calls }))}</span>` : '')
    + ctxRingHtml(o, st)
    + (embed ? embedTabsHtml(o) : '');
  if (embed) return;
  const wideNow = !!host.querySelector('.code-sess--wide');
  host.querySelectorAll('[data-code-tab]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.codeTab === (wideNow ? o.side : o.tab))));
  const tabs = host.querySelector('[data-code-tab="changes"]');
  const n = Object.keys(o.live.files).length;
  if (tabs) tabs.textContent = n ? t('tab.chat.code.tab.changes_n', { n }) : t('tab.chat.code.tab.changes');
}

/** The context ring + its popover (SPEC: «Compatta ora» only between runs). */
function ctxRingHtml(o, st) {
  const v = Ring.ringView(C.contextUsage(o.session, o.live));
  if (!v) return '';
  const closed = C.CLOSED.has(st) || st === 'pending_approval' || st === 'error';
  const compacting = C.compacting(o.live) || o.busy === 'compact';
  const cost = o.session.cost;
  const spend = cost && cost.amount > 0 ? t('tab.chat.models.total', { amount: '≈ ' + fmtMoney(cost.amount, cost.currency, lang()) }) : '';
  const pop = o.ctxOpen ? Ring.popoverHtml(v, { escHtml, t, spend, compact: closed ? null : {
    act: { 'data-code-act': 'compact' }, busy: compacting, disabled: C.isActive(o.session, o.live) || !!o.busy } }) : '';
  return '<span class="code-ctx">' + (spend ? '<span class="code-ctx-cost">' + escHtml(spend) + '</span>' : '')
    + Ring.ringHtml(v, { escHtml, t, act: { 'data-code-act': 'ctx-ring' }, open: o.ctxOpen })
    + pop + '</span>';
}

/** «Revoca internet» (SPEC §138.2): the exfiltration guard is back at once. */
function revokeNet() {
  act('net', async id => {
    const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/net-access`, { body: { enable: false } });
    if (M.open && r && r.net_access) M.open.session = { ...M.open.session, net_access: r.net_access };
    if (M.open) M.open.live = { ...M.open.live, netAccess: null };
    cfg.toast(t('tab.chat.ctx.net_revoked'));
  }).then(() => { if (M.open) renderActivity(); });
}

function compactNow() {
  act('compact', async id => {
    renderHeadline();
    await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/compact`, { body: {} });
    cfg.toast(t('tab.chat.ctx.compact_started'));
    if (!stream) listen(id);
  }).then(() => { if (M.open) renderHeadline(); });
}

const OUTCOME_KEYS = {
  aborted: 'tab.chat.code.outcome.aborted', timeout: 'tab.chat.code.outcome.timeout', stall: 'tab.chat.code.outcome.stall',
  loop: 'tab.chat.code.outcome.loop', budget: 'tab.chat.code.outcome.budget', interrupted: 'tab.chat.code.outcome.interrupted',
  cap: 'tab.chat.code.outcome.cap', paused: 'tab.chat.code.outcome.paused',
};

function renderActivity() {
  if (!alive() || !M.open) return;
  if (embed) { repaint(); renderTerminal(); return; }
  const log = host.querySelector('.code-log');
  if (!log) return;
  const o = M.open;
  const stick = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  const active = C.isActive(o.session, o.live);
  let html = '';
  if (o.loading) html += `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`;
  else html += bannerHtml(o);
  if (!o.loading && !o.live.turns.length && o.session.status === 'pending_approval') {
    html += `<p class="code-muted">${escHtml(t('tab.chat.code.direct_waiting'))}</p>`;
  }
  o.live.turns.forEach((tn, i) => {
    html += '<div class="code-turn">';
    // SPEC §90.3: the person's message is a prompt line, not ERI Chat's bubble
    if (tn.user !== null) html += `<div class="code-user"><span class="code-prompt" aria-hidden="true">❯</span><span>${escHtml(tn.user)}</span></div>`;
    html += cfg.stepsHtml(tn.steps, `code-${o.session.id}-${i}`);
    if (tn.checkpoints && tn.checkpoints.length) {
      html += '<div class="code-checkpoints">' + tn.checkpoints.map(c => `<span class="code-chip code-chip--${escHtml(c.error ? 'bad' : 'idle')} code-mono"`
        + ` title="${escHtml(c.error || t('tab.chat.code.plan.checkpoint_hint'))}">${escHtml(t('tab.chat.code.plan.checkpoint', { what: C.checkpointText(c) }))}</span>`).join('') + '</div>';
    }
    if (tn.text.trim()) {
      // streaming: plain text; finished: the chat's Markdown renderer (it escapes)
      html += tn.outcome === null ? `<div class="code-text">${escHtml(tn.text)}</div>`
        : '<div class="chat-md">' + cfg.markdown(tn.text) + '</div>';
    }
    if (tn.outcome === null && i === o.live.turns.length - 1 && active && !tn.text.trim() && !o.live.activity) {
      html += `<div class="chat-step chat-step--running" role="status">${escHtml(t('tab.chat.steps.thinking'))}</div>`;
    }
    html += outcomeHtml(tn) + riskyHtml(tn);
    html += '</div>';
  });
  html += tailHtml(o);
  log.innerHTML = html;
  mountCodeSecrets(log, { assist: cfg.assist, t });     // design §13.2: the project-secret card, kept alive across repaints
  if (stick) log.scrollTop = log.scrollHeight;
  renderTerminal();
}

/** The risky actions a turn ran (SPEC §25.22): a collapsed «Azioni rischiose (N)». */
function riskyHtml(tn) {
  const sum = C.riskySummary(tn.risky);
  if (!sum) return '';
  const rows = sum.rows.map(([cat, ...rest]) => `<li>${escHtml([t(cat), ...rest].join(' — '))}</li>`).join('');
  return `<details class="code-summary code-risky"><summary>${escHtml(t('tab.chat.code.risky.label', { count: sum.count }))}`
    + '</summary><ul>' + rows + '</ul></details>';
}

/** How a turn ended, when it is worth a line (SPEC §25). */
function outcomeHtml(tn) {
  if (!C.outcomeShown(tn.outcome)) return '';
  const soft = ['loop', 'budget', 'aborted', 'interrupted', 'cap', 'paused'].includes(tn.outcome);
  const why = tn.errorCode && C.errorKey(tn.errorCode) ? t(C.errorKey(tn.errorCode)) : tn.error || '';
  return `<div class="code-outcome code-outcome--${soft ? 'warn' : 'bad'}">${escHtml(
    [t(OUTCOME_KEYS[tn.outcome] || 'tab.chat.code.outcome.error'), why].filter(Boolean).join(' — '))}</div>`;
}

/** After the turns: approvals, the queue, the session's error, resume, summary, check, the end. */
function tailHtml(o) {
  const active = C.isActive(o.session, o.live);
  let html = '';
  for (const k of C.pendingKeys(o.session, o.live, o.prPending && o.finishKey)) html += approvalHtml(k);
  for (const sc of o.live.secrets || []) html += `<div class="code-secret-slot" data-sid="${escHtml(o.session.id)}" data-rid="${escHtml(sc.request_id)}"`
    + ` data-name="${escHtml(sc.name)}" data-purpose="${escHtml(sc.purpose)}" data-project="${escHtml(sc.project)}"></div>`;
  const q = C.queueView(o.session, o.live);
  if (q && !o.live.activity) html += `<p class="code-muted">${escHtml(queueText(q))}</p>`;
  const last = o.live.turns[o.live.turns.length - 1];
  if (!active && o.session.error && o.session.error.code && !(last && (last.errorCode || last.error))) {
    html += `<div class="code-outcome code-outcome--bad">${escHtml(errorText(o.session.error))}</div>`;
  }
  if (C.canResume(o.session, o.live)) {
    html += `<p class="code-muted">${escHtml(t('tab.chat.code.resume_hint'))}</p>`;
    if (embed) html += `<button type="button" class="btn" data-code-act="resume"${o.busy ? ' disabled' : ''}>${escHtml(t('tab.chat.code.resume'))}</button>`;
  }
  if (C.isParked(o.session, o.live)) html += `<p class="code-muted code-parked">${escHtml(t('tab.chat.code.parked'))}</p>`;
  if (o.session.summary && !active) {
    html += `<details class="code-summary"><summary>${escHtml(t('tab.chat.code.summary'))}</summary><div class="chat-md">`
      + cfg.markdown(String(o.session.summary)) + '</div></details>';
  }
  if (o.live.check) html += checkHtml(o.live.check);
  if (o.live.finished) html += finishedHtml(o.live.finished, o.session.pr_url);
  return html;
}

// ── QuERI banner and the live activity line (SPEC §90) ─────────────────────

/** The welcome banner at the top of every session, like a CLI splash. */
function bannerHtml(o) {
  const f = C.bannerFacts(o.session, t, o.live);
  const line = (k, v, dot) => `<div class="code-banner-row"><span class="code-banner-k">${escHtml(t(`tab.chat.code.banner.${k}`))}</span>`
    + (dot ? `<span class="code-banner-dot code-banner-dot--${escHtml(dot)}" aria-hidden="true"></span>` : '')
    + `<span class="code-banner-v">${escHtml(v)}</span></div>`;
  const sm = C.sessionModeOf(o.session, o.live);
  const perm = C.permOf(o.session, o.live);
  const access = [t(f.fullAccess ? 'tab.chat.code.banner.access_full' : 'tab.chat.code.banner.access_sandbox')]
    .concat(f.hostTools ? [t('tab.chat.code.banner.access_server')] : [])
    .concat(f.net === 'on' ? [t('tab.chat.code.banner.net_on')] : f.net === 'guarded' ? [t('tab.chat.code.banner.net_guarded')] : [])
    .join(' ');
  // SPEC §138.2: «Revoca internet» — no approval, it only takes power away
  const revoke = f.net === 'on' ? `<div class="code-banner-row"><button type="button" class="btn btn-sm" data-code-act="net-revoke">`
    + `${escHtml(t('tab.chat.code.banner.net_revoke'))}</button></div>` : '';
  return '<section class="code-banner" aria-label="ERI Code">' + queriSvg()
    + `<div class="code-banner-body"><div class="code-banner-head"><strong>ERI Code</strong><span>${escHtml(t('tab.chat.code.banner.hello'))}</span></div>`
    + line('project', f.project)
    + line('model', [f.model, f.planner ? t('tab.chat.code.banner.planner', { model: f.planner }) : null].filter(Boolean).join(' · '))
    + line('mode', t(CODE_MODE_TITLE[sm]))
    + line('access', access, f.fullAccess || f.hostTools ? 'warn' : 'ok') + revoke
    + '</div></section>';
}

function actText(x) {
  if (typeof x === 'string') return x;
  if (x.key === 'ahead_first') {
    const who = x.params.who || t('tab.chat.code.activity.other_session');
    return t('tab.chat.code.activity.ahead_first', { who: `${who} (${t(`tab.chat.code.activity.${x.params.running ? 'running' : 'waiting'}`)})` });
  }
  if (x.key === 'turns') return t('tab.chat.code.activity.turns', { count: x.params.n, n: x.params.n });
  return t(`tab.chat.code.activity.${x.key}`, x.params);
}

/** The live line above the terminal: orb · phase · seconds · numbers; details on click. */
function renderLive() {
  if (!alive() || !M.open) return;
  const el = host.querySelector('.code-live');
  if (!el) return;
  const o = M.open;
  const a = C.isActive(o.session, o.live) ? o.live.activity : null;
  const v = a ? C.activityView(a, Date.now()) : null;
  if (!v) {
    el.hidden = true;
    if (liveTimer) { clearInterval(liveTimer); liveTimer = null; }
    return;
  }
  el.hidden = false;
  if (!el.querySelector('.code-live-row')) {
    // built once: the orb's canvas keeps animating while the texts change
    el.innerHTML = `<button type="button" class="code-live-row" data-code-act="live" aria-expanded="false">${orb(24, { nohalo: true, core: 0.62 })}`
      + '<span class="code-live-main"><span class="code-live-title" role="status" aria-live="polite"></span><span class="code-live-time code-mono"></span>'
      + '<span class="code-live-nums code-mono"></span></span></button>'
      + `<ul class="code-live-steps code-mono" aria-label="${escHtml(t('tab.chat.code.activity.steps'))}" hidden></ul>`
      + '<div class="code-live-details code-mono" hidden></div>';
  }
  el.querySelector('eri-orb').setAttribute('mode', v.orb);
  el.querySelector('.code-live-title').textContent = actText(v.title);
  el.querySelector('.code-live-time').textContent = v.elapsed;
  el.querySelector('.code-live-nums').textContent = v.numbers.map(actText).join(' · ');
  // SPEC §195: what a long reasoning is working on, as it goes (redrawn only when the lines change)
  const steps = el.querySelector('.code-live-steps');
  const key = v.lines.join('\n');
  if (steps.dataset.key !== key) {
    steps.dataset.key = key;
    steps.innerHTML = v.lines.map(x => `<li>${escHtml(x)}</li>`).join('');
  }
  steps.hidden = !v.lines.length;
  const det = el.querySelector('.code-live-details');
  el.querySelector('.code-live-row').setAttribute('aria-expanded', String(!!o.liveOpen));
  det.hidden = !o.liveOpen;
  if (o.liveOpen) {
    const rows = [];
    const l = a.llm || {};
    const model = [l.model, l.upstream && l.upstream !== l.model ? l.upstream : null].filter(Boolean).join(' → ');
    if (model) rows.push([t('tab.chat.code.activity.model'), model]);
    if (l.last) rows.push([t('tab.chat.code.activity.last_call'), C.lastCallText(l.last)]);
    const u = o.live.usage || o.session.usage;
    if (u && u.llm_calls) {
      rows.push([t('tab.chat.code.activity.session'), `↑${C.fmtTok(u.input)} ↓${C.fmtTok(u.output)}`
        + (u.cache_read ? ` · cache ${C.fmtTok(u.cache_read)}` : '') + ` · ${t('tab.chat.code.activity.calls', { count: u.llm_calls, n: u.llm_calls })}`]);
    }
    (a.ahead || []).forEach((h, i) => rows.push([i ? '' : t('tab.chat.code.activity.ahead'),
      `${h.own && h.title ? `«${h.title}»` : t('tab.chat.code.activity.other_session')} (${t(`tab.chat.code.activity.${h.state === 'running' ? 'running' : 'waiting'}`)})`]));
    if (a.error) rows.push([t('tab.chat.code.activity.error'), String(a.error)]);
    det.innerHTML = rows.map(([k, val]) => `<div><span class="code-banner-k">${escHtml(k)}</span><span>${escHtml(val)}</span></div>`).join('');
  }
  if (!liveTimer) liveTimer = setInterval(() => { if (alive() && M.open) renderLive(); else { clearInterval(liveTimer); liveTimer = null; } }, 1000);
}

function approvalHtml(k) {
  const o = M.open;
  const v = o.approvals[k] || { state: 'preparing' };
  const p = o.live.pending.find(x => x.request_id === k);
  const title = k === C.START ? t('tab.chat.code.approval.start', { path: o.session.path || '' })
    : k === C.PR ? t('tab.chat.code.approval.pr', { branch: o.session.branch || '' })
      : k === C.PUBLISH ? t('tab.chat.code.approval.publish', { repo: o.session.path || '' })
      : C.isAdvisorOffer(p) ? t('tab.chat.code.approval.advisor_crash', { reason: p.reason })
        : t('tab.chat.code.approval.tool', { reason: p ? p.reason : '?' });
  const state = v.state === 'preparing' ? t('tab.chat.code.approval.preparing')
    : v.state === 'waiting' ? t('tab.chat.code.approval.waiting')
      : t(v.status === 'denied' ? 'tab.chat.code.approval.denied' : v.status === 'expired' ? 'tab.chat.code.approval.expired'
        : v.status === 'approved' || v.status === 'executed' ? 'tab.chat.code.approval.approved' : 'tab.chat.code.approval.cancelled');
  return `<div class="code-approval" role="status"><strong>${escHtml(title)}</strong>`
    + (C.isAdvisorOffer(p) ? `<small>${escHtml(t('tab.chat.code.approval.advisor_crash_consent', { model: advisorModelLabel() }))}</small>`
      : p && p.args ? `<code class="code-mono">${escHtml(p.args)}</code>` : '')
    + (k === C.START ? `<small>${escHtml(t('tab.chat.code.approval.start_why'))}</small>` : '')
    + (p && p.net_session ? `<small>${escHtml(t('tab.chat.code.approval.net_hint'))}</small>` : '')
    + `<span class="code-approval-state${v.state === 'waiting' ? ' code-pulse' : ''}">${escHtml(state)}</span></div>`;
}

/** SPEC §203: the model the crash offer will use: the one picked in the advisor menu, else «an API model of yours»
 *  (the phone's card names the one chosen among the person's own). */
function advisorModelLabel() {
  const adv = (M.open && M.open.session && M.open.session.advisor) || {};
  return adv.label || adv.model || t('tab.chat.code.approval.advisor_crash_any');
}

function checkHtml(c) {
  const ok = c.ok === true;
  return `<details class="code-check code-check--${ok ? 'ok' : 'bad'}"${ok ? '' : ' open'}><summary>${escHtml(
    t(ok ? 'tab.chat.code.check_ok' : 'tab.chat.code.check_failed', { rc: c.rc ?? 0 }))}</summary>`
    + `<pre class="code-pre">${escHtml(String(c.output || '').slice(-3000))}</pre></details>`;
}

function finishedHtml(f, prUrl) {
  const k = f.action === 'discard' ? 'tab.chat.code.finished.discard' : f.action === 'pr' ? 'tab.chat.code.finished.pr'
    : f.action === 'publish' ? 'tab.chat.code.finished.publish' : 'tab.chat.code.finished.keep';
  const url = f.pr_url || prUrl;
  return `<div class="code-finished"><strong>${escHtml(t(k))}</strong>`
    + `<span class="code-mono code-muted">${escHtml([f.branch, (f.commit || '').slice(0, 10)].filter(Boolean).join(' · '))}</span>`
    + (url && /^https?:\/\//.test(url) ? `<a href="${escHtml(url)}" target="_blank" rel="noopener">${escHtml(t('tab.chat.code.open_pr'))}</a>` : '')
    + '</div>';
}

function renderTerminal() {
  const el = host.querySelector('.code-term');
  if (!el) return;
  const terms = M.open.live.terminals;
  if (!terms.length) { el.innerHTML = ''; return; }
  const last = terms[terms.length - 1];
  const open = M.open.termOpen;
  el.innerHTML = `<button type="button" class="code-term-bar" data-code-act="term" aria-expanded="${String(open)}">`
    + `<span class="code-mono">$ ${escHtml(last.command || 'bash')}</span><span class="code-muted">${escHtml(
      t(open ? 'tab.chat.code.terminal_hide' : 'tab.chat.code.terminal_show'))}</span></button>`
    + (open ? '<pre class="code-pre code-term-out">' + terms.slice(-6).map(x =>
      `<span class="code-term-cmd">$ ${escHtml(x.command || 'bash')}</span>\n${escHtml(x.text.trimEnd() || '…')}`).join('\n\n') + '</pre>' : '');
  const pre = el.querySelector('.code-term-out');
  if (pre) pre.scrollTop = pre.scrollHeight;
}

function renderComposerState() {
  if (!alive() || !M.open) return;
  if (embed) { repaint(); return; }
  const form = host.querySelector('.code-composer');
  if (!form) return;
  const o = M.open;
  const st = C.effectiveStatus(o.session, o.live);
  const closed = C.CLOSED.has(st) || st === 'pending_approval';
  form.hidden = closed;
  const active = C.isActive(o.session, o.live);
  const canResume = C.canResume(o.session, o.live);
  form.querySelector('[data-code-act="abort"]').hidden = !active;
  form.querySelector('[data-code-act="resume"]').hidden = !canResume;
  const ta = form.querySelector('textarea');
  const plan = C.planOf(o.session, o.live);
  // SPEC §28.5: opened empty — the environment is ready, the first message starts the work
  const ready = C.awaitingFirstMessage(o.session, o.live) && !closed;
  const note = host.querySelector('.code-ready');
  if (note) {
    note.hidden = !ready;
    note.textContent = ready ? t('tab.chat.code.ready', { where: [o.session.repo || o.session.path, o.session.branch].filter(Boolean).join(' · ') }) : '';
  }
  // Paused banner: show when status is paused or last turn outcome is paused
  const pausedEl = host.querySelector('.code-paused');
  const isPaused = o.live.status === 'paused' || (o.live.turns[o.live.turns.length - 1]?.outcome === 'paused');
  if (pausedEl) {
    pausedEl.hidden = !isPaused;
    if (isPaused) {
      const lastTurn = o.live.turns[o.live.turns.length - 1] || {};
      const errorMsg = lastTurn.error || 'Paused';
      pausedEl.innerHTML = `<strong>${escHtml(t('tab.chat.code.paused', { error: errorMsg }))}</strong>
        <button type="button" class="btn btn-sm" data-code-act="resume">${escHtml(t('tab.chat.code.resume'))}</button>`;
    }
  }
  ta.placeholder = t(ready ? 'tab.chat.code.first_message_hint' : active ? 'tab.chat.code.steer_hint'
    : plan && plan.state === 'proposed' ? 'tab.chat.code.plan.message_proposed'
      : plan && (plan.state === 'blocked' || plan.state === 'failed') ? 'tab.chat.code.plan.message_blocked'
        : 'tab.chat.code.message_hint');
  form.querySelectorAll('button').forEach(b => { b.disabled = !!o.busy; });
  renderModelChips();
}

// ── changes ─────────────────────────────────────────────────────────────────
async function loadDiff() {
  const o = M.open;
  if (!o) return;
  const id = o.session.id;
  o.diff = { ...(o.diff || { files: [] }), loading: true, error: '' };
  renderChanges();
  try {
    const d = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/diff`);
    if (!isOpen(id)) return;
    M.open.diff = { loading: false, files: C.parseDiff(d.diff), truncated: !!d.truncated, error: '', open: (o.diff && o.diff.open) || {} };
  } catch (e) {
    if (!isOpen(id)) return;
    M.open.diff = { loading: false, files: [], truncated: false, error: codeErr(e), open: {} };
  }
  renderChanges();
}

function renderChanges() {
  if (!alive() || !M.open) return;
  const el = host.querySelector('.code-pane--changes');
  if (!el) return;
  const o = M.open;
  const s = o.session;
  const d = o.diff || { loading: true, files: [] };
  const st = C.effectiveStatus(s, o.live);
  const active = C.isActive(s, o.live);
  const closed = C.CLOSED.has(st);
  const add = d.files.reduce((n, f) => n + f.added, 0);
  const del = d.files.reduce((n, f) => n + f.removed, 0);
  let html = `<div class="code-diff-head"><strong>${escHtml(t('tab.chat.code.diff_summary', { files: d.files.length, add, del }))}</strong>
    <button type="button" class="btn" data-code-act="diff">${escHtml(t('tab.chat.code.refresh'))}</button></div>`
    + `<button type="button" class="btn code-wide" data-code-act="check"${s.check && !active && !o.checking && !closed ? '' : ' disabled'}>${escHtml(
      o.checking ? t('tab.chat.loading') : s.check ? t('tab.chat.code.run_check', { cmd: s.check }) : t('tab.chat.code.run_check_none'))}</button>`;
  if (o.live.check) html += checkHtml(o.live.check);
  if (d.truncated) html += `<p class="code-warn">${escHtml(t('tab.chat.code.diff_truncated'))}</p>`;
  if (d.error) html += `<p class="code-err">${escHtml(d.error)}</p>`;
  if (d.loading && !d.files.length) html += `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`;
  else if (!d.files.length && !d.error) html += `<p class="code-muted">${escHtml(t('tab.chat.code.diff_empty'))}</p>`;
  html += d.files.map((f, i) => diffFileHtml(f, i, d.open || {})).join('');
  html += finishBarHtml(o, st, active, closed);
  el.innerHTML = html;
}

function diffFileHtml(f, i, openMap) {
  const open = f.path in openMap ? openMap[f.path] : f.lines.length <= 80;
  const rows = f.lines.map(l => {
    const no = l.kind === 'del' ? l.oldNo : l.newNo;
    const sign = l.kind === 'add' ? '+' : l.kind === 'del' ? '-' : l.kind === 'ctx' ? ' ' : '';
    return `<div class="code-dl code-dl--${escHtml(l.kind)}"><span class="code-dl-no">${escHtml(no === undefined || no === null ? '' : String(no))}</span>`
      + `<span class="code-dl-tx">${escHtml(sign + l.text)}</span></div>`;
  }).join('');
  return `<details class="code-file" data-code-file="${escHtml(f.path)}"${open ? ' open' : ''}><summary>`
    + `<span class="code-file-st code-file-st--${escHtml(f.status)}">${escHtml(f.status.slice(0, 1).toUpperCase())}</span>`
    + `<span class="code-mono code-file-path">${escHtml(f.path)}</span>`
    + `<span class="code-add">+${escHtml(String(f.added))}</span><span class="code-del">−${escHtml(String(f.removed))}</span></summary>`
    + (f.binary ? `<p class="code-muted">${escHtml(t('tab.chat.code.diff_binary'))}</p>` : '')
    + '<div class="code-diff">' + rows + '</div>'
    + (f.hidden ? `<p class="code-muted">${escHtml(t('tab.chat.code.diff_hidden', { n: f.hidden }))}</p>` : '')
    + '</details>';
}

function finishBarHtml(o, st, active, closed) {
  if (closed) return '';
  const action = C.forgeAction(o.session.mode);
  const targets = action && C.offers(o.caps, o.session.mode, action) ? C.forgeTargets(o.caps, action) : [];
  const can = !active && st !== 'pending_approval' && o.session.status !== 'error' && !o.busy && !o.prPending;
  const why = o.prPending ? t('tab.chat.code.pr_waiting')
    : active ? t('tab.chat.code.finish_running')
      : !action ? t('tab.chat.code.pr_only_branch')
        : o.caps && !targets.length ? t('tab.chat.code.pr_no_forge') : '';
  const label = action === C.PUBLISH ? 'tab.chat.code.publish' : 'tab.chat.code.pr';
  let forgeButtons = '';
  if (action) {
    forgeButtons = targets.length > 1
      ? targets.map(x => `<button type="button" class="btn" data-code-act="forge" data-forge-action="${escHtml(action)}" data-conn="${escHtml(x.id)}"${can ? '' : ' disabled'}>${escHtml(
        t('tab.chat.code.forge_to', { what: t(label), where: [forgeName(x.provider), x.label || x.login].filter(Boolean).join(' · ') }))}</button>`).join('')
      : `<button type="button" class="btn" data-code-act="forge" data-forge-action="${escHtml(action)}" data-conn="${escHtml(targets[0] ? targets[0].id : '')}"${
        can && targets.length ? '' : ' disabled'}>${escHtml(t(label))}</button>`;
  }
  return `<div class="code-finish"><div class="code-finish-row">`
    + `<button type="button" class="btn btn--primary" data-code-act="keep"${can ? '' : ' disabled'}>${escHtml(t('tab.chat.code.keep'))}</button>`
    + `<button type="button" class="btn" data-code-act="discard"${can ? '' : ' disabled'}>${escHtml(t('tab.chat.code.discard'))}</button>`
    + forgeButtons + '</div>'
    + (why ? `<p class="code-muted">${escHtml(why)}</p>` : '') + '</div>';
}

// ── plan (§25.16) ───────────────────────────────────────────────────────────
let planTimer = null;
/** Many `plan` events in a row (task after task): one fetch of the documents. */
function schedulePlan(id) {
  if (planTimer) clearTimeout(planTimer);
  planTimer = later(() => { planTimer = null; loadPlan(id); }, 600);
}

async function loadPlan(id) {
  if (!isOpen(id)) return;
  const o = M.open;
  o.plan = { ...(o.plan || { docs: null }), loading: true, error: '' };
  renderPlan();
  try {
    const d = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/plan`);
    if (!isOpen(id) || M.open !== o) return;
    o.plan = { loading: false, error: '', docs: d.docs || null, none: false, open: (o.plan && o.plan.open) || {} };
    if (d.plan && !(o.live.plan && Array.isArray(o.live.plan.tasks) && (o.live.plan.revision || 0) > (d.plan.revision || 0))) {
      o.live = { ...o.live, plan: d.plan };
    }
  } catch (e) {
    if (!isOpen(id) || M.open !== o) return;
    const none = e && (e.code === 'code.plan_none' || e.status === 404);
    o.plan = { loading: false, error: none ? '' : codeErr(e), docs: null, none, open: (o.plan && o.plan.open) || {} };
  }
  renderPlan(); renderHeadline(); renderComposerState();
}

const DOC_KEYS = { proposal: 'tab.chat.code.plan.doc.proposal', design: 'tab.chat.code.plan.doc.design',
  tasks: 'tab.chat.code.plan.doc.tasks', specs: 'tab.chat.code.plan.doc.specs' };
const VERIFY_KEYS = { check: 'tab.chat.code.plan.verify.check', validate: 'tab.chat.code.plan.verify.validate',
  review: 'tab.chat.code.plan.verify.review' };

function renderPlan() {
  if (!alive() || !M.open) return;
  const el = host.querySelector('.code-pane--plan');
  if (!el) return;
  const o = M.open;
  const sm = C.sessionModeOf(o.session, o.live);
  const plan = C.planOf(o.session, o.live);
  const ps = o.plan || {};
  if (!plan || !plan.state) {
    el.innerHTML = `<div class="code-plan"><p class="code-muted">${escHtml(
      ps.loading ? t('tab.chat.loading') : t(C.PLANNED.has(sm) ? 'tab.chat.code.plan.empty' : 'tab.chat.code.plan.none'))}</p>`
      + (ps.error ? `<p class="code-err">${escHtml(ps.error)}</p>` : '') + '</div>';
    return;
  }
  const prog = C.planProgress(plan);
  let html = '<div class="code-plan">'
    + '<div class="code-plan-head">' + planChip(plan.state)
    + (plan.light ? `<span class="code-chip code-chip--idle">${escHtml(t('tab.chat.code.plan.light'))}</span>` : '')
    + `<span class="code-mono code-muted code-plan-change">${escHtml([plan.change,
      plan.revision ? t('tab.chat.code.plan.revision', { n: plan.revision }) : ''].filter(Boolean).join(' · '))}</span></div>`;
  if (prog.total) {
    html += `<div class="code-plan-progress"><span class="code-bar code-bar--plan" role="progressbar" aria-valuemin="0" aria-valuemax="${escHtml(String(prog.total))}"
      aria-valuenow="${escHtml(String(prog.done))}" aria-label="${escHtml(t('tab.chat.code.plan.progress_label'))}"><span style="width:${escHtml(String(prog.pct))}%"></span></span>`
      + `<span class="code-muted">${escHtml(t('tab.chat.code.plan.progress', { done: prog.done, total: prog.total }))}</span></div>`;
  }
  if (plan.error && (plan.error.message || plan.error.code)) {
    const failed = plan.error.task ? t('tab.chat.code.plan.error_task', { task: plan.error.task }) : '';
    html += `<div class="code-callout code-callout--bad" role="alert"><strong>${escHtml(failed || t('tab.chat.code.plan.error'))}</strong>`
      + `<span>${escHtml(plan.error.message || plan.error.code)}</span></div>`;
  }
  if (C.canReview(sm, plan)) html += reviewHtml(o);
  else if (plan.state === 'blocked' || plan.state === 'failed') {
    html += `<p class="code-muted">${escHtml(t(plan.state === 'blocked' ? 'tab.chat.code.plan.blocked_hint' : 'tab.chat.code.plan.failed_hint'))}</p>`;
  } else if (plan.state === 'rejected' || plan.state === 'archived') {
    html += `<p class="code-muted">${escHtml(t(plan.state === 'rejected' ? 'tab.chat.code.plan.rejected_hint' : 'tab.chat.code.plan.archived_hint',
      { name: plan.archived_as || plan.change || '' }))}</p>`;
  }
  const vr = C.verifyRows(plan);
  if (vr.length) {
    html += `<div class="code-plan-verify"><h4>${escHtml(t('tab.chat.code.plan.verify.title'))}</h4>` + vr.map(r => {
      const tone = r.ok === true ? 'ok' : r.ok === false ? 'bad' : 'idle';
      const mark = r.ok === true ? '✓' : r.ok === false ? '✗' : '–';
      return `<details class="code-check code-check--${escHtml(tone)}"${r.ok === false ? ' open' : ''}><summary><span aria-hidden="true">${escHtml(mark)}</span> ${escHtml(
        t(VERIFY_KEYS[r.kind]))}</summary>` + (r.text ? `<pre class="code-pre">${escHtml(r.text.slice(-3000))}</pre>` : '') + '</details>';
    }).join('') + '</div>';
  }
  if (plan.validation && plan.validation.ok === false) {
    html += `<details class="code-check code-check--bad"><summary>${escHtml(t('tab.chat.code.plan.validation_failed'))}</summary>`
      + `<pre class="code-pre">${escHtml(String(plan.validation.output || '').slice(-3000))}</pre></details>`;
  }
  const secs = C.planSections(plan);
  if (secs.length) {
    html += `<div class="code-plan-tasks"><h4>${escHtml(t('tab.chat.code.plan.tasks'))}</h4>` + secs.map(g =>
      (g.section ? `<h5>${escHtml(g.section)}</h5>` : '') + '<ul>' + g.tasks.map(x => {
        const cls = x.done ? 'done' : x.current ? 'current' : 'todo';
        const mark = x.done ? '✓' : x.current ? '' : '○';
        return `<li class="code-task code-task--${escHtml(cls)}"${x.current ? ' aria-current="step"' : ''}>`
          + `<span class="code-task-mark" aria-hidden="true">${escHtml(mark)}</span>`
          + `<span class="code-mono code-task-id">${escHtml(x.id)}</span><span class="code-task-text">${escHtml(x.text)}</span>`
          + (x.current ? `<span class="code-sr">${escHtml(t('tab.chat.code.plan.current'))}</span>` : '')
          + '</li>';
      }).join('') + '</ul>').join('') + '</div>';
  }
  const docs = C.planDocs(ps.docs);
  if (docs.length) {
    const opened = ps.open || {};
    html += `<div class="code-plan-docs"><h4>${escHtml(t('tab.chat.code.plan.docs'))}</h4>` + docs.map(d => {
      const body = d.specs ? d.specs.map(x => `<h5 class="code-mono">${escHtml(x.path)}</h5><div class="chat-md">` + cfg.markdown(x.text) + '</div>').join('')
        : '<div class="chat-md">' + cfg.markdown(d.text) + '</div>';
      const open = d.key in opened ? opened[d.key] : d.key === 'proposal' && plan.state === 'proposed';
      return `<details class="code-doc" data-plan-doc="${escHtml(d.key)}"${open ? ' open' : ''}><summary>${escHtml(t(DOC_KEYS[d.key]))}</summary>` + body + '</details>';
    }).join('') + '</div>';
  } else if (ps.loading) html += `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`;
  if (ps.error) html += `<p class="code-err">${escHtml(ps.error)}</p>`;
  el.innerHTML = html + '</div>';
  const ta = el.querySelector('textarea[name="feedback"]');
  if (ta) ta.value = o.reviseText;
}

function reviewHtml(o) {
  const busy = !!o.busy;
  let html = `<div class="code-review" role="group" aria-label="${escHtml(t('tab.chat.code.plan.review_label'))}">`
    + `<p>${escHtml(t('tab.chat.code.plan.review_hint'))}</p><div class="code-finish-row">`
    + `<button type="button" class="btn btn--primary" data-code-act="plan-approve"${busy ? ' disabled' : ''}>${escHtml(t('tab.chat.code.plan.approve'))}</button>`
    + `<button type="button" class="btn" data-code-act="plan-revise" aria-expanded="${escHtml(String(o.reviseOpen))}"${busy ? ' disabled' : ''}>${escHtml(t('tab.chat.code.plan.revise'))}</button>`
    + `<button type="button" class="btn code-stop" data-code-act="plan-reject"${busy ? ' disabled' : ''}>${escHtml(t('tab.chat.code.plan.reject'))}</button></div>`;
  if (o.reviseOpen) {
    html += `<form class="code-revise" data-code-form="revise"><label class="code-field"><span>${escHtml(t('tab.chat.code.plan.feedback'))}</span>
      <textarea name="feedback" rows="4" placeholder="${escHtml(t('tab.chat.code.plan.feedback_hint'))}"></textarea></label>
      <div class="code-finish-row"><button type="button" class="btn" data-code-act="plan-revise-cancel">${escHtml(t('common.cancel'))}</button>
      <button type="submit" class="btn btn--primary"${escHtml(o.reviseText.trim() && !busy ? '' : ' disabled')}>${escHtml(t('tab.chat.code.plan.send_feedback'))}</button></div></form>`;
  }
  return html + '</div>';
}

function review(action) {
  const o = M.open;
  if (!o) return;
  const body = C.reviewBody(action, action === 'revise' ? o.reviseText : '');
  if (!body) { cfg.toast(t('tab.chat.code.err.plan_feedback')); return; }
  if (action === 'reject' && !window.confirm(t('tab.chat.code.plan.reject_confirm'))) return;
  act('review', async id => {
    const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/plan/review`, { body });
    if (!isOpen(id)) return;
    if (r && r.plan) M.open.live = { ...M.open.live, plan: { ...r.plan, tasks: r.plan.tasks || (C.planOf(M.open.session, M.open.live) || {}).tasks } };
    if (action === 'revise') { M.open.reviseOpen = false; M.open.reviseText = ''; }
    cfg.toast(t(action === 'approve' ? 'tab.chat.code.plan.approved_toast' : action === 'revise' ? 'tab.chat.code.plan.revise_toast'
      : 'tab.chat.code.plan.rejected_toast'));
    if (action !== 'reject' && !stream) listen(id);
    refreshSession(id);
    loadPlan(id);
  });
}

const forgeName = id => (id === 'github' ? 'GitHub' : id === 'forgejo' ? 'Forgejo' : id);

// ── actions ─────────────────────────────────────────────────────────────────
async function act(name, fn) {
  const o = M.open;
  if (!o || o.busy) return;
  o.busy = name; renderComposerState(); renderChanges(); renderPlan();
  try { await fn(o.session.id); } catch (e) { cfg.toast(codeErr(e)); }
  if (M.open === o) { o.busy = ''; renderComposerState(); renderChanges(); renderPlan(); }
}

/**
 * `!<command>` (SPEC §27.10): the owner's own keystroke in `text` IS the
 * authorization — runs at once on the server, no phone approval, same
 * execution path as host_exec. `text` here is always the literal composer
 * value `send()` was just called with (see its own doc comment); nothing
 * else ever reaches this function.
 */
function directExec(o, command) {
  if (!C.directExecAllowed(o.session)) {
    cfg.toast(t('tab.chat.code.err.direct_exec_space'));
    return;
  }
  act('direct-exec', async id => {
    const ta = host && host.querySelector('.code-composer textarea');
    if (ta) ta.value = '';
    const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/direct-exec`, { body: { command } });
    cfg.toast((r && (r.output || r.error)) ? String(r.output || r.error).slice(0, 4000) : t('tab.chat.code.direct_exec_ok'));
  });
}

/**
 * The composer's only entry point (the Code page's own form/Enter handlers
 * below, and `embedSend` from the unified chat's `.chat-input` — SPEC §91):
 * `text` is always the literal value of a textarea at the moment the person
 * pressed Enter or submitted the form, never model output, a quoted message
 * or anything replayed from history. A LEADING `!` means «run this on the
 * server directly» (`directExec`, SPEC §27.10) instead of «send this to the
 * model» — identical in spirit to Claude Code's own `!` convention.
 */
function send(text) {
  const o = M.open;
  const v = String(text || '').trim();
  if (!o || !v) return;
  const cmd = C.directExecCommand(v);
  if (cmd !== null) { directExec(o, cmd); return; }
  const delivery = C.isActive(o.session, o.live) ? 'follow_up' : 'prompt';
  act('message', async id => {
    await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/message`, { body: { text: v, delivery } });
    if (o.session.awaiting_first_message) {
      // the first message is the task: it also titles the session
      o.session = { ...o.session, awaiting_first_message: false, title: v.split('\n')[0].slice(0, 80) };
    }
    const ta = host && host.querySelector('.code-composer textarea');
    if (ta) ta.value = '';
    if (!stream) listen(id);
  });
}

function finish(action, connectionId) {
  const s = M.open.session;
  const k = {
    keep: s.mode === 'direct' ? 'tab.chat.code.keep_direct_confirm' : 'tab.chat.code.keep_confirm',
    discard: 'tab.chat.code.discard_confirm', pr: 'tab.chat.code.pr_confirm', publish: 'tab.chat.code.publish_confirm',
  }[action];
  if (!window.confirm(t(k, { repo: s.path || '' }))) return;
  act(action, async id => {
    const body = { action };
    if (connectionId) body.connection_id = connectionId;
    if (action === 'publish') { body.repo_name = s.path; body.private = true; }
    const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/finish`, { body });
    if (r && r.status === 'approval_pending') {
      M.open.prPending = true;
      M.open.finishKey = action;
      cfg.toast(t('tab.chat.code.pr_requested'));
      await refreshSession(id);
      refreshApprovals(id);
    } else {
      cfg.toast(t(action === 'discard' ? 'tab.chat.code.discarded' : 'tab.chat.code.kept'));
      refreshSession(id);
    }
  });
}

function goHome() {
  if (embed) { const leave = embed.onLeave; detach(); if (leave) leave(); return; }
  stopIo();
  M.page = 'home'; M.open = null; M.form = null;
  render(); refresh();
}

function onClick(e) {
  const x = e.target;
  if (M.open && M.open.ctxOpen && !x.closest('.code-ctx')) { M.open.ctxOpen = false; renderHeadline(); }
  const cliOpen = x.closest('[data-code-cli-open]');
  if (cliOpen) { openCli(cliOpen.dataset.codeCliOpen); return; }
  if (x.closest('[data-code-cli-back]')) { M.page = 'home'; M.cli = null; stopCliLive(); render(); return; }
  if (x.closest('[data-code-cli-del]')) { deleteCli(); return; }
  if (x.closest('[data-code-cli-revoke]')) { revokeCliMachine(); return; }
  if (x.closest('[data-code-cli-stop]')) { sendCliControl(CLI.interruptBody(M.cli.session.id, CLI.newNonce()), 'tab.chat.code.cli.remote.stopped'); return; }
  const ans = x.closest('[data-code-cli-answer]');
  if (ans) { answerCliRequest(ans.dataset.id, ans.dataset.codeCliAnswer); return; }
  const open = x.closest('[data-code-open]');
  if (open) { openInChat(open.dataset.codeOpen); return; }
  const tab = x.closest('[data-code-tab]');
  if (tab && M.open && embed) {
    const k = tab.dataset.codeTab;
    M.open.tab = M.open.tab === k ? 'activity' : k;
    renderHeadline(); repaint();
    if (M.open.tab === 'changes') loadDiff();
    if (M.open.tab === 'plan' && !M.open.plan) loadPlan(M.open.session.id);
    return;
  }
  if (tab && M.open) {
    const sess = host.querySelector('.code-sess');
    const k = tab.dataset.codeTab;
    if (sess && sess.classList.contains('code-sess--wide')) { M.open.side = k; M.open.sideUser = true; sess.setAttribute('data-side', k); }
    else { M.open.tab = k; sess?.setAttribute('data-pane', k); }
    renderHeadline();
    if (k === 'changes') loadDiff();
    if (k === 'plan' && !M.open.plan) loadPlan(M.open.session.id);
    if (k === 'files') renderFiles();
    return;
  }
  const b = x.closest('[data-code-act]');
  if (!b) return;
  switch (b.dataset.codeAct) {
    case 'refresh': refresh(); break;
    case 'maint': if (M.maint) { M.maint = null; render(); } else loadMaint(); break;
    case 'gc': runGc(); break;
    case 'forks': toggleForks(b.dataset.project); break;
    case 'fork-clean': cleanForks(b.dataset.project, b.dataset.fork); break;
    case 'fork-clean-all': cleanForks(b.dataset.project, null); break;
    case 'new-project': openNewProjectDialog(); break;
    case 'new': startNew(); break;
    case 'mode-confirm-cancel': if (M.form) { M.form.confirmMode = false; render(); } break;
    case 'mode-confirm-ok': create(true); break;
    case 'codemode-menu':
      M.open.codeModeMenu = !M.open.codeModeMenu;
      renderCodeModeChip();
      host.querySelector('.code-modemenu-item')?.focus();
      break;
    case 'codemode-set': switchCodeMode(b.dataset.codemode); break;
    case 'ctx-ring':
      M.open.ctxOpen = !M.open.ctxOpen;
      renderHeadline();
      host.querySelector('.ctx-pop-btn')?.focus();
      break;
    case 'compact': compactNow(); break;
    case 'net-revoke': revokeNet(); break;
    case 'plan-approve': review('approve'); break;
    case 'plan-reject': review('reject'); break;
    case 'plan-revise':
      M.open.reviseOpen = !M.open.reviseOpen; renderPlan();
      if (M.open.reviseOpen) host.querySelector('.code-revise textarea')?.focus();
      break;
    case 'plan-revise-cancel': M.open.reviseOpen = false; M.open.reviseText = ''; renderPlan(); break;
    case 'home': goHome(); break;
    case 'term': M.open.termOpen = !M.open.termOpen; renderTerminal(); break;
    case 'live': M.open.liveOpen = !M.open.liveOpen; renderLive(); break;
    case 'abort': act('abort', id => cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/abort`, { body: {} })); break;
    case 'resume': act('resume', async id => {
      await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/resume`, { body: {} });
      if (!stream) listen(id);
    }); break;
    case 'diff': loadDiff(); break;
    case 'check':
      M.open.checking = true; renderChanges();
      act('check', async id => {
        try {
          const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/check`, { body: {} });
          if (isOpen(id)) M.open.live = { ...M.open.live, check: r };
        } finally {
          if (isOpen(id)) { M.open.checking = false; renderActivity(); }
        }
      });
      break;
    case 'keep': finish('keep'); break;
    case 'discard': finish('discard'); break;
    case 'forge': finish(b.dataset.forgeAction, b.dataset.conn || null); break;
    case 'merge':
      act('merge', async id => {
        try {
          await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/merge`, { body: {} });
          cfg.toast(t('tab.chat.code.prs.merge_requested'));
        } catch (e) {
          const msg = e && e.message ? String(e.message) : codeErr(e);
          cfg.toast(msg);
        }
      });
      break;
    case 'extend':
      act('extend', async id => {
        try {
          await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/extend`, { body: {} });
          cfg.toast(t('tab.chat.code.extended'));
          refreshSession(id);
        } catch (e) {
          cfg.toast(codeErr(e));
        }
      });
      break;
    case 'ticket': {
      const s = M.open.session;
      import('../work/ticket-ui.js').then(m => m.openTicket({ sid: s.space_id, ref: s.ticket_id, members: [], projects: [] }));
      break;
    }
    case 'visibility':
      // SPEC §55.3: its author or an owner/admin of the space; the chat follows
      act('visibility', async id => {
        const want = M.open.session.visibility === 'private' ? 'project' : 'private';
        const s = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}`, { method: 'PATCH', body: { visibility: want } });
        M.open.session = { ...M.open.session, ...s, visibility: s.visibility || want };
        render();
      });
      break;
    case 'delete':
      if (!window.confirm(t('tab.chat.code.delete_confirm'))) return;
      act('delete', async id => {
        await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' });
        M.sessions = M.sessions.filter(s => s.id !== id);
        goHome();
      });
      break;
    default: break;
  }
}

function onInput(e) {
  const f = M.form;
  const el = e.target;
  if (M.open && el.name === 'feedback' && el.closest('[data-code-form="revise"]')) {
    M.open.reviseText = el.value;
    const btn = host.querySelector('[data-code-form="revise"] button[type="submit"]');
    if (btn) btn.disabled = !el.value.trim() || !!M.open.busy;
    return;
  }
  if (!f || !el.closest('[data-code-form="new"]')) return;
  if (el.name === 'task') f.task = el.value;
  else if (el.name === 'check') f.check = el.value;
  else if (el.name === 'slug') { f.slug = C.slugify(el.value) || el.value.toLowerCase(); }
  else return;
  const btn = host.querySelector('[data-code-form="new"] button[type="submit"]');
  if (btn) btn.disabled = !formValid(f);
}

function onChange(e) {
  if (e.target && e.target.matches && e.target.matches('[data-code-cli-mode]')) { changeCliMode(e.target); return; }
  const f = M.form;
  const el = e.target;
  if (el.dataset && el.dataset.maintDel && M.maint) {
    if (el.checked) M.maint.selected.add(el.dataset.maintDel); else M.maint.selected.delete(el.dataset.maintDel);
    render();
    return;
  }
  if (f && el.name === 'openspec_init') { f.openspecInit = el.checked; render(); return; }
  if (f && el.name === 'plan_tasks') { f.planTasks = el.checked; render(); return; }
  if (f && el.tagName === 'SELECT' && ['executor', 'planner', 'executor_reasoning', 'planner_reasoning'].includes(el.name)) {
    // SPEC §125: a new model starts from its own reasoning default
    const role = el.name.startsWith('planner') ? 'planner' : 'executor';
    const ch = C.codeModelChoices(f.models, role).find(m => m.id === (el.name === role ? el.value : role === 'planner' ? f.planner : f.executor));
    if (el.name === 'executor') { f.executor = el.value; f.execReasoning = C.startOption(ch); }
    else if (el.name === 'planner') { f.planner = el.value; f.planReasoning = C.startOption(ch); }
    else if (role === 'executor') f.execReasoning = C.reasoningOf(ch, el.value);
    else f.planReasoning = C.reasoningOf(ch, el.value);
    render();
    return;
  }
  if (el.dataset && el.dataset.codeAdvisorPick !== undefined && M.open) {
    changeAdvisor(el);
    return;
  }
  if (el.dataset && (el.dataset.codeModelPick !== undefined || el.dataset.codeReasonPick !== undefined) && M.open) {
    changeModel(el);
    return;
  }
  if (!f || el.type !== 'radio') return;
  if (el.name === 'codemode') { f.codeMode = C.CODE_MODES.includes(el.value) ? el.value : 'classic'; f.confirmMode = false; }
  else if (el.name === 'workspace') f.mode = el.value;
  else if (el.name === 'project') {
    f.project = el.value;
    f.pickProject = false;
    const p = f.projects.find(x => x.path === el.value);
    if (p && !p.git && f.mode === 'worktree' && !inWork()) f.mode = 'direct';
    if (p && p.git && f.mode === 'direct') f.mode = 'worktree';
  } else if (el.name === 'visibility') f.visibility = el.value === 'private' ? 'private' : 'project';
  else if (el.name === 'executor') f.executor = el.value;
  else if (el.name === 'planner') f.planner = el.value;
  else return;
  if (!C.modeAvailable(f.codeMode, f.mode)) f.codeMode = 'classic';
  render();
}

function onSubmit(e) {
  const form = e.target.closest('[data-code-form]');
  if (!form) return;
  e.preventDefault();
  if (form.dataset.codeForm === 'new') create();
  else if (form.dataset.codeForm === 'revise') review('revise');
  else if (form.dataset.codeForm === 'message') send(form.querySelector('textarea').value);
  else if (form.dataset.codeForm === 'cli-remote') sendCliRemote(form);
}

function onKey(e) {
  const ta = e.target;
  if (e.key === 'Escape') {
    if (M.form && M.form.confirmAuto) { M.form.confirmAuto = false; render(); return; }
    if (M.open && M.open.ctxOpen) {
      M.open.ctxOpen = false; renderHeadline();
      host.querySelector('[data-code-act="ctx-ring"]')?.focus();
      return;
    }
    if (M.open && M.open.permMenu) {
      M.open.permMenu = false; renderModelChips();
      host.querySelector('[data-code-act="perm-menu"]')?.focus();
      return;
    }
    if (M.open && M.open.modeMenu) {
      M.open.modeMenu = false; renderHeadline(); renderModeMenu();
      host.querySelector('[data-code-act="mode-menu"]')?.focus();
      return;
    }
  }
  if (e.key === 'Enter' && !e.shiftKey && ta.matches && ta.matches('.code-composer textarea')) {
    e.preventDefault();
    send(ta.value);
  }
}

/** Remembers which diff files are open across re-renders. */
function onToggle(e) {
  const d = e.target;
  if (M.open && M.open.plan && d.matches && d.matches('[data-plan-doc]')) {
    M.open.plan.open = { ...(M.open.plan.open || {}), [d.dataset.planDoc]: d.open };
    return;
  }
  if (!M.open || !M.open.diff || !d.matches || !d.matches('[data-code-file]')) return;
  M.open.diff.open = { ...(M.open.diff.open || {}), [d.dataset.codeFile]: d.open };
}

