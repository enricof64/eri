// SPDX-License-Identifier: MPL-2.0
/**
 * Agents: «Waits for you» (the Needs-you card, when the server has it) and «In progress now» (GET /v1/agents/activity).
 * A view only: the existing Studio, Crews and Code pages stay where they are and the rows link to them. The menu lists
 * this section only while the server has AGENTS_ACTIVITY on. Refreshes every 15 s while the page is open.
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, spinner, empty, agoText, icon } from '../ui.js';
import { t } from '../i18n.js';
import { state, showTab } from '../app.js';
import * as M from './agenti-model.js';
import * as NY from './serve-a-te-model.js';

let root;
let timer = null;
let last = null;
const POLL_MS = 15000;

const lang = () => encodeURIComponent(document.documentElement.lang || 'en');

async function loadWaiting() {
  try {
    return NY.normalize(await assist(`/v1/app/needs-you?lang=${lang()}`, { space: false }));
  } catch {
    return null;   // the card is off or unreadable: the page still shows the activity
  }
}

function waitingRow(i) {
  const dest = NY.destination(i);
  return `<div class="settings-row settings-row--center">
    <span class="settings-key settings-key--auto">${icon(NY.iconFor(i.kind), { cls: 'nav-icon' })}</span>
    <span class="settings-val"><div>${escHtml(i.title)}</div>
      <div class="settings-note">${escHtml(t(`tab.serve-a-te.kind.${i.kind}`, null, ''))}${i.since ? ` · ${escHtml(agoText(i.since * 1000))}` : ''}</div></span>
    ${dest ? `<button type="button" class="btn btn-sm" data-ag-ny="${escHtml(i.id)}">${escHtml(t('tab.serve-a-te.open'))}</button>` : ''}
  </div>`;
}

function liveRow(r, idx) {
  const dest = M.destination(r);
  return `<div class="settings-row settings-row--center" data-state="${escHtml(r.state)}">
    <span class="settings-key settings-key--auto">${icon(M.iconFor(r.kind), { cls: 'nav-icon' })}</span>
    <span class="settings-val"><div>${escHtml(r.name)}</div>
      <div class="settings-note">${escHtml(t(`tab.agenti.state.${r.state}`))}${r.detail ? ` · ${escHtml(r.detail)}` : ''}${r.since ? ` · ${escHtml(agoText(r.since * 1000))}` : ''}</div></span>
    ${dest ? `<button type="button" class="btn btn-sm" data-ag-open="${idx}">${escHtml(t('tab.serve-a-te.open'))}</button>` : ''}
  </div>`;
}

function view(waiting, act) {
  const { live, quiet } = M.split(act);
  let h = `<div class="settings-section"><div class="settings-title">${escHtml(t('tab.agenti.waiting'))}</div>`;
  h += waiting && waiting.items.length ? waiting.items.map(waitingRow).join('') : empty(t('tab.serve-a-te.empty'));
  h += `</div><div class="settings-section"><div class="settings-title">${escHtml(t('tab.agenti.now'))}</div>`;
  h += live.length ? live.map(liveRow).join('') : empty(t('tab.agenti.none'));
  if (quiet) h += `<div class="settings-note">${escHtml(t('tab.agenti.quiet', { n: quiet }))}</div>`;
  if (act.degraded.length) {
    h += `<div class="settings-note settings-err">${escHtml(t('tab.agenti.degraded', { sources: act.degraded.map(s => t(`tab.agenti.source.${s}`, null, s)).join(', ') }))}</div>`;
  }
  return h + '</div>';
}

async function paint(first) {
  if (first) root.innerHTML = spinner();
  try {
    const [waiting, raw] = await Promise.all([loadWaiting(), assist('/v1/agents/activity', { space: false })]);
    last = { waiting, act: M.normalize(raw), live: M.split(M.normalize(raw)).live };
    root.innerHTML = view(waiting, last.act);
  } catch (e) {
    if (first || !last) root.innerHTML = `<div class="settings-note settings-err">${escHtml(t('tab.agenti.error', { message: errMessage(e) }))}</div>`;
  }
}

function go(dest) {
  if (!dest) return;
  if (dest.code) import('./chat.js').then(m => m.openLater({ code: dest.code }));
  else if (dest.conversation) import('./chat.js').then(m => m.openLater({ conversation: dest.conversation }));
  else if (dest.view) import('./chat.js').then(m => m.openLater({ view: dest.view }));
  if (dest.section) { try { localStorage.setItem('sb-set-section', dest.section); } catch { /* private mode */ } }
  if (dest.studio) { try { sessionStorage.setItem('sb-studio-link', JSON.stringify({ sub: dest.studio })); } catch { /* the chat opens as usual */ } }
  state.section = dest.section || '';
  showTab(dest.tab);
}

export async function init(el) {
  root = el;
  el.onclick = ev => {
    const n = ev.target.closest('[data-ag-ny]');
    if (n && last && last.waiting) return go(NY.destination(last.waiting.items.find(x => x.id === n.dataset.agNy)));
    const o = ev.target.closest('[data-ag-open]');
    if (o && last) go(M.destination(last.live[Number(o.dataset.agOpen)]));
  };
  clearInterval(timer);
  timer = setInterval(() => { if (root && root.isConnected) paint(false); else { clearInterval(timer); timer = null; } }, POLL_MS);
  await paint(true);
}

export async function refresh() { if (root) await paint(false); }
