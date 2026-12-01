// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Project folders in the web chat (docs/brain-assist/SPEC.md §21) — the pure
 * part: path normalisation, folder chips, the folder-picker state machine,
 * file-list helpers and citations. No DOM here, so that `node --test` covers
 * it (tests/project-folders.test.mjs); the DOM lives in project-folders-ui.js.
 *
 * Every name and path comes from a Nextcloud account, i.e. it is untrusted
 * text: these helpers never build markup, the UI escapes what it renders.
 */

export const PROVIDER = 'nextcloud';
/** Server folders (SPEC §21.10): read-only, for their allowed owner only. */
export const LOCAL = 'local';
export const PROVIDERS = [PROVIDER, LOCAL];
const ICONS = { nextcloud: '☁️', local: '🖥️' };
/** Icon of a provider in chips, tabs and the picker. */
export const providerIcon = p => ICONS[p] || ICONS[PROVIDER];
export const MAX_FOLDERS = 5;
export const PATH_MAX = 500;

/** `/A/B` from anything the user or the server wrote: `/` separators, no
 *  empty / `.` / `..` segments, no control characters. Invalid -> ''. */
export function normPath(raw) {
  const s = String(raw ?? '');
  if (/[\u0000-\u001f\u007f]/.test(s)) return '';
  const segs = s.split(/[/\\]+/).map(x => x.trim()).filter(Boolean);
  if (segs.some(x => x === '.' || x === '..')) return '';
  const out = '/' + segs.join('/');
  return out.length > PATH_MAX ? '' : out;
}

/** Parent of a normalised path (`/` has none: null). */
export function parentPath(path) {
  const p = normPath(path) || '/';
  if (p === '/') return null;
  const i = p.lastIndexOf('/');
  return i <= 0 ? '/' : p.slice(0, i);
}

/** Last segment, or `/` for the root. */
export function baseName(path) {
  const p = normPath(path) || '/';
  return p === '/' ? '/' : p.slice(p.lastIndexOf('/') + 1);
}

/** Breadcrumb segments: [{name, path}] from the root. */
export function crumbs(path) {
  const p = normPath(path) || '/';
  const out = [{ name: '/', path: '/' }];
  if (p === '/') return out;
  let acc = '';
  for (const seg of p.slice(1).split('/')) {
    acc += '/' + seg;
    out.push({ name: seg, path: acc });
  }
  return out;
}

/** Case- and accent-insensitive key (the server's rule for folder names). */
export function fold(s) {
  return String(s ?? '').normalize('NFKD').replace(/[̀-ͯ]/g, '')
    .replace(/\s+/g, ' ').trim().toLowerCase();
}

/** The project's folders as the API wants them: valid, deduplicated, capped. */
export function cleanFolders(list) {
  const out = [];
  const seen = new Set();
  for (const f of Array.isArray(list) ? list : []) {
    const path = normPath(typeof f === 'string' ? f : f?.path);
    const provider = (typeof f === 'object' && f?.provider) || PROVIDER;
    if (!path || !PROVIDERS.includes(provider) || (provider === LOCAL && path === '/')) continue;
    const k = provider + ':' + fold(path);
    if (seen.has(k)) continue;
    seen.add(k);
    out.push({ provider, path });
    if (out.length >= MAX_FOLDERS) break;
  }
  return out;
}

export function addFolder(list, path, provider = PROVIDER) {
  return cleanFolders([...(list || []), { provider, path }]);
}
export function removeFolder(list, path, provider) {
  const k = fold(normPath(path));
  return cleanFolders(list).filter(f => fold(f.path) !== k || (provider && f.provider !== provider));
}
/** Index of the first Nextcloud folder (answers are saved there), or -1. */
export const firstNextcloud = list => cleanFolders(list).findIndex(f => f.provider === PROVIDER);
export const hasFolders = project => cleanFolders(project?.knowledge_folders).length > 0;

/**
 * Folders a chat works with (SPEC §21.11): its project's, then its own, each
 * with `origin` ('project' | 'conversation'). `own` overrides the
 * conversation's list (a new chat's folders, kept until it is created).
 */
export function mergedFolders(project, conv, own) {
  const out = [];
  const seen = new Set();
  const groups = [['project', project && !project.system ? project.knowledge_folders : []],
                  ['conversation', own !== undefined ? own : conv?.knowledge_folders]];
  for (const [origin, list] of groups) {
    for (const f of cleanFolders(list)) {
      const k = f.provider + ':' + fold(f.path);
      if (seen.has(k)) continue;
      seen.add(k);
      out.push({ ...f, origin });
    }
  }
  return out;
}

/** Where the files of a scope live: `{kind: 'project'|'conversation', id}`. */
export function scopeOf(kind, id) {
  return { kind: kind === 'conversation' ? 'conversation' : 'project', id: String(id || '') };
}

/** Chip label: the last segment, with the full path as the title. */
export function folderChip(f) {
  const path = normPath(f?.path) || '/';
  const provider = PROVIDERS.includes(f?.provider) ? f.provider : PROVIDER;
  return { label: baseName(path), title: path, path, provider, icon: providerIcon(provider) };
}

// ── folder picker ───────────────────────────────────────────────────────────
// State: {owner, path, parent, folders, q, results, loading, error, configured}.
// The UI dispatches actions and performs the request the reducer asks for
// (`need`: {path, q} or null); responses come back as `loaded` / `failed`.

export function pickerInit(owner, start = '/', provider = PROVIDER) {
  const path = normPath(start) || '/';
  // providers = the configured ones; known = every source the server offers,
  // configured or not (the picker shows Nextcloud with «how to connect it»);
  // auto = still free to move to the first configured source by itself.
  return { owner: owner || '', provider, providers: [PROVIDER], known: [PROVIDER], auto: true,
           path, parent: parentPath(path),
           folders: [], q: '', results: null, loading: true, error: null, configured: true,
           need: { path, q: '' }, seq: 1 };
}

/** The sources of the picker as tabs: [{id, configured, active}]. */
export function providerTabs(s) {
  const known = s.known?.length ? s.known : s.providers;
  return known.map(id => ({ id, configured: s.providers.includes(id), active: id === s.provider }));
}

/** After a listing: the source to move to by itself (the asked one is not
 *  configured, another is), or null. Only before the user picks a tab. */
export function autoProvider(s) {
  if (!s.auto || s.providers.includes(s.provider) || !s.providers.length) return null;
  return s.providers[0];
}

export function pickerReduce(s, a) {
  switch (a.type) {
    case 'browse': {
      const path = normPath(a.path) || '/';
      return { ...s, path, parent: parentPath(path), q: '', results: null, loading: true,
               error: null, need: { path, q: '' }, seq: s.seq + 1 };
    }
    case 'provider': {
      if (!PROVIDERS.includes(a.provider) || a.provider === s.provider) return { ...s, need: null };
      return pickerReduce({ ...s, provider: a.provider, configured: true, auto: !!a.auto },
                          { type: 'browse', path: '/' });
    }
    case 'up':
      return s.parent === null ? { ...s, need: null } : pickerReduce(s, { type: 'browse', path: s.parent });
    case 'search': {
      const q = String(a.q ?? '').trim();
      if (!q) return { ...s, q: '', results: null, loading: false, need: null, seq: s.seq + 1 };
      return { ...s, q, loading: true, error: null, need: { path: s.path, q }, seq: s.seq + 1 };
    }
    case 'loaded': {
      if (a.seq !== undefined && a.seq !== s.seq) return { ...s, need: null };   // stale answer
      const d = a.data || {};
      const valid = Array.isArray(d.providers) ? d.providers.filter(p => PROVIDERS.includes(p?.id)) : null;
      const providers = valid ? valid.filter(p => p.configured !== false).map(p => p.id) : s.providers;
      const known = valid && valid.length ? valid.map(p => p.id) : s.known;
      s = { ...s, providers: valid ? providers : s.providers, known };
      const folders = (d.folders || []).map(f => ({ name: String(f.name ?? baseName(f.path)),
                                                    path: normPath(f.path) }))
        .filter(f => f.path);
      if (d.configured === false) {
        return { ...s, configured: false, folders: [], results: null, loading: false, need: null };
      }
      if (s.q) return { ...s, results: folders, loading: false, need: null };
      const path = normPath(d.path) || s.path;
      return { ...s, path, parent: d.parent === undefined ? parentPath(path) : (d.parent === null ? null : normPath(d.parent)),
               folders: sortByName(folders), loading: false, need: null };
    }
    case 'failed':
      if (a.seq !== undefined && a.seq !== s.seq) return { ...s, need: null };
      return { ...s, loading: false, error: a.code || 'error', need: null };
    default:
      return s;
  }
}

/** What the picker lists now: search results when searching, else the children. */
export const pickerItems = s => (s.q ? (s.results || []) : s.folders);

/** Query string of `GET /v1/history/folders` for a `need`. */
export function pickerQuery(owner, need, provider = PROVIDER) {
  const p = new URLSearchParams();
  if (owner) p.set('owner', owner);
  if (provider && provider !== PROVIDER) p.set('provider', provider);
  p.set('path', need?.path || '/');
  if (need?.q) p.set('q', need.q);
  return p.toString();
}

export function sortByName(list) {
  return [...list].sort((a, b) => fold(a.name).localeCompare(fold(b.name)));
}

// ── project files ───────────────────────────────────────────────────────────

/** Whether the Second Brain has a file's text (SPEC §21.9):
 *  {key: indexed|stale|not_indexed, date: 'YYYY-MM-DD'} or null (folders,
 *  server files, an older server that does not say). */
export function indexBadge(entry) {
  const st = entry?.index?.status;
  if (!['indexed', 'stale', 'not_indexed'].includes(st)) return null;
  return { key: st, date: String(entry.index.indexed_at || '').slice(0, 10) };
}

/** Directories first, then by name; size/mime normalised. */
export function sortEntries(entries) {
  return [...(entries || [])].map(e => ({ ...e, name: String(e.name ?? baseName(e.path)),
                                          is_dir: !!e.is_dir }))
    .sort((a, b) => (a.is_dir === b.is_dir ? fold(a.name).localeCompare(fold(b.name)) : (a.is_dir ? -1 : 1)));
}

export function fmtBytes(n) {
  const v = Number(n);
  if (!Number.isFinite(v) || v < 0) return '';
  if (v < 1024) return `${v} B`;
  if (v < 1024 * 1024) return `${Math.round(v / 1024)} KB`;
  if (v < 1024 * 1024 * 1024) return `${(v / 1024 / 1024).toFixed(1)} MB`;
  return `${(v / 1024 / 1024 / 1024).toFixed(1)} GB`;
}

const INLINE_IMAGES = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp']);
/** The raw endpoint serves these inline (SPEC §21.3); SVG never. */
export const inlineImage = mime => INLINE_IMAGES.has(String(mime || '').split(';')[0].trim().toLowerCase());
export const isPdf = mime => String(mime || '').split(';')[0].trim().toLowerCase() === 'application/pdf';

/** URL of a folder endpoint of a scope (`scopeOf(…)`, or a project id). */
export function scopeUrl(scope, sub, params = {}) {
  const sc = typeof scope === 'string' ? scopeOf('project', scope) : scope;
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') q.set(k, String(v));
  const qs = q.toString();
  const base = sc.kind === 'conversation' ? 'conversations' : 'projects';
  return `/v1/history/${base}/${encodeURIComponent(sc.id)}${sub ? '/' + sub : ''}${qs ? '?' + qs : ''}`;
}

/** URL of a project endpoint with a `path` (and optional extra params). */
export const projectUrl = (pid, sub, params = {}) => scopeUrl(scopeOf('project', pid), sub, params);

/** Only http(s) links are followed (a `javascript:` link from a server is not). */
export function safeLink(url) {
  const s = String(url || '').trim();
  return /^https?:\/\//i.test(s) ? s : '';
}

// ── citations ───────────────────────────────────────────────────────────────

/** `[{title, path, link?}]` -> chips: deduplicated by path, capped. */
export function citationChips(list, max = 8) {
  const out = [];
  const seen = new Set();
  for (const c of Array.isArray(list) ? list : []) {
    const path = c?.path ? normPath(c.path) : '';
    const title = String(c?.title || (path ? baseName(path) : '')).trim();
    if (!title) continue;
    const key = path ? (c?.provider || PROVIDER) + ':' + fold(path) : 't:' + fold(title);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ title, path, link: safeLink(c?.link), provider: PROVIDERS.includes(c?.provider) ? c.provider : PROVIDER });
    if (out.length >= max) break;
  }
  return out;
}

// ── reindex status ──────────────────────────────────────────────────────────

/** Should the UI keep polling `GET …/reindex`? */
export const reindexPolling = st => st?.status === 'running';

/** What to say about a reindex status: {state: ''|running|done|error, vars}. */
export function reindexLabel(st) {
  const s = st?.status || 'idle';
  if (s === 'done') {
    return { state: 'done', vars: { queued: st.queued || 0, unchanged: st.unchanged || 0,
                                    skipped: (st.skipped || []).length } };
  }
  return { state: s === 'running' || s === 'error' ? s : '', vars: {} };
}
