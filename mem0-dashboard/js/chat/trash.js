// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The 30-day trash (SPEC §74) — pure logic, no DOM: the rows of the «Cestino»
 * dialog (js/chat/trash-ui.js) for chats and, in a work space, tickets and
 * their comments. Tested in tests/trash.test.mjs.
 */

const DAY_MS = 86400 * 1000;

/** An epoch (seconds, as brain-assist sends) or an ISO string → ms; NaN on garbage. */
export function toMs(v) {
  if (v === null || v === undefined || v === '') return NaN;
  if (typeof v === 'number') return v * 1000;
  return new Date(v).getTime();
}

/** Whole days left before the purge (0 = today), or null when unknown. */
export function daysLeft(purgeAfter, nowMs = Date.now()) {
  const at = toMs(purgeAfter);
  if (!Number.isFinite(at)) return null;
  return Math.max(0, Math.ceil((at - nowMs) / DAY_MS));
}

/** The rows of a chat trash answer (GET /v1/history/trash). */
export function chatRows(d) {
  return ((d && Array.isArray(d.results)) ? d.results : [])
    .filter(r => r && typeof r.id === 'string')
    .map(r => ({ kind: 'chat', id: r.id, title: String(r.title || ''), purgeAfter: r.purge_after,
                 deletedAt: r.deleted_at }));
}

/** The rows of a ticket trash answer (GET /v1/spaces/{sid}/trash). */
export function ticketRows(d) {
  return ((d && Array.isArray(d.items)) ? d.items : [])
    .filter(r => r && typeof r.id === 'string' && (r.kind === 'ticket' || r.kind === 'comment'))
    .map(r => r.kind === 'ticket'
      ? { kind: 'ticket', id: r.id, title: `${r.key || ''} ${r.title || ''}`.trim(),
          purgeAfter: r.purge_after, deletedAt: r.deleted_at }
      : { kind: 'comment', id: r.id, title: `${r.ticket_key || ''} · ${r.excerpt || ''}`.trim(),
          purgeAfter: r.purge_after, deletedAt: r.deleted_at });
}

/** REST calls of a row: [restore, delete forever]. Ids go through encodeURIComponent. */
export function routes(row, spaceId) {
  const id = encodeURIComponent(row.id);
  if (row.kind === 'chat') return { restore: `/v1/history/trash/${id}/restore`, purge: `/v1/history/trash/${id}` };
  const sid = encodeURIComponent(spaceId || '');
  return { restore: `/v1/spaces/${sid}/trash/${id}/restore`, purge: `/v1/spaces/${sid}/trash/${id}` };
}
