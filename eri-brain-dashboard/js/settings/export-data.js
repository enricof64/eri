// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Memoria → «Esporta i miei dati»: the ZIP of everything ERI holds about the signed-in person
 * (GET /v1/me/export on eri-brain-api, already reachable through /api/). The server only answers a person signed in
 * through the identity door, so on the local address or while acting as someone else it refuses and we say why.
 */
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { sect } from './core.js';
import { exportErrorKey, fileName, sizeText } from './export-data-model.js';

export function mountExportData(host) {
  if (!host) return;
  host.innerHTML = sect(t('tab.sistema.mydata.title'),
    `<div class="settings-note">${escHtml(t('tab.sistema.mydata.intro'))}</div>`
    + '<div class="settings-row settings-row--center">'
    + `<button type="button" class="btn btn-sm" data-mydata="go">${escHtml(t('tab.sistema.mydata.go'))}</button></div>`
    + `<div class="settings-note" data-mydata-state role="status" aria-live="polite">${escHtml(t('tab.sistema.mydata.note'))}</div>`);
  const btn = host.querySelector('[data-mydata="go"]');
  const state = host.querySelector('[data-mydata-state]');
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    state.textContent = t('tab.sistema.mydata.working');
    try {
      // not api(): that one always reads JSON, and this answer is a ZIP
      const res = await fetch('/api/v1/me/export', { credentials: 'same-origin', cache: 'no-store' });
      if (!res.ok) {
        const key = exportErrorKey(res.headers.get('X-Error-Code') || '', res.status);
        state.textContent = key ? t(key) : t('tab.sistema.mydata.failed', { status: res.status });
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = fileName(res.headers.get('Content-Disposition')); a.rel = 'noopener';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      state.textContent = t('tab.sistema.mydata.done', { size: sizeText(blob.size) });
      toast(t('tab.sistema.mydata.started'));
    } catch (e) {
      state.textContent = t('tab.sistema.mydata.failed', { status: 0 });
    } finally { btn.disabled = false; }
  });
}
