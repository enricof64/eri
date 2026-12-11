// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Artifacts of the web chat — pure state and helpers (no DOM, no fetch), so
 * they run in node for the unit tests. The DOM side is artifacts-panel.js.
 *
 * Contract: docs/brain-assist/SPEC.md §18 — refs `{id, version, type, title,
 * language?}` arrive on history messages (`messages[].artifacts`), as the
 * WebSocket event `artifact {turn_id, artifact}` and in `done.artifacts`; the
 * list with versions comes from `GET /v1/history/conversations/{id}/artifacts`.
 *
 * SECURITY: the preview is the server's viewer document (`…/render`, served
 * with `CSP: sandbox allow-scripts`, no network) inside an iframe whose sandbox
 * is `allow-scripts` and nothing else — never `allow-same-origin` (with it the
 * artifact's script could reach this page, its cookies and the chat API),
 * never popups, forms, top navigation or modals. The only messages a frame
 * may send are those of an OpenUI card (card-channel.js: a frozen follow-up,
 * a frozen action, its height), each checked against the frame that sent it.
 */

export const TYPES = ['html', 'svg', 'mermaid', 'markdown', 'code', 'chart', 'pdf', 'docx', 'xlsx', 'pptx', 'file', 'ui', 'map'];

/** Binary artifacts (SPEC §81): a preview card and Download, no source view. */
/** `file` (SPEC §867): any other file `send_file` hands over, with its own name and a Download button. */
export const BINARY_TYPES = ['pdf', 'docx', 'xlsx', 'pptx', 'file'];

/** The ONLY sandbox the preview frame ever gets. */
export const IFRAME_SANDBOX = 'allow-scripts';

export const ICONS = {
  html: '⌘', svg: '◇', mermaid: '⎇', markdown: '¶', code: '</>', chart: '▤', pdf: '⎙', docx: '⎙', xlsx: '⎙', pptx: '⎙', file: '⇩', ui: '▦', map: '⌖',
};

/** Language for the source view's highlighter, per type. */
export function sourceLang(type, language) {
  if (type === 'code') return language || '';
  return { html: 'html', svg: 'xml', markdown: 'markdown', chart: 'json', mermaid: '', ui: 'json', map: 'json' }[type] || '';
}

/** Translated label of a type (literal keys, so the i18n linter sees them). */
export function typeLabel(type, t) {
  switch (type) {
    case 'html': return t('tab.chat.artifacts.type.html');
    case 'svg': return t('tab.chat.artifacts.type.svg');
    case 'mermaid': return t('tab.chat.artifacts.type.mermaid');
    case 'markdown': return t('tab.chat.artifacts.type.markdown');
    case 'code': return t('tab.chat.artifacts.type.code');
    case 'chart': return t('tab.chat.artifacts.type.chart');
    case 'pdf': return t('tab.chat.artifacts.type.pdf');
    case 'docx': return t('tab.chat.artifacts.type.docx');
    case 'xlsx': return t('tab.chat.artifacts.type.xlsx');
    case 'pptx': return t('tab.chat.artifacts.type.pptx');
    case 'file': return t('tab.chat.artifacts.type.file');
    case 'ui': return t('tab.chat.artifacts.type.ui');
    default: return t('tab.chat.artifacts.type.other');
  }
}

/** A well-formed ref, or null (defensive: refs come from the network). */
export function cleanRef(r) {
  if (!r || typeof r !== 'object') return null;
  const id = String(r.id || '');
  const version = Number(r.version || r.latest_version || 0);
  if (!/^art_[0-9a-f]{6,32}$/.test(id) || !Number.isInteger(version) || version < 1) return null;
  const type = TYPES.includes(r.type) ? r.type : 'code';
  const out = {
    id, version, type,
    title: String(r.title || '').slice(0, 120),
    language: r.language ? String(r.language).slice(0, 24) : null,
  };
  // SPEC §867: a file handed over by `send_file` carries its real name, size and whether it has a card image
  if (BINARY_TYPES.includes(type) && typeof r.filename === 'string' && r.filename.trim()) {
    out.filename = cleanName(r.filename);
    const size = Number(r.size);
    if (Number.isFinite(size) && size >= 0) out.size = Math.floor(size);
    if (typeof r.mime === 'string' && /^[a-z0-9][a-z0-9.+-]*\/[a-z0-9][a-z0-9.+-]*$/i.test(r.mime)) out.mime = r.mime.slice(0, 100).toLowerCase();
    out.preview = r.preview === true;
  }
  return out;
}

/** A name from the network as one clean line: no path, no control or bidi characters, at most 120 characters. */
export function cleanName(n) {
  return String(n || '').replace(/\\/g, '/').split('/').pop()
    .replace(/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/g, '').replace(/\s+/g, ' ').trim().slice(0, 120);
}

/** The file extension (lower case, at most 5 characters), '' when there is none. */
export function fileExt(name) {
  const m = /\.([A-Za-z0-9]{1,5})$/.exec(String(name || ''));
  return m ? m[1].toLowerCase() : '';
}

const IMAGE_EXT = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'heic', 'heif', 'avif', 'bmp']);

/** What a file card draws for a file: 'image' and 'pdf' have a card image when the server made one, 'other' only an icon. */
export function fileKind(r) {
  const mime = String((r && r.mime) || '');
  const ext = fileExt(r && (r.filename || r.title));
  if (mime === 'application/pdf' || r.type === 'pdf' || ext === 'pdf') return 'pdf';
  if ((mime.startsWith('image/') && mime !== 'image/svg+xml') || IMAGE_EXT.has(ext)) return 'image';
  return 'other';
}

/** The card of one file ref (SPEC §867), or null when the ref is not a named file. `fmt`: bytes → «1.2 MB». */
export function fileCard(r, fmt) {
  if (!r || !BINARY_TYPES.includes(r.type) || !r.filename) return null;
  const ext = fileExt(r.filename);
  return {
    id: r.id, version: r.version, name: r.filename, ext: ext ? ext.toUpperCase() : 'FILE',
    kind: fileKind(r), size: Number.isFinite(r.size) ? (fmt ? fmt(r.size) : String(r.size)) : '',
    thumb: r.preview === true,
  };
}

/** «1.2 MB» for a byte count (the file cards; no locale: the unit is the same everywhere). */
export function fmtSize(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return '';
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(n < 10240 ? 1 : 0) + ' KB';
  return (n / 1024 / 1024).toFixed(1) + ' MB';
}

export function previewUrl(base, id, version, variant = 'full') {
  return `${base}/v1/artifacts/${enc(id)}/preview?version=${Number(version)}&variant=${variant === 'thumb' ? 'thumb' : 'full'}`;
}

/** Refs of a message (history) — at most one per artifact, latest version. */
export function messageRefs(m) {
  const out = new Map();
  for (const r of (m && Array.isArray(m.artifacts) ? m.artifacts : [])) {
    const c = cleanRef(r);
    if (c && (!out.has(c.id) || out.get(c.id).version < c.version)) out.set(c.id, c);
  }
  return [...out.values()];
}

const enc = encodeURIComponent;

export function renderUrl(base, id, version, { theme = 'light', lang = 'en' } = {}) {
  const th = theme === 'dark' ? 'dark' : 'light';
  const lg = /^[a-z]{2}$/.test(lang) ? lang : 'en';
  return `${base}/v1/artifacts/${enc(id)}/render?version=${Number(version)}&theme=${th}&lang=${lg}`;
}

export function downloadUrl(base, id, version) {
  return `${base}/v1/artifacts/${enc(id)}/download?version=${Number(version)}`;
}

export function contentPath(id, version) {
  return `/v1/artifacts/${enc(id)}?version=${Number(version)}`;
}

// ── «Manda a ERI Code» (SPEC §145) ──────────────────────────────────────────
const ART_ID_RX = /^art_[0-9a-f]{1,32}$/;
const PROJECT_ID_RX = /^[A-Za-z0-9_-]{1,64}$/;

/** A well-formed artifact id, else ''. */
export function artifactId(x) {
  const s = String(x || '');
  return ART_ID_RX.test(s) ? s : '';
}

/**
 * The Brain project of a conversation ('' = the chat is in no project): its
 * work fields (`conv.project.brain_project_id`), else its chat folder's link.
 */
export function chatBrainProject(conv, folders) {
  if (!conv) return '';
  const own = conv.project && conv.project.brain_project_id;
  const folder = conv.project_id ? (folders || []).find(f => f && f.id === conv.project_id) : null;
  const pid = String(own || (folder && folder.brain_project_id) || '');
  return PROJECT_ID_RX.test(pid) ? pid : '';
}

/** The first message of the new ERI Code session: the person finishes it. */
export function codeTaskText(t, a) {
  const title = String((a && a.title) || '').replace(/\s+/g, ' ').trim().slice(0, 120);
  return t('tab.chat.artifacts.to_code_task', { title: title || artifactId(a && a.id), id: artifactId(a && a.id) });
}

/**
 * The folder of the new-session form for that project: a work row names its
 * project; a personal one is found from the project's checkout (`GET
 * /v1/code/projects/{id}/checkout`). null = the person picks it.
 */
export function folderFor(rows, projectId, checkout) {
  const list = rows || [];
  if (!projectId) return null;
  const byProject = list.find(r => r && r.project_id === projectId);
  if (byProject) return byProject.path;
  const path = checkout && (checkout.mode === 'worktree' || checkout.mode === 'direct') ? checkout.path : '';
  const byPath = path ? list.find(r => r && r.path === path) : null;
  return byPath ? byPath.path : null;
}

/** The file fields of a clean ref (none for every other artifact), to merge into an item. */
function fileFields(r) {
  return r.filename ? { filename: r.filename, size: r.size, mime: r.mime, preview: r.preview } : {};
}

/**
 * Panel state of ONE conversation: the artifacts known so far (tabs, in
 * creation order), the active one, the version shown of each, preview/code.
 */
export class ArtifactPanelState {
  constructor() { this.reset(null); }

  reset(conversationId) {
    this.conversationId = conversationId || null;
    this.items = new Map();       // id → {id, type, title, language, latest, versions:[{version,…}]|null}
    this.order = [];
    this.active = null;
    this.shown = new Map();       // id → version shown
    this.mode = 'preview';        // 'preview' | 'code'
    this.open = false;
    this.full = false;
  }

  /** Switch conversation: everything about the previous one is dropped. */
  setConversation(cid) {
    if ((cid || null) !== this.conversationId) this.reset(cid);
  }

  /** Learn about a version (message ref or live event). Returns the item. */
  add(ref) {
    const r = cleanRef(ref);
    if (!r) return null;
    let it = this.items.get(r.id);
    if (!it) {
      it = { id: r.id, type: r.type, title: r.title, language: r.language, latest: r.version, versions: null, ...fileFields(r) };
      this.items.set(r.id, it);
      this.order.push(r.id);
    } else if (r.version >= it.latest) {
      Object.assign(it, { type: r.type, title: r.title || it.title, language: r.language, latest: r.version }, fileFields(r));
    }
    if (it.versions && !it.versions.some(v => v.version === r.version)) {
      it.versions.push({ version: r.version, title: r.title, type: r.type });
      it.versions.sort((a, b) => a.version - b.version);
    }
    return it;
  }

  /** The list from `GET …/artifacts` (authoritative versions). */
  load(list) {
    for (const a of Array.isArray(list) ? list : []) {
      const it = this.add({ ...a, version: a.latest_version });
      if (it && Array.isArray(a.versions)) {
        it.versions = a.versions
          .filter(v => Number.isInteger(v.version) && v.version >= 1)
          .map(v => ({ version: v.version, title: String(v.title || ''), type: v.type,
            size: v.size, created_at: v.created_at, filename: v.filename || '', mime: v.mime || '' }))
          .sort((x, y) => x.version - y.version);
        // SPEC §867: the latest version of a sent file names the file (a reload has no message ref to say it)
        const last = it.versions.find(v => v.version === it.latest);
        if (last && last.filename && BINARY_TYPES.includes(it.type)) {
          it.filename = cleanName(last.filename); it.size = last.size; it.mime = last.mime || it.mime;
        }
      }
    }
  }

  /** Open the panel on an artifact (default: its latest version). */
  show(id, version) {
    const it = this.items.get(id);
    if (!it) return false;
    this.active = id;
    this.shown.set(id, Number(version) || it.latest);
    this.open = true;
    return true;
  }

  /** A NEW version arrived (live): follow it if that artifact is shown or nothing is. */
  follow(ref) {
    const it = this.add(ref);
    if (!it) return false;
    // an OpenUI card is drawn inside its message: it never opens the panel by itself
    if ((!this.open && it.type !== 'ui') || (this.open && this.active === it.id)) {
      this.show(it.id, it.latest);
      return true;
    }
    return false;
  }

  close() { this.open = false; this.full = false; }

  current() {
    if (!this.active) return null;
    const it = this.items.get(this.active);
    return it ? { ...it, version: this.shown.get(it.id) || it.latest } : null;
  }

  versionsOf(id) {
    const it = this.items.get(id);
    if (!it) return [];
    if (it.versions && it.versions.length) return it.versions.map(v => v.version);
    return Array.from({ length: it.latest }, (_, i) => i + 1);
  }

  setVersion(v) {
    const c = this.current();
    if (!c) return false;
    const n = Number(v);
    if (!this.versionsOf(c.id).includes(n)) return false;
    this.shown.set(c.id, n);
    return true;
  }

  /** Step to the previous/next version (dir = -1 | +1). */
  step(dir) {
    const c = this.current();
    if (!c) return false;
    const vs = this.versionsOf(c.id);
    const i = vs.indexOf(c.version) + dir;
    return i >= 0 && i < vs.length ? this.setVersion(vs[i]) : false;
  }

  tabs() { return this.order.map(id => this.items.get(id)); }
}

/** Panel width after a drag, clamped so the conversation keeps its room. */
export function clampWidth(px, total, { min = 320, keep = 420 } = {}) {
  const max = Math.max(min, total - keep);
  return Math.round(Math.min(max, Math.max(min, px)));
}
