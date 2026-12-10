// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «Google Drive» inside Settings → Connections → Google (SPEC §862), for every linked Google account of THIS person.
 * Reuses the account (no second sign-in): «Allow ERI to read this Drive» asks Google for the one new permission
 * (incremental consent, read only). Then the person links Drive folders (a pasted link, or the picker), optionally
 * to a project, sees when each last synced and what went wrong, and can unlink a folder or stop Drive access.
 * ERI only reads; nothing is ever written to Drive. No token ever reaches the browser.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast, agoText } from '../ui.js';
import { t } from '../i18n.js';
import { PENDING_KEY } from './google-connect-model.js';
import { driveMode, folderRef, folderStatus, projectSlug } from './google-drive-model.js';

const enc = encodeURIComponent;
const OPTS = { space: false };
const E = escHtml;
const k = s => 'tab.sistema.google.drive.' + s;

function btn(act, key, cls) {
  return '<button class="btn btn-sm' + (cls ? ' ' + cls : '') + '" data-drv="' + act + '">' + E(t(k(key))) + '</button>';
}

function folderRow(f) {
  const s = folderStatus(f);
  const bits = [t(k('status.' + s.key))];
  if (f.last_sync) bits.push(agoText(f.last_sync));
  if (s.key === 'ok') bits.push(t(k('files'), { n: f.files, m: f.indexed }));
  return '<div class="set-form-row" data-folder="' + E(f.folder_id) + '" style="flex-wrap:wrap;align-items:center">'
    + '<span class="settings-strong">' + E(f.name || f.folder_id) + '</span>'
    + (f.project ? ' <span class="badge">' + E(f.project) + '</span>' : '')
    + '<span class="settings-note" role="status" style="margin:0">' + E(bits.join(' · ')) + '</span>'
    + '<button class="btn btn-sm" data-drv="unlink" data-folder="' + E(f.folder_id) + '">' + E(t(k('unlink'))) + '</button></div>';
}

function block(acc) {
  const mode = driveMode(acc);
  let h = '<div class="settings-note"><strong>' + E(t(k('title'))) + '</strong> ' + E(t(k('intro'))) + '</div>';
  if (mode === 'reconnect') return h;                                     // the account's own «Reconnect» comes first
  if (mode === 'off') {
    const missing = acc.drive && acc.drive.enabled === false && acc.drive.granted;
    return h + '<div class="set-form-row">' + btn('allow', missing ? 'allow_again' : 'allow', 'btn-primary') + '</div>';
  }
  const rows = (acc.drive_folders || []).map(folderRow).join('')
    || '<div class="settings-note">' + E(t(k('no_folders'))) + '</div>';
  h += '<div data-folders>' + rows + '</div>'
    + '<div class="set-form-row" style="flex-wrap:wrap">'
    + '<input type="text" class="input" data-drv-ref maxlength="300" placeholder="' + E(t(k('ref_ph'))) + '" aria-label="' + E(t(k('ref_ph'))) + '">'
    + '<input type="text" class="input" data-drv-project maxlength="64" placeholder="' + E(t(k('project_ph'))) + '" aria-label="' + E(t(k('project_ph'))) + '">'
    + btn('link', 'link', 'btn-primary') + btn('browse', 'browse') + '</div>'
    + '<div class="settings-note" data-picker hidden></div>'
    + '<div class="set-form-row">' + btn('stop', 'stop') + '</div>'
    + '<div class="settings-note">' + E(t(k('read_only'))) + '</div>';
  return h;
}

/** Markup of the block for one account (a placeholder in the account card; `mountDrive` wires it). */
export function driveBlockHtml(acc) {
  return '<div data-drive="' + E(acc.id) + '" style="margin-top:8px">' + block(acc) + '</div>';
}

async function pick(box, who, accId, parent) {
  const slot = box.querySelector('[data-picker]');
  const d = await api(`/v1/users/${enc(who.user_id)}/google/accounts/${enc(accId)}/drive/folders?parent=${enc(parent)}`, OPTS);
  slot.innerHTML = (parent !== 'root' ? '<button class="btn btn-sm" data-drv="pick-up">' + E(t(k('top'))) + '</button> ' : '')
    + (d.folders.length ? d.folders.map(f => '<div class="set-form-row" style="margin:2px 0">'
      + '<span>' + E(f.name) + '</span>'
      + '<button class="btn btn-sm" data-drv="pick-open" data-id="' + E(f.id) + '">' + E(t(k('open'))) + '</button>'
      + '<button class="btn btn-sm btn-primary" data-drv="pick-use" data-id="' + E(f.id) + '" data-name="' + E(f.name) + '">' + E(t(k('use'))) + '</button></div>').join('')
      : E(t(k('no_subfolders'))))
    + (d.more ? '<div>' + E(t(k('more'))) + '</div>' : '');
  slot.hidden = false;
}

/** Wire every `[data-drive]` block of `el`. `redraw` re-renders the whole Google card. */
export function mountDrive(el, who, redraw) {
  el.addEventListener('click', async e => {
    const b = e.target.closest('[data-drv]');
    const box = b && b.closest('[data-drive]');
    if (!b || !box) return;
    const accId = box.dataset.drive, act = b.dataset.drv;
    const base = `/v1/users/${enc(who.user_id)}/google/accounts/${enc(accId)}`;
    b.disabled = true;
    try {
      if (act === 'allow') {
        const d = await api(`/v1/users/${enc(who.user_id)}/google/connect`, { ...OPTS, body: { account_id: accId, features: ['drive_readonly'] } });
        try { sessionStorage.setItem(PENDING_KEY, JSON.stringify({ state: d.state })); } catch { /* private window */ }
        location.href = d.url;                                            // Google's consent screen: only the Drive permission
        return;
      }
      if (act === 'link' || act === 'pick-use') {
        const refEl = box.querySelector('[data-drv-ref]');
        if (act === 'pick-use') refEl.value = b.dataset.id;
        const ref = folderRef(refEl.value);
        const project = projectSlug(box.querySelector('[data-drv-project]').value);
        if (!ref) { toast(t(k('bad_ref'))); return; }
        if (project === null) { toast(t(k('bad_project'))); return; }
        await api(`${base}/drive/folders`, { ...OPTS, body: { folder: ref, project } });
        toast(t(k('linked')));
      } else if (act === 'unlink') {
        await api(`${base}/drive/folders/${enc(b.dataset.folder)}`, { ...OPTS, method: 'DELETE' });
        toast(t(k('unlinked')));
      } else if (act === 'stop') {
        await api(`${base}/drive`, { ...OPTS, method: 'DELETE' });
        toast(t(k('stopped')));
      } else if (act === 'browse' || act === 'pick-up') {
        await pick(box, who, accId, 'root');
        return;
      } else if (act === 'pick-open') {
        await pick(box, who, accId, b.dataset.id);
        return;
      }
      await redraw();
    } catch (err) {
      toast(t('tab.sistema.google.error', { message: errMessage(err) }));
    } finally {
      if (b.isConnected) b.disabled = false;
    }
  });
}
