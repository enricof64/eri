// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Chat → Cronologia: how long the chat history is kept, the export of all of it and the import of an
 * export. Same routes the apps use (history/routes.py); personal space only, like the server.
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { sect } from './core.js';
import { exportFileName, importCounts, MAX_DAYS, MAX_IMPORT_BYTES, normalizeSettings, parseRetention, readImport } from './history-settings-model.js';

const note = key => `<div class="settings-note">${escHtml(t(key))}</div>`;

function saveFile(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = name; a.rel = 'noopener';
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

function draw(host, s) {
  const hint = s.custom ? t('tab.sistema.history.custom') : t('tab.sistema.history.default', { n: s.defaultDays });
  host.innerHTML = sect(t('tab.sistema.history.title'),
    note('tab.sistema.history.intro')
    + '<div class="settings-row settings-row--center">'
    + `<label class="settings-key settings-key--auto" for="hist-days">${escHtml(t('tab.sistema.history.keep_for'))}</label>`
    + `<input id="hist-days" class="search-input" style="max-width:100px" type="number" inputmode="decimal" min="0" max="${escHtml(MAX_DAYS)}" step="1"`
    + ` value="${escHtml(s.custom ? s.days : '')}" placeholder="${escHtml(s.defaultDays)}" aria-describedby="hist-days-hint">`
    + `<span class="settings-note">${escHtml(t('tab.sistema.history.days'))}</span>`
    + `<button type="button" class="btn btn-sm" data-hist="save">${escHtml(t('tab.sistema.history.save'))}</button></div>`
    + `<div class="settings-note" id="hist-days-hint">${escHtml(hint)} ${escHtml(t('tab.sistema.history.zero'))}</div>`
    + '<div class="settings-row settings-row--center">'
    + `<button type="button" class="btn btn-sm" data-hist="export">${escHtml(t('tab.sistema.history.export'))}</button></div>`
    + note('tab.sistema.history.export_note')
    + '<div class="settings-row settings-row--center">'
    + `<label class="settings-key settings-key--auto" for="hist-file">${escHtml(t('tab.sistema.history.import'))}</label>`
    + '<input id="hist-file" type="file" accept="application/json,.json" data-hist="file">'
    + `<button type="button" class="btn btn-sm" data-hist="import" disabled>${escHtml(t('tab.sistema.history.import_do'))}</button></div>`
    + `<div class="settings-note" data-hist-state role="status" aria-live="polite">${escHtml(t('tab.sistema.history.import_note'))}</div>`);
}

export async function mountHistorySettings(host) {
  if (!host) return;
  let s;
  try {
    s = normalizeSettings(await assist('/v1/history/settings', { space: false }));
  } catch (e) {
    host.innerHTML = sect(t('tab.sistema.history.title'),
      `<div class="empty settings-err">${escHtml(t('tab.sistema.history.error', { message: errMessage(e) }))}</div>`);
    return;
  }
  draw(host, s);
  const state = host.querySelector('[data-hist-state]');
  const fileEl = host.querySelector('[data-hist="file"]');
  const importBtn = host.querySelector('[data-hist="import"]');
  let picked = null;
  const say = text => { state.textContent = text; };

  host.querySelector('[data-hist="save"]').addEventListener('click', async () => {
    const r = parseRetention(host.querySelector('#hist-days').value);
    if (!r.ok) { toast(t('tab.sistema.history.invalid', { max: MAX_DAYS })); return; }
    try {
      await assist('/v1/history/settings', { method: 'PUT', body: { retention_days: r.value }, space: false });
      toast(t('tab.sistema.history.saved'));
    } catch (e) { toast(errMessage(e)); }
    mountHistorySettings(host);       // the server's view, also after a refusal
  });

  host.querySelector('[data-hist="export"]').addEventListener('click', async ev => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    try {
      const res = await assist('/v1/history/export', { raw: true, space: false });
      saveFile(await res.blob(), exportFileName());
      toast(t('tab.sistema.history.exported'));
    } catch (e) { toast(errMessage(e)); }
    btn.disabled = false;
  });

  fileEl.addEventListener('change', async () => {
    picked = null; importBtn.disabled = true;
    const f = fileEl.files && fileEl.files[0];
    if (!f) { say(t('tab.sistema.history.import_note')); return; }
    if (f.size > MAX_IMPORT_BYTES) { say(t('tab.sistema.history.too_big')); return; }
    const r = readImport(await f.text());
    if (!r.ok) { say(t(`tab.sistema.history.bad_${r.reason}`)); return; }
    picked = r.doc;
    importBtn.disabled = false;
    say(t('tab.sistema.history.ready', { count: r.conversations }));
  });

  importBtn.addEventListener('click', async () => {
    if (!picked) return;
    importBtn.disabled = true;
    say(t('tab.sistema.history.importing'));
    try {
      const c = importCounts(await assist('/v1/history/import', { method: 'POST', body: picked, space: false }));
      say(t('tab.sistema.history.imported', { conversations: c.conversations, messages: c.messages }));
      picked = null; fileEl.value = '';
    } catch (e) {
      say(errMessage(e));
      importBtn.disabled = false;
    }
  });
}
