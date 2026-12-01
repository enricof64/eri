// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «Serve a te» (SPEC §421): what is waiting for the signed-in person, one row per item with its one action.
 * Data: GET /v1/app/needs-you (computed on every read, never stored). Off unless the server has
 * NEEDS_YOU_ENABLED=1: then the menu does not even list this section (js/app.js probes it).
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, spinner, empty, agoText, icon } from '../ui.js';
import { t } from '../i18n.js';
import { state, showTab } from '../app.js';
import { normalize, iconFor, destination, classifyError } from './serve-a-te-model.js';

let root;

/** One GET, shared by the section and the nav probe. `lang` is the dashboard's language. */
export async function load() {
  return normalize(await assist(`/v1/app/needs-you?lang=${encodeURIComponent(document.documentElement.lang || 'en')}`, { space: false }));
}

function rowHtml(i) {
  const dest = destination(i);
  return `<div class="settings-row settings-row--center" data-ny="${escHtml(i.id)}">
    <span class="settings-key settings-key--auto">${icon(iconFor(i.kind), { cls: 'nav-icon' })}</span>
    <span class="settings-val">
      <div>${escHtml(i.title)}</div>
      <div class="settings-note">${escHtml(t(`tab.serve-a-te.kind.${i.kind}`, null, ''))}${i.since ? ` · ${escHtml(agoText(i.since * 1000))}` : ''}</div>
    </span>
    ${dest ? `<button type="button" class="btn btn-sm" data-ny-open="${escHtml(i.id)}">${escHtml(t('tab.serve-a-te.open'))}</button>` : ''}
  </div>`;
}

function view(d) {
  let h = `<div class="settings-section"><div class="settings-title">${escHtml(t('tab.serve-a-te.title'))}</div>`;
  if (!d.items.length) h += empty(t('tab.serve-a-te.empty'));
  else h += d.items.map(rowHtml).join('');
  if (d.more) h += `<div class="settings-note">${escHtml(t('tab.serve-a-te.more', { n: d.more }))}</div>`;
  if (d.degraded.length) h += `<div class="settings-note settings-err">${escHtml(t('tab.serve-a-te.degraded', { sources: d.degraded.map(s => t(`tab.serve-a-te.source.${s}`, null, s)).join(', ') }))}</div>`;
  return h + '</div>';
}

let last = null;

async function paint() {
  root.innerHTML = spinner();
  try {
    last = await load();
    root.innerHTML = view(last);
  } catch (e) {
    root.innerHTML = classifyError(e) === 'error'
      ? `<div class="settings-note settings-err">${escHtml(t('tab.serve-a-te.error', { message: errMessage(e) }))}</div>`
      : empty(t('tab.serve-a-te.off'));
  }
}

export async function init(el) {
  root = el;
  el.onclick = async ev => {
    const b = ev.target.closest('[data-ny-open]');
    const item = b && last && last.items.find(x => x.id === b.dataset.nyOpen);
    const dest = item && destination(item);
    if (!dest) return;
    if (dest.conversation) (await import('./chat.js')).openLater({ conversation: dest.conversation });
    else if (dest.view) (await import('./chat.js')).openLater({ view: dest.view });
    if (dest.section) { try { localStorage.setItem('sb-set-section', dest.section); } catch { /* private mode */ } }
    if (dest.studio) { try { sessionStorage.setItem('sb-studio-link', JSON.stringify({ sub: dest.studio })); } catch { /* private mode: the chat opens as usual */ } }
    state.section = dest.section || '';
    showTab(dest.tab);
  };
  await paint();
}

export async function refresh() { if (root) await paint(); }
