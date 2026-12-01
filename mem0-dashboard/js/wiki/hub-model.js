// SPDX-License-Identifier: AGPL-3.0-only
/** Pure part of the project hub rows (SPEC §809): no DOM, no fetch. */

export const PROJECT_ID_RE = /^pr_[0-9A-HJKMNP-TV-Z]{26}$/;

/** Rows to draw, from the server answer: [{id, label key, count|null, href}]. Pure. */
export function rowsFrom(answer) {
  const pid = answer && answer.project_id;
  if (!PROJECT_ID_RE.test(pid || '')) return [];
  const rows = answer.rows || {};
  const links = answer.links || {};
  const out = [];
  if (rows.chat !== null && rows.chat !== undefined) out.push({ id: 'chat', count: rows.chat, href: links.chat || `/chat.html?p=${pid}` });
  if (rows.wiki !== null && rows.wiki !== undefined) out.push({ id: 'wiki', count: rows.wiki, href: links.wiki || `/wiki?project=${pid}` });
  if (rows.brain) out.push({ id: 'brain', count: null, href: links.web || `/?tab=progetti` });
  return out;
}

/** `/chat.html?p=pr_…` and `/wiki?project=pr_…`: the project id a page was opened for, validated. */
export function projectFromUrl(search) {
  const q = new URLSearchParams(String(search || ''));
  const v = q.get('p') || q.get('project') || '';
  return PROJECT_ID_RE.test(v) ? v : '';
}

