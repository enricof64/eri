// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The read-only file browser of a project's local folder and of an ERI Code
 * session's workspace (docs/brain-assist/SPEC.md §147) — the pure part: the
 * URLs, the breadcrumb, the entries as shown, what a file's preview is. No DOM
 * here (tests/code-files.test.mjs); the DOM is code-files-ui.js.
 *
 * Every name and path comes from the server's disk: untrusted text. These
 * helpers never build markup; the UI escapes what it renders.
 */
import { fmtBytes, inlineImage } from './project-folders.js';

export { fmtBytes };

/** The server's preview cap (CODE_BROWSE_PREVIEW_KB, default 1 MB): above it,
 *  only «Scarica» (the server answers 413 anyway). */
export const PREVIEW_MAX = 1024 * 1024;
export const PATH_MAX = 1000;

const PROJECT_RX = /^pr_[0-9A-HJKMNP-TV-Z]{26}$/;
const SESSION_RX = /^[0-9a-f]{6,64}$/;
const SPACE_RX = /^ws_[0-9A-HJKMNP-TV-Z]{26}$/;

/** `{kind: 'project'|'session', id, space, folder}` or null for an id the
 *  routes would not accept (nothing is fetched then). */
export function sourceOf({ project, session, space, folder } = {}) {
  const sp = SPACE_RX.test(String(space || '')) ? String(space) : '';
  if (project && PROJECT_RX.test(String(project))) {
    return { kind: 'project', id: String(project), space: sp, folder: String(folder || '') };
  }
  if (session && SESSION_RX.test(String(session))) return { kind: 'session', id: String(session), space: sp, folder: '' };
  return null;
}

/** A relative path inside the tree: `/` separators, no empty / `.` / `..`
 *  segments, no control characters, no leading slash. Invalid → ''. */
export function normRel(raw) {
  const s = String(raw ?? '');
  if (/[\u0000-\u001f\u007f]/.test(s) || s.length > PATH_MAX) return '';
  const segs = s.split('/').filter(x => x && x !== '.');
  if (segs.some(x => x === '..')) return '';
  return segs.join('/');
}

export function parentRel(path) {
  const p = normRel(path);
  const i = p.lastIndexOf('/');
  return i < 0 ? '' : p.slice(0, i);
}

export function baseRel(path) {
  const p = normRel(path);
  return p.slice(p.lastIndexOf('/') + 1);
}

function query(params) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') q.set(k, String(v));
  const s = q.toString();
  return s ? '?' + s : '';
}

function prefix(src) {
  const kind = src.kind === 'project' ? 'projects' : 'sessions';
  return `/v1/code/${kind}/${encodeURIComponent(src.id)}`;
}

/** The listing of one folder (`path` relative, '' = the root). */
export function listUrl(src, path = '') {
  if (!src) return '';
  return prefix(src) + '/files' + query({ path: normRel(path), folder: src.folder, space: src.space });
}

/** One file: `mode` preview|download. `?space=` keeps a plain link (an
 *  `<img>`, an `<a download>`) inside a work space it cannot send a header to. */
export function fileUrl(src, path, mode = 'download') {
  const p = normRel(path);
  if (!src || !p) return '';
  return prefix(src) + '/file' + query({ path: p, mode: mode === 'preview' ? 'preview' : 'download',
    folder: src.folder, space: src.space });
}

/** Breadcrumb: [{name, path}] from the tree's root (labelled `rootName`). */
export function crumbs(path, rootName) {
  const out = [{ name: rootName || '/', path: '' }];
  let acc = '';
  for (const seg of normRel(path).split('/').filter(Boolean)) {
    acc = acc ? acc + '/' + seg : seg;
    out.push({ name: seg, path: acc });
  }
  return out;
}

/** The entries as shown: folders first, then by name (case-insensitive);
 *  a malformed one is dropped. */
export function entriesView(entries) {
  return (Array.isArray(entries) ? entries : [])
    .filter(e => e && typeof e.name === 'string' && e.name && normRel(e.path))
    .map(e => ({ name: e.name, path: normRel(e.path), dir: e.kind === 'dir', size: Number(e.size) || 0,
      modified: Number(e.modified) || 0, mime: String(e.mime || ''), locked: !!e.locked,
      ignored: !!e.ignored, link: !!e.link }))
    .sort((a, b) => (a.dir === b.dir ? a.name.toLowerCase().localeCompare(b.name.toLowerCase()) : (a.dir ? -1 : 1)));
}

const MD = /\.(md|markdown|mdown)$/i;

/** What opening a file shows: `locked` (never served), `image` (inline),
 *  `markdown` (rendered), `text` (code / plain), `large` (only «Scarica»). */
export function previewKind(e) {
  if (!e || e.dir) return '';
  if (e.locked) return 'locked';
  if (e.size > PREVIEW_MAX) return 'large';
  if (inlineImage(e.mime)) return 'image';
  if (MD.test(e.name)) return 'markdown';
  return 'text';
}

const LANG = {
  js: 'js', mjs: 'js', cjs: 'js', ts: 'ts', tsx: 'tsx', jsx: 'jsx', py: 'python', sh: 'sh', bash: 'sh',
  zsh: 'sh', sql: 'sql', go: 'go', rs: 'rust', java: 'java', kt: 'kotlin', kts: 'kotlin', c: 'c', h: 'c',
  cpp: 'cpp', hpp: 'cpp', cs: 'cs', swift: 'swift', dart: 'dart', php: 'php', css: 'css', scss: 'scss',
  less: 'less', json: 'json', yaml: 'yaml', yml: 'yaml', toml: 'toml', ini: 'ini', gradle: 'kotlin',
};

/** The highlighting language of a file name ('' = plain). */
export function langOf(name) {
  const n = String(name || '');
  if (/^(Dockerfile|Makefile)$/i.test(n)) return n.toLowerCase();
  const m = /\.([A-Za-z0-9]+)$/.exec(n);
  return (m && LANG[m[1].toLowerCase()]) || '';
}

/** `YYYY-MM-DD HH:MM` (local time) of an epoch in seconds; '' when unknown. */
export function fmtModified(sec) {
  const v = Number(sec);
  if (!Number.isFinite(v) || v <= 0) return '';
  const d = new Date(v * 1000);
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** The sentence of an error of these routes (a translation key). */
export function errorKey(e) {
  const c = String((e && e.code) || '');
  if (c === 'browse.locked') return 'work.files.err.locked';
  if (c === 'browse.too_large' || (e && e.status === 413)) return 'work.files.err.too_large';
  if (c === 'browse.binary' || (e && e.status === 415)) return 'work.files.err.binary';
  if (c === 'code.no_folder') return 'work.files.no_folder';
  if (c === 'code.not_configured') return 'work.files.err.not_configured';
  if (e && e.status === 404) return 'work.files.err.not_found';
  return '';
}
