// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The project hub rows (SPEC §809): «Chat · N», «Wiki · N» and «Brain» for ANY project page. One component, one
 * server answer (`GET /v1/app/projects/{pr_id}/rows`, counted as the caller), so the Work page, the Chat project page
 * (after PR #950) and the Brain view draw the same rows. A kind the server did not enable arrives as `null` and has
 * no row at all; a count of 0 is shown (the kind exists, the person reads nothing of it).
 *
 * No copies and no ids invented here: every link carries `(project id, section)` and the receiving page re-checks access.
 */
import { rowsFrom, PROJECT_ID_RE } from './hub-model.js';
import { assist } from '../chat/client.js';
import { escHtml, icon } from '../ui.js';
import { t } from '../i18n.js';

export async function loadRows(pid) {
  if (!PROJECT_ID_RE.test(pid || '')) return [];
  try { return rowsFrom(await assist(`/v1/app/projects/${pid}/rows`, { space: false })); } catch { return []; }
}

export function rowsHtml(rows) {
  if (!rows.length) return '';
  const label = r => (r.id === 'chat' ? t('nwiki.row_chat', { n: String(r.count) })
    : r.id === 'wiki' ? t('nwiki.row_wiki', { n: String(r.count) }) : t('nwiki.row_brain'));
  const ico = { chat: 'chat', wiki: 'menu_book', brain: 'psychology' };
  return `<nav class="nw-rows" aria-label="${escHtml(t('nwiki.rows_label'))}">${rows.map(r =>
    `<a class="nw-row-link" href="${escHtml(r.href)}">${icon(ico[r.id], { size: 16 })}<span>${escHtml(label(r))}</span></a>`).join('')}</nav>`;
}

/** Fill `el` with the rows of project `pid` (best effort: a failure leaves it empty). */
export async function mountRows(el, pid) {
  if (!el) return;
  const rows = await loadRows(pid);
  el.innerHTML = rowsHtml(rows);
}
