// SPDX-License-Identifier: MPL-2.0
/**
 * «Code» page of the web chat (SPEC §25): the Code sessions, a new session,
 * one session live (step timeline, terminal, approvals, follow-ups), its diff,
 * the check and how it ends. Pure logic in ./code.js.
 *
 * Owner only: brain-assist answers 403 `code.forbidden` to anyone else, and
 * the page then says so in one sentence (the side-panel entry is hidden).
 *
 * Approvals: the event stream is opened with `view=1` while the page is visible,
 * so the server shows the session's requests HERE first (19/12). When this login
 * can approve (the owner's web or desktop login, SPEC §26.3) the card has Approve /
 * Deny behind an explicit confirmation; otherwise it says «waiting for approval on
 * the phone». The phone keeps every request in its list either way.
 *
 * Leaving the page only stops LISTENING: the session goes on on the server and
 * its end is notified on the phone (`brain://code/<id>`).
 */
import { M, accessOf, alive, cfg, codeErr, embed, escHtml, host, inWork, listSessions, liveTimer, set_embed, set_host, set_liveTimer, set_stream, set_timers, stream, t, timers } from './code-ui-state.js';
import { onChange, onClick, onInput, onKey, onSubmit, onToggle } from './code-ui-events.js';
import { changeAdvisor, changeModel, renderSession } from './code-ui-session.js';
import { detach, listen, repaint } from './code-ui-open.js';
import { renderCli, stopCliLive } from './code-ui-cli.js';
import { loadWorkNames, renderHome } from './code-ui-home.js';
import { renderNew } from './code-ui-new.js';

export { configure, access } from './code-ui-state.js';
export { startNewOn, startNewFor } from './code-ui-new.js';
export { openSession, openInChat, attach, detach, attachedTo, embedView, embedHeadHtml, embedLiveHtml, embedLeadHtml, embedFootHtml, embedTailHtml, embedPanelHtml, paint, embedSend, embedAbort, reopen, deleteSession } from './code-ui-open.js';

/** The active space changed (SPEC §56): sessions and access are the new space's. */
export function reset() {
  stopIo();
  set_embed(null);
  M.page = 'home'; M.access = 'unknown'; M.accessCode = ''; M.sessions = [];
  M.form = null; M.open = null; M.maint = null; M.error = ''; M.workNames = null; M.forks = {}; M.codeModels = null; M.picker = null; M.pickerMore = false;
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
export function bindHost(el, forEmbed) {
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
  set_host(el);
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
  set_host(null);
}

export function stopIo() {
  stopCliLive();
  if (stream) { stream.abort(); set_stream(null); }
  timers.forEach(clearTimeout); set_timers([]);
  if (liveTimer) { clearInterval(liveTimer); set_liveTimer(null); }
}

export async function refresh() {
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
export function render() {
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
