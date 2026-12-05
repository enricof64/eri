// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Code page: mirrored/driven CLI sessions (QuERI remote viewer).
 * Split out of code-ui.js without behaviour change; see code-ui.js.
 */
import * as CLI from './code-cli.js';
import { queriSvg } from './queri.js';
import { M, alive, cfg, escHtml, host, t } from './code-ui-state.js';
import { render } from './code-ui.js';

let liveCli = null;

/** A mirrored CLI session: the transcript, read-only (SPEC §253). */
export function renderCli() {
  const s = M.cli.session;
  host.innerHTML = cfg.pageHead(s.title || s.path || t('tab.chat.code.cli.title'),
    `<button type="button" class="btn chat-page-btn" data-code-cli-back>${escHtml(t('tab.chat.code.cli.back'))}</button>`
    + `<button type="button" class="btn chat-page-btn" data-code-cli-del>${escHtml(t('tab.chat.code.cli.delete'))}</button>`)
    + '<p class="code-muted">' + CLI.cliBadge(s, t, escHtml, queriSvg())
    + ` ${escHtml(t('tab.chat.code.cli.note'))} ${escHtml(CLI.cliMeta(s, t, ''))}</p>`
    + (M.cli.error ? `<p class="code-err">${escHtml(t('tab.chat.code.cli.error'))}</p>` : '<div data-code-cli-log>' + CLI.transcriptHtml(M.cli.events || [], t, escHtml) + '</div>')
    + CLI.remoteHtml(M.cli.remote || { state: 'off' }, t, escHtml, M.cli.last, M.cli.live);
}

export async function openCli(id) {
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

export function stopCliLive() {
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

export async function sendCliControl(body, doneKey) {
  const c = M.cli;
  if (!c || !c.remote || c.remote.state !== 'ready') return;
  try { await postCliMessage(body); if (doneKey) cfg.toast(t(doneKey)); } catch (e) { cfg.toast(cfg.errorText(e)); }
}

export async function answerCliRequest(id, how) {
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

export async function changeCliMode(sel) {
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

export async function sendCliRemote(form) {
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

export async function revokeCliMachine() {
  const c = M.cli;
  if (!c || !c.remote || !c.remote.machine || !window.confirm(t('tab.chat.code.cli.remote.revoke_confirm'))) return;
  try {
    await cfg.assist(`/v1/code/cli/remote/machines/${encodeURIComponent(c.remote.machine.id)}/revoke`, { method: 'POST', body: {} });
    cfg.toast(t('tab.chat.code.cli.remote.revoked'));
    await loadCliRemote();
    render();
  } catch (e) { cfg.toast(cfg.errorText(e)); }
}

export async function deleteCli() {
  const id = M.cli && M.cli.session.id;
  if (!id || !window.confirm(t('tab.chat.code.cli.confirm'))) return;
  try {
    await cfg.assist(`/v1/code/cli/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' });
    M.sessions = M.sessions.filter(x => x.id !== id);
    cfg.toast(t('tab.chat.code.cli.deleted'));
  } catch (e) { cfg.toast(cfg.errorText(e)); return; }
  M.page = 'home'; M.cli = null; render();
}
