// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Why is an old source still listed under «Indexed sources»? A pure model (tested in tests/rag-source-health.test.mjs).
 *
 * The list is built from the index rows, so a source whose connector was switched off keeps appearing as long as its
 * documents exist. This only LABELS that; it removes nothing. Deleting a source from the index is a service-only API.
 */
export const STALE_DAYS = 3;
const DAY = 86400000;
/** Written by ERI itself (wikilib pushes pages as they change), not by a connector: no sync to be late. */
export const NATIVE_SOURCES = new Set(['wiki', 'digest', 'monica-photo-link']);

const ms = v => { const x = Date.parse(v || ''); return Number.isFinite(x) ? x : 0; };

/**
 * @param {{src:string, lastIndexed?:string, status?:object|null, overview?:object|null, now?:number}} a
 * `status`: row of /rag/ingest-status; `overview`: row of /v1/ingest/overview (owner only, may be null).
 * @returns {null | {kind:'stale', days:number} | {kind:'disconnected', days:number}}
 */
export function sourceHealth({ src, lastIndexed = '', status = null, overview = null, now = Date.now() }) {
  if (NATIVE_SOURCES.has(src)) return null;
  if (overview && overview.scope === 'derived' && overview.kind === 'derivato') return null;
  const ref = Math.max(ms(status && status.updated_at), ms(overview && overview.last_completed_at)) || ms(lastIndexed);
  const days = ref ? Math.max(0, Math.floor((now - ref) / DAY)) : 0;
  const idx = ms(lastIndexed);
  const idxDays = idx ? Math.floor((now - idx) / DAY) : days;
  // A catalogue connector that never reported a run, or a source no connector knows (a test import, a retired
  // connector): nothing feeds it any more.
  if (overview && (overview.kind === 'altro' || (overview.configured === false && !status))) {
    return { kind: 'disconnected', days: idxDays };
  }
  // The connector runs but cannot reach its service, and nothing new has landed for days.
  if (status && status.status && status.status !== 'complete' && idxDays >= STALE_DAYS) {
    return { kind: 'disconnected', days: idxDays };
  }
  if (days >= STALE_DAYS) return { kind: 'stale', days };
  return null;
}
