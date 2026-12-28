// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, "Versions" dialog for one file: the older contents (revision, date, size) and a restore. Restoring asks first and
 * says that the current content stays as a version. The server decides who may; every interpolation goes through escHtml.
 */
import { t } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import * as M from './model.js';
import * as V from './versions-model.js';

async function call(url, opts = {}) {
  try {
    const r = await fetch(url, opts);
    const body = r.status === 204 ? null : await r.json().catch(() => null);
    return { ok: r.ok, status: r.status, body, code: body?.error?.code || '' };
  } catch { return { ok: false, status: 0, body: null, code: '' }; }
}

/** The dialog for `item` (`{ id, name }`) of `space`. `opts.canRestore` shows the restore buttons; `opts.onDone` runs after a restore. */
export function openVersions(space, item, opts = {}) {
  const dlg = document.createElement('dialog');
  dlg.className = 'ef-dlg';
  dlg.setAttribute('aria-labelledby', 'ef-vr-title');
  dlg.innerHTML = `<div class="ef-lk"><h2 id="ef-vr-title">${escHtml(t('tab.files.ver_title', { name: item.name }))}</h2>
    <p class="ef-err" id="ef-vr-err" role="alert" hidden></p>
    <p class="ef-note">${escHtml(t('tab.files.ver_note'))}</p>
    <div id="ef-vr-list" aria-live="polite"><div class="ef-empty">${escHtml(t('tab.files.loading'))}</div></div>
    <div class="ef-dlg-act"><button type="button" data-close>${escHtml(t('tab.files.close'))}</button></div></div>`;
  document.body.appendChild(dlg);
  const $ = id => dlg.querySelector(`#${id}`);
  let versions = [], dead = false;
  const say = r => { const e = $('ef-vr-err'); e.hidden = !r; e.textContent = r ? t(V.errorKey(r.status, r.code)) : ''; };
  const close = () => { dead = true; try { dlg.close(); } catch { /* already closed */ } dlg.remove(); };
  dlg.addEventListener('cancel', e => { e.preventDefault(); close(); });

  function draw() {
    if (!versions.length) { $('ef-vr-list').innerHTML = `<div class="ef-empty">${escHtml(t('tab.files.ver_none'))}</div>`; return; }
    const rowsHtml = versions.map(v => `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(t('tab.files.ver_rev', { rev: v.rev }))}</span>
        <span class="ef-meta">${escHtml(V.stamp(v.ts))} · ${escHtml(M.fmtSize(v.size))}</span></div>
      ${opts.canRestore ? `<div class="ef-acts"><button type="button" data-restore="${escHtml(String(v.id))}">${escHtml(t('tab.files.ver_restore'))}</button></div>` : ''}</li>`).join('');
    $('ef-vr-list').innerHTML = `<ul class="ef-list">${rowsHtml}</ul>`;
  }

  async function load() {
    const r = await call(V.versionsUrl(space, item.id));
    if (dead) return;
    if (!r.ok) { $('ef-vr-list').innerHTML = `<div class="ef-empty">${escHtml(t(V.errorKey(r.status, r.code)))}</div>`; return; }
    versions = V.readVersions(r.body);
    draw();
  }

  /** The question: nothing changes until the person says yes. */
  function ask(v) {
    $('ef-vr-list').innerHTML = `<p>${escHtml(t('tab.files.ver_confirm', { rev: v.rev, date: V.stamp(v.ts) }))}</p>
      <div class="ef-acts"><button type="button" data-yes="${escHtml(String(v.id))}">${escHtml(t('tab.files.ver_yes'))}</button><button type="button" data-no>${escHtml(t('tab.files.ver_no'))}</button></div>`;
    $('ef-vr-list').querySelector('[data-no]').focus();
  }

  dlg.addEventListener('click', async e => {
    if (e.target.closest('[data-close]')) return close();
    const rs = e.target.closest('button[data-restore]');
    if (rs) { const v = versions.find(x => String(x.id) === rs.dataset.restore); if (v) ask(v); return; }
    if (e.target.closest('button[data-no]')) { say(null); draw(); return; }
    const yes = e.target.closest('button[data-yes]');
    if (yes) {
      yes.disabled = true;
      const r = await call(V.restoreUrl(space, yes.dataset.yes), { method: 'POST' });
      if (dead) return;
      if (!r.ok) { say(r); load(); return; }
      toast(t('tab.files.ver_restored'));
      if (opts.onDone) opts.onDone();
      close();
    }
  });
  dlg.showModal();
  load();
  return { close };
}
