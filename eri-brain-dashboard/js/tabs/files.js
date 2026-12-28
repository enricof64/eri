// SPDX-License-Identifier: MPL-2.0
/**
 * «File» section: the door to ERI Files (files.html), the archive of documents. The Files page is a page of its own (it takes over
 * the whole window and has no shell), so the section does not mount it: it says whether the server answers, lists the spaces
 * and offers the link. Nothing is redirected: the section id is remembered by the shell (`sb-tab`) and a redirect would bounce the
 * person on every later visit.
 */
import { escHtml, icon } from '../ui.js';
import { t } from '../i18n.js';
import { FILES_PAGE, SPACES_URL, entryState } from './files-entry-model.js';

let root = null;
let seq = 0;

async function probe() {
  try {
    const r = await fetch(SPACES_URL, { headers: { Accept: 'application/json' } });
    const body = r.ok ? await r.json().catch(() => null) : null;
    return entryState(r.status, body);
  } catch { return entryState(0, null); }
}

export async function init(el) {
  root = el;
  const my = ++seq;
  root.innerHTML = `<section class="card" aria-labelledby="fe-title">
    <h2 id="fe-title">${icon('folder_open')} ${escHtml(t('tab.filesentry.title'))}</h2>
    <p>${escHtml(t('tab.filesentry.lead'))}</p>
    <div id="fe-body" aria-live="polite"><p class="empty">${escHtml(t('tab.filesentry.loading'))}</p></div></section>`;
  const st = await probe();
  if (my !== seq || !root) return;
  const body = root.querySelector('#fe-body');
  if (!body) return;
  if (st.kind === 'ready' || st.kind === 'empty') {
    const namesHtml = st.kind === 'ready' ? `<p>${escHtml(t('tab.filesentry.spaces', { count: st.names.length, names: st.names.join(', ') }))}</p>` : `<p>${escHtml(t('tab.filesentry.no_space'))}</p>`;
    body.innerHTML = `${namesHtml}<p><a class="btn btn--primary" href="${escHtml(FILES_PAGE)}" target="_blank" rel="noopener">${escHtml(t('tab.filesentry.open'))}</a></p>`;
  } else {
    body.innerHTML = `<p class="empty">${escHtml(t(st.kind === 'denied' ? 'tab.filesentry.denied' : 'tab.filesentry.unavailable'))}</p>`;
  }
}

export function refresh() { if (root) init(root); }
