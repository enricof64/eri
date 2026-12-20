// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files: draws the JSON the server makes of an Office document (`/preview`, `X-Preview-Kind: office`).
 * The server sends text, structure and the PLACE of pictures only (never markup, links or images): this turns
 * it into HTML with every piece of document text through escHtml.
 */
import { escHtml } from '../ui.js';

/** `0 -> A`, `26 -> AA`. */
export function colName(i) {
  let n = Math.max(0, i | 0) + 1, s = '';
  while (n > 0) { const r = (n - 1) % 26; s = String.fromCharCode(65 + r) + s; n = Math.floor((n - 1) / 26); }
  return s;
}

function tableHtml(b, t) {
  const sheet = b.name != null;
  const rows = Array.isArray(b.rows) ? b.rows : [];
  const width = rows.reduce((m, r) => Math.max(m, Array.isArray(r) ? r.length : 0), 0);
  const thsHtml = Array.from({ length: width }, (_, i) => `<th>${escHtml(colName(i))}</th>`).join('');
  const headHtml = sheet ? `<thead><tr><th></th>${thsHtml}</tr></thead>` : '';
  const bodyHtml = rows.map((r, ri) => {
    const cells = Array.isArray(r) ? r : [];
    const tdsHtml = Array.from({ length: width }, (_, i) => `<td>${escHtml(String(cells[i] ?? ''))}</td>`).join('');
    const numHtml = sheet ? `<th scope="row">${escHtml(String(ri + 1))}</th>` : '';
    return `<tr>${numHtml}${tdsHtml}</tr>`;
  }).join('');
  const capHtml = sheet ? `<caption>${escHtml(String(b.name))}</caption>` : '';
  const moreHtml = (b.more_rows ? `<p class="ef-note">${escHtml(t('tab.files.office_more_rows'))}</p>` : '')
    + (b.more_cols ? `<p class="ef-note">${escHtml(t('tab.files.office_more_cols'))}</p>` : '');
  return `<div class="ef-tblwrap"><table class="ef-tbl">${capHtml}${headHtml}<tbody>${bodyHtml}</tbody></table></div>${moreHtml}`;
}

/** The HTML of a document description. `t` is the i18n function. */
export function officeToHtml(doc, t) {
  const blocks = Array.isArray(doc?.blocks) ? doc.blocks : [];
  let html = '', list = false;
  const closeList = () => { if (list) { html += '</ul>'; list = false; } };
  for (const b of blocks) {
    if (b.t === 'item') {
      if (!list) { html += '<ul class="ef-li">'; list = true; }
      html += `<li>${escHtml(String(b.text ?? ''))}</li>`;
      continue;
    }
    closeList();
    if (b.t === 'heading') {
      const lv = Math.min(6, Math.max(3, 2 + (Number(b.level) | 0)));
      const tag = `h${lv}`; // a number clamped to 3..6, never document text
      html += `<${tag}>${escHtml(String(b.text ?? ''))}</${tag}>`;
    } else if (b.t === 'para') html += `<p>${escHtml(String(b.text ?? ''))}</p>`;
    else if (b.t === 'table') html += tableHtml(b, t);
    else if (b.t === 'slide') html += `<h3 class="ef-slide">${escHtml(t('tab.files.office_slide', { n: Number(b.n) | 0 }))}</h3>`;
    else if (b.t === 'image') html += `<p class="ef-imgph">${escHtml(t('tab.files.office_image'))}</p>`;
  }
  closeList();
  if (doc?.truncated) html += `<p class="ef-note">${escHtml(t('tab.files.office_cut'))}</p>`;
  return html || `<p class="ef-note">${escHtml(t('tab.files.office_empty'))}</p>`;
}
