// SPDX-License-Identifier: MPL-2.0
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

/**
 * Folder tree of the WebDAV documents. The doc_id of a Nextcloud document is the WebDAV href
 * (`/remote.php/dav/files/<account>/<path>`): the account is read from the href itself, never written in the code.
 * @param {{doc_id?:string}[]} list
 */
export const NC_PREFIX_RE = /^\/remote\.php\/dav\/files\/[^/]+\//;
const NC_ACCOUNT_RE = /^\/remote\.php\/dav\/files\/([^/]+)\//;
const NC_HEAD_RE = /^\/remote\.php\/dav\/files\//;
export function ncTree(list) {
  const accounts = new Set();
  for (const doc of list) { const m = NC_ACCOUNT_RE.exec(doc.doc_id || ''); if (m) accounts.add(m[1]); }
  const keep = accounts.size > 1;   // two accounts: their folders must not merge, the account is the first level
  const rootNode = { folders: {}, files: [] };
  for (const doc of list) {
    const id = doc.doc_id || '';
    const path = id.replace(keep ? NC_HEAD_RE : NC_PREFIX_RE, '');
    const parts = path.split('/').filter(Boolean);
    const name = parts.pop() || path;
    let node = rootNode;
    for (const part of parts) {
      node.folders[part] = node.folders[part] || { folders: {}, files: [] };
      node = node.folders[part];
    }
    node.files.push({ name, doc });
  }
  return rootNode;
}
