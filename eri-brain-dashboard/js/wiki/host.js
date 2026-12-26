// SPDX-License-Identifier: MPL-2.0
/**
 * The wiki's transport (SPEC §806.2 `WikiHost`): REST on `/assist/v1/wiki/…` (brain-assist proxies to
 * eri-brain-api, same cookie as the chat), with the ETag/If-Match contract of §806.6.
 *
 * Own `fetch`, not `assist()`: every page write must send `If-Match`, and `assist()` has no way to pass it.
 * Errors carry `status`, `code` and the server's `extra` (a 412 brings the current page).
 */
import { BASE } from '../chat/client.js';

export class WikiError extends Error {
  constructor(status, code, message, extra) {
    super(message || code || `HTTP ${status}`);
    this.status = status; this.code = code || ''; this.extra = extra || {};
  }
}

/** `path` starts with `/v1/wiki/…`. Resolves `{data, etag}`; JSON in and out, a Blob goes as it is. */
export async function wassist(path, { method, body, ifMatch, signal, blob } = {}) {
  const isBlob = typeof Blob !== 'undefined' && body instanceof Blob;
  const headers = {};
  if (body !== undefined && !isBlob) headers['Content-Type'] = 'application/json';
  if (ifMatch !== undefined && ifMatch !== null) headers['If-Match'] = `"${ifMatch}"`;
  let res;
  try {
    res = await fetch(BASE + path, { method: method || (body !== undefined ? 'POST' : 'GET'), headers, signal,
      credentials: 'same-origin', body: body === undefined ? undefined : (isBlob ? body : JSON.stringify(body)) });
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    throw new WikiError(0, 'network', 'network');
  }
  if (res.status === 204) return { data: null, etag: '' };
  if (blob && res.ok) return { data: await res.blob(), etag: '' };
  let data = null;
  try { data = await res.json(); } catch { /* an empty or non-JSON body */ }
  if (!res.ok) {
    const e = (data && data.error) || {};
    const { error, ...extra } = data || {};
    throw new WikiError(res.status, e.code, e.message, extra);
  }
  return { data, etag: res.headers.get('ETag') || '' };
}

const q = (o) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o || {})) if (v !== undefined && v !== null && v !== '') p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : '';
};

/** The calls the view makes, one place, so the allowlist test and the contract test read them. */
export const api = {
  status: () => wassist('/v1/wiki/status').then(r => r.data),
  wikis: () => wassist('/v1/wiki/wikis').then(r => r.data.wikis),
  createWiki: (b) => wassist('/v1/wiki/wikis', { body: b }).then(r => r.data),
  tree: (space, slug) => wassist(`/v1/wiki/wikis/${encodeURIComponent(space)}/${slug}/tree`).then(r => r.data.tree),
  pages: (o) => wassist(`/v1/wiki/pages${q(o)}`).then(r => r.data.pages),
  page: (id) => wassist(`/v1/wiki/page/${id}`).then(r => r.data),
  createPage: (b) => wassist('/v1/wiki/pages', { body: b }).then(r => r.data),
  savePage: (id, rev, b) => wassist(`/v1/wiki/page/${id}`, { method: 'PUT', body: b, ifMatch: rev }).then(r => r.data),
  movePage: (id, b) => wassist(`/v1/wiki/page/${id}/move`, { body: b }).then(r => r.data),
  duplicatePage: (id, b) => wassist(`/v1/wiki/page/${id}/duplicate`, { body: b || {} }).then(r => r.data),
  deletePage: (id) => wassist(`/v1/wiki/page/${id}`, { method: 'DELETE' }),
  render: (id) => wassist(`/v1/wiki/page/${id}/render`).then(r => r.data),
  backlinks: (id) => wassist(`/v1/wiki/page/${id}/backlinks`).then(r => r.data.backlinks),
  outgoing: (id) => wassist(`/v1/wiki/page/${id}/outgoing`).then(r => r.data.links),
  mentions: (id) => wassist(`/v1/wiki/page/${id}/mentions`).then(r => r.data.mentions),
  linkMention: (id, target, text) => wassist(`/v1/wiki/page/${id}/link-mention`, { body: { target, text } }).then(r => r.data),
  versions: (id) => wassist(`/v1/wiki/page/${id}/versions`).then(r => r.data.versions),
  diff: (id, from, to) => wassist(`/v1/wiki/page/${id}/diff${q({ from, to })}`).then(r => r.data),
  restoreVersion: (id, vid) => wassist(`/v1/wiki/page/${id}/versions/${vid}/restore`, { body: {} }).then(r => r.data),
  trash: (space, slug) => wassist(`/v1/wiki/wikis/${encodeURIComponent(space)}/${slug}/trash`).then(r => r.data.pages),
  purgePage: (id) => wassist(`/v1/wiki/page/${id}/purge`, { method: 'DELETE' }),
  restorePage: (id) => wassist(`/v1/wiki/page/${id}/restore`, { body: {} }).then(r => r.data),
  templates: (space, slug) => wassist(`/v1/wiki/wikis/${encodeURIComponent(space)}/${slug}/templates`).then(r => r.data.templates),
  daily: (space, slug, date) => wassist(`/v1/wiki/wikis/${encodeURIComponent(space)}/${slug}/daily${q({ date })}`, { body: {} }).then(r => r.data),
  search: (o) => wassist(`/v1/wiki/search${q(o)}`).then(r => r.data.hits),
  exportZip: (space, slug) => wassist(`/v1/wiki/wikis/${encodeURIComponent(space)}/${slug}/export`, { blob: true }).then(r => r.data),
  importZip: (space, slug, file, dry) => wassist(`/v1/wiki/wikis/${encodeURIComponent(space)}/${slug}/import${q({ dry_run: dry ? 1 : '' })}`, { body: file }).then(r => r.data),
  uploadAsset: (space, slug, file, filename) => wassist(`/v1/wiki/wikis/${encodeURIComponent(space)}/${slug}/assets${q({ filename })}`, { body: file }).then(r => r.data),
  shareView: (space, slug) => wassist(`/v1/wiki/wikis/${encodeURIComponent(space)}/${slug}/share`).then(r => r.data),
  sharePreview: (space, slug, b) => wassist(`/v1/wiki/wikis/${encodeURIComponent(space)}/${slug}/share/preview`, { body: b }).then(r => r.data),
  shareGrant: (space, slug, member, role) => wassist(`/v1/wiki/wikis/${encodeURIComponent(space)}/${slug}/share/members/${encodeURIComponent(member)}`, { method: 'PUT', body: { role } }).then(r => r.data),
  shareRevoke: (space, slug, member) => wassist(`/v1/wiki/wikis/${encodeURIComponent(space)}/${slug}/share/members/${encodeURIComponent(member)}`, { method: 'DELETE' }).then(r => r.data),
  projectSummary: (pid) => wassist(`/v1/wiki/projects/${pid}/summary`).then(r => r.data),
};
