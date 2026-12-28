// SPDX-License-Identifier: MPL-2.0
/**
 * The tools of the contacts page that work on the WHOLE address book (not on one person): "Export all contacts", which
 * saves every contact of the person as a vCard 4.0 file or a CSV file that any contacts app can import (the route
 * `GET /v1/crm/export`; nothing is stored in the browser, the file is built from the answer and offered as a download), and
 * "Import vCard" (`import.js`: preview first, nothing written until the person confirms).
 *
 * `call(path, opts)` and `save(name, mime, text)` are injected so a test needs neither network nor a document.
 */
import { openImport } from './import.js';

/** The text of a label, safe inside HTML (this module must load without a document). */
const escHtml = (v) => String(v).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const KINDS = {
  vcf: { key: 'tab.crm.export_vcf', mime: 'text/vcard;charset=utf-8', field: 'vcf' },
  csv: { key: 'tab.crm.export_csv', mime: 'text/csv;charset=utf-8', field: 'csv' },
};

export const exportPath = (user) => '/v1/crm/export' + (user ? '?user_id=' + encodeURIComponent(user) : '');

/** `contacts-<person>-<day>.vcf`: only letters, digits, `-` and `_` of the person, whatever the server sent. */
export function fileName(user, day, kind) {
  const who = String(user || '').replace(/[^A-Za-z0-9_-]/g, '') || 'me';
  const d = /^\d{4}-\d{2}-\d{2}$/.test(String(day || '')) ? day : 'export';
  return `contacts-${who}-${d}.${kind === 'csv' ? 'csv' : 'vcf'}`;
}

export function exportHtml(t) {
  return `<div class="cr-tools-row" role="group" aria-label="${escHtml(t('tab.crm.export_group'))}">`
    + `<span class="cr-tools-label">${escHtml(t('tab.crm.export_all'))}</span>`
    + Object.entries(KINDS).map(([k, v]) => `<button type="button" class="cr-btn cr-btn--sm" data-tool-export="${escHtml(k)}">${escHtml(t(v.key))}</button>`).join('')
    + `<button type="button" class="cr-btn cr-btn--sm" data-tool-import="1">${escHtml(t('tab.crm.import_vcard'))}</button>`
    + '</div>';
}

/** Offer a text as a file in the browser (the default `save`). */
export function saveText(name, mime, text, doc = globalThis.document, urlApi = globalThis.URL) {
  const blob = new Blob([text], { type: mime });
  const url = urlApi.createObjectURL(blob);
  const a = doc.createElement('a');
  a.href = url; a.download = name; a.rel = 'noopener';
  doc.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => urlApi.revokeObjectURL(url), 10000);
}

/**
 * Draw the tools into `host` and answer their clicks. `h` = {t, user(), call, toast, err, save?}.
 * Returns {destroy}.
 */
export function mountTools(host, h) {
  const save = h.save || saveText;
  host.innerHTML = exportHtml(h.t);
  host.hidden = false;
  let busy = false;
  const onClick = async (e) => {
    if (e.target.closest('[data-tool-import]')) {
      if (h.modal) openImport({ ...h, done: h.onImported });
      return;
    }
    const b = e.target.closest('[data-tool-export]');
    if (!b || busy) return;
    const kind = b.dataset.toolExport;
    if (!KINDS[kind]) return;
    busy = true; b.disabled = true;
    try {
      const r = await h.call(exportPath(h.user()), {});
      const text = r && typeof r[KINDS[kind].field] === 'string' ? r[KINDS[kind].field] : '';
      if (!text) throw new Error('empty');
      save(fileName(h.user(), r.generated_on, kind), KINDS[kind].mime, text);
      h.toast(h.t('tab.crm.export_done', { count: r.count || 0 }));
    } catch (err) {
      h.toast(h.t('tab.crm.export_failed', { message: h.err ? h.err(err) : String(err && err.message || err) }));
    } finally { busy = false; b.disabled = false; }
  };
  host.addEventListener('click', onClick);
  return { destroy() { host.removeEventListener('click', onClick); host.innerHTML = ''; } };
}
